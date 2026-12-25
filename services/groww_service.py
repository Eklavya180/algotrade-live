"""Official Groww Python SDK market-data-only wrapper.

STRICT POLICY:
- Uses Groww ONLY as a market data provider (instruments, quotes, LTP, historical candles, GrowwFeed).
- NEVER calls place_order, modify_order, cancel_order, create_smart_order,
  get_holdings_for_user, get_positions_for_user, or get_available_margin_details.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

import pandas as pd
import pytz
from growwapi import GrowwAPI

from services.authentication import ConnectionState, GrowwAuthError, auth_manager

logger = logging.getLogger(__name__)
IST = pytz.timezone("Asia/Kolkata")

TIMEFRAME_TO_GROWW_INTERVAL = {
    "1m": GrowwAPI.CANDLE_INTERVAL_MIN_1,
    "3m": GrowwAPI.CANDLE_INTERVAL_MIN_3,
    "5m": GrowwAPI.CANDLE_INTERVAL_MIN_5,
    "15m": GrowwAPI.CANDLE_INTERVAL_MIN_15,
    "30m": GrowwAPI.CANDLE_INTERVAL_MIN_30,
    "1h": GrowwAPI.CANDLE_INTERVAL_HOUR_1,
    "1d": GrowwAPI.CANDLE_INTERVAL_DAY,
    "1wk": GrowwAPI.CANDLE_INTERVAL_WEEK,
    "1mo": GrowwAPI.CANDLE_INTERVAL_MONTH,
}


class GrowwServiceError(Exception):
    """Raised when a Groww market data request fails."""


def is_indian_market_open(now_ist: datetime | None = None) -> dict[str, Any]:
    """Check NSE/BSE regular equity session hours (09:15 - 15:30 IST, Mon-Fri).

    Also checks configurable holiday list in yyyy-MM-dd format if needed.
    """
    dt = now_ist or datetime.now(IST)
    if dt.tzinfo is None:
        dt = IST.localize(dt)
    else:
        dt = dt.astimezone(IST)

    # Known NSE major fixed/configured holidays can be extended here
    configured_holidays: set[str] = set()
    date_str = dt.strftime("%Y-%m-%d")

    if date_str in configured_holidays:
        return {"is_open": False, "session": "HOLIDAY", "ist_time": dt.isoformat(), "reason": "Exchange Holiday"}
    if dt.weekday() >= 5:
        return {"is_open": False, "session": "WEEKEND", "ist_time": dt.isoformat(), "reason": "Weekend (Market Closed)"}

    minutes = dt.hour * 60 + dt.minute
    open_min = 9 * 60 + 15
    close_min = 15 * 60 + 30
    pre_open_min = 9 * 60

    if open_min <= minutes <= close_min:
        return {"is_open": True, "session": "REGULAR", "ist_time": dt.isoformat(), "reason": "Regular NSE/BSE Session"}
    if pre_open_min <= minutes < open_min:
        return {"is_open": False, "session": "PRE_OPEN", "ist_time": dt.isoformat(), "reason": "Pre-Open Session"}
    return {"is_open": False, "session": "CLOSED", "ist_time": dt.isoformat(), "reason": "Outside Market Hours (09:15–15:30 IST)"}


class GrowwMarketService:
    """Safe read-only market data facade over the official GrowwAPI client."""

    def __init__(self, client_factory=None) -> None:
        self._client: GrowwAPI | None = None
        self._client_factory = client_factory or (lambda token: GrowwAPI(token))

    def get_client(self, force_refresh: bool = False) -> GrowwAPI:
        token = auth_manager.resolve_access_token(force_refresh=force_refresh)
        if self._client is None or force_refresh:
            self._client = self._client_factory(token)
        return self._client

    def test_connection(self) -> dict[str, Any]:
        """Safely test Groww market data authentication using a read-only quote call."""
        market_status = is_indian_market_open()
        if not auth_manager.has_credentials():
            auth_manager.mark_state(
                ConnectionState.AUTH_REQUIRED,
                "Groww credentials are not set in .env. Live feed unavailable; use Market Replay or Backtesting.",
            )
            return {
                "ok": False,
                "state": auth_manager.state,
                "message": auth_manager.last_message,
                "market_status": market_status,
            }

        try:
            client = self.get_client()
            # Perform a lightweight read-only quote check on RELIANCE NSE CASH
            quote = client.get_quote(
                trading_symbol="RELIANCE",
                exchange=GrowwAPI.EXCHANGE_NSE,
                segment=GrowwAPI.SEGMENT_CASH,
                timeout=10,
            )
            ltp = self._extract_ltp_from_quote(quote)
            if not market_status["is_open"]:
                auth_manager.mark_state(
                    ConnectionState.MARKET_CLOSED,
                    f"Authenticated with Groww API. Market currently closed ({market_status['reason']}).",
                )
            else:
                auth_manager.mark_connected("Authenticated and connected to Groww market data API.")

            return {
                "ok": True,
                "state": auth_manager.state,
                "message": auth_manager.last_message,
                "sample_symbol": "RELIANCE",
                "sample_ltp": ltp,
                "market_status": market_status,
            }
        except GrowwAuthError as exc:
            return {
                "ok": False,
                "state": auth_manager.state,
                "message": str(exc),
                "market_status": market_status,
            }
        except Exception as exc:
            err_name = type(exc).__name__
            err_msg = str(exc)
            if "401" in err_msg or "unauthor" in err_msg.lower() or "token" in err_msg.lower():
                auth_manager.mark_token_expired("Groww access token expired or unauthorized. Renew token in .env.")
            else:
                auth_manager.mark_state(ConnectionState.API_ERROR, f"Groww API error ({err_name}).")
            logger.warning("Groww test_connection failed: %s", err_name)
            return {
                "ok": False,
                "state": auth_manager.state,
                "message": auth_manager.last_message,
                "market_status": market_status,
            }

    @staticmethod
    def _extract_ltp_from_quote(quote: dict[str, Any] | None) -> float | None:
        if not isinstance(quote, dict):
            return None
        for key in ("last_price", "ltp", "close", "last_traded_price"):
            if quote.get(key) is not None:
                try:
                    return float(quote[key])
                except (TypeError, ValueError):
                    pass
        return None

    def get_quote(self, symbol: str, exchange: str = "NSE") -> dict[str, Any]:
        """Fetch official quote details (OHLC, prev close, volume, LTP) from Groww."""
        client = self.get_client()
        exch = GrowwAPI.EXCHANGE_BSE if exchange.upper() == "BSE" else GrowwAPI.EXCHANGE_NSE
        try:
            raw = client.get_quote(
                trading_symbol=symbol.upper(),
                exchange=exch,
                segment=GrowwAPI.SEGMENT_CASH,
                timeout=10,
            )
            if not isinstance(raw, dict):
                raise GrowwServiceError("Unexpected quote response format from Groww.")
            ohlc = raw.get("ohlc") if isinstance(raw.get("ohlc"), dict) else {}
            return {
                "symbol": symbol.upper(),
                "exchange": exch,
                "ltp": self._extract_ltp_from_quote(raw),
                "open": ohlc.get("open", raw.get("open")),
                "high": ohlc.get("high", raw.get("high")),
                "low": ohlc.get("low", raw.get("low")),
                "close": ohlc.get("close", raw.get("close")),
                "prev_close": raw.get("prev_close") or ohlc.get("close"),
                "day_change": raw.get("day_change"),
                "day_change_perc": raw.get("day_change_perc"),
                "volume": raw.get("volume"),
                "timestamp": datetime.now(IST).isoformat(),
                "source": "groww_quote",
            }
        except Exception as exc:
            raise GrowwServiceError(f"Failed to fetch Groww quote for {symbol}: {type(exc).__name__}") from exc

    def get_ltp(self, symbol: str, exchange: str = "NSE") -> float | None:
        """Fetch latest traded price via Groww LTP endpoint."""
        client = self.get_client()
        key = f"{exchange.upper()}_{symbol.upper()}"
        try:
            resp = client.get_ltp(exchange_trading_symbols=(key,), segment=GrowwAPI.SEGMENT_CASH, timeout=8)
            if isinstance(resp, dict) and key in resp and resp[key] is not None:
                return float(resp[key])
        except Exception as exc:
            logger.debug("Groww get_ltp failed for %s: %s", key, type(exc).__name__)
        return None

    def get_all_instruments_df(self) -> pd.DataFrame:
        """Fetch Groww official instrument master DataFrame."""
        client = self.get_client()
        return client.get_all_instruments()

    def resolve_instrument(self, symbol: str, exchange: str = "NSE") -> dict[str, Any]:
        """Resolve exchange token and groww_symbol using official Groww instrument master."""
        client = self.get_client()
        exch = GrowwAPI.EXCHANGE_BSE if exchange.upper() == "BSE" else GrowwAPI.EXCHANGE_NSE
        return client.get_instrument_by_exchange_and_trading_symbol(
            exchange=exch,
            trading_symbol=symbol.upper(),
        )

    def get_historical_candles(
        self,
        symbol: str,
        exchange: str,
        start_time: str,
        end_time: str,
        timeframe: str = "1m",
    ) -> pd.DataFrame:
        """Fetch historical OHLCV candles using Groww's get_historical_candles API."""
        interval = TIMEFRAME_TO_GROWW_INTERVAL.get(timeframe)
        if not interval:
            raise GrowwServiceError(f"Unsupported Groww candle interval: '{timeframe}'.")

        client = self.get_client()
        exch = GrowwAPI.EXCHANGE_BSE if exchange.upper() == "BSE" else GrowwAPI.EXCHANGE_NSE
        groww_sym = f"{exch}-{symbol.upper()}"
        try:
            resp = client.get_historical_candles(
                exchange=exch,
                segment=GrowwAPI.SEGMENT_CASH,
                groww_symbol=groww_sym,
                start_time=start_time,
                end_time=end_time,
                candle_interval=interval,
                timeout=15,
            )
        except Exception as exc:
            raise GrowwServiceError(
                f"Groww get_historical_candles failed for {groww_sym}: {type(exc).__name__}"
            ) from exc

        candles_raw = resp.get("candles") if isinstance(resp, dict) else None
        if not candles_raw:
            raise GrowwServiceError(f"No Groww historical candles returned for {groww_sym}.")

        # Groww candles format: [[epoch_or_iso, open, high, low, close, volume, ...], ...]
        rows = []
        for item in candles_raw:
            if isinstance(item, (list, tuple)) and len(item) >= 5:
                ts_val = item[0]
                if isinstance(ts_val, (int, float)):
                    # Handle seconds vs milliseconds epoch
                    sec = ts_val / 1000.0 if ts_val > 1e12 else float(ts_val)
                    dt = datetime.fromtimestamp(sec, tz=IST).replace(tzinfo=None)
                else:
                    dt = pd.to_datetime(ts_val).to_pydatetime().replace(tzinfo=None)
                rows.append(
                    {
                        "Date": dt,
                        "Open": float(item[1]),
                        "High": float(item[2]),
                        "Low": float(item[3]),
                        "Close": float(item[4]),
                        "Volume": float(item[5]) if len(item) > 5 and item[5] is not None else 0.0,
                    }
                )
            elif isinstance(item, dict):
                dt = pd.to_datetime(item.get("timestamp") or item.get("time")).to_pydatetime().replace(tzinfo=None)
                rows.append(
                    {
                        "Date": dt,
                        "Open": float(item["open"]),
                        "High": float(item["high"]),
                        "Low": float(item["low"]),
                        "Close": float(item["close"]),
                        "Volume": float(item.get("volume") or 0.0),
                    }
                )

        if not rows:
            raise GrowwServiceError(f"Unable to parse Groww historical candles for {groww_sym}.")

        df = pd.DataFrame(rows).sort_values("Date").drop_duplicates(subset=["Date"]).reset_index(drop=True)
        return df


groww_service = GrowwMarketService()
