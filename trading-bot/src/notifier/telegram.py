"""Telegram Bot API client: sends formatted, mobile-friendly alerts and polls
for simple text commands (/status, /win, /loss, /resetday).

Uses plain HTTP requests against the Bot API — no heavy SDK dependency.
"""
from __future__ import annotations

import requests

from src.utils.logger import get_logger

logger = get_logger(__name__)

API_BASE = "https://api.telegram.org"


class TelegramNotifier:
    def __init__(self, bot_token: str, chat_id: str, timeout_seconds: int = 10):
        self._token = bot_token
        self._chat_id = chat_id
        self._timeout = timeout_seconds
        self._last_update_id: int | None = None

    def _url(self, method: str) -> str:
        return f"{API_BASE}/bot{self._token}/{method}"

    def send_message(self, text: str, parse_mode: str = "Markdown") -> bool:
        try:
            response = requests.post(
                self._url("sendMessage"),
                data={"chat_id": self._chat_id, "text": text, "parse_mode": parse_mode, "disable_web_page_preview": True},
                timeout=self._timeout,
            )
            if response.status_code != 200:
                logger.error("Telegram sendMessage failed: %s", response.text)
                return False
            return True
        except requests.RequestException as exc:
            logger.error("Telegram sendMessage error: %s", exc)
            return False

    def poll_commands(self) -> list[str]:
        """Non-blocking poll for new text commands sent to the bot since the last check."""
        params = {"timeout": 0, "allowed_updates": ["message"]}
        if self._last_update_id is not None:
            params["offset"] = self._last_update_id + 1
        try:
            response = requests.get(self._url("getUpdates"), params=params, timeout=self._timeout)
            response.raise_for_status()
            payload = response.json()
        except requests.RequestException as exc:
            logger.warning("Telegram getUpdates error: %s", exc)
            return []

        commands: list[str] = []
        for update in payload.get("result", []):
            self._last_update_id = update["update_id"]
            message = update.get("message", {})
            text = (message.get("text") or "").strip()
            if text.startswith("/"):
                commands.append(text.split()[0].lower())
        return commands


def format_signal_message(symbol: str, timeframe: str, signal, trade_plan) -> str:
    """Build a compact, mobile-readable Markdown alert covering the full
    return contract: direction, confidence, price, entry, trend, risk,
    reasons, and a next-candle read.
    """
    arrow = "\U0001F7E2 BUY" if signal.direction == "BUY" else "\U0001F534 SELL"
    lines = [
        f"*{arrow}  —  {symbol}*  ({timeframe})",
        f"Confidence: *{signal.confidence:.0f}%*",
        f"Price: `{signal.snapshot.close:.5f}`",
    ]
    if getattr(signal, "entry", None) is not None:
        lines.append(f"Entry: `{signal.entry:.5f}`")
    if getattr(signal, "trend", None):
        lines.append(f"Trend: {signal.trend.capitalize()}")

    lines += ["", "*Why:*"]
    for reason in signal.reasons[:6]:
        lines.append(f"• {reason}")

    if signal.patterns:
        pattern_names = ", ".join(sorted({p.name for p in signal.patterns}))
        lines.append(f"• Pattern(s): {pattern_names}")

    if getattr(signal, "risk", None):
        lines += ["", f"*Risk:* {signal.risk}"]

    if trade_plan is not None:
        lines += [
            "",
            "*Suggested risk plan:*",
            f"Stake: `${trade_plan.suggested_stake:.2f}`",
            f"Stop-loss: `{trade_plan.stop_loss_price:.5f}`",
            f"Take-profit: `{trade_plan.take_profit_price:.5f}`",
        ]

    if getattr(signal, "next_candle", None):
        lines += ["", f"*Next candle:* {signal.next_candle}"]

    lines += [
        "",
        "_Signal only — you decide whether to place this trade on Quotex._",
    ]
    return "\n".join(lines)


def format_status_message(status: dict, cfg) -> str:
    wins = status.get("wins", 0)
    losses = status.get("losses", 0)
    pnl = status.get("realized_pnl", 0.0)
    return "\n".join(
        [
            "*Trading Bot Status*",
            f"Date: `{status.get('date')}`",
            f"Wins logged today: *{wins}*",
            f"Losses logged today: *{losses}*",
            f"Realized P&L today: `${pnl:.2f}`",
            f"Daily loss limit: `${cfg.risk.account_balance * cfg.risk.max_daily_loss_pct / 100:.2f}`",
            f"Watching: {', '.join(cfg.symbols)} ({cfg.timeframe})",
        ]
    )
