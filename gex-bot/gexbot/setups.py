"""Range-day setups: fade the edges back to VWAP when dealers are long gamma.

Range day = positive net GEX (dealers sell rips and buy dips) + price chopping
(low efficiency ratio over the last 30 min) + price still between the walls.
Setup = the last COMPLETED 5m bar tagged a support/resistance edge (VWAP band or a
GEX wall), closed back inside with a rejection candle, and VWAP is far enough away
to pay at least min_rr times the risk.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .bars import Indicators
from .gex import GexLevels


@dataclass
class Setup:
    symbol: str
    kind: str              # "RANGE_FADE"
    side: str              # "LONG" / "SHORT"
    tagged: list = field(default_factory=list)   # [(name, level), ...]
    entry: float = 0.0
    stop: float = 0.0
    target: float = 0.0
    rr: float = 0.0
    bar_time: object = None
    grade: str = "B"       # "A" when a VWAP band and a GEX wall were tagged together


def range_regime(spot: float, lv: GexLevels, ind: Indicators, cfg: dict) -> bool:
    r = cfg.get("range", {})
    if not r.get("enabled", True) or lv.regime != "positive":
        return False
    if ind.er is None or ind.er > r.get("max_er", 0.35):
        return False
    if lv.call_wall and spot > lv.call_wall:
        return False
    if lv.put_wall and spot < lv.put_wall:
        return False
    return True


def range_fade(symbol: str, spot: float, lv: GexLevels, ind: Indicators, cfg: dict) -> Setup | None:
    r = cfg.get("range", {})
    bar, atr5 = ind.last_bar, ind.atr_5m
    if not bar or not atr5 or not range_regime(spot, lv, ind, cfg):
        return None
    target = ind.vwap if ind.vwap is not None else lv.magnet
    if target is None:
        return None
    tag, stop_pad, min_rr = r.get("tag_atr", 0.25) * atr5, r.get("stop_atr", 0.25) * atr5, r.get("min_rr", 1.5)

    supports = [("lower VWAP band", ind.vwap_lower), ("put wall", lv.put_wall), ("0DTE put wall", lv.put_wall_0dte)]
    resists = [("upper VWAP band", ind.vwap_upper), ("call wall", lv.call_wall), ("0DTE call wall", lv.call_wall_0dte)]

    min_risk = r.get("min_risk_atr", 0.5) * atr5   # floor so a tiny stop can't fake a huge R:R

    hit_lo = [(n, x) for n, x in supports if x and bar["low"] <= x + tag and bar["close"] > x]
    # price must still be above every tagged level (rejection held) and not run off already
    if hit_lo and bar["close"] > bar["open"] and target > spot and all(spot > x for _, x in hit_lo) \
            and spot - bar["close"] <= tag:
        stop = min(min([bar["low"]] + [x for _, x in hit_lo]) - stop_pad, spot - min_risk)
        if spot > stop:
            rr = (target - spot) / (spot - stop)
            if rr >= min_rr:
                return Setup(symbol, "RANGE_FADE", "LONG", hit_lo, spot, stop, target, rr, bar["time"], _grade(hit_lo))

    hit_hi = [(n, x) for n, x in resists if x and bar["high"] >= x - tag and bar["close"] < x]
    if hit_hi and bar["close"] < bar["open"] and target < spot and all(spot < x for _, x in hit_hi) \
            and bar["close"] - spot <= tag:
        stop = max(max([bar["high"]] + [x for _, x in hit_hi]) + stop_pad, spot + min_risk)
        if stop > spot:
            rr = (spot - target) / (stop - spot)
            if rr >= min_rr:
                return Setup(symbol, "RANGE_FADE", "SHORT", hit_hi, spot, stop, target, rr, bar["time"], _grade(hit_hi))
    return None


def _grade(tagged) -> str:
    names = " ".join(n for n, _ in tagged)
    return "A" if "VWAP" in names and "wall" in names else "B"
