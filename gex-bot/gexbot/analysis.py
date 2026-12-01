"""One full read for one symbol: chain -> GEX levels -> indicators -> bias."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime

from .bars import Indicators, compute_indicators
from .bias import Read, score
from .chain import build_chain
from .gex import GexLevels, compute_levels
from .setups import Setup, range_fade, range_regime

log = logging.getLogger(__name__)


@dataclass
class Snapshot:
    symbol: str
    spot: float
    levels: GexLevels
    ind: Indicators
    read: Read
    asof: datetime
    cfg_fast: int = 9
    cfg_slow: int = 21
    warnings: list = field(default_factory=list)
    range_on: bool = False
    setup: Setup | None = None


def analyze(symbol: str, theta, bars, spot_bars, cfg: dict, now: datetime) -> Snapshot:
    chain = build_chain(theta, symbol, cfg, now)
    levels = compute_levels(chain, cfg)
    spot_bars.record(symbol, now, chain.spot)

    warnings = []
    src = cfg["bars"].get("source", "yahoo")
    intraday = daily = None
    if bars is not None and src == "yahoo":
        try:
            intraday, daily = bars.intraday(symbol), bars.daily(symbol)
        except Exception as e:  # yahoo is free and flaky; never let it kill the loop
            log.warning("%s: bar source failed (%s); using ThetaData spot bars", symbol, e)
            warnings.append("Yahoo bars down, VWAP off")
            src = "spot"
    if intraday is None or intraday.empty:
        intraday, src = spot_bars.intraday(symbol), "spot"
    ind = compute_indicators(intraday, daily, chain.spot, now, cfg, src)
    read = score(symbol, chain.spot, levels, ind, cfg)
    if chain.spot_source == "parity":
        warnings.append("spot from put-call parity")
    b = cfg["bars"]
    return Snapshot(symbol=symbol, spot=chain.spot, levels=levels, ind=ind, read=read, asof=now,
                    cfg_fast=b.get("ema_fast", 9), cfg_slow=b.get("ema_slow", 21), warnings=warnings,
                    range_on=range_regime(chain.spot, levels, ind, cfg),
                    setup=range_fade(symbol, chain.spot, levels, ind, cfg))
