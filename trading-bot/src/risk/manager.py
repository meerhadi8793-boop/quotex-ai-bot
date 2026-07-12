"""Risk management: position sizing, stop-loss/take-profit suggestions, and a
daily loss circuit breaker.

State (today's win/loss tally) is persisted to a small JSON file so it
survives restarts within the same day.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from src.config import RiskConfig
from src.signals.engine import Signal
from src.utils.logger import get_logger

logger = get_logger(__name__)

STATE_PATH = Path(__file__).resolve().parent.parent.parent / "state.json"


@dataclass
class TradePlan:
    suggested_stake: float
    stop_loss_price: float
    take_profit_price: float
    risk_amount: float


class RiskManager:
    def __init__(self, cfg: RiskConfig, state_path: Path = STATE_PATH):
        self._cfg = cfg
        self._state_path = state_path
        self._state = self._load_state()

    # ---- persisted daily state -------------------------------------------------

    def _default_state(self) -> dict:
        return {
            "date": date.today().isoformat(),
            "wins": 0,
            "losses": 0,
            "realized_pnl": 0.0,
            "last_alert_at": {},  # symbol -> ISO timestamp
        }

    def _load_state(self) -> dict:
        if self._state_path.exists():
            try:
                with open(self._state_path, "r", encoding="utf-8") as f:
                    state = json.load(f)
                if state.get("date") == date.today().isoformat():
                    return state
            except (json.JSONDecodeError, OSError):
                pass
        return self._default_state()

    def _save_state(self) -> None:
        try:
            with open(self._state_path, "w", encoding="utf-8") as f:
                json.dump(self._state, f, indent=2)
        except OSError as exc:
            logger.warning("Could not persist risk state: %s", exc)

    def _roll_day_if_needed(self) -> None:
        if self._state.get("date") != date.today().isoformat():
            self._state = self._default_state()
            self._save_state()

    # ---- public API --------------------------------------------------------

    def record_win(self, amount: float) -> None:
        self._roll_day_if_needed()
        self._state["wins"] += 1
        self._state["realized_pnl"] += amount
        self._save_state()

    def record_loss(self, amount: float) -> None:
        self._roll_day_if_needed()
        self._state["losses"] += 1
        self._state["realized_pnl"] -= amount
        self._save_state()

    def reset_day(self) -> None:
        self._state = self._default_state()
        self._save_state()

    def daily_status(self) -> dict:
        self._roll_day_if_needed()
        return dict(self._state)

    def daily_loss_limit_hit(self) -> bool:
        self._roll_day_if_needed()
        max_loss_amount = self._cfg.account_balance * (self._cfg.max_daily_loss_pct / 100)
        return self._state["realized_pnl"] <= -max_loss_amount

    def cooldown_active(self, symbol: str) -> bool:
        self._roll_day_if_needed()
        last_at = self._state.get("last_alert_at", {}).get(symbol)
        if not last_at:
            return False
        elapsed_minutes = (datetime.now() - datetime.fromisoformat(last_at)).total_seconds() / 60
        return elapsed_minutes < self._cfg.cooldown_minutes

    def mark_alert_sent(self, symbol: str) -> None:
        self._roll_day_if_needed()
        self._state.setdefault("last_alert_at", {})[symbol] = datetime.now().isoformat()
        self._save_state()

    def build_trade_plan(self, signal: Signal) -> TradePlan | None:
        """Compute a suggested stake and SL/TP levels for a BUY/SELL signal."""
        if signal.snapshot is None or signal.direction not in ("BUY", "SELL"):
            return None

        risk_amount = self._cfg.account_balance * (self._cfg.max_risk_per_trade_pct / 100)

        # Use Bollinger Band width as a simple volatility proxy for distance.
        band_width = max(signal.snapshot.bb_upper - signal.snapshot.bb_lower, 1e-9)
        sl_distance = band_width * self._cfg.stop_loss_atr_multiplier / 2
        tp_distance = band_width * self._cfg.take_profit_atr_multiplier / 2

        price = signal.snapshot.close
        if signal.direction == "BUY":
            stop_loss_price = price - sl_distance
            take_profit_price = price + tp_distance
        else:
            stop_loss_price = price + sl_distance
            take_profit_price = price - tp_distance

        return TradePlan(
            suggested_stake=round(risk_amount, 2),
            stop_loss_price=round(stop_loss_price, 5),
            take_profit_price=round(take_profit_price, 5),
            risk_amount=round(risk_amount, 2),
        )
