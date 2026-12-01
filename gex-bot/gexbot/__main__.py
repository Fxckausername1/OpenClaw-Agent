"""GEX scalper CLI.

    python -m gexbot once [SPY QQQ ...] [--send] [--mock]   one read, printed (or sent with --send)
    python -m gexbot run [--mock]                         the live loop (systemd runs this)
    python -m gexbot check                                is Theta Terminal / Telegram / Yahoo OK
    python -m gexbot simulate                             replay a fake day through the alert logic
    python -m gexbot notify "text"                        send a Telegram message (used by auto-deploy)
"""
from __future__ import annotations

import argparse
import logging
import sys
from datetime import datetime, time, timedelta

from .alerts import Telegram, format_snapshot
from .config import load_config, load_env
from .runner import Bot
from .timeutil import ET


def main(argv=None):
    ap = argparse.ArgumentParser(prog="gexbot")
    ap.add_argument("command", choices=["once", "run", "check", "simulate", "notify"])
    ap.add_argument("symbols", nargs="*")
    ap.add_argument("--mock", action="store_true", help="fake data, no terminal needed")
    ap.add_argument("--send", action="store_true", help="send 'once' output to Telegram")
    ap.add_argument("--range-day", action="store_true", help="simulate: a choppy range day instead of a random walk")
    ap.add_argument("--config", default=None)
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args(argv)

    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    cfg, env = load_config(a.config), load_env()
    if a.symbols and a.command != "notify":
        cfg["symbols"] = [s.upper() for s in a.symbols]

    if a.command == "simulate":
        return simulate(cfg, range_day=a.range_day)
    if a.command == "notify":
        Telegram(env.get("TELEGRAM_BOT_TOKEN"), env.get("TELEGRAM_CHAT_ID")).send(" ".join(a.symbols))
        return 0

    if a.mock:
        from .mock import MockBars, MockTheta, mock_now
        clock = mock_now
        theta = MockTheta(clock)
        bot = Bot(cfg, env if a.send else {}, theta=theta, bars=MockBars(theta, clock), clock=clock)
    else:
        bot = Bot(cfg, env if (a.send or a.command == "run") else {})

    if a.command == "once":
        now = bot.clock()
        out = []
        for sym in cfg["symbols"]:
            try:
                out.append(format_snapshot(bot.snapshot(sym, now)))
            except Exception as e:
                out.append(f"{sym}: {e}")
        text = "\n\n".join(out)
        if a.send:
            Telegram(env.get("TELEGRAM_BOT_TOKEN"), env.get("TELEGRAM_CHAT_ID")).send(text)
        else:
            print(text)
    elif a.command == "run":
        bot.run_forever()
    elif a.command == "check":
        return check(bot, env)


def check(bot: Bot, env: dict) -> int:
    ok = True
    try:
        bot.theta.ping()
        print("✅ Theta Terminal reachable")
    except Exception as e:
        ok = False
        print(f"❌ Theta Terminal: {e}")
    try:
        df = bot.bars.intraday("SPY")
        print(f"✅ Yahoo bars ({len(df)} 5m bars for SPY)")
    except Exception as e:
        print(f"⚠️ Yahoo bars: {e} (bot will fall back to ThetaData spot bars)")
    if env.get("TELEGRAM_BOT_TOKEN") and env.get("TELEGRAM_CHAT_ID"):
        Telegram(env["TELEGRAM_BOT_TOKEN"], env["TELEGRAM_CHAT_ID"]).send("✅ GEX bot check: Telegram works")
        print("✅ Telegram test message sent")
    else:
        print("⚠️ Telegram not set: add TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID to .env")
    return 0 if ok else 1


def simulate(cfg: dict, range_day: bool = False) -> int:
    """Fake session 9:30-16:00, one tick per minute, alerts printed instead of sent."""
    from .mock import MockBars, MockTheta, mock_now
    day = mock_now().date()
    t = {"now": datetime.combine(day, time(9, 31), tzinfo=ET)}
    clock = lambda: t["now"]  # noqa: E731
    theta = MockTheta(clock, range_day=range_day)
    bot = Bot(cfg, {}, theta=theta, bars=MockBars(theta, clock), clock=clock)
    end = datetime.combine(day, time(16, 0), tzinfo=ET)
    while t["now"] < end:
        bot.tick()
        theta.step()
        t["now"] += timedelta(minutes=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
