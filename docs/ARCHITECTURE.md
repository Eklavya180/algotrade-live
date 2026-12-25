# AlgoTrade Live — System & Pipeline Architecture

## 1. Real-Time Streaming & Replay Pipeline

```mermaid
flowchart TD
    G["GrowwFeed (Single Shared Connection)"] -->|LTP Tick Callback| Q["Thread-Safe queue.Queue"]
    R["MarketReplayController (1x-100x)"] -->|Sequential OHLC Step| SM
    Q -->|Consumer Thread| SM["StrategyManager"]
    SM --> CB["CandleBuilder (1m/3m/5m/15m/30m/1h IST)"]
    CB -->|Completed Candle| STRATS["5 Simultaneous Strategies (SMA, EMA, RSI, MACD, BB)"]
    STRATS -->|BUY / SELL / HOLD + Explanation| PTE["PaperTradingEngine (Next-Price Fill + Risk)"]
    PTE -->|Independent Balances| DB[("SQLite via SQLAlchemy (14 Models)")]
    SM -->|Compare & Rank| CE["ComparisonEngine + 28 Metrics"]
    CE -->|Throttled Socket.IO Events| UI["Browser Live Leaderboard & Plotly Charts"]
```

## 2. Key Architectural Guarantees
1. **Single Shared Feed Connection**: `MarketFeedService` maintains one `GrowwFeed` connection per subscribed instrument token across all strategies. Callbacks strictly normalize and push to `queue.Queue` without running indicator math inline.
2. **Thread-Safe Reload Protection**: `MarketFeedService.start()` guards against Flask Werkzeug reloader parent processes spawning duplicate feed threads.
3. **Strict Causal Execution**:
   - Historical backtests queue signals at candle $i-1$ close and execute at candle $i$ open.
   - Live/replay sessions queue signals on completed candle close and execute at the next eligible market price event.
   - Candle warm-up fetches historical candles beforehand and seeds `CandleBuilder.seed_last_historical_timestamp` to prevent overlapping historical and live candles.
4. **Portfolio Isolation**:
   - Each strategy inside a `ComparisonSession` owns its own `StrategyPortfolio` row (`session_id`, `strategy_name`).
   - TradingView webhook alerts execute in a separate `TRADINGVIEW_WEBHOOK` portfolio so external alerts never contaminate Python strategy rankings.
   - Historical backtests persist to `BacktestRun`/`BacktestTrade` and never mutate paper portfolios.
