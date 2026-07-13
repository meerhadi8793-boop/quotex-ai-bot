"""Thin client for the TwelveData REST API — fetches OHLC candles as a DataFrame."""
from __future__ import annotations

import pandas as pd
import requests

from src.utils.logger import get_logger

logger = get_logger(__name__)

BASE_URL = "https://api.twelvedata.com"


class TwelveDataError(RuntimeError):
    """Raised when TwelveData returns an error payload or an unexpected shape."""


class TwelveDataRateLimitError(TwelveDataError):
    """Raised specifically when TwelveData returns HTTP 429 Too Many Requests.

    Callers that want to distinguish rate-limit exhaustion from general
    network/API failures should catch this subclass first.
    """


def _check_rate_limit(response: requests.Response, context: str) -> None:
    """Raise TwelveDataRateLimitError if the response is a 429."""
    if response.status_code == 429:
        raise TwelveDataRateLimitError(
            f"TwelveData rate limit exceeded (429) while {context}. "
            "Reduce request frequency or upgrade your plan."
        )


class TwelveDataClient:
    def __init__(self, api_key: str, timeout_seconds: int = 15):
        self._api_key = api_key
        self._timeout = timeout_seconds
        self._session = requests.Session()

    def get_candles(self, symbol: str, interval: str, output_size: int = 150) -> pd.DataFrame:
        """Fetch recent candles for a symbol.

        Returns a DataFrame indexed by datetime (ascending, oldest first) with
        columns: open, high, low, close, volume (volume may be NaN for FX pairs).

        Raises TwelveDataRateLimitError on HTTP 429 so callers can apply
        back-off logic rather than retrying immediately.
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
            _check_rate_limit(response, f"fetching candles for {symbol}")
            response.raise_for_status()
            payload = response.json()
        except TwelveDataRateLimitError:
            raise  # preserve the specific subclass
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
            _check_rate_limit(response, f"fetching price for {symbol}")
            response.raise_for_status()
            payload = response.json()
        except TwelveDataRateLimitError:
            raise
        except requests.RequestException as exc:
            raise TwelveDataError(f"Network error fetching price for {symbol}: {exc}") from exc

        if "price" not in payload:
            raise TwelveDataError(f"Unexpected price payload for {symbol}: {payload}")
        return float(payload["price"])

    def get_batch_prices(self, symbols: list[str]) -> dict[str, float]:
        """Fetch real-time prices for multiple symbols in a single API call.

        TwelveData charges one API credit *per symbol* in the batch, so
        N symbols cost N credits — not 1.  With 3 symbols and a free-tier cap
        of 8 credits/minute, callers should limit pre-close passes to 2 per
        bar (2 × 3 = 6 credits, leaving 2 credits headroom for Analyze clicks).

        Response shapes:
          1 symbol  →  {"price": "1.08"}
          N symbols →  {"EUR/USD": {"price": "1.08"}, "GBP/USD": {"price": "1.25"}, ...}

        Returns a dict of {symbol: price} for all symbols that returned a valid
        price.  Missing or errored symbols are silently omitted so callers can
        continue with partial data rather than aborting the whole pre-close pass.

        Raises TwelveDataRateLimitError on HTTP 429 so callers can stop
        pre-close passes immediately rather than retrying into the same limit.
        """
        if not symbols:
            return {}

        params = {"symbol": ",".join(symbols), "apikey": self._api_key}
        try:
            # Short timeout — this is a latency-sensitive pre-close call.
            response = self._session.get(f"{BASE_URL}/price", params=params, timeout=5)
            _check_rate_limit(response, f"fetching batch prices for {symbols}")
            response.raise_for_status()
            payload = response.json()
        except TwelveDataRateLimitError:
            raise  # preserve the specific subclass
        except requests.RequestException as exc:
            raise TwelveDataError(f"Network error fetching batch prices: {exc}") from exc

        if not isinstance(payload, dict):
            raise TwelveDataError(f"Unexpected batch price payload: {payload!r}")

        # Single-symbol shortcut: {"price": "1.08345"}
        if "price" in payload and len(symbols) == 1:
            try:
                return {symbols[0]: float(payload["price"])}
            except (ValueError, TypeError):
                return {}

        # Multi-symbol: {"EUR/USD": {"price": "..."}, ...}
        # Some symbols may have {"code": 400, "message": "..."} error entries — skip them.
        result: dict[str, float] = {}
        for sym, data in payload.items():
            if isinstance(data, dict) and "price" in data:
                try:
                    result[sym] = float(data["price"])
                except (ValueError, TypeError):
                    pass
        return result
