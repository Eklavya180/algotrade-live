"""Unit and integration tests for CandleBuilder, StrategyManager, MarketReplay, and ComparisonEngine."""

from datetime import datetime
import numpy as np
import pandas as pd
import pytz

from database import db
from database.models import ComparisonSession, StrategyPortfolio
from engine.comparison_engine import ComparisonEngine
from engine.strategy_manager import StrategyManager
from services.candle_builder import CandleBuilder, align_candle_bucket
from services.market_replay import MarketReplayController

IST = pytz.timezone("Asia/Kolkata")


def test_candle_builder_ohlc_boundaries_and_no_fake_volume():
    cb = CandleBuilder(timeframe="1m")
    # Seed historical candle at 09:15 so 09:15 ticks are skipped (no overlap)
    cb.seed_last_historical_timestamp("RELIANCE", "2026-12-24T09:15:00")

    t_overlap = IST.localize(datetime(2026, 12, 24, 9, 15, 30))
    fin, _ = cb.process_tick("RELIANCE", "NSE", 1400.0, t_overlap)
    assert fin is None

    # 09:16 bucket ticks
    t1 = IST.localize(datetime(2026, 12, 24, 9, 16, 5))
    t2 = IST.localize(datetime(2026, 12, 24, 9, 16, 20))
    t3 = IST.localize(datetime(2026, 12, 24, 9, 16, 45))
    t_next = IST.localize(datetime(2026, 12, 24, 9, 17, 2))

    cb.process_tick("RELIANCE", "NSE", 1410.0, t1)
    cb.process_tick("RELIANCE", "NSE", 1425.0, t2)
    cb.process_tick("RELIANCE", "NSE", 1405.0, t3)
    finalized, forming = cb.process_tick("RELIANCE", "NSE", 1418.0, t_next)

    assert finalized is not None
    assert finalized["open"] == 1410.0
    assert finalized["high"] == 1425.0
    assert finalized["low"] == 1405.0
    assert finalized["close"] == 1405.0
    # Volume must NOT be fabricated from LTP ticks
    assert finalized["volume"] is None
    assert forming["timestamp"] == align_candle_bucket(t_next, "1m").isoformat()


def test_multi_strategy_replay_independent_portfolios_and_ranking(app):
    with app.app_context():
        # Create deterministic 90-candle oscillating dataset so crossovers occur
        dates = pd.date_range("2026-01-01", periods=90, freq="D")
        closes = [1000.0 + 90.0 * np.sin(i / 4.5) + i * 0.8 for i in range(90)]
        df = pd.DataFrame(
            {
                "Date": dates,
                "Open": [c * 0.998 for c in closes],
                "High": [c * 1.01 for c in closes],
                "Low": [c * 0.99 for c in closes],
                "Close": closes,
                "Volume": [10000.0] * 90,
            }
        )

        mgr = StrategyManager()
        mgr.bind_app(app, None)

        snap = mgr.start_session(
            symbol="RELIANCE",
            exchange="NSE",
            timeframe="1d",
            strategy_names=["SMA_Crossover", "EMA_Crossover", "RSI_MeanReversion", "MACD_Crossover", "Bollinger_Bands"],
            initial_capital_per_strategy=100000.0,
            execution_mode="REPLAY",
            simulation_mode="POSITIONAL",
            replay_speed=100,
            replay_candles_df=df,
        )
        session_id = snap["session"]["id"]

        # Pause and manually step remaining candles synchronously for deterministic verification
        mgr.pause_session()
        while mgr._replay_controller.step_next():
            pass
        final_snap = mgr.stop_session()

        assert final_snap["status"] == "STOPPED"
        lb = final_snap["leaderboard"]
        assert len(lb) == 5
        # Verify ranks are sorted descending by return_pct
        returns = [r["return_pct"] for r in lb]
        assert returns == sorted(returns, reverse=True)

        # Verify every strategy owns an independent StrategyPortfolio in SQLite
        pfs = StrategyPortfolio.query.filter_by(session_id=session_id).all()
        assert len(pfs) == 5
        assert all(p.initial_capital == 100000.0 for p in pfs)
        sess = db.session.get(ComparisonSession, session_id)
        assert sess.status == "STOPPED"


def test_comparison_engine_tie_ranking():
    rows = [
        {"display_name": "StratA", "metrics": {"total_return_pct": 5.0, "max_drawdown_pct": 1.0, "total_completed_trades": 6}},
        {"display_name": "StratB", "metrics": {"total_return_pct": 5.0, "max_drawdown_pct": 2.0, "total_completed_trades": 3}},
        {"display_name": "StratC", "metrics": {"total_return_pct": 2.0, "max_drawdown_pct": 0.5, "total_completed_trades": 7}},
    ]
    res = ComparisonEngine.rank_strategies(rows, sort_by="return_pct")
    assert [r["rank"] for r in res["leaderboard"]] == [1, 1, 3]
    assert res["leaderboard"][1]["sample_warning"] is True
    assert res["lowest_drawdown_strategy"] == "StratC"
