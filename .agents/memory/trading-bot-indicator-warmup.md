---
name: Indicator warm-up vs candle lookback
description: Why adding a long-period indicator (e.g. EMA200) to a signal engine requires bumping the candle fetch window, or the indicator silently never fires.
---

When a signal/indicator engine fetches a fixed number of historical candles per
cycle (e.g. `candles_lookback: 150`), adding any indicator with a longer
period than that window (EMA200, a 200-period ADX/ATR variant, etc.) leaves
that column NaN forever — pandas `ewm(..., min_periods=N)` / `rolling(N)`
never produce a value until N rows exist.

**Why:** This fails silently. There's no exception — the engine just always
routes to a "no trade" / "insufficient warm-up data" branch (or, worse, if the
gating check isn't updated too, it can raise/crash on a NaN comparison). It's
easy to add a new long-period indicator and forget the fetch-window and
gating-check both need to grow with it.

**How to apply:** Whenever adding an indicator, take the max of all indicator
periods used by the engine, add a buffer (e.g. +20 bars for downstream
structure/lookback logic), and use that as both the historical-candle fetch
size and the "do we have enough data yet" gate before evaluating a signal.
Don't hardcode the gate to just the previously-longest indicator.
