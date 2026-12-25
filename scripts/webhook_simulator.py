"""Local TradingView Webhook Simulator CLI for offline testing and demos.

Demonstrates end-to-end webhook processing by sending HTTP POST requests
to the exact same Flask endpoint (`/api/webhook/tradingview`) used by TradingView.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import uuid
import requests


DEFAULT_URL = "http://127.0.0.1:5000/api/webhook/tradingview"


def build_payload(
    symbol: str,
    action: str,
    price: float,
    strategy: str = "EMA_Crossover",
    interval: str = "15",
    event_id: str | None = None,
    quantity: float | None = None,
    timestamp: str | None = None,
) -> dict:
    ts = timestamp or datetime.now(timezone.utc).isoformat()
    eid = event_id or f"SIM-{symbol.replace(':', '-')}-{action.upper()}-{uuid.uuid4().hex[:8]}"
    payload = {
        "event_id": eid,
        "symbol": symbol,
        "action": action.upper(),
        "price": price,
        "strategy": strategy,
        "timestamp": ts,
        "interval": interval,
        "is_simulated": True,
    }
    if quantity is not None:
        payload["quantity"] = quantity
    return payload


def send_webhook(url: str, payload: dict, secret: str = "") -> tuple[int, dict]:
    headers = {"Content-Type": "application/json"}
    if secret:
        headers["X-Webhook-Secret"] = secret
    resp = requests.post(url, json=payload, headers=headers, timeout=10)
    try:
        body = resp.json()
    except Exception:
        body = {"raw_text": resp.text}
    return resp.status_code, body


def run_demo_scenario(url: str, secret: str = "") -> None:
    """Run the complete simulated BUY -> SELL -> Duplicate -> Invalid demo."""
    print("=== AlgoTrade Local Webhook Simulator Demo ===\n")

    buy_payload = build_payload("NSE:RELIANCE", "BUY", 1000.0, quantity=10)
    print("1) Sending simulated BUY alert (10 shares @ 1000.00)...")
    code, res = send_webhook(url, buy_payload, secret)
    print(f"   HTTP {code}: {json.dumps(res, indent=2)}\n")

    sell_payload = build_payload("NSE:RELIANCE", "SELL", 1100.0, quantity=10)
    print("2) Sending simulated SELL alert (10 shares @ 1100.00)...")
    code, res = send_webhook(url, sell_payload, secret)
    print(f"   HTTP {code}: {json.dumps(res, indent=2)}\n")

    print("3) Resending BUY payload to verify duplicate event_id protection...")
    code, res = send_webhook(url, buy_payload, secret)
    print(f"   HTTP {code}: {json.dumps(res, indent=2)}\n")

    print("4) Sending invalid negative-price payload to verify validation...")
    bad_payload = build_payload("NSE:RELIANCE", "BUY", -50.0)
    code, res = send_webhook(url, bad_payload, secret)
    print(f"   HTTP {code}: {json.dumps(res, indent=2)}\n")


def main() -> None:
    parser = argparse.ArgumentParser(description="AlgoTrade TradingView Webhook Simulator")
    parser.add_argument("--url", default=DEFAULT_URL, help="Webhook endpoint URL")
    parser.add_argument("--symbol", default="NSE:RELIANCE", help="TradingView symbol (e.g. NSE:RELIANCE, AAPL)")
    parser.add_argument("--action", choices=["BUY", "SELL"], default="BUY", help="Order action")
    parser.add_argument("--price", type=float, default=1450.50, help="Simulated execution price")
    parser.add_argument("--quantity", type=float, default=None, help="Optional share/coin quantity")
    parser.add_argument("--strategy", default="EMA_Crossover", help="Strategy name")
    parser.add_argument("--interval", default="15", help="Candle timeframe")
    parser.add_argument("--event-id", default=None, help="Optional explicit event_id (to test duplicates)")
    parser.add_argument("--secret", default="", help="Optional webhook secret")
    parser.add_argument("--demo", action="store_true", help="Run full multi-step demonstration scenario")
    args = parser.parse_args()

    if args.demo:
        run_demo_scenario(args.url, args.secret)
        return

    payload = build_payload(
        symbol=args.symbol,
        action=args.action,
        price=args.price,
        strategy=args.strategy,
        interval=args.interval,
        event_id=args.event_id,
        quantity=args.quantity,
    )
    print("Sending payload:\n", json.dumps(payload, indent=2))
    code, res = send_webhook(args.url, payload, args.secret)
    print(f"\nResponse (HTTP {code}):\n", json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
