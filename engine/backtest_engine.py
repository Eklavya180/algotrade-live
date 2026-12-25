"""Custom historical backtesting engine built from scratch using Python and Pandas."""

from __future__ import annotations

import math
from typing import Any
import pandas as pd

from engine.performance_metrics import calculate_performance_metrics, compute_drawdown_series
from engine.risk_manager import RiskConfig, RiskManager
from services.data_loader import infer_asset_metadata
from strategies import get_strategy


class BacktestError(ValueError):
    """Raised when backtest configuration or execution fails."""


def _compute_monthly_returns(equity_curve: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not equity_curve:
        return []
    df = pd.DataFrame(equity_curve)
    df["dt"] = pd.to_datetime(df["timestamp"], errors="coerce")
    df = df.dropna(subset=["dt"])
    if df.empty:
        return []
    df["ym"] = df["dt"].dt.to_period("M").astype(str)
    grouped = df.groupby("ym", sort=True)["total_equity"].agg(["first", "last"]).reset_index()
    results = []
    prev_end = None
    for _, row in grouped.iterrows():
        base = prev_end if prev_end is not None else float(row["first"])
        end_val = float(row["last"])
        ret = ((end_val - base) / base * 100.0) if base > 0 else 0.0
        results.append({"month": row["ym"], "return_pct": round(ret, 2)})
        prev_end = end_val
    return results


def _extract_indicator_series(df_signals: pd.DataFrame) -> dict[str, list[float | None]]:
    ignore_cols = {"Date", "Open", "High", "Low", "Close", "Volume", "signal"}
    indicators: dict[str, list[float | None]] = {}
    for col in df_signals.columns:
        if col in ignore_cols:
            continue
        vals = []
        for v in df_signals[col].tolist():
            if v is None or (isinstance(v, float) and (math.isnan(v) or math.isinf(v))):
                vals.append(None)
            else:
                vals.append(round(float(v), 4))
        indicators[col] = vals
    return indicators


class BacktestEngine:
    """Chronological, leak-free backtesting engine sharing strategy & risk logic with live mode."""

    def run(
        self,
        data: pd.DataFrame,
        symbol: str,
        strategy_name: str,
        strategy_params: dict[str, Any] | None = None,
        initial_capital: float = 100000.0,
        fee_pct: float = 0.1,
        slippage_pct: float = 0.05,
        risk_config: RiskConfig | dict[str, Any] | None = None,
        timeframe: str = "1d",
        currency: str | None = None,
        asset_type: str | None = None,
        data_source: str = "yfinance",
    ) -> dict[str, Any]:
        if initial_capital <= 0:
            raise BacktestError("Initial capital must be strictly positive.")
        if fee_pct < 0 or slippage_pct < 0:
            raise BacktestError("Transaction fee and slippage percentages cannot be negative.")

        meta = infer_asset_metadata(symbol)
        resolved_currency = currency or meta["currency"]
        resolved_asset_type = asset_type or meta["asset_type"]
        is_crypto = resolved_asset_type.upper() == "CRYPTO"

        risk_cfg = (
            risk_config
            if isinstance(risk_config, RiskConfig)
            else RiskConfig.from_dict(risk_config)
        )
        risk_manager = RiskManager(risk_cfg)

        strategy = get_strategy(strategy_name)
        validated_params = strategy.merge_parameters(strategy_params)
        df = strategy.generate_signals(data, validated_params)

        n = len(df)
        if n < 2:
            raise BacktestError("At least 2 candles are required to execute a backtest.")

        available_cash = float(initial_capital)
        open_position: dict[str, Any] | None = None
        completed_trades: list[dict[str, Any]] = []
        execution_markers: list[dict[str, Any]] = []
        equity_curve: list[dict[str, Any]] = []

        bh_entry_price = float(df["Open"].iloc[0]) * (1.0 + slippage_pct / 100.0)
        bh_effective_unit_cost = bh_entry_price * (1.0 + fee_pct / 100.0)
        bh_qty = (
            round(initial_capital / bh_effective_unit_cost, 6)
            if is_crypto
            else float(math.floor(initial_capital / bh_effective_unit_cost))
        )
        bh_leftover_cash = initial_capital - (bh_qty * bh_effective_unit_cost)

        pending_signal = 0
        pending_signal_ts = ""

        def _close_position(
            pos: dict[str, Any],
            raw_exit_price: float,
            exit_ts: str,
            exit_reason: str,
        ) -> None:
            nonlocal available_cash
            exec_exit_price = raw_exit_price * (1.0 - slippage_pct / 100.0)
            gross_proceeds = pos["quantity"] * exec_exit_price
            exit_fee = gross_proceeds * (fee_pct / 100.0)
            net_proceeds = gross_proceeds - exit_fee

            available_cash += net_proceeds
            gross_pnl = (exec_exit_price - pos["entry_price"]) * pos["quantity"]
            total_charges = pos["entry_fee"] + exit_fee
            net_pnl = net_proceeds - pos["total_investment"]
            ret_pct = (net_pnl / pos["total_investment"] * 100.0) if pos["total_investment"] > 0 else 0.0

            trade_num = len(completed_trades) + 1
            completed_trades.append(
                {
                    "trade_number": trade_num,
                    "trade_id": f"SIM-{trade_num:03d}",
                    "symbol": symbol,
                    "strategy_name": strategy.name,
                    "entry_date": pos["entry_date"],
                    "entry_price": round(pos["entry_price"], 4),
                    "exit_date": exit_ts,
                    "exit_price": round(exec_exit_price, 4),
                    "quantity": round(pos["quantity"], 6),
                    "total_investment": round(pos["total_investment"], 2),
                    "gross_pnl": round(gross_pnl, 2),
                    "transaction_charges": round(total_charges, 2),
                    "net_pnl": round(net_pnl, 2),
                    "return_pct": round(ret_pct, 2),
                    "remaining_balance": round(available_cash, 2),
                    "exit_reason": exit_reason,
                }
            )
            execution_markers.append(
                {
                    "timestamp": exit_ts,
                    "signal_timestamp": pending_signal_ts if exit_reason == "STRATEGY_SIGNAL" else exit_ts,
                    "side": "SELL",
                    "price": round(exec_exit_price, 4),
                    "quantity": round(pos["quantity"], 6),
                    "reason": exit_reason,
                    "net_pnl": round(net_pnl, 2),
                }
            )

        for i in range(n):
            row = df.iloc[i]
            ts = row["Date"].isoformat()
            c_open = float(row["Open"])
            c_high = float(row["High"])
            c_low = float(row["Low"])
            c_close = float(row["Close"])
            bar_signal = int(row["signal"])

            if pending_signal == 1 and open_position is None:
                allocated_cash = risk_manager.compute_allocated_cash(available_cash, available_cash)
                exec_buy_price = c_open * (1.0 + slippage_pct / 100.0)
                unit_cost_with_fee = exec_buy_price * (1.0 + fee_pct / 100.0)

                if unit_cost_with_fee > 0 and allocated_cash > 0:
                    raw_qty = allocated_cash / unit_cost_with_fee
                    qty = round(raw_qty, 6) if is_crypto else float(math.floor(raw_qty))
                    if qty > 0:
                        gross_cost = qty * exec_buy_price
                        entry_fee = gross_cost * (fee_pct / 100.0)
                        total_cost = gross_cost + entry_fee
                        if total_cost <= available_cash + 1e-9:
                            available_cash = max(0.0, available_cash - total_cost)
                            levels = risk_manager.initial_levels(exec_buy_price)
                            open_position = {
                                "entry_date": ts,
                                "entry_price": exec_buy_price,
                                "quantity": qty,
                                "entry_fee": entry_fee,
                                "total_investment": total_cost,
                                "levels": levels,
                            }
                            execution_markers.append(
                                {
                                    "timestamp": ts,
                                    "signal_timestamp": pending_signal_ts,
                                    "side": "BUY",
                                    "price": round(exec_buy_price, 4),
                                    "quantity": round(qty, 6),
                                    "reason": "STRATEGY_SIGNAL",
                                }
                            )

            elif pending_signal == -1 and open_position is not None:
                _close_position(open_position, c_open, ts, "STRATEGY_SIGNAL")
                open_position = None

            if open_position is not None:
                trigger_price, trigger_reason = risk_manager.evaluate_candle(
                    c_open, c_high, c_low, open_position["levels"]
                )
                if trigger_price is not None and trigger_reason is not None:
                    _close_position(open_position, trigger_price, ts, trigger_reason)
                    open_position = None

            if i == n - 1 and open_position is not None:
                _close_position(open_position, c_close, ts, "END_OF_DATASET")
                open_position = None

            holdings_val = (open_position["quantity"] * c_close) if open_position is not None else 0.0
            total_equity = available_cash + holdings_val
            bh_equity = bh_leftover_cash + (bh_qty * c_close)

            equity_curve.append(
                {
                    "timestamp": ts,
                    "cash": round(available_cash, 2),
                    "holdings_value": round(holdings_val, 2),
                    "total_equity": round(total_equity, 2),
                    "buy_hold_equity": round(bh_equity, 2),
                }
            )

            pending_signal = bar_signal if i < n - 1 else 0
            pending_signal_ts = ts if bar_signal != 0 else ""

        dd_series, _, _ = compute_drawdown_series([pt["total_equity"] for pt in equity_curve])
        for idx, dd_val in enumerate(dd_series):
            equity_curve[idx]["drawdown_pct"] = dd_val

        final_equity = equity_curve[-1]["total_equity"]
        final_bh_equity = equity_curve[-1]["buy_hold_equity"]
        benchmark_return_pct = (
            (final_bh_equity - initial_capital) / initial_capital * 100.0
            if initial_capital > 0
            else 0.0
        )

        total_days = max(1, int((df["Date"].iloc[-1] - df["Date"].iloc[0]).days))
        metrics = calculate_performance_metrics(
            initial_capital=initial_capital,
            final_equity=final_equity,
            available_balance=available_cash,
            invested_capital=0.0,
            trades=completed_trades,
            equity_curve=equity_curve,
            benchmark_return_pct=benchmark_return_pct,
            asset_type=resolved_asset_type,
            timeframe=timeframe,
            total_days=total_days,
            is_live_session=False,
        )

        chart_data = {
            "timestamps": [d.isoformat() for d in df["Date"]],
            "open": [round(float(v), 4) for v in df["Open"]],
            "high": [round(float(v), 4) for v in df["High"]],
            "low": [round(float(v), 4) for v in df["Low"]],
            "close": [round(float(v), 4) for v in df["Close"]],
            "volume": [round(float(v), 2) for v in df["Volume"]],
            "indicators": _extract_indicator_series(df),
            "chart_type": strategy.chart_type,
            "oscillator_title": strategy.oscillator_title,
            "markers": execution_markers,
            "monthly_returns": _compute_monthly_returns(equity_curve),
        }

        return {
            "symbol": symbol,
            "strategy_name": strategy.name,
            "strategy_display_name": strategy.display_name,
            "timeframe": timeframe,
            "start_date": df["Date"].iloc[0].strftime("%Y-%m-%d"),
            "end_date": df["Date"].iloc[-1].strftime("%Y-%m-%d"),
            "currency": resolved_currency,
            "asset_type": resolved_asset_type,
            "data_source": data_source,
            "parameters": validated_params,
            "risk_config": risk_cfg.to_dict(),
            "fee_pct": fee_pct,
            "slippage_pct": slippage_pct,
            "metrics": metrics,
            "equity_curve": equity_curve,
            "trades": completed_trades,
            "chart_data": chart_data,
        }
