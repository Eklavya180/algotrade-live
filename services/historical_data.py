"""Unified historical market data & warm-up candle retrieval service.

Primary source for Indian equities when authenticated: Groww Official `get_historical_candles`.
Optional fallbacks: `yfinance`, uploaded CSV datasets, and labeled offline sample data (`DEMO-RELIANCE`).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

import pandas as pd
import pytz

from database import db
from database.models import HistoricalCandle
from services.authentication import auth_manager
from services.data_loader import MarketDataError, fetch_market_data, load_offline_sample_data
from services.data_preprocessor import preprocess_ohlcv
from services.groww_service import GrowwServiceError, groww_service

IST = pytz.timezone("Asia/Kolkata")


def to_yfinance_symbol(symbol: str, exchange: str = "NSE") -> str:
    """Map NSE/BSE base ticker to yfinance format when falling back to yfinance."""
    sym = (symbol or "").strip().upper()
    if sym == "DEMO-RELIANCE" or sym.endswith((".NS", ".BO", "-USD", "-USDT")) or sym.startswith("^"):
        return sym
    if exchange.upper() == "BSE":
        return f"{sym}.BO"
    if exchange.upper() == "NSE":
        return f"{sym}.NS"
    return sym


def fetch_historical_ohlcv(
    symbol: str,
    exchange: str = "NSE",
    start_date: str | None = None,
    end_date: str | None = None,
    timeframe: str = "1d",
    prefer_groww: bool = True,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Fetch cleaned historical OHLCV candles from Groww API (primary) or yfinance/offline fallback."""
    clean_sym = (symbol or "").strip().upper()
    clean_exch = (exchange or "NSE").strip().upper()

    if clean_sym == "DEMO-RELIANCE":
        return load_offline_sample_data(start_date, end_date)

    now_ist = datetime.now(IST)
    eff_end = end_date or now_ist.strftime("%Y-%m-%d")
    default_days = 5 if timeframe in ("1m", "3m") else (30 if timeframe in ("5m", "15m", "30m", "1h") else 365)
    eff_start = start_date or (now_ist.date() - timedelta(days=default_days)).strftime("%Y-%m-%d")

    # 1. Primary: Groww Official Historical Candles API when credentials are configured
    if prefer_groww and auth_manager.has_credentials() and clean_exch in ("NSE", "BSE"):
        try:
            start_str = f"{eff_start} 09:15:00"
            end_str = f"{eff_end} 15:30:00"
            df = groww_service.get_historical_candles(
                symbol=clean_sym,
                exchange=clean_exch,
                start_time=start_str,
                end_time=end_str,
                timeframe=timeframe,
            )
            df = preprocess_ohlcv(df)
            meta = {
                "symbol": clean_sym,
                "exchange": clean_exch,
                "data_source": "groww_historical",
                "is_synthetic": False,
                "label": "Official Groww Historical Candles",
                "currency": "INR",
                "asset_type": "STOCK",
                "interval": timeframe,
                "candles": len(df),
                "latest_timestamp": df["Date"].iloc[-1].isoformat(),
            }
            return df, meta
        except GrowwServiceError:
            pass  # Fall through cleanly to yfinance fallback if Groww fails

    # 2. Fallback: yfinance historical data (note: yfinance does not support 3m natively; map 3m -> 1m/5m or error)
    yf_sym = to_yfinance_symbol(clean_sym, clean_exch)
    yf_tf = "1m" if timeframe == "3m" else timeframe
    if yf_tf == "1m":
        # yfinance supports 1m only for up to 7 days
        end_dt = datetime.strptime(eff_end, "%Y-%m-%d")
        start_dt = datetime.strptime(eff_start, "%Y-%m-%d")
        if (end_dt - start_dt).days > 6:
            eff_start = (end_dt - timedelta(days=6)).strftime("%Y-%m-%d")
        # fetch directly via yfinance without strict 5m minimum check
        import yfinance as yf
        raw = yf.download(
            tickers=yf_sym,
            start=eff_start,
            end=(end_dt + timedelta(days=1)).strftime("%Y-%m-%d"),
            interval="1m",
            auto_adjust=True,
            progress=False,
            threads=False,
        )
        if raw is None or raw.empty:
            raise MarketDataError(
                f"No 1m historical candles available for '{yf_sym}'. Configure Groww credentials or use Market Replay / DEMO-RELIANCE."
            )
        df = preprocess_ohlcv(raw)
        if timeframe == "3m":
            df = (
                df.set_index("Date")
                .resample("3min")
                .agg({"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"})
                .dropna(subset=["Open", "Close"])
                .reset_index()
            )
        meta = {
            "symbol": clean_sym,
            "exchange": clean_exch,
            "data_source": "yfinance",
            "is_synthetic": False,
            "label": "Historical Market Data (yfinance Fallback)",
            "currency": "INR" if clean_exch in ("NSE", "BSE") or yf_sym.endswith((".NS", ".BO")) else "USD",
            "asset_type": "STOCK",
            "interval": timeframe,
            "candles": len(df),
            "latest_timestamp": df["Date"].iloc[-1].isoformat(),
        }
        return df, meta

    df, meta = fetch_market_data(yf_sym, eff_start, eff_end, yf_tf)
    meta["symbol"] = clean_sym if clean_sym != "DEMO-RELIANCE" else "DEMO-RELIANCE"
    meta["exchange"] = clean_exch
    return df, meta


def fetch_warmup_candles(
    symbol: str,
    exchange: str = "NSE",
    timeframe: str = "1m",
    required_candles: int = 80,
) -> list[dict[str, Any]]:
    """Fetch completed historical warm-up candles prior to starting live strategy evaluation.

    Excludes the current incomplete forming candle boundary to prevent overlapping live & historical bars.
    """
    now_ist = datetime.now(IST)
    lookback_days = 7 if timeframe in ("1m", "3m", "5m") else (30 if timeframe in ("15m", "30m", "1h") else 365)
    start_str = (now_ist.date() - timedelta(days=lookback_days)).strftime("%Y-%m-%d")
    end_str = now_ist.strftime("%Y-%m-%d")

    try:
        df, meta = fetch_historical_ohlcv(
            symbol=symbol,
            exchange=exchange,
            start_date=start_str,
            end_date=end_str,
            timeframe=timeframe,
        )
    except Exception:
        # Check persisted SQLite HistoricalCandle cache if network/provider unavailable
        cached = (
            HistoricalCandle.query.filter_by(symbol=symbol.upper(), exchange=exchange.upper(), timeframe=timeframe, is_complete=True)
            .order_by(HistoricalCandle.timestamp.desc())
            .limit(required_candles)
            .all()
        )
        cached.reverse()
        return [c.to_dict() for c in cached]

    # Exclude potentially incomplete latest candle if within current interval window
    if len(df) > 1:
        df = df.iloc[:-1].copy()

    if len(df) > required_candles:
        df = df.iloc[-required_candles:].copy()

    candles = []
    for _, row in df.iterrows():
        candles.append(
            {
                "symbol": symbol.upper(),
                "exchange": exchange.upper(),
                "timeframe": timeframe,
                "timestamp": row["Date"].isoformat(),
                "open": round(float(row["Open"]), 4),
                "high": round(float(row["High"]), 4),
                "low": round(float(row["Low"]), 4),
                "close": round(float(row["Close"]), 4),
                "volume": round(float(row["Volume"]), 2) if row["Volume"] is not None else None,
                "source": meta.get("data_source", "historical"),
                "is_complete": True,
            }
        )
    return candles


def persist_completed_candle(candle: dict[str, Any]) -> None:
    """Persist a finalized OHLCV candle to SQLite idempotently."""
    ts = candle["timestamp"]
    dt = datetime.fromisoformat(ts) if isinstance(ts, str) else ts
    if dt.tzinfo is not None:
        dt = dt.replace(tzinfo=None)

    existing = HistoricalCandle.query.filter_by(
        symbol=candle["symbol"],
        exchange=candle.get("exchange", "NSE"),
        timeframe=candle["timeframe"],
        timestamp=dt,
    ).first()
    if existing is not None:
        return

    db.session.add(
        HistoricalCandle(
            symbol=candle["symbol"],
            exchange=candle.get("exchange", "NSE"),
            timeframe=candle["timeframe"],
            timestamp=dt,
            open=float(candle["open"]),
            high=float(candle["high"]),
            low=float(candle["low"]),
            close=float(candle["close"]),
            volume=float(candle["volume"]) if candle.get("volume") is not None else None,
            source=candle.get("source", "groww_feed"),
            is_complete=True,
        )
    )
    db.session.commit()
