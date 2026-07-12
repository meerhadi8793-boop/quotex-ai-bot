"""Thin client for the TwelveData REST API — fetches OHLC candles as a DataFrame."""
from __future__ import annotations

import pandas as pd
import requests

from src.utils.logger import get_logger

logger = get_logger(__name__)

BASE_URL = "https://api.twelvedata.com"


class TwelveDataError(RuntimeError):
    """Raised when TwelveData returns an error payload or an unexpected shape."""


class TwelveDataClient:
    def __init__(self, api_key: str, timeout_seconds: int = 15):
        self._api_key = api_key
        self._timeout = timeout_seconds
        self._session = requests.Session()

    def get_candles(self, symbol: str, interval: str, output_size: int = 150) -> pd.DataFrame:
        """Fetch recent candles for a symbol.

        Returns a DataFrame indexed by datetime (ascending, oldest first) with
        columns: open, high, low, close, volume (volume may be NaN for FX pairs).
        """
        params = {
            "symbol": symbol,
            "interval": interval,
            "outputsize": output_size,
            "apikey": self._api_key,
            "order": "ASC",
        }
        try:
            response = self._session.get(f"{BASE_URL}/time_series", params=params, timeout=self._timeout)
            response.raise_for_status()
            payload = response.json()
        except requests.RequestException as exc:
            raise TwelveDataError(f"Network error fetching {symbol}: {exc}") from exc

        if isinstance(payload, dict) and payload.get("status") == "error":
            raise TwelveDataError(f"TwelveData error for {symbol}: {payload.get('message', payload)}")

        values = payload.get("values") if isinstance(payload, dict) else None
        if not values:
            raise TwelveDataError(f"No candle data returned for {symbol} ({interval})")

        df = pd.DataFrame(values)
        df["datetime"] = pd.to_datetime(df["datetime"])
        for col in ("open", "high", "low", "close", "volume"):
            if col in df.columns:
                df[col] = pd.to_numeric(df[col], errors="coerce")
            else:
                df[col] = float("nan")

        df = df.sort_values("datetime").reset_index(drop=True)
        df = df.set_index("datetime")
        return df[["open", "high", "low", "close", "volume"]]

    def get_quote_price(self, symbol: str) -> float:
        """Fetch the latest real-time price for a symbol (used for freshness checks)."""
        params = {"symbol": symbol, "apikey": self._api_key}
        try:
            response = self._session.get(f"{BASE_URL}/price", params=params, timeout=self._timeout)
            response.raise_for_status()
            payload = response.json()
        except requests.RequestException as exc:
            raise TwelveDataError(f"Network error fetching price for {symbol}: {exc}") from exc

        if "price" not in payload:
            raise TwelveDataError(f"Unexpected price payload for {symbol}: {payload}")
        return float(payload["price"])
