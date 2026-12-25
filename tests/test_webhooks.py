"""Unit and integration tests for TradingView webhook validation, duplicate guard, and trades."""

from datetime import datetime, timedelta, timezone


def _now_iso():
    return datetime.now(timezone.utc).isoformat()


def test_webhook_buy_sell_and_duplicate_protection(client):
    buy_payload = {
        "event_id": "TV-TEST-001",
        "symbol": "NSE:RELIANCE",
        "action": "BUY",
        "price": 1000.0,
        "quantity": 10,
        "strategy": "EMA_Crossover",
        "timestamp": _now_iso(),
        "interval": "15",
    }
    resp = client.post("/api/webhook/tradingview", json=buy_payload)
    assert resp.status_code == 200
    assert resp.get_json()["normalized_symbol"] == "RELIANCE.NS"

    # Duplicate event_id rejected with 409
    dup_resp = client.post("/api/webhook/tradingview", json=buy_payload)
    assert dup_resp.status_code == 409
    assert dup_resp.get_json()["status"] == "duplicate"

    # Valid SELL at 1100
    sell_payload = {
        "event_id": "TV-TEST-002",
        "symbol": "NSE:RELIANCE",
        "action": "SELL",
        "price": 1100.0,
        "strategy": "EMA_Crossover",
        "timestamp": _now_iso(),
        "interval": "15",
    }
    sell_resp = client.post("/api/webhook/tradingview", json=sell_payload)
    assert sell_resp.status_code == 200
    assert "Net PnL" in sell_resp.get_json()["message"]

    alerts = client.get("/api/alerts").get_json()["alerts"]
    assert len(alerts) == 2


def test_webhook_validation_errors_and_stale_timestamp(client):
    # Invalid JSON
    r1 = client.post("/api/webhook/tradingview", data="not-json", content_type="application/json")
    assert r1.status_code == 400

    # Missing fields
    r2 = client.post("/api/webhook/tradingview", json={"symbol": "AAPL"})
    assert r2.status_code == 400

    # Invalid negative price
    r3 = client.post(
        "/api/webhook/tradingview",
        json={"event_id": "BAD-PX", "symbol": "AAPL", "action": "BUY", "price": -10, "timestamp": _now_iso()},
    )
    assert r3.status_code == 400

    # Unsupported action
    r4 = client.post(
        "/api/webhook/tradingview",
        json={"event_id": "BAD-ACT", "symbol": "AAPL", "action": "HOLD", "price": 100, "timestamp": _now_iso()},
    )
    assert r4.status_code == 400

    # Stale timestamp (older than 300s default)
    old_ts = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
    r5 = client.post(
        "/api/webhook/tradingview",
        json={"event_id": "STALE-1", "symbol": "AAPL", "action": "BUY", "price": 100, "timestamp": old_ts},
    )
    assert r5.status_code == 400
    assert r5.get_json()["status"] == "rejected"


def test_webhook_secret_enforcement(app, client):
    app.config["WEBHOOK_SECRET"] = "top-secret-token"
    payload = {
        "event_id": "SEC-1",
        "symbol": "AAPL",
        "action": "BUY",
        "price": 150.0,
        "timestamp": _now_iso(),
    }
    unauth = client.post("/api/webhook/tradingview", json=payload)
    assert unauth.status_code == 401

    auth = client.post(
        "/api/webhook/tradingview",
        json=payload,
        headers={"X-Webhook-Secret": "top-secret-token"},
    )
    assert auth.status_code == 200
