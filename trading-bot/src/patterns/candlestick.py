"""Rule-based candlestick pattern detection over the last few candles.

Each detector inspects the tail of an OHLC DataFrame and returns a
`PatternMatch` if found. Patterns are intentionally simple, well-known
formations rather than an exhaustive TA-Lib style library, so behavior stays
easy to reason about and tune.
"""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd


@dataclass
class PatternMatch:
    name: str
    direction: str  # "bullish" | "bearish"
    strength: float  # 0-1, rough confidence contribution


def _body(row: pd.Series) -> float:
    return abs(row["close"] - row["open"])


def _range(row: pd.Series) -> float:
    return max(row["high"] - row["low"], 1e-12)


def _upper_wick(row: pd.Series) -> float:
    return row["high"] - max(row["close"], row["open"])


def _lower_wick(row: pd.Series) -> float:
    return min(row["close"], row["open"]) - row["low"]


def _is_bullish(row: pd.Series) -> bool:
    return row["close"] > row["open"]


def _is_bearish(row: pd.Series) -> bool:
    return row["close"] < row["open"]


def detect_doji(df: pd.DataFrame) -> PatternMatch | None:
    row = df.iloc[-1]
    if _body(row) <= 0.1 * _range(row):
        return PatternMatch(name="Doji", direction="neutral", strength=0.3)
    return None


def detect_hammer(df: pd.DataFrame) -> PatternMatch | None:
    """Bullish reversal: small body near the top, long lower wick, after a downtrend."""
    if len(df) < 3:
        return None
    row = df.iloc[-1]
    prev_trend_down = df.iloc[-3]["close"] > df.iloc[-2]["close"] > row["open"] or df.iloc[-2]["close"] < df.iloc[-3]["close"]
    body = _body(row)
    lower_wick = _lower_wick(row)
    upper_wick = _upper_wick(row)
    rng = _range(row)

    if lower_wick >= 2 * body and upper_wick <= 0.3 * rng and body > 0 and prev_trend_down:
        return PatternMatch(name="Hammer", direction="bullish", strength=0.6)
    return None


def detect_shooting_star(df: pd.DataFrame) -> PatternMatch | None:
    """Bearish reversal: small body near the bottom, long upper wick, after an uptrend."""
    if len(df) < 3:
        return None
    row = df.iloc[-1]
    prev_trend_up = df.iloc[-3]["close"] < df.iloc[-2]["close"]
    body = _body(row)
    lower_wick = _lower_wick(row)
    upper_wick = _upper_wick(row)
    rng = _range(row)

    if upper_wick >= 2 * body and lower_wick <= 0.3 * rng and body > 0 and prev_trend_up:
        return PatternMatch(name="Shooting Star", direction="bearish", strength=0.6)
    return None


def detect_bullish_engulfing(df: pd.DataFrame) -> PatternMatch | None:
    if len(df) < 2:
        return None
    prev, curr = df.iloc[-2], df.iloc[-1]
    if (
        _is_bearish(prev)
        and _is_bullish(curr)
        and curr["open"] <= prev["close"]
        and curr["close"] >= prev["open"]
        and _body(curr) > _body(prev)
    ):
        return PatternMatch(name="Bullish Engulfing", direction="bullish", strength=0.75)
    return None


def detect_bearish_engulfing(df: pd.DataFrame) -> PatternMatch | None:
    if len(df) < 2:
        return None
    prev, curr = df.iloc[-2], df.iloc[-1]
    if (
        _is_bullish(prev)
        and _is_bearish(curr)
        and curr["open"] >= prev["close"]
        and curr["close"] <= prev["open"]
        and _body(curr) > _body(prev)
    ):
        return PatternMatch(name="Bearish Engulfing", direction="bearish", strength=0.75)
    return None


def detect_morning_star(df: pd.DataFrame) -> PatternMatch | None:
    if len(df) < 3:
        return None
    first, second, third = df.iloc[-3], df.iloc[-2], df.iloc[-1]
    if (
        _is_bearish(first)
        and _body(first) > _range(first) * 0.4
        and _body(second) < _range(second) * 0.3
        and _is_bullish(third)
        and third["close"] > (first["open"] + first["close"]) / 2
    ):
        return PatternMatch(name="Morning Star", direction="bullish", strength=0.8)
    return None


def detect_evening_star(df: pd.DataFrame) -> PatternMatch | None:
    if len(df) < 3:
        return None
    first, second, third = df.iloc[-3], df.iloc[-2], df.iloc[-1]
    if (
        _is_bullish(first)
        and _body(first) > _range(first) * 0.4
        and _body(second) < _range(second) * 0.3
        and _is_bearish(third)
        and third["close"] < (first["open"] + first["close"]) / 2
    ):
        return PatternMatch(name="Evening Star", direction="bearish", strength=0.8)
    return None


DETECTORS = [
    detect_bullish_engulfing,
    detect_bearish_engulfing,
    detect_morning_star,
    detect_evening_star,
    detect_hammer,
    detect_shooting_star,
    detect_doji,
]


def detect_patterns(df: pd.DataFrame) -> list[PatternMatch]:
    """Run all detectors over the tail of the DataFrame and return every match."""
    matches: list[PatternMatch] = []
    for detector in DETECTORS:
        match = detector(df)
        if match is not None:
            matches.append(match)
    return matches
