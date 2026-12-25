"""Market data preprocessing and validation utilities using Pandas."""

from __future__ import annotations

import pandas as pd
import numpy as np


REQUIRED_COLUMNS = ["Date", "Open", "High", "Low", "Close", "Volume"]


class DataValidationError(ValueError):
    """Raised when market data fails structural or OHLCV validation."""


def flatten_yfinance_columns(df: pd.DataFrame) -> pd.DataFrame:
    """Flatten MultiIndex columns returned by recent versions of yfinance."""
    if df is None or df.empty:
        return pd.DataFrame()
    cleaned = df.copy()
    if isinstance(cleaned.columns, pd.MultiIndex):
        # yfinance often returns (Price, Ticker); keep level 0 price names
        cleaned.columns = [str(col[0]).strip() for col in cleaned.columns]
    else:
        cleaned.columns = [str(col).strip() for col in cleaned.columns]
    return cleaned


def normalize_column_names(df: pd.DataFrame) -> pd.DataFrame:
    """Normalize common date/OHLCV column variations to canonical schema."""
    cleaned = df.copy()
    # If Date or Datetime is in the index, bring it into columns
    if cleaned.index.name in ("Date", "Datetime", "Timestamp", "date", "datetime", "timestamp") or isinstance(
        cleaned.index, pd.DatetimeIndex
    ):
        cleaned = cleaned.reset_index()

    rename_map = {}
    for col in cleaned.columns:
        low = str(col).strip().lower()
        if low in ("date", "datetime", "timestamp", "time", "index"):
            rename_map[col] = "Date"
        elif low == "open":
            rename_map[col] = "Open"
        elif low == "high":
            rename_map[col] = "High"
        elif low == "low":
            rename_map[col] = "Low"
        elif low == "close":
            rename_map[col] = "Close"
        elif low in ("adj close", "adj_close", "adjusted close", "adjusted_close"):
            rename_map[col] = "Adj Close"
        elif low == "volume":
            rename_map[col] = "Volume"

    cleaned = cleaned.rename(columns=rename_map)

    # Handle duplicate column names if any arose from flattening
    if cleaned.columns.duplicated().any():
        cleaned = cleaned.loc[:, ~cleaned.columns.duplicated(keep="first")]

    return cleaned


def apply_adjusted_prices(df: pd.DataFrame) -> pd.DataFrame:
    """Adjust OHLC prices consistently if Adj Close differs from Close."""
    cleaned = df.copy()
    if "Adj Close" in cleaned.columns and "Close" in cleaned.columns:
        adj = pd.to_numeric(cleaned["Adj Close"], errors="coerce")
        close = pd.to_numeric(cleaned["Close"], errors="coerce")
        valid = (close > 0) & adj.notna() & close.notna()
        if valid.any():
            ratio = (adj[valid] / close[valid]).replace([np.inf, -np.inf], np.nan)
            # Only adjust if there is a meaningful adjustment difference
            if (ratio - 1.0).abs().max() > 1e-6:
                for col in ("Open", "High", "Low", "Close"):
                    if col in cleaned.columns:
                        cleaned.loc[valid, col] = (
                            pd.to_numeric(cleaned.loc[valid, col], errors="coerce") * ratio
                        )
        cleaned = cleaned.drop(columns=["Adj Close"])
    return cleaned


def preprocess_ohlcv(raw_df: pd.DataFrame) -> pd.DataFrame:
    """Clean, normalize, validate, and sort OHLCV market data.

    Steps performed:
    1. Flatten yfinance MultiIndex columns.
    2. Normalize column names (Date, Open, High, Low, Close, Volume).
    3. Apply consistent adjusted price scaling if Adj Close exists.
    4. Convert Date to timezone-naive UTC-normalized pandas datetime.
    5. Convert OHLCV columns to numeric floats.
    6. Drop rows missing essential prices or containing non-positive values.
    7. Remove duplicate timestamps (keeping the latest record).
    8. Sort chronologically ascending.
    9. Validate OHLC consistency (High >= Low, High >= Open/Close, Low <= Open/Close).
    """
    if raw_df is None or raw_df.empty:
        raise DataValidationError("Market dataset is empty.")

    df = flatten_yfinance_columns(raw_df)
    df = normalize_column_names(df)
    df = apply_adjusted_prices(df)

    missing_cols = [c for c in ["Date", "Open", "High", "Low", "Close"] if c not in df.columns]
    if missing_cols:
        raise DataValidationError(f"Missing required columns: {', '.join(missing_cols)}")

    if "Volume" not in df.columns:
        df["Volume"] = 0.0

    # Parse datetime and normalize timezone to UTC naive ISO-compatible timestamps
    df["Date"] = pd.to_datetime(df["Date"], errors="coerce", utc=True)
    df = df.dropna(subset=["Date"])
    if df.empty:
        raise DataValidationError("No valid timestamps found in dataset.")
    df["Date"] = df["Date"].dt.tz_convert("UTC").dt.tz_localize(None)

    # Convert OHLCV columns to numeric
    for col in ["Open", "High", "Low", "Close", "Volume"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")

    # Fill missing volume with 0; drop rows missing any OHLC price
    df["Volume"] = df["Volume"].fillna(0.0).clip(lower=0.0)
    df = df.dropna(subset=["Open", "High", "Low", "Close"])
    if df.empty:
        raise DataValidationError("All OHLC rows contained missing values.")

    # Reject or filter non-positive prices
    valid_prices = (
        (df["Open"] > 0)
        & (df["High"] > 0)
        & (df["Low"] > 0)
        & (df["Close"] > 0)
    )
    df = df.loc[valid_prices].copy()
    if df.empty:
        raise DataValidationError("Dataset contains no positive OHLC prices.")

    # Remove duplicate timestamps & sort chronologically
    df = df.drop_duplicates(subset=["Date"], keep="last")
    df = df.sort_values("Date", ascending=True).reset_index(drop=True)

    # Repair minor floating-point OHLC rounding inconsistencies; reject severely invalid rows
    row_max_oc = df[["Open", "Close"]].max(axis=1)
    row_min_oc = df[["Open", "Close"]].min(axis=1)

    # Detect severely corrupt OHLC (e.g., High < Low by more than 1%)
    corrupt_mask = df["High"] < (df["Low"] * 0.99)
    if corrupt_mask.all():
        raise DataValidationError("Invalid OHLCV records: High price is consistently below Low price.")
    df = df.loc[~corrupt_mask].copy()

    # Ensure strict OHLC envelope invariant
    df["High"] = np.maximum(df["High"], row_max_oc)
    df["Low"] = np.minimum(df["Low"], row_min_oc)

    # Round prices cleanly while preserving precision
    for col in ["Open", "High", "Low", "Close"]:
        df[col] = df[col].astype(float).round(6)
    df["Volume"] = df["Volume"].astype(float).round(2)

    df = df[REQUIRED_COLUMNS].reset_index(drop=True)
    if df.empty:
        raise DataValidationError("No valid OHLCV records remain after preprocessing.")
    return df
