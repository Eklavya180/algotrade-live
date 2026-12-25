"""SQLAlchemy ORM models for AlgoTrade Live (14 core tables + BacktestTrade)."""

import json
from datetime import datetime, timezone
from database import db


def utcnow() -> datetime:
    """Return timezone-naive UTC datetime for consistent SQLite storage."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Instrument(db.Model):
    """Master cash-market instrument metadata (NSE/BSE/Global)."""

    __tablename__ = "instruments"
    __table_args__ = (
        db.UniqueConstraint("symbol", "exchange", name="uq_instrument_sym_exch"),
    )

    id = db.Column(db.Integer, primary_key=True)
    symbol = db.Column(db.String(32), nullable=False, index=True)
    company_name = db.Column(db.String(140), nullable=False)
    exchange = db.Column(db.String(16), nullable=False, default="NSE", index=True)
    segment = db.Column(db.String(16), nullable=False, default="CASH")
    groww_symbol = db.Column(db.String(48), nullable=True)
    exchange_token = db.Column(db.String(32), nullable=True)
    isin = db.Column(db.String(24), nullable=True)
    currency = db.Column(db.String(10), nullable=False, default="INR")
    asset_type = db.Column(db.String(20), nullable=False, default="STOCK")
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "symbol": self.symbol,
            "company_name": self.company_name,
            "exchange": self.exchange,
            "segment": self.segment,
            "groww_symbol": self.groww_symbol,
            "exchange_token": self.exchange_token,
            "isin": self.isin,
            "currency": self.currency,
            "asset_type": self.asset_type,
        }


class Watchlist(db.Model):
    """User's personal NSE/BSE stock watchlist."""

    __tablename__ = "watchlists"
    __table_args__ = (
        db.UniqueConstraint("symbol", "exchange", name="uq_watchlist_sym_exch"),
    )

    id = db.Column(db.Integer, primary_key=True)
    symbol = db.Column(db.String(32), nullable=False, index=True)
    exchange = db.Column(db.String(16), nullable=False, default="NSE")
    notes = db.Column(db.String(200), nullable=True)
    added_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "symbol": self.symbol,
            "exchange": self.exchange,
            "notes": self.notes,
            "added_at": self.added_at.isoformat() if self.added_at else None,
        }


class ComparisonSession(db.Model):
    """Live, Replay, or System Paper-Trading session grouping StrategyPortfolios."""

    __tablename__ = "comparison_sessions"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    symbol = db.Column(db.String(32), nullable=False, index=True)
    exchange = db.Column(db.String(16), nullable=False, default="NSE")
    timeframe = db.Column(db.String(16), nullable=False, default="1m")
    execution_mode = db.Column(db.String(24), nullable=False, default="LIVE")  # LIVE / REPLAY / PAPER
    simulation_mode = db.Column(db.String(20), nullable=False, default="INTRADAY")  # INTRADAY / POSITIONAL
    status = db.Column(db.String(20), nullable=False, default="CREATED", index=True)  # CREATED/RUNNING/PAUSED/STOPPED
    initial_capital_per_strategy = db.Column(db.Float, nullable=False, default=100000.0)
    fee_pct = db.Column(db.Float, nullable=False, default=0.1)
    slippage_pct = db.Column(db.Float, nullable=False, default=0.05)
    risk_config_json = db.Column(db.Text, nullable=False, default="{}")
    strategies_json = db.Column(db.Text, nullable=False, default="[]")
    started_at = db.Column(db.DateTime, nullable=True)
    ended_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow, index=True)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)

    portfolios = db.relationship(
        "StrategyPortfolio", backref="session", lazy=True, cascade="all, delete-orphan"
    )
    signals = db.relationship(
        "Signal", backref="session", lazy=True, cascade="all, delete-orphan"
    )

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "symbol": self.symbol,
            "exchange": self.exchange,
            "timeframe": self.timeframe,
            "execution_mode": self.execution_mode,
            "simulation_mode": self.simulation_mode,
            "status": self.status,
            "initial_capital_per_strategy": self.initial_capital_per_strategy,
            "fee_pct": self.fee_pct,
            "slippage_pct": self.slippage_pct,
            "risk_config": json.loads(self.risk_config_json or "{}"),
            "strategies": json.loads(self.strategies_json or "[]"),
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "ended_at": self.ended_at.isoformat() if self.ended_at else None,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class StrategyConfiguration(db.Model):
    """Saved parameter presets and chart colors for each strategy."""

    __tablename__ = "strategy_configurations"

    id = db.Column(db.Integer, primary_key=True)
    strategy_name = db.Column(db.String(64), unique=True, nullable=False)
    display_name = db.Column(db.String(100), nullable=False)
    parameters_json = db.Column(db.Text, nullable=False, default="{}")
    color_hex = db.Column(db.String(16), nullable=False, default="#3B82F6")
    is_default = db.Column(db.Boolean, nullable=False, default=False)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)

    def get_parameters(self) -> dict:
        return json.loads(self.parameters_json or "{}")

    def set_parameters(self, params: dict) -> None:
        self.parameters_json = json.dumps(params)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "strategy_name": self.strategy_name,
            "display_name": self.display_name,
            "parameters": self.get_parameters(),
            "color_hex": self.color_hex,
            "is_default": self.is_default,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


class StrategyPortfolio(db.Model):
    """Independent virtual wallet allocated to one strategy within a session."""

    __tablename__ = "strategy_portfolios"
    __table_args__ = (
        db.UniqueConstraint("session_id", "strategy_name", name="uq_session_strategy"),
    )

    id = db.Column(db.Integer, primary_key=True)
    session_id = db.Column(
        db.Integer, db.ForeignKey("comparison_sessions.id"), nullable=False, index=True
    )
    strategy_name = db.Column(db.String(64), nullable=False, index=True)
    display_name = db.Column(db.String(100), nullable=False)
    color_hex = db.Column(db.String(16), nullable=False, default="#3B82F6")
    currency = db.Column(db.String(10), nullable=False, default="INR")
    initial_capital = db.Column(db.Float, nullable=False, default=100000.0)
    available_cash = db.Column(db.Float, nullable=False, default=100000.0)
    realized_pnl = db.Column(db.Float, nullable=False, default=0.0)
    parameters_json = db.Column(db.Text, nullable=False, default="{}")
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)

    holdings = db.relationship("Holding", backref="portfolio", lazy=True, cascade="all, delete-orphan")
    orders = db.relationship("SimulatedOrder", backref="portfolio", lazy=True, cascade="all, delete-orphan")
    trades = db.relationship("Trade", backref="portfolio", lazy=True, cascade="all, delete-orphan")
    equity_snapshots = db.relationship(
        "EquitySnapshot", backref="portfolio", lazy=True, cascade="all, delete-orphan"
    )

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "session_id": self.session_id,
            "strategy_name": self.strategy_name,
            "display_name": self.display_name,
            "color_hex": self.color_hex,
            "currency": self.currency,
            "initial_capital": round(self.initial_capital, 2),
            "available_cash": round(self.available_cash, 2),
            "realized_pnl": round(self.realized_pnl, 2),
            "parameters": json.loads(self.parameters_json or "{}"),
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class Holding(db.Model):
    """Open virtual asset position belonging to a StrategyPortfolio."""

    __tablename__ = "holdings"
    __table_args__ = (
        db.UniqueConstraint("portfolio_id", "symbol", name="uq_portfolio_symbol"),
    )

    id = db.Column(db.Integer, primary_key=True)
    portfolio_id = db.Column(
        db.Integer, db.ForeignKey("strategy_portfolios.id"), nullable=False, index=True
    )
    symbol = db.Column(db.String(32), nullable=False, index=True)
    exchange = db.Column(db.String(16), nullable=False, default="NSE")
    asset_type = db.Column(db.String(20), nullable=False, default="STOCK")
    quantity = db.Column(db.Float, nullable=False, default=0.0)
    avg_entry_price = db.Column(db.Float, nullable=False, default=0.0)
    total_cost = db.Column(db.Float, nullable=False, default=0.0)
    stop_loss_price = db.Column(db.Float, nullable=True)
    take_profit_price = db.Column(db.Float, nullable=True)
    trailing_stop_price = db.Column(db.Float, nullable=True)
    highest_price = db.Column(db.Float, nullable=True)
    opened_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "portfolio_id": self.portfolio_id,
            "symbol": self.symbol,
            "exchange": self.exchange,
            "asset_type": self.asset_type,
            "quantity": round(self.quantity, 6),
            "avg_entry_price": round(self.avg_entry_price, 4),
            "total_cost": round(self.total_cost, 2),
            "stop_loss_price": round(self.stop_loss_price, 4) if self.stop_loss_price else None,
            "take_profit_price": round(self.take_profit_price, 4) if self.take_profit_price else None,
            "trailing_stop_price": round(self.trailing_stop_price, 4) if self.trailing_stop_price else None,
            "opened_at": self.opened_at.isoformat() if self.opened_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


class SimulatedOrder(db.Model):
    """Simulated order execution log for strategy, manual, and TradingView trades."""

    __tablename__ = "simulated_orders"

    id = db.Column(db.Integer, primary_key=True)
    session_id = db.Column(
        db.Integer, db.ForeignKey("comparison_sessions.id"), nullable=True, index=True
    )
    portfolio_id = db.Column(
        db.Integer, db.ForeignKey("strategy_portfolios.id"), nullable=False, index=True
    )
    symbol = db.Column(db.String(32), nullable=False, index=True)
    exchange = db.Column(db.String(16), nullable=False, default="NSE")
    side = db.Column(db.String(10), nullable=False)  # BUY or SELL
    order_type = db.Column(db.String(20), nullable=False, default="MARKET")
    quantity = db.Column(db.Float, nullable=False)
    requested_price = db.Column(db.Float, nullable=False)
    executed_price = db.Column(db.Float, nullable=False)
    fee = db.Column(db.Float, nullable=False, default=0.0)
    slippage_cost = db.Column(db.Float, nullable=False, default=0.0)
    total_amount = db.Column(db.Float, nullable=False)
    status = db.Column(db.String(20), nullable=False, default="FILLED")
    source = db.Column(db.String(30), nullable=False, default="STRATEGY")  # STRATEGY / MANUAL / TRADINGVIEW / SIMULATOR
    strategy_name = db.Column(db.String(64), nullable=True)
    reason = db.Column(db.String(255), nullable=True)
    signal_timestamp = db.Column(db.String(40), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow, index=True)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "session_id": self.session_id,
            "portfolio_id": self.portfolio_id,
            "symbol": self.symbol,
            "exchange": self.exchange,
            "side": self.side,
            "order_type": self.order_type,
            "quantity": round(self.quantity, 6),
            "requested_price": round(self.requested_price, 4),
            "executed_price": round(self.executed_price, 4),
            "fee": round(self.fee, 2),
            "slippage_cost": round(self.slippage_cost, 2),
            "total_amount": round(self.total_amount, 2),
            "status": self.status,
            "source": self.source,
            "strategy_name": self.strategy_name,
            "reason": self.reason,
            "signal_timestamp": self.signal_timestamp,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class Trade(db.Model):
    """Completed round-trip simulated trade with realized PnL."""

    __tablename__ = "trades"

    id = db.Column(db.Integer, primary_key=True)
    session_id = db.Column(
        db.Integer, db.ForeignKey("comparison_sessions.id"), nullable=True, index=True
    )
    portfolio_id = db.Column(
        db.Integer, db.ForeignKey("strategy_portfolios.id"), nullable=False, index=True
    )
    trade_ref = db.Column(db.String(40), unique=True, nullable=False, index=True)
    symbol = db.Column(db.String(32), nullable=False, index=True)
    strategy_name = db.Column(db.String(64), nullable=False, default="Manual Paper Trade")
    source = db.Column(db.String(30), nullable=False, default="STRATEGY")
    entry_date = db.Column(db.DateTime, nullable=False)
    entry_price = db.Column(db.Float, nullable=False)
    exit_date = db.Column(db.DateTime, nullable=False, index=True)
    exit_price = db.Column(db.Float, nullable=False)
    quantity = db.Column(db.Float, nullable=False)
    total_investment = db.Column(db.Float, nullable=False)
    gross_pnl = db.Column(db.Float, nullable=False)
    transaction_charges = db.Column(db.Float, nullable=False)
    net_pnl = db.Column(db.Float, nullable=False)
    return_pct = db.Column(db.Float, nullable=False)
    remaining_balance = db.Column(db.Float, nullable=False)
    exit_reason = db.Column(db.String(64), nullable=False, default="STRATEGY_SIGNAL")
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "session_id": self.session_id,
            "portfolio_id": self.portfolio_id,
            "trade_ref": self.trade_ref,
            "symbol": self.symbol,
            "strategy_name": self.strategy_name,
            "source": self.source,
            "entry_date": self.entry_date.isoformat() if self.entry_date else None,
            "entry_price": round(self.entry_price, 4),
            "exit_date": self.exit_date.isoformat() if self.exit_date else None,
            "exit_price": round(self.exit_price, 4),
            "quantity": round(self.quantity, 6),
            "total_investment": round(self.total_investment, 2),
            "gross_pnl": round(self.gross_pnl, 2),
            "transaction_charges": round(self.transaction_charges, 2),
            "net_pnl": round(self.net_pnl, 2),
            "return_pct": round(self.return_pct, 2),
            "remaining_balance": round(self.remaining_balance, 2),
            "exit_reason": self.exit_reason,
        }


class Signal(db.Model):
    """Structured BUY/SELL/HOLD signal event emitted after candle close."""

    __tablename__ = "signals"

    id = db.Column(db.Integer, primary_key=True)
    session_id = db.Column(
        db.Integer, db.ForeignKey("comparison_sessions.id"), nullable=True, index=True
    )
    strategy_name = db.Column(db.String(64), nullable=False, index=True)
    symbol = db.Column(db.String(32), nullable=False, index=True)
    signal_type = db.Column(db.String(10), nullable=False)  # BUY / SELL / HOLD
    signal_timestamp = db.Column(db.String(40), nullable=False, index=True)
    reference_price = db.Column(db.Float, nullable=False)
    indicators_json = db.Column(db.Text, nullable=False, default="{}")
    explanation = db.Column(db.String(255), nullable=False)
    executed = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "session_id": self.session_id,
            "strategy_name": self.strategy_name,
            "symbol": self.symbol,
            "signal_type": self.signal_type,
            "signal_timestamp": self.signal_timestamp,
            "reference_price": round(self.reference_price, 4),
            "indicators": json.loads(self.indicators_json or "{}"),
            "explanation": self.explanation,
            "executed": self.executed,
        }


class EquitySnapshot(db.Model):
    """Sampled time-series equity snapshots for StrategyPortfolios."""

    __tablename__ = "equity_snapshots"

    id = db.Column(db.Integer, primary_key=True)
    session_id = db.Column(
        db.Integer, db.ForeignKey("comparison_sessions.id"), nullable=True, index=True
    )
    portfolio_id = db.Column(
        db.Integer, db.ForeignKey("strategy_portfolios.id"), nullable=False, index=True
    )
    timestamp = db.Column(db.DateTime, nullable=False, default=utcnow, index=True)
    cash = db.Column(db.Float, nullable=False)
    holdings_value = db.Column(db.Float, nullable=False, default=0.0)
    total_equity = db.Column(db.Float, nullable=False)
    realized_pnl = db.Column(db.Float, nullable=False, default=0.0)
    unrealized_pnl = db.Column(db.Float, nullable=False, default=0.0)
    drawdown_pct = db.Column(db.Float, nullable=False, default=0.0)
    note = db.Column(db.String(120), nullable=True)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "session_id": self.session_id,
            "portfolio_id": self.portfolio_id,
            "timestamp": self.timestamp.isoformat() if self.timestamp else None,
            "cash": round(self.cash, 2),
            "holdings_value": round(self.holdings_value, 2),
            "total_equity": round(self.total_equity, 2),
            "realized_pnl": round(self.realized_pnl, 2),
            "unrealized_pnl": round(self.unrealized_pnl, 2),
            "drawdown_pct": round(self.drawdown_pct, 2),
            "note": self.note,
        }


class HistoricalCandle(db.Model):
    """Persisted finalized OHLCV candles from Groww live aggregation or historical API."""

    __tablename__ = "historical_candles"
    __table_args__ = (
        db.UniqueConstraint("symbol", "exchange", "timeframe", "timestamp", name="uq_candle_unique"),
    )

    id = db.Column(db.Integer, primary_key=True)
    symbol = db.Column(db.String(32), nullable=False, index=True)
    exchange = db.Column(db.String(16), nullable=False, default="NSE")
    timeframe = db.Column(db.String(16), nullable=False, default="1m")
    timestamp = db.Column(db.DateTime, nullable=False, index=True)
    open = db.Column(db.Float, nullable=False)
    high = db.Column(db.Float, nullable=False)
    low = db.Column(db.Float, nullable=False)
    close = db.Column(db.Float, nullable=False)
    volume = db.Column(db.Float, nullable=True)  # Nullable when tick feed lacks volume
    source = db.Column(db.String(32), nullable=False, default="groww_feed")
    is_complete = db.Column(db.Boolean, nullable=False, default=True)

    def to_dict(self) -> dict:
        return {
            "symbol": self.symbol,
            "exchange": self.exchange,
            "timeframe": self.timeframe,
            "timestamp": self.timestamp.isoformat() if self.timestamp else None,
            "open": self.open,
            "high": self.high,
            "low": self.low,
            "close": self.close,
            "volume": self.volume,
            "source": self.source,
            "is_complete": self.is_complete,
        }


class BacktestRun(db.Model):
    """Saved historical backtest execution and analytics summary."""

    __tablename__ = "backtest_runs"

    id = db.Column(db.Integer, primary_key=True)
    symbol = db.Column(db.String(32), nullable=False, index=True)
    strategy_name = db.Column(db.String(64), nullable=False, index=True)
    timeframe = db.Column(db.String(16), nullable=False, default="1d")
    start_date = db.Column(db.String(32), nullable=False)
    end_date = db.Column(db.String(32), nullable=False)
    currency = db.Column(db.String(10), nullable=False, default="INR")
    data_source = db.Column(db.String(32), nullable=False, default="yfinance")
    initial_capital = db.Column(db.Float, nullable=False)
    final_equity = db.Column(db.Float, nullable=False)
    net_pnl = db.Column(db.Float, nullable=False)
    return_pct = db.Column(db.Float, nullable=False)
    win_rate = db.Column(db.Float, nullable=True)
    max_drawdown_pct = db.Column(db.Float, nullable=False)
    sharpe_ratio = db.Column(db.Float, nullable=True)
    sortino_ratio = db.Column(db.Float, nullable=True)
    profit_factor = db.Column(db.Float, nullable=True)
    total_trades = db.Column(db.Integer, nullable=False, default=0)
    benchmark_return_pct = db.Column(db.Float, nullable=True)
    parameters_json = db.Column(db.Text, nullable=False, default="{}")
    risk_config_json = db.Column(db.Text, nullable=False, default="{}")
    metrics_json = db.Column(db.Text, nullable=False, default="{}")
    equity_curve_json = db.Column(db.Text, nullable=False, default="[]")
    chart_data_json = db.Column(db.Text, nullable=False, default="{}")
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow, index=True)

    trades = db.relationship(
        "BacktestTrade", backref="backtest_run", lazy=True, cascade="all, delete-orphan"
    )

    def to_summary_dict(self) -> dict:
        return {
            "id": self.id,
            "symbol": self.symbol,
            "strategy_name": self.strategy_name,
            "timeframe": self.timeframe,
            "start_date": self.start_date,
            "end_date": self.end_date,
            "currency": self.currency,
            "data_source": self.data_source,
            "initial_capital": round(self.initial_capital, 2),
            "final_equity": round(self.final_equity, 2),
            "net_pnl": round(self.net_pnl, 2),
            "return_pct": round(self.return_pct, 2),
            "win_rate": round(self.win_rate, 2) if self.win_rate is not None else None,
            "max_drawdown_pct": round(self.max_drawdown_pct, 2),
            "sharpe_ratio": round(self.sharpe_ratio, 3) if self.sharpe_ratio is not None else None,
            "sortino_ratio": round(self.sortino_ratio, 3) if self.sortino_ratio is not None else None,
            "profit_factor": round(self.profit_factor, 3) if self.profit_factor is not None else None,
            "total_trades": self.total_trades,
            "benchmark_return_pct": (
                round(self.benchmark_return_pct, 2) if self.benchmark_return_pct is not None else None
            ),
            "parameters": json.loads(self.parameters_json or "{}"),
            "risk_config": json.loads(self.risk_config_json or "{}"),
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }

    def to_full_dict(self) -> dict:
        data = self.to_summary_dict()
        data["metrics"] = json.loads(self.metrics_json or "{}")
        data["equity_curve"] = json.loads(self.equity_curve_json or "[]")
        data["chart_data"] = json.loads(self.chart_data_json or "{}")
        data["trades"] = [t.to_dict() for t in self.trades]
        return data


class BacktestTrade(db.Model):
    """Individual simulated trade generated inside a historical backtest."""

    __tablename__ = "backtest_trades"

    id = db.Column(db.Integer, primary_key=True)
    backtest_id = db.Column(db.Integer, db.ForeignKey("backtest_runs.id"), nullable=False, index=True)
    trade_number = db.Column(db.Integer, nullable=False)
    symbol = db.Column(db.String(32), nullable=False)
    strategy_name = db.Column(db.String(64), nullable=False)
    entry_date = db.Column(db.String(40), nullable=False)
    entry_price = db.Column(db.Float, nullable=False)
    exit_date = db.Column(db.String(40), nullable=False)
    exit_price = db.Column(db.Float, nullable=False)
    quantity = db.Column(db.Float, nullable=False)
    total_investment = db.Column(db.Float, nullable=False)
    gross_pnl = db.Column(db.Float, nullable=False)
    transaction_charges = db.Column(db.Float, nullable=False)
    net_pnl = db.Column(db.Float, nullable=False)
    return_pct = db.Column(db.Float, nullable=False)
    remaining_balance = db.Column(db.Float, nullable=False)
    exit_reason = db.Column(db.String(64), nullable=False)

    def to_dict(self) -> dict:
        return {
            "trade_id": f"BT-{self.backtest_id}-{self.trade_number:03d}",
            "trade_number": self.trade_number,
            "symbol": self.symbol,
            "strategy_name": self.strategy_name,
            "entry_date": self.entry_date,
            "entry_price": round(self.entry_price, 4),
            "exit_date": self.exit_date,
            "exit_price": round(self.exit_price, 4),
            "quantity": round(self.quantity, 6),
            "total_investment": round(self.total_investment, 2),
            "gross_pnl": round(self.gross_pnl, 2),
            "transaction_charges": round(self.transaction_charges, 2),
            "net_pnl": round(self.net_pnl, 2),
            "return_pct": round(self.return_pct, 2),
            "remaining_balance": round(self.remaining_balance, 2),
            "exit_reason": self.exit_reason,
        }


class TradingViewAlert(db.Model):
    """Audit log and duplicate-protection store for TradingView webhook alerts."""

    __tablename__ = "tradingview_alerts"

    id = db.Column(db.Integer, primary_key=True)
    event_id = db.Column(db.String(120), unique=True, nullable=False, index=True)
    symbol = db.Column(db.String(32), nullable=False, index=True)
    action = db.Column(db.String(16), nullable=False)
    price = db.Column(db.Float, nullable=False)
    exec_price_source = db.Column(db.String(32), nullable=False, default="ALERT_REFERENCE")
    strategy = db.Column(db.String(64), nullable=False, default="TradingView_EMA")
    interval = db.Column(db.String(16), nullable=True)
    alert_timestamp = db.Column(db.String(64), nullable=False)
    received_at = db.Column(db.DateTime, nullable=False, default=utcnow, index=True)
    is_simulated = db.Column(db.Boolean, nullable=False, default=False)
    status = db.Column(db.String(24), nullable=False, default="RECEIVED")
    status_message = db.Column(db.String(255), nullable=True)
    raw_payload_json = db.Column(db.Text, nullable=False, default="{}")
    order_id = db.Column(db.Integer, db.ForeignKey("simulated_orders.id"), nullable=True)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "event_id": self.event_id,
            "symbol": self.symbol,
            "action": self.action,
            "price": round(self.price, 4),
            "exec_price_source": self.exec_price_source,
            "strategy": self.strategy,
            "interval": self.interval,
            "alert_timestamp": self.alert_timestamp,
            "received_at": self.received_at.isoformat() if self.received_at else None,
            "is_simulated": self.is_simulated,
            "status": self.status,
            "status_message": self.status_message,
            "order_id": self.order_id,
        }


class ApplicationSettings(db.Model):
    """Persistent user configuration for simulation defaults and risk settings."""

    __tablename__ = "application_settings"

    id = db.Column(db.Integer, primary_key=True)
    default_initial_capital = db.Column(db.Float, nullable=False, default=100000.0)
    transaction_fee_pct = db.Column(db.Float, nullable=False, default=0.1)
    slippage_pct = db.Column(db.Float, nullable=False, default=0.05)
    capital_allocation_pct = db.Column(db.Float, nullable=False, default=20.0)
    default_strategy = db.Column(db.String(64), nullable=False, default="EMA_Crossover")
    stop_loss_pct = db.Column(db.Float, nullable=False, default=2.0)
    take_profit_pct = db.Column(db.Float, nullable=False, default=5.0)
    trailing_stop_pct = db.Column(db.Float, nullable=False, default=2.0)
    enable_stop_loss = db.Column(db.Boolean, nullable=False, default=True)
    enable_take_profit = db.Column(db.Boolean, nullable=False, default=True)
    enable_trailing_stop = db.Column(db.Boolean, nullable=False, default=False)
    currency = db.Column(db.String(10), nullable=False, default="INR")
    stale_alert_seconds = db.Column(db.Integer, nullable=False, default=300)
    stale_feed_seconds = db.Column(db.Integer, nullable=False, default=15)
    simulation_mode = db.Column(db.String(20), nullable=False, default="INTRADAY")
    intraday_squareoff_time = db.Column(db.String(10), nullable=False, default="15:20")
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "default_initial_capital": self.default_initial_capital,
            "transaction_fee_pct": self.transaction_fee_pct,
            "slippage_pct": self.slippage_pct,
            "capital_allocation_pct": self.capital_allocation_pct,
            "default_strategy": self.default_strategy,
            "stop_loss_pct": self.stop_loss_pct,
            "take_profit_pct": self.take_profit_pct,
            "trailing_stop_pct": self.trailing_stop_pct,
            "enable_stop_loss": self.enable_stop_loss,
            "enable_take_profit": self.enable_take_profit,
            "enable_trailing_stop": self.enable_trailing_stop,
            "currency": self.currency,
            "stale_alert_seconds": self.stale_alert_seconds,
            "stale_feed_seconds": self.stale_feed_seconds,
            "simulation_mode": self.simulation_mode,
            "intraday_squareoff_time": self.intraday_squareoff_time,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }
