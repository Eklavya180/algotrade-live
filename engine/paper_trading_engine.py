"""Automated Paper Trading Engine for live streaming and market replay sessions."""

from __future__ import annotations

import math
from typing import Any

from database import db
from database.models import Holding, StrategyPortfolio
from engine.portfolio_manager import PortfolioError, PortfolioManager
from engine.risk_manager import RiskConfig, RiskManager


class PaperTradingEngine:
    """Executes strategy signals and live risk exits independently per StrategyPortfolio.

    Enforces:
    - Pending orders queued at candle close execute at the NEXT eligible price update.
    - Identical price events are applied uniformly to strategies with matching pending orders.
    - Integer share quantities for NSE/BSE stocks.
    - No negative cash, no short selling, no duplicate open positions per `(portfolio_id, symbol)`.
    - Intraday mode squareoff support vs Positional mode persistence.
    """

    def __init__(
        self,
        risk_config: RiskConfig,
        fee_pct: float = 0.1,
        slippage_pct: float = 0.05,
        simulation_mode: str = "INTRADAY",
    ) -> None:
        self.risk_config = risk_config
        self.risk_manager = RiskManager(risk_config)
        self.fee_pct = float(fee_pct)
        self.slippage_pct = float(slippage_pct)
        self.simulation_mode = simulation_mode.upper()
        # portfolio_id -> pending order dict {side, symbol, exchange, signal_timestamp, explanation}
        self._pending_orders: dict[int, dict[str, Any]] = {}

    def queue_signal(
        self,
        portfolio: StrategyPortfolio,
        signal: dict[str, Any],
        exchange: str = "NSE",
    ) -> None:
        """Queue a BUY or SELL signal generated on candle close for next eligible price fill."""
        sig_type = signal.get("signal_type", "HOLD")
        if sig_type not in ("BUY", "SELL"):
            return
        self._pending_orders[portfolio.id] = {
            "side": sig_type,
            "symbol": signal["symbol"].upper(),
            "exchange": exchange.upper(),
            "strategy_name": signal["strategy_name"],
            "signal_timestamp": signal.get("signal_timestamp", ""),
            "explanation": signal.get("explanation", ""),
        }

    def execute_pending_at_price(
        self,
        portfolios: list[StrategyPortfolio],
        symbol: str,
        price: float,
        exchange: str = "NSE",
        source: str = "STRATEGY",
    ) -> list[dict[str, Any]]:
        """Execute any pending BUY/SELL orders at the eligible market price."""
        events: list[dict[str, Any]] = []
        sym = symbol.upper()

        for p in portfolios:
            pending = self._pending_orders.get(p.id)
            if not pending or pending["symbol"] != sym:
                continue
            self._pending_orders.pop(p.id, None)

            side = pending["side"]
            existing_holding = Holding.query.filter_by(portfolio_id=p.id, symbol=sym).first()

            try:
                if side == "BUY":
                    # Prevent duplicate open positions for the same strategy & symbol
                    if existing_holding is not None and existing_holding.quantity > 0:
                        continue
                    open_count = Holding.query.filter_by(portfolio_id=p.id).count()
                    if open_count >= self.risk_config.max_open_positions:
                        continue

                    allocated_cash = self.risk_manager.compute_allocated_cash(
                        p.available_cash, p.available_cash
                    )
                    exec_buy_est = price * (1.0 + self.slippage_pct / 100.0)
                    unit_cost = exec_buy_est * (1.0 + self.fee_pct / 100.0)
                    qty = math.floor(allocated_cash / unit_cost) if unit_cost > 0 else 0
                    if qty <= 0:
                        continue

                    levels = self.risk_manager.initial_levels(exec_buy_est)
                    order = PortfolioManager.execute_buy(
                        symbol=sym,
                        quantity=float(qty),
                        price=price,
                        source=source,
                        strategy_name=p.strategy_name,
                        fee_pct=self.fee_pct,
                        slippage_pct=self.slippage_pct,
                        reason=pending["explanation"][:250] or "Strategy BUY signal",
                        commit=False,
                        portfolio=p,
                        exchange=exchange,
                        risk_levels=levels,
                        signal_timestamp=pending["signal_timestamp"],
                    )
                    db.session.commit()
                    events.append(
                        {
                            "portfolio_id": p.id,
                            "strategy_name": p.strategy_name,
                            "display_name": p.display_name,
                            "order": order.to_dict(),
                            "trade": None,
                            "message": f"{p.display_name} | Purchased {int(order.quantity)} {sym} @ ₹{order.executed_price:,.2f}",
                        }
                    )

                elif side == "SELL":
                    if existing_holding is None or existing_holding.quantity <= 0:
                        continue
                    order, trade = PortfolioManager.execute_sell(
                        symbol=sym,
                        quantity=existing_holding.quantity,
                        price=price,
                        source=source,
                        strategy_name=p.strategy_name,
                        fee_pct=self.fee_pct,
                        slippage_pct=self.slippage_pct,
                        exit_reason="STRATEGY_SIGNAL",
                        commit=False,
                        portfolio=p,
                        exchange=exchange,
                        signal_timestamp=pending["signal_timestamp"],
                    )
                    db.session.commit()
                    events.append(
                        {
                            "portfolio_id": p.id,
                            "strategy_name": p.strategy_name,
                            "display_name": p.display_name,
                            "order": order.to_dict(),
                            "trade": trade.to_dict(),
                            "message": (
                                f"{p.display_name} | Sold {int(order.quantity)} {sym} @ ₹{order.executed_price:,.2f} "
                                f"(Net PnL: {trade.net_pnl:+,.2f})"
                            ),
                        }
                    )
            except PortfolioError:
                db.session.rollback()

        return events

    def check_risk_on_tick(
        self,
        portfolios: list[StrategyPortfolio],
        symbol: str,
        price: float,
        exchange: str = "NSE",
        source: str = "RISK_EXIT",
    ) -> list[dict[str, Any]]:
        """Monitor open holdings against live prices for Stop Loss, Take Profit, and Trailing Stop."""
        events: list[dict[str, Any]] = []
        sym = symbol.upper()
        for p in portfolios:
            holding = Holding.query.filter_by(portfolio_id=p.id, symbol=sym).first()
            if holding is None or holding.quantity <= 0:
                continue

            levels = {
                "stop_loss_price": holding.stop_loss_price,
                "take_profit_price": holding.take_profit_price,
                "trailing_stop_price": holding.trailing_stop_price,
                "highest_price": holding.highest_price or holding.avg_entry_price,
            }
            trigger_px, trigger_reason = self.risk_manager.evaluate_tick(price, levels)

            # Persist trailing stop progression if high watermark rose
            if levels["highest_price"] != holding.highest_price:
                holding.highest_price = levels["highest_price"]
                holding.trailing_stop_price = levels["trailing_stop_price"]
                db.session.commit()

            if trigger_px is not None and trigger_reason is not None:
                try:
                    order, trade = PortfolioManager.execute_sell(
                        symbol=sym,
                        quantity=holding.quantity,
                        price=trigger_px,
                        source=source,
                        strategy_name=p.strategy_name,
                        fee_pct=self.fee_pct,
                        slippage_pct=self.slippage_pct,
                        exit_reason=trigger_reason,
                        commit=True,
                        portfolio=p,
                        exchange=exchange,
                    )
                    events.append(
                        {
                            "portfolio_id": p.id,
                            "strategy_name": p.strategy_name,
                            "display_name": p.display_name,
                            "order": order.to_dict(),
                            "trade": trade.to_dict(),
                            "message": (
                                f"{p.display_name} | {trigger_reason} triggered on {sym} @ ₹{order.executed_price:,.2f} "
                                f"(Net PnL: {trade.net_pnl:+,.2f})"
                            ),
                        }
                    )
                except PortfolioError:
                    db.session.rollback()
        return events

    def check_risk_on_candle(
        self,
        portfolios: list[StrategyPortfolio],
        candle: dict[str, Any],
        source: str = "RISK_EXIT",
    ) -> list[dict[str, Any]]:
        """Conservative intracandle/gap risk evaluation during OHLC market replay."""
        events: list[dict[str, Any]] = []
        sym = candle["symbol"].upper()
        exch = candle.get("exchange", "NSE")
        c_open = float(candle["open"])
        c_high = float(candle["high"])
        c_low = float(candle["low"])

        for p in portfolios:
            holding = Holding.query.filter_by(portfolio_id=p.id, symbol=sym).first()
            if holding is None or holding.quantity <= 0:
                continue

            levels = {
                "stop_loss_price": holding.stop_loss_price,
                "take_profit_price": holding.take_profit_price,
                "trailing_stop_price": holding.trailing_stop_price,
                "highest_price": holding.highest_price or holding.avg_entry_price,
            }
            trigger_px, trigger_reason = self.risk_manager.evaluate_candle(c_open, c_high, c_low, levels)

            if levels["highest_price"] != holding.highest_price:
                holding.highest_price = levels["highest_price"]
                holding.trailing_stop_price = levels["trailing_stop_price"]
                db.session.commit()

            if trigger_px is not None and trigger_reason is not None:
                try:
                    order, trade = PortfolioManager.execute_sell(
                        symbol=sym,
                        quantity=holding.quantity,
                        price=trigger_px,
                        source=source,
                        strategy_name=p.strategy_name,
                        fee_pct=self.fee_pct,
                        slippage_pct=self.slippage_pct,
                        exit_reason=trigger_reason,
                        commit=True,
                        portfolio=p,
                        exchange=exch,
                    )
                    events.append(
                        {
                            "portfolio_id": p.id,
                            "strategy_name": p.strategy_name,
                            "display_name": p.display_name,
                            "order": order.to_dict(),
                            "trade": trade.to_dict(),
                            "message": (
                                f"{p.display_name} | {trigger_reason} triggered on {sym} @ ₹{order.executed_price:,.2f} "
                                f"(Net PnL: {trade.net_pnl:+,.2f})"
                            ),
                        }
                    )
                except PortfolioError:
                    db.session.rollback()
        return events

    def square_off_intraday(
        self,
        portfolios: list[StrategyPortfolio],
        symbol: str,
        price: float,
        exchange: str = "NSE",
    ) -> list[dict[str, Any]]:
        """Close all open positions at session end when running in INTRADAY mode."""
        if self.simulation_mode != "INTRADAY":
            return []
        events: list[dict[str, Any]] = []
        sym = symbol.upper()
        for p in portfolios:
            holding = Holding.query.filter_by(portfolio_id=p.id, symbol=sym).first()
            if holding is None or holding.quantity <= 0:
                continue
            try:
                order, trade = PortfolioManager.execute_sell(
                    symbol=sym,
                    quantity=holding.quantity,
                    price=price,
                    source="INTRADAY_SQUAREOFF",
                    strategy_name=p.strategy_name,
                    fee_pct=self.fee_pct,
                    slippage_pct=self.slippage_pct,
                    exit_reason="INTRADAY_SQUAREOFF",
                    commit=True,
                    portfolio=p,
                    exchange=exchange,
                )
                events.append(
                    {
                        "portfolio_id": p.id,
                        "strategy_name": p.strategy_name,
                        "display_name": p.display_name,
                        "order": order.to_dict(),
                        "trade": trade.to_dict(),
                        "message": f"{p.display_name} | Intraday square-off {sym} @ ₹{order.executed_price:,.2f}",
                    }
                )
            except PortfolioError:
                db.session.rollback()
        return events
