"""End-to-end API and Flask page route tests for AlgoTrade Live."""

import io


def test_all_12_pages_render_200(client):
    pages = [
        "/",
        "/live",
        "/market",
        "/builder",
        "/backtest",
        "/replay",
        "/portfolio",
        "/history",
        "/analytics",
        "/results",
        "/integration",
        "/sessions",
        "/settings",
    ]
    for p in pages:
        resp = client.get(p)
        assert resp.status_code == 200, f"Page {p} failed with {resp.status_code}"


def test_health_groww_instruments_watchlist_and_strategies_apis(client):
    h = client.get("/api/health").get_json()
    assert h["status"] == "ok"
    assert h["mode"] == "PAPER_TRADING_ONLY"

    gw = client.post("/api/groww/test-connection").get_json()
    assert gw["state"] == "Authentication Required"

    inst = client.get("/api/instruments?q=reliance").get_json()
    assert any(i["symbol"] == "RELIANCE" for i in inst["instruments"])

    wl_add = client.post("/api/watchlist", json={"symbol": "MARUTI", "exchange": "NSE"})
    assert wl_add.status_code == 201

    strats = client.get("/api/strategies").get_json()["strategies"]
    assert len(strats) == 5

    upd = client.put("/api/strategies/EMA_Crossover", json={"parameters": {"fast_period": 8, "slow_period": 21}})
    assert upd.status_code == 200
    assert upd.get_json()["config"]["parameters"]["fast_period"] == 8


def test_offline_market_data_backtest_compare_and_export(client):
    mkt = client.get("/api/market-data?symbol=DEMO-RELIANCE&indicator=EMA_Crossover").get_json()
    assert mkt["status"] == "success"
    assert len(mkt["candles"]) >= 500

    bt_resp = client.post(
        "/api/backtest",
        json={
            "symbol": "DEMO-RELIANCE",
            "strategy": "EMA_Crossover",
            "parameters": {"fast_period": 9, "slow_period": 21},
            "initial_capital": 100000,
            "stop_loss_pct": 2.0,
            "take_profit_pct": 5.0,
            "save": True,
        },
    )
    assert bt_resp.status_code == 200
    bt = bt_resp.get_json()["backtest"]
    assert bt["id"] is not None
    assert bt["metrics"]["total_completed_trades"] > 0

    assert client.get(f"/api/backtest/{bt['id']}").status_code == 200
    exp = client.get(f"/api/export/backtest/{bt['id']}")
    assert exp.status_code == 200
    assert "text/csv" in exp.content_type

    cmp_resp = client.post(
        "/api/compare",
        json={
            "symbol": "DEMO-RELIANCE",
            "strategies": [
                "SMA_Crossover",
                "EMA_Crossover",
                "RSI_MeanReversion",
                "MACD_Crossover",
                "Bollinger_Bands",
            ],
        },
    )
    assert cmp_resp.status_code == 200
    assert len(cmp_resp.get_json()["comparisons"]) == 5


def test_replay_session_lifecycle_via_api(client):
    start = client.post(
        "/api/sessions/start",
        json={
            "symbol": "DEMO-RELIANCE",
            "exchange": "NSE",
            "timeframe": "1d",
            "execution_mode": "REPLAY",
            "simulation_mode": "POSITIONAL",
            "strategies": ["SMA_Crossover", "EMA_Crossover"],
            "initial_capital_per_strategy": 100000,
            "replay_speed": 100,
        },
    )
    assert start.status_code == 200
    sid = start.get_json()["session"]["id"]

    pause = client.post("/api/sessions/pause")
    assert pause.status_code == 200
    assert pause.get_json()["status"] == "PAUSED"

    step = client.post("/api/replay/control", json={"action": "step"})
    assert step.status_code == 200

    stop = client.post("/api/sessions/stop")
    assert stop.status_code == 200
    assert stop.get_json()["status"] == "STOPPED"

    exp = client.get(f"/api/export/session/{sid}")
    assert exp.status_code == 200


def test_paper_trading_and_settings_endpoints(client):
    buy = client.post("/api/trade/buy", json={"symbol": "DEMO-RELIANCE", "quantity": 5, "price": 1000})
    assert buy.status_code == 200
    sell = client.post("/api/trade/sell", json={"symbol": "DEMO-RELIANCE", "quantity": 5, "price": 1050})
    assert sell.status_code == 200

    trades = client.get("/api/trades").get_json()
    assert len(trades["trades"]) == 1
    assert client.get("/api/export/trades").status_code == 200

    upd = client.put("/api/settings", json={"stop_loss_pct": 3.0, "simulation_mode": "POSITIONAL"})
    assert upd.status_code == 200
    assert upd.get_json()["settings"]["stop_loss_pct"] == 3.0
    assert upd.get_json()["settings"]["simulation_mode"] == "POSITIONAL"


def test_csv_upload_endpoint(client):
    csv_text = "Date,Open,High,Low,Close,Volume\n2026-01-01,100,105,99,104,1000\n2026-01-02,104,108,103,107,1200\n"
    data = {"file": (io.BytesIO(csv_text.encode("utf-8")), "test_stock.csv")}
    resp = client.post("/api/market-data/upload", data=data, content_type="multipart/form-data")
    assert resp.status_code == 200
    assert resp.get_json()["meta"]["candles"] == 2
