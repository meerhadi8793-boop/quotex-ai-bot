"""Combines indicators + candlestick patterns into a single trading signal."""
from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

from src.config import IndicatorConfig, SignalConfig
from src.indicators import bollinger_bands, ema, macd, rsi
from src.patterns.candlestick import PatternMatch, detect_patterns


@dataclass
class IndicatorSnapshot:
    close: float
    rsi: float
    ema_fast: float
    ema_slow: float
    macd_line: float
    macd_signal: float
    macd_histogram: float
    bb_upper: float
    bb_middle: float
    bb_lower: float
    bb_bandwidth: float


@dataclass
class Signal:
    symbol: str
    direction: str  # "BUY" | "SELL" | "NONE"
    confidence: float  # 0-100
    reasons: list[str] = field(default_factory=list)
    patterns: list[PatternMatch] = field(default_factory=list)
    snapshot: IndicatorSnapshot | None = None


def compute_indicators(df: pd.DataFrame, cfg: IndicatorConfig) -> pd.DataFrame:
    """Attach indicator columns to a copy of the OHLC DataFrame."""
    out = df.copy()
    out["rsi"] = rsi(out["close"], cfg.rsi_period)
    out["ema_fast"] = ema(out["close"], cfg.ema_fast_period)
    out["ema_slow"] = ema(out["close"], cfg.ema_slow_period)

    macd_df = macd(out["close"], cfg.macd_fast_period, cfg.macd_slow_period, cfg.macd_signal_period)
    out["macd"] = macd_df["macd"]
    out["macd_signal"] = macd_df["signal"]
    out["macd_histogram"] = macd_df["histogram"]

    bb_df = bollinger_bands(out["close"], cfg.bollinger_period, cfg.bollinger_std_dev)
    out["bb_upper"] = bb_df["upper"]
    out["bb_middle"] = bb_df["middle"]
    out["bb_lower"] = bb_df["lower"]
    out["bb_bandwidth"] = bb_df["bandwidth"]

    return out


def _snapshot(row: pd.Series) -> IndicatorSnapshot:
    return IndicatorSnapshot(
        close=float(row["close"]),
        rsi=float(row["rsi"]),
        ema_fast=float(row["ema_fast"]),
        ema_slow=float(row["ema_slow"]),
        macd_line=float(row["macd"]),
        macd_signal=float(row["macd_signal"]),
        macd_histogram=float(row["macd_histogram"]),
        bb_upper=float(row["bb_upper"]),
        bb_middle=float(row["bb_middle"]),
        bb_lower=float(row["bb_lower"]),
        bb_bandwidth=float(row["bb_bandwidth"]),
    )


def evaluate_signal(symbol: str, df_with_indicators: pd.DataFrame, ind_cfg: IndicatorConfig, sig_cfg: SignalConfig) -> Signal:
    """Score the latest candle into a BUY/SELL/NONE signal with a confidence 0-100."""
    latest = df_with_indicators.iloc[-1]

    if latest[["rsi", "ema_fast", "ema_slow", "macd", "macd_signal", "bb_upper", "bb_lower"]].isna().any():
        return Signal(symbol=symbol, direction="NONE", confidence=0.0, reasons=["Insufficient warm-up data"])

    bullish_votes = 0
    bearish_votes = 0
    reasons: list[str] = []

    # RSI
    if latest["rsi"] <= ind_cfg.rsi_oversold:
        bullish_votes += 1
        reasons.append(f"RSI oversold ({latest['rsi']:.1f} <= {ind_cfg.rsi_oversold:.0f})")
    elif latest["rsi"] >= ind_cfg.rsi_overbought:
        bearish_votes += 1
        reasons.append(f"RSI overbought ({latest['rsi']:.1f} >= {ind_cfg.rsi_overbought:.0f})")

    # EMA crossover / trend
    if latest["ema_fast"] > latest["ema_slow"]:
        bullish_votes += 1
        reasons.append("EMA fast above slow (uptrend)")
    elif latest["ema_fast"] < latest["ema_slow"]:
        bearish_votes += 1
        reasons.append("EMA fast below slow (downtrend)")

    # MACD
    if latest["macd"] > latest["macd_signal"] and latest["macd_histogram"] > 0:
        bullish_votes += 1
        reasons.append("MACD bullish crossover")
    elif latest["macd"] < latest["macd_signal"] and latest["macd_histogram"] < 0:
        bearish_votes += 1
        reasons.append("MACD bearish crossover")

    # Bollinger Bands (mean reversion at the extremes)
    if latest["close"] <= latest["bb_lower"]:
        bullish_votes += 1
        reasons.append("Price at/below lower Bollinger Band")
    elif latest["close"] >= latest["bb_upper"]:
        bearish_votes += 1
        reasons.append("Price at/above upper Bollinger Band")

    # Candlestick patterns
    patterns = detect_patterns(df_with_indicators.tail(5))
    pattern_bullish = sum(1 for p in patterns if p.direction == "bullish")
    pattern_bearish = sum(1 for p in patterns if p.direction == "bearish")
    if pattern_bullish:
        bullish_votes += 1
        reasons.append(", ".join(p.name for p in patterns if p.direction == "bullish") + " pattern")
    if pattern_bearish:
        bearish_votes += 1
        reasons.append(", ".join(p.name for p in patterns if p.direction == "bearish") + " pattern")

    total_indicator_votes = 4  # rsi, ema, macd, bollinger (pattern is a bonus, not counted in denominator)
    snapshot = _snapshot(latest)

    has_pattern_confirmation = bool(patterns) and (
        (bullish_votes > bearish_votes and pattern_bullish > 0)
        or (bearish_votes > bullish_votes and pattern_bearish > 0)
    )

    if sig_cfg.require_pattern_confirmation and not has_pattern_confirmation:
        return Signal(
            symbol=symbol,
            direction="NONE",
            confidence=0.0,
            reasons=["No confirming candlestick pattern"],
            patterns=patterns,
            snapshot=snapshot,
        )

    if bullish_votes == bearish_votes:
        return Signal(symbol=symbol, direction="NONE", confidence=0.0, reasons=["Indicators split evenly"], patterns=patterns, snapshot=snapshot)

    direction = "BUY" if bullish_votes > bearish_votes else "SELL"
    winning_votes = max(bullish_votes, bearish_votes)

    if winning_votes < sig_cfg.min_indicator_agreement:
        return Signal(
            symbol=symbol,
            direction="NONE",
            confidence=0.0,
            reasons=[f"Only {winning_votes} indicator(s) agree (need {sig_cfg.min_indicator_agreement})"],
            patterns=patterns,
            snapshot=snapshot,
        )

    base_confidence = (winning_votes / total_indicator_votes) * 100
    pattern_bonus = 10 if has_pattern_confirmation else 0
    confidence = min(100.0, base_confidence + pattern_bonus)

    if confidence < sig_cfg.min_confidence:
        return Signal(
            symbol=symbol,
            direction="NONE",
            confidence=confidence,
            reasons=[f"Confidence {confidence:.0f}% below threshold {sig_cfg.min_confidence:.0f}%"],
            patterns=patterns,
            snapshot=snapshot,
        )

    return Signal(symbol=symbol, direction=direction, confidence=confidence, reasons=reasons, patterns=patterns, snapshot=snapshot)
