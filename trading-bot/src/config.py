"""Loads and validates configuration from config/config.yaml plus environment secrets.

API keys and tokens are NEVER stored in config.yaml — they come from environment
variables (Replit Secrets, or a local .env file loaded via python-dotenv).
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent.parent
CONFIG_PATH = BASE_DIR / "config" / "config.yaml"


class ConfigError(RuntimeError):
    """Raised when required configuration or secrets are missing/invalid."""


@dataclass
class RiskConfig:
    account_balance: float
    max_risk_per_trade_pct: float
    max_daily_loss_pct: float
    stop_loss_atr_multiplier: float
    take_profit_atr_multiplier: float
    cooldown_minutes: int


@dataclass
class IndicatorConfig:
    rsi_period: int
    rsi_oversold: float
    rsi_overbought: float
    ema_fast_period: int  # EMA 20 (short-term trend)
    ema_slow_period: int  # EMA 50 (medium-term trend)
    ema_long_period: int  # EMA 200 (major trend filter)
    macd_fast_period: int
    macd_slow_period: int
    macd_signal_period: int
    bollinger_period: int
    bollinger_std_dev: float
    atr_period: int = 14
    adx_period: int = 14
    adx_trend_threshold: float = 20.0
    supertrend_period: int = 10
    supertrend_multiplier: float = 3.0
    stoch_rsi_period: int = 14
    stoch_rsi_k_period: int = 3
    stoch_rsi_d_period: int = 3
    stoch_rsi_oversold: float = 20.0
    stoch_rsi_overbought: float = 80.0


@dataclass
class SignalConfig:
    min_confidence: float
    require_pattern_confirmation: bool
    min_indicator_agreement: int


@dataclass
class AppConfig:
    twelvedata_api_key: str
    telegram_bot_token: str
    telegram_chat_id: str

    symbols: list[str]
    timeframe: str
    poll_interval_seconds: int
    candles_lookback: int

    indicators: IndicatorConfig
    signals: SignalConfig
    risk: RiskConfig
    daily_summary_hour: int = field(default=21)


def _require_env(key: str) -> str:
    value = os.environ.get(key, "").strip()
    if not value:
        raise ConfigError(
            f"Missing required secret '{key}'. Set it as a Replit Secret "
            f"(or in a local .env file) before starting the bot."
        )
    return value


def load_config(path: Path = CONFIG_PATH) -> AppConfig:
    if not path.exists():
        raise ConfigError(f"Config file not found at {path}")

    with open(path, "r", encoding="utf-8") as f:
        raw: dict[str, Any] = yaml.safe_load(f) or {}

    try:
        indicators_raw = raw["indicators"]
        signals_raw = raw["signals"]
        risk_raw = raw["risk"]
        telegram_raw = raw.get("telegram", {})

        atr_raw = indicators_raw.get("atr", {})
        adx_raw = indicators_raw.get("adx", {})
        supertrend_raw = indicators_raw.get("supertrend", {})
        stoch_rsi_raw = indicators_raw.get("stoch_rsi", {})

        indicators = IndicatorConfig(
            rsi_period=int(indicators_raw["rsi"]["period"]),
            rsi_oversold=float(indicators_raw["rsi"]["oversold"]),
            rsi_overbought=float(indicators_raw["rsi"]["overbought"]),
            ema_fast_period=int(indicators_raw["ema"]["fast_period"]),
            ema_slow_period=int(indicators_raw["ema"]["slow_period"]),
            ema_long_period=int(indicators_raw["ema"].get("long_period", 200)),
            macd_fast_period=int(indicators_raw["macd"]["fast_period"]),
            macd_slow_period=int(indicators_raw["macd"]["slow_period"]),
            macd_signal_period=int(indicators_raw["macd"]["signal_period"]),
            bollinger_period=int(indicators_raw["bollinger"]["period"]),
            bollinger_std_dev=float(indicators_raw["bollinger"]["std_dev"]),
            atr_period=int(atr_raw.get("period", 14)),
            adx_period=int(adx_raw.get("period", 14)),
            adx_trend_threshold=float(adx_raw.get("trend_threshold", 20.0)),
            supertrend_period=int(supertrend_raw.get("period", 10)),
            supertrend_multiplier=float(supertrend_raw.get("multiplier", 3.0)),
            stoch_rsi_period=int(stoch_rsi_raw.get("period", 14)),
            stoch_rsi_k_period=int(stoch_rsi_raw.get("k_period", 3)),
            stoch_rsi_d_period=int(stoch_rsi_raw.get("d_period", 3)),
            stoch_rsi_oversold=float(stoch_rsi_raw.get("oversold", 20.0)),
            stoch_rsi_overbought=float(stoch_rsi_raw.get("overbought", 80.0)),
        )

        signals = SignalConfig(
            min_confidence=float(signals_raw["min_confidence"]),
            require_pattern_confirmation=bool(signals_raw["require_pattern_confirmation"]),
            min_indicator_agreement=int(signals_raw["min_indicator_agreement"]),
        )

        risk = RiskConfig(
            account_balance=float(risk_raw["account_balance"]),
            max_risk_per_trade_pct=float(risk_raw["max_risk_per_trade_pct"]),
            max_daily_loss_pct=float(risk_raw["max_daily_loss_pct"]),
            stop_loss_atr_multiplier=float(risk_raw["stop_loss_atr_multiplier"]),
            take_profit_atr_multiplier=float(risk_raw["take_profit_atr_multiplier"]),
            cooldown_minutes=int(risk_raw["cooldown_minutes"]),
        )

        config = AppConfig(
            twelvedata_api_key=_require_env("TWELVEDATA_API_KEY"),
            telegram_bot_token=_require_env("TELEGRAM_BOT_TOKEN"),
            telegram_chat_id=_require_env("TELEGRAM_CHAT_ID"),
            symbols=list(raw["symbols"]),
            timeframe=str(raw["timeframe"]),
            poll_interval_seconds=int(raw["poll_interval_seconds"]),
            candles_lookback=int(raw["candles_lookback"]),
            indicators=indicators,
            signals=signals,
            risk=risk,
            daily_summary_hour=int(telegram_raw.get("daily_summary_hour", 21)),
        )
    except KeyError as exc:
        raise ConfigError(f"Missing required config key: {exc}") from exc

    if not config.symbols:
        raise ConfigError("config.yaml must list at least one symbol")

    return config
