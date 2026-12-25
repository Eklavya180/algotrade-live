"""Relative Strength Index (RSI) Mean-Reversion trading strategy."""

from __future__ import annotations

from typing import Any
import numpy as np
import pandas as pd

from strategies.base_strategy import BaseStrategy, StrategyError, deduplicate_signals


def compute_wilder_rsi(close: pd.Series, period: int) -> pd.Series:
    """Compute RSI using Wilder's smoothing method with zero-gain/zero-loss guards."""
    prices = close.astype(float).to_numpy()
    n = len(prices)
    rsi = np.full(n, np.nan, dtype=float)
    if n <= period:
        return pd.Series(rsi, index=close.index)

    deltas = np.diff(prices)
    gains = np.where(deltas > 0, deltas, 0.0)
    losses = np.where(deltas < 0, -deltas, 0.0)

    avg_gain = float(np.mean(gains[:period]))
    avg_loss = float(np.mean(losses[:period]))

    def _rsi_from_avgs(ag: float, al: float) -> float:
        if ag == 0.0 and al == 0.0:
            return 50.0
        if al == 0.0:
            return 100.0
        if ag == 0.0:
            return 0.0
        rs = ag / al
        return 100.0 - (100.0 / (1.0 + rs))

    rsi[period] = _rsi_from_avgs(avg_gain, avg_loss)
    for i in range(period, len(deltas)):
        avg_gain = ((avg_gain * (period - 1)) + gains[i]) / period
        avg_loss = ((avg_loss * (period - 1)) + losses[i]) / period
        rsi[i + 1] = _rsi_from_avgs(avg_gain, avg_loss)

    return pd.Series(rsi, index=close.index)


class RSIStrategy(BaseStrategy):
    """Mean-reversion oscillator strategy using Wilder's RSI."""

    name = "RSI_MeanReversion"
    display_name = "RSI (Wilder)"
    color_hex = "#A855F7"
    description = (
        "Measures momentum speed using Wilder's smoothing. Generates BUY when RSI crosses back "
        "above oversold threshold (30) and SELL when RSI crosses back below overbought threshold (70)."
    )
    default_params = {"rsi_period": 14, "oversold": 30.0, "overbought": 70.0}
    param_schema = [
        {"name": "rsi_period", "label": "RSI Period", "type": "int", "min": 2, "max": 100, "step": 1, "default": 14},
        {"name": "oversold", "label": "Oversold Threshold", "type": "float", "min": 5, "max": 49, "step": 1, "default": 30},
        {"name": "overbought", "label": "Overbought Threshold", "type": "float", "min": 51, "max": 95, "step": 1, "default": 70},
    ]
    chart_type = "oscillator"
    oscillator_title = "Relative Strength Index (RSI)"

    def validate_parameters(self, parameters: dict[str, Any]) -> dict[str, Any]:
        try:
            period = int(parameters.get("rsi_period", 14))
            oversold = float(parameters.get("oversold", 30.0))
            overbought = float(parameters.get("overbought", 70.0))
        except (TypeError, ValueError) as exc:
            raise StrategyError("RSI parameters must be numeric.") from exc

        if period < 2:
            raise StrategyError("RSI period must be at least 2.")
        if not (0 < oversold < overbought < 100):
            raise StrategyError("Thresholds must satisfy 0 < oversold < overbought < 100.")
        return {"rsi_period": period, "oversold": oversold, "overbought": overbought}

    def minimum_candles(self, parameters: dict[str, Any]) -> int:
        return int(parameters["rsi_period"]) + 3

    def calculate_indicators(
        self, data: pd.DataFrame, parameters: dict[str, Any] | None = None
    ) -> pd.DataFrame:
        params = self.merge_parameters(parameters)
        df = self._prepare_dataframe(data, params)
        df["rsi"] = compute_wilder_rsi(df["Close"], params["rsi_period"])
        df["rsi_oversold"] = params["oversold"]
        df["rsi_overbought"] = params["overbought"]
        return df

    def generate_signals(
        self, data: pd.DataFrame, parameters: dict[str, Any] | None = None
    ) -> pd.DataFrame:
        params = self.merge_parameters(parameters)
        df = self.calculate_indicators(data, params)

        period = params["rsi_period"]
        oversold = params["oversold"]
        overbought = params["overbought"]

        rsi_vals = df["rsi"].to_numpy()
        n = len(df)
        raw_buy = np.zeros(n, dtype=bool)
        raw_sell = np.zeros(n, dtype=bool)

        was_oversold = False
        was_overbought = False

        for i in range(period + 1, n):
            cur = rsi_vals[i]
            prev = rsi_vals[i - 1]
            if np.isnan(cur) or np.isnan(prev):
                continue

            if prev <= oversold:
                was_oversold = True
            if prev >= overbought:
                was_overbought = True

            if was_oversold and prev <= oversold and cur > oversold:
                raw_buy[i] = True
                was_oversold = False

            if was_overbought and prev >= overbought and cur < overbought:
                raw_sell[i] = True
                was_overbought = False

        self._last_raw_buy = bool(raw_buy[-1]) if n else False
        self._last_raw_sell = bool(raw_sell[-1]) if n else False

        df["signal"] = deduplicate_signals(
            pd.Series(raw_buy, index=df.index),
            pd.Series(raw_sell, index=df.index),
            warmup=period + 1,
        )
        return df

    def explain_signal(self, signal_type: str, row: pd.Series, params: dict[str, Any]) -> str:
        rsi_val = row.get("rsi", 0.0)
        if signal_type == "BUY":
            return f"BUY generated because RSI ({rsi_val:.2f}) crossed back above {params['oversold']:g}."
        if signal_type == "SELL":
            return f"SELL generated because RSI ({rsi_val:.2f}) crossed below {params['overbought']:g}."
        return f"HOLD because RSI ({rsi_val:.2f}) did not trigger an oversold/overbought exit crossover."
