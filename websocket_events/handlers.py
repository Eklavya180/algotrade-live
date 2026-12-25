"""Flask-SocketIO server instance and real-time event handlers."""

from __future__ import annotations

from flask_socketio import SocketIO, emit

from engine.strategy_manager import strategy_manager
from services.market_feed import market_feed

socketio = SocketIO(async_mode="threading", cors_allowed_origins="*")


@socketio.on("connect")
def handle_connect():
    """Synchronize newly connected or reconnected clients with current state."""
    emit("connection_status", market_feed.get_health_status())
    emit("strategy_comparison", strategy_manager.get_state_snapshot())


@socketio.on("request_sync")
def handle_request_sync(data=None):
    """Push current leaderboard, equity curves, and connection health on demand."""
    sort_by = (data or {}).get("sort_by") if isinstance(data, dict) else None
    emit("connection_status", market_feed.get_health_status())
    emit("strategy_comparison", strategy_manager.get_state_snapshot(sort_by=sort_by))
