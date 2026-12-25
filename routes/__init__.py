"""Flask blueprint registration for AlgoTrade Live."""

from flask import Flask


def register_blueprints(app: Flask) -> None:
    """Register all page and API blueprints."""
    from routes.dashboard import dashboard_bp
    from routes.market import market_bp
    from routes.comparison import comparison_bp
    from routes.backtesting import backtesting_bp
    from routes.portfolio import portfolio_bp
    from routes.webhooks import webhooks_bp
    from routes.settings import settings_bp

    app.register_blueprint(dashboard_bp)
    app.register_blueprint(market_bp)
    app.register_blueprint(comparison_bp)
    app.register_blueprint(backtesting_bp)
    app.register_blueprint(portfolio_bp)
    app.register_blueprint(webhooks_bp)
    app.register_blueprint(settings_bp)
