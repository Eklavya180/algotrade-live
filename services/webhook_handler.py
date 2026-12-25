"""TradingView webhook validation, duplicate protection, and isolated portfolio execution."""

from __future__ import annotations

import hmac
import json
import math
from datetime import datetime, timezone
from typing import Any

from flask import current_app

from database import db
from database.models import Holding, TradingViewAlert
from engine.portfolio_manager import PortfolioError, PortfolioManager
from services.authentication import auth_manager
from services.data_loader import infer_asset_metadata, normalize_tradingview_symbol
from services.groww_service import groww_service


VALID_ACTIONS = {"BUY", "SELL"}


class WebhookValidationError(ValueError):
    """Raised when incoming webhook JSON fails validation."""

    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


def parse_iso_timestamp(ts_str: str) -> datetime:
    """Parse an ISO-8601 timestamp string and normalize to UTC naive datetime."""
    if not isinstance(ts_str, str) or not ts_str.strip():
        raise WebhookValidationError("Missing or empty 'timestamp' field.")
    cleaned = ts_str.strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(cleaned)
    except ValueError as exc:
        raise WebhookValidationError(
            f"Invalid ISO-8601 timestamp '{ts_str}'. Expected format e.g. '2026-12-24T10:15:00+05:30'."
        ) from exc

    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _sanitize_payload(payload: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in payload.items() if k.lower() not in ("secret", "passphrase", "token")}


def _resolve_groww_price_if_available(normalized_symbol: str, fallback_price: float) -> tuple[float, str]:
    """Use live Groww LTP for NSE/BSE stocks when authenticated; otherwise use alert reference price."""
    if not auth_manager.has_credentials():
        return fallback_price, "ALERT_REFERENCE"

    base_sym = normalized_symbol
    exchange = "NSE"
    if normalized_symbol.endswith(".NS"):
        base_sym = normalized_symbol[:-3]
        exchange = "NSE"
    elif normalized_symbol.endswith(".BO"):
        base_sym = normalized_symbol[:-3]
        exchange = "BSE"

    live_ltp = groww_service.get_ltp(base_sym, exchange)
    if live_ltp is not None and live_ltp > 0:
        return live_ltp, "GROWW_LIVE"
    return fallback_price, "ALERT_REFERENCE"


def process_tradingview_webhook(
    payload: Any,
    header_secret: str | None = None,
) -> tuple[dict[str, Any], int]:
    """Validate and execute a TradingView webhook alert in its own isolated virtual portfolio."""
    if not isinstance(payload, dict):
        raise WebhookValidationError("Webhook payload must be a valid JSON object.", 400)

    configured_secret = (current_app.config.get("WEBHOOK_SECRET") or "").strip()
    if configured_secret:
        provided_secret = (header_secret or payload.get("secret") or payload.get("passphrase") or "").strip()
        if not provided_secret or not hmac.compare_digest(provided_secret, configured_secret):
            raise WebhookValidationError("Unauthorized webhook request: invalid or missing secret.", 401)

    safe_payload = _sanitize_payload(payload)

    required = ["event_id", "symbol", "action", "price", "timestamp"]
    missing = [f for f in required if f not in payload or payload[f] in (None, "")]
    if missing:
        raise WebhookValidationError(f"Missing required payload fields: {', '.join(missing)}.", 400)

    event_id = str(payload["event_id"]).strip()
    if not event_id or len(event_id) > 120:
        raise WebhookValidationError("Invalid 'event_id' (must be 1-120 characters).", 400)

    raw_symbol = str(payload["symbol"]).strip()
    symbol = normalize_tradingview_symbol(raw_symbol)
    if not symbol:
        raise WebhookValidationError("Invalid 'symbol' value.", 400)

    action = str(payload["action"]).strip().upper()
    if action not in VALID_ACTIONS:
        raise WebhookValidationError(f"Unsupported action '{action}'. Must be 'BUY' or 'SELL'.", 400)

    try:
        ref_price = float(payload["price"])
    except (TypeError, ValueError) as exc:
        raise WebhookValidationError("Field 'price' must be a valid positive number.", 400) from exc
    if math.isnan(ref_price) or math.isinf(ref_price) or ref_price <= 0:
        raise WebhookValidationError("Field 'price' must be strictly positive (> 0).", 400)

    strategy = str(payload.get("strategy") or "TradingView_EMA").strip()[:64]
    interval = str(payload.get("interval") or "").strip()[:16] or None
    is_simulated = bool(payload.get("is_simulated", False))
    source_label = "SIMULATOR" if is_simulated else "TRADINGVIEW"

    existing_alert = TradingViewAlert.query.filter_by(event_id=event_id).first()
    if existing_alert is not None:
        return (
            {
                "status": "duplicate",
                "message": f"Duplicate alert ignored: event_id '{event_id}' was already processed.",
                "event_id": event_id,
                "symbol": raw_symbol,
                "action": action,
            },
            409,
        )

    alert_ts_raw = str(payload["timestamp"]).strip()
    alert_dt = parse_iso_timestamp(alert_ts_raw)
    settings = PortfolioManager.get_settings()
    stale_limit = settings.stale_alert_seconds if settings else current_app.config.get("STALE_ALERT_SECONDS", 300)

    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
    age_seconds = (now_utc - alert_dt).total_seconds()
    if stale_limit > 0 and age_seconds > stale_limit:
        rejected_alert = TradingViewAlert(
            event_id=event_id,
            symbol=symbol,
            action=action,
            price=ref_price,
            exec_price_source="ALERT_REFERENCE",
            strategy=strategy,
            interval=interval,
            alert_timestamp=alert_ts_raw,
            is_simulated=is_simulated,
            status="REJECTED",
            status_message=f"Stale alert rejected ({int(age_seconds)}s old; limit {stale_limit}s).",
            raw_payload_json=json.dumps(safe_payload),
        )
        db.session.add(rejected_alert)
        db.session.commit()
        return (
            {
                "status": "rejected",
                "message": rejected_alert.status_message,
                "event_id": event_id,
                "symbol": raw_symbol,
                "action": action,
            },
            400,
        )

    # Use isolated TradingView virtual portfolio so live Python strategy portfolios remain untouched
    tv_portfolio = PortfolioManager.get_portfolio_by_key("TRADINGVIEW_WEBHOOK")
    exec_price, price_source = _resolve_groww_price_if_available(symbol, ref_price)

    meta = infer_asset_metadata(symbol)
    is_crypto = meta["asset_type"] == "CRYPTO"
    custom_qty = payload.get("quantity")

    try:
        if action == "BUY":
            if custom_qty is not None and str(custom_qty).strip() != "":
                qty = float(custom_qty)
            else:
                alloc_pct = settings.capital_allocation_pct if settings else 20.0
                alloc_cash = tv_portfolio.available_cash * (alloc_pct / 100.0)
                eff_unit = exec_price * (1.0 + settings.slippage_pct / 100.0) * (1.0 + settings.transaction_fee_pct / 100.0)
                raw_qty = alloc_cash / eff_unit if eff_unit > 0 else 0.0
                qty = round(raw_qty, 6) if is_crypto else float(math.floor(raw_qty))
                if qty <= 0:
                    raise PortfolioError("Allocated virtual cash is insufficient to buy 1 unit at this price.")

            order = PortfolioManager.execute_buy(
                symbol=symbol,
                quantity=qty,
                price=exec_price,
                source=source_label,
                strategy_name=strategy,
                reason=f"Webhook {event_id} ({price_source})",
                commit=False,
                portfolio=tv_portfolio,
            )
            msg = f"Simulated BUY order executed ({order.quantity} {symbol} @ {order.executed_price:.2f}, {price_source})"
        else:
            holding = Holding.query.filter_by(portfolio_id=tv_portfolio.id, symbol=symbol).first()
            if custom_qty is not None and str(custom_qty).strip() != "":
                qty = float(custom_qty)
            elif holding is not None and holding.quantity > 0:
                qty = holding.quantity
            else:
                raise PortfolioError(f"No open virtual holding found for '{symbol}' in TradingView portfolio to SELL.")

            order, trade = PortfolioManager.execute_sell(
                symbol=symbol,
                quantity=qty,
                price=exec_price,
                source=source_label,
                strategy_name=strategy,
                exit_reason=f"WEBHOOK_{source_label}",
                commit=False,
                portfolio=tv_portfolio,
            )
            msg = (
                f"Simulated SELL order executed ({order.quantity} {symbol} @ {order.executed_price:.2f}, "
                f"Net PnL: {trade.net_pnl:+.2f})"
            )

        alert_record = TradingViewAlert(
            event_id=event_id,
            symbol=symbol,
            action=action,
            price=exec_price,
            exec_price_source=price_source,
            strategy=strategy,
            interval=interval,
            alert_timestamp=alert_ts_raw,
            is_simulated=is_simulated,
            status="PROCESSED",
            status_message=msg,
            raw_payload_json=json.dumps(safe_payload),
            order_id=order.id,
        )
        db.session.add(alert_record)
        db.session.commit()

        return (
            {
                "status": "success",
                "message": msg,
                "event_id": event_id,
                "symbol": raw_symbol,
                "normalized_symbol": symbol,
                "action": action,
                "price_source": price_source,
                "order": order.to_dict(),
                "alert_id": alert_record.id,
            },
            200,
        )

    except PortfolioError as exc:
        db.session.rollback()
        rejected_alert = TradingViewAlert(
            event_id=event_id,
            symbol=symbol,
            action=action,
            price=exec_price,
            exec_price_source=price_source,
            strategy=strategy,
            interval=interval,
            alert_timestamp=alert_ts_raw,
            is_simulated=is_simulated,
            status="REJECTED",
            status_message=str(exc),
            raw_payload_json=json.dumps(safe_payload),
        )
        db.session.add(rejected_alert)
        db.session.commit()
        return (
            {
                "status": "rejected",
                "message": str(exc),
                "event_id": event_id,
                "symbol": raw_symbol,
                "action": action,
            },
            422,
        )
