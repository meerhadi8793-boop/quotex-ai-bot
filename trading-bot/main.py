"""Entry point: polls TwelveData for each configured symbol, evaluates
indicator + candlestick signals, applies risk management, and sends
mobile-friendly Telegram alerts.

Run with:  python main.py   (from inside trading-bot/)
"""
from __future__ import annotations

import sys
import time
from datetime import datetime
from pathlib import Path

# Allow `import src.xxx` when run as `python main.py` from this directory.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from src.config import ConfigError, load_config
from src.data.twelvedata_client import TwelveDataClient, TwelveDataError
from src.notifier.telegram import TelegramNotifier, format_signal_message, format_status_message
from src.risk.manager import RiskManager
from src.signals.engine import compute_indicators, evaluate_signal
from src.state.dashboard_state import DashboardStateStore
from src.utils.logger import get_logger

logger = get_logger("main")


def handle_commands(notifier: TelegramNotifier, risk_manager: RiskManager, cfg, dashboard: DashboardStateStore) -> None:
    try:
        commands = notifier.poll_commands()
    except Exception as exc:  # noqa: BLE001 - defensive; poll_commands already catches requests errors
        dashboard.record_telegram_error(str(exc))
        return
    else:
        dashboard.record_telegram_success()

    for command in commands:
        if command == "/status":
            notifier.send_message(format_status_message(risk_manager.daily_status(), cfg))
        elif command == "/win":
            risk_manager.record_win(risk_manager._cfg.account_balance * risk_manager._cfg.max_risk_per_trade_pct / 100)
            notifier.send_message("Logged a *win* for today. Send /status to see the updated tally.")
        elif command == "/loss":
            risk_manager.record_loss(risk_manager._cfg.account_balance * risk_manager._cfg.max_risk_per_trade_pct / 100)
            notifier.send_message("Logged a *loss* for today. Send /status to see the updated tally.")
        elif command == "/resetday":
            risk_manager.reset_day()
            notifier.send_message("Daily win/loss counters reset.")


def run_cycle(
    client: TwelveDataClient,
    notifier: TelegramNotifier,
    risk_manager: RiskManager,
    cfg,
    dashboard: DashboardStateStore,
) -> None:
    if risk_manager.daily_loss_limit_hit():
        logger.warning("Daily loss limit reached — skipping signal generation until tomorrow.")
        return

    for symbol in cfg.symbols:
        try:
            candles = client.get_candles(symbol, cfg.timeframe, cfg.candles_lookback)
        except TwelveDataError as exc:
            logger.error("Failed to fetch candles for %s: %s", symbol, exc)
            dashboard.record_twelvedata_error(str(exc))
            continue

        dashboard.record_twelvedata_success()

        if len(candles) < max(cfg.indicators.bollinger_period, cfg.indicators.macd_slow_period) + 5:
            logger.info("Not enough candles yet for %s (%d rows) — skipping.", symbol, len(candles))
            continue

        enriched = compute_indicators(candles, cfg.indicators)
        signal = evaluate_signal(symbol, enriched, cfg.indicators, cfg.signals)

        latest_price = float(enriched["close"].iloc[-1]) if len(enriched) else None
        dashboard.update_pair(
            symbol=symbol,
            timeframe=cfg.timeframe,
            price=latest_price,
            direction=signal.direction,
            confidence=signal.confidence,
            reasons=signal.reasons,
        )

        if signal.direction == "NONE":
            logger.info("%s: no signal (%s)", symbol, "; ".join(signal.reasons) or "n/a")
            continue

        if risk_manager.cooldown_active(symbol):
            logger.info("%s: signal found but cooldown active — suppressing duplicate alert.", symbol)
            continue

        trade_plan = risk_manager.build_trade_plan(signal)
        message = format_signal_message(symbol, cfg.timeframe, signal, trade_plan)
        if notifier.send_message(message):
            risk_manager.mark_alert_sent(symbol)
            dashboard.record_telegram_success()
            dashboard.append_signal(
                symbol=symbol,
                timeframe=cfg.timeframe,
                direction=signal.direction,
                confidence=signal.confidence,
                reasons=signal.reasons,
            )
            logger.info("%s: sent %s signal (confidence %.0f%%)", symbol, signal.direction, signal.confidence)
        else:
            dashboard.record_telegram_error(f"sendMessage failed for {symbol}")
            logger.error("%s: signal generated but Telegram send failed.", symbol)


def main() -> None:
    try:
        cfg = load_config()
    except ConfigError as exc:
        logger.error("Configuration error: %s", exc)
        sys.exit(1)

    client = TwelveDataClient(cfg.twelvedata_api_key)
    notifier = TelegramNotifier(cfg.telegram_bot_token, cfg.telegram_chat_id)
    risk_manager = RiskManager(cfg.risk)
    dashboard = DashboardStateStore()
    dashboard.set_bot_config(cfg.symbols, cfg.timeframe, cfg.poll_interval_seconds)

    logger.info(
        "Starting trading signal bot | symbols=%s | timeframe=%s | poll=%ss",
        cfg.symbols,
        cfg.timeframe,
        cfg.poll_interval_seconds,
    )
    if notifier.send_message(
        "\U0001F916 *Trading signal bot started.*\n"
        f"Watching: {', '.join(cfg.symbols)} ({cfg.timeframe})\n"
        "Send /status anytime for a quick summary."
    ):
        dashboard.record_telegram_success()
    else:
        dashboard.record_telegram_error("Startup message failed to send")

    last_summary_date: str | None = None

    while True:
        cycle_start = time.monotonic()
        try:
            handle_commands(notifier, risk_manager, cfg, dashboard)
            run_cycle(client, notifier, risk_manager, cfg, dashboard)
            dashboard.heartbeat()

            today = datetime.now().date().isoformat()
            if datetime.now().hour >= cfg.daily_summary_hour and last_summary_date != today:
                notifier.send_message(format_status_message(risk_manager.daily_status(), cfg))
                last_summary_date = today
        except Exception:  # noqa: BLE001 - top-level loop must never crash the bot
            logger.exception("Unhandled error during polling cycle — will retry next cycle.")

        elapsed = time.monotonic() - cycle_start
        sleep_for = max(1.0, cfg.poll_interval_seconds - elapsed)
        time.sleep(sleep_for)


if __name__ == "__main__":
    main()
