"""Application configuration for AlgoTrade Live."""

import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
CACHE_DIR = DATA_DIR / "cache"
SAMPLE_DATA_PATH = DATA_DIR / "sample_data.csv"

load_dotenv(BASE_DIR / ".env")


class Config:
    """Base Flask & AlgoTrade Live configuration."""

    SECRET_KEY = os.getenv("FLASK_SECRET_KEY") or os.getenv("SECRET_KEY", "algotrade-live-dev-secret-key")
    SQLALCHEMY_DATABASE_URI = os.getenv(
        "DATABASE_URL",
        f"sqlite:///{(DATA_DIR / 'algotrade.db').as_posix()}",
    )
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {
        "pool_pre_ping": True,
        "connect_args": {"check_same_thread": False},
    }

    # Strictly enforce paper trading mode
    PAPER_TRADING_ONLY = os.getenv("PAPER_TRADING_ONLY", "true").lower() != "false"

    # Groww API Credentials (loaded privately from .env)
    GROWW_ACCESS_TOKEN = os.getenv("GROWW_ACCESS_TOKEN", "").strip()
    GROWW_API_KEY = os.getenv("GROWW_API_KEY", "").strip()
    GROWW_API_SECRET = os.getenv("GROWW_API_SECRET", "").strip()

    # Webhook & Feed Safety
    WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET", "").strip()
    STALE_ALERT_SECONDS = int(os.getenv("STALE_ALERT_SECONDS", "300"))
    STALE_FEED_SECONDS = int(os.getenv("STALE_FEED_SECONDS", "15"))

    # Default Simulation Parameters
    DEFAULT_INITIAL_CAPITAL = float(os.getenv("DEFAULT_INITIAL_CAPITAL", "100000.0"))
    DEFAULT_CURRENCY = os.getenv("DEFAULT_CURRENCY", "INR")
    DEFAULT_CAPITAL_ALLOCATION_PCT = 20.0
    DEFAULT_STOP_LOSS_PCT = 2.0
    DEFAULT_TAKE_PROFIT_PCT = 5.0
    DEFAULT_TRAILING_STOP_PCT = 2.0
    DEFAULT_TRANSACTION_FEE_PCT = 0.1
    DEFAULT_SLIPPAGE_PCT = 0.05

    MAX_CONTENT_LENGTH = 10 * 1024 * 1024
    CACHE_TTL_HOURS = 12


class TestingConfig(Config):
    """Configuration used by Pytest suite."""

    TESTING = True
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    WEBHOOK_SECRET = ""
    GROWW_ACCESS_TOKEN = ""
    GROWW_API_KEY = ""
    GROWW_API_SECRET = ""
    STALE_ALERT_SECONDS = 300
    STALE_FEED_SECONDS = 15
