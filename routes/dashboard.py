"""Dashboard page routes, Groww connection endpoints, and health check."""

from flask import Blueprint, jsonify, render_template

from sqlalchemy import text

from database import db
from database.models import BacktestRun, ComparisonSession, TradingViewAlert
from engine.portfolio_manager import PortfolioManager
from engine.strategy_manager import strategy_manager
from services.authentication import auth_manager
from services.groww_service import groww_service, is_indian_market_open
from services.market_feed import market_feed

dashboard_bp = Blueprint("dashboard", __name__)


@dashboard_bp.route("/")
def index():
    """AlgoTrade Live Overview Dashboard."""
    manual_summary = PortfolioManager.get_summary(strategy_key="MANUAL_PAPER")
    tv_summary = PortfolioManager.get_summary(strategy_key="TRADINGVIEW_WEBHOOK")
    live_snapshot = strategy_manager.get_state_snapshot()
    recent_sessions = (
        ComparisonSession.query.filter(ComparisonSession.execution_mode != "SYSTEM_PAPER")
        .order_by(ComparisonSession.created_at.desc())
        .limit(5)
        .all()
    )
    recent_backtests = BacktestRun.query.order_by(BacktestRun.created_at.desc()).limit(5).all()
    recent_alerts = TradingViewAlert.query.order_by(TradingViewAlert.received_at.desc()).limit(5).all()

    return render_template(
        "dashboard.html",
        active_page="dashboard",
        manual_summary=manual_summary,
        tv_summary=tv_summary,
        live_snapshot=live_snapshot,
        recent_sessions=[s.to_dict() for s in recent_sessions],
        recent_backtests=[b.to_summary_dict() for b in recent_backtests],
        recent_alerts=[a.to_dict() for a in recent_alerts],
        groww_status=auth_manager.get_credential_summary(),
        market_status=is_indian_market_open(),
    )


@dashboard_bp.route("/api/health", methods=["GET"])
def health():
    """Health check verifying SQLite, market status, and Groww feed state."""
    try:
        db.session.execute(text("SELECT 1"))
        db_ok = True
    except Exception:
        db_ok = False

    return jsonify(
        {
            "status": "ok" if db_ok else "degraded",
            "app": "AlgoTrade Live",
            "mode": "PAPER_TRADING_ONLY",
            "database": "connected" if db_ok else "error",
            "groww": auth_manager.get_credential_summary(),
            "feed": market_feed.get_health_status(),
            "market_status": is_indian_market_open(),
        }
    ), (200 if db_ok else 500)


@dashboard_bp.route("/api/groww/status", methods=["GET"])
def api_groww_status():
    """Return safe Groww credential availability and feed health status."""
    return jsonify(
        {
            "status": "success",
            "groww": auth_manager.get_credential_summary(),
            "feed": market_feed.get_health_status(),
            "market_status": is_indian_market_open(),
        }
    )


@dashboard_bp.route("/api/groww/test-connection", methods=["POST"])
def api_groww_test_connection():
    """Safely test Groww API authentication using a read-only quote call."""
    res = groww_service.test_connection()
    return jsonify({"status": "success" if res["ok"] else "error", **res}), (200 if res["ok"] else 200)
