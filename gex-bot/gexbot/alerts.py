"""Message formatting + Telegram send/receive."""
from __future__ import annotations

import logging

import requests

from .analysis import Snapshot

log = logging.getLogger(__name__)
EMOJI = {"LONG": "🟢", "SHORT": "🔴", "CHOP": "🟡"}


def money(x: float) -> str:
    a = abs(x)
    s = f"${a / 1e9:.2f}B" if a >= 1e9 else f"${a / 1e6:.0f}M" if a >= 1e6 else f"${a:,.0f}"
    return ("-" if x < 0 else "+") + s


def p(x, nd=2) -> str:
    return "—" if x is None else f"{x:.{nd}f}"


def arrow(flag) -> str:
    return "" if flag is None else ("↑" if flag else "↓")


def tv_paste(s: Snapshot) -> str:
    """One string for the indicator's 'GEX Paste' input: call wall, put wall, flip (0 = none)."""
    lv = s.levels
    cw = f"{lv.call_wall:g}" if lv.call_wall else "0"
    pw = f"{lv.put_wall:g}" if lv.put_wall else "0"
    fl = f"{lv.flip:.2f}" if lv.flip else "0"
    sign = "1" if lv.regime == "positive" else "-1"
    return f"{cw},{pw},{fl},{sign}"


def format_open(snaps: list[Snapshot]) -> str:
    """Compact opening-bell post: just the levels, plus the paste line for TradingView."""
    lines = ["🔔 Opening levels (long-press a TV paste line to copy it)"]
    for s in snaps:
        lv = s.levels
        lines += [
            "",
            f"{s.symbol} ${s.spot:.2f}  gamma {lv.regime.upper()} ({money(lv.net_gex)} per 1%): "
            + ("range odds up, fade the walls" if lv.regime == "positive" else "trend odds up, trade breaks"),
            f"Call wall {p(lv.call_wall, 0)} | Put wall {p(lv.put_wall, 0)} | Flip {p(lv.flip)}",
            f"TV paste: {tv_paste(s)}",
        ]
    return "\n".join(lines)


def format_snapshot(s: Snapshot, header: str | None = None) -> str:
    r, lv, ind = s.read, s.levels, s.ind
    regime = ("POSITIVE → moves get absorbed" if lv.regime == "positive"
              else "NEGATIVE → moves get chased")
    lines = []
    if header:
        lines.append(header)
    lines += [
        f"{EMOJI[r.bias]} {s.symbol} {r.bias} ({r.score:+.1f}/{r.max_score:.0f})  ${s.spot:.2f}",
        f"Gamma {regime} ({money(lv.net_gex)} per 1%)",
        f"Flip {p(lv.flip)} {arrow(r.above_flip)} | Call wall {p(lv.call_wall, 0)} | Put wall {p(lv.put_wall, 0)}",
    ]
    if lv.call_wall_0dte or lv.put_wall_0dte:
        lines.append(f"0DTE walls: call {p(lv.call_wall_0dte, 0)} | put {p(lv.put_wall_0dte, 0)} | magnet {p(lv.magnet, 0)}")
    ema = None if ind.ema_fast is None or ind.ema_slow is None else ind.ema_fast > ind.ema_slow
    orng = f"{p(ind.or_low)}-{p(ind.or_high)}" if ind.or_high is not None else "—"
    lines.append(f"VWAP {p(ind.vwap)} {arrow(r.above_vwap)} | EMA{s.cfg_fast}/{s.cfg_slow} {arrow(ema)} | OR {orng}")
    em = f"±{lv.expected_move:.2f}" if lv.expected_move else "—"
    lines.append(f"ATR 5m {p(ind.atr_5m)} | ATR D {p(ind.atr_daily)} | EM {em} ({lv.em_expiry or '—'})")
    if r.entry is not None:
        t2 = f", T2 {p(r.t2)}" if r.t2 else ""
        verb = "Long" if r.bias == "LONG" else "Short"
        lines.append(f"{verb} zone {p(r.entry)} | stop {p(r.stop)} | T1 {p(r.t1)}{t2}")
    if s.range_on:
        lines.append(f"RANGE DAY: fade {p(ind.vwap_lower)} / {p(ind.vwap_upper)} (VWAP bands) back to VWAP {p(ind.vwap)}"
                     f" | chop {ind.er:.2f}")
    lines.append(r.playbook)
    lines.append(f"TV paste: {tv_paste(s)}")
    if s.warnings:
        lines.append("⚠️ " + "; ".join(s.warnings))
    return "\n".join(lines)


def format_setup(s: Snapshot) -> str:
    st = s.setup
    tagged = " + ".join(f"{n} {x:.2f}" for n, x in st.tagged)
    emoji = "🎯" if st.grade == "A" else "📍"
    return "\n".join([
        f"{emoji} {st.grade} SETUP: RANGE FADE {st.side} {s.symbol}  ${s.spot:.2f}",
        f"Tagged {tagged} and rejected (5m close back inside)",
        f"Entry ~{st.entry:.2f} | stop {st.stop:.2f} | target VWAP {st.target:.2f} | R:R {st.rr:.1f}",
        f"Why: positive gamma ({money(s.levels.net_gex)} per 1%), chop {s.ind.er:.2f}, inside the walls "
        f"{p(s.levels.put_wall, 0)}-{p(s.levels.call_wall, 0)}",
    ])


class Telegram:
    def __init__(self, token: str | None, chat_id: str | None, enabled: bool = True):
        self.token, self.chat_id = token, str(chat_id) if chat_id else None
        self.enabled = enabled and bool(token and chat_id)
        self.offset = None
        if enabled and not self.enabled:
            log.warning("Telegram disabled: set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in .env")

    def _url(self, method: str) -> str:
        return f"https://api.telegram.org/bot{self.token}/{method}"

    def send(self, text: str):
        if not self.enabled:
            print(text + "\n")
            return
        try:
            r = requests.post(self._url("sendMessage"), timeout=15,
                              json={"chat_id": self.chat_id, "text": text, "disable_web_page_preview": True})
            if r.status_code != 200:
                log.error("Telegram send failed: %s %s", r.status_code, r.text[:200])
        except requests.RequestException as e:
            log.error("Telegram send error: %s", e)

    def commands(self) -> list[str]:
        """New /commands from YOUR chat only."""
        if not self.enabled:
            return []
        try:
            params = {"timeout": 0, "allowed_updates": '["message"]'}
            if self.offset is not None:
                params["offset"] = self.offset
            r = requests.get(self._url("getUpdates"), params=params, timeout=15)
            updates = r.json().get("result", [])
        except (requests.RequestException, ValueError) as e:
            log.debug("getUpdates failed: %s", e)
            return []
        out = []
        for u in updates:
            self.offset = u["update_id"] + 1
            msg = u.get("message") or {}
            if str((msg.get("chat") or {}).get("id")) != self.chat_id:
                continue
            text = (msg.get("text") or "").strip()
            if text.startswith("/"):
                out.append(text)
        return out
