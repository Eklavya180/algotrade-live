"""Database initialization, schema upgrade guard, and default seeding."""

from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import inspect

db = SQLAlchemy()

DEFAULT_NSE_INSTRUMENTS = [
    ("RELIANCE", "Reliance Industries Ltd", "NSE"),
    ("TCS", "Tata Consultancy Services Ltd", "NSE"),
    ("INFY", "Infosys Ltd", "NSE"),
    ("HDFCBANK", "HDFC Bank Ltd", "NSE"),
    ("ICICIBANK", "ICICI Bank Ltd", "NSE"),
    ("SBIN", "State Bank of India", "NSE"),
    ("WIPRO", "Wipro Ltd", "NSE"),
    ("ITC", "ITC Ltd", "NSE"),
    ("BHARTIARTL", "Bharti Airtel Ltd", "NSE"),
    ("AXISBANK", "Axis Bank Ltd", "NSE"),
    ("HCLTECH", "HCL Technologies Ltd", "NSE"),
    ("MARUTI", "Maruti Suzuki India Ltd", "NSE"),
    ("LT", "Larsen & Toubro Ltd", "NSE"),
    ("SUNPHARMA", "Sun Pharmaceutical Industries Ltd", "NSE"),
    ("BAJFINANCE", "Bajaj Finance Ltd", "NSE"),
]

STRATEGY_COLORS = {
    "SMA_Crossover": "#3B82F6",       # Blue
    "EMA_Crossover": "#10B981",       # Green
    "RSI_MeanReversion": "#A855F7",   # Purple
    "MACD_Crossover": "#F59E0B",      # Orange
    "Bollinger_Bands": "#06B6D4",     # Cyan
}


def init_db(app) -> None:
    """Initialize SQLAlchemy tables and seed default application state."""
    from database.models import (
        ApplicationSettings,
        ComparisonSession,
        EquitySnapshot,
        Instrument,
        StrategyConfiguration,
        StrategyPortfolio,
        Watchlist,
    )
    from strategies import STRATEGY_REGISTRY

    with app.app_context():
        # Detect legacy v1 schema (missing new AlgoTrade Live tables) and upgrade cleanly
        inspector = inspect(db.engine)
        existing_tables = set(inspector.get_table_names())
        if existing_tables and "strategy_portfolios" not in existing_tables:
            db.drop_all()

        db.create_all()

        # 1. Seed ApplicationSettings singleton
        settings = ApplicationSettings.query.first()
        if settings is None:
            settings = ApplicationSettings(
                default_initial_capital=app.config.get("DEFAULT_INITIAL_CAPITAL", 100000.0),
                transaction_fee_pct=app.config.get("DEFAULT_TRANSACTION_FEE_PCT", 0.1),
                slippage_pct=app.config.get("DEFAULT_SLIPPAGE_PCT", 0.05),
                capital_allocation_pct=app.config.get("DEFAULT_CAPITAL_ALLOCATION_PCT", 20.0),
                default_strategy="EMA_Crossover",
                stop_loss_pct=app.config.get("DEFAULT_STOP_LOSS_PCT", 2.0),
                take_profit_pct=app.config.get("DEFAULT_TAKE_PROFIT_PCT", 5.0),
                trailing_stop_pct=app.config.get("DEFAULT_TRAILING_STOP_PCT", 2.0),
                enable_stop_loss=True,
                enable_take_profit=True,
                enable_trailing_stop=False,
                currency=app.config.get("DEFAULT_CURRENCY", "INR"),
                stale_alert_seconds=app.config.get("STALE_ALERT_SECONDS", 300),
                stale_feed_seconds=app.config.get("STALE_FEED_SECONDS", 15),
            )
            db.session.add(settings)
            db.session.flush()

        # 2. Seed system Paper Trading & TradingView session + independent StrategyPortfolios
        sys_session = ComparisonSession.query.filter_by(execution_mode="SYSTEM_PAPER").first()
        if sys_session is None:
            sys_session = ComparisonSession(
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
            db.session.add(sys_session)
            db.session.flush()

            for strat_key, disp, color in [
                ("MANUAL_PAPER", "Manual Paper Trading", "#3B82F6"),
                ("TRADINGVIEW_WEBHOOK", "TradingView Webhook Portfolio", "#06B6D4"),
            ]:
                p = StrategyPortfolio(
                    session_id=sys_session.id,
                    strategy_name=strat_key,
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
                        session_id=sys_session.id,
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

        # 3. Seed default StrategyConfigurations
        for key, strategy_cls in STRATEGY_REGISTRY.items():
            existing = StrategyConfiguration.query.filter_by(strategy_name=key).first()
            if existing is None:
                inst = strategy_cls()
                cfg = StrategyConfiguration(
                    strategy_name=key,
                    display_name=inst.display_name,
                    color_hex=STRATEGY_COLORS.get(key, "#3B82F6"),
                    is_default=(key == "EMA_Crossover"),
                )
                cfg.set_parameters(inst.default_params)
                db.session.add(cfg)

        # 4. Seed default NSE cash instruments & starter Watchlist
        if Instrument.query.count() == 0:
            for sym, cname, exch in DEFAULT_NSE_INSTRUMENTS:
                db.session.add(
                    Instrument(
                        symbol=sym,
                        company_name=cname,
                        exchange=exch,
                        segment="CASH",
                        groww_symbol=f"{exch}-{sym}",
                        currency="INR",
                        asset_type="STOCK",
                    )
                )
            for sym in ("RELIANCE", "TCS", "INFY", "HDFCBANK", "ICICIBANK"):
                db.session.add(Watchlist(symbol=sym, exchange="NSE", notes="Default starter watchlist"))

        db.session.commit()
