"""Exponential Moving Average (EMA) Crossover trading strategy."""

from __future__ import annotations

from typing import Any
import pandas as pd

from strategies.base_strategy import (
    BaseStrategy,
    StrategyError,
    compute_ema,
    deduplicate_signals,
)


class EMACrossoverStrategy(BaseStrategy):
    """Momentum crossover strategy using SMA-seeded Exponential Moving Averages."""

    name = "EMA_Crossover"
    display_name = "EMA Crossover"
    color_hex = "#10B981"
    description = (
        "Weights recent closing prices more heavily than older prices. Generates a BUY signal when "
        "Fast EMA crosses above Slow EMA, and a SELL signal when it crosses below."
    )
    default_params = {"fast_period": 9, "slow_period": 21}
    param_schema = [
        {"name": "fast_period", "label": "Fast EMA Period", "type": "int", "min": 2, "max": 200, "step": 1, "default": 9},
        {"name": "slow_period", "label": "Slow EMA Period", "type": "int", "min": 3, "max": 400, "step": 1, "default": 21},
    ]
    chart_type = "overlay"

    def validate_parameters(self, parameters: dict[str, Any]) -> dict[str, Any]:
        try:
            fast_p = int(parameters.get("fast_period", 9))
            slow_p = int(parameters.get("slow_period", 21))
        except (TypeError, ValueError) as exc:
            raise StrategyError("EMA periods must be valid integers.") from exc

        if fast_p < 2 or slow_p < 3:
            raise StrategyError("EMA periods must be at least 2 (fast) and 3 (slow).")
        if fast_p >= slow_p:
            raise StrategyError("Fast EMA period must be strictly smaller than Slow EMA period.")
        return {"fast_period": fast_p, "slow_period": slow_p}

    def minimum_candles(self, parameters: dict[str, Any]) -> int:
        return int(parameters["slow_period"]) + 2

    def calculate_indicators(
        self, data: pd.DataFrame, parameters: dict[str, Any] | None = None
    ) -> pd.DataFrame:
        params = self.merge_parameters(parameters)
        df = self._prepare_dataframe(data, params)
        df["ema_fast"] = compute_ema(df["Close"], params["fast_period"])
        df["ema_slow"] = compute_ema(df["Close"], params["slow_period"])
        return df

    def generate_signals(
        self, data: pd.DataFrame, parameters: dict[str, Any] | None = None
    ) -> pd.DataFrame:
        params = self.merge_parameters(parameters)
        df = self.calculate_indicators(data, params)

        prev_fast = df["ema_fast"].shift(1)
        prev_slow = df["ema_slow"].shift(1)

        raw_buy = (df["ema_fast"] > df["ema_slow"]) & (prev_fast <= prev_slow)
        raw_sell = (df["ema_fast"] < df["ema_slow"]) & (prev_fast >= prev_slow)

        self._last_raw_buy = bool(raw_buy.iloc[-1]) if len(raw_buy) else False
        self._last_raw_sell = bool(raw_sell.iloc[-1]) if len(raw_sell) else False

        df["signal"] = deduplicate_signals(raw_buy, raw_sell, warmup=params["slow_period"])
        return df

    def explain_signal(self, signal_type: str, row: pd.Series, params: dict[str, Any]) -> str:
        f_p, s_p = params["fast_period"], params["slow_period"]
        if signal_type == "BUY":
            return f"BUY generated because EMA {f_p} ({row['ema_fast']:.2f}) crossed above EMA {s_p} ({row['ema_slow']:.2f})."
        if signal_type == "SELL":
            return f"SELL generated because EMA {f_p} ({row['ema_fast']:.2f}) crossed below EMA {s_p} ({row['ema_slow']:.2f})."
        return f"HOLD because no EMA {f_p}/{s_p} crossover condition was satisfied."
