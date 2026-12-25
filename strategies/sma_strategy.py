"""Simple Moving Average (SMA) Crossover trading strategy."""

from __future__ import annotations

from typing import Any
import pandas as pd

from strategies.base_strategy import (
    BaseStrategy,
    StrategyError,
    compute_sma,
    deduplicate_signals,
)


class SMACrossoverStrategy(BaseStrategy):
    """Trend-following strategy comparing short-term and long-term Simple Moving Averages."""

    name = "SMA_Crossover"
    display_name = "SMA Crossover"
    color_hex = "#3B82F6"
    description = (
        "Generates a BUY signal when the short-term SMA crosses above the long-term SMA "
        "and a SELL signal when the short-term SMA crosses below the long-term SMA."
    )
    default_params = {"short_period": 20, "long_period": 50}
    param_schema = [
        {"name": "short_period", "label": "Short SMA Period", "type": "int", "min": 2, "max": 200, "step": 1, "default": 20},
        {"name": "long_period", "label": "Long SMA Period", "type": "int", "min": 5, "max": 400, "step": 1, "default": 50},
    ]
    chart_type = "overlay"

    def validate_parameters(self, parameters: dict[str, Any]) -> dict[str, Any]:
        try:
            short_p = int(parameters.get("short_period", 20))
            long_p = int(parameters.get("long_period", 50))
        except (TypeError, ValueError) as exc:
            raise StrategyError("SMA periods must be valid integers.") from exc

        if short_p < 2 or long_p < 3:
            raise StrategyError("SMA periods must be at least 2 (short) and 3 (long).")
        if short_p >= long_p:
            raise StrategyError("Short SMA period must be strictly smaller than Long SMA period.")
        return {"short_period": short_p, "long_period": long_p}

    def minimum_candles(self, parameters: dict[str, Any]) -> int:
        return int(parameters["long_period"]) + 2

    def calculate_indicators(
        self, data: pd.DataFrame, parameters: dict[str, Any] | None = None
    ) -> pd.DataFrame:
        params = self.merge_parameters(parameters)
        df = self._prepare_dataframe(data, params)
        df["sma_short"] = compute_sma(df["Close"], params["short_period"])
        df["sma_long"] = compute_sma(df["Close"], params["long_period"])
        return df

    def generate_signals(
        self, data: pd.DataFrame, parameters: dict[str, Any] | None = None
    ) -> pd.DataFrame:
        params = self.merge_parameters(parameters)
        df = self.calculate_indicators(data, params)

        prev_short = df["sma_short"].shift(1)
        prev_long = df["sma_long"].shift(1)

        raw_buy = (df["sma_short"] > df["sma_long"]) & (prev_short <= prev_long)
        raw_sell = (df["sma_short"] < df["sma_long"]) & (prev_short >= prev_long)

        self._last_raw_buy = bool(raw_buy.iloc[-1]) if len(raw_buy) else False
        self._last_raw_sell = bool(raw_sell.iloc[-1]) if len(raw_sell) else False

        df["signal"] = deduplicate_signals(raw_buy, raw_sell, warmup=params["long_period"])
        return df

    def explain_signal(self, signal_type: str, row: pd.Series, params: dict[str, Any]) -> str:
        s_p, l_p = params["short_period"], params["long_period"]
        if signal_type == "BUY":
            return f"BUY generated because SMA {s_p} ({row['sma_short']:.2f}) crossed above SMA {l_p} ({row['sma_long']:.2f})."
        if signal_type == "SELL":
            return f"SELL generated because SMA {s_p} ({row['sma_short']:.2f}) crossed below SMA {l_p} ({row['sma_long']:.2f})."
        return f"HOLD because no SMA {s_p}/{l_p} crossover condition was satisfied."
