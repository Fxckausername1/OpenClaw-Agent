"""Turn GEX levels + indicators into a scalping read: direction, regime, and levels to trade around.

Each check votes -1..+1. The total decides LONG / SHORT / CHOP. Gamma regime decides the
playbook: positive gamma = moves get absorbed (fade the walls); negative gamma = dealers
chase price (trade breaks, don't fade).
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .bars import Indicators
from .gex import GexLevels


@dataclass
class Read:
    symbol: str
    spot: float
    bias: str            # LONG / SHORT / CHOP
    score: float
    max_score: float
    regime: str
    votes: dict = field(default_factory=dict)
    playbook: str = ""
    entry: float | None = None
    stop: float | None = None
    t1: float | None = None
    t2: float | None = None
    at_call_wall: bool = False
    at_put_wall: bool = False
    above_flip: bool | None = None
    above_vwap: bool | None = None


def score(symbol: str, spot: float, lv: GexLevels, ind: Indicators, cfg: dict) -> Read:
    b = cfg["bias"]
    votes: dict[str, float] = {}

    if ind.vwap is not None:
        votes["vwap"] = 1.0 if spot > ind.vwap else -1.0
    if ind.ema_fast is not None and ind.ema_slow is not None:
        votes["ema"] = 1.0 if ind.ema_fast > ind.ema_slow else -1.0
    if ind.or_complete and ind.or_high is not None and ind.or_low is not None:
        votes["opening_range"] = 1.0 if spot > ind.or_high else (-1.0 if spot < ind.or_low else 0.0)
    atr5 = ind.atr_5m or (ind.atr_daily / 8 if ind.atr_daily else None)
    # dead zone around the flip: price hovering on it is neither side (stops vote/alert whipsaw)
    band = b.get("flip_band_atr", 0.25) * atr5 if atr5 else 0.0
    side = None
    if lv.flip is not None:
        side = True if spot > lv.flip + band else (False if spot < lv.flip - band else None)
        votes["gamma_flip"] = 0.0 if side is None else (1.0 if side else -1.0)

    touch = (b.get("wall_touch_atr", 0.5) * atr5) if atr5 else None
    at_cw = bool(touch and lv.call_wall and abs(spot - lv.call_wall) <= touch)
    at_pw = bool(touch and lv.put_wall and abs(spot - lv.put_wall) <= touch)
    wall_w = 1.0 if lv.regime == "positive" else 0.5   # walls hold better in positive gamma
    if at_cw:
        votes["call_wall"] = -wall_w
    if at_pw:
        votes["put_wall"] = wall_w

    total = sum(votes.values())
    max_score = float(len([k for k in votes if k not in ("call_wall", "put_wall")]) + (1 if at_cw or at_pw else 0)) or 1.0
    if total >= b.get("long_threshold", 2.5):
        bias = "LONG"
    elif total <= b.get("short_threshold", -2.5):
        bias = "SHORT"
    else:
        bias = "CHOP"

    r = Read(symbol=symbol, spot=spot, bias=bias, score=total, max_score=max_score, regime=lv.regime,
             votes=votes, at_call_wall=at_cw, at_put_wall=at_pw,
             above_flip=side,
             above_vwap=(spot > ind.vwap) if ind.vwap is not None else None)
    r.playbook = _playbook(r, lv)
    _levels(r, lv, ind, atr5, b)
    return r


def _playbook(r: Read, lv: GexLevels) -> str:
    pos = r.regime == "positive"
    if r.at_call_wall:
        return ("At the call wall in positive gamma: likely resistance, look for fades back toward VWAP."
                if pos else "At the call wall in negative gamma: a clean break above can squeeze. Don't short blind.")
    if r.at_put_wall:
        return ("At the put wall in positive gamma: likely support, look for bounces back toward VWAP."
                if pos else "At the put wall in negative gamma: a break below can flush fast. Don't catch the knife.")
    if r.bias == "CHOP":
        return ("Positive gamma, mixed signals: range day. Fade put wall <-> call wall, take quick profits."
                if pos else "Negative gamma, mixed signals: choppy and fast. Size down or wait for a break.")
    side = "longs" if r.bias == "LONG" else "shorts"
    if pos:
        return f"Positive gamma with a {r.bias.lower()} lean: favor {side} on pullbacks, expect a grind, not a rip."
    return f"Negative gamma with a {r.bias.lower()} lean: trend mode. Favor {side} on breaks, let winners run."


def _levels(r: Read, lv: GexLevels, ind: Indicators, atr5: float | None, b: dict):
    if not atr5 or r.bias == "CHOP":
        return
    stop_d, t1_d = b.get("stop_atr", 0.5) * atr5, b.get("target_atr", 1.0) * atr5
    if r.bias == "LONG":
        entry = ind.vwap if ind.vwap and ind.vwap < r.spot else (ind.ema_fast or r.spot)
        entry = min(entry, r.spot)
        above = [x for x in (lv.call_wall, lv.call_wall_0dte, ind.prior_high, ind.day_high) if x and x > r.spot + 0.1 * atr5]
        r.entry, r.stop, r.t1 = entry, entry - stop_d, entry + t1_d
        r.t2 = min(above) if above else None
    else:
        entry = ind.vwap if ind.vwap and ind.vwap > r.spot else (ind.ema_fast or r.spot)
        entry = max(entry, r.spot)
        below = [x for x in (lv.put_wall, lv.put_wall_0dte, ind.prior_low, ind.day_low) if x and x < r.spot - 0.1 * atr5]
        r.entry, r.stop, r.t1 = entry, entry + stop_d, entry - t1_d
        r.t2 = max(below) if below else None
