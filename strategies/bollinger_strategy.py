"""Bollinger Bands Mean-Reversion / Volatility Breakout strategy."""

from __future__ import annotations

from typing import Any
import pandas as pd

from strategies.base_strategy import (
    BaseStrategy,
    StrategyError,
    compute_sma,
    deduplicate_signals,
)


class BollingerBandsStrategy(BaseStrategy):
    """Volatility band strategy using SMA middle band and standard deviation envelopes."""

    name = "Bollinger_Bands"
    display_name = "Bollinger Bands"
    color_hex = "#06B6D4"
    description = (
        "Plots an SMA middle band surrounded by upper and lower standard-deviation bands (ddof=0). "
        "Generates BUY when closing price crosses back above the Lower Band and SELL when it drops below Upper Band."
    )
    default_params = {"period": 20, "std_dev": 2.0}
    param_schema = [
        {"name": "period", "label": "Moving Average Period", "type": "int", "min": 5, "max": 200, "step": 1, "default": 20},
        {"name": "std_dev", "label": "Std Dev Multiplier", "type": "float", "min": 0.5, "max": 5.0, "step": 0.1, "default": 2.0},
    ]
    chart_type = "overlay"

    def validate_parameters(self, parameters: dict[str, Any]) -> dict[str, Any]:
        try:
            period = int(parameters.get("period", 20))
            std_dev = float(parameters.get("std_dev", 2.0))
        except (TypeError, ValueError) as exc:
            raise StrategyError("Bollinger Band parameters must be numeric.") from exc

        if period < 5:
            raise StrategyError("Bollinger Band period must be at least 5.")
        if std_dev <= 0 or std_dev > 5.0:
            raise StrategyError("Standard deviation multiplier must be between 0 and 5.")
        return {"period": period, "std_dev": std_dev}

    def minimum_candles(self, parameters: dict[str, Any]) -> int:
        return int(parameters["period"]) + 2

    def calculate_indicators(
        self, data: pd.DataFrame, parameters: dict[str, Any] | None = None
    ) -> pd.DataFrame:
        params = self.merge_parameters(parameters)
        df = self._prepare_dataframe(data, params)

        period = params["period"]
        mult = params["std_dev"]
        middle = compute_sma(df["Close"], period)
        rolling_std = df["Close"].astype(float).rolling(window=period, min_periods=period).std(ddof=0)

        df["bb_middle"] = middle
        df["bb_upper"] = middle + mult * rolling_std
        df["bb_lower"] = middle - mult * rolling_std
        return df

    def generate_signals(
        self, data: pd.DataFrame, parameters: dict[str, Any] | None = None
    ) -> pd.DataFrame:
        params = self.merge_parameters(parameters)
        df = self.calculate_indicators(data, params)

        prev_close = df["Close"].shift(1)
        prev_lower = df["bb_lower"].shift(1)
        prev_upper = df["bb_upper"].shift(1)

        raw_buy = (df["Close"] > df["bb_lower"]) & (prev_close <= prev_lower)
        raw_sell = (df["Close"] < df["bb_upper"]) & (prev_close >= prev_upper)

        self._last_raw_buy = bool(raw_buy.iloc[-1]) if len(raw_buy) else False
        self._last_raw_sell = bool(raw_sell.iloc[-1]) if len(raw_sell) else False

        df["signal"] = deduplicate_signals(raw_buy, raw_sell, warmup=params["period"])
        return df

    def explain_signal(self, signal_type: str, row: pd.Series, params: dict[str, Any]) -> str:
        c = row.get("Close", 0.0)
        lo = row.get("bb_lower", 0.0)
        hi = row.get("bb_upper", 0.0)
        if signal_type == "BUY":
            return f"BUY generated because Close ({c:.2f}) crossed back above Lower Band ({lo:.2f})."
        if signal_type == "SELL":
            return f"SELL generated because Close ({c:.2f}) crossed below Upper Band ({hi:.2f})."
        return f"HOLD because Close ({c:.2f}) stayed inside Bollinger Bands ({lo:.2f}–{hi:.2f})."
