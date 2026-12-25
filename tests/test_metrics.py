"""Unit tests for performance analytics and mathematical edge cases."""

import pytest

from services.performance_metrics import (
    calculate_performance_metrics,
    compute_drawdown_series,
    compute_sharpe_ratio,
)


def test_metrics_calculation_and_drawdown():
    trades = [
        {"net_pnl": 1000.0, "transaction_charges": 20.0},
        {"net_pnl": -400.0, "transaction_charges": 15.0},
        {"net_pnl": 600.0, "transaction_charges": 18.0},
    ]
    equity_curve = [
        {"total_equity": 100000.0},
        {"total_equity": 101000.0},
        {"total_equity": 90900.0},  # 10% drawdown from 101000 peak
        {"total_equity": 101200.0},
    ]
    m = calculate_performance_metrics(
        initial_capital=100000.0,
        final_equity=101200.0,
        available_balance=101200.0,
        invested_capital=0.0,
        trades=trades,
        equity_curve=equity_curve,
        benchmark_return_pct=1.0,
        total_days=180,
    )
    assert m["net_profit_loss"] == 1200.0
    assert m["total_return_pct"] == 1.2
    assert m["win_rate"] == pytest.approx(66.67, abs=0.01)
    assert m["profit_factor"] == pytest.approx(1600.0 / 400.0, abs=0.001)
    assert m["max_drawdown_pct"] == 10.0
    assert m["current_drawdown_pct"] == 0.0
    assert m["sharpe_ratio"] is not None
    assert m["excess_return_pct"] == pytest.approx(0.2, abs=0.01)
    assert m["total_transaction_charges"] == 53.0

    # Short live session (< 10 equity samples) suppresses misleading annualized ratios
    m_short_live = calculate_performance_metrics(
        initial_capital=100000.0,
        final_equity=101200.0,
        available_balance=101200.0,
        invested_capital=0.0,
        trades=trades,
        equity_curve=equity_curve,
        is_live_session=True,
    )
    assert m_short_live["sharpe_ratio"] is None
    assert m_short_live["sortino_ratio"] is None


def test_edge_cases_no_trades_no_losses_no_wins_zero_std():
    # Zero std dev -> sharpe is None
    assert compute_sharpe_ratio([100000.0, 100000.0, 100000.0]) is None
    dd, max_dd, cur_dd = compute_drawdown_series([100, 110, 88, 95])
    assert max_dd == 20.0
    assert cur_dd == pytest.approx(13.64, abs=0.01)

    # No losing trades -> profit_factor is None (avoid div by 0)
    m_no_loss = calculate_performance_metrics(
        initial_capital=10000.0,
        final_equity=10500.0,
        available_balance=10500.0,
        invested_capital=0.0,
        trades=[{"net_pnl": 500.0, "transaction_charges": 5.0}],
        equity_curve=[{"total_equity": 10000.0}, {"total_equity": 10500.0}],
    )
    assert m_no_loss["profit_factor"] is None
    assert m_no_loss["win_rate"] == 100.0

    # No winning trades -> average_profit is None, largest_win is None
    m_no_win = calculate_performance_metrics(
        initial_capital=10000.0,
        final_equity=9500.0,
        available_balance=9500.0,
        invested_capital=0.0,
        trades=[{"net_pnl": -500.0, "transaction_charges": 5.0}],
        equity_curve=[{"total_equity": 10000.0}, {"total_equity": 9500.0}],
    )
    assert m_no_win["average_profit"] is None
    assert m_no_win["win_rate"] == 0.0
