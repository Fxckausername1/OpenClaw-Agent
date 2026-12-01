"""Underlying price bars for ATR / VWAP / EMA / opening range.

Your ThetaData plan is options-only, so bars come from free Yahoo data. If Yahoo fails
(rate limits from cloud servers happen), the bot falls back to bars it builds itself
from the ThetaData spot it samples every poll (ATR/EMA work, VWAP doesn't: no volume).
"""
from __future__ import annotations

import logging
import time as _time
from dataclasses import dataclass
from datetime import datetime, timedelta

import numpy as np
import pandas as pd

from .timeutil import ET, RTH_OPEN

log = logging.getLogger(__name__)


@dataclass
class Indicators:
    atr_5m: float | None
    atr_daily: float | None
    vwap: float | None
    ema_fast: float | None
    ema_slow: float | None
    or_high: float | None
    or_low: float | None
    or_complete: bool
    prior_high: float | None
    prior_low: float | None
    prior_close: float | None
    day_high: float | None
    day_low: float | None
    source: str
    vwap_upper: float | None = None   # VWAP + band_mult standard deviations (volume-weighted)
    vwap_lower: float | None = None
    er: float | None = None           # efficiency ratio, last er_bars bars: ~0 = chop, 1 = straight line
    last_bar: dict | None = None      # last COMPLETED intraday bar: time/open/high/low/close


def atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    """Wilder's ATR."""
    prev_close = df["Close"].shift(1)
    tr = pd.concat([df["High"] - df["Low"], (df["High"] - prev_close).abs(), (df["Low"] - prev_close).abs()],
                   axis=1).max(axis=1)
    return tr.ewm(alpha=1.0 / n, adjust=False).mean()


def session_vwap(today: pd.DataFrame) -> float | None:
    return vwap_bands(today)[0]


def vwap_bands(today: pd.DataFrame, mult: float = 1.0) -> tuple[float | None, float | None, float | None]:
    """Session VWAP and volume-weighted standard-deviation bands (same math as the Pine indicator)."""
    if today.empty or "Volume" not in today or today["Volume"].sum() <= 0:
        return None, None, None
    tp = (today["High"] + today["Low"] + today["Close"]) / 3
    v = today["Volume"]
    vw = float((tp * v).sum() / v.sum())
    var = max(float((tp * tp * v).sum() / v.sum()) - vw * vw, 0.0)
    dev = var ** 0.5
    return vw, vw + mult * dev, vw - mult * dev


def efficiency_ratio(closes: pd.Series, n: int) -> float | None:
    """Kaufman efficiency ratio: net move / total path. Low = back-and-forth (range), high = trending."""
    if len(closes) < n + 1:
        return None
    c = closes.iloc[-(n + 1):]
    path = c.diff().abs().sum()
    return float(abs(c.iloc[-1] - c.iloc[0]) / path) if path > 0 else 0.0


def compute_indicators(intraday: pd.DataFrame, daily: pd.DataFrame, spot: float, now: datetime,
                       cfg: dict, source: str) -> Indicators:
    b = cfg["bars"]
    n, fast, slow = b.get("atr_period", 14), b.get("ema_fast", 9), b.get("ema_slow", 21)
    or_min = b.get("opening_range_minutes", 15)

    atr5 = ema_f = ema_s = vwap = orh = orl = dh = dl = None
    vw_up = vw_lo = er = last_bar = None
    or_done = False
    rcfg = cfg.get("range", {})
    if intraday is not None and not intraday.empty:
        bars = intraday.copy()
        # overlay live spot on the last bar so indicators aren't stale
        bars.iloc[-1, bars.columns.get_loc("Close")] = spot
        bars.iloc[-1, bars.columns.get_loc("High")] = max(bars["High"].iloc[-1], spot)
        bars.iloc[-1, bars.columns.get_loc("Low")] = min(bars["Low"].iloc[-1], spot)
        if len(bars) > n:
            atr5 = float(atr(bars, n).iloc[-1])
        if len(bars) >= slow:
            ema_f = float(bars["Close"].ewm(span=fast, adjust=False).mean().iloc[-1])
            ema_s = float(bars["Close"].ewm(span=slow, adjust=False).mean().iloc[-1])
        today = bars[bars.index.date == now.date()]
        if not today.empty:
            vwap, vw_up, vw_lo = vwap_bands(today, rcfg.get("band_mult", 1.0))
            er = efficiency_ratio(today["Close"], rcfg.get("er_bars", 6))
            if len(today) >= 2:
                lb = today.iloc[-2]
                last_bar = {"time": today.index[-2], "open": float(lb["Open"]), "high": float(lb["High"]),
                            "low": float(lb["Low"]), "close": float(lb["Close"])}
            dh, dl = float(today["High"].max()), float(today["Low"].min())
            open_dt = datetime.combine(now.date(), RTH_OPEN, tzinfo=ET)
            or_end = open_dt + timedelta(minutes=or_min)
            orb = today[today.index < or_end]
            if not orb.empty:
                orh, orl = float(orb["High"].max()), float(orb["Low"].min())
            or_done = now >= or_end

    atr_d = ph = pl = pc = None
    if daily is not None and not daily.empty:
        d = daily[daily.index.date < now.date()]
        if len(d) > n:
            atr_d = float(atr(d, n).iloc[-1])
        if not d.empty:
            ph, pl, pc = float(d["High"].iloc[-1]), float(d["Low"].iloc[-1]), float(d["Close"].iloc[-1])

    return Indicators(atr_5m=atr5, atr_daily=atr_d, vwap=vwap, ema_fast=ema_f, ema_slow=ema_s,
                      or_high=orh, or_low=orl, or_complete=or_done, prior_high=ph, prior_low=pl,
                      prior_close=pc, day_high=dh, day_low=dl, source=source,
                      vwap_upper=vw_up, vwap_lower=vw_lo, er=er, last_bar=last_bar)


def _clean(df: pd.DataFrame) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame()
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    df = df[["Open", "High", "Low", "Close", "Volume"]].dropna()
    idx = df.index
    df.index = idx.tz_localize("UTC").tz_convert(ET) if idx.tz is None else idx.tz_convert(ET)
    return df


class YahooBars:
    """Free bars via yfinance, cached so we don't hammer Yahoo."""

    def __init__(self, interval: str = "5m", ttl_seconds: int = 55):
        self.interval = interval
        self.ttl = ttl_seconds
        self._cache: dict[tuple, tuple[float, pd.DataFrame]] = {}

    def _fetch(self, symbol: str, period: str, interval: str, ttl: int) -> pd.DataFrame:
        key = (symbol, period, interval)
        hit = self._cache.get(key)
        if hit and _time.time() - hit[0] < ttl:
            return hit[1]
        import yfinance as yf  # imported lazily so tests/mock don't need it
        df = _clean(yf.download(symbol, period=period, interval=interval, progress=False,
                                auto_adjust=False, prepost=False, threads=False))
        if df.empty:
            raise RuntimeError(f"Yahoo returned no {interval} bars for {symbol}")
        self._cache[key] = (_time.time(), df)
        return df

    def intraday(self, symbol: str) -> pd.DataFrame:
        return self._fetch(symbol, "5d", self.interval, self.ttl)

    def daily(self, symbol: str) -> pd.DataFrame:
        return self._fetch(symbol, "6mo", "1d", 3600)


class SpotBars:
    """Builds 5-minute OHLC bars from the spot prices the bot samples each poll."""

    def __init__(self, minutes: int = 5):
        self.minutes = minutes
        self.ticks: dict[str, list[tuple[datetime, float]]] = {}

    def record(self, symbol: str, ts: datetime, price: float):
        lst = self.ticks.setdefault(symbol, [])
        lst.append((ts, price))
        cutoff = ts - timedelta(days=2)
        while lst and lst[0][0] < cutoff:
            lst.pop(0)

    def intraday(self, symbol: str) -> pd.DataFrame:
        lst = self.ticks.get(symbol, [])
        if not lst:
            return pd.DataFrame()
        s = pd.Series([p for _, p in lst], index=pd.DatetimeIndex([t for t, _ in lst]))
        o = s.resample(f"{self.minutes}min").ohlc().dropna()
        o.columns = ["Open", "High", "Low", "Close"]
        o["Volume"] = 0.0
        return o

    def daily(self, symbol: str) -> pd.DataFrame:
        return pd.DataFrame()
