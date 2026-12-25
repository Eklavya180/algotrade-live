# AlgoTrade Live — Complete Project Explanation (Beginner-Friendly Guide)

## 1. How Every Package Works Together
- `services/authentication.py` & `services/groww_service.py`: Safely reads Groww credentials from `.env`, exchanges API Key+Secret for a daily bearer token via `GrowwAPI.get_access_token` (or uses `GROWW_ACCESS_TOKEN`), and calls ONLY read-only market data APIs (`get_quote`, `get_ltp`, `get_all_instruments`, `get_historical_candles`).
- `services/instrument_service.py`: Searches NSE/BSE stocks, manages your SQLite `Watchlist`, and resolves `exchange_token` values dynamically from Groww's instrument master without hardcoding tokens.
- `services/market_feed.py`: Runs a single shared `GrowwFeed` connection for all subscribed stocks. Its lightweight callback pushes ticks into a thread-safe `queue.Queue`, filters duplicates/out-of-order ticks, detects stale feeds, and reconnects with exponential backoff.
- `services/candle_builder.py`: Aggregates incoming ticks into exchange-aligned IST OHLC candles (`1m`, `3m`, `5m`, `15m`, `30m`, `1h`), updating the forming candle live and finalizing completed bars exactly once (keeping `volume=None` when ticks lack volume).
- `services/historical_data.py` & `services/market_replay.py`: Fetches historical warm-up candles before live trading starts so SMA-50 / EMA-21 / MACD are ready immediately, and powers **Market Replay Mode** (`1x`–`100x`) when the Indian market is closed.
- `strategies/*.py`: Five pure Pandas/NumPy strategies (`SMA_Crossover`, `EMA_Crossover`, `RSI_MeanReversion`, `MACD_Crossover`, `Bollinger_Bands`) returning structured BUY/SELL/HOLD signals with plain-English explanations.
- `engine/strategy_manager.py`: The heart of **AlgoTrade Live** — consumes ticks/replay candles, updates `CandleBuilder`, evaluates all selected strategies simultaneously on the exact same completed candle, queues orders in `PaperTradingEngine`, ranks portfolios via `ComparisonEngine`, persists snapshots to SQLite (14 models in `database/models.py`), and broadcasts live updates over `Flask-SocketIO`.
- `engine/paper_trading_engine.py` & `engine/portfolio_manager.py`: Enforces realistic simulation rules (next-eligible-price fills, integer NSE/BSE shares, slippage, fees, stop-loss, take-profit, trailing stops, no negative cash, no shorting) across independent `StrategyPortfolio` wallets.
- `services/webhook_handler.py`: Preserves TradingView webhook automation (`POST /api/webhook/tradingview`), executing inside an isolated `TRADINGVIEW_WEBHOOK` portfolio so external alerts never distort Python strategy comparisons.

---

## 2. Numerical Example (Simultaneous Live Strategy Comparison)
Suppose you start a 5-strategy live/replay session on **RELIANCE** (`5m` timeframe) with **₹1,00,000 per strategy** (`₹5,00,000` total virtual capital), `20%` position size, `0.1%` fee, `0.05%` slippage:
1. Candle closes at `10:20 IST` at `₹1,400.00`. `EMA_Crossover` detects Fast EMA (9) crossing above Slow EMA (21) and emits `BUY` with explanation `"BUY generated because EMA 9 crossed above EMA 21."`. Meanwhile `RSI_MeanReversion` emits `HOLD`.
2. `EMA_Crossover`'s pending BUY is queued and fills on the **next eligible market price** (say `₹1,402.00`):
   - Slippage-adjusted fill = `1402 × 1.0005 = ₹1,402.70`.
   - Allocated cash = `20% × ₹1,00,000 = ₹20,000`.
   - Whole shares = `floor(20000 / (1402.70 × 1.001)) = 14` shares (`₹19,657.44` total cost including `₹19.64` entry fee).
   - `EMA_Crossover` cash becomes `₹80,342.56` while `RSI_MeanReversion` cash remains `₹1,00,000.00`.
3. Every subsequent tick updates `EMA_Crossover`'s unrealized PnL and checks `Stop Loss (2% = ₹1,374.65)` and `Take Profit (5% = ₹1,472.84)`.
