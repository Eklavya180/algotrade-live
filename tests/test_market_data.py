"""Unit tests for market data loading, validation, and Pandas preprocessing."""

import io
from unittest.mock import patch
import pandas as pd
import pytest

from services.data_loader import (
    MarketDataError,
    fetch_market_data,
    load_csv_data,
    load_offline_sample_data,
    validate_date_range,
    validate_symbol,
)
from services.data_preprocessor import DataValidationError, preprocess_ohlcv


def test_invalid_symbol_rejected():
    with pytest.raises(MarketDataError):
        validate_symbol("")
    with pytest.raises(MarketDataError):
        validate_symbol("BAD SYMBOL!!")


def test_empty_dataset_rejected():
    with pytest.raises(DataValidationError):
        preprocess_ohlcv(pd.DataFrame())


def test_missing_close_column_rejected():
    df = pd.DataFrame({"Date": ["2026-01-01"], "Open": [100], "High": [105], "Low": [95]})
    with pytest.raises(DataValidationError, match="Close"):
        preprocess_ohlcv(df)


def test_duplicate_timestamps_removed_and_sorted():
    df = pd.DataFrame(
        {
            "Date": ["2026-01-03", "2026-01-01", "2026-01-03"],
            "Open": [110, 100, 112],
            "High": [115, 105, 118],
            "Low": [108, 98, 111],
            "Close": [112, 102, 116],
            "Volume": [1000, 900, 1500],
        }
    )
    cleaned = preprocess_ohlcv(df)
    assert len(cleaned) == 2
    assert cleaned["Date"].iloc[0] < cleaned["Date"].iloc[1]
    assert cleaned["Close"].iloc[1] == 116.0  # keep='last'


def test_yfinance_multiindex_flattened():
    arrays = [["Open", "High", "Low", "Close", "Volume"], ["RELIANCE.NS"] * 5]
    cols = pd.MultiIndex.from_arrays(arrays)
    idx = pd.date_range("2026-01-01", periods=3, freq="D")
    df = pd.DataFrame(
        [[100, 105, 99, 103, 5000], [103, 108, 102, 107, 6000], [107, 110, 105, 109, 5500]],
        index=idx,
        columns=cols,
    )
    cleaned = preprocess_ohlcv(df)
    assert list(cleaned.columns) == ["Date", "Open", "High", "Low", "Close", "Volume"]
    assert len(cleaned) == 3


def test_invalid_date_range_and_unsupported_interval():
    with pytest.raises(MarketDataError, match="earlier"):
        validate_date_range("2026-05-01", "2026-04-01", "1d")
    with pytest.raises(MarketDataError, match="Unsupported interval"):
        validate_date_range("2026-01-01", "2026-02-01", "2m")
    with pytest.raises(MarketDataError, match="maximum lookback"):
        validate_date_range("2025-01-01", "2026-01-01", "5m")


def test_network_failure_does_not_return_fake_data(tmp_path, monkeypatch):
    monkeypatch.setattr("services.data_loader.CACHE_DIR", tmp_path)
    with patch("services.data_loader.yf.download", side_effect=ConnectionError("No network")):
        with pytest.raises(MarketDataError, match="Network or provider error"):
            fetch_market_data("RELIANCE.NS", "2026-01-01", "2026-02-01", "1d", use_cache=False)


def test_invalid_csv_upload_rejected():
    bad_csv = io.StringIO("col1,col2\n1,2\n3,4\n")
    with pytest.raises(MarketDataError):
        load_csv_data(bad_csv, "BADCSV")


def test_offline_sample_dataset_loads_at_least_500_candles():
    df, meta = load_offline_sample_data()
    assert len(df) >= 500
    assert meta["is_synthetic"] is True
    assert meta["data_source"] == "offline_sample"
