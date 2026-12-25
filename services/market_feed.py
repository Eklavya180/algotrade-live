"""Shared GrowwFeed streaming client, producer-consumer queue, and health monitor."""

from __future__ import annotations

import logging
import os
import queue
import threading
import time
from datetime import datetime
from typing import Any, Callable

import pytz
from growwapi import GrowwFeed

from services.authentication import ConnectionState, GrowwAuthError, auth_manager
from services.groww_service import groww_service, is_indian_market_open
from services.instrument_service import InstrumentError, InstrumentService

logger = logging.getLogger(__name__)
IST = pytz.timezone("Asia/Kolkata")


class MarketTick:
    """Normalized market price event emitted by live feed or replay."""

    __slots__ = ("symbol", "exchange", "price", "timestamp", "volume", "source", "is_replay")

    def __init__(
        self,
        symbol: str,
        exchange: str,
        price: float,
        timestamp: datetime,
        volume: float | None = None,
        source: str = "groww_feed",
        is_replay: bool = False,
    ) -> None:
        self.symbol = symbol
        self.exchange = exchange
        self.price = float(price)
        self.timestamp = timestamp
        self.volume = volume
        self.source = source
        self.is_replay = is_replay

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "exchange": self.exchange,
            "price": round(self.price, 4),
            "timestamp": self.timestamp.isoformat(),
            "volume": self.volume,
            "source": self.source,
            "is_replay": self.is_replay,
        }


class MarketFeedService:
    """Centralized single-connection GrowwFeed manager using a thread-safe queue.

    - Shares one GrowwFeed connection across all subscribed instruments and all strategies.
    - Deduplicates identical ticks and discards out-of-order ticks.
    - Detects stale data and performs exponential backoff reconnection.
    - Prevents duplicate background feed workers during Flask debug reloads.
    """

    def __init__(self, stale_seconds: int = 15) -> None:
        self.event_queue: queue.Queue = queue.Queue(maxsize=5000)
        self._lock = threading.RLock()
        self._subscribed: dict[tuple[str, str], dict[str, Any]] = {}  # (symbol, exchange) -> instrument dict
        self._last_tick_meta: dict[tuple[str, str], tuple[datetime, float]] = {}
        self._latest_prices: dict[tuple[str, str], dict[str, Any]] = {}
        self._feed: GrowwFeed | None = None
        self._running = False
        self._worker_thread: threading.Thread | None = None
        self._listeners: list[Callable[[dict[str, Any]], None]] = []
        self._stale_seconds = stale_seconds
        self._last_received_utc: float | None = None
        self._reconnect_attempt = 0

    def add_listener(self, callback: Callable[[dict[str, Any]], None]) -> None:
        with self._lock:
            if callback not in self._listeners:
                self._listeners.append(callback)

    def remove_listener(self, callback: Callable[[dict[str, Any]], None]) -> None:
        with self._lock:
            if callback in self._listeners:
                self._listeners.remove(callback)

    def get_latest_price(self, symbol: str, exchange: str = "NSE") -> dict[str, Any] | None:
        with self._lock:
            return self._latest_prices.get((symbol.upper(), exchange.upper()))

    def get_health_status(self) -> dict[str, Any]:
        now = time.time()
        is_stale = (
            self._running
            and self._last_received_utc is not None
            and (now - self._last_received_utc) > self._stale_seconds
        )
        state = ConnectionState.STALE_DATA if is_stale else auth_manager.state
        return {
            "running": self._running,
            "state": state,
            "message": auth_manager.last_message,
            "subscribed_count": len(self._subscribed),
            "subscribed_symbols": [f"{ex}:{sym}" for (sym, ex) in self._subscribed.keys()],
            "last_received_age_sec": round(now - self._last_received_utc, 1) if self._last_received_utc else None,
            "is_stale": is_stale,
            "market_status": is_indian_market_open(),
        }

    def ingest_tick(
        self,
        symbol: str,
        exchange: str,
        price: float,
        timestamp: datetime,
        volume: float | None = None,
        source: str = "groww_feed",
        is_replay: bool = False,
    ) -> bool:
        """Validate, deduplicate, and enqueue a live or simulated market tick."""
        if price is None or price <= 0:
            return False

        sym = symbol.upper()
        exch = exchange.upper()
        if timestamp.tzinfo is None:
            ts_ist = IST.localize(timestamp)
        else:
            ts_ist = timestamp.astimezone(IST)
        ts_naive = ts_ist.replace(tzinfo=None)

        key = (sym, exch)
        with self._lock:
            prev = self._last_tick_meta.get(key)
            if prev is not None:
                prev_ts, prev_px = prev
                # Reject out-of-order ticks and exact duplicates
                if ts_naive < prev_ts:
                    return False
                if ts_naive == prev_ts and abs(float(price) - prev_px) < 1e-9:
                    return False

            self._last_tick_meta[key] = (ts_naive, float(price))
            self._last_received_utc = time.time()
            tick_dict = {
                "symbol": sym,
                "exchange": exch,
                "price": round(float(price), 4),
                "timestamp": ts_ist.isoformat(),
                "volume": volume,
                "source": source,
                "is_replay": is_replay,
            }
            self._latest_prices[key] = tick_dict

        try:
            self.event_queue.put_nowait(("tick", tick_dict))
        except queue.Full:
            # Drop oldest tick if queue saturated so producer callback never blocks
            try:
                self.event_queue.get_nowait()
                self.event_queue.put_nowait(("tick", tick_dict))
            except queue.Empty:
                pass
        return True

    def subscribe(self, symbol: str, exchange: str = "NSE") -> dict[str, Any]:
        """Resolve exchange token and subscribe to GrowwFeed LTP updates."""
        sym = symbol.upper()
        exch = exchange.upper()
        key = (sym, exch)
        with self._lock:
            if key in self._subscribed:
                return self._subscribed[key]

        inst_info = InstrumentService.resolve_exchange_token(sym, exch)
        with self._lock:
            self._subscribed[key] = inst_info

        if self._feed is not None and self._running:
            self._subscribe_on_sdk([inst_info])
        return inst_info

    def unsubscribe(self, symbol: str, exchange: str = "NSE") -> bool:
        key = (symbol.upper(), exchange.upper())
        with self._lock:
            inst_info = self._subscribed.pop(key, None)
        if not inst_info:
            return False
        if self._feed is not None:
            try:
                self._feed.unsubscribe_ltp([
                    {
                        "exchange": inst_info["exchange"],
                        "segment": "CASH",
                        "exchange_token": inst_info["exchange_token"],
                    }
                ])
            except Exception as exc:
                logger.debug("GrowwFeed unsubscribe error: %s", type(exc).__name__)
        return True

    def _subscribe_on_sdk(self, items: list[dict[str, Any]]) -> None:
        if not self._feed or not items:
            return
        payload = [
            {
                "exchange": it["exchange"],
                "segment": "CASH",
                "exchange_token": it["exchange_token"],
            }
            for it in items
        ]
        self._feed.subscribe_ltp(payload, on_data_received=self._on_groww_callback)

    def _on_groww_callback(self) -> None:
        """Lightweight GrowwFeed callback: extracts LTPs and pushes to thread-safe queue."""
        if not self._feed:
            return
        try:
            ltp_map = self._feed.get_ltp() or {}
            now_ist = datetime.now(IST)
            with self._lock:
                subs = list(self._subscribed.items())
            for (sym, exch), inst in subs:
                token = str(inst.get("exchange_token", ""))
                # GrowwFeed LTP dict can be keyed by exchange/segment/token
                px = self._find_ltp_value(ltp_map, exch, token, sym)
                if px is not None:
                    self.ingest_tick(sym, exch, px, now_ist, volume=None, source="groww_feed")
        except Exception as exc:
            logger.debug("GrowwFeed callback extraction error: %s", type(exc).__name__)

    @staticmethod
    def _find_ltp_value(ltp_map: dict[str, Any], exchange: str, token: str, symbol: str) -> float | None:
        """Extract LTP defensively across nested or flat GrowwFeed LTP dictionary formats."""
        if not isinstance(ltp_map, dict):
            return None
        # Flat lookup by token or symbol
        for candidate in (token, f"{exchange}_{symbol}", f"{exchange}:{token}", symbol):
            if candidate in ltp_map and isinstance(ltp_map[candidate], (int, float)):
                return float(ltp_map[candidate])
            if candidate in ltp_map and isinstance(ltp_map[candidate], dict):
                val = ltp_map[candidate].get("ltp") or ltp_map[candidate].get("last_price")
                if val is not None:
                    return float(val)
        # Nested lookup: {exchange: {segment: {token: {ltp: ...}}}}
        exch_node = ltp_map.get(exchange)
        if isinstance(exch_node, dict):
            for seg_node in exch_node.values():
                if isinstance(seg_node, dict) and token in seg_node:
                    entry = seg_node[token]
                    if isinstance(entry, dict):
                        val = entry.get("ltp") or entry.get("last_price")
                        if val is not None:
                            return float(val)
                    elif isinstance(entry, (int, float)):
                        return float(entry)
        return None

    def start(self) -> bool:
        """Start the single shared GrowwFeed connection worker if not already running."""
        # Guard against Flask Werkzeug reloader parent process spawning duplicate feed workers
        if os.environ.get("WERKZEUG_RUN_MAIN") == "false":
            return False

        with self._lock:
            if self._running:
                return True
            if not auth_manager.has_credentials():
                auth_manager.mark_state(
                    ConnectionState.AUTH_REQUIRED,
                    "Groww credentials not configured. Live feed cannot start.",
                )
                return False
            self._running = True
            self._worker_thread = threading.Thread(
                target=self._run_feed_loop, name="GrowwFeedWorker", daemon=True
            )
            self._worker_thread.start()
            return True

    def stop(self) -> None:
        with self._lock:
            self._running = False
            self._feed = None
            auth_manager.mark_state(ConnectionState.DISCONNECTED, "Groww feed stopped.")

    def _run_feed_loop(self) -> None:
        """Reconnect loop with exponential backoff (2s up to 60s)."""
        while self._running:
            try:
                client = groww_service.get_client()
                self._feed = GrowwFeed(client)
                with self._lock:
                    items = list(self._subscribed.values())
                if items:
                    self._subscribe_on_sdk(items)
                self._reconnect_attempt = 0
                mkt = is_indian_market_open()
                if mkt["is_open"]:
                    auth_manager.mark_connected("GrowwFeed streaming connected.")
                else:
                    auth_manager.mark_state(
                        ConnectionState.MARKET_CLOSED,
                        f"GrowwFeed connected ({mkt['reason']}).",
                    )
                self._feed.consume()
            except GrowwAuthError as exc:
                auth_manager.mark_token_expired(str(exc))
                self._running = False
                break
            except Exception as exc:
                if not self._running:
                    break
                self._reconnect_attempt += 1
                backoff = min(60, 2 ** self._reconnect_attempt)
                auth_manager.mark_state(
                    ConnectionState.RECONNECTING,
                    f"Feed disconnected ({type(exc).__name__}). Reconnecting in {backoff}s...",
                )
                time.sleep(backoff)


market_feed = MarketFeedService()
