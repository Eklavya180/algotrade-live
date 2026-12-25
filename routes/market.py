"""Market Watch, Groww quotes, Watchlist CRUD, and Historical Market Data APIs."""

from __future__ import annotations

import io
import math
import uuid
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
from flask import Blueprint, Response, jsonify, render_template, request

from config import CACHE_DIR
from services.data_loader import (
    INSTRUMENT_CATALOG,
    SUPPORTED_INTERVALS,
    MarketDataError,
    load_csv_data,
)
from services.data_preprocessor import preprocess_ohlcv
from services.groww_service import GrowwServiceError, groww_service
from services.historical_data import fetch_historical_ohlcv
from services.instrument_service import InstrumentError, InstrumentService
from strategies import get_strategy, list_strategies_metadata

market_bp = Blueprint("market", __name__)


def _df_to_records(df: pd.DataFrame) -> list[dict]:
    records = []
    for _, row in df.iterrows():
        records.append(
            {
                "date": row["Date"].isoformat(),
                "open": round(float(row["Open"]), 4),
                "high": round(float(row["High"]), 4),
                "low": round(float(row["Low"]), 4),
                "close": round(float(row["Close"]), 4),
                "volume": round(float(row["Volume"]), 2),
            }
        )
    return records


def load_dataset_by_params(
    symbol: str,
    start_date: str | None,
    end_date: str | None,
    interval: str = "1d",
    csv_id: str | None = None,
    exchange: str = "NSE",
) -> tuple[pd.DataFrame, dict]:
    """Load dataset from uploaded CSV, Groww Historical API, yfinance fallback, or offline demo."""
    if csv_id:
        safe_id = Path(csv_id).name
        csv_path = CACHE_DIR / f"{safe_id}.csv"
        if not csv_path.exists():
            raise MarketDataError("Uploaded CSV dataset expired or was not found. Please re-upload.")
        df = preprocess_ohlcv(pd.read_csv(csv_path))
        meta = {
            "symbol": symbol or "CUSTOM-CSV",
            "exchange": exchange,
            "data_source": "csv_upload",
            "is_synthetic": False,
            "label": "Uploaded CSV Dataset",
            "currency": "INR" if (symbol or "").upper().endswith(".NS") or exchange == "NSE" else "USD",
            "asset_type": "STOCK",
            "interval": interval,
            "candles": len(df),
            "latest_timestamp": df["Date"].iloc[-1].isoformat(),
            "csv_id": safe_id,
        }
        return df, meta

    return fetch_historical_ohlcv(
        symbol=symbol,
        exchange=exchange,
        start_date=start_date,
        end_date=end_date,
        timeframe=interval,
    )


@market_bp.route("/market")
def market_explorer():
    """Market Watch & Historical Explorer page."""
    today = datetime.now().date()
    return render_template(
        "market.html",
        active_page="market",
        catalog=INSTRUMENT_CATALOG,
        intervals=SUPPORTED_INTERVALS,
        strategies=list_strategies_metadata(),
        instruments=InstrumentService.search_instruments(),
        watchlist=InstrumentService.get_watchlist(),
        default_start=(today - timedelta(days=900)).strftime("%Y-%m-%d"),
        default_end=today.strftime("%Y-%m-%d"),
    )


@market_bp.route("/api/instruments", methods=["GET"])
def api_instruments():
    """Search NSE/BSE cash instruments and global catalog."""
    query = (request.args.get("q") or "").strip()
    exchange = (request.args.get("exchange") or "").strip().upper()
    nse_bse = InstrumentService.search_instruments(query=query, exchange=exchange)

    q_low = query.lower()
    filtered = {}
    for cat, items in INSTRUMENT_CATALOG.items():
        if not q_low:
            filtered[cat] = items
        else:
            matches = [it for it in items if q_low in it["symbol"].lower() or q_low in it["name"].lower()]
            if matches:
                filtered[cat] = matches

    return jsonify(
        {
            "status": "success",
            "instruments": nse_bse,
            "catalog": filtered,
            "intervals": SUPPORTED_INTERVALS,
        }
    )


@market_bp.route("/api/groww/sync-instruments", methods=["POST"])
def api_sync_instruments():
    """Sync NSE/BSE cash instruments from Groww official instrument master CSV."""
    try:
        cnt = InstrumentService.sync_from_groww_master()
        return jsonify({"status": "success", "message": f"Synced {cnt} NSE/BSE cash instruments from Groww."})
    except Exception as exc:
        return jsonify({"status": "error", "message": f"Instrument sync failed: {exc}"}), 400


@market_bp.route("/api/quote", methods=["GET"])
def api_quote():
    """Fetch official Groww live quote for an NSE/BSE stock."""
    symbol = (request.args.get("symbol") or "RELIANCE").strip().upper()
    exchange = (request.args.get("exchange") or "NSE").strip().upper()
    try:
        quote = groww_service.get_quote(symbol, exchange)
        return jsonify({"status": "success", "quote": quote})
    except Exception as exc:
        return jsonify({"status": "error", "message": str(exc)}), 400


@market_bp.route("/api/watchlist", methods=["GET", "POST", "DELETE"])
def api_watchlist():
    """Manage personal NSE/BSE stock watchlist."""
    if request.method == "GET":
        return jsonify({"status": "success", "watchlist": InstrumentService.get_watchlist()})

    payload = request.get_json(silent=True) or {}
    symbol = payload.get("symbol") or request.args.get("symbol", "")
    exchange = payload.get("exchange") or request.args.get("exchange", "NSE")

    if request.method == "POST":
        try:
            item = InstrumentService.add_to_watchlist(symbol, exchange, notes=payload.get("notes", ""))
            return jsonify({"status": "success", "item": item, "watchlist": InstrumentService.get_watchlist()}), 201
        except InstrumentError as exc:
            return jsonify({"status": "error", "message": str(exc)}), 400

    removed = InstrumentService.remove_from_watchlist(symbol, exchange)
    return jsonify({"status": "success", "removed": removed, "watchlist": InstrumentService.get_watchlist()})


@market_bp.route("/api/market-data", methods=["GET"])
def api_market_data():
    """Fetch and preprocess historical OHLCV data with optional indicator overlays."""
    symbol = request.args.get("symbol", "DEMO-RELIANCE")
    exchange = request.args.get("exchange", "NSE")
    end_date = request.args.get("end_date") or None
    start_date = request.args.get("start_date") or None
    interval = request.args.get("interval", "1d")
    csv_id = request.args.get("csv_id") or None
    indicator_strategy = request.args.get("indicator") or None

    try:
        df, meta = load_dataset_by_params(symbol, start_date, end_date, interval, csv_id, exchange)
    except MarketDataError as exc:
        return jsonify({"status": "error", "message": str(exc)}), 400

    first_close = float(df["Close"].iloc[0])
    last_close = float(df["Close"].iloc[-1])
    pct_change = ((last_close - first_close) / first_close * 100.0) if first_close > 0 else 0.0

    indicators = {}
    chart_type = "overlay"
    if indicator_strategy:
        try:
            strat = get_strategy(indicator_strategy)
            if len(df) >= strat.minimum_candles(strat.default_params):
                df_sig = strat.generate_signals(df)
                chart_type = strat.chart_type
                ignore = {"Date", "Open", "High", "Low", "Close", "Volume", "signal"}
                for col in df_sig.columns:
                    if col in ignore:
                        continue
                    indicators[col] = [
                        None if (v is None or (isinstance(v, float) and math.isnan(v))) else round(float(v), 4)
                        for v in df_sig[col].tolist()
                    ]
        except Exception:
            pass

    return jsonify(
        {
            "status": "success",
            "meta": meta,
            "summary": {
                "latest_close": round(last_close, 4),
                "latest_open": round(float(df["Open"].iloc[-1]), 4),
                "latest_high": round(float(df["High"].iloc[-1]), 4),
                "latest_low": round(float(df["Low"].iloc[-1]), 4),
                "latest_volume": round(float(df["Volume"].iloc[-1]), 2),
                "period_change_pct": round(pct_change, 2),
                "period_high": round(float(df["High"].max()), 4),
                "period_low": round(float(df["Low"].min()), 4),
            },
            "candles": _df_to_records(df),
            "indicators": indicators,
            "chart_type": chart_type,
        }
    )


@market_bp.route("/api/market-data/upload", methods=["POST"])
def api_upload_csv():
    if "file" not in request.files:
        return jsonify({"status": "error", "message": "No CSV file uploaded under key 'file'."}), 400
    uploaded = request.files["file"]
    if not uploaded or not uploaded.filename:
        return jsonify({"status": "error", "message": "Empty filename."}), 400
    if not uploaded.filename.lower().endswith(".csv"):
        return jsonify({"status": "error", "message": "Only .csv files are supported."}), 400

    symbol_label = (request.form.get("symbol") or Path(uploaded.filename).stem).strip().upper()
    try:
        df, meta = load_csv_data(uploaded.stream, symbol_label=symbol_label)
    except MarketDataError as exc:
        return jsonify({"status": "error", "message": str(exc)}), 400

    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    csv_id = f"upload_{uuid.uuid4().hex[:12]}"
    df.to_csv(CACHE_DIR / f"{csv_id}.csv", index=False)
    meta["csv_id"] = csv_id
    return jsonify(
        {
            "status": "success",
            "message": f"Uploaded and validated {len(df)} OHLCV candles for {meta['symbol']}.",
            "meta": meta,
            "candles": _df_to_records(df),
        }
    )


@market_bp.route("/api/market-data/download", methods=["GET"])
def api_download_csv():
    symbol = request.args.get("symbol", "DEMO-RELIANCE")
    exchange = request.args.get("exchange", "NSE")
    end_date = request.args.get("end_date") or None
    start_date = request.args.get("start_date") or None
    interval = request.args.get("interval", "1d")
    csv_id = request.args.get("csv_id") or None

    try:
        df, meta = load_dataset_by_params(symbol, start_date, end_date, interval, csv_id, exchange)
    except MarketDataError as exc:
        return jsonify({"status": "error", "message": str(exc)}), 400

    buf = io.StringIO()
    df.to_csv(buf, index=False)
    filename = f"{meta['symbol']}_{interval}.csv"
    return Response(
        buf.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
