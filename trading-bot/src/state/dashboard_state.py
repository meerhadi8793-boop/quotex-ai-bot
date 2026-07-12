"""Persists a live snapshot of the bot's status for the web dashboard to read.

This module is pure instrumentation: it observes what main.py already computes
(prices, signals, connection outcomes) and writes it to a JSON file. It never
influences signal generation — the signal engine (src/signals/engine.py) is
untouched by this module.

The API server (artifacts/api-server) reads this file (plus trading-bot's
existing state.json for win/loss tallies) to serve the dashboard UI.
"""
from __future__ import annotations

import json
import os
import tempfile
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from typing import Any

DATA_DIR = Path(__file__).resolve().parent.parent.parent / "data"
STATE_PATH = DATA_DIR / "dashboard_state.json"

# Keep the persisted history bounded so the file never grows unbounded.
MAX_HISTORY_ITEMS = 200


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class ConnectionStatus:
    connected: bool = False
    last_success_at: str | None = None
    last_error: str | None = None
    last_error_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "connected": self.connected,
            "lastSuccessAt": self.last_success_at,
            "lastError": self.last_error,
            "lastErrorAt": self.last_error_at,
        }


@dataclass
class DashboardState:
    symbols: list[str] = field(default_factory=list)
    timeframe: str = ""
    poll_interval_seconds: int = 0
    started_at: str | None = None
    last_heartbeat_at: str | None = None
    twelvedata: ConnectionStatus = field(default_factory=ConnectionStatus)
    telegram: ConnectionStatus = field(default_factory=ConnectionStatus)
    pairs: dict[str, dict[str, Any]] = field(default_factory=dict)
    history: list[dict[str, Any]] = field(default_factory=list)
    total_signals: int = 0
    today_date: str = ""
    today_signals: int = 0


class DashboardStateStore:
    """Thread-safe, file-backed store for the dashboard's live state.

    Writes are atomic (write-to-temp + rename) so the API server never reads a
    half-written file.
    """

    def __init__(self, path: Path = STATE_PATH):
        self._path = path
        self._lock = Lock()
        self._state = self._load()

    # ---- persistence -----------------------------------------------------

    def _load(self) -> DashboardState:
        if self._path.exists():
            try:
                with open(self._path, "r", encoding="utf-8") as f:
                    raw = json.load(f)
                return DashboardState(
                    symbols=raw.get("bot", {}).get("symbols", []),
                    timeframe=raw.get("bot", {}).get("timeframe", ""),
                    poll_interval_seconds=raw.get("bot", {}).get("pollIntervalSeconds", 0),
                    started_at=raw.get("bot", {}).get("startedAt"),
                    last_heartbeat_at=raw.get("bot", {}).get("lastHeartbeatAt"),
                    twelvedata=ConnectionStatus(**_from_camel(raw.get("connections", {}).get("twelvedata", {}))),
                    telegram=ConnectionStatus(**_from_camel(raw.get("connections", {}).get("telegram", {}))),
                    pairs=raw.get("pairs", {}),
                    history=raw.get("history", []),
                    total_signals=raw.get("stats", {}).get("totalSignals", 0),
                    today_date=raw.get("stats", {}).get("todayDate", ""),
                    today_signals=raw.get("stats", {}).get("todaySignals", 0),
                )
            except (json.JSONDecodeError, OSError, TypeError):
                pass
        return DashboardState()

    def _save_locked(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "bot": {
                "symbols": self._state.symbols,
                "timeframe": self._state.timeframe,
                "pollIntervalSeconds": self._state.poll_interval_seconds,
                "startedAt": self._state.started_at,
                "lastHeartbeatAt": self._state.last_heartbeat_at,
            },
            "connections": {
                "twelvedata": self._state.twelvedata.to_dict(),
                "telegram": self._state.telegram.to_dict(),
            },
            "pairs": self._state.pairs,
            "history": self._state.history[-MAX_HISTORY_ITEMS:],
            "stats": {
                "totalSignals": self._state.total_signals,
                "todayDate": self._state.today_date,
                "todaySignals": self._state.today_signals,
            },
        }
        fd, tmp_path = tempfile.mkstemp(dir=self._path.parent, prefix=".dashboard_state_", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2)
            os.replace(tmp_path, self._path)
        finally:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)

    def _roll_today_if_needed(self) -> None:
        today = datetime.now().date().isoformat()
        if self._state.today_date != today:
            self._state.today_date = today
            self._state.today_signals = 0

    # ---- public API --------------------------------------------------------

    def set_bot_config(self, symbols: list[str], timeframe: str, poll_interval_seconds: int) -> None:
        with self._lock:
            self._state.symbols = symbols
            self._state.timeframe = timeframe
            self._state.poll_interval_seconds = poll_interval_seconds
            if self._state.started_at is None:
                self._state.started_at = _now_iso()
            self._save_locked()

    def heartbeat(self) -> None:
        with self._lock:
            self._state.last_heartbeat_at = _now_iso()
            self._save_locked()

    def record_twelvedata_success(self) -> None:
        with self._lock:
            self._state.twelvedata.connected = True
            self._state.twelvedata.last_success_at = _now_iso()
            self._save_locked()

    def record_twelvedata_error(self, message: str) -> None:
        with self._lock:
            self._state.twelvedata.connected = False
            self._state.twelvedata.last_error = message
            self._state.twelvedata.last_error_at = _now_iso()
            self._save_locked()

    def record_telegram_success(self) -> None:
        with self._lock:
            self._state.telegram.connected = True
            self._state.telegram.last_success_at = _now_iso()
            self._save_locked()

    def record_telegram_error(self, message: str) -> None:
        with self._lock:
            self._state.telegram.connected = False
            self._state.telegram.last_error = message
            self._state.telegram.last_error_at = _now_iso()
            self._save_locked()

    def update_pair(
        self,
        symbol: str,
        timeframe: str,
        price: float | None,
        direction: str,
        confidence: float,
        reasons: list[str],
    ) -> None:
        with self._lock:
            self._state.pairs[symbol] = {
                "symbol": symbol,
                "timeframe": timeframe,
                "price": price,
                "signal": direction,
                "confidence": confidence,
                "reasons": reasons,
                "updatedAt": _now_iso(),
            }
            self._save_locked()

    def append_signal(
        self,
        symbol: str,
        timeframe: str,
        direction: str,
        confidence: float,
        reasons: list[str],
    ) -> None:
        with self._lock:
            self._roll_today_if_needed()
            self._state.history.append(
                {
                    "id": uuid.uuid4().hex,
                    "timestamp": _now_iso(),
                    "symbol": symbol,
                    "timeframe": timeframe,
                    "direction": direction,
                    "confidence": confidence,
                    "reasons": reasons,
                }
            )
            self._state.history = self._state.history[-MAX_HISTORY_ITEMS:]
            self._state.total_signals += 1
            self._state.today_signals += 1
            self._save_locked()


def _from_camel(d: dict[str, Any]) -> dict[str, Any]:
    mapping = {
        "connected": "connected",
        "lastSuccessAt": "last_success_at",
        "lastError": "last_error",
        "lastErrorAt": "last_error_at",
    }
    return {mapping[k]: v for k, v in d.items() if k in mapping}
