"""Historical market data service supporting yfinance, local CSV, caching, and offline mode."""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pandas as pd
import yfinance as yf

from config import CACHE_DIR, SAMPLE_DATA_PATH
from services.data_preprocessor import DataValidationError, preprocess_ohlcv


SUPPORTED_INTERVALS = {
    "5m": {"label": "5 Minutes", "max_days": 59},
    "15m": {"label": "15 Minutes", "max_days": 59},
    "30m": {"label": "30 Minutes", "max_days": 59},
    "1h": {"label": "1 Hour", "max_days": 729},
    "1d": {"label": "1 Day", "max_days": 36500},
    "1wk": {"label": "1 Week", "max_days": 36500},
    "1mo": {"label": "1 Month", "max_days": 36500},
}

INSTRUMENT_CATALOG = {
    "Indian Stocks": [
        {"symbol": "RELIANCE.NS", "name": "Reliance Industries Ltd", "currency": "INR", "asset_type": "STOCK"},
        {"symbol": "TCS.NS", "name": "Tata Consultancy Services", "currency": "INR", "asset_type": "STOCK"},
        {"symbol": "INFY.NS", "name": "Infosys Ltd", "currency": "INR", "asset_type": "STOCK"},
        {"symbol": "HDFCBANK.NS", "name": "HDFC Bank Ltd", "currency": "INR", "asset_type": "STOCK"},
        {"symbol": "ICICIBANK.NS", "name": "ICICI Bank Ltd", "currency": "INR", "asset_type": "STOCK"},
        {"symbol": "SBIN.NS", "name": "State Bank of India", "currency": "INR", "asset_type": "STOCK"},
        {"symbol": "WIPRO.NS", "name": "Wipro Ltd", "currency": "INR", "asset_type": "STOCK"},
        {"symbol": "ITC.NS", "name": "ITC Ltd", "currency": "INR", "asset_type": "STOCK"},
        {"symbol": "BHARTIARTL.NS", "name": "Bharti Airtel Ltd", "currency": "INR", "asset_type": "STOCK"},
    ],
    "International Stocks": [
        {"symbol": "AAPL", "name": "Apple Inc.", "currency": "USD", "asset_type": "STOCK"},
        {"symbol": "MSFT", "name": "Microsoft Corp.", "currency": "USD", "asset_type": "STOCK"},
        {"symbol": "TSLA", "name": "Tesla Inc.", "currency": "USD", "asset_type": "STOCK"},
        {"symbol": "NVDA", "name": "NVIDIA Corp.", "currency": "USD", "asset_type": "STOCK"},
        {"symbol": "AMZN", "name": "Amazon.com Inc.", "currency": "USD", "asset_type": "STOCK"},
        {"symbol": "GOOGL", "name": "Alphabet Inc.", "currency": "USD", "asset_type": "STOCK"},
        {"symbol": "META", "name": "Meta Platforms Inc.", "currency": "USD", "asset_type": "STOCK"},
    ],
    "Cryptocurrencies": [
        {"symbol": "BTC-USD", "name": "Bitcoin USD", "currency": "USD", "asset_type": "CRYPTO"},
        {"symbol": "ETH-USD", "name": "Ethereum USD", "currency": "USD", "asset_type": "CRYPTO"},
        {"symbol": "SOL-USD", "name": "Solana USD", "currency": "USD", "asset_type": "CRYPTO"},
    ],
    "Indices": [
        {"symbol": "^NSEI", "name": "NIFTY 50 Index", "currency": "INR", "asset_type": "INDEX"},
        {"symbol": "^NSEBANK", "name": "NIFTY Bank Index", "currency": "INR", "asset_type": "INDEX"},
        {"symbol": "^GSPC", "name": "S&P 500 Index", "currency": "USD", "asset_type": "INDEX"},
    ],
    "Offline Demo": [
        {
            "symbol": "DEMO-RELIANCE",
            "name": "Offline Sample Dataset (Synthetic 600 Candles)",
            "currency": "INR",
            "asset_type": "STOCK",
        }
    ],
}


class MarketDataError(Exception):
    """Raised when market data retrieval or validation fails."""


def infer_asset_metadata(symbol: str) -> dict[str, str]:
    """Infer currency and asset_type from symbol conventions."""
    sym = (symbol or "").strip().upper()
    for category, items in INSTRUMENT_CATALOG.items():
        for item in items:
            if item["symbol"].upper() == sym:
                return {
                    "symbol": item["symbol"],
                    "name": item["name"],
                    "currency": item["currency"],
                    "asset_type": item["asset_type"],
                    "category": category,
                }

    if sym.endswith("-USD") or sym.endswith("-USDT") or sym.endswith("-BTC"):
        return {"symbol": sym, "name": sym, "currency": "USD", "asset_type": "CRYPTO", "category": "Cryptocurrencies"}
    if sym.endswith(".NS") or sym.endswith(".BO") or sym in ("^NSEI", "^NSEBANK"):
        return {"symbol": sym, "name": sym, "currency": "INR", "asset_type": "STOCK", "category": "Indian Stocks"}
    if sym.startswith("^"):
        return {"symbol": sym, "name": sym, "currency": "USD", "asset_type": "INDEX", "category": "Indices"}
    return {"symbol": sym, "name": sym, "currency": "USD", "asset_type": "STOCK", "category": "Custom"}


def normalize_tradingview_symbol(tv_symbol: str) -> str:
    """Convert TradingView exchange-prefixed symbols (e.g. NSE:RELIANCE) to AlgoTrade format."""
    sym = (tv_symbol or "").strip().upper()
    if ":" in sym:
        exchange, ticker = sym.split(":", 1)
        if exchange == "NSE":
            return f"{ticker}.NS" if not ticker.endswith(".NS") else ticker
        if exchange == "BSE":
            return f"{ticker}.BO" if not ticker.endswith(".BO") else ticker
        if exchange in ("BINANCE", "COINBASE", "KRAKEN", "CRYPTO"):
            if ticker.endswith("USDT"):
                return f"{ticker[:-4]}-USD"
            if ticker.endswith("USD") and "-" not in ticker:
                return f"{ticker[:-3]}-USD"
        return ticker
    return sym


def validate_symbol(symbol: str) -> str:
    """Validate and clean ticker symbol."""
    cleaned = (symbol or "").strip().upper()
    if not cleaned:
        raise MarketDataError("Ticker symbol cannot be empty.")
    if not re.match(r"^[A-Z0-9\.\-\^=:]{1,25}$", cleaned):
        raise MarketDataError(f"Invalid ticker symbol format: '{symbol}'.")
    return cleaned


def validate_date_range(start_date: str, end_date: str, interval: str) -> tuple[datetime, datetime]:
    """Validate date range and provider interval constraints."""
    if interval not in SUPPORTED_INTERVALS:
        raise MarketDataError(
            f"Unsupported interval '{interval}'. Supported: {', '.join(SUPPORTED_INTERVALS.keys())}."
        )
    try:
        start_dt = datetime.strptime(start_date, "%Y-%m-%d")
        end_dt = datetime.strptime(end_date, "%Y-%m-%d")
    except ValueError as exc:
        raise MarketDataError("Invalid date format. Expected YYYY-MM-DD.") from exc

    if start_dt >= end_dt:
        raise MarketDataError("Start date must be strictly earlier than end date.")

    span_days = (end_dt - start_dt).days
    max_days = SUPPORTED_INTERVALS[interval]["max_days"]
    if span_days > max_days:
        raise MarketDataError(
            f"Interval '{interval}' supports a maximum lookback window of {max_days} days "
            f"(requested {span_days} days)."
        )
    return start_dt, end_dt


def _cache_paths(symbol: str, start_date: str, end_date: str, interval: str) -> tuple[Path, Path]:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    safe_sym = re.sub(r"[^A-Za-z0-9_\-]", "_", symbol)
    key = f"{safe_sym}_{interval}_{start_date}_{end_date}"
    return CACHE_DIR / f"{key}.csv", CACHE_DIR / f"{key}.meta.json"


def load_offline_sample_data(start_date: str | None = None, end_date: str | None = None) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Load the clearly labeled synthetic offline sample dataset."""
    if not SAMPLE_DATA_PATH.exists():
        raise MarketDataError("Offline sample dataset not found at data/sample_data.csv.")
    raw = pd.read_csv(SAMPLE_DATA_PATH)
    df = preprocess_ohlcv(raw)
    if start_date:
        df = df[df["Date"] >= pd.to_datetime(start_date)]
    if end_date:
        df = df[df["Date"] <= pd.to_datetime(end_date) + timedelta(days=1)]
    df = df.reset_index(drop=True)
    if df.empty:
        # If requested range is outside sample dates, return full sample dataset with note
        df = preprocess_ohlcv(raw)
    meta = {
        "symbol": "DEMO-RELIANCE",
        "data_source": "offline_sample",
        "is_synthetic": True,
        "label": "Simulated Sample Dataset (Offline Mode)",
        "currency": "INR",
        "asset_type": "STOCK",
        "interval": "1d",
        "candles": len(df),
        "latest_timestamp": df["Date"].iloc[-1].isoformat(),
    }
    return df, meta


def load_csv_data(file_stream_or_path: Any, symbol_label: str = "CUSTOM-CSV") -> tuple[pd.DataFrame, dict[str, Any]]:
    """Parse and preprocess a user-uploaded CSV dataset."""
    try:
        raw = pd.read_csv(file_stream_or_path)
    except Exception as exc:
        raise MarketDataError(f"Unable to parse CSV file: {exc}") from exc

    try:
        df = preprocess_ohlcv(raw)
    except DataValidationError as exc:
        raise MarketDataError(f"Invalid CSV market data: {exc}") from exc

    meta_info = infer_asset_metadata(symbol_label)
    meta = {
        "symbol": meta_info["symbol"],
        "data_source": "csv_upload",
        "is_synthetic": False,
        "label": "Uploaded CSV Dataset",
        "currency": meta_info["currency"],
        "asset_type": meta_info["asset_type"],
        "interval": "custom",
        "candles": len(df),
        "latest_timestamp": df["Date"].iloc[-1].isoformat(),
    }
    return df, meta


def fetch_market_data(
    symbol: str,
    start_date: str,
    end_date: str,
    interval: str = "1d",
    use_cache: bool = True,
    cache_ttl_hours: int = 12,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Fetch historical OHLCV market data via yfinance with local caching and validation.

    Does NOT silently replace failed yfinance requests with synthetic data.
    Use symbol='DEMO-RELIANCE' explicitly for offline demonstration data.
    """
    clean_symbol = validate_symbol(symbol)

    if clean_symbol == "DEMO-RELIANCE":
        return load_offline_sample_data(start_date, end_date)

    start_dt, end_dt = validate_date_range(start_date, end_date, interval)
    csv_path, meta_path = _cache_paths(clean_symbol, start_date, end_date, interval)

    if use_cache and csv_path.exists() and meta_path.exists():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            cached_at = datetime.fromisoformat(meta.get("cached_at", "2000-01-01T00:00:00"))
            if datetime.now(timezone.utc).replace(tzinfo=None) - cached_at < timedelta(hours=cache_ttl_hours):
                df = preprocess_ohlcv(pd.read_csv(csv_path))
                meta["from_cache"] = True
                return df, meta
        except Exception:
            pass  # Fall through to fresh download on corrupted cache

    try:
        # yfinance end date is exclusive for daily+, add 1 day so end_date is included
        yf_end = (end_dt + timedelta(days=1)).strftime("%Y-%m-%d")
        raw = yf.download(
            tickers=clean_symbol,
            start=start_dt.strftime("%Y-%m-%d"),
            end=yf_end,
            interval=interval,
            auto_adjust=True,
            progress=False,
            threads=False,
        )
    except Exception as exc:
        raise MarketDataError(
            f"Network or provider error while fetching '{clean_symbol}': {exc}. "
            "Check your internet connection or switch to 'DEMO-RELIANCE' for offline mode."
        ) from exc

    if raw is None or raw.empty:
        raise MarketDataError(
            f"No historical market data returned for '{clean_symbol}' between {start_date} and {end_date} "
            f"({interval}). Verify the ticker symbol, date range, or internet connection."
        )

    try:
        df = preprocess_ohlcv(raw)
    except DataValidationError as exc:
        raise MarketDataError(f"Market data preprocessing failed for '{clean_symbol}': {exc}") from exc

    asset_info = infer_asset_metadata(clean_symbol)
    meta = {
        "symbol": clean_symbol,
        "name": asset_info["name"],
        "data_source": "yfinance",
        "is_synthetic": False,
        "from_cache": False,
        "label": "Delayed Historical Market Data (yfinance)",
        "currency": asset_info["currency"],
        "asset_type": asset_info["asset_type"],
        "interval": interval,
        "candles": len(df),
        "latest_timestamp": df["Date"].iloc[-1].isoformat(),
        "cached_at": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
    }

    try:
        df.to_csv(csv_path, index=False)
        meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    except Exception:
        pass  # Cache write failure should not break primary response

    return df, meta


def clear_market_cache() -> dict[str, int]:
    """Delete all cached market data files and return count removed."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    removed = 0
    for item in CACHE_DIR.iterdir():
        if item.is_file() and (item.suffix in (".csv", ".json")):
            item.unlink()
            removed += 1
    return {"files_removed": removed}


def get_cache_stats() -> dict[str, Any]:
    """Return number of cached datasets and total disk usage in KB."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    csv_files = [f for f in CACHE_DIR.iterdir() if f.is_file() and f.suffix == ".csv"]
    total_bytes = sum(f.stat().st_size for f in CACHE_DIR.iterdir() if f.is_file())
    return {
        "cached_datasets": len(csv_files),
        "size_kb": round(total_bytes / 1024.0, 2),
    }
