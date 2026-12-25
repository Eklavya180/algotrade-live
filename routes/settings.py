"""Application settings, Groww connection status, and cache management routes."""

from __future__ import annotations

from flask import Blueprint, current_app, jsonify, render_template, request

from database import db
from engine.portfolio_manager import PortfolioManager
from services.authentication import auth_manager
from services.data_loader import clear_market_cache, get_cache_stats
from services.groww_service import is_indian_market_open
from strategies import list_strategies_metadata

settings_bp = Blueprint("settings", __name__)


@settings_bp.route("/settings")
def settings_page():
    settings = PortfolioManager.get_settings().to_dict()
    cache_stats = get_cache_stats()
    secret_configured = bool((current_app.config.get("WEBHOOK_SECRET") or "").strip())

    return render_template(
        "settings.html",
        active_page="settings",
        settings=settings,
        strategies=list_strategies_metadata(),
        cache_stats=cache_stats,
        secret_configured=secret_configured,
        groww_status=auth_manager.get_credential_summary(),
        market_status=is_indian_market_open(),
    )


@settings_bp.route("/api/settings", methods=["GET"])
def api_get_settings():
    settings = PortfolioManager.get_settings().to_dict()
    return jsonify(
        {
            "status": "success",
            "settings": settings,
            "cache": get_cache_stats(),
            "webhook_secret_configured": bool((current_app.config.get("WEBHOOK_SECRET") or "").strip()),
            "groww": auth_manager.get_credential_summary(),
        }
    )


@settings_bp.route("/api/settings", methods=["PUT"])
def api_update_settings():
    payload = request.get_json(silent=True) or {}
    settings = PortfolioManager.get_settings()

    try:
        if "default_initial_capital" in payload:
            val = float(payload["default_initial_capital"])
            if val <= 0:
                return jsonify({"status": "error", "message": "Default capital must be > 0."}), 400
            settings.default_initial_capital = val

        if "transaction_fee_pct" in payload:
            val = float(payload["transaction_fee_pct"])
            if val < 0:
                return jsonify({"status": "error", "message": "Transaction fee cannot be negative."}), 400
            settings.transaction_fee_pct = val

        if "slippage_pct" in payload:
            val = float(payload["slippage_pct"])
            if val < 0:
                return jsonify({"status": "error", "message": "Slippage cannot be negative."}), 400
            settings.slippage_pct = val

        if "capital_allocation_pct" in payload:
            val = float(payload["capital_allocation_pct"])
            if not (0 < val <= 100):
                return jsonify({"status": "error", "message": "Allocation % must be between 0 and 100."}), 400
            settings.capital_allocation_pct = val

        if "stop_loss_pct" in payload:
            val = float(payload["stop_loss_pct"])
            if val < 0:
                return jsonify({"status": "error", "message": "Stop loss % cannot be negative."}), 400
            settings.stop_loss_pct = val

        if "take_profit_pct" in payload:
            val = float(payload["take_profit_pct"])
            if val < 0:
                return jsonify({"status": "error", "message": "Take profit % cannot be negative."}), 400
            settings.take_profit_pct = val

        if "trailing_stop_pct" in payload:
            val = float(payload["trailing_stop_pct"])
            if val < 0:
                return jsonify({"status": "error", "message": "Trailing stop % cannot be negative."}), 400
            settings.trailing_stop_pct = val

        if "enable_stop_loss" in payload:
            settings.enable_stop_loss = bool(payload["enable_stop_loss"])
        if "enable_take_profit" in payload:
            settings.enable_take_profit = bool(payload["enable_take_profit"])
        if "enable_trailing_stop" in payload:
            settings.enable_trailing_stop = bool(payload["enable_trailing_stop"])

        if "default_strategy" in payload:
            settings.default_strategy = str(payload["default_strategy"])
        if "currency" in payload and payload["currency"] in ("INR", "USD"):
            settings.currency = payload["currency"]
        if "stale_alert_seconds" in payload:
            val = int(payload["stale_alert_seconds"])
            if val < 0:
                return jsonify({"status": "error", "message": "Stale alert seconds cannot be negative."}), 400
            settings.stale_alert_seconds = val
        if "stale_feed_seconds" in payload:
            val = int(payload["stale_feed_seconds"])
            if val < 1:
                return jsonify({"status": "error", "message": "Stale feed seconds must be >= 1."}), 400
            settings.stale_feed_seconds = val
        if "simulation_mode" in payload and payload["simulation_mode"] in ("INTRADAY", "POSITIONAL"):
            settings.simulation_mode = payload["simulation_mode"]
        if "intraday_squareoff_time" in payload:
            settings.intraday_squareoff_time = str(payload["intraday_squareoff_time"])[:10]

        db.session.commit()
    except (TypeError, ValueError) as exc:
        db.session.rollback()
        return jsonify({"status": "error", "message": f"Invalid settings value: {exc}"}), 400

    return jsonify(
        {
            "status": "success",
            "message": "Settings saved to database.",
            "settings": settings.to_dict(),
        }
    )


@settings_bp.route("/api/cache/clear", methods=["POST"])
def api_clear_cache():
    res = clear_market_cache()
    return jsonify(
        {
            "status": "success",
            "message": f"Removed {res['files_removed']} cached file(s).",
            "cache": get_cache_stats(),
        }
    )
