"""Unit tests for Groww authentication, instrument resolution, market calendar, and feed."""

from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch

import pytest
import pytz

from services.authentication import ConnectionState, GrowwAuthError, auth_manager
from services.groww_service import GrowwMarketService, is_indian_market_open
from services.instrument_service import InstrumentError, InstrumentService
from services.market_feed import MarketFeedService

IST = pytz.timezone("Asia/Kolkata")


def test_missing_groww_credentials_handled_safely(app):
    with app.app_context():
        auth_manager._cached_token = ""
        res = GrowwMarketService().test_connection()
        assert res["ok"] is False
        assert res["state"] == ConnectionState.AUTH_REQUIRED


def test_expired_token_sets_token_expired_state(app):
    with app.app_context():
        app.config["GROWW_ACCESS_TOKEN"] = "expired-dummy-token"
        auth_manager._cached_token = ""
        mock_client = MagicMock()
        mock_client.get_quote.side_effect = RuntimeError("401 Unauthorized token expired")
        svc = GrowwMarketService(client_factory=lambda token: mock_client)
        res = svc.test_connection()
        assert res["ok"] is False
        assert res["state"] == ConnectionState.TOKEN_EXPIRED


def test_api_key_secret_token_exchange_and_quote_success(app):
    with app.app_context():
        app.config["GROWW_API_KEY"] = "dummy-key"
        app.config["GROWW_API_SECRET"] = "dummy-secret"
        auth_manager._cached_token = ""

        mock_client = MagicMock()
        mock_client.get_quote.return_value = {"last_price": 1450.25}

        with patch("growwapi.GrowwAPI.get_access_token", return_value="fresh-token-123") as tok_mock:
            svc = GrowwMarketService(client_factory=lambda token: mock_client)
            res = svc.test_connection()
            tok_mock.assert_called_once_with(api_key="dummy-key", secret="dummy-secret")
            assert res["ok"] is True
            assert res["sample_ltp"] == 1450.25
            assert res["state"] in (ConnectionState.CONNECTED, ConnectionState.MARKET_CLOSED)


def test_indian_market_hours_calendar():
    # Wednesday 10:30 IST -> Regular session open
    wed_open = IST.localize(datetime(2026, 12, 23, 10, 30, 0))
    assert is_indian_market_open(wed_open)["is_open"] is True

    # Wednesday 18:00 IST -> Closed
    wed_closed = IST.localize(datetime(2026, 12, 23, 18, 0, 0))
    assert is_indian_market_open(wed_closed)["is_open"] is False

    # Sunday 11:00 IST -> Weekend closed
    sun = IST.localize(datetime(2026, 12, 27, 11, 0, 0))
    assert is_indian_market_open(sun)["session"] == "WEEKEND"


def test_market_feed_dedup_out_of_order_and_stale_detection():
    feed = MarketFeedService(stale_seconds=5)
    t1 = IST.localize(datetime(2026, 12, 24, 10, 0, 1))
    t0 = IST.localize(datetime(2026, 12, 24, 9, 59, 50))

    assert feed.ingest_tick("RELIANCE", "NSE", 1400.0, t1) is True
    # Duplicate tick at exact timestamp and price rejected
    assert feed.ingest_tick("RELIANCE", "NSE", 1400.0, t1) is False
    # Out-of-order older tick rejected
    assert feed.ingest_tick("RELIANCE", "NSE", 1399.0, t0) is False

    # Simulate stale feed age
    feed._running = True
    feed._last_received_utc = feed._last_received_utc - 20
    assert feed.get_health_status()["state"] == ConnectionState.STALE_DATA


def test_instrument_watchlist_and_token_resolution(app):
    with app.app_context():
        app.config["GROWW_ACCESS_TOKEN"] = "valid-token"
        auth_manager._cached_token = ""

        # Watchlist add & remove
        InstrumentService.add_to_watchlist("TATAMOTORS", "NSE", "Auto")
        wl = InstrumentService.get_watchlist()
        assert any(item["symbol"] == "TATAMOTORS" for item in wl)
        assert InstrumentService.remove_from_watchlist("TATAMOTORS", "NSE") is True

        # Dynamic token resolution via Groww SDK mock
        with patch(
            "services.instrument_service.groww_service.resolve_instrument",
            return_value={"exchange_token": "2885", "groww_symbol": "NSE-RELIANCE", "name": "Reliance Industries"},
        ):
            resolved = InstrumentService.resolve_exchange_token("RELIANCE", "NSE")
            assert resolved["exchange_token"] == "2885"
            assert resolved["groww_symbol"] == "NSE-RELIANCE"
