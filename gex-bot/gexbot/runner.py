"""Main loop: poll during market hours, alert on changes, answer Telegram commands."""
from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta

from .alerts import Telegram, format_open, format_setup, format_snapshot
from .analysis import Snapshot, analyze
from .bars import SpotBars, YahooBars
from .theta import ThetaClient, ThetaError
from .timeutil import market_open, now_et, parse_hhmm

log = logging.getLogger(__name__)

HELP = ("Commands:\n/levels: all symbols\n/levels SPY: one symbol\n/status: is everything running\n/help")


class Bot:
    def __init__(self, cfg: dict, env: dict, theta=None, bars=None, clock=now_et):
        self.cfg, self.clock = cfg, clock
        t = cfg["theta"]
        self.theta = theta or ThetaClient(t["base_url"], t.get("timeout_seconds", 20))
        self.bars = bars if bars is not None else YahooBars(cfg["bars"].get("intraday_interval", "5m"))
        self.spot_bars = SpotBars()
        self.tg = Telegram(env.get("TELEGRAM_BOT_TOKEN"), env.get("TELEGRAM_CHAT_ID"),
                           cfg["telegram"].get("enabled", True))
        self.last: dict[str, Snapshot] = {}
        self.cooldowns: dict[tuple[str, str], datetime] = {}
        self.morning_sent_on = None
        self.open_sent_on = None
        self.setup_bars: dict[tuple[str, str], object] = {}
        self.range_state: dict[tuple[str, object], bool] = {}
        self.flip_side: dict[str, bool] = {}   # last side clearly above/below the flip (outside the dead zone)
        self.last_summary: datetime | None = None
        self.theta_down_since: datetime | None = None
        self.wall_armed: dict[tuple[str, str], bool] = {}
        self.confirmed_bias: dict[str, str] = {}
        self.pending_bias: dict[str, tuple[str, int]] = {}

    # ---- one pass ---------------------------------------------------------
    def snapshot(self, sym: str, now: datetime) -> Snapshot:
        return analyze(sym, self.theta, self.bars, self.spot_bars, self.cfg, now)

    def tick(self):
        now = self.clock()
        self.handle_commands(now)
        if not market_open(now):
            return
        a = self.cfg["alerts"]
        snaps = {}
        for sym in self.cfg["symbols"]:
            try:
                snaps[sym] = self.snapshot(sym, now)
            except ThetaError as e:
                log.warning("%s", e)
                self._theta_trouble(now, str(e))
            except Exception:
                log.exception("%s: analysis failed", sym)
        if snaps:
            self.theta_down_since = None

        for sym, s in snaps.items():
            events = self.events(self.last.get(sym), s)
            flipped = self.confirm_bias(sym, s.read.bias)
            # only a move INTO a lean is actionable; dropping back to CHOP isn't worth a ping
            if flipped and flipped[1] != "CHOP" and a.get("on_bias_change", True):
                events.insert(0, ("bias", f"{sym} bias {flipped[0]} → {flipped[1]}"))
            if self.range_sticky(s) and a.get("quiet_in_range", True):
                # in chop, bias and flip crosses whipsaw: keep only wall touches (+ range setups below)
                events = [e for e in events if e[0] in ("call_wall", "put_wall")]
            st = s.setup
            if st and a.get("on_range_setup", True) and self.setup_bars.get((sym, st.side)) != st.bar_time \
                    and self._cooldown_ok(sym, f"setup_{st.side}", now):
                self.setup_bars[(sym, st.side)] = st.bar_time
                self.tg.send(format_setup(s))
            for kind, text in events:
                if self._cooldown_ok(sym, kind, now):
                    self.tg.send(format_snapshot(s, header=f"⚡ {text}"))
            self.last[sym] = s

        ot = a.get("open_levels_time", "09:31")
        if ot and snaps and self.open_sent_on != now.date() and now.time() >= parse_hhmm(ot):
            self.open_sent_on = now.date()
            self.tg.send(format_open(list(snaps.values())))

        mt = parse_hhmm(a.get("morning_levels_time", "09:46"))
        if snaps and self.morning_sent_on != now.date() and now.time() >= mt:
            self.morning_sent_on = now.date()
            self.tg.send("\n\n".join(format_snapshot(s) for s in snaps.values()))

        every = a.get("summary_every_minutes", 0)
        if every and snaps and (self.last_summary is None or now - self.last_summary >= timedelta(minutes=every)):
            self.last_summary = now
            if self.morning_sent_on == now.date():
                self.tg.send("\n\n".join(format_snapshot(s) for s in snaps.values()))

    def events(self, prev: Snapshot | None, cur: Snapshot) -> list[tuple[str, str]]:
        a = self.cfg["alerts"]
        if prev is None:
            return []
        out = []
        p, c = prev.read, cur.read
        last_side = self.flip_side.get(cur.symbol)
        if c.above_flip is not None:
            self.flip_side[cur.symbol] = c.above_flip
        if a.get("on_flip_cross", True) and last_side is not None and c.above_flip is not None \
                and last_side != c.above_flip:
            side = "above" if c.above_flip else "below"
            out.append(("flip", f"{cur.symbol} crossed {side} the gamma flip {cur.levels.flip:.2f}"))
        if a.get("on_wall_touch", True):
            for kind, wall, touching in (("call_wall", cur.levels.call_wall, c.at_call_wall),
                                         ("put_wall", cur.levels.put_wall, c.at_put_wall)):
                if self._wall_event(cur, kind, wall, touching):
                    out.append((kind, f"{cur.symbol} at the {kind.replace('_', ' ')} {wall:.0f}"))
        if a.get("on_vwap_cross", False) and p.above_vwap is not None and c.above_vwap is not None \
                and p.above_vwap != c.above_vwap:
            out.append(("vwap", f"{cur.symbol} crossed {'above' if c.above_vwap else 'below'} VWAP"))
        return out

    def range_sticky(self, s: Snapshot) -> bool:
        """Range mode turns on when chop + positive gamma show up, and stays on until the day
        really changes character (gamma flips negative, price leaves the walls, or it trends)."""
        key = (s.symbol, s.asof.date())
        on = self.range_state.get(key, False)
        lv, ind = s.levels, s.ind
        broke = bool((lv.call_wall and s.spot > lv.call_wall) or (lv.put_wall and s.spot < lv.put_wall))
        if s.range_on:
            on = True
        elif on and (broke or (ind.er is not None and ind.er > self.cfg.get("range", {}).get("exit_er", 0.6))):
            on = False
        self.range_state[key] = on
        return on

    def _wall_event(self, cur: Snapshot, kind: str, wall: float | None, touching: bool) -> bool:
        """Alert on a wall touch once, then re-arm only after price moves 1 ATR(5m) away from it."""
        key = (cur.symbol, kind)
        armed = self.wall_armed.get(key, True)
        if touching and armed:
            self.wall_armed[key] = False
            return True
        atr = cur.ind.atr_5m or 0
        if not touching and wall is not None and atr and abs(cur.spot - wall) > atr:
            self.wall_armed[key] = True
        return False

    def confirm_bias(self, sym: str, bias: str) -> tuple[str, str] | None:
        """Only count a bias change once it holds for N polls in a row (cuts flip-flop spam)."""
        need = max(1, int(self.cfg["alerts"].get("bias_confirm_polls", 2)))
        cur = self.confirmed_bias.get(sym)
        if cur is None:
            self.confirmed_bias[sym] = bias
            return None
        if bias == cur:
            self.pending_bias.pop(sym, None)
            return None
        pend, n = self.pending_bias.get(sym, (bias, 0))
        n = n + 1 if pend == bias else 1
        if n >= need:
            self.confirmed_bias[sym] = bias
            self.pending_bias.pop(sym, None)
            return cur, bias
        self.pending_bias[sym] = (bias, n)
        return None

    def _cooldown_ok(self, sym: str, kind: str, now: datetime) -> bool:
        key = (sym, kind)
        mins = self.cfg["alerts"].get("cooldown_minutes", 15)
        last = self.cooldowns.get(key)
        if last and now - last < timedelta(minutes=mins):
            return False
        self.cooldowns[key] = now
        return True

    def _theta_trouble(self, now: datetime, msg: str):
        if self.theta_down_since is None:
            self.theta_down_since = now
        elif now - self.theta_down_since >= timedelta(minutes=5) and self._cooldown_ok("ALL", "theta_down", now):
            self.tg.send(f"⚠️ No ThetaData for 5+ min: {msg}\nCheck: sudo systemctl status theta-terminal")

    # ---- telegram commands ------------------------------------------------
    def handle_commands(self, now: datetime):
        if not self.cfg["telegram"].get("listen_for_commands", True):
            return
        for text in self.tg.commands():
            parts = text.split()
            cmd = parts[0].split("@")[0].lower()
            if cmd in ("/levels", "/gex", "/bias"):
                syms = [parts[1].upper()] if len(parts) > 1 else self.cfg["symbols"]
                msgs = []
                for sym in syms:
                    try:
                        msgs.append(format_snapshot(self.snapshot(sym, now)))
                    except Exception as e:
                        msgs.append(f"{sym}: {e}")
                self.tg.send("\n\n".join(msgs))
            elif cmd == "/status":
                try:
                    self.theta.ping()
                    theta = "✅ Theta Terminal up"
                except Exception as e:
                    theta = f"❌ Theta Terminal: {e}"
                mkt = "open" if market_open(now) else "closed"
                last = ", ".join(f"{k} {v.asof:%H:%M}" for k, v in self.last.items()) or "none yet"
                self.tg.send(f"{theta}\nMarket {mkt}\nLast reads: {last}")
            elif cmd in ("/help", "/start"):
                self.tg.send(HELP)

    def run_forever(self):
        poll = self.cfg.get("poll_seconds", 60)
        log.info("GEX bot running for %s every %ss", self.cfg["symbols"], poll)
        while True:
            started = time.time()
            try:
                self.tick()
            except Exception:
                log.exception("tick failed")
            # wake up every few seconds for Telegram commands between polls
            while time.time() - started < poll:
                time.sleep(3)
                try:
                    self.handle_commands(self.clock())
                except Exception:
                    log.exception("command handling failed")
