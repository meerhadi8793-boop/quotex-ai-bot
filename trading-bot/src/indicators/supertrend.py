"""SuperTrend — an ATR-banded trend-following overlay.

Returns the trend line value plus a +1 (bullish/price above the line) or -1
(bearish/price below the line) direction flag for each bar. Flips happen when
price closes through the opposite band, per the standard SuperTrend rules.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from src.indicators.atr import atr


def supertrend(
    high: pd.Series,
    low: pd.Series,
    close: pd.Series,
    period: int = 10,
    multiplier: float = 3.0,
) -> pd.DataFrame:
    atr_series = atr(high, low, close, period)
    hl2 = (high + low) / 2

    basic_upper = hl2 + multiplier * atr_series
    basic_lower = hl2 - multiplier * atr_series

    n = len(close)
    atr_np = atr_series.to_numpy(dtype=float)
    bu_np = basic_upper.to_numpy(dtype=float)
    bl_np = basic_lower.to_numpy(dtype=float)
    cl_np = close.to_numpy(dtype=float)

    fu = np.full(n, np.nan)
    fl = np.full(n, np.nan)
    direction = np.ones(n, dtype=int)
    line = np.full(n, np.nan)

    for i in range(n):
        if i == 0 or np.isnan(atr_np[i - 1]):
            fu[i] = bu_np[i]
            fl[i] = bl_np[i]
            direction[i] = 1
            line[i] = fu[i]
            continue

        fu[i] = bu_np[i] if (bu_np[i] < fu[i - 1] or cl_np[i - 1] > fu[i - 1]) else fu[i - 1]
        fl[i] = bl_np[i] if (bl_np[i] > fl[i - 1] or cl_np[i - 1] < fl[i - 1]) else fl[i - 1]

        if direction[i - 1] == 1:
            direction[i] = -1 if cl_np[i] < fl[i] else 1
        else:
            direction[i] = 1 if cl_np[i] > fu[i] else -1

        line[i] = fl[i] if direction[i] == 1 else fu[i]

    return pd.DataFrame(
        {"line": line, "direction": direction},
        index=close.index,
    )
