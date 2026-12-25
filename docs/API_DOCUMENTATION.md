# AlgoTrade Live — REST & WebSocket API Documentation

## 1. REST Endpoints Summary

### Groww Connection & Market Watch
- `GET /api/health` — Database, Groww credentials state, feed health, and IST market hours (`is_indian_market_open`).
- `GET /api/groww/status` — Safe non-secret Groww auth & feed status.
- `POST /api/groww/test-connection` — Performs a read-only `get_quote("RELIANCE", "NSE", "CASH")` check.
- `POST /api/groww/sync-instruments` — Downloads `get_all_instruments()` CSV from Groww into `instruments`.
- `GET /api/instruments?q=&exchange=` — Search NSE/BSE cash equities and global catalog.
- `GET /api/quote?symbol=&exchange=` — Official Groww live quote.
- `GET /api/watchlist` | `POST /api/watchlist` | `DELETE /api/watchlist` — Personal watchlist CRUD.
- `GET /api/market-data` | `POST /api/market-data/upload` | `GET /api/market-data/download` — Historical OHLCV (`get_historical_candles`, `yfinance` fallback, CSV, `DEMO-RELIANCE`).

### Live Multi-Strategy Comparison & Market Replay
- `POST /api/sessions/start` — Start a `LIVE` (GrowwFeed) or `REPLAY` session across selected strategies (`SMA_Crossover`, `EMA_Crossover`, `RSI_MeanReversion`, `MACD_Crossover`, `Bollinger_Bands`).
- `POST /api/sessions/pause` | `POST /api/sessions/resume` | `POST /api/sessions/stop` — Control session execution & persist results.
- `GET /api/sessions/state?sort_by=return_pct` — Synchronized leaderboard (`return_pct`, `net_pnl`, `drawdown`, `win_rate`, `sharpe`, `profit_factor`), equity curves, candles, and activity log.
- `POST /api/replay/control` — `{ "action": "pause" | "resume" | "speed" | "step" | "restart" | "stop", "speed": 1|5|10|30|60|100 }`.
- `GET /api/sessions` | `DELETE /api/sessions/<id>` | `GET /api/export/session/<id>` — Saved session management & CSV export.
- `GET /api/strategies` | `PUT /api/strategies/<strategy_name>` — Read & save strategy parameter presets.

### Historical Backtesting, Paper Portfolios & Webhooks
- `POST /api/backtest` | `GET /api/backtests` | `GET /api/backtest/<id>` | `POST /api/compare` | `GET /api/export/backtest/<id>`
- `GET /api/portfolio` | `GET /api/holdings` | `GET /api/trades` | `POST /api/trade/buy` | `POST /api/trade/sell` | `POST /api/portfolio/reset` | `GET /api/export/trades`
- `POST /api/webhook/tradingview` | `GET /api/alerts` (Executes in isolated `TRADINGVIEW_WEBHOOK` portfolio using Groww LTP when available)
- `GET /api/settings` | `PUT /api/settings` | `POST /api/cache/clear`

---

## 2. Flask-SocketIO WebSocket Events (`websocket_events/handlers.py`)

| Event Name | Direction | Payload Summary |
| :--- | :--- | :--- |
| `connect` / `request_sync` | Client → Server | Reconnect state synchronization |
| `connection_status` | Server → Client | `MarketFeedService.get_health_status()` & IST market hours |
| `market_tick` | Server → Client | `{ symbol, exchange, price, timestamp, volume, source }` (throttled ~500ms) |
| `candle_update` | Server → Client | Current forming OHLC candle |
| `candle_closed` | Server → Client | Finalized OHLC candle |
| `strategy_signal` | Server → Client | `{ strategy_name, symbol, signal_type, signal_timestamp, reference_price, indicators, explanation }` |
| `simulated_order_filled` | Server → Client | Virtual BUY/SELL execution fill & trade PnL |
| `portfolio_update` / `strategy_comparison` / `equity_update` | Server → Client | Full ranked leaderboard, equity curves, and markers |
| `session_started` / `session_paused` / `session_stopped` | Server → Client | Session lifecycle transitions |
| `activity_log` | Server → Client | Timestamped color-coded event feed |
