"""Black-Scholes pieces we need: gamma for GEX, price + IV solver for the mid-quote IV."""
from __future__ import annotations

import math
from datetime import datetime, time

import numpy as np

from .timeutil import ET

SECONDS_PER_YEAR = 365.0 * 24 * 3600
_SQRT2 = math.sqrt(2.0)


def _erf(x: np.ndarray) -> np.ndarray:
    """Vectorized erf (Abramowitz & Stegun 7.1.26, max error ~1.5e-7). Fast, no scipy needed."""
    sign = np.sign(x)
    a = np.abs(x)
    t = 1.0 / (1.0 + 0.3275911 * a)
    y = 1.0 - (((((1.061405429 * t - 1.453152027) * t) + 1.421413741) * t - 0.284496736) * t
               + 0.254829592) * t * np.exp(-a * a)
    return sign * y


def norm_cdf(x):
    x = np.asarray(x, dtype=float)
    return 0.5 * (1.0 + _erf(x / _SQRT2))


def norm_pdf(x):
    x = np.asarray(x, dtype=float)
    return np.exp(-0.5 * x * x) / math.sqrt(2.0 * math.pi)


def year_fraction(expirations, now: datetime, min_minutes: float = 30.0) -> np.ndarray:
    """Time to 4:00pm ET on each expiration date, in years, floored at min_minutes."""
    out = []
    floor = min_minutes * 60.0
    for exp in expirations:
        exp_dt = datetime.combine(exp, time(16, 0), tzinfo=ET)
        secs = max((exp_dt - now).total_seconds(), floor)
        out.append(secs / SECONDS_PER_YEAR)
    return np.asarray(out, dtype=float)


def _d1(S, K, T, sigma, r, q=0.0):
    S, K, T, sigma = (np.asarray(a, dtype=float) for a in (S, K, T, sigma))
    return (np.log(S / K) + (r - q + 0.5 * sigma**2) * T) / (sigma * np.sqrt(T))


def bs_gamma(S, K, T, sigma, r=0.0, q=0.0):
    d1 = _d1(S, K, T, sigma, r, q)
    S, T, sigma = (np.asarray(a, dtype=float) for a in (S, T, sigma))
    return np.exp(-q * T) * norm_pdf(d1) / (S * sigma * np.sqrt(T))


def bs_delta(S, K, T, sigma, is_call, r=0.0, q=0.0):
    d1 = _d1(S, K, T, sigma, r, q)
    T = np.asarray(T, dtype=float)
    call_delta = np.exp(-q * T) * norm_cdf(d1)
    return np.where(np.asarray(is_call), call_delta, call_delta - np.exp(-q * T))


def bs_price(S, K, T, sigma, is_call, r=0.0, q=0.0):
    S, K, T, sigma = (np.asarray(a, dtype=float) for a in (S, K, T, sigma))
    d1 = _d1(S, K, T, sigma, r, q)
    d2 = d1 - sigma * np.sqrt(T)
    call = S * np.exp(-q * T) * norm_cdf(d1) - K * np.exp(-r * T) * norm_cdf(d2)
    put = K * np.exp(-r * T) * norm_cdf(-d2) - S * np.exp(-q * T) * norm_cdf(-d1)
    return np.where(np.asarray(is_call), call, put)


def implied_vol(price, S, K, T, is_call, r=0.0, q=0.0, lo=0.01, hi=5.0, iters=60):
    """Vectorized bisection. Returns NaN where the price is outside the no-arbitrage range."""
    price, K, T = (np.asarray(a, dtype=float) for a in (price, K, T))
    is_call = np.asarray(is_call, dtype=bool)
    S = np.broadcast_to(np.asarray(S, dtype=float), price.shape)
    low = np.full(price.shape, lo)
    high = np.full(price.shape, hi)
    p_lo = bs_price(S, K, T, low, is_call, r, q)
    p_hi = bs_price(S, K, T, high, is_call, r, q)
    valid = (price > p_lo) & (price < p_hi) & np.isfinite(price)
    for _ in range(iters):
        mid = 0.5 * (low + high)
        p_mid = bs_price(S, K, T, mid, is_call, r, q)
        too_high = p_mid > price
        high = np.where(too_high, mid, high)
        low = np.where(too_high, low, mid)
    iv = 0.5 * (low + high)
    return np.where(valid, iv, np.nan)
