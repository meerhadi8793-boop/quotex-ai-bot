"""Persists the dashboard's user-adjustable controls (pair, timeframe,
confidence threshold) plus the request/response pair used for the
dashboard's on-demand "Analyze Next Candle" action.

Like dashboard_state.py, this module is pure instrumentation glued onto the
existing bot: it never touches the signal engine, TwelveData client, or
Telegram notifier directly. main.py reads/writes through this store to
service dashboard requests without altering its own scheduled poll cycle.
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
CONTROLS_PATH = DATA_DIR / "user_controls.json"
DEFAULTS_PATH = DATA_DIR / "bot_defaults.json"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class AnalyzeRequest:
    id: str
    pair: str
    timeframe: str
    confidence_min: float
    requested_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "pair": self.pair,
            "timeframe": self.timeframe,
            "confidenceMin": self.confidence_min,
            "requestedAt": self.requested_at,
        }


@dataclass
class UserControls:
    pair: str
    timeframe: str
    confidence_min: float
    updated_at: str | None = None
    pending_request: dict[str, Any] | None = None
    last_result: dict[str, Any] | None = None


class UserControlsStore:
    """Thread-safe, file-backed store for dashboard controls + analyze
    request/response handoff between the Node API server and this Python
    process.
    """

    def __init__(self, path: Path = CONTROLS_PATH, defaults_path: Path = DEFAULTS_PATH):
        self._path = path
        self._defaults_path = defaults_path
        self._lock = Lock()

    # ---- defaults (written once at startup from config.yaml) --------------

    def write_defaults(self, pair: str, timeframe: str, confidence_min: float) -> None:
        """Publishes the bot's config.yaml-derived defaults so the API server
        can reset the dashboard controls without needing to parse YAML itself.
        """
        with self._lock:
            self._defaults_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {"pair": pair, "timeframe": timeframe, "confidenceMin": confidence_min}
            self._atomic_write(self._defaults_path, payload)

            # Seed the controls file on first run so the dashboard has
            # something sensible to read before the user changes anything.
            if not self._path.exists():
                self._atomic_write(
                    self._path,
                    {
                        "pair": pair,
                        "timeframe": timeframe,
                        "confidenceMin": confidence_min,
                        "updatedAt": None,
                        "pendingRequest": None,
                        "lastResult": None,
                    },
                )

    # ---- reading current controls -----------------------------------------

    def read(self) -> dict[str, Any] | None:
        with self._lock:
            return self._read_locked()

    def _read_locked(self) -> dict[str, Any] | None:
        if not self._path.exists():
            return None
        try:
            with open(self._path, "r", encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, OSError):
            return None

    def pending_request(self) -> dict[str, Any] | None:
        """Returns the pending analyze request, if one hasn't been answered yet."""
        raw = self.read()
        if not raw:
            return None
        pending = raw.get("pendingRequest")
        last_result = raw.get("lastResult")
        if not pending:
            return None
        if last_result and last_result.get("requestId") == pending.get("id"):
            return None
        return pending

    def write_result(self, request_id: str, result: dict[str, Any]) -> None:
        """Records the outcome of a serviced analyze request."""
        with self._lock:
            raw = self._read_locked() or {}
            raw["lastResult"] = {**result, "requestId": request_id}
            self._atomic_write(self._path, raw)

    # ---- atomic write helper -----------------------------------------------

    def _atomic_write(self, path: Path, payload: dict[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(dir=path.parent, prefix=f".{path.stem}_", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2)
            os.replace(tmp_path, path)
        finally:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
