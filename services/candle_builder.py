"""Real-time exchange-aligned OHLC candlestick aggregator."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

import pytz

IST = pytz.timezone("Asia/Kolkata")

TIMEFRAME_SECONDS = {
    "1m": 60,
    "3m": 180,
    "5m": 300,
    "15m": 900,
    "30m": 1800,
    "1h": 3600,
}


def align_candle_bucket(ts: datetime, timeframe: str) -> datetime:
    """Align an IST timestamp to NSE exchange-session candle boundaries (anchored at 09:15 IST).

    For example, for 15m timeframe on NSE:
      09:15:00 - 09:29:59 -> 09:15:00
      09:30:00 - 09:44:59 -> 09:30:00
    """
    secs = TIMEFRAME_SECONDS.get(timeframe)
    if not secs:
        raise ValueError(f"Unsupported real-time timeframe: '{timeframe}'.")

    if ts.tzinfo is None:
        dt_ist = IST.localize(ts)
    else:
        dt_ist = ts.astimezone(IST)

    # Anchor at 09:15:00 IST on that calendar day
    anchor = dt_ist.replace(hour=9, minute=15, second=0, microsecond=0)
    delta_secs = int((dt_ist - anchor).total_seconds())
    bucket_idx = delta_secs // secs
    aligned = anchor + timedelta(seconds=bucket_idx * secs)
    return aligned.replace(tzinfo=None)


class CandleBuilder:
    """Aggregates sequential market price updates into OHLC candles per symbol & timeframe.

    - Open  = first observed price in interval
    - High  = highest observed price in interval
    - Low   = lowest observed price in interval
    - Close = last observed price in interval
    - Volume is kept as None when incoming ticks do not include reliable exchange volume
      (never synthesizes fake volume from LTP updates).
    - Prevents overlap with warm-up historical candles via `last_historical_ts`.
    """

    def __init__(self, timeframe: str = "1m") -> None:
        if timeframe not in TIMEFRAME_SECONDS:
            raise ValueError(f"Unsupported timeframe '{timeframe}'.")
        self.timeframe = timeframe
        self._active: dict[str, dict[str, Any]] = {}
        self._last_finalized_ts: dict[str, datetime] = {}

    def seed_last_historical_timestamp(self, symbol: str, ts: datetime | str) -> None:
        """Prevent live candle builder from emitting candles overlapping warm-up history."""
        dt = datetime.fromisoformat(ts) if isinstance(ts, str) else ts
        if dt.tzinfo is not None:
            dt = dt.astimezone(IST).replace(tzinfo=None)
        self._last_finalized_ts[symbol.upper()] = dt

    def get_forming_candle(self, symbol: str) -> dict[str, Any] | None:
        c = self._active.get(symbol.upper())
        return dict(c) if c else None

    def process_tick(
        self,
        symbol: str,
        exchange: str,
        price: float,
        timestamp: datetime | str,
        volume: float | None = None,
        source: str = "groww_feed",
    ) -> tuple[dict[str, Any] | None, dict[str, Any]]:
        """Ingest a price tick and return `(finalized_candle_or_None, forming_candle)`.

        When `timestamp` advances past the active candle's bucket, the prior candle is
        finalized exactly once and returned as the first tuple element.
        """
        sym = symbol.upper()
        dt = datetime.fromisoformat(timestamp) if isinstance(timestamp, str) else timestamp
        bucket_dt = align_candle_bucket(dt, self.timeframe)

        last_hist = self._last_finalized_ts.get(sym)
        if last_hist is not None and bucket_dt <= last_hist:
            # Skip historical overlap candle
            return None, self._active.get(sym) or {
                "symbol": sym,
                "exchange": exchange.upper(),
                "timeframe": self.timeframe,
                "timestamp": bucket_dt.isoformat(),
                "open": float(price),
                "high": float(price),
                "low": float(price),
                "close": float(price),
                "volume": volume,
                "source": source,
                "is_complete": False,
            }

        cur = self._active.get(sym)
        finalized: dict[str, Any] | None = None

        if cur is None:
            self._active[sym] = self._new_candle(sym, exchange, bucket_dt, price, volume, source)
            return None, dict(self._active[sym])

        cur_dt = datetime.fromisoformat(cur["timestamp"])
        if bucket_dt > cur_dt:
            # Finalize completed candle exactly once
            cur["is_complete"] = True
            finalized = dict(cur)
            self._last_finalized_ts[sym] = cur_dt
            self._active[sym] = self._new_candle(sym, exchange, bucket_dt, price, volume, source)
            return finalized, dict(self._active[sym])

        if bucket_dt < cur_dt:
            # Out-of-order older tick ignored
            return None, dict(cur)

        # Update current forming candle in real time
        px = float(price)
        cur["high"] = max(cur["high"], px)
        cur["low"] = min(cur["low"], px)
        cur["close"] = px
        if volume is not None:
            cur["volume"] = (cur["volume"] or 0.0) + float(volume)
        return None, dict(cur)

    def flush(self, symbol: str) -> dict[str, Any] | None:
        """Force-finalize the currently forming candle (used on session stop/replay end)."""
        sym = symbol.upper()
        cur = self._active.pop(sym, None)
        if cur is None:
            return None
        cur["is_complete"] = True
        self._last_finalized_ts[sym] = datetime.fromisoformat(cur["timestamp"])
        return cur

    def _new_candle(
        self,
        symbol: str,
        exchange: str,
        bucket_dt: datetime,
        price: float,
        volume: float | None,
        source: str,
    ) -> dict[str, Any]:
        px = float(price)
        return {
            "symbol": symbol,
            "exchange": exchange.upper(),
            "timeframe": self.timeframe,
            "timestamp": bucket_dt.isoformat(),
            "open": round(px, 4),
            "high": round(px, 4),
            "low": round(px, 4),
            "close": round(px, 4),
            "volume": round(float(volume), 2) if volume is not None else None,
            "source": source,
            "is_complete": False,
        }
