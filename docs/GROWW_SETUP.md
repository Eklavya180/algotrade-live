# Groww Official Trade API Setup Guide (Market Data Only)

> **Safety Notice:** AlgoTrade Live uses the official `growwapi` Python SDK **strictly for read-only market data** (instrument master lookup, live quotes, historical candles, and `GrowwFeed` streaming). It **never** places real orders, modifies orders, or reads your actual brokerage holdings or margin balance.

---

## 1. Credential Options in `.env`
Copy `.env.example` to `.env` in `d:\TRADING ALGO\.env` and fill in your credentials privately (never commit `.env` or paste credentials into chat):

### Option A: Existing Daily Access Token
```env
GROWW_ACCESS_TOKEN=your_groww_access_token_here
```

### Option B: API Key & Secret (`GrowwAPI.get_access_token`)
```env
GROWW_API_KEY=your_groww_api_key_here
GROWW_API_SECRET=your_groww_api_secret_here
```
Note: Groww Trade API tokens expire daily according to Groww's session policy and require daily approval/generation in your Groww Developer dashboard.

---

## 2. Testing Your Connection Safely
Run the standalone diagnostic script (performs a read-only `get_quote` check on `NSE:RELIANCE`):
```powershell
.venv\Scripts\python.exe scripts\test_groww_connection.py
```
Or click **Test Groww Connection** on the Dashboard (`/`) or Settings (`/settings`) page.

### Possible Connection States
| State | Meaning |
| :--- | :--- |
| `Connected` | Authenticated and NSE/BSE regular market session (09:15–15:30 IST) is open. |
| `Market Closed` | Authenticated successfully, but NSE/BSE is currently outside trading hours or on a weekend/holiday. |
| `Authentication Required` | No credentials configured in `.env`. Use **Market Replay Mode** (`DEMO-RELIANCE` or historical candles). |
| `Token Expired` | Your Groww token was rejected (`401` / unauthorized). Generate a fresh token and update `.env`. |
| `Stale Data` | `GrowwFeed` is running but no ticks arrived within `STALE_FEED_SECONDS`. |
| `Reconnecting` | `GrowwFeed` disconnected and is retrying with exponential backoff (`2s`–`60s`). |
| `API Error` | Network or Groww API error occurred. |

---

## 3. Syncing NSE/BSE Exchange Tokens
Click **Sync Groww Master** on **Market Watch** (`/market`) to populate `exchange_token` and `groww_symbol` values from Groww's official instrument master (`get_all_instruments()`) into SQLite (`instruments` table). Exchange tokens are never hardcoded.

---

## 4. Using AlgoTrade Live When the Market is Closed
When NSE/BSE is closed (evenings/weekends) or when Groww credentials are absent, switch to **Market Replay** (`/replay`) and select `DEMO-RELIANCE` (600 candles) or historical NSE candles at `1x`–`100x` speed.
