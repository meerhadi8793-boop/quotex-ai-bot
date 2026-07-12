# Quotex AI Trading Signal Bot

A Python bot that watches the market via the TwelveData API, runs technical
analysis (RSI, EMA, MACD, Bollinger Bands, candlestick patterns), and sends
BUY/SELL trading signals straight to your phone through Telegram — built for
Quotex-style binary/forex options trading.

This bot does **not** place trades automatically. It is a signal/alert
generator: you receive a Telegram message with the signal, confidence, and
suggested risk parameters, and you decide whether to act on it in Quotex.

## How it works

1. Every polling cycle, the bot pulls fresh candles for each configured
   symbol/timeframe from TwelveData.
2. It computes RSI, EMA (fast/slow), MACD, and Bollinger Bands, and scans the
   last few candles for classic candlestick patterns (engulfing, hammer,
   shooting star, doji, morning/evening star).
3. The signal engine scores all of this into a single BUY / SELL / NO SIGNAL
   call with a confidence score.
4. The risk manager attaches a suggested stake (based on your configured
   account risk %), stop-loss/target distance, and a daily-loss circuit
   breaker.
5. If a signal passes the confidence threshold and risk checks, a formatted
   alert is sent to your Telegram chat — readable at a glance on a phone.

## Project structure

```
trading-bot/
├── config/
│   └── config.yaml        # symbols, timeframes, indicator + risk settings (no secrets)
├── .env.example            # template for API keys / tokens (copy to .env)
├── requirements.txt
├── main.py                 # entry point — runs the polling loop
└── src/
    ├── config.py            # loads & validates config.yaml + environment secrets
    ├── data/
    │   └── twelvedata_client.py   # TwelveData REST client + candle parsing
    ├── indicators/
    │   ├── rsi.py
    │   ├── ema.py
    │   ├── macd.py
    │   └── bollinger.py
    ├── patterns/
    │   └── candlestick.py   # candlestick pattern detection
    ├── signals/
    │   └── engine.py        # combines indicators + patterns into a signal
    ├── risk/
    │   └── manager.py        # position sizing, SL/TP, daily loss limit
    ├── notifier/
    │   └── telegram.py       # Telegram Bot API sender, mobile-friendly formatting
    └── utils/
        └── logger.py

logs/                        # rotating log files (created at runtime)
```

## Setup

1. **Get your API keys**
   - TwelveData API key: https://twelvedata.com/ (free tier works for a
     handful of symbols on 1–5 min polling)
   - Telegram bot token: message [@BotFather](https://t.me/BotFather) on
     Telegram, run `/newbot`, and copy the token it gives you.
   - Telegram chat ID: message your new bot once, then visit
     `https://api.telegram.org/bot<YOUR_TOKEN>/getUpdates` and copy the
     `chat.id` field. (Or message [@userinfobot](https://t.me/userinfobot).)

2. **Provide the keys as environment secrets** — `TWELVEDATA_API_KEY`,
   `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`. On Replit these are stored as
   Secrets, never committed to the repo. If running elsewhere, copy
   `.env.example` to `.env` and fill in the values.

3. **Adjust `config/config.yaml`** — symbols, timeframe, indicator periods,
   risk % per trade, confidence threshold, polling interval.

4. **Run it**

   ```bash
   cd trading-bot
   pip install -r requirements.txt
   python main.py
   ```

   On Replit, this is wired up as the `Trading Signal Bot` workflow — start
   it from the workflow tools once your secrets are set.

## Risk management notes

- This bot never trades for you and never touches your Quotex account or
  funds — it only reads market data and sends messages.
- The "suggested stake" in each alert is a percentage of the `account_balance`
  you set in `config.yaml`, capped by `max_risk_per_trade_pct`. Update your
  balance in the config as it changes.
- A `max_daily_loss_pct` circuit breaker stops new signals for the rest of
  the day once you've logged enough losing trades to hit it (tracked via
  `/loss` and `/win` — see below).
- Binary/options trading (Quotex) carries substantial risk of loss. This bot
  is a decision-support tool, not financial advice.

## Telegram commands

Send these to your bot chat to interact with it:

- `/status` — current bot status, open config summary, today's win/loss tally
- `/win` — log a winning trade (adjusts running P&L for the daily loss guard)
- `/loss` — log a losing trade (adjusts running P&L; may trip the circuit breaker)
- `/resetday` — manually reset the daily P&L counters
