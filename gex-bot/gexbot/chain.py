"""Build one clean option chain per symbol: strike, expiry, OI, IV, time to expiry, plus spot."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime

import numpy as np
import pandas as pd

from .greeks import implied_vol, year_fraction
from .theta import ThetaError

log = logging.getLogger(__name__)
KEYS = ["expiration", "strike", "right"]


@dataclass
class Chain:
    symbol: str
    spot: float
    spot_source: str
    df: pd.DataFrame   # columns: expiration, strike, right, open_interest, bid, ask, mid, iv, T
    asof: datetime


def spot_from_parity(q: pd.DataFrame) -> float | None:
    """Underlying price from put-call parity on the nearest expiry: S ~ K + C - P."""
    if q.empty:
        return None
    q = q[(q["bid"] > 0) & (q["ask"] > 0)].copy()
    if q.empty:
        return None
    q["mid"] = (q["bid"] + q["ask"]) / 2
    nearest = q["expiration"].min()
    near = q[q["expiration"] == nearest]
    piv = near.pivot_table(index="strike", columns="right", values="mid", aggfunc="first").dropna()
    if piv.empty or "C" not in piv or "P" not in piv:
        return None
    piv["diff"] = (piv["C"] - piv["P"]).abs()
    best = piv.nsmallest(3, "diff")
    return float(np.median(best.index.values + best["C"].values - best["P"].values))


def build_chain(client, symbol: str, cfg: dict, now: datetime) -> Chain:
    tcfg, gcfg = cfg["theta"], cfg["gex"]
    max_dte, srange = tcfg.get("max_dte", 7), tcfg.get("strike_range", 40)

    oi = client.open_interest(symbol, max_dte=max_dte, strike_range=srange)
    if oi.empty:
        raise ThetaError(f"{symbol}: no open interest returned (market closed or no data yet)")

    spot, spot_src = None, ""
    try:
        px = client.iv_snapshot(symbol, max_dte=max_dte, strike_range=srange)
        if "underlying_price" in px and (px["underlying_price"] > 0).any():
            spot = float(px.loc[px["underlying_price"] > 0, "underlying_price"].median())
            spot_src = "theta"
    except ThetaError as e:
        log.warning("%s: IV snapshot unavailable (%s); falling back to quotes", symbol, e)
        px = pd.DataFrame()
    if px.empty:
        px = client.quotes(symbol, max_dte=max_dte, strike_range=srange)
    if spot is None:
        spot = spot_from_parity(px)
        spot_src = "parity"
    if not spot:
        raise ThetaError(f"{symbol}: couldn't determine spot price")

    cols = [c for c in ("bid", "ask", "implied_vol") if c in px]
    df = oi[KEYS + ["open_interest"]].merge(px[KEYS + cols], on=KEYS, how="left")
    df = df[df["open_interest"] > 0].copy()
    df["mid"] = np.where((df.get("bid", 0) > 0) & (df.get("ask", 0) > 0), (df["bid"] + df["ask"]) / 2, np.nan)
    df["T"] = year_fraction(df["expiration"], now, gcfg.get("min_t_minutes", 30))

    rate = gcfg.get("rate", 0.04)
    is_call = (df["right"] == "C").values
    mid_iv = implied_vol(df["mid"].values, spot, df["strike"].values, df["T"].values, is_call, r=rate)
    theta_iv = df["implied_vol"].values if "implied_vol" in df else np.full(len(df), np.nan)
    if tcfg.get("iv_source", "mid") == "theta":
        raw = np.where(np.isfinite(theta_iv) & (theta_iv > 0), theta_iv, mid_iv)
    else:
        raw = np.where(np.isfinite(mid_iv), mid_iv, theta_iv)
    df["iv_raw"] = raw
    df["iv"] = _otm_smile(df, spot)
    df = df[np.isfinite(df["iv"]) & (df["iv"] > 0.01) & (df["iv"] < 5)]
    return Chain(symbol=symbol, spot=spot, spot_source=spot_src, df=df.reset_index(drop=True), asof=now)


def _otm_smile(df: pd.DataFrame, spot: float) -> np.ndarray:
    """Use the out-of-the-money side's IV for both the call and put at a strike (ITM IVs are noisy)."""
    otm = ((df["right"] == "C") & (df["strike"] >= spot)) | ((df["right"] == "P") & (df["strike"] < spot))
    otm_iv = df[otm & np.isfinite(df["iv_raw"])].set_index(["expiration", "strike"])["iv_raw"]
    otm_iv = otm_iv[~otm_iv.index.duplicated()]
    idx = pd.MultiIndex.from_arrays([df["expiration"], df["strike"]])
    smile = otm_iv.reindex(idx).values
    return np.where(np.isfinite(smile), smile, df["iv_raw"].values)
