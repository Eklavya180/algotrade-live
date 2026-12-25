# AlgoTrade Live — Implementation Checklist (TASKS.md)

## Phase 1–5: Environment, Database, Groww SDK & Market Data Pipeline
- [x] Verify `growwapi 1.5.0`, `flask-socketio 5.7.3`, `simple-websocket`, `pytz` in `.venv`
- [x] Configure `config.py`, `.env.example`, `.gitignore`
- [x] Implement 14 SQLAlchemy ORM models in `database/models.py` + automatic schema upgrade/seeding in `database/__init__.py`
- [x] Implement `services/authentication.py` & `services/groww_service.py` (read-only market data only)
- [x] Implement `services/instrument_service.py` (NSE/BSE search, Groww master sync, dynamic token lookup, Watchlist CRUD)
- [x] Implement `services/market_feed.py` (single shared `GrowwFeed`, `queue.Queue`, dedup, out-of-order, stale check, exponential backoff, IST calendar)
- [x] Implement `services/candle_builder.py` (`1m`/`3m`/`5m`/`15m`/`30m`/`1h` IST boundaries, warm-up overlap guard, no fake volume)
- [x] Implement `services/historical_data.py` & `services/market_replay.py` (`1x`–`100x` speeds + Play/Pause/Resume/Step/Restart/Stop)

## Phase 6–10: Strategies, Multi-Strategy Engine, Analytics & WebSockets
- [x] Upgrade `BaseStrategy` and 5 strategies (`initialize`, `calculate_indicators`, `generate_signal` with explanations, `get_parameters`, `reset`)
- [x] Implement `engine/risk_manager.py`, `engine/portfolio_manager.py`, `engine/paper_trading_engine.py`
- [x] Implement `engine/performance_metrics.py` (28 metrics incl. Sortino, Current DD, Excess Return) & `engine/comparison_engine.py`
- [x] Implement `engine/strategy_manager.py` (simultaneous multi-strategy execution + synchronized leaderboard)
- [x] Implement `websocket_events/handlers.py` (`Flask-SocketIO` real-time broadcasts)
- [x] Upgrade `services/webhook_handler.py` (isolated `TRADINGVIEW_WEBHOOK` portfolio + Groww LTP execution)

## Phase 11–18: Frontend, Testing & Documentation
- [x] Build 12-module dark fintech UI (`#080D16` / `#111B2B`) + `static/js/live_dashboard.js` + offline Plotly & Socket.IO vendor files
- [x] Write and run 44 Pytest unit & integration tests (44/44 passed)
- [x] Verify all 12 pages and 5-strategy Market Replay against live Flask-SocketIO server
- [ ] Verify live `GrowwFeed` ticks with user's private `.env` credentials during NSE/BSE market hours
- [ ] Interactive desktop Chrome walkthrough via `run.bat`
- [x] Complete `README.md`, `docs/GROWW_SETUP.md`, `docs/ARCHITECTURE.md`, `docs/API_DOCUMENTATION.md`, `docs/PROJECT_EXPLANATION.md`, `docs/INTERVIEW_PREPARATION.md`, `docs/TEST_REPORT.md`
