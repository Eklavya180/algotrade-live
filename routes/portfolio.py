"""Virtual Portfolios, Paper Trading terminal, and Trade History routes."""

from __future__ import annotations

import csv
import io
from datetime import datetime

from flask import Blueprint, Response, jsonify, render_template, request

from database.models import ComparisonSession, SimulatedOrder, StrategyPortfolio, Trade
from engine.portfolio_manager import PortfolioError, PortfolioManager
from services.data_loader import INSTRUMENT_CATALOG

portfolio_bp = Blueprint("portfolio", __name__)


@portfolio_bp.route("/portfolio")
def portfolio_page():
    """Virtual Portfolios page showing Manual Paper, TradingView, and Strategy Session Portfolios."""
    manual_summary = PortfolioManager.get_summary(strategy_key="MANUAL_PAPER")
    tv_summary = PortfolioManager.get_summary(strategy_key="TRADINGVIEW_WEBHOOK")
    manual_p = PortfolioManager.get_portfolio_by_key("MANUAL_PAPER")
    orders = (
        SimulatedOrder.query.filter_by(portfolio_id=manual_p.id)
        .order_by(SimulatedOrder.created_at.desc())
        .limit(25)
        .all()
    )

    # Also gather latest active/saved comparison session portfolios
    latest_sess = (
        ComparisonSession.query.filter(ComparisonSession.execution_mode != "SYSTEM_PAPER")
        .order_by(ComparisonSession.created_at.desc())
        .first()
    )
    session_portfolios = []
    if latest_sess:
        for sp in StrategyPortfolio.query.filter_by(session_id=latest_sess.id).all():
            session_portfolios.append(PortfolioManager.get_portfolio_summary(sp))

    return render_template(
        "portfolio.html",
        active_page="portfolio",
        summary=manual_summary,
        tv_summary=tv_summary,
        orders=[o.to_dict() for o in orders],
        session_info=latest_sess.to_dict() if latest_sess else None,
        session_portfolios=session_portfolios,
        catalog=INSTRUMENT_CATALOG,
    )


@portfolio_bp.route("/history")
def history_page():
    """Complete trade and order history across paper & strategy sessions."""
    symbols = [r[0] for r in Trade.query.with_entities(Trade.symbol).distinct().all()]
    strategies = [r[0] for r in Trade.query.with_entities(Trade.strategy_name).distinct().all()]
    return render_template(
        "history.html",
        active_page="history",
        symbols=symbols,
        strategies=strategies,
    )


@portfolio_bp.route("/api/portfolio", methods=["GET"])
def api_portfolio():
    key = request.args.get("key", "MANUAL_PAPER")
    return jsonify({"status": "success", **PortfolioManager.get_summary(strategy_key=key)})


@portfolio_bp.route("/api/holdings", methods=["GET"])
def api_holdings():
    key = request.args.get("key", "MANUAL_PAPER")
    summary = PortfolioManager.get_summary(strategy_key=key)
    return jsonify({"status": "success", "holdings": summary["holdings"]})


@portfolio_bp.route("/api/trades", methods=["GET"])
def api_trades():
    symbol = (request.args.get("symbol") or "").strip().upper()
    strategy = (request.args.get("strategy") or "").strip()
    pnl_filter = (request.args.get("pnl") or "").strip().lower()
    search = (request.args.get("search") or "").strip().lower()
    start_date = (request.args.get("start_date") or "").strip()
    end_date = (request.args.get("end_date") or "").strip()
    side_filter = (request.args.get("side") or "").strip().upper()
    sort_by = request.args.get("sort_by", "exit_date")
    sort_dir = request.args.get("sort_dir", "desc")

    try:
        page = max(1, int(request.args.get("page", 1)))
        per_page = min(100, max(1, int(request.args.get("per_page", 20))))
    except ValueError:
        page, per_page = 1, 20

    query = Trade.query
    if symbol:
        query = query.filter(Trade.symbol == symbol)
    if strategy:
        query = query.filter(Trade.strategy_name == strategy)
    if pnl_filter == "profit":
        query = query.filter(Trade.net_pnl > 0)
    elif pnl_filter == "loss":
        query = query.filter(Trade.net_pnl < 0)
    if start_date:
        try:
            query = query.filter(Trade.exit_date >= datetime.strptime(start_date, "%Y-%m-%d"))
        except ValueError:
            pass
    if end_date:
        try:
            dt_end = datetime.strptime(end_date, "%Y-%m-%d").replace(hour=23, minute=59, second=59)
            query = query.filter(Trade.exit_date <= dt_end)
        except ValueError:
            pass
    if search:
        like_pat = f"%{search}%"
        query = query.filter(
            (Trade.symbol.ilike(like_pat))
            | (Trade.strategy_name.ilike(like_pat))
            | (Trade.trade_ref.ilike(like_pat))
            | (Trade.exit_reason.ilike(like_pat))
        )

    sort_col_map = {
        "exit_date": Trade.exit_date,
        "entry_date": Trade.entry_date,
        "net_pnl": Trade.net_pnl,
        "return_pct": Trade.return_pct,
        "symbol": Trade.symbol,
    }
    sort_col = sort_col_map.get(sort_by, Trade.exit_date)
    query = query.order_by(sort_col.asc() if sort_dir == "asc" else sort_col.desc())

    total = query.count()
    items = query.offset((page - 1) * per_page).limit(per_page).all()

    orders_q = SimulatedOrder.query
    if symbol:
        orders_q = orders_q.filter(SimulatedOrder.symbol == symbol)
    if side_filter in ("BUY", "SELL"):
        orders_q = orders_q.filter(SimulatedOrder.side == side_filter)
    orders = orders_q.order_by(SimulatedOrder.created_at.desc()).limit(50).all()

    return jsonify(
        {
            "status": "success",
            "trades": [t.to_dict() for t in items],
            "orders": [o.to_dict() for o in orders],
            "pagination": {
                "page": page,
                "per_page": per_page,
                "total": total,
                "pages": max(1, (total + per_page - 1) // per_page),
            },
        }
    )


@portfolio_bp.route("/api/trade/buy", methods=["POST"])
def api_trade_buy():
    payload = request.get_json(silent=True) or {}
    symbol = payload.get("symbol", "")
    try:
        quantity = float(payload.get("quantity", 0))
        price = float(payload.get("price", 0))
    except (TypeError, ValueError):
        return jsonify({"status": "error", "message": "Quantity and price must be numeric."}), 400

    strategy_name = str(payload.get("strategy_name") or "Manual Paper Trade")
    try:
        order = PortfolioManager.execute_buy(
            symbol=symbol,
            quantity=quantity,
            price=price,
            source="MANUAL",
            strategy_name=strategy_name,
        )
    except PortfolioError as exc:
        return jsonify({"status": "error", "message": str(exc)}), 400

    return jsonify(
        {
            "status": "success",
            "message": f"Simulated BUY executed for {order.quantity} {order.symbol} @ {order.executed_price:.2f}.",
            "order": order.to_dict(),
            "portfolio": PortfolioManager.get_summary()["portfolio"],
        }
    ), 200


@portfolio_bp.route("/api/trade/sell", methods=["POST"])
def api_trade_sell():
    payload = request.get_json(silent=True) or {}
    symbol = payload.get("symbol", "")
    try:
        quantity = float(payload.get("quantity", 0))
        price = float(payload.get("price", 0))
    except (TypeError, ValueError):
        return jsonify({"status": "error", "message": "Quantity and price must be numeric."}), 400

    strategy_name = str(payload.get("strategy_name") or "Manual Paper Trade")
    try:
        order, trade = PortfolioManager.execute_sell(
            symbol=symbol,
            quantity=quantity,
            price=price,
            source="MANUAL",
            strategy_name=strategy_name,
        )
    except PortfolioError as exc:
        return jsonify({"status": "error", "message": str(exc)}), 400

    return jsonify(
        {
            "status": "success",
            "message": f"Simulated SELL executed for {order.quantity} {order.symbol} (Net PnL: {trade.net_pnl:+.2f}).",
            "order": order.to_dict(),
            "trade": trade.to_dict(),
            "portfolio": PortfolioManager.get_summary()["portfolio"],
        }
    ), 200


@portfolio_bp.route("/api/portfolio/reset", methods=["POST"])
def api_portfolio_reset():
    payload = request.get_json(silent=True) or {}
    new_cap = payload.get("initial_capital")
    new_cur = payload.get("currency")
    key = payload.get("key", "MANUAL_PAPER")
    try:
        summary = PortfolioManager.reset_portfolio(
            new_initial_capital=float(new_cap) if new_cap is not None else None,
            new_currency=new_cur,
            strategy_key=key,
        )
    except (PortfolioError, ValueError) as exc:
        return jsonify({"status": "error", "message": str(exc)}), 400

    return jsonify({"status": "success", "message": "Virtual portfolio reset.", **summary})


@portfolio_bp.route("/api/export/trades", methods=["GET"])
def api_export_trades():
    trades = Trade.query.order_by(Trade.exit_date.desc()).all()
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "Trade Ref", "Symbol", "Strategy", "Source", "Entry Date", "Entry Price",
            "Exit Date", "Exit Price", "Quantity", "Total Investment", "Gross PnL",
            "Transaction Charges", "Net PnL", "Return %", "Remaining Balance", "Exit Reason",
        ]
    )
    for t in trades:
        td = t.to_dict()
        writer.writerow(
            [
                td["trade_ref"], td["symbol"], td["strategy_name"], td["source"],
                td["entry_date"], td["entry_price"], td["exit_date"], td["exit_price"],
                td["quantity"], td["total_investment"], td["gross_pnl"],
                td["transaction_charges"], td["net_pnl"], td["return_pct"],
                td["remaining_balance"], td["exit_reason"],
            ]
        )

    return Response(
        buf.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": 'attachment; filename="algotrade_paper_trades.csv"'},
    )
