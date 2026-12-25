# TradingView Webhook Setup Guide

## Important Distinction: Historical Data vs. TradingView Webhooks
- **Historical Market Data (`yfinance` / CSV)**: Used for exploring past candles and running multi-year strategy backtests inside AlgoTrade.
- **TradingView Webhooks (`/api/webhook/tradingview`)**: Used for receiving real-time BUY/SELL alert notifications pushed from TradingView Pine Script indicators over HTTP POST into AlgoTrade's virtual paper trading portfolio.

> **Subscription Note:** TradingView's official Webhook Notifications feature requires a **paid TradingView plan (Essential, Plus, or Premium)** and a publicly reachable **HTTPS** endpoint. Because AlgoTrade runs locally on `http://127.0.0.1:5000`, you can either use the **Local Webhook Simulator** (free, offline-friendly) or expose Flask temporarily via a secure HTTPS tunnel such as `ngrok`.

---

## Step 1: Open TradingView & Pine Editor
1. Sign in to [TradingView](https://www.tradingview.com/) and open **Supercharts**.
2. Select a chart symbol (e.g., `NSE:RELIANCE` or `NASDAQ:AAPL`) and choose your desired timeframe (e.g., `15m` or `1h`).
3. Click **Pine Editor** at the bottom panel.

## Step 2: Add the AlgoTrade Pine Script v6 Indicator
1. Open [tradingview/ema_strategy.pine](../tradingview/ema_strategy.pine) in this repository (or copy it directly from AlgoTrade's **TradingView Webhook** page at `/integration`).
2. Paste the entire script into TradingView's Pine Editor.
3. Click **Save** and then **Add to chart**.
4. Verify that the **Fast EMA (9)**, **Slow EMA (21)**, and **BUY/SELL** triangles appear on the chart.

## Step 3: Secure & Tunnel Your Local Flask Server (Optional for Live Alerts)
> **Security Warning:** Do not expose a local server publicly without configuring `WEBHOOK_SECRET` in your `.env` file first.

1. Copy `.env.example` to `.env` and set a strong secret:
   ```env
   WEBHOOK_SECRET=your-random-secret-here
   ```
2. Start AlgoTrade locally (`python app.py`).
3. Start an HTTPS tunnel (example using ngrok):
   ```powershell
   ngrok http 5000
   ```
4. Copy the generated `https://xxxx.ngrok-free.app` URL. Your webhook target URL is:
   `https://xxxx.ngrok-free.app/api/webhook/tradingview`

## Step 4: Create a TradingView Alert
1. Click the **Alert (clock)** icon in TradingView.
2. Under **Condition**, select **AlgoTrade EMA Crossover Webhook** and choose **Any alert() function call**.
3. Open the **Notifications** tab and check **Webhook URL**.
4. Paste `https://xxxx.ngrok-free.app/api/webhook/tradingview`.
5. Click **Create**. Because the Pine Script uses `barstate.isconfirmed` and `alert.freq_once_per_bar_close`, alerts fire strictly once per confirmed candle close with a unique `event_id` and dynamic JSON payload.

## Step 5: Offline Testing Without TradingView Paid Plan
Use the built-in simulator on `/integration` or run the CLI simulator:
```powershell
.venv\Scripts\python.exe scripts\webhook_simulator.py --demo
```

## Troubleshooting Common Errors
- **HTTP 400 Stale Alert Rejected**: Check that your system clock is accurate and `timestamp` is in ISO-8601 UTC/offset format within `STALE_ALERT_SECONDS` (default 300s).
- **HTTP 401 Unauthorized**: Ensure `X-Webhook-Secret` header or payload `"secret"` matches `WEBHOOK_SECRET` in `.env` (note: TradingView native webhooks cannot set custom HTTP headers, so include `"secret"` inside the Pine Script JSON if `WEBHOOK_SECRET` is set).
- **HTTP 409 Duplicate**: AlgoTrade automatically blocks repeated `event_id` deliveries to prevent double fills.
- **HTTP 422 Rejected (No open holding)**: A `SELL` alert arrived for a symbol not currently held in the paper portfolio.
