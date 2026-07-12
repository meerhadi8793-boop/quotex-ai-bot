"""Stochastic RSI — a stochastic oscillator applied to RSI instead of price,
more sensitive to short-term overbought/oversold turns than plain RSI.
"""
from __future__ import annotations

import pandas as pd


def stoch_rsi(rsi_series: pd.Series, period: int = 14, k_period: int = 3, d_period: int = 3) -> pd.DataFrame:
    rsi_min = rsi_series.rolling(window=period, min_periods=period).min()
    rsi_max = rsi_series.rolling(window=period, min_periods=period).max()
    raw = (rsi_series - rsi_min) / (rsi_max - rsi_min).replace(0.0, pd.NA) * 100

    k = raw.rolling(window=k_period, min_periods=k_period).mean()
    d = k.rolling(window=d_period, min_periods=d_period).mean()

    return pd.DataFrame({"k": k, "d": d})
