"""Unit tests for all 5 algorithmic trading strategies and leak prevention."""

import numpy as np
import pandas as pd
import pytest

from strategies import get_strategy
from strategies.base_strategy import StrategyError
from strategies.rsi_strategy import compute_wilder_rsi


def _make_df(closes: list[float]) -> pd.DataFrame:
    n = len(closes)
    dates = pd.date_range("2026-01-01", periods=n, freq="D")
    c = np.array(closes, dtype=float)
    return pd.DataFrame(
        {
            "Date": dates,
            "Open": c * 0.995,
            "High": c * 1.01,
            "Low": c * 0.99,
            "Close": c,
            "Volume": np.full(n, 10000.0),
        }
    )


def test_sma_calculation_and_crossover():
    # Falling then rising prices to trigger a clear bullish crossover
    closes = [100 - i for i in range(12)] + [88 + (i * 3) for i in range(15)]
    df = _make_df(closes)
    strat = get_strategy("SMA_Crossover")
    out = strat.generate_signals(df, {"short_period": 3, "long_period": 6})

    # Manual check at index 5: mean of closes[0:6]
    expected_long_5 = np.mean(closes[0:6])
    assert out["sma_long"].iloc[5] == pytest.approx(expected_long_5, rel=1e-6)
    assert 1 in out["signal"].values
    # No consecutive identical non-zero signals
    nonzero = [s for s in out["signal"].tolist() if s != 0]
    for a, b in zip(nonzero, nonzero[1:]):
        assert a != b


def test_ema_calculation_matches_sma_seeded_formula():
    closes = [10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 19, 18, 17, 16]
    df = _make_df(closes)
    strat = get_strategy("EMA_Crossover")
    out = strat.generate_signals(df, {"fast_period": 3, "slow_period": 6})

    # Fast EMA(3) seeded at index 2 with SMA(10,11,12)=11.0
    assert out["ema_fast"].iloc[2] == pytest.approx(11.0, rel=1e-6)
    # Next point: alpha = 2/(3+1)=0.5 -> 0.5*13 + 0.5*11 = 12.0
    assert out["ema_fast"].iloc[3] == pytest.approx(12.0, rel=1e-6)


def test_rsi_wilder_and_zero_loss_gain_edges():
    # Strictly rising -> zero losses -> RSI == 100
    rising = pd.Series([10 + i for i in range(20)], dtype=float)
    rsi_up = compute_wilder_rsi(rising, 14)
    assert rsi_up.iloc[-1] == 100.0

    # Strictly falling -> zero gains -> RSI == 0
    falling = pd.Series([50 - i for i in range(20)], dtype=float)
    rsi_dn = compute_wilder_rsi(falling, 14)
    assert rsi_dn.iloc[-1] == 0.0

    # Flat prices -> zero gains and zero losses -> RSI == 50
    flat = pd.Series([100.0] * 20, dtype=float)
    rsi_flat = compute_wilder_rsi(flat, 14)
    assert rsi_flat.iloc[-1] == 50.0


def test_macd_calculation():
    closes = [100 + np.sin(i / 4.0) * 10 + i * 0.2 for i in range(60)]
    df = _make_df(closes)
    strat = get_strategy("MACD_Crossover")
    out = strat.generate_signals(df, {"fast_period": 12, "slow_period": 26, "signal_period": 9})

    assert {"macd_line", "macd_signal", "macd_histogram", "signal"}.issubset(out.columns)
    valid = out.dropna(subset=["macd_line", "macd_signal", "macd_histogram"])
    assert not valid.empty
    diff = valid["macd_line"] - valid["macd_signal"]
    assert np.allclose(valid["macd_histogram"], diff, atol=1e-8)


def test_bollinger_bands_calculation():
    closes = [100 + (i % 5) * 2 - 4 for i in range(35)]
    df = _make_df(closes)
    strat = get_strategy("Bollinger_Bands")
    out = strat.generate_signals(df, {"period": 10, "std_dev": 2.0})

    window = np.array(closes[:10], dtype=float)
    expected_mid = np.mean(window)
    expected_std = np.std(window, ddof=0)
    assert out["bb_middle"].iloc[9] == pytest.approx(expected_mid, rel=1e-6)
    assert out["bb_upper"].iloc[9] == pytest.approx(expected_mid + 2.0 * expected_std, rel=1e-6)
    assert out["bb_lower"].iloc[9] == pytest.approx(expected_mid - 2.0 * expected_std, rel=1e-6)


def test_insufficient_data_and_invalid_parameters():
    df_small = _make_df([100.0] * 5)
    for name in ["SMA_Crossover", "EMA_Crossover", "RSI_MeanReversion", "MACD_Crossover", "Bollinger_Bands"]:
        strat = get_strategy(name)
        with pytest.raises(StrategyError):
            strat.generate_signals(df_small)

    with pytest.raises(StrategyError):
        get_strategy("SMA_Crossover").validate_parameters({"short_period": 50, "long_period": 20})
    with pytest.raises(StrategyError):
        get_strategy("RSI_MeanReversion").validate_parameters({"rsi_period": 14, "oversold": 80, "overbought": 30})


def test_no_future_data_leakage():
    """Changing candles after index k must never alter signals/indicators up to index k."""
    closes = [100 + np.sin(i / 5.0) * 15 for i in range(80)]
    df1 = _make_df(closes)
    df2 = _make_df(closes[:50] + [999.0] * 30)

    for name in ["SMA_Crossover", "EMA_Crossover", "RSI_MeanReversion", "MACD_Crossover", "Bollinger_Bands"]:
        strat = get_strategy(name)
        out1 = strat.generate_signals(df1)
        out2 = strat.generate_signals(df2)
        assert out1["signal"].iloc[:50].tolist() == out2["signal"].iloc[:50].tolist()


def test_live_structured_signal_and_explanations():
    closes = [100 - i for i in range(12)] + [88 + (i * 4) for i in range(15)]
    df = _make_df(closes)
    strat = get_strategy("EMA_Crossover")
    strat.initialize({"fast_period": 3, "slow_period": 6})
    sig = strat.generate_signal(df, symbol="RELIANCE", timestamp="2026-12-24T10:15:00")
    assert sig["strategy_name"] == "EMA_Crossover"
    assert sig["symbol"] == "RELIANCE"
    assert sig["signal_type"] in ("BUY", "SELL", "HOLD")
    assert isinstance(sig["explanation"], str) and len(sig["explanation"]) > 10

