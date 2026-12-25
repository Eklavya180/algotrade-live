"""TradingView webhook endpoint, integration dashboard, and alert history routes."""

from __future__ import annotations

from pathlib import Path
from flask import Blueprint, current_app, jsonify, render_template, request

from database.models import TradingViewAlert
from engine.portfolio_manager import PortfolioManager
from services.webhook_handler import WebhookValidationError, process_tradingview_webhook

webhooks_bp = Blueprint("webhooks", __name__)


@webhooks_bp.route("/integration")
def integration_page():
    """TradingView Webhook Integration & Isolated Portfolio Dashboard."""
    pine_path = Path(current_app.root_path) / "tradingview" / "ema_strategy.pine"
    pine_code = pine_path.read_text(encoding="utf-8") if pine_path.exists() else ""
    alerts = TradingViewAlert.query.order_by(TradingViewAlert.received_at.desc()).limit(30).all()
    secret_configured = bool((current_app.config.get("WEBHOOK_SECRET") or "").strip())
    tv_summary = PortfolioManager.get_summary(strategy_key="TRADINGVIEW_WEBHOOK")

    return render_template(
        "integration.html",
        active_page="integration",
        pine_script=pine_code,
        alerts=[a.to_dict() for a in alerts],
        secret_configured=secret_configured,
        tv_summary=tv_summary,
    )


@webhooks_bp.route("/api/webhook/tradingview", methods=["POST"])
def api_tradingview_webhook():
    if not request.is_json:
        payload = request.get_json(force=True, silent=True)
    else:
        payload = request.get_json(silent=True)

    if payload is None:
        return jsonify({"status": "error", "message": "Invalid or malformed JSON payload."}), 400

    header_secret = request.headers.get("X-Webhook-Secret")
    try:
        body, status_code = process_tradingview_webhook(payload, header_secret=header_secret)
        return jsonify(body), status_code
    except WebhookValidationError as exc:
        return jsonify({"status": "error", "message": str(exc)}), exc.status_code


@webhooks_bp.route("/api/alerts", methods=["GET"])
def api_alerts():
    limit = min(100, max(1, int(request.args.get("limit", 50))))
    alerts = TradingViewAlert.query.order_by(TradingViewAlert.received_at.desc()).limit(limit).all()
    latest = alerts[0].to_dict() if alerts else None
    tv_summary = PortfolioManager.get_summary(strategy_key="TRADINGVIEW_WEBHOOK")
    return jsonify(
        {
            "status": "success",
            "alerts": [a.to_dict() for a in alerts],
            "latest_alert": latest,
            "total_received": TradingViewAlert.query.count(),
            "tv_portfolio": tv_summary["portfolio"],
        }
    )
