# AlgoTrade Live — Technical Interview Preparation Guide

## 60-Second Project Pitch
> "I built **AlgoTrade Live**, a real-time algorithmic trading strategy comparison and paper-trading platform using Python, Flask, Flask-SocketIO, Pandas, NumPy, SQLite, Plotly.js, and the official Groww Python SDK (`growwapi`). Instead of testing strategies one by one on static CSVs, AlgoTrade Live connects to a single shared `GrowwFeed` stream—or our `1x`–`100x` historical Market Replay engine when NSE/BSE is closed—aggregates exchange-aligned IST candlesticks, and runs five pure Pandas/NumPy strategies simultaneously against identical candles. Each strategy manages its own isolated virtual ₹ portfolio with slippage, brokerage assumptions, and stop-loss/take-profit rules, while dynamic leaderboards and multi-line equity curves update live via WebSockets. It also integrates TradingView Pine Script v6 webhooks into a separate isolated virtual portfolio."

## 3-Minute Detailed Walkthrough
1. **Architecture & Safety**: Read-only Groww integration (`GrowwAPI` + `GrowwFeed`), zero real orders, `.env` credential isolation, and 14 SQLAlchemy ORM tables.
2. **Streaming Pipeline**: Producer-consumer architecture (`GrowwFeed` callback → `queue.Queue` → `StrategyManager` consumer → `CandleBuilder` → 5 simultaneous strategies → `PaperTradingEngine` → throttled `Socket.IO` emissions).
3. **Fair Comparison & Causal Integrity**: Historical candle warm-up before live start, next-eligible-price fills (no signal-bar fills), conservative OHLC replay checks, and independent `StrategyPortfolio` wallets.
4. **Analytics & TradingView**: 28 performance metrics (Sharpe, Sortino, Drawdown, Profit Factor, Excess Return over Buy-and-Hold), Pine Script v6 confirmed-close alerts, and duplicate `event_id` guards.

---

## 40 Technical Interview Questions & Answers (Concise Reference)

### Groww API & Streaming (1–8)
1. **Why use `GrowwFeed` instead of polling `get_quote` every second?** WebSockets/NATS streaming avoids HTTP rate limits, lowers latency, and prevents redundant network overhead.
2. **How do you share one feed across 5 strategies?** `MarketFeedService` maintains one `GrowwFeed` subscription per `(symbol, exchange)` and pushes normalized ticks into a shared queue consumed by `StrategyManager`.
3. **Why keep the `GrowwFeed` callback lightweight?** Heavy Pandas math inside the SDK's NATS callback thread would stall incoming socket reads; pushing to `queue.Queue` decouples I/O from computation.
4. **How do you resolve `exchange_token` without hardcoding?** `InstrumentService` queries Groww's official instrument master (`get_all_instruments()` / `get_instrument_by_exchange_and_trading_symbol`) and caches tokens in SQLite.
5. **How do you handle Flask debug reloader spawning duplicate feeds?** Checking `WERKZEUG_RUN_MAIN` and thread locks prevents duplicate `GrowwFeed` connections.
6. **How do you detect stale data vs market closed?** `is_indian_market_open()` checks `Asia/Kolkata` 09:15–15:30 Mon–Fri; `MarketFeedService` checks `time.time() - _last_received_utc > stale_feed_seconds`.
7. **How does reconnection work?** `_run_feed_loop` catches feed exceptions and retries with capped exponential backoff (`min(60, 2 ** attempt)`).
8. **How do you ensure Groww is strictly read-only?** Only market data methods (`get_quote`, `get_ltp`, `get_historical_candles`, `get_all_instruments`, `GrowwFeed.subscribe_ltp`) are wrapped; order and holdings endpoints are never called.

### Candle Aggregation & Replay (9–16)
9. **How are NSE candle buckets aligned?** `align_candle_bucket` anchors at `09:15 IST` and floors `(dt_ist - anchor) // timeframe_seconds`.
10. **How do you avoid fake volume from LTP ticks?** `CandleBuilder` leaves `volume=None` when ticks do not carry reliable volume instead of fabricating counts.
11. **How do you eliminate the 50-minute wait for SMA-50?** `fetch_warmup_candles` fetches historical bars on session start, excludes the incomplete current bar, and seeds `CandleBuilder.seed_last_historical_timestamp`.
12. **How do you prevent overlapping historical and live candles?** Ticks whose aligned bucket is `<= last_historical_ts` are skipped until the next boundary.
13. **Why does Market Replay emit Open before Close?** To fill pending prior-bar orders at the new candle's open and evaluate opening gaps before evaluating strategy signals at the candle's close.
14. **How does Replay support `1x`–`100x` without future leakage?** `MarketReplayController` slices only up to `self.cursor`; `StrategyManager` never sees rows beyond `cursor`.
15. **What happens on `step_next()`?** Advances exactly one candle synchronously while paused so users can inspect signal explanations bar-by-bar.
16. **How are out-of-order and duplicate ticks dropped?** `ingest_tick` tracks `(last_ts, last_price)` per symbol and discards `ts < last_ts` or identical `(ts, price)`.

### Multi-Strategy, Paper Trading & Analytics (17–30)
17. **How do you guarantee strategy A's trades never affect strategy B?** Each strategy owns a separate `StrategyPortfolio` row in SQLite with its own `available_cash`, `Holding`s, `SimulatedOrder`s, and `Trade`s.
18. **Why do you evaluate all strategies before publishing the comparison snapshot?** Synchronized evaluation guarantees every strategy is ranked on the exact same candle timestamp.
19. **How do you handle tied leaderboard ranks?** `ComparisonEngine.rank_strategies` assigns competition ranking (`1, 1, 3`) when metric values match exactly.
20. **Why display a warning when `total_trades < 5`?** Small sample sizes produce noisy win rates and misleading Sharpe/Sortino ratios.
21. **How does Sortino Ratio differ from Sharpe Ratio?** Sortino divides excess return only by **downside deviation** (negative excess returns), avoiding penalizing upside volatility.
22. **Why suppress Sharpe/Sortino in very short live sessions (< 10 samples)?** Annualizing 2 minutes of variance produces extreme, meaningless numbers.
23. **How do Intraday and Positional modes differ?** Intraday squares off open holdings at session stop (`INTRADAY_SQUAREOFF`), whereas Positional persists holdings.
24. **Why floor stock quantities to integers?** Indian NSE/BSE cash equities trade in whole shares (`math.floor`), preventing impossible fractional equity fills.
25. **How do you prevent negative cash balances?** `PaperTradingEngine` computes unit cost including slippage + entry fee and checks `total_cost <= available_cash`.
26. **How do you keep Plotly chart zoom intact during WebSocket updates?** Using `Plotly.react()` combined with `uirevision: "preserve-zoom"`.
27. **Why throttle WebSocket `market_tick` updates to 500ms?** To prevent flooding the browser DOM during high-frequency bursts while still delivering every `candle_closed` and `simulated_order_filled` immediately.
28. **How is the TradingView portfolio isolated?** Webhook alerts execute against `TRADINGVIEW_WEBHOOK` in `StrategyPortfolio`, completely separate from live Python strategy portfolios.
29. **How does `webhook_handler.py` price TradingView alerts?** Uses live Groww LTP (`GROWW_LIVE`) when Groww is authenticated, falling back to the alert's reference price (`ALERT_REFERENCE`).
30. **What is the time/space complexity of a candle update across $K$ strategies?** $O(K \cdot W)$ where $W$ is the bounded rolling window (`<= 600` bars) and $K=5$, keeping memory $O(K + W)$ per session.

### Advanced Cross-Questions & Topic Quick-Checks (31–40 + 15 Cross-Questions)
31. **SQLite concurrency with background threads**: Configured `check_same_thread=False`, `pool_pre_ping=True`, and avoided per-tick commits (persisting only completed candles, fills, signals, and candle-close snapshots).
32. **Why `threading` mode in Flask-SocketIO on Windows?** Avoids `eventlet` monkey-patching conflicts with `growwapi` (`aiohttp`/`nats-py`) and Python 3.11 sockets.
33. **Consistent EMA seeding**: SMA-seeded `ewm(span=N, adjust=False)` matches TradingView Pine Script v6 `ta.ema()`.
34. **Wilder RSI edge cases**: `avg_loss == 0 -> 100`, `avg_gain == 0 -> 0`, both `0 -> 50`.
35. **Conservative intracandle risk**: Stop Loss takes priority if both SL and TP fall inside the same OHLC replay candle.
36. **Webhook idempotency**: Database `UNIQUE` constraint on `TradingViewAlert.event_id` returns `409 Conflict` on duplicates.
37. **Stale webhook guard**: Rejects alerts older than `STALE_ALERT_SECONDS` (`400 Bad Request`).
38. **Secret protection**: `hmac.compare_digest` + payload sanitization + `.env` excluded in `.gitignore`.
39. **Why `uirevision` + `Plotly.react` over `Plotly.newPlot` on live ticks?** `newPlot` tears down and resets axis ranges, breaking user zoom/pan.
40. **Adding a 6th algorithm**: Subclass `BaseStrategy`, implement `validate_parameters`, `minimum_candles`, `calculate_indicators`, `generate_signals`, `explain_signal`, and register in `STRATEGY_REGISTRY`.

**15 Advanced Cross-Questions Summary**: Covers NATS feed disconnect recovery, intraday vs positional tax/margin assumptions, why historical backtest ≠ live tick fills, partial fills vs full simulated fills, handling corporate actions (`Adj Close`), NSE holiday calendar maintenance, avoiding SQLite `OperationalError: database is locked` via scoped commits, preventing race conditions in `ReplayController` (`RLock`), separating `Order` vs `Trade` tables, why `volume=None` is safer than tick-count volume, handling `NaN` before JSON serialization, why `Buy & Hold` includes initial slippage/fee, sort-by tie-breaking, why `asyncio` inside `growwapi` runs on its own SDK thread, and horizontal scaling to Redis/PostgreSQL in future production deployments.
