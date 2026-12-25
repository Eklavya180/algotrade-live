"""AlgoTrade Live Flask + Flask-SocketIO application entry point."""

from __future__ import annotations

import logging
from flask import Flask, jsonify, request

from config import Config
from database import db, init_db
from engine.strategy_manager import strategy_manager
from routes import register_blueprints
from websocket_events.handlers import socketio


def create_app(config_class=Config) -> Flask:
    """Create and configure the AlgoTrade Live application."""
    app = Flask(__name__)
    app.config.from_object(config_class)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    db.init_app(app)
    init_db(app)
    register_blueprints(app)

    socketio.init_app(app)
    strategy_manager.bind_app(app, socketio)

    @app.errorhandler(404)
    def not_found(error):
        if request.path.startswith("/api/"):
            return jsonify({"status": "error", "message": "API endpoint not found."}), 404
        return jsonify({"status": "error", "message": "Page not found."}), 404

    @app.errorhandler(500)
    def server_error(error):
        app.logger.exception("Unhandled server error: %s", error)
        if request.path.startswith("/api/"):
            return jsonify({"status": "error", "message": "Internal server error."}), 500
        return jsonify({"status": "error", "message": "Internal server error."}), 500

    return app


app = create_app()


if __name__ == "__main__":
    socketio.run(app, host="127.0.0.1", port=5000, debug=False, allow_unsafe_werkzeug=True)
