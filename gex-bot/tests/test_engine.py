"""Run with:  python -m pytest -q"""
from datetime import date, datetime, time, timedelta

import numpy as np
import pandas as pd

from gexbot.bars import atr, compute_indicators
from gexbot.bias import score
from gexbot.chain import Chain, spot_from_parity
from gexbot.config import load_config
from gexbot.gex import compute_levels, contract_gex, find_flip
from gexbot.greeks import bs_delta, bs_gamma, bs_price, implied_vol
from gexbot.mock import MockBars, MockTheta, mock_now
from gexbot.runner import Bot
from gexbot.theta import normalize_contracts
from gexbot.timeutil import ET

CFG = load_config()


def test_gamma_matches_finite_difference_of_delta():
    S, K, T, iv = 600.0, 605.0, 3 / 365, 0.16
    h = 0.01
    fd = (bs_delta(S + h, K, T, iv, True) - bs_delta(S - h, K, T, iv, True)) / (2 * h)
    assert abs(float(bs_gamma(S, K, T, iv)) - float(fd)) < 1e-6


def test_iv_solver_recovers_sigma():
    K = np.array([590.0, 600.0, 610.0])
    T = np.full(3, 2 / 365)
    true_iv = np.array([0.20, 0.15, 0.13])
    is_call = np.array([False, True, True])
    px = bs_price(600.0, K, T, true_iv, is_call, 0.04)
    got = implied_vol(px, 600.0, K, T, is_call, r=0.04)
    assert np.allclose(got, true_iv, atol=1e-4)


def test_put_call_parity_spot():
    rows = []
    for K in (598.0, 599.0, 600.0, 601.0, 602.0):
        for right in ("C", "P"):
            px = float(bs_price(600.37, K, 1 / 365, 0.15, right == "C"))
            rows.append({"expiration": date(2026, 12, 1), "strike": K, "right": right,
                         "bid": px - 0.01, "ask": px + 0.01})
    assert abs(spot_from_parity(pd.DataFrame(rows)) - 600.37) < 0.05


def _chain(rows, spot=600.0, now=None):
    now = now or datetime(2026, 12, 1, 11, 0, tzinfo=ET)
    df = pd.DataFrame(rows)
    df["T"] = 2 / 365
    df["mid"] = np.nan
    return Chain("SPY", spot, "test", df, now)


def test_gex_signs_calls_positive_puts_negative():
    calls = _chain([{"expiration": date(2026, 12, 3), "strike": 600.0, "right": "C", "open_interest": 1000, "iv": 0.15}])
    puts = _chain([{"expiration": date(2026, 12, 3), "strike": 600.0, "right": "P", "open_interest": 1000, "iv": 0.15}])
    assert contract_gex(calls.df, 600.0).sum() > 0
    assert contract_gex(puts.df, 600.0).sum() < 0


def test_flip_sits_between_put_and_call_concentrations():
    rows = [
        {"expiration": date(2026, 12, 3), "strike": 590.0, "right": "P", "open_interest": 20000, "iv": 0.15},
        {"expiration": date(2026, 12, 3), "strike": 610.0, "right": "C", "open_interest": 20000, "iv": 0.15},
    ]
    c = _chain(rows)
    flip = find_flip(c.df, 600.0, pct=5)
    assert flip is not None and 590 < flip < 610
    lv = compute_levels(c, CFG)
    assert lv.call_wall == 610 and lv.put_wall == 590


def test_atr_constant_range():
    idx = pd.date_range("2026-12-01 09:30", periods=40, freq="5min", tz=ET)
    df = pd.DataFrame({"Open": 100.0, "High": 101.0, "Low": 99.0, "Close": 100.0, "Volume": 1.0}, index=idx)
    assert abs(atr(df, 14).iloc[-1] - 2.0) < 1e-9


def test_normalize_v3_rows():
    df = normalize_contracts(pd.DataFrame([{"expiration": "2026-12-04", "strike": 600.0, "right": "call",
                                            "open_interest": "12"}]))
    assert df.loc[0, "right"] == "C" and df.loc[0, "expiration"] == date(2026, 12, 4)
    assert df.loc[0, "open_interest"] == 12


def test_long_bias_when_everything_lines_up():
    now = datetime(2026, 12, 1, 11, 0, tzinfo=ET)
    idx = pd.date_range(datetime.combine(now.date(), time(9, 30), tzinfo=ET), now, freq="5min", inclusive="left")
    close = np.linspace(595, 600, len(idx))
    bars = pd.DataFrame({"Open": close - 0.1, "High": close + 0.3, "Low": close - 0.3, "Close": close,
                         "Volume": 1e5}, index=idx)
    rows = [{"expiration": date(2026, 12, 3), "strike": 590.0, "right": "P", "open_interest": 20000, "iv": 0.15},
            {"expiration": date(2026, 12, 3), "strike": 612.0, "right": "C", "open_interest": 30000, "iv": 0.15}]
    lv = compute_levels(_chain(rows, spot=601.0, now=now), CFG)
    ind = compute_indicators(bars, None, 601.0, now, CFG, "test")
    r = score("SPY", 601.0, lv, ind, CFG)
    assert r.bias == "LONG", r.votes
    assert r.stop < r.entry < r.t1


def test_mock_end_to_end_and_alert_logic():
    clock = mock_now
    theta = MockTheta(clock)
    bot = Bot(CFG, {}, theta=theta, bars=MockBars(theta, clock), clock=clock)
    s = bot.snapshot("SPY", clock())
    assert s.levels.call_wall and s.levels.put_wall and s.spot > 0
    # bias must hold for N polls before it counts
    need = CFG["alerts"]["bias_confirm_polls"]
    bot.confirmed_bias["SPY"] = "CHOP"
    results = [bot.confirm_bias("SPY", "LONG") for _ in range(need)]
    assert results[:-1] == [None] * (need - 1) and results[-1] == ("CHOP", "LONG")


def test_tv_paste_and_opening_post():
    from gexbot.alerts import format_open, format_snapshot, tv_paste
    clock = mock_now
    theta = MockTheta(clock)
    bot = Bot(CFG, {}, theta=theta, bars=MockBars(theta, clock), clock=clock)
    s = bot.snapshot("QQQ", clock())
    parts = tv_paste(s).split(",")
    assert len(parts) == 4 and parts[3] in ("1", "-1")
    assert float(parts[0]) == s.levels.call_wall and float(parts[1]) == s.levels.put_wall
    assert "TV paste: " + tv_paste(s) in format_snapshot(s)
    assert "TV paste: " + tv_paste(s) in format_open([s])


def _levels(**kw):
    from gexbot.gex import GexLevels
    base = dict(net_gex=5e8, net_gex_0dte=1e8, regime="positive", flip=505.0, call_wall=525.0, put_wall=510.0,
                call_wall_0dte=None, put_wall_0dte=None, magnet=515.0, expected_move=3.0, em_expiry="x")
    base.update(kw)
    return GexLevels(**base)


def _ind(bar, er=0.2, **kw):
    from gexbot.bars import Indicators
    base = dict(atr_5m=0.6, atr_daily=6.0, vwap=513.0, ema_fast=None, ema_slow=None, or_high=None, or_low=None,
                or_complete=True, prior_high=None, prior_low=None, prior_close=None, day_high=None, day_low=None,
                source="test", vwap_upper=515.5, vwap_lower=510.3, er=er, last_bar=bar)
    base.update(kw)
    return Indicators(**base)


def test_range_fade_long_at_put_wall_and_band():
    from gexbot.setups import range_fade
    bar = {"time": 1, "open": 510.2, "high": 510.9, "low": 509.95, "close": 510.8}
    st = range_fade("QQQ", 510.8, _levels(), _ind(bar), CFG)
    assert st and st.side == "LONG" and st.grade == "A"
    assert st.stop < 509.95 and st.target == 513.0 and st.rr >= 1.5


def test_no_range_fade_in_negative_gamma_or_trend():
    from gexbot.setups import range_fade
    bar = {"time": 1, "open": 510.2, "high": 510.9, "low": 509.95, "close": 510.8}
    assert range_fade("QQQ", 510.8, _levels(regime="negative"), _ind(bar), CFG) is None
    assert range_fade("QQQ", 510.8, _levels(), _ind(bar, er=0.8), CFG) is None   # trending, not chop


def test_range_fade_short_at_upper_band():
    from gexbot.setups import range_fade
    bar = {"time": 1, "open": 515.6, "high": 515.8, "low": 515.0, "close": 515.1}
    st = range_fade("QQQ", 515.1, _levels(), _ind(bar), CFG)
    assert st and st.side == "SHORT" and st.grade == "B" and st.target == 513.0


def test_efficiency_ratio():
    from gexbot.bars import efficiency_ratio
    assert efficiency_ratio(pd.Series([1, 2, 3, 4, 5, 6, 7.0]), 6) == 1.0
    assert efficiency_ratio(pd.Series([1, 2, 1, 2, 1, 2, 1.0]), 6) == 0.0


def test_range_mode_is_sticky_until_the_day_changes_character():
    from types import SimpleNamespace as NS
    bot = Bot(CFG, {}, theta=MockTheta(mock_now), bars=None, clock=mock_now)
    lv = _levels()
    snap = lambda er, on, spot=513.0, lvl=lv: NS(symbol="QQQ", asof=mock_now(), spot=spot, levels=lvl,
                                                 ind=NS(er=er), range_on=on)
    assert bot.range_sticky(snap(0.2, True)) is True
    assert bot.range_sticky(snap(0.45, False)) is True          # a little drift doesn't flip it off
    assert bot.range_sticky(snap(0.3, False, lvl=_levels(regime="negative"))) is True  # hovering at the flip
    assert bot.range_sticky(snap(0.7, False)) is False          # a real trend does
    assert bot.range_sticky(snap(0.2, True)) is True
    assert bot.range_sticky(snap(0.3, False, spot=526.0)) is False   # broke above the call wall
