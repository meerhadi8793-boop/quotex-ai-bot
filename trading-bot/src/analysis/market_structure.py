"""Smart-money-concept style structure analysis: swing highs/lows, support &
resistance, market structure trend, break of structure (BOS), change of
character (CHoCH), liquidity sweeps, order blocks, and fair value gaps (FVG).

All detectors work off the same small set of recent swing points so their
outputs stay consistent with each other, and are intentionally simple, rule
based implementations (no ML) so behavior is easy to reason about and tune.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

SWING_LOOKBACK = 2  # bars on each side that must be lower/higher for a fractal swing
IMPULSE_LOOKBACK = 10  # bars used to judge "average" candle size for impulse/order-block detection


@dataclass
class OrderBlock:
    direction: str  # "bullish" | "bearish"
    top: float
    bottom: float
    index: int


@dataclass
class FairValueGap:
    direction: str  # "bullish" | "bearish"
    top: float
    bottom: float
    index: int


@dataclass
class MarketStructure:
    trend: str  # "uptrend" | "downtrend" | "ranging"
    support_levels: list[float] = field(default_factory=list)
    resistance_levels: list[float] = field(default_factory=list)
    nearest_support: float | None = None
    nearest_resistance: float | None = None
    bos: str | None = None  # "bullish" | "bearish" | None
    choch: str | None = None  # "bullish" | "bearish" | None
    liquidity_sweep: str | None = None  # "bullish" | "bearish" | None
    order_blocks: list[OrderBlock] = field(default_factory=list)
    fair_value_gaps: list[FairValueGap] = field(default_factory=list)


def _swing_points(df: pd.DataFrame, lookback: int = SWING_LOOKBACK) -> tuple[list[tuple[int, float]], list[tuple[int, float]]]:
    """Fractal swing highs/lows: a bar is a swing high/low if it is the
    highest/lowest within `lookback` bars on each side.
    """
    highs: list[tuple[int, float]] = []
    lows: list[tuple[int, float]] = []
    n = len(df)
    for i in range(lookback, n - lookback):
        window_high = df["high"].iloc[i - lookback : i + lookback + 1]
        window_low = df["low"].iloc[i - lookback : i + lookback + 1]
        if df["high"].iloc[i] == window_high.max() and window_high.idxmax() == df.index[i]:
            highs.append((i, float(df["high"].iloc[i])))
        if df["low"].iloc[i] == window_low.min() and window_low.idxmin() == df.index[i]:
            lows.append((i, float(df["low"].iloc[i])))
    return highs, lows


def _detect_order_blocks(df: pd.DataFrame, lookback: int = IMPULSE_LOOKBACK) -> list[OrderBlock]:
    """A bullish order block is the last bearish candle before a strong
    (impulsive) bullish move; a bearish order block is the mirror image.
    Only the most recent block of each direction is kept.
    """
    if len(df) < lookback + 2:
        return []

    bodies = (df["close"] - df["open"]).abs()
    avg_body = bodies.rolling(window=lookback, min_periods=lookback).mean()

    blocks: dict[str, OrderBlock] = {}
    for i in range(lookback, len(df)):
        body = bodies.iloc[i]
        is_impulse = pd.notna(avg_body.iloc[i]) and body > avg_body.iloc[i] * 1.5
        if not is_impulse:
            continue

        candle = df.iloc[i]
        is_bull_impulse = candle["close"] > candle["open"]
        prev = df.iloc[i - 1]
        prev_is_down = prev["close"] < prev["open"]
        prev_is_up = prev["close"] > prev["open"]

        if is_bull_impulse and prev_is_down:
            blocks["bullish"] = OrderBlock(direction="bullish", top=float(prev["open"]), bottom=float(prev["close"]), index=i - 1)
        elif not is_bull_impulse and prev_is_up:
            blocks["bearish"] = OrderBlock(direction="bearish", top=float(prev["close"]), bottom=float(prev["open"]), index=i - 1)

    return list(blocks.values())


def _detect_fair_value_gaps(df: pd.DataFrame, max_lookback: int = 20) -> list[FairValueGap]:
    """3-candle imbalance: candle[i-2].high < candle[i].low leaves a bullish
    gap; candle[i-2].low > candle[i].high leaves a bearish gap. Keeps the most
    recent unmitigated gap of each direction (price hasn't traded back through it).
    """
    gaps: dict[str, FairValueGap] = {}
    start = max(2, len(df) - max_lookback)
    for i in range(start, len(df)):
        first, third = df.iloc[i - 2], df.iloc[i]
        if first["high"] < third["low"]:
            gap = FairValueGap(direction="bullish", top=float(third["low"]), bottom=float(first["high"]), index=i)
            gaps["bullish"] = gap
        elif first["low"] > third["high"]:
            gap = FairValueGap(direction="bearish", top=float(first["low"]), bottom=float(third["high"]), index=i)
            gaps["bearish"] = gap

    # Drop gaps that price has already fully closed (mitigated) since forming.
    result = []
    for gap in gaps.values():
        subsequent = df.iloc[gap.index + 1 :]
        if subsequent.empty:
            result.append(gap)
            continue
        if gap.direction == "bullish" and subsequent["low"].min() > gap.bottom:
            result.append(gap)
        elif gap.direction == "bearish" and subsequent["high"].max() < gap.top:
            result.append(gap)
    return result


def analyze_market_structure(df: pd.DataFrame) -> MarketStructure:
    """Runs all structure detectors over an OHLC DataFrame and returns a
    single snapshot describing trend, S/R, BOS/CHoCH, liquidity sweeps,
    order blocks and fair value gaps as of the latest candle.
    """
    if len(df) < (2 * SWING_LOOKBACK + 5):
        return MarketStructure(trend="ranging")

    highs, lows = _swing_points(df)
    latest = df.iloc[-1]
    latest_close = float(latest["close"])

    # --- trend: compare the last two swing highs and last two swing lows ---
    trend = "ranging"
    if len(highs) >= 2 and len(lows) >= 2:
        higher_highs = highs[-1][1] > highs[-2][1]
        higher_lows = lows[-1][1] > lows[-2][1]
        lower_highs = highs[-1][1] < highs[-2][1]
        lower_lows = lows[-1][1] < lows[-2][1]
        if higher_highs and higher_lows:
            trend = "uptrend"
        elif lower_highs and lower_lows:
            trend = "downtrend"

    # --- support/resistance from recent swing points ---
    resistance_levels = sorted({round(price, 5) for _, price in highs[-6:]}, reverse=True)
    support_levels = sorted({round(price, 5) for _, price in lows[-6:]}, reverse=True)
    resistance_above = [lvl for lvl in resistance_levels if lvl > latest_close]
    support_below = [lvl for lvl in support_levels if lvl < latest_close]
    nearest_resistance = min(resistance_above) if resistance_above else (resistance_levels[0] if resistance_levels else None)
    nearest_support = max(support_below) if support_below else (support_levels[-1] if support_levels else None)

    # --- BOS / CHoCH: does the latest close break the last relevant swing? ---
    bos: str | None = None
    choch: str | None = None
    last_swing_high = highs[-1][1] if highs else None
    last_swing_low = lows[-1][1] if lows else None

    if trend == "uptrend" and last_swing_high is not None and latest_close > last_swing_high:
        bos = "bullish"
    elif trend == "downtrend" and last_swing_low is not None and latest_close < last_swing_low:
        bos = "bearish"
    elif trend == "uptrend" and last_swing_low is not None and latest_close < last_swing_low:
        choch = "bearish"
    elif trend == "downtrend" and last_swing_high is not None and latest_close > last_swing_high:
        choch = "bullish"

    # --- liquidity sweep: latest candle wicks through a swing point then rejects ---
    liquidity_sweep: str | None = None
    if last_swing_high is not None and latest["high"] > last_swing_high and latest_close < last_swing_high:
        liquidity_sweep = "bearish"  # swept buy-side liquidity above the high, then rejected down
    elif last_swing_low is not None and latest["low"] < last_swing_low and latest_close > last_swing_low:
        liquidity_sweep = "bullish"  # swept sell-side liquidity below the low, then rejected up

    order_blocks = _detect_order_blocks(df)
    fair_value_gaps = _detect_fair_value_gaps(df)

    return MarketStructure(
        trend=trend,
        support_levels=support_levels,
        resistance_levels=resistance_levels,
        nearest_support=nearest_support,
        nearest_resistance=nearest_resistance,
        bos=bos,
        choch=choch,
        liquidity_sweep=liquidity_sweep,
        order_blocks=order_blocks,
        fair_value_gaps=fair_value_gaps,
    )
