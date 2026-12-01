"""Fake ThetaData + fake bars so you can test changes without the terminal or market hours.

    python -m gexbot once --mock
    python -m gexbot simulate        # replays a fake trading day through the alert logic
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta

import numpy as np
import pandas as pd

from .greeks import bs_price, year_fraction
from .timeutil import ET

BASE = {"SPY": 600.0, "QQQ": 520.0, "IWM": 240.0}


def weekdays_from(d: date, n: int) -> list[date]:
    out, cur = [], d
    while len(out) < n:
        if cur.weekday() < 5:
            out.append(cur)
        cur += timedelta(days=1)
    return out


class MockTheta:
    def __init__(self, clock, seed: int = 7, range_day: bool = False):
        self.clock = clock
        self.rng = np.random.default_rng(seed)
        self.spot = dict(BASE)
        self.revert = 0.08 if range_day else 0.0   # pull back toward the open each minute = range day

    def step(self):
        for s in self.spot:
            self.spot[s] *= 1 + self.rng.normal(0, 0.0007)
            self.spot[s] += self.revert * (BASE[s] - self.spot[s])

    def _chain(self, symbol: str) -> pd.DataFrame:
        now = self.clock()
        S = self.spot[symbol]
        base = BASE[symbol]
        strikes = np.arange(round(base) - 40, round(base) + 41, 1.0)
        exps = weekdays_from(now.date(), 5)
        call_wall = np.ceil((base * 1.006) / 5) * 5
        put_wall = np.floor((base * 0.99) / 5) * 5
        rows = []
        for i, e in enumerate(exps):
            T = year_fraction([e], now, 30)[0]
            decay = 1.0 / (1 + i)
            for K in strikes:
                for right in ("C", "P"):
                    oi = 400 * np.exp(-((K - base) / 12) ** 2) * decay
                    if right == "P" and K < base:
                        oi *= 1.8
                    if right == "C" and K == call_wall:
                        oi += 9000 * decay
                    if right == "P" and K == put_wall:
                        oi += 12000 * decay
                    iv = max(0.08, 0.15 + 0.004 * max(S - K, 0) - 0.001 * max(K - S, 0))
                    px = float(bs_price(S, K, T, iv, right == "C", 0.04))
                    rows.append({"expiration": e, "strike": K, "right": right, "open_interest": int(oi) + 1,
                                 "bid": max(round(px * 0.98 - 0.01, 2), 0.0),
                                 "ask": max(round(px * 1.02 + 0.01, 2), 0.01),
                                 "implied_vol": iv, "underlying_price": S})
        return pd.DataFrame(rows)

    def iv_snapshot(self, symbol, max_dte=7, strike_range=40):
        return self._chain(symbol)[["expiration", "strike", "right", "bid", "ask", "implied_vol", "underlying_price"]]

    def open_interest(self, symbol, max_dte=7, strike_range=40):
        return self._chain(symbol)[["expiration", "strike", "right", "open_interest"]]

    def quotes(self, symbol, max_dte=7, strike_range=40):
        return self._chain(symbol)[["expiration", "strike", "right", "bid", "ask"]]

    def ping(self, symbol="SPY"):
        return True


class MockBars:
    """Prior days are generated once; today's bars are built from the mock spot as it moves."""

    def __init__(self, theta: MockTheta, clock, seed: int = 11):
        self.theta, self.clock = theta, clock
        self.rng = np.random.default_rng(seed)
        self.history: dict[str, pd.DataFrame] = {}
        self.today: dict[str, list[tuple[datetime, float]]] = {}

    def _history(self, symbol: str) -> pd.DataFrame:
        if symbol in self.history:
            return self.history[symbol]
        now = self.clock()
        S = BASE[symbol]
        days = [d for d in weekdays_from(now.date() - timedelta(days=9), 10) if d < now.date()][-4:]
        idx = []
        for d in days:
            start = datetime.combine(d, time(9, 30), tzinfo=ET)
            idx += list(pd.date_range(start, start + timedelta(hours=6, minutes=30), freq="5min", inclusive="left"))
        n = len(idx)
        close = S * np.exp(np.cumsum(self.rng.normal(0, 0.0012, n)))
        close = close / close[-1] * S
        open_ = np.r_[close[0], close[:-1]]
        wick = np.abs(self.rng.normal(0, S * 0.0006, n))
        df = pd.DataFrame({"Open": open_, "Close": close, "High": np.maximum(open_, close) + wick,
                           "Low": np.minimum(open_, close) - wick,
                           "Volume": self.rng.integers(200_000, 900_000, n).astype(float)},
                          index=pd.DatetimeIndex(idx))
        self.history[symbol] = df
        return df

    def intraday(self, symbol: str) -> pd.DataFrame:
        now = self.clock()
        ticks = self.today.setdefault(symbol, [])
        ticks.append((now, self.theta.spot[symbol]))
        hist = self._history(symbol)
        s = pd.Series([p for _, p in ticks], index=pd.DatetimeIndex([t for t, _ in ticks]))
        today = s.resample("5min").ohlc().dropna()
        today.columns = ["Open", "High", "Low", "Close"]
        today["Volume"] = 500_000.0
        return pd.concat([hist, today])

    def daily(self, symbol: str) -> pd.DataFrame:
        now = self.clock()
        S = BASE[symbol]
        days = [d for d in pd.bdate_range(now.date() - timedelta(days=200), now.date())][-120:]
        r = np.random.default_rng(hash(symbol) % 1000)
        close = S * np.exp(np.cumsum(r.normal(0, 0.009, len(days))))
        close = close / close[-1] * S
        rng = S * np.abs(r.normal(0.008, 0.003, len(days)))
        return pd.DataFrame({"Open": close, "High": close + rng / 2, "Low": close - rng / 2, "Close": close,
                             "Volume": 5e7}, index=pd.DatetimeIndex(days).tz_localize(ET))


def mock_now() -> datetime:
    """A weekday at 11:00 ET so mock runs always look like market hours."""
    d = datetime.now(tz=ET).date()
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return datetime.combine(d, time(11, 0), tzinfo=ET)
