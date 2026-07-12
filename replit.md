# Quotex AI Trading Signal Bot

A Python bot that analyzes forex/crypto markets via TwelveData and sends BUY/SELL trading signal alerts to Telegram, for use alongside manual Quotex trading. It now also has a web control panel (Trading Bot Dashboard) for watching it live and adjusting its pair/timeframe/confidence without touching Telegram.

## Run & Operate

- `Trading Signal Bot` workflow — runs `cd trading-bot && python main.py`
- Required secrets: `TWELVEDATA_API_KEY`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` (not yet set — the bot workflow will fail to start until they are)
- Config (non-secret): `trading-bot/config/config.yaml` — symbols, timeframe, indicator periods, risk %, confidence threshold
- `artifacts/api-server` (Express) and `artifacts/dashboard` (React/Vite) form the web control panel — they read/write JSON files under `trading-bot/data/` to talk to the Python bot (see "Dashboard architecture" below).

## Stack

- Python 3.11, pandas/numpy for indicator math, `requests` for TwelveData + Telegram HTTP calls (no heavy SDKs)
- Indicators implemented by hand: RSI (Wilder smoothing), EMA, MACD, Bollinger Bands
- Rule-based candlestick pattern detection (engulfing, hammer, shooting star, doji, morning/evening star)

## Where things live

- `trading-bot/main.py` — polling loop entry point
- `trading-bot/src/config.py` — loads `config/config.yaml` + required env secrets
- `trading-bot/src/data/twelvedata_client.py` — TwelveData REST client
- `trading-bot/src/indicators/` — RSI/EMA/MACD/Bollinger
- `trading-bot/src/patterns/candlestick.py` — pattern detectors
- `trading-bot/src/signals/engine.py` — combines indicators + patterns into a BUY/SELL/NONE signal with confidence
- `trading-bot/src/risk/manager.py` — position sizing, SL/TP suggestion, daily loss circuit breaker (state in `trading-bot/state.json`)
- `trading-bot/src/notifier/telegram.py` — Telegram Bot API sender + `/status /win /loss /resetday` command polling

## Architecture decisions

- Signal-only bot: never places trades or touches Quotex/broker accounts — only reads market data and sends Telegram alerts, by design (risk containment).
- Indicators are hand-implemented with pandas rather than TA-Lib, to avoid native build dependencies in this environment.
- API keys/tokens live only in environment secrets, never in `config.yaml`, which holds only non-secret trading parameters.

## Product

- Watches configured symbols/timeframe, computes RSI/EMA/MACD/Bollinger + candlestick patterns each poll cycle, and sends a formatted Telegram alert (direction, confidence, reasoning, suggested stake/SL/TP) when a signal clears the confidence threshold.
- Telegram commands: `/status`, `/win`, `/loss`, `/resetday` for tracking daily P&L and the loss circuit breaker.
- Web dashboard (`artifacts/dashboard`, served at `/`): pair/timeframe dropdowns, a 70-95% confidence slider, and "Analyze Next Candle" / "Refresh" / "Reset" buttons. Selections persist server-side and survive reloads. Shows bot online/offline state, TwelveData/Telegram connection health, live per-pair signals, recent signal history, and today's win/loss stats. Fully usable on mobile.

## Dashboard architecture

- `artifacts/api-server/src/routes/dashboard.ts` implements `/dashboard/status`, `/dashboard/controls` (GET/PUT), `/dashboard/analyze`, `/dashboard/reset`. It never calls the Python process over HTTP — it reads/writes the same JSON files the bot writes, under `trading-bot/data/` and `trading-bot/state.json`.
- `trading-bot/src/state/user_controls.py` is the Python-side counterpart: publishes `trading-bot/data/bot_defaults.json` once at startup (from `config.yaml`) and `trading-bot/data/user_controls.json` (current pair/timeframe/confidence + pending analyze request/result handoff).
- "Analyze Next Candle" is a request/response handshake through `user_controls.json`: the API server writes a `pendingRequest` with a UUID, then polls the file for a `lastResult` matching that ID (up to ~15s) before returning `timeout`. `main.py`'s scheduled poll loop sleeps in ~1s increments instead of one long sleep so it can notice and service a pending request within a couple seconds, without changing its own scheduled `run_cycle`/`handle_commands` logic.
- Reset restores controls to the bot's `config.yaml`-derived defaults (`bot_defaults.json`), not a hardcoded fallback.
- File writes on both sides are atomic (temp file + rename) since the API server and bot process read/write concurrently; a naive `writeFile`/`json.dump` here corrupted reads under rapid writes (e.g. dragging the confidence slider fires many quick PUTs).

## User preferences

_Populate as you build — explicit user instructions worth remembering across sessions._

## Gotchas

- The `Trading Signal Bot` Python workflow still needs `TWELVEDATA_API_KEY`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` secrets before it will run — the dashboard works and shows "offline" gracefully until then.
- Cross-process JSON files under `trading-bot/data/` must always be written atomically (temp file + rename/replace) on both the Node and Python sides — plain writes race under concurrent read/write and can be read as truncated/invalid JSON.

## Pointers

- See the `pnpm-workspace` skill for workspace structure, TypeScript setup, and package details
