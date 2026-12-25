"""Compatibility re-export for engine.performance_metrics."""

from engine.performance_metrics import (
    ANNUALIZATION_FACTORS,
    calculate_performance_metrics,
    compute_cagr,
    compute_drawdown_series,
    compute_sharpe_ratio,
    compute_sortino_ratio,
    get_annualization_factor,
)

__all__ = [
    "ANNUALIZATION_FACTORS",
    "calculate_performance_metrics",
    "compute_cagr",
    "compute_drawdown_series",
    "compute_sharpe_ratio",
    "compute_sortino_ratio",
    "get_annualization_factor",
]
