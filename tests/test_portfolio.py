"""Unit tests for paper trading virtual portfolio accounting and SQLite persistence."""

import pytest

from database.models import Holding, Trade
from services.portfolio_manager import PortfolioError, PortfolioManager


def test_buy_sell_accounting_and_pnl(app):
    with app.app_context():
        # Buy 10 RELIANCE.NS at 1000 with 0.1% fee and 0.05% slippage
        order_buy = PortfolioManager.execute_buy("RELIANCE.NS", 10, 1000.0, fee_pct=0.1, slippage_pct=0.05)
        assert order_buy.executed_price == pytest.approx(1000.5)
        assert order_buy.total_amount == pytest.approx(10005.0 + 10.005, abs=0.02)

        holding = Holding.query.filter_by(symbol="RELIANCE.NS").first()
        assert holding is not None
        assert holding.quantity == 10.0

        # Sell 10 RELIANCE.NS at 1100
        order_sell, trade = PortfolioManager.execute_sell("RELIANCE.NS", 10, 1100.0, fee_pct=0.1, slippage_pct=0.05)
        assert order_sell.executed_price == pytest.approx(1099.45)
        assert trade.gross_pnl == pytest.approx((1099.45 - 1000.5) * 10, abs=0.1)
        assert trade.net_pnl > 900.0
        assert Holding.query.filter_by(symbol="RELIANCE.NS").first() is None
        assert Trade.query.count() == 1


def test_portfolio_rejects_insufficient_cash_and_unowned_sell(app):
    with app.app_context():
        with pytest.raises(PortfolioError, match="Insufficient virtual cash"):
            PortfolioManager.execute_buy("RELIANCE.NS", 500, 1000.0)

        with pytest.raises(PortfolioError, match="No open virtual holding"):
            PortfolioManager.execute_sell("TCS.NS", 5, 3500.0)


def test_portfolio_reset_restores_initial_state(app):
    with app.app_context():
        PortfolioManager.execute_buy("AAPL", 5, 200.0)
        summary = PortfolioManager.reset_portfolio(new_initial_capital=50000.0, new_currency="USD")
        assert summary["portfolio"]["available_cash"] == 50000.0
        assert summary["portfolio"]["currency"] == "USD"
        assert summary["holdings"] == []
