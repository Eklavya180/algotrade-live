"""Moving Average Convergence Divergence (MACD) trading strategy."""

from __future__ import annotations

from typing import Any
import pandas as pd

from strategies.base_strategy import (
    BaseStrategy,
    StrategyError,
    compute_ema,
    deduplicate_signals,
)


class MACDStrategy(BaseStrategy):
    """Trend and momentum strategy based on MACD Line and Signal Line crossovers."""

    name = "MACD_Crossover"
    display_name = "MACD"
    color_hex = "#F59E0B"
    description = (
        "Computes MACD Line (Fast EMA - Slow EMA), Signal Line (EMA of MACD), and Histogram. "
        "Generates BUY when MACD crosses above Signal and SELL when MACD crosses below Signal."
    )
    default_params = {"fast_period": 12, "slow_period": 26, "signal_period": 9}
    param_schema = [
        {"name": "fast_period", "label": "Fast EMA Period", "type": "int", "min": 2, "max": 100, "step": 1, "default": 12},
        {"name": "slow_period", "label": "Slow EMA Period", "type": "int", "min": 5, "max": 200, "step": 1, "default": 26},
        {"name": "signal_period", "label": "Signal EMA Period", "type": "int", "min": 2, "max": 100, "step": 1, "default": 9},
    ]
    chart_type = "oscillator"
    oscillator_title = "MACD (12, 26, 9)"

    def validate_parameters(self, parameters: dict[str, Any]) -> dict[str, Any]:
        try:
            fast_p = int(parameters.get("fast_period", 12))
            slow_p = int(parameters.get("slow_period", 26))
            sig_p = int(parameters.get("signal_period", 9))
        except (TypeError, ValueError) as exc:
            raise StrategyError("MACD periods must be valid integers.") from exc

        if fast_p < 2 or slow_p < 3 or sig_p < 2:
            raise StrategyError("MACD periods must be at least 2 (fast/signal) and 3 (slow).")
        if fast_p >= slow_p:
            raise StrategyError("Fast EMA period must be strictly smaller than Slow EMA period.")
        return {"fast_period": fast_p, "slow_period": slow_p, "signal_period": sig_p}

    def minimum_candles(self, parameters: dict[str, Any]) -> int:
        return int(parameters["slow_period"]) + int(parameters["signal_period"]) + 2

    def calculate_indicators(
        self, data: pd.DataFrame, parameters: dict[str, Any] | None = None
    ) -> pd.DataFrame:
        params = self.merge_parameters(parameters)
        df = self._prepare_dataframe(data, params)

        ema_fast = compute_ema(df["Close"], params["fast_period"])
        ema_slow = compute_ema(df["Close"], params["slow_period"])

        df["macd_line"] = ema_fast - ema_slow
        df["macd_signal"] = compute_ema(df["macd_line"], params["signal_period"])
        df["macd_histogram"] = df["macd_line"] - df["macd_signal"]
        return df

    def generate_signals(
        self, data: pd.DataFrame, parameters: dict[str, Any] | None = None
    ) -> pd.DataFrame:
        params = self.merge_parameters(parameters)
        df = self.calculate_indicators(data, params)

        prev_macd = df["macd_line"].shift(1)
        prev_sig = df["macd_signal"].shift(1)

        raw_buy = (df["macd_line"] > df["macd_signal"]) & (prev_macd <= prev_sig)
        raw_sell = (df["macd_line"] < df["macd_signal"]) & (prev_macd >= prev_sig)

        self._last_raw_buy = bool(raw_buy.iloc[-1]) if len(raw_buy) else False
        self._last_raw_sell = bool(raw_sell.iloc[-1]) if len(raw_sell) else False

        warmup = params["slow_period"] + params["signal_period"] - 1
        df["signal"] = deduplicate_signals(raw_buy, raw_sell, warmup=warmup)
        return df

    def explain_signal(self, signal_type: str, row: pd.Series, params: dict[str, Any]) -> str:
        m_val = row.get("macd_line", 0.0)
        s_val = row.get("macd_signal", 0.0)
        if signal_type == "BUY":
            return f"BUY generated because MACD ({m_val:.3f}) crossed above Signal Line ({s_val:.3f})."
        if signal_type == "SELL":
            return f"SELL generated because MACD ({m_val:.3f}) crossed below Signal Line ({s_val:.3f})."
        return f"HOLD because no MACD/Signal crossover condition was satisfied ({m_val:.3f} vs {s_val:.3f})."
