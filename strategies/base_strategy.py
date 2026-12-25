"""Base trading strategy interface supporting both live candle-by-candle and historical modes."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

import numpy as np
import pandas as pd


class StrategyError(ValueError):
    """Raised when strategy parameters or input data are invalid."""


def compute_sma(series: pd.Series, period: int) -> pd.Series:
    """Compute causal Simple Moving Average over `period` completed candles."""
    return series.astype(float).rolling(window=period, min_periods=period).mean()


def compute_ema(series: pd.Series, period: int) -> pd.Series:
    """Compute causal Exponential Moving Average seeded with the initial SMA."""
    values = series.astype(float)
    result = pd.Series(np.nan, index=values.index, dtype=float)

    valid_idx = values.first_valid_index()
    if valid_idx is None:
        return result

    start_pos = values.index.get_loc(valid_idx)
    if len(values) - start_pos < period:
        return result

    sliced = values.iloc[start_pos:].copy()
    seed_sma = sliced.iloc[:period].mean()
    seeded = sliced.iloc[period - 1 :].copy()
    seeded.iloc[0] = seed_sma

    ema_vals = seeded.ewm(span=period, adjust=False).mean()
    result.iloc[start_pos + period - 1 :] = ema_vals.values
    return result


def deduplicate_signals(raw_buy: pd.Series, raw_sell: pd.Series, warmup: int) -> pd.Series:
    """Convert raw boolean BUY/SELL triggers into non-repeating trading signals (1, -1, 0)."""
    n = len(raw_buy)
    signals = np.zeros(n, dtype=int)
    in_position = False

    buy_arr = raw_buy.fillna(False).to_numpy(dtype=bool)
    sell_arr = raw_sell.fillna(False).to_numpy(dtype=bool)

    for i in range(max(0, warmup), n):
        is_buy = buy_arr[i]
        is_sell = sell_arr[i]
        if is_buy and is_sell:
            continue
        if is_buy and not in_position:
            signals[i] = 1
            in_position = True
        elif is_sell and in_position:
            signals[i] = -1
            in_position = False

    return pd.Series(signals, index=raw_buy.index, dtype=int)


class BaseStrategy(ABC):
    """Abstract base class for all algorithmic trading strategies."""

    name: str = "BaseStrategy"
    display_name: str = "Base Strategy"
    description: str = ""
    color_hex: str = "#3B82F6"
    default_params: dict[str, Any] = {}
    param_schema: list[dict[str, Any]] = []
    chart_type: str = "overlay"
    oscillator_title: str = ""

    def __init__(self, parameters: dict[str, Any] | None = None) -> None:
        self._params: dict[str, Any] = dict(self.default_params)
        self._in_position: bool = False
        self._last_signal_ts: str | None = None
        if parameters is not None:
            self.initialize(parameters)

    def initialize(self, parameters: dict[str, Any] | None = None) -> dict[str, Any]:
        """Initialize strategy parameters and reset state."""
        self._params = self.merge_parameters(parameters)
        self.reset()
        return dict(self._params)

    def get_parameters(self) -> dict[str, Any]:
        """Return currently active validated parameters."""
        return dict(self._params)

    def reset(self) -> None:
        """Reset stateful live signal deduplication tracker."""
        self._in_position = False
        self._last_signal_ts = None

    @abstractmethod
    def validate_parameters(self, parameters: dict[str, Any]) -> dict[str, Any]:
        """Validate and coerce user-provided strategy parameters."""

    @abstractmethod
    def minimum_candles(self, parameters: dict[str, Any]) -> int:
        """Return minimum number of candles required to warm up indicators."""

    @abstractmethod
    def calculate_indicators(
        self, data: pd.DataFrame, parameters: dict[str, Any] | None = None
    ) -> pd.DataFrame:
        """Return DataFrame enriched with indicator columns and raw crossover columns."""

    @abstractmethod
    def generate_signals(
        self, data: pd.DataFrame, parameters: dict[str, Any] | None = None
    ) -> pd.DataFrame:
        """Vectorized historical signal generation returning DataFrame with `signal` (1/-1/0)."""

    @abstractmethod
    def explain_signal(self, signal_type: str, row: pd.Series, params: dict[str, Any]) -> str:
        """Build a human-readable explanation for BUY, SELL, or HOLD."""

    def generate_signal(
        self,
        data: pd.DataFrame,
        symbol: str = "",
        timestamp: str | None = None,
        has_open_position: bool | None = None,
    ) -> dict[str, Any]:
        """Evaluate the latest completed candle and return a structured live signal dictionary."""
        params = self.get_parameters()
        min_req = self.minimum_candles(params)
        if data is None or len(data) < min_req:
            latest_px = float(data["Close"].iloc[-1]) if (data is not None and not data.empty) else 0.0
            latest_ts = timestamp or (data["Date"].iloc[-1].isoformat() if (data is not None and not data.empty) else "")
            return {
                "strategy_name": self.name,
                "symbol": symbol,
                "signal_type": "HOLD",
                "signal_timestamp": latest_ts,
                "reference_price": round(latest_px, 4),
                "indicators": {},
                "explanation": f"HOLD during warm-up ({len(data) if data is not None else 0}/{min_req} candles available).",
            }

        df_ind = self.generate_signals(data, params)
        last_row = df_ind.iloc[-1]
        ts = timestamp or last_row["Date"].isoformat()
        ref_price = float(last_row["Close"])

        # Extract numeric indicator values from last candle
        ignore = {"Date", "Open", "High", "Low", "Close", "Volume", "signal"}
        ind_values = {}
        for col in df_ind.columns:
            if col in ignore:
                continue
            val = last_row[col]
            if val is not None and not pd.isna(val):
                ind_values[col] = round(float(val), 4)

        raw_sig = int(last_row["signal"])
        # Also consult explicit crossover flags if stateful position differs in live mode
        if hasattr(self, "_last_raw_buy") and hasattr(self, "_last_raw_sell"):
            is_buy = bool(self._last_raw_buy)
            is_sell = bool(self._last_raw_sell)
        else:
            is_buy = raw_sig == 1
            is_sell = raw_sig == -1

        pos_state = self._in_position if has_open_position is None else bool(has_open_position)
        signal_type = "HOLD"
        if self._last_signal_ts != ts:
            if is_buy and not pos_state:
                signal_type = "BUY"
                self._in_position = True
            elif is_sell and pos_state:
                signal_type = "SELL"
                self._in_position = False
            self._last_signal_ts = ts

        explanation = self.explain_signal(signal_type, last_row, params)
        return {
            "strategy_name": self.name,
            "symbol": symbol,
            "signal_type": signal_type,
            "signal_timestamp": ts,
            "reference_price": round(ref_price, 4),
            "indicators": ind_values,
            "explanation": explanation,
        }

    def merge_parameters(self, parameters: dict[str, Any] | None) -> dict[str, Any]:
        merged = dict(self.default_params)
        if parameters:
            for key, val in parameters.items():
                if val is not None and val != "":
                    merged[key] = val
        return self.validate_parameters(merged)

    def _prepare_dataframe(self, data: pd.DataFrame, params: dict[str, Any]) -> pd.DataFrame:
        if data is None or data.empty:
            raise StrategyError("Market data is empty; cannot generate signals.")
        required = {"Date", "Open", "High", "Low", "Close", "Volume"}
        missing = required - set(data.columns)
        if missing:
            raise StrategyError(f"Missing required OHLCV columns: {', '.join(sorted(missing))}")

        min_required = self.minimum_candles(params)
        if len(data) < min_required:
            raise StrategyError(
                f"{self.display_name} requires at least {min_required} candles for warm-up "
                f"(received {len(data)})."
            )
        return data.copy().reset_index(drop=True)

    @classmethod
    def metadata(cls) -> dict[str, Any]:
        return {
            "name": cls.name,
            "display_name": cls.display_name,
            "description": cls.description,
            "color_hex": cls.color_hex,
            "default_params": cls.default_params,
            "param_schema": cls.param_schema,
            "chart_type": cls.chart_type,
            "oscillator_title": cls.oscillator_title,
        }
