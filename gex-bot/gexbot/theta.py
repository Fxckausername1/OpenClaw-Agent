"""Client for the Theta Terminal v3 local REST API (http://127.0.0.1:25503/v3).

Works on Options Standard with no stock subscription:
  - /option/snapshot/greeks/implied_volatility  -> bid, ask, implied_vol, underlying_price (Standard/Pro)
  - /option/snapshot/open_interest              -> open_interest (Value+)
  - /option/snapshot/quote                      -> bid/ask fallback if the IV endpoint isn't available
"""
from __future__ import annotations

import io
import logging

import pandas as pd
import requests

log = logging.getLogger(__name__)

NO_DATA_STATUS = {204, 472}  # ThetaData uses 472 for "no data"


class ThetaError(RuntimeError):
    pass


class ThetaClient:
    def __init__(self, base_url: str = "http://127.0.0.1:25503/v3", timeout: float = 20):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.session = requests.Session()

    # ---- low level -------------------------------------------------------
    def get(self, path: str, **params) -> pd.DataFrame:
        params = {k: v for k, v in params.items() if v is not None}
        params.setdefault("format", "json")
        url = f"{self.base_url}/{path.lstrip('/')}"
        try:
            r = self.session.get(url, params=params, timeout=self.timeout)
        except requests.RequestException as e:
            raise ThetaError(f"Theta Terminal not reachable at {self.base_url} ({e.__class__.__name__}). "
                             "Is it running?") from e
        if r.status_code in NO_DATA_STATUS:
            return pd.DataFrame()
        if r.status_code >= 400:
            raise ThetaError(f"{path} -> HTTP {r.status_code}: {r.text[:200]}")
        return _parse(r)

    # ---- endpoints -------------------------------------------------------
    def iv_snapshot(self, symbol: str, max_dte: int | None = 7, strike_range: int | None = 40) -> pd.DataFrame:
        df = self.get("option/snapshot/greeks/implied_volatility", symbol=symbol, expiration="*",
                      max_dte=max_dte, strike_range=strike_range)
        return normalize_contracts(df)

    def open_interest(self, symbol: str, max_dte: int | None = 7, strike_range: int | None = 40) -> pd.DataFrame:
        df = self.get("option/snapshot/open_interest", symbol=symbol, expiration="*",
                      max_dte=max_dte, strike_range=strike_range)
        return normalize_contracts(df)

    def quotes(self, symbol: str, max_dte: int | None = 7, strike_range: int | None = 40) -> pd.DataFrame:
        df = self.get("option/snapshot/quote", symbol=symbol, expiration="*",
                      max_dte=max_dte, strike_range=strike_range)
        return normalize_contracts(df)

    def ping(self, symbol: str = "SPY") -> bool:
        self.get("option/list/expirations", symbol=symbol)
        return True


def _parse(r: requests.Response) -> pd.DataFrame:
    text = r.text.strip()
    if not text:
        return pd.DataFrame()
    try:
        data = r.json()
    except ValueError:
        # csv or ndjson
        if text.startswith("{"):
            return pd.read_json(io.StringIO(text), lines=True)
        return pd.read_csv(io.StringIO(text))
    if isinstance(data, list):
        return pd.DataFrame(data)
    if isinstance(data, dict):
        # v2-style {"header": {"format": [...]}, "response": [[...], ...]}
        rows = data.get("response", data.get("data", []))
        fmt = (data.get("header") or {}).get("format")
        if fmt and rows and isinstance(rows[0], list):
            return pd.DataFrame(rows, columns=fmt)
        return pd.DataFrame(rows)
    return pd.DataFrame()


def normalize_contracts(df: pd.DataFrame) -> pd.DataFrame:
    """Standard column types: expiration=date, strike=float dollars, right='C'/'P'."""
    if df.empty:
        return df
    df = df.copy()
    df.columns = [str(c).lower() for c in df.columns]
    if "expiration" in df:
        df["expiration"] = pd.to_datetime(df["expiration"].astype(str), format="mixed").dt.date
    if "strike" in df:
        df["strike"] = pd.to_numeric(df["strike"], errors="coerce")
        # v2 sent strikes in 1/10th cents; v3 sends dollars
        if df["strike"].median() > 100000:
            df["strike"] = df["strike"] / 1000.0
    if "right" in df:
        df["right"] = df["right"].astype(str).str.upper().str[0]
    for col in ("bid", "ask", "implied_vol", "underlying_price", "open_interest"):
        if col in df:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    return df
