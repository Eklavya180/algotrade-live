"""Historical Backtesting, Performance Analytics, and Strategy Comparison APIs."""

from __future__ import annotations

import csv
import io
import json
from datetime import datetime, timedelta
from typing import Any

from flask import Blueprint, Response, jsonify, render_template, request

from database import db
from database.models import BacktestRun, BacktestTrade, ComparisonSession, StrategyPortfolio
from engine.backtest_engine import BacktestEngine, BacktestError
from engine.portfolio_manager import PortfolioManager
from engine.risk_manager import RiskConfig
from routes.market import load_dataset_by_params
from services.data_loader import INSTRUMENT_CATALOG, SUPPORTED_INTERVALS, MarketDataError
from strategies import STRATEGY_REGISTRY, list_strategies_metadata
from strategies.base_strategy import StrategyError

backtesting_bp = Blueprint("backtesting", __name__)


def _persist_backtest_run(result: dict[str, Any]) -> BacktestRun:
    metrics = result["metrics"]
    run = BacktestRun(
        symbol=result["symbol"],
        strategy_name=result["strategy_name"],
        timeframe=result["timeframe"],
        start_date=result["start_date"],
        end_date=result["end_date"],
        currency=result["currency"],
        data_source=result["data_source"],
        initial_capital=metrics["initial_capital"],
        final_equity=metrics["final_portfolio_value"],
        net_pnl=metrics["net_profit_loss"],
        return_pct=metrics["total_return_pct"],
        win_rate=metrics["win_rate"],
        max_drawdown_pct=metrics["max_drawdown_pct"],
        sharpe_ratio=metrics["sharpe_ratio"],
        sortino_ratio=metrics.get("sortino_ratio"),
        profit_factor=metrics["profit_factor"],
        total_trades=metrics["total_completed_trades"],
        benchmark_return_pct=metrics["benchmark_return_pct"],
        parameters_json=json.dumps(result["parameters"]),
        risk_config_json=json.dumps(result["risk_config"]),
        metrics_json=json.dumps(metrics),
        equity_curve_json=json.dumps(result["equity_curve"]),
        chart_data_json=json.dumps(result["chart_data"]),
    )
    db.session.add(run)
    db.session.flush()

    for t in result["trades"]:
        db.session.add(
            BacktestTrade(
                backtest_id=run.id,
                trade_number=t["trade_number"],
                symbol=t["symbol"],
                strategy_name=t["strategy_name"],
                entry_date=t["entry_date"],
                entry_price=t["entry_price"],
                exit_date=t["exit_date"],
                exit_price=t["exit_price"],
                quantity=t["quantity"],
                total_investment=t["total_investment"],
                gross_pnl=t["gross_pnl"],
                transaction_charges=t["transaction_charges"],
                net_pnl=t["net_pnl"],
                return_pct=t["return_pct"],
                remaining_balance=t["remaining_balance"],
                exit_reason=t["exit_reason"],
            )
        )
    db.session.commit()
    return run


@backtesting_bp.route("/backtest")
def backtest_page():
    """Historical Backtesting configuration page."""
    today = datetime.now().date()
    settings = PortfolioManager.get_settings().to_dict()
    return render_template(
        "backtest.html",
        active_page="backtest",
        catalog=INSTRUMENT_CATALOG,
        intervals=SUPPORTED_INTERVALS,
        strategies=list_strategies_metadata(),
        settings=settings,
        default_start=(today - timedelta(days=900)).strftime("%Y-%m-%d"),
        default_end=today.strftime("%Y-%m-%d"),
    )


@backtesting_bp.route("/analytics")
@backtesting_bp.route("/results")
@backtesting_bp.route("/results/<int:backtest_id>")
def results_page(backtest_id: int | None = None):
    """Performance Analytics & Historical vs Live Comparison Report page."""
    saved_runs = BacktestRun.query.order_by(BacktestRun.created_at.desc()).limit(25).all()
    selected = db.session.get(BacktestRun, backtest_id) if backtest_id else (saved_runs[0] if saved_runs else None)

    # Fetch recent live/replay sessions for historical vs live comparison
    live_sessions = (
        ComparisonSession.query.filter(ComparisonSession.execution_mode != "SYSTEM_PAPER")
        .order_by(ComparisonSession.created_at.desc())
        .limit(10)
        .all()
    )
    live_summaries = []
    for s in live_sessions:
        pfs = StrategyPortfolio.query.filter_by(session_id=s.id).all()
        for p in pfs:
            summ = PortfolioManager.get_portfolio_summary(p)
            live_summaries.append(
                {
                    "session_id": s.id,
                    "mode": s.execution_mode,
                    "symbol": s.symbol,
                    "timeframe": s.timeframe,
                    "strategy_name": p.strategy_name,
                    "return_pct": summ["analytics"]["total_return_pct"],
                    "net_pnl": summ["analytics"]["net_profit_loss"],
                    "max_drawdown_pct": summ["analytics"]["max_drawdown_pct"],
                    "win_rate": summ["analytics"]["win_rate"],
                    "total_trades": summ["analytics"]["total_completed_trades"],
                }
            )

    return render_template(
        "results.html",
        active_page="analytics",
        saved_runs=[r.to_summary_dict() for r in saved_runs],
        selected_run=selected.to_full_dict() if selected else None,
        live_summaries=live_summaries,
    )


@backtesting_bp.route("/compare")
def comparison_page():
    """Historical Multi-Strategy Comparison page."""
    today = datetime.now().date()
    settings = PortfolioManager.get_settings().to_dict()
    return render_template(
        "comparison.html",
        active_page="compare",
        catalog=INSTRUMENT_CATALOG,
        intervals=SUPPORTED_INTERVALS,
        strategies=list_strategies_metadata(),
        settings=settings,
        default_start=(today - timedelta(days=900)).strftime("%Y-%m-%d"),
        default_end=today.strftime("%Y-%m-%d"),
    )


@backtesting_bp.route("/api/strategies", methods=["GET"])
def api_strategies():
    return jsonify({"status": "success", "strategies": list_strategies_metadata()})


@backtesting_bp.route("/api/backtest", methods=["POST"])
def api_run_backtest():
    payload = request.get_json(silent=True) or {}

    symbol = payload.get("symbol", "DEMO-RELIANCE")
    exchange = payload.get("exchange", "NSE")
    strategy_name = payload.get("strategy", "EMA_Crossover")
    start_date = payload.get("start_date") or None
    end_date = payload.get("end_date") or None
    interval = payload.get("interval", "1d")
    csv_id = payload.get("csv_id") or None
    save_run = bool(payload.get("save", True))

    settings = PortfolioManager.get_settings()
    try:
        initial_capital = float(payload.get("initial_capital", settings.default_initial_capital))
        fee_pct = float(payload.get("fee_pct", settings.transaction_fee_pct))
        slippage_pct = float(payload.get("slippage_pct", settings.slippage_pct))
        risk_config = RiskConfig(
            capital_allocation_pct=float(payload.get("capital_allocation_pct", settings.capital_allocation_pct)),
            stop_loss_pct=float(payload.get("stop_loss_pct", settings.stop_loss_pct)),
            take_profit_pct=float(payload.get("take_profit_pct", settings.take_profit_pct)),
            trailing_stop_pct=float(payload.get("trailing_stop_pct", settings.trailing_stop_pct)),
            enable_stop_loss=bool(payload.get("enable_stop_loss", settings.enable_stop_loss)),
            enable_take_profit=bool(payload.get("enable_take_profit", settings.enable_take_profit)),
            enable_trailing_stop=bool(payload.get("enable_trailing_stop", settings.enable_trailing_stop)),
        )
    except (TypeError, ValueError) as exc:
        return jsonify({"status": "error", "message": f"Invalid numeric parameter: {exc}"}), 400

    strategy_params = payload.get("parameters") or {}

    try:
        df, meta = load_dataset_by_params(symbol, start_date, end_date, interval, csv_id, exchange)
        engine = BacktestEngine()
        result = engine.run(
            data=df,
            symbol=meta["symbol"],
            strategy_name=strategy_name,
            strategy_params=strategy_params,
            initial_capital=initial_capital,
            fee_pct=fee_pct,
            slippage_pct=slippage_pct,
            risk_config=risk_config,
            timeframe=interval,
            currency=payload.get("currency") or meta["currency"],
            asset_type=meta["asset_type"],
            data_source=meta["data_source"],
        )
    except (MarketDataError, StrategyError, BacktestError, ValueError) as exc:
        return jsonify({"status": "error", "message": str(exc)}), 400

    result["data_meta"] = meta
    if save_run:
        saved = _persist_backtest_run(result)
        result["id"] = saved.id
        result["saved"] = True
    else:
        result["id"] = None
        result["saved"] = False

    return jsonify({"status": "success", "backtest": result}), 200


@backtesting_bp.route("/api/backtests/save", methods=["POST"])
def api_save_backtest():
    payload = request.get_json(silent=True) or {}
    if "metrics" not in payload or "equity_curve" not in payload or "trades" not in payload:
        return jsonify({"status": "error", "message": "Invalid backtest payload to save."}), 400
    saved = _persist_backtest_run(payload)
    return jsonify({"status": "success", "id": saved.id, "backtest": saved.to_summary_dict()}), 201


@backtesting_bp.route("/api/backtests", methods=["GET"])
def api_list_backtests():
    runs = BacktestRun.query.order_by(BacktestRun.created_at.desc()).limit(50).all()
    return jsonify({"status": "success", "backtests": [r.to_summary_dict() for r in runs]})


@backtesting_bp.route("/api/backtest/<int:backtest_id>", methods=["GET"])
def api_get_backtest(backtest_id: int):
    run = db.session.get(BacktestRun, backtest_id)
    if run is None:
        return jsonify({"status": "error", "message": f"Backtest #{backtest_id} not found."}), 404
    return jsonify({"status": "success", "backtest": run.to_full_dict()})


@backtesting_bp.route("/api/backtest/<int:backtest_id>", methods=["DELETE"])
def api_delete_backtest(backtest_id: int):
    run = db.session.get(BacktestRun, backtest_id)
    if run is None:
        return jsonify({"status": "error", "message": f"Backtest #{backtest_id} not found."}), 404
    db.session.delete(run)
    db.session.commit()
    return jsonify({"status": "success", "message": f"Deleted backtest #{backtest_id}."})


@backtesting_bp.route("/api/compare", methods=["POST"])
def api_compare_strategies():
    payload = request.get_json(silent=True) or {}
    symbol = payload.get("symbol", "DEMO-RELIANCE")
    exchange = payload.get("exchange", "NSE")
    start_date = payload.get("start_date") or None
    end_date = payload.get("end_date") or None
    interval = payload.get("interval", "1d")
    csv_id = payload.get("csv_id") or None
    strategy_names = payload.get("strategies") or list(STRATEGY_REGISTRY.keys())

    if not isinstance(strategy_names, list) or len(strategy_names) < 2:
        return jsonify({"status": "error", "message": "Select at least 2 strategies to compare."}), 400

    settings = PortfolioManager.get_settings()
    try:
        initial_capital = float(payload.get("initial_capital", settings.default_initial_capital))
        fee_pct = float(payload.get("fee_pct", settings.transaction_fee_pct))
        slippage_pct = float(payload.get("slippage_pct", settings.slippage_pct))
        risk_config = RiskConfig(
            capital_allocation_pct=float(payload.get("capital_allocation_pct", settings.capital_allocation_pct)),
            stop_loss_pct=float(payload.get("stop_loss_pct", settings.stop_loss_pct)),
            take_profit_pct=float(payload.get("take_profit_pct", settings.take_profit_pct)),
            trailing_stop_pct=float(payload.get("trailing_stop_pct", settings.trailing_stop_pct)),
            enable_stop_loss=bool(payload.get("enable_stop_loss", settings.enable_stop_loss)),
            enable_take_profit=bool(payload.get("enable_take_profit", settings.enable_take_profit)),
            enable_trailing_stop=bool(payload.get("enable_trailing_stop", settings.enable_trailing_stop)),
        )
    except (TypeError, ValueError) as exc:
        return jsonify({"status": "error", "message": f"Invalid comparison parameter: {exc}"}), 400

    try:
        df, meta = load_dataset_by_params(symbol, start_date, end_date, interval, csv_id, exchange)
    except MarketDataError as exc:
        return jsonify({"status": "error", "message": str(exc)}), 400

    engine = BacktestEngine()
    comparisons = []
    errors = []

    for s_name in strategy_names:
        try:
            res = engine.run(
                data=df,
                symbol=meta["symbol"],
                strategy_name=s_name,
                initial_capital=initial_capital,
                fee_pct=fee_pct,
                slippage_pct=slippage_pct,
                risk_config=risk_config,
                timeframe=interval,
                currency=payload.get("currency") or meta["currency"],
                asset_type=meta["asset_type"],
                data_source=meta["data_source"],
            )
            comparisons.append(
                {
                    "strategy_name": res["strategy_name"],
                    "display_name": res["strategy_display_name"],
                    "metrics": res["metrics"],
                    "equity_curve": res["equity_curve"],
                }
            )
        except (StrategyError, BacktestError, ValueError) as exc:
            errors.append({"strategy": s_name, "error": str(exc)})

    if not comparisons:
        return jsonify({"status": "error", "message": "All selected strategies failed.", "errors": errors}), 400

    return jsonify(
        {
            "status": "success",
            "meta": meta,
            "initial_capital": initial_capital,
            "currency": payload.get("currency") or meta["currency"],
            "comparisons": comparisons,
            "errors": errors,
        }
    )


@backtesting_bp.route("/api/export/backtest/<int:backtest_id>", methods=["GET"])
def api_export_backtest_csv(backtest_id: int):
    run = db.session.get(BacktestRun, backtest_id)
    if run is None:
        return jsonify({"status": "error", "message": f"Backtest #{backtest_id} not found."}), 404

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "Trade ID", "Symbol", "Strategy", "Entry Date", "Entry Price",
            "Exit Date", "Exit Price", "Quantity", "Total Investment",
            "Gross PnL", "Transaction Charges", "Net PnL", "Return %",
            "Remaining Balance", "Exit Reason",
        ]
    )
    for t in run.trades:
        td = t.to_dict()
        writer.writerow(
            [
                td["trade_id"], td["symbol"], td["strategy_name"], td["entry_date"], td["entry_price"],
                td["exit_date"], td["exit_price"], td["quantity"], td["total_investment"],
                td["gross_pnl"], td["transaction_charges"], td["net_pnl"], td["return_pct"],
                td["remaining_balance"], td["exit_reason"],
            ]
        )

    filename = f"backtest_{run.id}_{run.symbol}_{run.strategy_name}.csv"
    return Response(
        buf.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
