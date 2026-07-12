# Quotex AI Trading Signal Bot

A Python bot that analyzes forex/crypto markets via TwelveData and sends BUY/SELL trading signal alerts to Telegram, for use alongside manual Quotex trading.

## Run & Operate

- `Trading Signal Bot` workflow — runs `cd trading-bot && python main.py`
- Required secrets: `TWELVEDATA_API_KEY`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`
- Config (non-secret): `trading-bot/config/config.yaml` — symbols, timeframe, indicator periods, risk %, confidence threshold
- The pnpm workspace (`artifacts/`, `lib/`) is unrelated scaffolding not used by this bot.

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

## User preferences

_Populate as you build — explicit user instructions worth remembering across sessions._

## Gotchas

- This is a plain Python workflow, not an "artifact" (no web preview) — start/stop it via the `Trading Signal Bot` workflow, not the artifacts system.

## Pointers

- See the `pnpm-workspace` skill for workspace structure, TypeScript setup, and package details
