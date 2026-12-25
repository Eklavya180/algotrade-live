"""Live Strategy Comparison, Market Replay, Strategy Builder, and Saved Sessions routes."""

from __future__ import annotations

import csv
import io
from datetime import datetime, timedelta

from flask import Blueprint, Response, jsonify, render_template, request

from database import db
from database.models import (
    ComparisonSession,
    SimulatedOrder,
    StrategyConfiguration,
    StrategyPortfolio,
    Trade,
)
from engine.comparison_engine import ComparisonEngine
from engine.portfolio_manager import PortfolioManager
from engine.strategy_manager import strategy_manager
from services.authentication import auth_manager
from services.instrument_service import InstrumentService
from services.market_replay import SUPPORTED_SPEEDS
from strategies import STRATEGY_REGISTRY, get_strategy, list_strategies_metadata

comparison_bp = Blueprint("comparison", __name__)


@comparison_bp.route("/live")
def live_compare_page():
    """Real-Time Multi-Strategy Comparison Console (Groww Live Feed or Market Replay)."""
    today = datetime.now().date()
    settings = PortfolioManager.get_settings().to_dict()
    return render_template(
        "live_compare.html",
        active_page="live",
        strategies=list_strategies_metadata(),
        instruments=InstrumentService.search_instruments(),
        settings=settings,
        snapshot=strategy_manager.get_state_snapshot(),
        groww_status=auth_manager.get_credential_summary(),
        replay_speeds=SUPPORTED_SPEEDS,
        default_start=(today - timedelta(days=900)).strftime("%Y-%m-%d"),
        default_end=today.strftime("%Y-%m-%d"),
    )


@comparison_bp.route("/replay")
def replay_page():
    """Dedicated Historical Market Replay Console."""
    today = datetime.now().date()
    settings = PortfolioManager.get_settings().to_dict()
    return render_template(
        "replay.html",
        active_page="replay",
        strategies=list_strategies_metadata(),
        instruments=InstrumentService.search_instruments(),
        settings=settings,
        snapshot=strategy_manager.get_state_snapshot(),
        replay_speeds=SUPPORTED_SPEEDS,
        default_start=(today - timedelta(days=900)).strftime("%Y-%m-%d"),
        default_end=today.strftime("%Y-%m-%d"),
    )


@comparison_bp.route("/builder")
def builder_page():
    """Strategy Builder & Indicator Parameter Configuration page."""
    configs = {c.strategy_name: c.to_dict() for c in StrategyConfiguration.query.all()}
    return render_template(
        "builder.html",
        active_page="builder",
        strategies=list_strategies_metadata(),
        saved_configs=configs,
    )


@comparison_bp.route("/sessions")
@comparison_bp.route("/sessions/<int:session_id>")
def sessions_page(session_id: int | None = None):
    """Saved Live & Market Replay Comparison Sessions."""
    sessions = (
        ComparisonSession.query.filter(ComparisonSession.execution_mode != "SYSTEM_PAPER")
        .order_by(ComparisonSession.created_at.desc())
        .limit(50)
        .all()
    )
    selected = db.session.get(ComparisonSession, session_id) if session_id else (sessions[0] if sessions else None)

    selected_detail = None
    if selected is not None:
        portfolios = StrategyPortfolio.query.filter_by(session_id=selected.id).all()
        rows = []
        equity_curves = {}
        for p in portfolios:
            s = PortfolioManager.get_portfolio_summary(p)
            m = s["analytics"]
            rows.append(
                {
                    "portfolio_id": p.id,
                    "strategy_name": p.strategy_name,
                    "display_name": p.display_name,
                    "color_hex": p.color_hex,
                    "initial_capital": s["portfolio"]["initial_capital"],
                    "available_cash": s["portfolio"]["available_cash"],
                    "current_portfolio_value": s["portfolio"]["total_equity"],
                    "net_pnl": m["net_profit_loss"],
                    "return_pct": m["total_return_pct"],
                    "win_rate": m["win_rate"],
                    "max_drawdown_pct": m["max_drawdown_pct"],
                    "sharpe_ratio": m["sharpe_ratio"],
                    "sortino_ratio": m["sortino_ratio"],
                    "profit_factor": m["profit_factor"],
                    "total_trades": m["total_completed_trades"],
                    "metrics": m,
                }
            )
            equity_curves[p.strategy_name] = {
                "display_name": p.display_name,
                "color_hex": p.color_hex,
                "points": s["equity_curve"],
            }
        ranked = ComparisonEngine.rank_strategies(rows)
        trades = Trade.query.filter_by(session_id=selected.id).order_by(Trade.exit_date.desc()).all()
        selected_detail = {
            "session": selected.to_dict(),
            "leaderboard": ranked["leaderboard"],
            "equity_curves": equity_curves,
            "trades": [t.to_dict() for t in trades],
        }

    return render_template(
        "sessions.html",
        active_page="sessions",
        sessions=[s.to_dict() for s in sessions],
        selected_detail=selected_detail,
    )


@comparison_bp.route("/api/sessions/start", methods=["POST"])
def api_start_session():
    """Start a simultaneous multi-strategy LIVE or REPLAY comparison session."""
    payload = request.get_json(silent=True) or {}
    symbol = (payload.get("symbol") or "DEMO-RELIANCE").strip().upper()
    exchange = (payload.get("exchange") or "NSE").strip().upper()
    timeframe = payload.get("timeframe") or "1m"
    execution_mode = (payload.get("execution_mode") or "REPLAY").strip().upper()
    simulation_mode = (payload.get("simulation_mode") or "INTRADAY").strip().upper()
    strategies = payload.get("strategies") or list(STRATEGY_REGISTRY.keys())

    settings = PortfolioManager.get_settings()
    try:
        initial_cap = float(payload.get("initial_capital_per_strategy", settings.default_initial_capital))
        fee_pct = float(payload.get("fee_pct", settings.transaction_fee_pct))
        slippage_pct = float(payload.get("slippage_pct", settings.slippage_pct))
        replay_speed = int(payload.get("replay_speed", 10))
        risk_config = {
            "capital_allocation_pct": float(payload.get("capital_allocation_pct", settings.capital_allocation_pct)),
            "stop_loss_pct": float(payload.get("stop_loss_pct", settings.stop_loss_pct)),
            "take_profit_pct": float(payload.get("take_profit_pct", settings.take_profit_pct)),
            "trailing_stop_pct": float(payload.get("trailing_stop_pct", settings.trailing_stop_pct)),
            "enable_stop_loss": bool(payload.get("enable_stop_loss", settings.enable_stop_loss)),
            "enable_take_profit": bool(payload.get("enable_take_profit", settings.enable_take_profit)),
            "enable_trailing_stop": bool(payload.get("enable_trailing_stop", settings.enable_trailing_stop)),
        }
    except (TypeError, ValueError) as exc:
        return jsonify({"status": "error", "message": f"Invalid numeric parameter: {exc}"}), 400

    # Load saved strategy parameter presets
    presets = {c.strategy_name: c.get_parameters() for c in StrategyConfiguration.query.all()}
    if isinstance(payload.get("strategy_params"), dict):
        presets.update(payload["strategy_params"])

    try:
        snap = strategy_manager.start_session(
            symbol=symbol,
            exchange=exchange,
            timeframe=timeframe,
            strategy_names=strategies,
            initial_capital_per_strategy=initial_cap,
            execution_mode=execution_mode,
            simulation_mode=simulation_mode,
            risk_config=risk_config,
            fee_pct=fee_pct,
            slippage_pct=slippage_pct,
            strategy_params_map=presets,
            replay_speed=replay_speed,
            replay_start_date=payload.get("start_date") or None,
            replay_end_date=payload.get("end_date") or None,
            session_name=payload.get("session_name"),
        )
        return jsonify({"status": "success", **snap}), 200
    except Exception as exc:
        return jsonify({"status": "error", "message": str(exc)}), 400


@comparison_bp.route("/api/sessions/pause", methods=["POST"])
def api_pause_session():
    return jsonify({"status": "success", **strategy_manager.pause_session()})


@comparison_bp.route("/api/sessions/resume", methods=["POST"])
def api_resume_session():
    return jsonify({"status": "success", **strategy_manager.resume_session()})


@comparison_bp.route("/api/sessions/stop", methods=["POST"])
def api_stop_session():
    return jsonify({"status": "success", **strategy_manager.stop_session()})


@comparison_bp.route("/api/sessions/state", methods=["GET"])
def api_session_state():
    sort_by = request.args.get("sort_by")
    if sort_by:
        strategy_manager.sort_by = sort_by
    return jsonify({"status": "success", **strategy_manager.get_state_snapshot(sort_by=sort_by)})


@comparison_bp.route("/api/replay/control", methods=["POST"])
def api_replay_control():
    payload = request.get_json(silent=True) or {}
    action = payload.get("action", "")
    speed = payload.get("speed")
    try:
        snap = strategy_manager.replay_control(action, speed=speed)
        return jsonify({"status": "success", **snap})
    except ValueError as exc:
        return jsonify({"status": "error", "message": str(exc)}), 400


@comparison_bp.route("/api/sessions", methods=["GET"])
def api_list_sessions():
    rows = (
        ComparisonSession.query.filter(ComparisonSession.execution_mode != "SYSTEM_PAPER")
        .order_by(ComparisonSession.created_at.desc())
        .limit(50)
        .all()
    )
    return jsonify({"status": "success", "sessions": [r.to_dict() for r in rows]})


@comparison_bp.route("/api/sessions/<int:session_id>", methods=["DELETE"])
def api_delete_session(session_id: int):
    sess = db.session.get(ComparisonSession, session_id)
    if not sess or sess.execution_mode == "SYSTEM_PAPER":
        return jsonify({"status": "error", "message": "Session not found."}), 404
    SimulatedOrder.query.filter_by(session_id=session_id).delete()
    Trade.query.filter_by(session_id=session_id).delete()
    db.session.delete(sess)
    db.session.commit()
    return jsonify({"status": "success", "message": f"Deleted session #{session_id}."})


@comparison_bp.route("/api/export/session/<int:session_id>", methods=["GET"])
def api_export_session_csv(session_id: int):
    sess = db.session.get(ComparisonSession, session_id)
    if not sess:
        return jsonify({"status": "error", "message": "Session not found."}), 404
    trades = Trade.query.filter_by(session_id=session_id).order_by(Trade.exit_date.asc()).all()

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "Trade Ref", "Strategy", "Symbol", "Entry Date", "Entry Price",
            "Exit Date", "Exit Price", "Quantity", "Charges", "Net PnL", "Return %", "Exit Reason",
        ]
    )
    for t in trades:
        td = t.to_dict()
        writer.writerow(
            [
                td["trade_ref"], td["strategy_name"], td["symbol"], td["entry_date"], td["entry_price"],
                td["exit_date"], td["exit_price"], td["quantity"], td["transaction_charges"],
                td["net_pnl"], td["return_pct"], td["exit_reason"],
            ]
        )
    return Response(
        buf.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": f'attachment; filename="session_{session_id}_{sess.symbol}.csv"'},
    )


@comparison_bp.route("/api/strategies/<strategy_name>", methods=["PUT"])
def api_update_strategy_config(strategy_name: str):
    """Persist customized default parameters for a strategy."""
    payload = request.get_json(silent=True) or {}
    try:
        strat = get_strategy(strategy_name)
        validated = strat.validate_parameters(payload.get("parameters") or payload)
    except Exception as exc:
        return jsonify({"status": "error", "message": str(exc)}), 400

    cfg = StrategyConfiguration.query.filter_by(strategy_name=strategy_name).first()
    if cfg is None:
        cfg = StrategyConfiguration(strategy_name=strategy_name, display_name=strat.display_name)
        db.session.add(cfg)
    cfg.set_parameters(validated)
    db.session.commit()
    return jsonify({"status": "success", "message": f"Saved parameters for {strat.display_name}.", "config": cfg.to_dict()})
