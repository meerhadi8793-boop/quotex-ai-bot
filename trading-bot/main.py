"""Entry point: polls TwelveData for each configured symbol, evaluates
indicator + candlestick signals, applies risk management, and sends
mobile-friendly Telegram alerts.

Scheduling model
----------------
Rather than sleeping a fixed N seconds between polls, the bot aligns itself to
candle boundaries (UTC wall-clock).  Two passes run each candle cycle:

1. **Pre-close pass** (last PRE_CLOSE_LEAD_SECONDS before bar close):
   Fetches the live price for all symbols in ONE batch API call (N credits,
   one per symbol).  It splices the live price into the cached historical
   candles as a synthetic "current candle" row, and re-runs the full signal
   engine.  This produces a next-candle prediction updated twice per bar
   (MAX_PRECLOSE_PASSES) while the bar is still open.  No Telegram alert is
   sent — this is dashboard-display only.

2. **Standard pass** (POST_CLOSE_SETTLE_SECONDS after bar close):
   Fetches fresh closed candles, runs the full signal engine, sends Telegram
   alerts, updates the candle cache for the next pre-close pass.

Rate-limit budget (TwelveData free tier: 8 credits/minute)
-----------------------------------------------------------
Each API call costs 1 credit per symbol:
  • Standard cycle: N_symbols × time_series calls = N_symbols credits/5 min
  • Pre-close:      MAX_PRECLOSE_PASSES × N_symbols credits in the last 15 s

With 3 symbols and MAX_PRECLOSE_PASSES=2: 6 pre-close credits per minute
(the standard cycle runs ~5 minutes prior so it doesn't count in the rolling
window).  This leaves 2 credits headroom for Analyze button clicks.

On-demand "Analyze" requests from the dashboard are serviced during every
sleep step so they are never delayed by more than ~1 second.

Run with:  python main.py   (from inside trading-bot/)
"""
from __future__ import annotations

import sys
import time
from datetime import datetime
from pathlib import Path

# Allow `import src.xxx` when run as `python main.py` from this directory.
sys.path.insert(0, str(Path(__file__).resolve().parent))

import pandas as pd

from src.config import AppConfig, ConfigError, SignalConfig, load_config
from src.data.candle_clock import interval_seconds, seconds_until_close
from src.data.twelvedata_client import TwelveDataClient, TwelveDataError, TwelveDataRateLimitError
from src.notifier.telegram import TelegramNotifier, format_signal_message, format_status_message
from src.risk.manager import RiskManager
from src.signals.engine import compute_indicators, evaluate_signal
from src.state.dashboard_state import DashboardStateStore
from src.state.user_controls import UserControlsStore
from src.utils.logger import get_logger

logger = get_logger("main")

# ---------------------------------------------------------------------------
# Timing constants
# ---------------------------------------------------------------------------

# Start the pre-close prediction this many seconds before bar close.
PRE_CLOSE_LEAD_SECONDS: int = 15

# Target gap between pre-close passes.
PRE_CLOSE_REFRESH_SECONDS: float = 6.0

# Hard cap on batch-price API calls per candle bar.
#
# Each call costs 1 credit PER SYMBOL in the batch.  With the free-tier cap
# of 8 credits/minute and 3 symbols, 2 passes = 6 credits — leaving 2
# credits headroom for on-demand Analyze clicks.  Increase MAX_PRECLOSE_PASSES
# only if you upgrade to a paid TwelveData plan with higher credit limits.
MAX_PRECLOSE_PASSES: int = 2

# After the bar close timestamp, wait this long for TwelveData to publish the
# new closed candle before running the standard cycle.
POST_CLOSE_SETTLE_SECONDS: float = 3.0

# How often to check for pending on-demand analyze requests while sleeping.
REQUEST_CHECK_INTERVAL: float = 1.0

# How often to poll Telegram for /status /win /loss /resetday commands (seconds).
COMMANDS_CHECK_INTERVAL: float = 60.0


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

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


def _sleep_checking_requests(
    seconds: float,
    controls: UserControlsStore,
    client: TwelveDataClient,
    notifier: TelegramNotifier,
    cfg,
    dashboard: DashboardStateStore,
    last_id_ref: list[str | None],
) -> None:
    """Sleep for `seconds` in REQUEST_CHECK_INTERVAL increments.

    Services any pending dashboard "Analyze" request immediately so the user
    never waits more than ~1 second regardless of where we are in the cycle.
    """
    remaining = max(0.0, seconds)
    while remaining > 0.0:
        step = min(REQUEST_CHECK_INTERVAL, remaining)
        time.sleep(step)
        remaining -= step

        request = controls.pending_request()
        if request and request.get("id") != last_id_ref[0]:
            last_id_ref[0] = request["id"]
            try:
                service_analyze_request(request, client, notifier, cfg, dashboard, controls)
            except Exception:  # noqa: BLE001
                logger.exception("Unhandled error servicing analyze request %s", request.get("id"))


# ---------------------------------------------------------------------------
# Telegram command handling
# ---------------------------------------------------------------------------

def handle_commands(
    notifier: TelegramNotifier,
    risk_manager: RiskManager,
    cfg,
    dashboard: DashboardStateStore,
) -> None:
    try:
        commands = notifier.poll_commands()
    except Exception as exc:  # noqa: BLE001
        dashboard.record_telegram_error(str(exc))
        return
    else:
        dashboard.record_telegram_success()

    for command in commands:
        if command == "/status":
            notifier.send_message(format_status_message(risk_manager.daily_status(), cfg))
        elif command == "/win":
            risk_manager.record_win(
                risk_manager._cfg.account_balance * risk_manager._cfg.max_risk_per_trade_pct / 100
            )
            notifier.send_message("Logged a *win* for today. Send /status to see the updated tally.")
        elif command == "/loss":
            risk_manager.record_loss(
                risk_manager._cfg.account_balance * risk_manager._cfg.max_risk_per_trade_pct / 100
            )
            notifier.send_message("Logged a *loss* for today. Send /status to see the updated tally.")
        elif command == "/resetday":
            risk_manager.reset_day()
            notifier.send_message("Daily win/loss counters reset.")


# ---------------------------------------------------------------------------
# Standard candle cycle (runs once per bar, on close)
# ---------------------------------------------------------------------------

def run_cycle(
    client: TwelveDataClient,
    notifier: TelegramNotifier,
    risk_manager: RiskManager,
    cfg,
    dashboard: DashboardStateStore,
) -> dict[str, pd.DataFrame]:
    """Fetch fresh closed candles, evaluate signals, send Telegram alerts.

    Returns the raw OHLCV DataFrame for each successfully fetched symbol so
    the caller can cache it for the next pre-close pass.
    """
    fresh_cache: dict[str, pd.DataFrame] = {}

    if risk_manager.daily_loss_limit_hit():
        logger.warning("Daily loss limit reached — skipping signal generation until tomorrow.")
        return fresh_cache

    for symbol in cfg.symbols:
        try:
            candles = client.get_candles(symbol, cfg.timeframe, cfg.candles_lookback)
        except TwelveDataRateLimitError as exc:
            logger.error("Rate limit hit fetching candles for %s: %s", symbol, exc)
            dashboard.record_twelvedata_error(str(exc))
            # Don't continue — if we're rate-limited on the first symbol, all
            # subsequent fetches in this cycle will also fail.  Break early.
            break
        except TwelveDataError as exc:
            logger.error("Failed to fetch candles for %s: %s", symbol, exc)
            dashboard.record_twelvedata_error(str(exc))
            continue

        dashboard.record_twelvedata_success()
        fresh_cache[symbol] = candles  # store before any mutation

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

    return fresh_cache


# ---------------------------------------------------------------------------
# Pre-close prediction pass
# ---------------------------------------------------------------------------

def run_preclose_cycle(
    client: TwelveDataClient,
    cfg,
    dashboard: DashboardStateStore,
    candle_cache: dict[str, pd.DataFrame],
    seconds_remaining: float,
) -> bool:
    """High-frequency pre-close prediction pass.

    Fetches live prices for all symbols in ONE batch API call (N credits,
    one per symbol in the batch).  Appends a synthetic "current candle" row
    to each cached closed-candle dataset, re-runs the full signal engine, and
    updates the dashboard.

    The synthetic row uses the live price as the candle's current close, and
    derives open/high/low from the previous close so all indicators (RSI, MACD,
    SuperTrend, etc.) reflect where this candle *would* close right now.

    No Telegram alerts are sent.  Cooldown and daily-loss gates are bypassed
    so the prediction always shows regardless of alert suppression state.

    Returns True if a rate-limit error was encountered (caller should stop
    further pre-close passes for this bar), False otherwise.
    """
    symbols_with_cache = [s for s in cfg.symbols if s in candle_cache]
    if not symbols_with_cache:
        return False

    try:
        live_prices = client.get_batch_prices(symbols_with_cache)
    except TwelveDataRateLimitError as exc:
        logger.warning(
            "Pre-close rate limit hit (429) — stopping pre-close passes for this bar: %s", exc
        )
        return True  # signal caller to stop further passes this bar
    except TwelveDataError as exc:
        logger.warning("Pre-close batch price fetch failed: %s", exc)
        return False  # non-rate-limit error; caller may retry next pass

    candle_secs = interval_seconds(cfg.timeframe)

    for symbol in symbols_with_cache:
        live_price = live_prices.get(symbol)
        if live_price is None:
            logger.debug("Pre-close: no live price returned for %s", symbol)
            continue

        cached = candle_cache[symbol]
        if len(cached) < _min_candles_required(cfg.indicators):
            continue

        # ------------------------------------------------------------------
        # Build a synthetic "current candle" row.
        #
        # The cached DataFrame ends at the LAST CLOSED candle.  The current
        # bar is still open; we approximate it with the live price.
        #
        #   open  = previous close  (best estimate without tick-level data)
        #   high  = max(prev_close, live_price)
        #   low   = min(prev_close, live_price)
        #   close = live_price
        # ------------------------------------------------------------------
        prev_close = float(cached["close"].iloc[-1])
        synthetic_idx = cached.index[-1] + pd.Timedelta(seconds=candle_secs)
        synthetic_row = pd.DataFrame(
            {
                "open":   [prev_close],
                "high":   [max(prev_close, live_price)],
                "low":    [min(prev_close, live_price)],
                "close":  [live_price],
                "volume": [float("nan")],  # no reliable intra-bar volume
            },
            index=[synthetic_idx],
        )
        live_df = pd.concat([cached, synthetic_row])

        try:
            enriched = compute_indicators(live_df, cfg.indicators)
            signal = evaluate_signal(symbol, enriched, cfg.indicators, cfg.signals)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Pre-close engine error for %s: %s", symbol, exc)
            continue

        # Tag the reasons list so the dashboard shows this is a live prediction
        tag = f"⚡ Pre-close ({seconds_remaining:.0f}s to bar close)"
        pre_close_reasons = [tag] + signal.reasons

        dashboard.update_pair(
            symbol=symbol,
            timeframe=cfg.timeframe,
            price=live_price,
            direction=signal.direction,
            confidence=signal.confidence,
            reasons=pre_close_reasons,
        )
        logger.info(
            "%s pre-close (%ds left): %s %.1f%%",
            symbol, int(seconds_remaining), signal.direction, signal.confidence,
        )

    return False  # success — caller may run another pass if within budget


# ---------------------------------------------------------------------------
# On-demand analyze request (from the dashboard "Analyze" button)
# ---------------------------------------------------------------------------

def service_analyze_request(
    request: dict,
    client: TwelveDataClient,
    notifier: TelegramNotifier,
    cfg,
    dashboard: DashboardStateStore,
    controls: UserControlsStore,
) -> None:
    """Handle a single on-demand "Analyze Next Candle" request from the dashboard.

    Fetches the latest candle for the requested pair/timeframe, evaluates a
    signal using the requested confidence override, and writes the result back
    through the user controls store for the API server to return to the browser.
    Sends a Telegram alert on a real BUY/SELL result.

    This never touches run_cycle's cooldown/risk bookkeeping — it is a manual,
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
    except TwelveDataRateLimitError as exc:
        logger.warning("Analyze request rate-limited for %s: %s", symbol, exc)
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
                "message": "TwelveData rate limit hit. Please wait a moment and try again.",
                "timestamp": datetime.now().astimezone().isoformat(),
            },
        )
        return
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

    # Compute indicators and evaluate signal. Wrap in try/except so any
    # unexpected pandas/numpy error produces a proper error result rather than
    # silently leaving the request pending (which causes a browser timeout).
    try:
        enriched = compute_indicators(candles, cfg.indicators)
        signal = evaluate_signal(symbol, enriched, cfg.indicators, override_signals)
        latest_price = float(enriched["close"].iloc[-1]) if len(enriched) else None
    except Exception as exc:  # noqa: BLE001
        logger.exception("Signal computation error for %s (analyze request %s)", symbol, request_id)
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
                "message": f"Internal error during signal computation: {exc}",
                "timestamp": datetime.now().astimezone().isoformat(),
            },
        )
        return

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


# ---------------------------------------------------------------------------
# Config loading with retry
# ---------------------------------------------------------------------------

def _wait_for_config() -> "AppConfig":
    """Retry config loading until all required secrets are present.

    Keeps the workflow process alive so the dashboard shows a meaningful
    "waiting for secrets" status and the bot auto-starts the moment secrets
    are added without needing a manual restart.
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
            try:
                dashboard.record_twelvedata_error(f"Bot offline — {msg}")
                dashboard.record_telegram_error(f"Bot offline — {msg}")
            except Exception:  # noqa: BLE001
                pass
            time.sleep(30)


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

def main() -> None:
    cfg = _wait_for_config()

    client = TwelveDataClient(cfg.twelvedata_api_key)
    notifier = TelegramNotifier(cfg.telegram_bot_token, cfg.telegram_chat_id)
    risk_manager = RiskManager(cfg.risk)
    dashboard = DashboardStateStore()
    dashboard.set_bot_config(cfg.symbols, cfg.timeframe, cfg.poll_interval_seconds)

    controls = UserControlsStore()
    controls.write_defaults(cfg.symbols[0], cfg.timeframe, cfg.signals.min_confidence)

    n_symbols = len(cfg.symbols)
    credits_per_preclose = n_symbols  # TwelveData charges 1 credit per symbol per batch call
    logger.info(
        "Starting trading signal bot | symbols=%s | timeframe=%s | "
        "pre-close window=%ds | refresh=%ds | max_passes=%d | "
        "pre-close budget=%d credits/bar (free-tier cap: 8 credits/min)",
        cfg.symbols,
        cfg.timeframe,
        PRE_CLOSE_LEAD_SECONDS,
        int(PRE_CLOSE_REFRESH_SECONDS),
        MAX_PRECLOSE_PASSES,
        MAX_PRECLOSE_PASSES * credits_per_preclose,
    )

    if notifier.send_message(
        "\U0001F916 *Trading signal bot started.*\n"
        f"Watching: {', '.join(cfg.symbols)} ({cfg.timeframe})\n"
        f"Pre-close prediction: last {PRE_CLOSE_LEAD_SECONDS}s of each bar "
        f"({MAX_PRECLOSE_PASSES} passes × {n_symbols} symbols = "
        f"{MAX_PRECLOSE_PASSES * credits_per_preclose} API credits).\n"
        "Send /status anytime for a quick summary."
    ):
        dashboard.record_telegram_success()
    else:
        dashboard.record_telegram_error("Startup message failed to send")

    # Mutable reference so _sleep_checking_requests can update it.
    last_id_ref: list[str | None] = [None]

    last_commands_ts: float = 0.0     # monotonic time of last Telegram commands poll
    last_summary_date: str | None = None
    candle_cache: dict[str, pd.DataFrame] = {}

    # Per-bar pre-close state — reset at the start of each new bar's
    # waiting period so we get exactly MAX_PRECLOSE_PASSES fresh attempts
    # on the next bar's pre-close window.
    preclose_passes: int = 0          # API calls made in the current bar's window
    preclose_rate_limited: bool = False  # True once a 429 is received this bar

    # -----------------------------------------------------------------------
    # Initial analysis: run immediately on startup so the dashboard shows live
    # data before the first candle boundary is reached.
    # -----------------------------------------------------------------------
    logger.info("Running initial analysis cycle on startup...")
    try:
        handle_commands(notifier, risk_manager, cfg, dashboard)
        candle_cache.update(run_cycle(client, notifier, risk_manager, cfg, dashboard))
        dashboard.heartbeat()
        last_commands_ts = time.monotonic()
    except Exception:  # noqa: BLE001
        logger.exception("Error during initial analysis cycle — will continue.")

    # -----------------------------------------------------------------------
    # Main loop: candle-boundary-aware scheduler.
    #
    # Each iteration:
    #   • If inside the pre-close window (≤ PRE_CLOSE_LEAD_SECONDS left):
    #       – If below MAX_PRECLOSE_PASSES and not rate-limited: run pre-close
    #         prediction pass.  Increment counter; set flag on 429.
    #       – Sleep PRE_CLOSE_REFRESH_SECONDS (or until bar close if shorter).
    #       – When the boundary is crossed, run the standard post-close cycle.
    #   • Otherwise (waiting period):
    #       – Reset per-bar pre-close counters.
    #       – Sleep until the pre-close window opens (in short increments so
    #         on-demand analyze requests are serviced promptly).
    # -----------------------------------------------------------------------
    while True:
        try:
            secs = seconds_until_close(cfg.timeframe)

            # ----------------------------------------------------------------
            # PRE-CLOSE WINDOW
            # ----------------------------------------------------------------
            if secs <= PRE_CLOSE_LEAD_SECONDS:
                # Only call the API if we haven't hit the credit cap and
                # haven't already received a 429 this bar.
                if preclose_passes < MAX_PRECLOSE_PASSES and not preclose_rate_limited:
                    rate_limited = run_preclose_cycle(client, cfg, dashboard, candle_cache, secs)
                    preclose_passes += 1
                    if rate_limited:
                        preclose_rate_limited = True
                        logger.info(
                            "Pre-close rate limit reached after %d pass(es) — "
                            "waiting for bar close without further API calls.",
                            preclose_passes,
                        )
                    else:
                        logger.debug(
                            "Pre-close pass %d/%d complete (%.1fs remaining).",
                            preclose_passes, MAX_PRECLOSE_PASSES, secs,
                        )

                # Sleep for up to PRE_CLOSE_REFRESH_SECONDS, but no longer
                # than secs-0.5 so we don't overshoot past the bar close.
                # Minimum 0.5 s to keep the loop from spinning at the boundary.
                step = min(PRE_CLOSE_REFRESH_SECONDS, max(0.5, secs - 0.5))
                _sleep_checking_requests(step, controls, client, notifier, cfg, dashboard, last_id_ref)

                # Check if the candle just closed (seconds_until_close resets
                # to ~candle_duration after crossing the boundary).
                new_secs = seconds_until_close(cfg.timeframe)
                if new_secs > PRE_CLOSE_LEAD_SECONDS:
                    # Bar closed — wait for TwelveData to publish the new row.
                    logger.info(
                        "Candle closed. Settling %.1fs then running standard analysis.",
                        POST_CLOSE_SETTLE_SECONDS,
                    )
                    time.sleep(POST_CLOSE_SETTLE_SECONDS)

                    # Standard post-close cycle.
                    try:
                        now_mono = time.monotonic()
                        if now_mono - last_commands_ts >= COMMANDS_CHECK_INTERVAL:
                            handle_commands(notifier, risk_manager, cfg, dashboard)
                            last_commands_ts = now_mono

                        candle_cache.update(
                            run_cycle(client, notifier, risk_manager, cfg, dashboard)
                        )
                        dashboard.heartbeat()

                        # Daily summary (once per day at configured hour).
                        today = datetime.now().date().isoformat()
                        if (
                            datetime.now().hour >= cfg.daily_summary_hour
                            and last_summary_date != today
                        ):
                            notifier.send_message(
                                format_status_message(risk_manager.daily_status(), cfg)
                            )
                            last_summary_date = today

                    except Exception:  # noqa: BLE001
                        logger.exception("Error in post-close standard cycle")

            # ----------------------------------------------------------------
            # WAITING PERIOD — sleep until the pre-close window opens.
            # Reset per-bar counters here so the next pre-close window starts
            # with a fresh budget.
            # ----------------------------------------------------------------
            else:
                # Reset pre-close state for the incoming bar.
                if preclose_passes > 0 or preclose_rate_limited:
                    logger.debug(
                        "New bar: resetting pre-close state "
                        "(previous bar: %d pass(es), rate_limited=%s).",
                        preclose_passes, preclose_rate_limited,
                    )
                preclose_passes = 0
                preclose_rate_limited = False

                # How long until we should wake up for pre-close analysis.
                sleep_target = secs - PRE_CLOSE_LEAD_SECONDS

                # Periodic Telegram commands check.
                now_mono = time.monotonic()
                if now_mono - last_commands_ts >= COMMANDS_CHECK_INTERVAL:
                    try:
                        handle_commands(notifier, risk_manager, cfg, dashboard)
                        last_commands_ts = now_mono
                    except Exception:  # noqa: BLE001
                        logger.exception("Error checking Telegram commands")

                dashboard.heartbeat()

                # Sleep in short chunks (≤ 5 s) so on-demand analyze requests
                # are serviced promptly throughout the waiting period.
                # Guard against sleep_target <= 0 (edge case when secs is
                # barely above PRE_CLOSE_LEAD_SECONDS).
                _sleep_checking_requests(
                    min(max(sleep_target, 0.5), 5.0),
                    controls, client, notifier, cfg, dashboard, last_id_ref,
                )

        except Exception:  # noqa: BLE001 — top-level; never crash the bot
            logger.exception("Unhandled error in main loop — will retry next iteration.")
            time.sleep(5.0)


if __name__ == "__main__":
    main()
