"""Central Real-Time & Replay Multi-Strategy Orchestrator (StrategyManager)."""

from __future__ import annotations

import json
import logging
import math
import queue
import threading
import time
from collections import deque
from datetime import datetime, timezone
from typing import Any

import pandas as pd
import pytz

from database import STRATEGY_COLORS, db
from database.models import (
    ComparisonSession,
    EquitySnapshot,
    Holding,
    Signal,
    SimulatedOrder,
    StrategyPortfolio,
    Trade,
)
from engine.comparison_engine import ComparisonEngine
from engine.paper_trading_engine import PaperTradingEngine
from engine.portfolio_manager import PortfolioManager
from engine.risk_manager import RiskConfig
from services.candle_builder import CandleBuilder
from services.historical_data import (
    fetch_historical_ohlcv,
    fetch_warmup_candles,
    persist_completed_candle,
)
from services.market_feed import market_feed
from services.market_replay import MarketReplayController
from strategies import get_strategy

logger = logging.getLogger(__name__)
IST = pytz.timezone("Asia/Kolkata")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class StrategyManager:
    """Runs multiple trading algorithms simultaneously on identical live or replay market data.

    Architecture:
    - Creates a `ComparisonSession` and independent `StrategyPortfolio` per strategy.
    - Fetches historical warm-up candles so indicators are immediately ready.
    - Consumes price events (from `MarketFeedService` or `MarketReplayController`) in a worker thread.
    - Evaluates all selected strategies synchronously on each completed candle BEFORE publishing
      the synchronized comparison snapshot.
    - Throttles high-frequency WebSocket tick/equity emissions (~500ms) while delivering all
      candle closes, strategy signals, and simulated order fills immediately.
    """

    def __init__(self) -> None:
        self._app = None
        self._socketio = None
        self._lock = threading.RLock()

        self.active_session_id: int | None = None
        self.execution_mode: str = "REPLAY"  # LIVE / REPLAY
        self.status: str = "IDLE"            # IDLE / RUNNING / PAUSED / STOPPED
        self.symbol: str = "DEMO-RELIANCE"
        self.exchange: str = "NSE"
        self.timeframe: str = "1m"
        self.sort_by: str = "return_pct"

        self._strategies: dict[str, Any] = {}
        self._candle_builder: CandleBuilder | None = None
        self._paper_engine: PaperTradingEngine | None = None
        self._replay_controller: MarketReplayController | None = None
        self._candles_history: list[dict[str, Any]] = []
        self._latest_signals: dict[str, dict[str, Any]] = {}
        self._execution_markers: dict[str, list[dict[str, Any]]] = {}
        self._activity_log: deque[dict[str, Any]] = deque(maxlen=250)

        self._latest_price: float | None = None
        self._latest_price_ts: str | None = None
        self._bh_initial_price: float | None = None
        self._bh_qty: float = 0.0
        self._bh_cash: float = 0.0
        self._bh_series: list[dict[str, Any]] = []

        self._live_worker_thread: threading.Thread | None = None
        self._live_stop_event = threading.Event()
        self._last_ui_emit_ts: float = 0.0

    def bind_app(self, app, socketio) -> None:
        """Bind Flask app and SocketIO instance for background thread DB context & emissions."""
        self._app = app
        self._socketio = socketio

    def _emit(self, event: str, payload: dict[str, Any]) -> None:
        if self._socketio is not None:
            try:
                self._socketio.emit(event, payload)
            except Exception as exc:
                logger.debug("SocketIO emit error on %s: %s", event, type(exc).__name__)

    def _log_event(self, level: str, category: str, message: str, symbol: str = "", strategy: str = "") -> None:
        entry = {
            "timestamp": datetime.now(IST).strftime("%H:%M:%S"),
            "iso_time": datetime.now(IST).isoformat(),
            "level": level,  # BUY / SELL / HOLD / WARNING / ERROR / CONNECTION / INFO
            "category": category,
            "symbol": symbol or self.symbol,
            "strategy": strategy,
            "message": message,
        }
        with self._lock:
            self._activity_log.appendleft(entry)
        self._emit("activity_log", entry)

    def start_session(
        self,
        symbol: str,
        exchange: str,
        timeframe: str,
        strategy_names: list[str],
        initial_capital_per_strategy: float = 100000.0,
        execution_mode: str = "REPLAY",
        simulation_mode: str = "INTRADAY",
        risk_config: dict[str, Any] | None = None,
        fee_pct: float = 0.1,
        slippage_pct: float = 0.05,
        strategy_params_map: dict[str, dict[str, Any]] | None = None,
        replay_speed: int = 10,
        replay_start_date: str | None = None,
        replay_end_date: str | None = None,
        replay_candles_df: pd.DataFrame | None = None,
        session_name: str | None = None,
    ) -> dict[str, Any]:
        """Initialize and start a multi-strategy live or market-replay comparison session."""
        if not strategy_names:
            raise ValueError("Select at least one trading algorithm.")

        # Stop any active session cleanly before starting a new one
        if self.status in ("RUNNING", "PAUSED"):
            self.stop_session()

        clean_sym = symbol.strip().upper()
        clean_exch = exchange.strip().upper()
        mode = execution_mode.strip().upper()
        sim_mode = simulation_mode.strip().upper()
        risk_cfg = RiskConfig.from_dict(risk_config)

        # Build strategy instances
        strat_instances: dict[str, Any] = {}
        max_warmup = 20
        for s_name in strategy_names:
            inst = get_strategy(s_name)
            custom_p = (strategy_params_map or {}).get(s_name)
            inst.initialize(custom_p)
            strat_instances[s_name] = inst
            max_warmup = max(max_warmup, inst.minimum_candles(inst.get_parameters()))

        # Persist ComparisonSession + independent StrategyPortfolios in SQLite
        sess = ComparisonSession(
            name=session_name or f"{clean_exch}:{clean_sym} ({timeframe}) • {mode}",
            symbol=clean_sym,
            exchange=clean_exch,
            timeframe=timeframe,
            execution_mode=mode,
            simulation_mode=sim_mode,
            status="RUNNING",
            initial_capital_per_strategy=float(initial_capital_per_strategy),
            fee_pct=float(fee_pct),
            slippage_pct=float(slippage_pct),
            risk_config_json=json.dumps(risk_cfg.to_dict()),
            strategies_json=json.dumps(strategy_names),
            started_at=_utcnow(),
        )
        db.session.add(sess)
        db.session.flush()

        for s_name, inst in strat_instances.items():
            color = STRATEGY_COLORS.get(s_name, "#3B82F6")
            p = StrategyPortfolio(
                session_id=sess.id,
                strategy_name=s_name,
                display_name=inst.display_name,
                color_hex=color,
                currency="INR",
                initial_capital=float(initial_capital_per_strategy),
                available_cash=float(initial_capital_per_strategy),
                realized_pnl=0.0,
                parameters_json=json.dumps(inst.get_parameters()),
            )
            db.session.add(p)
            db.session.flush()
            db.session.add(
                EquitySnapshot(
                    session_id=sess.id,
                    portfolio_id=p.id,
                    cash=p.available_cash,
                    holdings_value=0.0,
                    total_equity=p.available_cash,
                    realized_pnl=0.0,
                    unrealized_pnl=0.0,
                    drawdown_pct=0.0,
                    note="Session start",
                )
            )
        db.session.commit()

        with self._lock:
            self.active_session_id = sess.id
            self.execution_mode = mode
            self.status = "RUNNING"
            self.symbol = clean_sym
            self.exchange = clean_exch
            self.timeframe = timeframe
            self._strategies = strat_instances
            self._paper_engine = PaperTradingEngine(
                risk_config=risk_cfg,
                fee_pct=fee_pct,
                slippage_pct=slippage_pct,
                simulation_mode=sim_mode,
            )
            self._candle_builder = CandleBuilder(timeframe=timeframe if timeframe in ("1m", "3m", "5m", "15m", "30m", "1h") else "1m")
            self._candles_history = []
            self._latest_signals = {}
            self._execution_markers = {s: [] for s in strategy_names}
            self._activity_log.clear()
            self._latest_price = None
            self._latest_price_ts = None
            self._bh_initial_price = None
            self._bh_series = []

        self._log_event("CONNECTION", "SESSION", f"Started {mode} session #{sess.id} for {clean_exch}:{clean_sym} ({timeframe})")

        if mode == "REPLAY":
            if replay_candles_df is None:
                replay_candles_df, _ = fetch_historical_ohlcv(
                    symbol=clean_sym,
                    exchange=clean_exch,
                    start_date=replay_start_date,
                    end_date=replay_end_date,
                    timeframe="1d" if clean_sym == "DEMO-RELIANCE" else timeframe,
                )
            warmup_cnt = min(max_warmup + 5, max(5, len(replay_candles_df) // 3))
            ctrl = MarketReplayController(
                session_id=sess.id,
                symbol=clean_sym,
                exchange=clean_exch,
                timeframe=timeframe,
                candles_df=replay_candles_df,
                on_candle_step=self._handle_replay_candle_safe,
                on_finished=self._handle_replay_finished_safe,
                speed=replay_speed,
                warmup_count=warmup_cnt,
            )
            warmup_list = ctrl.get_warmup_candles()
            with self._lock:
                self._candles_history = list(warmup_list)
                if warmup_list:
                    self._latest_price = warmup_list[-1]["close"]
                    self._latest_price_ts = warmup_list[-1]["timestamp"]
                    self._init_buy_hold(warmup_list[-1]["close"], initial_capital_per_strategy, fee_pct, slippage_pct)
                self._replay_controller = ctrl

            self._log_event("INFO", "WARMUP", f"Loaded {len(warmup_list)} historical warm-up candles for replay")
            ctrl.start()
        else:
            # LIVE MODE: fetch historical warm-up candles & subscribe via single shared GrowwFeed
            warmup_list = fetch_warmup_candles(
                symbol=clean_sym,
                exchange=clean_exch,
                timeframe=timeframe,
                required_candles=max_warmup + 15,
            )
            with self._lock:
                self._candles_history = list(warmup_list)
                if warmup_list:
                    last_c = warmup_list[-1]
                    self._candle_builder.seed_last_historical_timestamp(clean_sym, last_c["timestamp"])
                    self._latest_price = last_c["close"]
                    self._latest_price_ts = last_c["timestamp"]
                    self._init_buy_hold(last_c["close"], initial_capital_per_strategy, fee_pct, slippage_pct)
            self._log_event("INFO", "WARMUP", f"Historical warm-up completed ({len(warmup_list)} candles)")

            try:
                market_feed.subscribe(clean_sym, clean_exch)
                market_feed.start()
                self._log_event("CONNECTION", "GROWW_FEED", f"Subscribed {clean_exch}:{clean_sym} on GrowwFeed")
            except Exception as exc:
                self._log_event("WARNING", "GROWW_FEED", f"GrowwFeed live subscription pending: {exc}")

            self._live_stop_event.clear()
            self._live_worker_thread = threading.Thread(
                target=self._live_consumer_loop, name=f"StrategyConsumer-{sess.id}", daemon=True
            )
            self._live_worker_thread.start()

        state = self.get_state_snapshot()
        self._emit("session_started", state)
        return state

    def _init_buy_hold(self, ref_price: float, capital: float, fee_pct: float, slippage_pct: float) -> None:
        if ref_price <= 0:
            return
        entry_px = ref_price * (1.0 + slippage_pct / 100.0)
        eff_cost = entry_px * (1.0 + fee_pct / 100.0)
        qty = float(math.floor(capital / eff_cost)) if eff_cost > 0 else 0.0
        self._bh_initial_price = ref_price
        self._bh_qty = qty
        self._bh_cash = capital - (qty * eff_cost)

    def _handle_replay_candle_safe(self, candle: dict[str, Any]) -> None:
        if self._app is not None:
            with self._app.app_context():
                self._process_completed_candle_step(candle, is_replay=True)
        else:
            self._process_completed_candle_step(candle, is_replay=True)

    def _handle_replay_finished_safe(self) -> None:
        if self._app is not None:
            with self._app.app_context():
                self._on_replay_complete()
        else:
            self._on_replay_complete()

    def _on_replay_complete(self) -> None:
        with self._lock:
            if self.status == "STOPPED":
                return
        self._log_event("INFO", "REPLAY", "Historical Market Replay reached the final candle.")
        self.stop_session()

    def _live_consumer_loop(self) -> None:
        """Consumer worker pulling live ticks from MarketFeedService thread-safe queue."""
        while not self._live_stop_event.is_set():
            try:
                ev_type, payload = market_feed.event_queue.get(timeout=0.5)
            except queue.Empty:
                continue
            if ev_type != "tick":
                continue
            if payload["symbol"] != self.symbol or payload["exchange"] != self.exchange:
                continue
            if self.status != "RUNNING":
                continue

            if self._app is not None:
                with self._app.app_context():
                    self._process_live_tick(payload)
            else:
                self._process_live_tick(payload)

    def _process_live_tick(self, tick: dict[str, Any]) -> None:
        price = float(tick["price"])
        ts = tick["timestamp"]

        with self._lock:
            self._latest_price = price
            self._latest_price_ts = ts
            if self._bh_initial_price is None:
                sess = db.session.get(ComparisonSession, self.active_session_id)
                if sess:
                    self._init_buy_hold(price, sess.initial_capital_per_strategy, sess.fee_pct, sess.slippage_pct)

        portfolios = StrategyPortfolio.query.filter_by(session_id=self.active_session_id).all()

        # 1. Execute any pending strategy orders at this eligible market price
        fill_events = self._paper_engine.execute_pending_at_price(
            portfolios, self.symbol, price, self.exchange, source="LIVE_STRATEGY"
        )
        self._record_fill_events(fill_events, ts)

        # 2. Check live tick risk exits (Stop Loss, Take Profit, Trailing Stop)
        risk_events = self._paper_engine.check_risk_on_tick(
            portfolios, self.symbol, price, self.exchange, source="RISK_EXIT"
        )
        self._record_fill_events(risk_events, ts)

        # 3. Aggregate into forming/closed OHLC candle
        finalized, forming = self._candle_builder.process_tick(
            self.symbol, self.exchange, price, ts, volume=tick.get("volume"), source="groww_feed"
        )

        # Throttle high-frequency tick/equity WebSocket broadcasts (~500ms)
        now_t = time.time()
        if (now_t - self._last_ui_emit_ts) >= 0.5:
            self._last_ui_emit_ts = now_t
            self._emit("market_tick", tick)
            self._emit("candle_update", forming)
            self._emit("strategy_comparison", self.get_state_snapshot())

        if finalized is not None:
            self._evaluate_closed_candle(finalized, portfolios, is_replay=False)

    def _process_completed_candle_step(self, candle: dict[str, Any], is_replay: bool = True) -> None:
        """Process one historical candle sequentially during Market Replay."""
        if self.status != "RUNNING":
            return

        c_open = float(candle["open"])
        c_close = float(candle["close"])
        ts = candle["timestamp"]

        with self._lock:
            if self._bh_initial_price is None:
                sess = db.session.get(ComparisonSession, self.active_session_id)
                if sess:
                    self._init_buy_hold(c_open, sess.initial_capital_per_strategy, sess.fee_pct, sess.slippage_pct)

        portfolios = StrategyPortfolio.query.filter_by(session_id=self.active_session_id).all()

        # Step A: Execute pending orders queued on previous candle close at THIS candle's open
        fill_events = self._paper_engine.execute_pending_at_price(
            portfolios, self.symbol, c_open, self.exchange, source="REPLAY_STRATEGY"
        )
        self._record_fill_events(fill_events, ts)

        # Step B: Conservative intracandle / opening-gap risk exit evaluation
        risk_events = self._paper_engine.check_risk_on_candle(portfolios, candle, source="REPLAY_RISK")
        self._record_fill_events(risk_events, ts)

        # Step C: Finalize candle & evaluate all strategies simultaneously at close
        with self._lock:
            self._latest_price = c_close
            self._latest_price_ts = ts
        self._evaluate_closed_candle(candle, portfolios, is_replay=is_replay)

    def _record_fill_events(self, events: list[dict[str, Any]], ts: str) -> None:
        for ev in events:
            order = ev["order"]
            level = "BUY" if order["side"] == "BUY" else "SELL"
            self._log_event(level, "ORDER", ev["message"], strategy=ev["strategy_name"])
            with self._lock:
                self._execution_markers.setdefault(ev["strategy_name"], []).append(
                    {
                        "timestamp": ts,
                        "side": order["side"],
                        "price": order["executed_price"],
                        "quantity": order["quantity"],
                        "reason": order["reason"],
                    }
                )
            self._emit("simulated_order_filled", ev)

    def _evaluate_closed_candle(
        self,
        candle: dict[str, Any],
        portfolios: list[StrategyPortfolio],
        is_replay: bool,
    ) -> None:
        """Append completed candle, evaluate ALL selected strategies synchronously, and publish snapshot."""
        with self._lock:
            self._candles_history.append(candle)
            # Keep bounded in-memory window (e.g. 600 bars)
            if len(self._candles_history) > 600:
                self._candles_history = self._candles_history[-600:]
            df = pd.DataFrame(
                [
                    {
                        "Date": pd.to_datetime(c["timestamp"]),
                        "Open": c["open"],
                        "High": c["high"],
                        "Low": c["low"],
                        "Close": c["close"],
                        "Volume": c["volume"] if c.get("volume") is not None else 0.0,
                    }
                    for c in self._candles_history
                ]
            )

        if not is_replay:
            try:
                persist_completed_candle(candle)
            except Exception:
                db.session.rollback()

        self._emit("candle_closed", candle)

        c_close = float(candle["close"])
        ts = candle["timestamp"]

        # Evaluate EVERY selected strategy synchronously on the same completed candle
        for p in portfolios:
            strat = self._strategies.get(p.strategy_name)
            if strat is None:
                continue
            holding = Holding.query.filter_by(portfolio_id=p.id, symbol=self.symbol).first()
            has_pos = holding is not None and holding.quantity > 0

            sig = strat.generate_signal(df, symbol=self.symbol, timestamp=ts, has_open_position=has_pos)
            with self._lock:
                self._latest_signals[p.strategy_name] = sig

            # Persist Signal and record BUY/SELL or throttled HOLD log
            db.session.add(
                Signal(
                    session_id=self.active_session_id,
                    strategy_name=p.strategy_name,
                    symbol=self.symbol,
                    signal_type=sig["signal_type"],
                    signal_timestamp=sig["signal_timestamp"],
                    reference_price=sig["reference_price"],
                    indicators_json=json.dumps(sig["indicators"]),
                    explanation=sig["explanation"][:255],
                    executed=(sig["signal_type"] in ("BUY", "SELL")),
                )
            )

            if sig["signal_type"] in ("BUY", "SELL"):
                self._paper_engine.queue_signal(p, sig, exchange=self.exchange)
                self._log_event(
                    sig["signal_type"],
                    "SIGNAL",
                    f"{p.display_name} | {sig['explanation']}",
                    strategy=p.strategy_name,
                )
            else:
                self._log_event(
                    "HOLD",
                    "SIGNAL",
                    f"{p.display_name} | {sig['explanation']}",
                    strategy=p.strategy_name,
                )

            self._emit("strategy_signal", sig)

            # Sample equity snapshot on each completed candle
            PortfolioManager.record_snapshot(p, {self.symbol: c_close}, note=f"Candle {ts[:16]}")

        # Update Buy-and-Hold benchmark equity series
        if self._bh_initial_price is not None:
            bh_eq = round(self._bh_cash + (self._bh_qty * c_close), 2)
            with self._lock:
                self._bh_series.append({"timestamp": ts, "equity": bh_eq})

        db.session.commit()

        snapshot = self.get_state_snapshot()
        self._emit("portfolio_update", snapshot)
        self._emit("strategy_comparison", snapshot)
        self._emit("equity_update", {"session_id": self.active_session_id, "equity_curves": snapshot["equity_curves"]})

    def pause_session(self) -> dict[str, Any]:
        with self._lock:
            if self.status != "RUNNING":
                return self.get_state_snapshot()
            self.status = "PAUSED"
            if self._replay_controller:
                self._replay_controller.pause()
        if self.active_session_id:
            sess = db.session.get(ComparisonSession, self.active_session_id)
            if sess:
                sess.status = "PAUSED"
                db.session.commit()
        self._log_event("WARNING", "SESSION", "Comparison session paused.")
        snap = self.get_state_snapshot()
        self._emit("session_paused", snap)
        return snap

    def resume_session(self) -> dict[str, Any]:
        with self._lock:
            if self.status != "PAUSED":
                return self.get_state_snapshot()
            self.status = "RUNNING"
            if self._replay_controller:
                self._replay_controller.resume()
        if self.active_session_id:
            sess = db.session.get(ComparisonSession, self.active_session_id)
            if sess:
                sess.status = "RUNNING"
                db.session.commit()
        self._log_event("INFO", "SESSION", "Comparison session resumed.")
        snap = self.get_state_snapshot()
        self._emit("session_started", snap)
        return snap

    def stop_session(self) -> dict[str, Any]:
        with self._lock:
            if self.status == "IDLE":
                return self.get_state_snapshot()
            self.status = "STOPPED"
            self._live_stop_event.set()
            if self._replay_controller:
                self._replay_controller.stop()

        if self.active_session_id:
            portfolios = StrategyPortfolio.query.filter_by(session_id=self.active_session_id).all()
            if self._paper_engine and self._latest_price:
                sq_events = self._paper_engine.square_off_intraday(
                    portfolios, self.symbol, self._latest_price, self.exchange
                )
                self._record_fill_events(sq_events, self._latest_price_ts or _utcnow().isoformat())

            sess = db.session.get(ComparisonSession, self.active_session_id)
            if sess:
                sess.status = "STOPPED"
                sess.ended_at = _utcnow()
                db.session.commit()

        self._log_event("INFO", "SESSION", f"Session #{self.active_session_id} stopped and saved to SQLite.")
        snap = self.get_state_snapshot()
        self._emit("session_stopped", snap)
        return snap

    def replay_control(self, action: str, speed: int | None = None) -> dict[str, Any]:
        ctrl = self._replay_controller
        if not ctrl:
            raise ValueError("No active Market Replay session.")
        act = action.lower()
        if act == "pause":
            return self.pause_session()
        if act == "resume":
            return self.resume_session()
        if act == "speed" and speed is not None:
            new_spd = ctrl.set_speed(int(speed))
            self._log_event("INFO", "REPLAY", f"Replay speed changed to {new_spd}x.")
        elif act == "step":
            if self.status == "PAUSED":
                with self._lock:
                    self.status = "RUNNING"
                ctrl.step_next()
                with self._lock:
                    self.status = "PAUSED"
            else:
                ctrl.step_next()
        elif act == "restart":
            ctrl.restart()
            self._log_event("INFO", "REPLAY", "Replay cursor restarted from beginning of replay window.")
        elif act == "stop":
            return self.stop_session()
        return self.get_state_snapshot()

    def get_state_snapshot(self, sort_by: str | None = None) -> dict[str, Any]:
        """Build complete synchronized comparison leaderboard, charts, and logs."""
        active_sort = sort_by or self.sort_by
        sess = db.session.get(ComparisonSession, self.active_session_id) if self.active_session_id else None
        if sess is None:
            return {
                "session": None,
                "status": self.status,
                "execution_mode": self.execution_mode,
                "leaderboard": [],
                "summary": {
                    "leading_strategy": None,
                    "lowest_drawdown_strategy": None,
                    "total_simulated_trades": 0,
                    "active_strategies_count": 0,
                    "insufficient_sample": True,
                },
                "latest_price": None,
                "latest_timestamp": None,
                "candles": [],
                "equity_curves": {},
                "buy_hold_series": [],
                "execution_markers": {},
                "activity_log": list(self._activity_log),
                "replay_status": None,
            }

        portfolios = StrategyPortfolio.query.filter_by(session_id=sess.id).all()
        price_map = {self.symbol: self._latest_price} if self._latest_price else {}
        is_live = sess.execution_mode == "LIVE"

        leaderboard_rows = []
        equity_curves: dict[str, Any] = {}

        for p in portfolios:
            summary = PortfolioManager.get_portfolio_summary(p, market_prices=price_map, is_live_session=is_live)
            pf = summary["portfolio"]
            m = summary["analytics"]
            sig = self._latest_signals.get(p.strategy_name, {})
            has_pos = len(summary["holdings"]) > 0

            row = {
                "portfolio_id": p.id,
                "strategy_name": p.strategy_name,
                "display_name": p.display_name,
                "color_hex": p.color_hex,
                "current_signal": sig.get("signal_type", "HOLD"),
                "signal_explanation": sig.get("explanation", "Awaiting completed candle"),
                "position_status": f"LONG ({int(summary['holdings'][0]['quantity'])})" if has_pos else "FLAT",
                "initial_capital": pf["initial_capital"],
                "available_cash": pf["available_cash"],
                "invested_amount": pf["invested_capital"],
                "current_portfolio_value": pf["total_equity"],
                "realized_pnl": pf["realized_pnl"],
                "unrealized_pnl": pf["unrealized_pnl"],
                "net_pnl": m["net_profit_loss"],
                "return_pct": m["total_return_pct"],
                "total_trades": m["total_completed_trades"],
                "win_rate": m["win_rate"],
                "max_drawdown_pct": m["max_drawdown_pct"],
                "sharpe_ratio": m["sharpe_ratio"],
                "profit_factor": m["profit_factor"],
                "last_update": self._latest_price_ts,
                "metrics": m,
            }
            leaderboard_rows.append(row)
            equity_curves[p.strategy_name] = {
                "display_name": p.display_name,
                "color_hex": p.color_hex,
                "points": summary["equity_curve"],
            }

        ranked = ComparisonEngine.rank_strategies(leaderboard_rows, sort_by=active_sort)
        duration_sec = 0
        if sess.started_at:
            end_ref = sess.ended_at or _utcnow()
            duration_sec = max(0, int((end_ref - sess.started_at).total_seconds()))

        return {
            "session": sess.to_dict(),
            "status": self.status,
            "execution_mode": sess.execution_mode,
            "duration_seconds": duration_sec,
            "leaderboard": ranked["leaderboard"],
            "summary": {
                "leading_strategy": ranked["leading_strategy"],
                "leading_return_pct": ranked["leading_return_pct"],
                "lowest_drawdown_strategy": ranked["lowest_drawdown_strategy"],
                "lowest_drawdown_pct": ranked["lowest_drawdown_pct"],
                "total_simulated_trades": ranked["total_simulated_trades"],
                "active_strategies_count": ranked["active_strategies_count"],
                "insufficient_sample": ranked["insufficient_sample"],
                "sort_by": active_sort,
            },
            "latest_price": self._latest_price,
            "latest_timestamp": self._latest_price_ts,
            "candles": self._candles_history[-150:],
            "equity_curves": equity_curves,
            "buy_hold_series": self._bh_series[-150:],
            "execution_markers": self._execution_markers,
            "activity_log": list(self._activity_log)[:100],
            "replay_status": self._replay_controller.get_status() if self._replay_controller else None,
        }


strategy_manager = StrategyManager()
