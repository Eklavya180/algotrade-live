"""Risk management service for position sizing, stop-loss, take-profit, and trailing stops."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass
class RiskConfig:
    """Risk and execution configuration for live, replay, or historical simulation."""

    capital_allocation_pct: float = 20.0
    stop_loss_pct: float = 2.0
    take_profit_pct: float = 5.0
    trailing_stop_pct: float = 2.0
    enable_stop_loss: bool = True
    enable_take_profit: bool = True
    enable_trailing_stop: bool = False
    max_open_positions: int = 5

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "RiskConfig":
        if not data:
            return cls()
        return cls(
            capital_allocation_pct=float(data.get("capital_allocation_pct", 20.0)),
            stop_loss_pct=float(data.get("stop_loss_pct", 2.0)),
            take_profit_pct=float(data.get("take_profit_pct", 5.0)),
            trailing_stop_pct=float(data.get("trailing_stop_pct", 2.0)),
            enable_stop_loss=bool(data.get("enable_stop_loss", True)),
            enable_take_profit=bool(data.get("enable_take_profit", True)),
            enable_trailing_stop=bool(data.get("enable_trailing_stop", False)),
            max_open_positions=int(data.get("max_open_positions", 5)),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "capital_allocation_pct": self.capital_allocation_pct,
            "stop_loss_pct": self.stop_loss_pct,
            "take_profit_pct": self.take_profit_pct,
            "trailing_stop_pct": self.trailing_stop_pct,
            "enable_stop_loss": self.enable_stop_loss,
            "enable_take_profit": self.enable_take_profit,
            "enable_trailing_stop": self.enable_trailing_stop,
            "max_open_positions": self.max_open_positions,
        }


class RiskManager:
    """Evaluates position sizing, live tick exits, and intracandle/gap risk exits."""

    def __init__(self, config: RiskConfig):
        if not (0 < config.capital_allocation_pct <= 100.0):
            raise ValueError("Capital allocation percentage must be in (0, 100].")
        if config.stop_loss_pct < 0 or config.take_profit_pct < 0 or config.trailing_stop_pct < 0:
            raise ValueError("Risk percentages cannot be negative.")
        self.config = config

    def compute_allocated_cash(self, available_cash: float, portfolio_equity: float) -> float:
        target = portfolio_equity * (self.config.capital_allocation_pct / 100.0)
        return max(0.0, min(available_cash, target))

    def initial_levels(self, entry_price: float) -> dict[str, float | None]:
        stop_price = (
            entry_price * (1.0 - self.config.stop_loss_pct / 100.0)
            if self.config.enable_stop_loss and self.config.stop_loss_pct > 0
            else None
        )
        target_price = (
            entry_price * (1.0 + self.config.take_profit_pct / 100.0)
            if self.config.enable_take_profit and self.config.take_profit_pct > 0
            else None
        )
        trailing_stop_price = (
            entry_price * (1.0 - self.config.trailing_stop_pct / 100.0)
            if self.config.enable_trailing_stop and self.config.trailing_stop_pct > 0
            else None
        )
        return {
            "stop_loss_price": stop_price,
            "take_profit_price": target_price,
            "trailing_stop_price": trailing_stop_price,
            "highest_price": entry_price,
        }

    def effective_stop_price(self, levels: dict[str, float | None]) -> tuple[float | None, str]:
        sl = levels.get("stop_loss_price")
        tsl = levels.get("trailing_stop_price")
        if sl is not None and tsl is not None:
            return (tsl, "TRAILING_STOP") if tsl >= sl else (sl, "STOP_LOSS")
        if tsl is not None:
            return tsl, "TRAILING_STOP"
        if sl is not None:
            return sl, "STOP_LOSS"
        return None, ""

    def evaluate_tick(
        self,
        price: float,
        levels: dict[str, float | None],
    ) -> tuple[float | None, str | None]:
        """Evaluate live tick price against SL, TP, and trailing SL."""
        stop_price, stop_reason = self.effective_stop_price(levels)
        target_price = levels.get("take_profit_price")

        if stop_price is not None and price <= stop_price:
            return price, stop_reason
        if target_price is not None and price >= target_price:
            return price, "TAKE_PROFIT"

        if self.config.enable_trailing_stop and self.config.trailing_stop_pct > 0:
            prev_high = levels.get("highest_price") or price
            if price > prev_high:
                levels["highest_price"] = price
                levels["trailing_stop_price"] = price * (1.0 - self.config.trailing_stop_pct / 100.0)
        return None, None

    def evaluate_candle(
        self,
        candle_open: float,
        candle_high: float,
        candle_low: float,
        levels: dict[str, float | None],
    ) -> tuple[float | None, str | None]:
        """Conservative gap & intracandle exit evaluation (SL takes priority over TP if both hit)."""
        stop_price, stop_reason = self.effective_stop_price(levels)
        target_price = levels.get("take_profit_price")

        if stop_price is not None and candle_open <= stop_price:
            return candle_open, f"{stop_reason}_GAP"
        if target_price is not None and candle_open >= target_price:
            return candle_open, "TAKE_PROFIT_GAP"

        stop_hit = stop_price is not None and candle_low <= stop_price
        target_hit = target_price is not None and candle_high >= target_price

        if stop_hit and target_hit:
            return stop_price, stop_reason
        if stop_hit:
            return stop_price, stop_reason
        if target_hit:
            return target_price, "TAKE_PROFIT"

        if self.config.enable_trailing_stop and self.config.trailing_stop_pct > 0:
            prev_high = levels.get("highest_price") or candle_high
            new_high = max(prev_high, candle_high)
            levels["highest_price"] = new_high
            levels["trailing_stop_price"] = new_high * (1.0 - self.config.trailing_stop_pct / 100.0)

        return None, None
