"""Combines indicators, candlestick patterns, and market-structure (SMC-style)
analysis into a single BUY/SELL trading signal — never both at once, and only
when enough independent confirmations agree.

Confluence checks (each casts at most one bullish or bearish vote):
  EMA 20/50/200 stack, RSI, MACD, ADX +DI/-DI, VWAP, Bollinger Bands,
  SuperTrend, Stochastic RSI, Support/Resistance reaction, Market structure
  trend, Volume, Momentum (ROC), Candlestick patterns, Break of Structure,
  Change of Character, Liquidity Sweep, Order Blocks, Fair Value Gap.

ATR is used as a volatility/risk gauge rather than a directional vote.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

from src.analysis.market_structure import MarketStructure, analyze_market_structure
from src.config import IndicatorConfig, SignalConfig
from src.indicators import adx, atr, bollinger_bands, ema, macd, rsi, stoch_rsi, supertrend, vwap
from src.patterns.candlestick import PatternMatch, detect_patterns

NO_HIGH_CONFIDENCE_TRADE = "NO HIGH CONFIDENCE TRADE"

# How many recent candles to average for a "typical" candle range/volume,
# used by the momentum and volume confluence checks.
LOOKBACK_WINDOW = 10


@dataclass
class IndicatorSnapshot:
    close: float
    rsi: float
    ema_fast: float  # EMA 20
    ema_slow: float  # EMA 50
    ema_long: float  # EMA 200
    macd_line: float
    macd_signal: float
    macd_histogram: float
    bb_upper: float
    bb_middle: float
    bb_lower: float
    bb_bandwidth: float
    atr: float
    adx: float
    plus_di: float
    minus_di: float
    vwap: float
    supertrend_line: float
    supertrend_direction: int
    stoch_rsi_k: float
    stoch_rsi_d: float


@dataclass
class Signal:
    symbol: str
    direction: str  # "BUY" | "SELL" | "NONE"
    confidence: float  # 0-100
    reasons: list[str] = field(default_factory=list)
    patterns: list[PatternMatch] = field(default_factory=list)
    snapshot: IndicatorSnapshot | None = None
    structure: MarketStructure | None = None

    # Return contract requested for the dashboard/Telegram surfaces.
    status: str = "NO_TRADE"  # "SIGNAL" | "NO_TRADE"
    message: str | None = None
    current_price: float | None = None
    entry: float | None = None
    trend: str | None = None
    risk: str | None = None
    next_candle: str | None = None

    def summary_lines(self) -> list[str]:
        """Human-readable rendering of the full return contract, for surfaces
        (Telegram, dashboard) that only carry free-text fields.
        """
        lines = [
            f"Signal: {self.direction if self.status == 'SIGNAL' else NO_HIGH_CONFIDENCE_TRADE}",
            f"Confidence: {self.confidence:.0f}%",
        ]
        if self.current_price is not None:
            lines.append(f"Current Price: {self.current_price:.5f}")
        if self.entry is not None:
            lines.append(f"Entry: {self.entry:.5f}")
        if self.trend:
            lines.append(f"Trend: {self.trend}")
        if self.risk:
            lines.append(f"Risk: {self.risk}")
        if self.next_candle:
            lines.append(f"Next Candle: {self.next_candle}")
        return lines


def compute_indicators(df: pd.DataFrame, cfg: IndicatorConfig) -> pd.DataFrame:
    """Attach every indicator column used by the signal engine to a copy of
    the OHLCV DataFrame.
    """
    out = df.copy()
    out["rsi"] = rsi(out["close"], cfg.rsi_period)
    out["ema_fast"] = ema(out["close"], cfg.ema_fast_period)
    out["ema_slow"] = ema(out["close"], cfg.ema_slow_period)
    out["ema_long"] = ema(out["close"], cfg.ema_long_period)

    macd_df = macd(out["close"], cfg.macd_fast_period, cfg.macd_slow_period, cfg.macd_signal_period)
    out["macd"] = macd_df["macd"]
    out["macd_signal"] = macd_df["signal"]
    out["macd_histogram"] = macd_df["histogram"]

    bb_df = bollinger_bands(out["close"], cfg.bollinger_period, cfg.bollinger_std_dev)
    out["bb_upper"] = bb_df["upper"]
    out["bb_middle"] = bb_df["middle"]
    out["bb_lower"] = bb_df["lower"]
    out["bb_bandwidth"] = bb_df["bandwidth"]

    out["atr"] = atr(out["high"], out["low"], out["close"], cfg.atr_period)

    adx_df = adx(out["high"], out["low"], out["close"], cfg.adx_period)
    out["adx"] = adx_df["adx"]
    out["plus_di"] = adx_df["plus_di"]
    out["minus_di"] = adx_df["minus_di"]

    out["vwap"] = vwap(out["high"], out["low"], out["close"], out["volume"])

    st_df = supertrend(out["high"], out["low"], out["close"], cfg.supertrend_period, cfg.supertrend_multiplier)
    out["supertrend_line"] = st_df["line"]
    out["supertrend_direction"] = st_df["direction"]

    stoch_df = stoch_rsi(out["rsi"], cfg.stoch_rsi_period, cfg.stoch_rsi_k_period, cfg.stoch_rsi_d_period)
    out["stoch_rsi_k"] = stoch_df["k"]
    out["stoch_rsi_d"] = stoch_df["d"]

    return out


def _snapshot(row: pd.Series) -> IndicatorSnapshot:
    return IndicatorSnapshot(
        close=float(row["close"]),
        rsi=float(row["rsi"]),
        ema_fast=float(row["ema_fast"]),
        ema_slow=float(row["ema_slow"]),
        ema_long=float(row["ema_long"]),
        macd_line=float(row["macd"]),
        macd_signal=float(row["macd_signal"]),
        macd_histogram=float(row["macd_histogram"]),
        bb_upper=float(row["bb_upper"]),
        bb_middle=float(row["bb_middle"]),
        bb_lower=float(row["bb_lower"]),
        bb_bandwidth=float(row["bb_bandwidth"]),
        atr=float(row["atr"]),
        adx=float(row["adx"]) if pd.notna(row["adx"]) else 0.0,
        plus_di=float(row["plus_di"]) if pd.notna(row["plus_di"]) else 0.0,
        minus_di=float(row["minus_di"]) if pd.notna(row["minus_di"]) else 0.0,
        vwap=float(row["vwap"]) if pd.notna(row["vwap"]) else float("nan"),
        supertrend_line=float(row["supertrend_line"]) if pd.notna(row["supertrend_line"]) else float("nan"),
        supertrend_direction=int(row["supertrend_direction"]) if pd.notna(row["supertrend_direction"]) else 0,
        stoch_rsi_k=float(row["stoch_rsi_k"]) if pd.notna(row["stoch_rsi_k"]) else float("nan"),
        stoch_rsi_d=float(row["stoch_rsi_d"]) if pd.notna(row["stoch_rsi_d"]) else float("nan"),
    )


def _vote(bullish: bool, bearish: bool, reason: str, bull_reasons: list[str], bear_reasons: list[str]) -> int:
    """Returns +1/-1/0 and appends the reason to the matching list. Exactly one
    of `bullish`/`bearish` should be true for a decisive vote.
    """
    if bullish and not bearish:
        bull_reasons.append(reason)
        return 1
    if bearish and not bullish:
        bear_reasons.append(reason)
        return -1
    return 0


def _no_trade(symbol: str, message: str, snapshot: IndicatorSnapshot | None, patterns: list[PatternMatch], structure: MarketStructure | None, confidence: float = 0.0) -> Signal:
    return Signal(
        symbol=symbol,
        direction="NONE",
        confidence=confidence,
        reasons=[message],
        patterns=patterns,
        snapshot=snapshot,
        structure=structure,
        status="NO_TRADE",
        message=message,
        current_price=snapshot.close if snapshot else None,
        trend=structure.trend if structure else None,
    )


def evaluate_signal(symbol: str, df_with_indicators: pd.DataFrame, ind_cfg: IndicatorConfig, sig_cfg: SignalConfig) -> Signal:
    """Score the latest candle across every confluence check into a single
    BUY, SELL, or NONE signal with a 0-100 confidence. Never returns both a
    BUY and a SELL — ties or insufficient agreement always resolve to NONE.
    """
    latest = df_with_indicators.iloc[-1]
    required_cols = [
        "rsi", "ema_fast", "ema_slow", "ema_long", "macd", "macd_signal",
        "bb_upper", "bb_lower", "atr", "adx", "supertrend_direction",
    ]
    if latest[required_cols].isna().any():
        return _no_trade(symbol, "Insufficient warm-up data for this pair/timeframe yet", None, [], None)

    patterns = detect_patterns(df_with_indicators.tail(5))
    structure = analyze_market_structure(df_with_indicators)
    snapshot = _snapshot(latest)
    close = snapshot.close

    bull_reasons: list[str] = []
    bear_reasons: list[str] = []
    applicable = 0  # denominator: number of checks that were able to vote (not skipped for missing data)

    def cast(bullish: bool, bearish: bool, reason: str) -> None:
        nonlocal applicable
        applicable += 1
        _vote(bullish, bearish, reason, bull_reasons, bear_reasons)

    # 1. EMA 20 vs EMA 50 (short/medium trend)
    cast(snapshot.ema_fast > snapshot.ema_slow, snapshot.ema_fast < snapshot.ema_slow, "EMA20 above EMA50 (short-term uptrend)" if snapshot.ema_fast > snapshot.ema_slow else "EMA20 below EMA50 (short-term downtrend)")

    # 2. EMA 50 vs EMA 200 (major trend)
    cast(snapshot.ema_slow > snapshot.ema_long, snapshot.ema_slow < snapshot.ema_long, "EMA50 above EMA200 (bullish regime)" if snapshot.ema_slow > snapshot.ema_long else "EMA50 below EMA200 (bearish regime)")

    # 3. Price vs EMA 200 (major trend filter)
    cast(close > snapshot.ema_long, close < snapshot.ema_long, "Price above EMA200" if close > snapshot.ema_long else "Price below EMA200")

    # 4. RSI (extremes = reversal signal, otherwise midline bias)
    if snapshot.rsi <= ind_cfg.rsi_oversold:
        cast(True, False, f"RSI oversold ({snapshot.rsi:.1f})")
    elif snapshot.rsi >= ind_cfg.rsi_overbought:
        cast(False, True, f"RSI overbought ({snapshot.rsi:.1f})")
    else:
        cast(snapshot.rsi > 50, snapshot.rsi < 50, f"RSI {'above' if snapshot.rsi > 50 else 'below'} midline ({snapshot.rsi:.1f})")

    # 5. MACD crossover + histogram
    macd_bull = snapshot.macd_line > snapshot.macd_signal and snapshot.macd_histogram > 0
    macd_bear = snapshot.macd_line < snapshot.macd_signal and snapshot.macd_histogram < 0
    cast(macd_bull, macd_bear, "MACD bullish crossover" if macd_bull else "MACD bearish crossover")

    # 6. ADX + Directional Index — only votes when the market is actually trending
    if snapshot.adx >= ind_cfg.adx_trend_threshold:
        cast(snapshot.plus_di > snapshot.minus_di, snapshot.plus_di < snapshot.minus_di, f"ADX {snapshot.adx:.0f} trending, +DI {'>' if snapshot.plus_di > snapshot.minus_di else '<'} -DI")

    # 7. VWAP (price above/below session VWAP), only when volume data exists
    if pd.notna(snapshot.vwap):
        cast(close > snapshot.vwap, close < snapshot.vwap, "Price above VWAP" if close > snapshot.vwap else "Price below VWAP")

    # 8. Bollinger Bands mean-reversion at the extremes
    if close <= snapshot.bb_lower:
        cast(True, False, "Price at/below lower Bollinger Band")
    elif close >= snapshot.bb_upper:
        cast(False, True, "Price at/above upper Bollinger Band")
    # else: price inside the bands — no directional read, not counted

    # 9. SuperTrend direction flag
    cast(snapshot.supertrend_direction > 0, snapshot.supertrend_direction < 0, "SuperTrend bullish" if snapshot.supertrend_direction > 0 else "SuperTrend bearish")

    # 10. Stochastic RSI (oversold/overbought turn)
    if pd.notna(snapshot.stoch_rsi_k):
        if snapshot.stoch_rsi_k <= ind_cfg.stoch_rsi_oversold:
            cast(True, False, f"Stochastic RSI oversold ({snapshot.stoch_rsi_k:.0f})")
        elif snapshot.stoch_rsi_k >= ind_cfg.stoch_rsi_overbought:
            cast(False, True, f"Stochastic RSI overbought ({snapshot.stoch_rsi_k:.0f})")

    # 11/12. Support & Resistance reaction (price near a recent S/R level)
    if structure.nearest_support is not None:
        distance = abs(close - structure.nearest_support) / max(close, 1e-9)
        if distance <= 0.0015:
            cast(True, False, f"Price reacting off support ({structure.nearest_support:.5f})")
    if structure.nearest_resistance is not None:
        distance = abs(close - structure.nearest_resistance) / max(close, 1e-9)
        if distance <= 0.0015:
            cast(False, True, f"Price rejecting resistance ({structure.nearest_resistance:.5f})")

    # 13. Market structure trend (HH/HL vs LH/LL)
    if structure.trend != "ranging":
        cast(structure.trend == "uptrend", structure.trend == "downtrend", f"Market structure: {structure.trend}")

    # 14. Volume confirmation (skipped entirely when the pair has no volume data)
    volume_window = df_with_indicators["volume"].tail(LOOKBACK_WINDOW)
    if volume_window.notna().any() and volume_window.sum() > 0:
        avg_volume = volume_window.iloc[:-1].mean()
        latest_volume = float(latest["volume"]) if pd.notna(latest["volume"]) else 0.0
        price_up = close > float(df_with_indicators["close"].iloc[-2])
        if pd.notna(avg_volume) and avg_volume > 0 and latest_volume > avg_volume * 1.2:
            cast(price_up, not price_up, f"Above-average volume confirming {'up' if price_up else 'down'} move")

    # 15. Momentum (rate of change over the lookback window)
    if len(df_with_indicators) > LOOKBACK_WINDOW:
        past_close = float(df_with_indicators["close"].iloc[-LOOKBACK_WINDOW])
        roc = (close - past_close) / max(past_close, 1e-9) * 100
        if abs(roc) >= 0.02:
            cast(roc > 0, roc < 0, f"Momentum {'accelerating up' if roc > 0 else 'accelerating down'} ({roc:.2f}% over {LOOKBACK_WINDOW} candles)")

    # 16. Candlestick patterns
    pattern_bullish = [p for p in patterns if p.direction == "bullish"]
    pattern_bearish = [p for p in patterns if p.direction == "bearish"]
    if pattern_bullish or pattern_bearish:
        cast(bool(pattern_bullish), bool(pattern_bearish), ", ".join(p.name for p in (pattern_bullish or pattern_bearish)) + " pattern")

    # 17. Break of Structure (trend continuation)
    if structure.bos is not None:
        cast(structure.bos == "bullish", structure.bos == "bearish", f"Break of structure ({structure.bos})")

    # 18. Change of Character (potential reversal)
    if structure.choch is not None:
        cast(structure.choch == "bullish", structure.choch == "bearish", f"Change of character ({structure.choch})")

    # 19. Liquidity sweep (stop hunt + rejection)
    if structure.liquidity_sweep is not None:
        cast(structure.liquidity_sweep == "bullish", structure.liquidity_sweep == "bearish", f"Liquidity sweep ({structure.liquidity_sweep})")

    # 20. Order blocks (reaction near a recent institutional order block zone)
    for block in structure.order_blocks:
        if block.bottom <= close <= block.top or abs(close - (block.top + block.bottom) / 2) / max(close, 1e-9) <= 0.0015:
            cast(block.direction == "bullish", block.direction == "bearish", f"Price at {block.direction} order block")

    # 21. Fair value gap (reaction near an unmitigated imbalance)
    for gap in structure.fair_value_gaps:
        if gap.bottom <= close <= gap.top:
            cast(gap.direction == "bullish", gap.direction == "bearish", f"Price inside {gap.direction} fair value gap")

    bullish_votes = len(bull_reasons)
    bearish_votes = len(bear_reasons)

    has_pattern_confirmation = bool(patterns) and (
        (bullish_votes > bearish_votes and pattern_bullish)
        or (bearish_votes > bullish_votes and pattern_bearish)
    )

    if sig_cfg.require_pattern_confirmation and not has_pattern_confirmation:
        return _no_trade(symbol, "No confirming candlestick pattern", snapshot, patterns, structure)

    if bullish_votes == bearish_votes:
        return _no_trade(symbol, "Confluence checks split evenly — no clear direction", snapshot, patterns, structure)

    direction = "BUY" if bullish_votes > bearish_votes else "SELL"
    winning_votes = max(bullish_votes, bearish_votes)
    reasons = bull_reasons if direction == "BUY" else bear_reasons

    if winning_votes < sig_cfg.min_indicator_agreement:
        return _no_trade(
            symbol,
            f"Only {winning_votes} confluence check(s) agree (need {sig_cfg.min_indicator_agreement})",
            snapshot, patterns, structure,
        )

    base_confidence = (winning_votes / max(applicable, 1)) * 100
    pattern_bonus = 8 if has_pattern_confirmation else 0
    structure_bonus = 8 if structure.bos == ("bullish" if direction == "BUY" else "bearish") else 0
    confidence = round(min(100.0, base_confidence + pattern_bonus + structure_bonus), 1)

    if confidence < sig_cfg.min_confidence:
        return _no_trade(
            symbol,
            f"{NO_HIGH_CONFIDENCE_TRADE} — confidence {confidence:.0f}% below threshold {sig_cfg.min_confidence:.0f}%",
            snapshot, patterns, structure, confidence=confidence,
        )

    # --- risk note: qualitative volatility read using ATR relative to price ---
    atr_pct = (snapshot.atr / close) * 100 if close else 0.0
    if atr_pct >= 0.25:
        risk_note = f"High volatility (ATR {atr_pct:.2f}% of price) — consider a reduced stake"
    elif atr_pct <= 0.05:
        risk_note = f"Low volatility (ATR {atr_pct:.2f}% of price) — move may stall before target"
    else:
        risk_note = f"Normal volatility (ATR {atr_pct:.2f}% of price)"

    next_candle = (
        f"Next candle bias: {'bullish continuation' if direction == 'BUY' else 'bearish continuation'} "
        f"while confluence holds ({winning_votes}/{applicable} checks agree)"
    )

    return Signal(
        symbol=symbol,
        direction=direction,
        confidence=confidence,
        reasons=reasons,
        patterns=patterns,
        snapshot=snapshot,
        structure=structure,
        status="SIGNAL",
        message=None,
        current_price=close,
        entry=close,
        trend=structure.trend,
        risk=risk_note,
        next_candle=next_candle,
    )
