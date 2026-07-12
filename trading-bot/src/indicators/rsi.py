"""Relative Strength Index (Wilder's smoothing)."""
from __future__ import annotations

import pandas as pd


def rsi(close: pd.Series, period: int = 14) -> pd.Series:
    delta = close.diff()

    gain = delta.clip(lower=0.0)
    loss = -delta.clip(upper=0.0)

    # Wilder's smoothing == an EMA with alpha = 1/period.
    avg_gain = gain.ewm(alpha=1 / period, min_periods=period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / period, min_periods=period, adjust=False).mean()

    rs = avg_gain / avg_loss.replace(0.0, pd.NA)
    result = 100 - (100 / (1 + rs))
    # Where avg_loss is 0 and avg_gain > 0, RSI is 100 (all gains, no losses).
    # Use isna() guard so that NaN avg_loss entries (insufficient warm-up data)
    # stay NaN instead of being incorrectly forced to 100.
    result = result.where(avg_loss.isna() | (avg_loss != 0), 100.0)
    return result.astype(float)
