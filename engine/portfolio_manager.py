"""Independent virtual portfolio manager for live strategies, manual paper trading, and TradingView."""

from __future__ import annotations

import math
import uuid
from datetime import datetime, timezone
from typing import Any

from database import db
from database.models import (
    ApplicationSettings,
    ComparisonSession,
    EquitySnapshot,
    Holding,
    SimulatedOrder,
    StrategyPortfolio,
    Trade,
)
from engine.performance_metrics import calculate_performance_metrics, compute_drawdown_series
from services.data_loader import infer_asset_metadata


class PortfolioError(ValueError):
    """Raised when a simulated order or portfolio operation is invalid."""


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class PortfolioManager:
    """Manages isolated StrategyPortfolios in SQLite."""

    @staticmethod
    def get_settings() -> ApplicationSettings:
        settings = ApplicationSettings.query.first()
        if settings is None:
            settings = ApplicationSettings()
            db.session.add(settings)
            db.session.commit()
        return settings

    @classmethod
    def get_system_session(cls) -> ComparisonSession:
        sess = ComparisonSession.query.filter_by(execution_mode="SYSTEM_PAPER").first()
        if sess is None:
            settings = cls.get_settings()
            sess = ComparisonSession(
                name="Standalone Paper & TradingView Portfolios",
                symbol="RELIANCE",
                exchange="NSE",
                timeframe="1m",
                execution_mode="SYSTEM_PAPER",
                simulation_mode="POSITIONAL",
                status="RUNNING",
                initial_capital_per_strategy=settings.default_initial_capital,
                fee_pct=settings.transaction_fee_pct,
                slippage_pct=settings.slippage_pct,
            )
            db.session.add(sess)
            db.session.flush()
        return sess

    @classmethod
    def get_portfolio_by_key(cls, strategy_name: str = "MANUAL_PAPER") -> StrategyPortfolio:
        """Return standalone `MANUAL_PAPER` or `TRADINGVIEW_WEBHOOK` portfolio."""
        sys_sess = cls.get_system_session()
        p = StrategyPortfolio.query.filter_by(session_id=sys_sess.id, strategy_name=strategy_name).first()
        if p is None:
            settings = cls.get_settings()
            disp = "TradingView Webhook Portfolio" if strategy_name == "TRADINGVIEW_WEBHOOK" else "Manual Paper Trading"
            color = "#06B6D4" if strategy_name == "TRADINGVIEW_WEBHOOK" else "#3B82F6"
            p = StrategyPortfolio(
                session_id=sys_sess.id,
                strategy_name=strategy_name,
                display_name=disp,
                color_hex=color,
                currency=settings.currency,
                initial_capital=settings.default_initial_capital,
                available_cash=settings.default_initial_capital,
                realized_pnl=0.0,
            )
            db.session.add(p)
            db.session.flush()
            db.session.add(
                EquitySnapshot(
                    session_id=sys_sess.id,
                    portfolio_id=p.id,
                    cash=p.available_cash,
                    holdings_value=0.0,
                    total_equity=p.available_cash,
                    realized_pnl=0.0,
                    unrealized_pnl=0.0,
                    drawdown_pct=0.0,
                    note="Initial virtual funding",
                )
            )
            db.session.commit()
        return p

    @classmethod
    def get_portfolio(cls) -> StrategyPortfolio:
        """Backward-compatible accessor returning the primary manual paper trading portfolio."""
        return cls.get_portfolio_by_key("MANUAL_PAPER")

    @staticmethod
    def _normalize_quantity(symbol: str, quantity: float) -> tuple[float, str]:
        meta = infer_asset_metadata(symbol)
        asset_type = meta["asset_type"]
        if quantity <= 0:
            raise PortfolioError("Order quantity must be strictly positive.")
        if asset_type == "CRYPTO":
            qty = round(float(quantity), 6)
        else:
            qty = float(math.floor(float(quantity)))
            if qty <= 0:
                raise PortfolioError("Stock quantity must be at least 1 whole share.")
        return qty, asset_type

    @classmethod
    def record_snapshot(
        cls,
        portfolio: StrategyPortfolio,
        price_overrides: dict[str, float] | None = None,
        note: str = "",
        commit: bool = False,
    ) -> EquitySnapshot:
        holdings = Holding.query.filter_by(portfolio_id=portfolio.id).all()
        holdings_value = 0.0
        total_cost = 0.0
        for h in holdings:
            mark_price = (price_overrides or {}).get(h.symbol, h.avg_entry_price)
            holdings_value += h.quantity * mark_price
            total_cost += h.total_cost

        unrealized = holdings_value - total_cost
        total_equity = portfolio.available_cash + holdings_value

        prev_snaps = (
            EquitySnapshot.query.filter_by(portfolio_id=portfolio.id)
            .with_entities(EquitySnapshot.total_equity)
            .all()
        )
        peak = max([portfolio.initial_capital] + [s[0] for s in prev_snaps] + [total_equity])
        dd_pct = ((total_equity - peak) / peak * 100.0) if peak > 0 else 0.0

        snap = EquitySnapshot(
            session_id=portfolio.session_id,
            portfolio_id=portfolio.id,
            cash=round(portfolio.available_cash, 2),
            holdings_value=round(holdings_value, 2),
            total_equity=round(total_equity, 2),
            realized_pnl=round(portfolio.realized_pnl, 2),
            unrealized_pnl=round(unrealized, 2),
            drawdown_pct=round(abs(min(0.0, dd_pct)), 2),
            note=note[:120] if note else None,
        )
        db.session.add(snap)
        if commit:
            db.session.commit()
        return snap

    @classmethod
    def execute_buy(
        cls,
        symbol: str,
        quantity: float,
        price: float,
        source: str = "MANUAL",
        strategy_name: str = "Manual Paper Trade",
        fee_pct: float | None = None,
        slippage_pct: float | None = None,
        reason: str = "Paper BUY order",
        commit: bool = True,
        portfolio: StrategyPortfolio | None = None,
        exchange: str = "NSE",
        risk_levels: dict[str, float | None] | None = None,
        signal_timestamp: str | None = None,
    ) -> SimulatedOrder:
        """Execute a virtual BUY order inside the target StrategyPortfolio."""
        clean_symbol = (symbol or "").strip().upper()
        if not clean_symbol:
            raise PortfolioError("Symbol is required.")
        if price is None or float(price) <= 0:
            raise PortfolioError("Execution price must be strictly positive.")

        req_price = float(price)
        qty, asset_type = cls._normalize_quantity(clean_symbol, float(quantity))

        target_portfolio = portfolio or cls.get_portfolio_by_key("MANUAL_PAPER")
        settings = cls.get_settings()

        eff_fee_pct = settings.transaction_fee_pct if fee_pct is None else float(fee_pct)
        eff_slip_pct = settings.slippage_pct if slippage_pct is None else float(slippage_pct)

        exec_price = req_price * (1.0 + eff_slip_pct / 100.0)
        slippage_cost = (exec_price - req_price) * qty
        gross_value = qty * exec_price
        fee = gross_value * (eff_fee_pct / 100.0)
        total_cost = gross_value + fee

        if total_cost > target_portfolio.available_cash + 1e-6:
            raise PortfolioError(
                f"Insufficient virtual cash: required {total_cost:,.2f}, "
                f"available {target_portfolio.available_cash:,.2f}."
            )

        target_portfolio.available_cash = max(0.0, target_portfolio.available_cash - total_cost)

        holding = Holding.query.filter_by(portfolio_id=target_portfolio.id, symbol=clean_symbol).first()
        if holding is None:
            holding = Holding(
                portfolio_id=target_portfolio.id,
                symbol=clean_symbol,
                exchange=exchange.upper(),
                asset_type=asset_type,
                quantity=qty,
                avg_entry_price=exec_price,
                total_cost=total_cost,
                stop_loss_price=(risk_levels or {}).get("stop_loss_price"),
                take_profit_price=(risk_levels or {}).get("take_profit_price"),
                trailing_stop_price=(risk_levels or {}).get("trailing_stop_price"),
                highest_price=(risk_levels or {}).get("highest_price") or exec_price,
            )
            db.session.add(holding)
        else:
            new_qty = holding.quantity + qty
            new_avg = ((holding.avg_entry_price * holding.quantity) + (exec_price * qty)) / new_qty
            holding.quantity = round(new_qty, 6)
            holding.avg_entry_price = new_avg
            holding.total_cost = holding.total_cost + total_cost

        order = SimulatedOrder(
            session_id=target_portfolio.session_id,
            portfolio_id=target_portfolio.id,
            symbol=clean_symbol,
            exchange=exchange.upper(),
            side="BUY",
            order_type="WEBHOOK" if source in ("TRADINGVIEW", "SIMULATOR") else "MARKET",
            quantity=qty,
            requested_price=req_price,
            executed_price=exec_price,
            fee=round(fee, 2),
            slippage_cost=round(slippage_cost, 2),
            total_amount=round(total_cost, 2),
            status="FILLED",
            source=source,
            strategy_name=strategy_name,
            reason=reason,
            signal_timestamp=signal_timestamp,
        )
        db.session.add(order)
        db.session.flush()

        cls.record_snapshot(target_portfolio, {clean_symbol: req_price}, note=f"BUY {qty} {clean_symbol}")
        if commit:
            db.session.commit()
        return order

    @classmethod
    def execute_sell(
        cls,
        symbol: str,
        quantity: float,
        price: float,
        source: str = "MANUAL",
        strategy_name: str = "Manual Paper Trade",
        fee_pct: float | None = None,
        slippage_pct: float | None = None,
        exit_reason: str = "MANUAL_SELL",
        commit: bool = True,
        portfolio: StrategyPortfolio | None = None,
        exchange: str = "NSE",
        signal_timestamp: str | None = None,
    ) -> tuple[SimulatedOrder, Trade]:
        """Execute a virtual SELL order, close/reduce holding, and record Trade PnL."""
        clean_symbol = (symbol or "").strip().upper()
        if not clean_symbol:
            raise PortfolioError("Symbol is required.")
        if price is None or float(price) <= 0:
            raise PortfolioError("Execution price must be strictly positive.")

        req_price = float(price)
        qty, _ = cls._normalize_quantity(clean_symbol, float(quantity))

        target_portfolio = portfolio or cls.get_portfolio_by_key("MANUAL_PAPER")
        settings = cls.get_settings()

        holding = Holding.query.filter_by(portfolio_id=target_portfolio.id, symbol=clean_symbol).first()
        if holding is None or holding.quantity <= 0:
            raise PortfolioError(f"No open virtual holding found for '{clean_symbol}'.")
        if qty > holding.quantity + 1e-6:
            raise PortfolioError(
                f"Cannot sell {qty} of '{clean_symbol}'; only {holding.quantity} held."
            )
        qty = min(qty, holding.quantity)

        eff_fee_pct = settings.transaction_fee_pct if fee_pct is None else float(fee_pct)
        eff_slip_pct = settings.slippage_pct if slippage_pct is None else float(slippage_pct)

        exec_price = req_price * (1.0 - eff_slip_pct / 100.0)
        slippage_cost = (req_price - exec_price) * qty
        gross_proceeds = qty * exec_price
        exit_fee = gross_proceeds * (eff_fee_pct / 100.0)
        net_proceeds = gross_proceeds - exit_fee

        fraction = qty / holding.quantity
        cost_basis = holding.total_cost * fraction
        entry_fee_portion = max(0.0, cost_basis - (holding.avg_entry_price * qty))

        gross_pnl = (exec_price - holding.avg_entry_price) * qty
        total_charges = entry_fee_portion + exit_fee
        net_pnl = net_proceeds - cost_basis
        ret_pct = (net_pnl / cost_basis * 100.0) if cost_basis > 0 else 0.0

        target_portfolio.available_cash += net_proceeds
        target_portfolio.realized_pnl += net_pnl

        entry_dt = holding.opened_at or holding.updated_at or _utcnow()
        entry_px = holding.avg_entry_price

        remaining_qty = round(holding.quantity - qty, 6)
        if remaining_qty <= 1e-6:
            db.session.delete(holding)
        else:
            holding.quantity = remaining_qty
            holding.total_cost = max(0.0, holding.total_cost - cost_basis)

        order = SimulatedOrder(
            session_id=target_portfolio.session_id,
            portfolio_id=target_portfolio.id,
            symbol=clean_symbol,
            exchange=exchange.upper(),
            side="SELL",
            order_type="WEBHOOK" if source in ("TRADINGVIEW", "SIMULATOR") else "MARKET",
            quantity=qty,
            requested_price=req_price,
            executed_price=exec_price,
            fee=round(exit_fee, 2),
            slippage_cost=round(slippage_cost, 2),
            total_amount=round(net_proceeds, 2),
            status="FILLED",
            source=source,
            strategy_name=strategy_name,
            reason=exit_reason,
            signal_timestamp=signal_timestamp,
        )
        db.session.add(order)

        trade = Trade(
            session_id=target_portfolio.session_id,
            portfolio_id=target_portfolio.id,
            trade_ref=f"TRD-{uuid.uuid4().hex[:8].upper()}",
            symbol=clean_symbol,
            strategy_name=strategy_name,
            source=source,
            entry_date=entry_dt,
            entry_price=round(entry_px, 4),
            exit_date=_utcnow(),
            exit_price=round(exec_price, 4),
            quantity=round(qty, 6),
            total_investment=round(cost_basis, 2),
            gross_pnl=round(gross_pnl, 2),
            transaction_charges=round(total_charges, 2),
            net_pnl=round(net_pnl, 2),
            return_pct=round(ret_pct, 2),
            remaining_balance=round(target_portfolio.available_cash, 2),
            exit_reason=exit_reason,
        )
        db.session.add(trade)
        db.session.flush()

        cls.record_snapshot(target_portfolio, {clean_symbol: req_price}, note=f"SELL {qty} {clean_symbol}")
        if commit:
            db.session.commit()
        return order, trade

    @classmethod
    def get_portfolio_summary(
        cls,
        portfolio: StrategyPortfolio,
        market_prices: dict[str, float] | None = None,
        is_live_session: bool = False,
    ) -> dict[str, Any]:
        """Compute valuation, holdings, analytics, and equity curve for one StrategyPortfolio."""
        holdings = Holding.query.filter_by(portfolio_id=portfolio.id).order_by(Holding.symbol.asc()).all()
        trades = Trade.query.filter_by(portfolio_id=portfolio.id).order_by(Trade.exit_date.asc()).all()
        snapshots = (
            EquitySnapshot.query.filter_by(portfolio_id=portfolio.id)
            .order_by(EquitySnapshot.timestamp.asc(), EquitySnapshot.id.asc())
            .all()
        )

        invested_capital = 0.0
        holdings_market_value = 0.0
        holdings_list = []

        for h in holdings:
            cur_price = (market_prices or {}).get(h.symbol, h.avg_entry_price)
            mkt_val = h.quantity * cur_price
            unrealized = mkt_val - h.total_cost
            unrealized_pct = (unrealized / h.total_cost * 100.0) if h.total_cost > 0 else 0.0
            invested_capital += h.total_cost
            holdings_market_value += mkt_val

            item = h.to_dict()
            item["current_price"] = round(cur_price, 4)
            item["market_value"] = round(mkt_val, 2)
            item["unrealized_pnl"] = round(unrealized, 2)
            item["unrealized_pnl_pct"] = round(unrealized_pct, 2)
            holdings_list.append(item)

        unrealized_total = holdings_market_value - invested_capital
        total_equity = portfolio.available_cash + holdings_market_value
        total_pnl = total_equity - portfolio.initial_capital

        trade_dicts = [t.to_dict() for t in trades]
        snapshot_dicts = [s.to_dict() for s in snapshots]

        analytics = calculate_performance_metrics(
            initial_capital=portfolio.initial_capital,
            final_equity=total_equity,
            available_balance=portfolio.available_cash,
            invested_capital=invested_capital,
            trades=trade_dicts,
            equity_curve=snapshot_dicts,
            realized_pnl=portfolio.realized_pnl,
            unrealized_pnl=unrealized_total,
            is_live_session=is_live_session,
        )

        return {
            "portfolio": {
                **portfolio.to_dict(),
                "invested_capital": round(invested_capital, 2),
                "holdings_market_value": round(holdings_market_value, 2),
                "unrealized_pnl": round(unrealized_total, 2),
                "total_pnl": round(total_pnl, 2),
                "total_equity": round(total_equity, 2),
                "return_pct": round(
                    (total_pnl / portfolio.initial_capital * 100.0) if portfolio.initial_capital > 0 else 0.0, 2
                ),
            },
            "holdings": holdings_list,
            "analytics": analytics,
            "equity_curve": snapshot_dicts,
        }

    @classmethod
    def get_summary(
        cls,
        market_prices: dict[str, float] | None = None,
        strategy_key: str = "MANUAL_PAPER",
    ) -> dict[str, Any]:
        """Return summary for the standalone manual paper trading (or TradingView) portfolio."""
        portfolio = cls.get_portfolio_by_key(strategy_key)
        return cls.get_portfolio_summary(portfolio, market_prices=market_prices)

    @classmethod
    def reset_portfolio(
        cls,
        new_initial_capital: float | None = None,
        new_currency: str | None = None,
        strategy_key: str = "MANUAL_PAPER",
    ) -> dict[str, Any]:
        """Reset a standalone paper portfolio back to clean funded state."""
        portfolio = cls.get_portfolio_by_key(strategy_key)
        settings = cls.get_settings()

        capital = float(new_initial_capital) if new_initial_capital is not None else settings.default_initial_capital
        if capital <= 0:
            raise PortfolioError("Initial capital must be strictly positive.")
        currency = new_currency or settings.currency

        Holding.query.filter_by(portfolio_id=portfolio.id).delete()
        SimulatedOrder.query.filter_by(portfolio_id=portfolio.id).delete()
        Trade.query.filter_by(portfolio_id=portfolio.id).delete()
        EquitySnapshot.query.filter_by(portfolio_id=portfolio.id).delete()

        portfolio.initial_capital = capital
        portfolio.available_cash = capital
        portfolio.realized_pnl = 0.0
        portfolio.currency = currency

        db.session.flush()
        db.session.add(
            EquitySnapshot(
                session_id=portfolio.session_id,
                portfolio_id=portfolio.id,
                cash=capital,
                holdings_value=0.0,
                total_equity=capital,
                realized_pnl=0.0,
                unrealized_pnl=0.0,
                drawdown_pct=0.0,
                note="Portfolio reset",
            )
        )
        db.session.commit()
        return cls.get_portfolio_summary(portfolio)
