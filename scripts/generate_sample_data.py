"""Generate a deterministic 600-candle synthetic OHLCV dataset for offline demonstration."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
import numpy as np
import pandas as pd


def generate_sample_ohlcv(num_candles: int = 600, seed: int = 42) -> pd.DataFrame:
    """Create a realistic trending + mean-reverting daily dataset ending recently."""
    rng = np.random.default_rng(seed)

    dates = []
    cur = datetime(2026, 12, 23)
    while len(dates) < num_candles:
        if cur.weekday() < 5:
            dates.append(cur)
        cur -= timedelta(days=1)
    dates.reverse()

    # Combine multi-cycle sine waves + controlled random walk so all 5 strategies trigger cleanly
    t = np.arange(num_candles, dtype=float)
    regime_wave = (
        180.0 * np.sin(2.0 * np.pi * t / 95.0)
        + 85.0 * np.sin(2.0 * np.pi * t / 37.0)
        + 0.45 * t
    )
    noise = rng.normal(0.0, 14.0, size=num_candles)
    base_close = 1250.0 + regime_wave + np.cumsum(rng.normal(0.15, 6.0, size=num_candles)) + noise
    close = np.maximum(base_close, 250.0)

    # Generate realistic Open, High, Low around Close
    open_prices = np.empty(num_candles, dtype=float)
    open_prices[0] = close[0] * (1.0 + rng.normal(0.0, 0.004))
    open_prices[1:] = close[:-1] * (1.0 + rng.normal(0.0, 0.0035, size=num_candles - 1))

    intraday_range = np.abs(rng.normal(0.011, 0.006, size=num_candles)) * close
    high = np.maximum(open_prices, close) + intraday_range * rng.uniform(0.3, 0.9, size=num_candles)
    low = np.minimum(open_prices, close) - intraday_range * rng.uniform(0.3, 0.9, size=num_candles)
    low = np.maximum(low, 1.0)

    volume = rng.integers(1_200_000, 8_500_000, size=num_candles).astype(float)

    return pd.DataFrame(
        {
            "Date": [d.strftime("%Y-%m-%d") for d in dates],
            "Open": np.round(open_prices, 2),
            "High": np.round(high, 2),
            "Low": np.round(low, 2),
            "Close": np.round(close, 2),
            "Volume": volume,
        }
    )


if __name__ == "__main__":
    out_path = Path(__file__).resolve().parent.parent / "data" / "sample_data.csv"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    df = generate_sample_ohlcv(num_candles=600, seed=42)
    df.to_csv(out_path, index=False)
    print(f"Generated {len(df)} synthetic OHLCV candles at {out_path}")
