"""Groww API authentication, credential lifecycle, and connection state management."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from flask import current_app

logger = logging.getLogger(__name__)


class ConnectionState:
    CONNECTED = "Connected"
    DISCONNECTED = "Disconnected"
    AUTHENTICATING = "Authenticating"
    AUTH_REQUIRED = "Authentication Required"
    TOKEN_EXPIRED = "Token Expired"
    MARKET_CLOSED = "Market Closed"
    RECONNECTING = "Reconnecting"
    STALE_DATA = "Stale Data"
    API_ERROR = "API Error"


class GrowwAuthError(Exception):
    """Raised when Groww credentials are missing, invalid, or expired."""


class GrowwAuthManager:
    """Manages Groww API token acquisition and connection states safely.

    Never logs or exposes API keys, secrets, or access tokens to frontend code.
    """

    def __init__(self) -> None:
        self.state: str = ConnectionState.DISCONNECTED
        self.last_message: str = "Not connected"
        self.last_checked_at: datetime | None = None
        self._cached_token: str = ""
        self._token_source: str = "NONE"  # ACCESS_TOKEN / API_KEY_SECRET / NONE

    def has_credentials(self) -> bool:
        cfg = current_app.config
        return bool(
            cfg.get("GROWW_ACCESS_TOKEN")
            or (cfg.get("GROWW_API_KEY") and cfg.get("GROWW_API_SECRET"))
        )

    def get_credential_summary(self) -> dict[str, Any]:
        """Return safe non-secret credential availability flags for UI/status."""
        cfg = current_app.config
        has_token = bool(cfg.get("GROWW_ACCESS_TOKEN") or self._cached_token)
        has_key_pair = bool(cfg.get("GROWW_API_KEY") and cfg.get("GROWW_API_SECRET"))
        return {
            "has_access_token": has_token,
            "has_api_key_secret": has_key_pair,
            "credentials_configured": has_token or has_key_pair,
            "token_source": self._token_source,
            "state": self.state,
            "message": self.last_message,
            "last_checked_at": self.last_checked_at.isoformat() if self.last_checked_at else None,
        }

    def resolve_access_token(self, force_refresh: bool = False) -> str:
        """Obtain a valid Groww bearer token via .env access token or API key + secret."""
        from growwapi import GrowwAPI

        cfg = current_app.config
        direct_token = (cfg.get("GROWW_ACCESS_TOKEN") or "").strip()
        api_key = (cfg.get("GROWW_API_KEY") or "").strip()
        api_secret = (cfg.get("GROWW_API_SECRET") or "").strip()

        if self._cached_token and not force_refresh:
            return self._cached_token

        if direct_token and not force_refresh:
            self._cached_token = direct_token
            self._token_source = "ACCESS_TOKEN"
            return direct_token

        if api_key and api_secret:
            self.state = ConnectionState.AUTHENTICATING
            try:
                token = GrowwAPI.get_access_token(api_key=api_key, secret=api_secret)
                if not token or not isinstance(token, str):
                    raise GrowwAuthError("Groww get_access_token returned an empty token.")
                self._cached_token = token
                self._token_source = "API_KEY_SECRET"
                return token
            except Exception as exc:
                self.state = ConnectionState.API_ERROR
                self.last_message = "Groww token generation failed. Verify API key/secret and daily approval."
                logger.warning("Groww authentication error (credentials redacted): %s", type(exc).__name__)
                raise GrowwAuthError(self.last_message) from exc

        if direct_token:
            self._cached_token = direct_token
            self._token_source = "ACCESS_TOKEN"
            return direct_token

        self.state = ConnectionState.AUTH_REQUIRED
        self.last_message = "Groww API credentials not configured in .env."
        raise GrowwAuthError(self.last_message)

    def mark_token_expired(self, detail: str = "Groww access token expired or unauthorized.") -> None:
        self._cached_token = ""
        self.state = ConnectionState.TOKEN_EXPIRED
        self.last_message = detail
        self.last_checked_at = datetime.now(timezone.utc)

    def mark_connected(self, detail: str = "Groww market data API authenticated.") -> None:
        self.state = ConnectionState.CONNECTED
        self.last_message = detail
        self.last_checked_at = datetime.now(timezone.utc)

    def mark_state(self, state: str, detail: str) -> None:
        self.state = state
        self.last_message = detail
        self.last_checked_at = datetime.now(timezone.utc)


auth_manager = GrowwAuthManager()
