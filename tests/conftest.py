"""Shared pytest fixtures for AlgoTrade test suite."""

import pytest
from app import create_app
from config import TestingConfig
from database import db


@pytest.fixture
def app():
    """Create a fresh Flask application backed by in-memory SQLite."""
    flask_app = create_app(TestingConfig)
    yield flask_app
    with flask_app.app_context():
        db.session.remove()
        db.drop_all()


@pytest.fixture
def client(app):
    """Flask test client."""
    return app.test_client()
