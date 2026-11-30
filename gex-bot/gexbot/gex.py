"""Gamma exposure (GEX) and the levels scalpers watch.

Convention (same as most GEX dashboards): dealers are long calls / short puts, so
call GEX counts positive and put GEX counts negative. Units are dollars of dealer
delta-hedging per 1% move in the underlying.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .chain import Chain
from .greeks import bs_gamma


@dataclass
class GexLevels:
    net_gex: float                 # $ per 1% move, all expirations pulled
    net_gex_0dte: float
    regime: str                    # "positive" / "negative"
    flip: float | None             # zero-gamma level
    call_wall: float | None
    put_wall: float | None
    call_wall_0dte: float | None
    put_wall_0dte: float | None
    magnet: float | None           # strike with the most total gamma
    expected_move: float | None    # nearest-expiry ATM straddle
    em_expiry: str | None
    by_strike: pd.DataFrame = field(repr=False, default_factory=pd.DataFrame)


def contract_gex(df: pd.DataFrame, spot: float, rate: float = 0.0) -> np.ndarray:
    gamma = bs_gamma(spot, df["strike"].values, df["T"].values, df["iv"].values, rate)
    sign = np.where(df["right"].values == "C", 1.0, -1.0)
    return sign * gamma * df["open_interest"].values * 100.0 * spot**2 * 0.01


def total_gex_at(df: pd.DataFrame, spots: np.ndarray, rate: float = 0.0) -> np.ndarray:
    """Total GEX if spot were each value in `spots` (IVs held fixed). One matrix op, no loop."""
    S = np.asarray(spots, dtype=float)[:, None]
    K, T, iv = df["strike"].values[None, :], df["T"].values[None, :], df["iv"].values[None, :]
    gamma = bs_gamma(S, K, T, iv, rate)
    sign = np.where(df["right"].values == "C", 1.0, -1.0)[None, :]
    oi = df["open_interest"].values[None, :]
    return (sign * gamma * oi * 100.0 * S**2 * 0.01).sum(axis=1)


def find_flip(df: pd.DataFrame, spot: float, pct: float = 5.0, rate: float = 0.0, steps: int = 241) -> float | None:
    """Zero-gamma level: where total GEX changes sign, closest to spot."""
    if df.empty:
        return None
    grid = np.linspace(spot * (1 - pct / 100), spot * (1 + pct / 100), steps)
    tot = total_gex_at(df, grid, rate)
    signs = np.sign(tot)
    crossings = np.where(np.diff(signs) != 0)[0]
    if len(crossings) == 0:
        return None
    flips = []
    for i in crossings:
        x0, x1, y0, y1 = grid[i], grid[i + 1], tot[i], tot[i + 1]
        flips.append(x0 - y0 * (x1 - x0) / (y1 - y0))
    return float(min(flips, key=lambda f: abs(f - spot)))


def expected_move(df: pd.DataFrame, spot: float) -> tuple[float | None, str | None]:
    """Nearest-expiry ATM straddle mid ~ market's expected move through that expiry."""
    q = df[np.isfinite(df["mid"])] if "mid" in df else pd.DataFrame()
    if q.empty:
        return None, None
    exp = q["expiration"].min()
    near = q[q["expiration"] == exp]
    piv = near.pivot_table(index="strike", columns="right", values="mid", aggfunc="first").dropna()
    if piv.empty or "C" not in piv or "P" not in piv:
        return None, None
    atm = piv.index[np.argmin(np.abs(piv.index.values - spot))]
    return float(piv.loc[atm, "C"] + piv.loc[atm, "P"]), str(exp)


def wall_gex(df: pd.DataFrame, rate: float = 0.0) -> np.ndarray:
    """GEX each strike would carry once price gets there (gamma evaluated at S = K).

    Using gamma at today's spot makes the 'wall' just follow price around (0DTE gamma is
    huge at-the-money and ~0 a few points away). Evaluating at the strike keeps walls on
    the real open-interest concentrations, so they stay put during the day.
    """
    K = df["strike"].values
    gamma = bs_gamma(K, K, df["T"].values, df["iv"].values, rate)
    sign = np.where(df["right"].values == "C", 1.0, -1.0)
    return sign * gamma * df["open_interest"].values * 100.0 * K**2 * 0.01


def _walls(df: pd.DataFrame) -> tuple[float | None, float | None]:
    if df.empty:
        return None, None
    by = df.groupby(["strike", "right"])["wall_gex"].sum().unstack(fill_value=0.0)
    cw = float(by["C"].idxmax()) if "C" in by and (by["C"] > 0).any() else None
    pw = float(by["P"].idxmin()) if "P" in by and (by["P"] < 0).any() else None
    return cw, pw


def compute_levels(chain: Chain, cfg: dict) -> GexLevels:
    g = cfg["gex"]
    rate = g.get("rate", 0.04)
    df = chain.df.copy()
    spot = chain.spot
    df["gex"] = contract_gex(df, spot, rate)
    df["call_gex"] = np.where(df["right"] == "C", df["gex"], 0.0)
    df["put_gex"] = np.where(df["right"] == "P", df["gex"], 0.0)
    df["wall_gex"] = wall_gex(df, rate)

    by = df.groupby("strike")[["call_gex", "put_gex", "gex"]].sum().sort_index()
    by["abs_gex"] = by["call_gex"].abs() + by["put_gex"].abs()

    today = chain.asof.date()
    d0 = df[df["expiration"] == today]
    cw, pw = _walls(df)
    cw0, pw0 = _walls(d0)
    net = float(df["gex"].sum())
    em, em_exp = expected_move(df, spot)
    return GexLevels(
        net_gex=net,
        net_gex_0dte=float(d0["gex"].sum()) if not d0.empty else 0.0,
        regime="positive" if net >= 0 else "negative",
        flip=find_flip(df, spot, g.get("flip_search_pct", 5), rate),
        call_wall=cw, put_wall=pw, call_wall_0dte=cw0, put_wall_0dte=pw0,
        magnet=float(by["abs_gex"].idxmax()) if not by.empty else None,
        expected_move=em, em_expiry=em_exp, by_strike=by,
    )
