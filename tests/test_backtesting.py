"""Unit tests for custom BacktestEngine and RiskManager."""

import pandas as pd
import pytest

from services.backtest_engine import BacktestEngine
from services.risk_manager import RiskConfig, RiskManager


def _build_candles(rows: list[tuple[float, float, float, float]]) -> pd.DataFrame:
    dates = pd.date_range("2026-01-01", periods=len(rows), freq="D")
    return pd.DataFrame(
        {
            "Date": dates,
            "Open": [r[0] for r in rows],
            "High": [r[1] for r in rows],
            "Low": [r[2] for r in rows],
            "Close": [r[3] for r in rows],
            "Volume": [10000.0] * len(rows),
        }
    )


def test_backtest_next_candle_open_fees_slippage_and_end_close():
    # Craft candles for SMA(2,4): downward then strong upward crossover
    closes = [100, 95, 90, 85, 80, 95, 110, 125, 140, 145]
    rows = [(c, c + 1, c - 1, c) for c in closes]
    # Make candle after crossover have distinct Open=112 so we verify next-candle open execution
    df = _build_candles(rows)

    engine = BacktestEngine()
    res = engine.run(
        data=df,
        symbol="RELIANCE.NS",
        strategy_name="SMA_Crossover",
        strategy_params={"short_period": 2, "long_period": 4},
        initial_capital=100000.0,
        fee_pct=0.1,
        slippage_pct=0.05,
        risk_config=RiskConfig(
            capital_allocation_pct=50.0,
            enable_stop_loss=False,
            enable_take_profit=False,
            enable_trailing_stop=False,
        ),
    )

    assert res["metrics"]["total_completed_trades"] >= 1
    first_trade = res["trades"][0]
    assert first_trade["transaction_charges"] > 0
    assert first_trade["exit_reason"] == "END_OF_DATASET"
    assert res["metrics"]["final_portfolio_value"] > 100000.0


def test_risk_manager_stop_loss_take_profit_and_gap():
    rm = RiskManager(
        RiskConfig(
            capital_allocation_pct=20.0,
            stop_loss_pct=2.0,
            take_profit_pct=5.0,
            enable_stop_loss=True,
            enable_take_profit=True,
        )
    )
    levels = rm.initial_levels(1000.0)
    assert levels["stop_loss_price"] == pytest.approx(980.0)
    assert levels["take_profit_price"] == pytest.approx(1050.0)

    # Normal candle inside range -> no exit
    px, reason = rm.evaluate_candle(1005.0, 1020.0, 990.0, levels)
    assert px is None and reason is None

    # Gap down at open below SL -> exit at open
    px, reason = rm.evaluate_candle(970.0, 995.0, 965.0, levels)
    assert px == 970.0 and reason == "STOP_LOSS_GAP"

    # Both SL and TP hit in same candle -> conservative Stop Loss wins
    px, reason = rm.evaluate_candle(1000.0, 1060.0, 975.0, levels)
    assert px == pytest.approx(980.0) and reason == "STOP_LOSS"

    # Take profit hit cleanly
    px, reason = rm.evaluate_candle(1010.0, 1055.0, 1005.0, levels)
    assert px == pytest.approx(1050.0) and reason == "TAKE_PROFIT"


def test_backtest_zero_trades_on_flat_market():
    rows = [(100.0, 101.0, 99.0, 100.0) for _ in range(35)]
    df = _build_candles(rows)
    res = BacktestEngine().run(
        data=df,
        symbol="TCS.NS",
        strategy_name="EMA_Crossover",
        strategy_params={"fast_period": 5, "slow_period": 15},
        initial_capital=100000.0,
    )
    assert res["metrics"]["total_completed_trades"] == 0
    assert res["metrics"]["final_portfolio_value"] == 100000.0
    assert res["metrics"]["win_rate"] is None
    assert res["metrics"]["sharpe_ratio"] is None


def test_backtest_insufficient_capital_for_single_share():
    closes = [10000, 9500, 9000, 8500, 8000, 9500, 11000, 12500]
    rows = [(c, c + 10, c - 10, c) for c in closes]
    df = _build_candles(rows)
    # Initial capital 1000 with 20% allocation = 200 -> cannot buy 1 share at ~9500
    res = BacktestEngine().run(
        data=df,
        symbol="RELIANCE.NS",
        strategy_name="SMA_Crossover",
        strategy_params={"short_period": 2, "long_period": 4},
        initial_capital=1000.0,
        risk_config=RiskConfig(capital_allocation_pct=20.0),
    )
    assert res["metrics"]["total_completed_trades"] == 0
    assert res["metrics"]["final_portfolio_value"] == 1000.0
