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

from src.config import AppConfig, ConfigError, SignalConfig, load_config
from src.data.twelvedata_client import TwelveDataClient, TwelveDataError
from src.notifier.telegram import TelegramNotifier, format_signal_message, format_status_message
from src.risk.manager import RiskManager
from src.signals.engine import compute_indicators, evaluate_signal
from src.state.dashboard_state import DashboardStateStore
from src.state.user_controls import UserControlsStore
from src.utils.logger import get_logger

logger = get_logger("main")

# How often (seconds) the main loop wakes up during its "sleep" window to
# check for a pending dashboard analyze request. Keeps on-demand requests
# responsive (a few seconds) without touching the scheduled poll cycle above.
CONTROLS_CHECK_INTERVAL_SECONDS = 1.0


def _min_candles_required(ind_cfg) -> int:
    """Minimum candle history needed for every indicator (especially EMA 200)
    to have warmed up, plus a buffer for market-structure swing detection.
    """
    longest_period = max(
        ind_cfg.ema_long_period,
        ind_cfg.ema_slow_period,
        ind_cfg.macd_slow_period,
        ind_cfg.bollinger_period,
        ind_cfg.atr_period,
        ind_cfg.adx_period,
        ind_cfg.supertrend_period,
        ind_cfg.stoch_rsi_period,
    )
    return longest_period + 20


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

        if len(candles) < _min_candles_required(cfg.indicators):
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


def service_analyze_request(
    request: dict,
    client: TwelveDataClient,
    notifier: TelegramNotifier,
    cfg,
    dashboard: DashboardStateStore,
    controls: UserControlsStore,
) -> None:
    """Handles a single on-demand "Analyze Next Candle" request from the
    dashboard: fetches the latest candle for the requested pair/timeframe,
    evaluates a signal using the requested confidence override, and reports
    the result back through the user controls store for the API server to
    return to the browser. Sends a Telegram alert on a real BUY/SELL result,
    reusing the same notifier and formatting as the scheduled cycle. This
    never touches run_cycle's own cooldown/risk bookkeeping — it's a manual,
    user-triggered check, not a scheduled alert.
    """
    request_id = request["id"]
    symbol = request["pair"]
    timeframe = request["timeframe"]
    confidence_min = float(request["confidenceMin"])

    override_signals = SignalConfig(
        min_confidence=confidence_min,
        require_pattern_confirmation=cfg.signals.require_pattern_confirmation,
        min_indicator_agreement=cfg.signals.min_indicator_agreement,
    )

    try:
        candles = client.get_candles(symbol, timeframe, cfg.candles_lookback)
    except TwelveDataError as exc:
        logger.error("Analyze request failed to fetch candles for %s: %s", symbol, exc)
        dashboard.record_twelvedata_error(str(exc))
        controls.write_result(
            request_id,
            {
                "status": "error",
                "symbol": symbol,
                "timeframe": timeframe,
                "price": None,
                "signal": None,
                "confidence": None,
                "reasons": [],
                "message": str(exc),
                "timestamp": datetime.now().astimezone().isoformat(),
            },
        )
        return

    dashboard.record_twelvedata_success()

    if len(candles) < _min_candles_required(cfg.indicators):
        controls.write_result(
            request_id,
            {
                "status": "error",
                "symbol": symbol,
                "timeframe": timeframe,
                "price": None,
                "signal": None,
                "confidence": None,
                "reasons": [],
                "message": "Not enough candle history yet for this pair/timeframe.",
                "timestamp": datetime.now().astimezone().isoformat(),
            },
        )
        return

    enriched = compute_indicators(candles, cfg.indicators)
    signal = evaluate_signal(symbol, enriched, cfg.indicators, override_signals)
    latest_price = float(enriched["close"].iloc[-1]) if len(enriched) else None

    # Surface the full return contract (entry/trend/risk/next candle) as
    # readable lines ahead of the raw confluence reasons, since the dashboard
    # only has a single free-text reasons list to render.
    display_reasons = [
        line for line in signal.summary_lines()
        if not line.startswith("Signal:") and not line.startswith("Confidence:")
    ] + signal.reasons

    dashboard.update_pair(
        symbol=symbol,
        timeframe=timeframe,
        price=latest_price,
        direction=signal.direction,
        confidence=signal.confidence,
        reasons=signal.reasons,
    )

    if signal.direction != "NONE":
        message = format_signal_message(symbol, timeframe, signal, None)
        if notifier.send_message(message):
            dashboard.record_telegram_success()
            dashboard.append_signal(
                symbol=symbol,
                timeframe=timeframe,
                direction=signal.direction,
                confidence=signal.confidence,
                reasons=signal.reasons,
            )
        else:
            dashboard.record_telegram_error(f"sendMessage failed for {symbol} (manual analyze)")

    controls.write_result(
        request_id,
        {
            "status": "ok",
            "symbol": symbol,
            "timeframe": timeframe,
            "price": latest_price,
            "signal": signal.direction,
            "confidence": signal.confidence,
            "reasons": display_reasons,
            "message": signal.message,
            "timestamp": datetime.now().astimezone().isoformat(),
        },
    )
    logger.info("Analyze request %s serviced: %s %s -> %s", request_id, symbol, timeframe, signal.direction)


def _wait_for_config() -> "AppConfig":
    """Retry config loading until all required secrets are present.

    This keeps the workflow process alive so that:
    - The dashboard can show a meaningful "offline / waiting for secrets" status.
    - The bot auto-starts the moment secrets are added without needing a manual restart.
    """
    dashboard = DashboardStateStore()
    attempt = 0
    while True:
        try:
            return load_config()
        except ConfigError as exc:
            attempt += 1
            msg = str(exc)
            logger.error("Configuration missing (attempt %d) — will retry in 30 s: %s", attempt, msg)
            # Push "offline" state so the dashboard shows a clear reason instead
            # of just a stale heartbeat.
            try:
                dashboard.record_twelvedata_error(f"Bot offline — {msg}")
                dashboard.record_telegram_error(f"Bot offline — {msg}")
            except Exception:  # noqa: BLE001
                pass
            time.sleep(30)


def main() -> None:
    cfg = _wait_for_config()

    client = TwelveDataClient(cfg.twelvedata_api_key)
    notifier = TelegramNotifier(cfg.telegram_bot_token, cfg.telegram_chat_id)
    risk_manager = RiskManager(cfg.risk)
    dashboard = DashboardStateStore()
    dashboard.set_bot_config(cfg.symbols, cfg.timeframe, cfg.poll_interval_seconds)

    controls = UserControlsStore()
    controls.write_defaults(cfg.symbols[0], cfg.timeframe, cfg.signals.min_confidence)
    last_serviced_request_id: str | None = None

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

        # Sleep in short increments instead of one long call so a pending
        # dashboard "Analyze Next Candle" request gets serviced within a
        # couple seconds instead of waiting for the next scheduled cycle.
        slept = 0.0
        while slept < sleep_for:
            request = controls.pending_request()
            if request and request.get("id") != last_serviced_request_id:
                last_serviced_request_id = request["id"]
                try:
                    service_analyze_request(request, client, notifier, cfg, dashboard, controls)
                except Exception:  # noqa: BLE001 - never let a manual request crash the bot
                    logger.exception("Unhandled error servicing analyze request %s", request.get("id"))

            step = min(CONTROLS_CHECK_INTERVAL_SECONDS, sleep_for - slept)
            time.sleep(step)
            slept += step


if __name__ == "__main__":
    main()
