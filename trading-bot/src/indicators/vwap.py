"""Volume Weighted Average Price, reset each calendar day (session VWAP).

Falls back gracefully when volume data isn't available (common for FX pairs
on TwelveData) — callers should treat an all-NaN result as "not applicable"
rather than an error.
"""
from __future__ import annotations

import pandas as pd


def vwap(high: pd.Series, low: pd.Series, close: pd.Series, volume: pd.Series) -> pd.Series:
    if volume.isna().all() or (volume.fillna(0) == 0).all():
        return pd.Series(float("nan"), index=close.index)

    typical_price = (high + low + close) / 3
    session = close.index.normalize() if hasattr(close.index, "normalize") else pd.Series(0, index=close.index)

    pv = typical_price * volume.fillna(0)
    cum_pv = pv.groupby(session).cumsum()
    cum_vol = volume.fillna(0).groupby(session).cumsum()

    return cum_pv / cum_vol.replace(0.0, pd.NA)
