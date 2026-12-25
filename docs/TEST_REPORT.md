# AlgoTrade Live — Automated & End-to-End Test Report

## 1. Pytest Automated Test Suite

- **Command Executed**: `.venv\Scripts\python.exe -m pytest -v`
- **Result**: **44 passed in 2.31s** (`0` failed, `0` skipped, `0` warnings)

### Coverage Summary

| Test File | Tests | Verified Scenarios |
| :--- | :---: | :--- |
| `tests/test_api.py` | 6 | All 12+ Flask UI pages (`200 OK`), `/api/health`, `/api/groww/test-connection`, `/api/instruments`, `/api/watchlist`, `/api/strategies/<name>`, `/api/backtest`, `/api/compare`, `/api/sessions/start`, `/api/sessions/pause`, `/api/replay/control`, `/api/sessions/stop`, `/api/export/session/<id>`, paper trading, CSV upload |
| `tests/test_candle_and_replay.py` | 3 | `CandleBuilder` OHLC boundaries, historical overlap skip, no fake volume (`None`), 5-strategy `MarketReplay` independent portfolios & ranking, `ComparisonEngine` tie-ranking & sample-size warnings |
| `tests/test_groww_and_feed.py` | 6 | Missing Groww credentials (`Authentication Required`), expired token (`Token Expired`), mocked `GrowwAPI.get_access_token` + `get_quote`, `Asia/Kolkata` market calendar, `MarketFeedService` dedup/out-of-order/stale detection, watchlist & mocked `resolve_instrument` |
| `tests/test_backtesting.py` | 4 | Next-candle open execution, fees, slippage, gap & intracandle SL/TP, conservative SL-first conflict resolution, zero-trade flat market, insufficient capital |
| `tests/test_market_data.py` | 9 | Invalid tickers, empty datasets, missing columns, duplicate timestamps, `yfinance` MultiIndex flattening, date/interval limits, mocked network failure, invalid CSV, 600-candle `DEMO-RELIANCE` |
| `tests/test_metrics.py` | 2 | Net PnL, Win Rate, Profit Factor, Max & Current Drawdown, Sharpe & Sortino Ratios, Excess Return, short-session suppression (`is_live_session=True`), zero-std / zero-loss / zero-win edge cases |
| `tests/test_portfolio.py` | 3 | BUY/SELL accounting, realized PnL, insufficient cash & unowned sell guards, portfolio reset |
| `tests/test_strategies.py` | 8 | Pure Pandas/NumPy SMA, EMA, Wilder's RSI, MACD, Bollinger Bands, parameter validation, causal no-future-leakage check, structured `generate_signal()` + human-readable explanations |
| `tests/test_webhooks.py` | 3 | Isolated `TRADINGVIEW_WEBHOOK` BUY/SELL execution, `NSE:RELIANCE` normalization, `409 Conflict` duplicate `event_id` guard, malformed JSON, negative price, stale alert rejection (`400`), `WEBHOOK_SECRET` auth (`401`/`200`) |

---

## 2. Live HTTP & Multi-Strategy Market Replay Verification

Executed against a live Flask-SocketIO server (`app.py` on `http://127.0.0.1:5000`):
1. **All 12 UI Routes**: `/`, `/live`, `/market`, `/builder`, `/backtest`, `/replay`, `/portfolio`, `/history`, `/analytics`, `/integration`, `/sessions`, `/settings` all returned **HTTP 200**.
2. **Simultaneous 5-Strategy Market Replay (`DEMO-RELIANCE`, `₹1,00,000` per strategy, `100x` speed)**:
   - Session `#2` started, processed candles concurrently across all 5 strategies (`SMA_Crossover`, `EMA_Crossover`, `RSI_MeanReversion`, `MACD_Crossover`, `Bollinger_Bands`), and stopped cleanly (`Status: STOPPED`, `Total Trades: 7`).
   - Observed dynamic tie-aware leaderboard ranking: `#1 EMA_Crossover (+0.94%)`, `#1 RSI_MeanReversion (+0.94%)`, `#3 MACD_Crossover (+0.92%)`, `#4 SMA_Crossover (-0.42%)`, `#5 Bollinger_Bands (-1.31%)`.
3. **Groww Diagnostic Check (`scripts/test_groww_connection.py`)**:
   - Without `.env` Groww credentials configured, safely reported `"state": "Authentication Required"` and `"session": "CLOSED"` (`Outside Market Hours (09:15–15:30 IST)`).

---

## 3. Externally Unverified Items
- **Live Groww Credentials & `GrowwFeed` Streaming**: Could not be verified against live NSE/BSE ticks because private Groww credentials are intentionally not placed in `.env` and testing occurred outside market hours (`22:47 IST`); all SDK authentication, token resolution, quote, and feed paths were verified using `growwapi 1.5.0` signature inspection and mocked unit tests.
- **Interactive Chrome Browser Rendering**: Chrome remote debugging (`DevToolsActivePort`) was unavailable during this session; interactive WebSocket updates and Plotly rendering should be inspected in a desktop browser after running `run.bat`.
