# AlgoTrade Live — Real-Time Algorithmic Trading Strategy Comparison Platform

> **One Market. Multiple Strategies. Real-Time Insights.**  
> A full-stack real-time algorithmic trading research, live multi-strategy comparison, historical backtesting, market replay, and TradingView webhook platform built with Python, Flask, Flask-SocketIO, Pandas, NumPy, SQLAlchemy, SQLite, `growwapi`, and Plotly.js.

---

## Key Capabilities

1. **Groww Official Market Data Integration**: Connects to `growwapi` (`GrowwAPI` + `GrowwFeed`) strictly as a read-only market data provider (zero real orders, zero brokerage account access).
2. **Real-Time Multi-Strategy Comparison (`/live`)**: Runs up to 5 algorithms simultaneously (`SMA_Crossover`, `EMA_Crossover`, `RSI_MeanReversion`, `MACD_Crossover`, `Bollinger_Bands`) on identical synchronized candles, each managing its own independent virtual ₹ portfolio (`₹1,00,000` default).
3. **Real-Time Exchange-Aligned Candle Builder**: Aggregates live `GrowwFeed` ticks into `1m`, `3m`, `5m`, `15m`, `30m`, and `1h` IST OHLC candles with historical warm-up (zero fake volume synthesis).
4. **Historical Market Replay (`/replay`)**: Streams historical candles sequentially at `1x`–`100x` speed through the exact same `StrategyManager` & `PaperTradingEngine` pipeline for after-hours and offline demonstrations.
5. **WebSocket Live Dashboard**: Flask-SocketIO broadcasts ticks, forming/closed candles, BUY/SELL/HOLD explanations, order fills, and dynamic leaderboard rankings without page reloads.
6. **Historical Backtesting & 28-Metric Analytics (`/backtest`, `/analytics`, `/compare`)**: Supports Groww `get_historical_candles`, `yfinance` fallback, uploaded CSVs, and the 600-candle `DEMO-RELIANCE` offline dataset.
7. **Isolated TradingView Webhook Portfolio (`/integration`)**: `POST /api/webhook/tradingview` with Pine Script v6 ([tradingview/ema_strategy.pine](tradingview/ema_strategy.pine)), duplicate `event_id` protection, stale-alert rejection, and a local CLI/web simulator.

---

## Quick Start (Windows 11)

### One-Click Launcher
```bat
run.bat
```

### Manual Setup
```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
python app.py
```
Open **http://127.0.0.1:5000** in your browser.

---

## Folder Structure

```text
AlgoTrade/
├── app.py                      # Flask + Flask-SocketIO entry point
├── config.py                   # Environment & simulation defaults
├── run.bat                     # Windows 11 launcher
├── database/                   # SQLAlchemy init + 14 ORM models
├── services/                   # Groww auth, SDK client, instruments, GrowwFeed, CandleBuilder, Replay, Webhook
├── engine/                     # StrategyManager, PaperTradingEngine, PortfolioManager, Risk, Metrics, Backtester
├── strategies/                 # BaseStrategy + 5 pure Pandas/NumPy algorithms
├── routes/                     # 7 Blueprints serving 12 UI pages & REST APIs
├── websocket_events/           # Socket.IO handlers
├── templates/                  # Dark fintech Jinja2 templates (#080D16 / #111B2B)
├── static/                     # CSS, JS, LiveDashboard controller, offline Plotly.js & Socket.IO client
├── tradingview/                # Pine Script v6 EMA Crossover indicator
├── scripts/                    # generate_sample_data.py, webhook_simulator.py, test_groww_connection.py
├── tests/                      # Automated Pytest suite
└── docs/                       # GROWW_SETUP, ARCHITECTURE, API_DOCUMENTATION, TRADINGVIEW_SETUP, INTERVIEW_PREPARATION, TEST_REPORT
```

---

## Running Automated Tests
```powershell
.venv\Scripts\python.exe -m pytest -v
```
See [docs/TEST_REPORT.md](docs/TEST_REPORT.md) for recorded test and live-replay verification results.
