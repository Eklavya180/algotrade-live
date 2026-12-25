"""Dynamic multi-strategy leaderboard ranking & statistical comparison engine."""

from __future__ import annotations

from typing import Any


SORT_KEYS = {
    "return_pct": ("total_return_pct", True),
    "net_pnl": ("net_profit_loss", True),
    "drawdown": ("max_drawdown_pct", False),
    "win_rate": ("win_rate", True),
    "sharpe": ("sharpe_ratio", True),
    "profit_factor": ("profit_factor", True),
}


class ComparisonEngine:
    """Ranks multiple live or historical strategy portfolios fairly with tie handling."""

    @staticmethod
    def rank_strategies(
        rows: list[dict[str, Any]],
        sort_by: str = "return_pct",
    ) -> dict[str, Any]:
        """Sort and rank strategy rows, handling ties and insufficient trade warnings."""
        metric_key, descending = SORT_KEYS.get(sort_by, ("total_return_pct", True))

        def _sort_val(item: dict[str, Any]) -> tuple[int, float]:
            m = item.get("metrics", item)
            val = m.get(metric_key)
            if val is None:
                return (1, 0.0)  # Place N/A values at bottom regardless of direction
            return (0, -float(val) if descending else float(val))

        sorted_rows = sorted(rows, key=_sort_val)

        # Assign competition rank ("1, 1, 3") when exact ties occur
        prev_val = None
        current_rank = 0
        for idx, row in enumerate(sorted_rows, start=1):
            m = row.get("metrics", row)
            val = m.get(metric_key)
            if val is None or val != prev_val:
                current_rank = idx
                prev_val = val
            row["rank"] = current_rank
            total_trades = int(m.get("total_completed_trades", 0))
            row["sample_warning"] = total_trades < 5

        leading = sorted_rows[0] if sorted_rows else None
        lowest_dd = (
            min(sorted_rows, key=lambda r: float((r.get("metrics", r)).get("max_drawdown_pct", 9999.0)))
            if sorted_rows
            else None
        )
        total_trades_all = sum(int((r.get("metrics", r)).get("total_completed_trades", 0)) for r in sorted_rows)

        return {
            "leaderboard": sorted_rows,
            "sort_by": sort_by,
            "leading_strategy": leading.get("display_name") if leading else None,
            "leading_return_pct": (leading.get("metrics", leading)).get("total_return_pct") if leading else None,
            "lowest_drawdown_strategy": lowest_dd.get("display_name") if lowest_dd else None,
            "lowest_drawdown_pct": (lowest_dd.get("metrics", lowest_dd)).get("max_drawdown_pct") if lowest_dd else None,
            "total_simulated_trades": total_trades_all,
            "active_strategies_count": len(sorted_rows),
            "insufficient_sample": all(int((r.get("metrics", r)).get("total_completed_trades", 0)) < 5 for r in sorted_rows) if sorted_rows else True,
        }
