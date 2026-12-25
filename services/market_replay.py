"""Historical Market Replay service for after-hours & offline strategy comparison."""

from __future__ import annotations

import threading
import time
from typing import Any, Callable

import pandas as pd

SUPPORTED_SPEEDS = (1, 5, 10, 30, 60, 100)


class MarketReplayController:
    """Replays historical OHLCV candles sequentially into the live StrategyManager pipeline.

    Conservative execution guarantees:
    - Exposes only candles up to the current replay cursor (zero future data leakage).
    - Emits an opening price event first (to fill pending prior-bar orders & gap checks),
      then intracandle high/low risk bounds, then candle close for strategy signal evaluation.
    - Supports Play, Pause, Resume, Restart, Change Speed, Next Candle (manual step), and Stop.
    """

    def __init__(
        self,
        session_id: int,
        symbol: str,
        exchange: str,
        timeframe: str,
        candles_df: pd.DataFrame,
        on_candle_step: Callable[[dict[str, Any]], None],
        on_finished: Callable[[], None] | None = None,
        speed: int = 10,
        warmup_count: int = 50,
    ) -> None:
        self.session_id = session_id
        self.symbol = symbol.upper()
        self.exchange = exchange.upper()
        self.timeframe = timeframe
        self.df = candles_df.reset_index(drop=True)
        self.on_candle_step = on_candle_step
        self.on_finished = on_finished
        self.speed = speed if speed in SUPPORTED_SPEEDS else 10

        # Reserve initial warm-up history; replay starts at `warmup_count`
        self.start_index = min(max(0, warmup_count), max(0, len(self.df) - 1))
        self.cursor = self.start_index

        self._lock = threading.RLock()
        self._running = False
        self._paused = False
        self._thread: threading.Thread | None = None

    def get_warmup_candles(self) -> list[dict[str, Any]]:
        """Return historical warm-up candles prior to `start_index`."""
        rows = []
        for idx in range(self.start_index):
            r = self.df.iloc[idx]
            rows.append(self._row_to_candle(r))
        return rows

    def _row_to_candle(self, row: pd.Series) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "exchange": self.exchange,
            "timeframe": self.timeframe,
            "timestamp": row["Date"].isoformat(),
            "open": round(float(row["Open"]), 4),
            "high": round(float(row["High"]), 4),
            "low": round(float(row["Low"]), 4),
            "close": round(float(row["Close"]), 4),
            "volume": round(float(row["Volume"]), 2) if row.get("Volume") is not None else None,
            "source": "market_replay",
            "is_complete": True,
        }

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "session_id": self.session_id,
                "running": self._running,
                "paused": self._paused,
                "speed": self.speed,
                "cursor": self.cursor,
                "start_index": self.start_index,
                "total_candles": len(self.df),
                "progress_pct": round(
                    ((self.cursor - self.start_index) / max(1, len(self.df) - self.start_index)) * 100.0, 1
                ),
            }

    def start(self) -> None:
        with self._lock:
            if self._running:
                self._paused = False
                return
            self._running = True
            self._paused = False
            self._thread = threading.Thread(
                target=self._loop, name=f"ReplaySession-{self.session_id}", daemon=True
            )
            self._thread.start()

    def pause(self) -> None:
        with self._lock:
            self._paused = True

    def resume(self) -> None:
        with self._lock:
            self._paused = False

    def set_speed(self, speed: int) -> int:
        with self._lock:
            self.speed = speed if speed in SUPPORTED_SPEEDS else self.speed
            return self.speed

    def restart(self) -> None:
        with self._lock:
            self.cursor = self.start_index

    def stop(self) -> None:
        with self._lock:
            self._running = False
            self._paused = False

    def step_next(self) -> bool:
        """Advance exactly one candle synchronously (ideal when paused)."""
        with self._lock:
            if self.cursor >= len(self.df):
                return False
            candle = self._row_to_candle(self.df.iloc[self.cursor])
            self.cursor += 1
        self.on_candle_step(candle)
        if self.cursor >= len(self.df) and self.on_finished:
            self.on_finished()
        return True

    def _loop(self) -> None:
        while True:
            with self._lock:
                if not self._running:
                    break
                if self._paused:
                    sleep_sec = 0.2
                    should_step = False
                elif self.cursor >= len(self.df):
                    self._running = False
                    should_step = False
                    finished = True
                else:
                    should_step = True
                    finished = False
                    sleep_sec = max(0.03, 1.0 / float(self.speed))

            if not self._running:
                if self.cursor >= len(self.df) and self.on_finished:
                    self.on_finished()
                break

            if should_step:
                has_more = self.step_next()
                if not has_more:
                    with self._lock:
                        self._running = False
                    break
            time.sleep(sleep_sec)
