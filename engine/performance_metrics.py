"""Comprehensive 28-metric performance analytics engine for live, replay, and historical modes."""

from __future__ import annotations

import math
from typing import Any
import numpy as np


ANNUALIZATION_FACTORS = {
    "STOCK": {
        "1d": 252.0,
        "1wk": 52.0,
        "1mo": 12.0,
        "1h": 252.0 * 6.5,
        "30m": 252.0 * 13.0,
        "15m": 252.0 * 26.0,
        "5m": 252.0 * 78.0,
        "3m": 252.0 * 125.0,
        "1m": 252.0 * 375.0,
    },
    "INDEX": {
        "1d": 252.0,
        "1wk": 52.0,
        "1mo": 12.0,
        "1h": 252.0 * 6.5,
        "30m": 252.0 * 13.0,
        "15m": 252.0 * 26.0,
        "5m": 252.0 * 78.0,
        "3m": 252.0 * 125.0,
        "1m": 252.0 * 375.0,
    },
    "CRYPTO": {
        "1d": 365.0,
        "1wk": 52.0,
        "1mo": 12.0,
        "1h": 365.0 * 24.0,
        "30m": 365.0 * 48.0,
        "15m": 365.0 * 96.0,
        "5m": 365.0 * 288.0,
        "3m": 365.0 * 480.0,
        "1m": 365.0 * 1440.0,
    },
}


def get_annualization_factor(asset_type: str = "STOCK", timeframe: str = "1d") -> float:
    asset_map = ANNUALIZATION_FACTORS.get(asset_type.upper(), ANNUALIZATION_FACTORS["STOCK"])
    return asset_map.get(timeframe, 252.0)


def compute_drawdown_series(equity_values: list[float]) -> tuple[list[float], float, float]:
    """Return `(drawdowns_pct_list, max_drawdown_pct_mag, current_drawdown_pct_mag)`."""
    if not equity_values:
        return [], 0.0, 0.0

    peak = equity_values[0]
    drawdowns: list[float] = []
    min_dd = 0.0
    for eq in equity_values:
        if eq > peak:
            peak = eq
        dd = ((eq - peak) / peak * 100.0) if peak > 0 else 0.0
        drawdowns.append(round(dd, 4))
        if dd < min_dd:
            min_dd = dd

    current_dd = abs(drawdowns[-1]) if drawdowns else 0.0
    return drawdowns, round(abs(min_dd), 2), round(current_dd, 2)


def compute_sharpe_ratio(
    equity_values: list[float],
    annualization_factor: float = 252.0,
    risk_free_rate_annual: float = 0.0,
    min_samples: int = 3,
) -> float | None:
    if len(equity_values) < min_samples:
        return None
    arr = np.asarray(equity_values, dtype=float)
    if not np.any(arr[:-1] > 0):
        return None
    returns = np.diff(arr) / np.where(arr[:-1] > 0, arr[:-1], 1.0)
    if len(returns) < 2:
        return None
    std = float(np.std(returns, ddof=1))
    if std <= 1e-12 or math.isnan(std):
        return None
    rf_per_period = risk_free_rate_annual / annualization_factor
    excess_mean = float(np.mean(returns)) - rf_per_period
    return round(float((excess_mean / std) * math.sqrt(annualization_factor)), 3)


def compute_sortino_ratio(
    equity_values: list[float],
    annualization_factor: float = 252.0,
    risk_free_rate_annual: float = 0.0,
    min_samples: int = 3,
) -> float | None:
    """Compute annualized Sortino Ratio using downside deviation only."""
    if len(equity_values) < min_samples:
        return None
    arr = np.asarray(equity_values, dtype=float)
    if not np.any(arr[:-1] > 0):
        return None
    returns = np.diff(arr) / np.where(arr[:-1] > 0, arr[:-1], 1.0)
    rf_per_period = risk_free_rate_annual / annualization_factor
    excess = returns - rf_per_period
    downside = excess[excess < 0]
    if len(downside) < 2:
        return None
    downside_dev = float(np.sqrt(np.mean(np.square(downside))))
    if downside_dev <= 1e-12 or math.isnan(downside_dev):
        return None
    return round(float((float(np.mean(excess)) / downside_dev) * math.sqrt(annualization_factor)), 3)


def compute_cagr(initial_capital: float, final_equity: float, days: int) -> float | None:
    if initial_capital <= 0 or final_equity <= 0 or days < 30:
        return None
    years = days / 365.25
    if years <= 0:
        return None
    return round(float(((final_equity / initial_capital) ** (1.0 / years) - 1.0) * 100.0), 2)


def calculate_performance_metrics(
    initial_capital: float,
    final_equity: float,
    available_balance: float,
    invested_capital: float,
    trades: list[dict[str, Any]],
    equity_curve: list[dict[str, Any]],
    realized_pnl: float | None = None,
    unrealized_pnl: float = 0.0,
    benchmark_return_pct: float | None = None,
    asset_type: str = "STOCK",
    timeframe: str = "1d",
    total_days: int = 0,
    is_live_session: bool = False,
) -> dict[str, Any]:
    """Compute all 28 required performance & risk metrics with safe guards."""
    net_pnl = final_equity - initial_capital
    total_return_pct = ((final_equity - initial_capital) / initial_capital * 100.0) if initial_capital > 0 else 0.0

    total_trades = len(trades)
    pnls = [float(t["net_pnl"]) for t in trades]
    charges = [float(t.get("transaction_charges", 0.0)) for t in trades]

    winning_pnls = [p for p in pnls if p > 0]
    losing_pnls = [p for p in pnls if p < 0]
    breakeven_trades = sum(1 for p in pnls if p == 0)

    winning_trades = len(winning_pnls)
    losing_trades = len(losing_pnls)

    gross_profit = sum(winning_pnls)
    gross_loss = abs(sum(losing_pnls))
    total_charges = sum(charges)
    eff_realized = realized_pnl if realized_pnl is not None else sum(pnls)

    win_rate = (winning_trades / total_trades * 100.0) if total_trades > 0 else None
    avg_profit = (gross_profit / winning_trades) if winning_trades > 0 else None
    avg_loss = (sum(losing_pnls) / losing_trades) if losing_trades > 0 else None

    profit_factor = round(gross_profit / gross_loss, 3) if gross_loss > 0 else None
    avg_win_loss_ratio = (
        round(avg_profit / abs(avg_loss), 3)
        if (avg_profit is not None and avg_loss is not None and avg_loss != 0)
        else None
    )

    largest_win = round(max(winning_pnls), 2) if winning_pnls else None
    largest_loss = round(min(losing_pnls), 2) if losing_pnls else None

    equity_values = (
        [float(pt["total_equity"]) for pt in equity_curve]
        if equity_curve
        else [initial_capital, final_equity]
    )
    _, max_drawdown_pct, current_drawdown_pct = compute_drawdown_series(equity_values)

    # Avoid misleading annualized metrics for extremely short live sessions (< 10 equity samples)
    min_samples = 10 if is_live_session else 3
    ann_factor = get_annualization_factor(asset_type=asset_type, timeframe=timeframe)
    sharpe_ratio = compute_sharpe_ratio(equity_values, annualization_factor=ann_factor, min_samples=min_samples)
    sortino_ratio = compute_sortino_ratio(equity_values, annualization_factor=ann_factor, min_samples=min_samples)
    cagr_pct = compute_cagr(initial_capital, final_equity, total_days)

    excess_return_pct = (
        round(total_return_pct - benchmark_return_pct, 2)
        if benchmark_return_pct is not None
        else None
    )

    return {
        "initial_capital": round(initial_capital, 2),
        "final_portfolio_value": round(final_equity, 2),
        "current_portfolio_value": round(final_equity, 2),
        "available_balance": round(available_balance, 2),
        "invested_capital": round(invested_capital, 2),
        "gross_profit": round(gross_profit, 2),
        "gross_loss": round(gross_loss, 2),
        "realized_profit": round(eff_realized, 2),
        "unrealized_profit": round(unrealized_pnl, 2),
        "net_profit_loss": round(net_pnl, 2),
        "total_return_pct": round(total_return_pct, 2),
        "total_completed_trades": total_trades,
        "winning_trades": winning_trades,
        "losing_trades": losing_trades,
        "breakeven_trades": breakeven_trades,
        "win_rate": round(win_rate, 2) if win_rate is not None else None,
        "average_profit": round(avg_profit, 2) if avg_profit is not None else None,
        "average_loss": round(avg_loss, 2) if avg_loss is not None else None,
        "max_drawdown_pct": max_drawdown_pct,
        "current_drawdown_pct": current_drawdown_pct,
        "sharpe_ratio": sharpe_ratio,
        "sortino_ratio": sortino_ratio,
        "profit_factor": profit_factor,
        "avg_win_loss_ratio": avg_win_loss_ratio,
        "cagr_pct": cagr_pct,
        "total_transaction_charges": round(total_charges, 2),
        "largest_winning_trade": largest_win,
        "largest_losing_trade": largest_loss,
        "benchmark_return_pct": round(benchmark_return_pct, 2) if benchmark_return_pct is not None else None,
        "excess_return_pct": excess_return_pct,
    }
