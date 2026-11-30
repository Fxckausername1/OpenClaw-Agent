# GEX Scalper: SPY · QQQ · IWM

Live GEX levels, ATR and direction for scalping, sent to your Telegram. It uses your
ThetaData **Options Standard** plan (no stock subscription needed). It reads data and sends
alerts. It never places trades.

```
🔴 QQQ SHORT (-3.0/4)  $520.00
Gamma NEGATIVE → moves get chased (-$23M per 1%)
Flip 520.37 ↓ | Call wall 525 | Put wall 510
0DTE walls: call 520 | put 519 | magnet 525
VWAP 521.84 ↓ | EMA9/21 ↓ | OR 519.94-522.68
ATR 5m 1.06 | ATR D 6.12 | EM ±1.48 (2026-11-27)
Short zone 521.84 | stop 522.37 | T1 520.78, T2 519.60
Negative gamma with a short lean: trend mode. Favor shorts on breaks, let winners run.
```

## Reading an alert
| Line | Meaning |
|---|---|
| **LONG / SHORT / CHOP (score)** | Votes from VWAP, EMA 9/21, opening-range break, gamma flip, and walls. ±2.5 or more = a lean. |
| **Gamma POSITIVE** | Dealers hedge against the move, so price gets absorbed. Expect ranges: fade the walls. |
| **Gamma NEGATIVE** | Dealers hedge with the move, so price runs. Trade breaks and don't fade. |
| **Flip** | Zero-gamma level. Above it things are usually calmer; below it they get faster and more volatile. |
| **Call wall / Put wall** | Biggest call and put gamma strikes. These often act as resistance and support. |
| **0DTE walls / magnet** | Same idea for today's expiry only. The magnet is where price tends to pin. |
| **ATR 5m / D** | Normal 5-minute and daily range. Stops and targets are sized from the 5m ATR. |
| **EM** | Expected move to the nearest expiry, from the at-the-money straddle. |

Alerts fire when: the morning levels post at 9:46, a bias change holds for 3 polls, price crosses the flip, or price touches a wall.

**Telegram commands:** `/levels`, `/levels SPY`, `/status`, `/help`

---

## Setup (about 10 minutes)

**1. Server.** Any Ubuntu 22.04 or 24.04 box with 2 GB of RAM. Run Theta Terminal only
on this box, not on another machine at the same time.

**2. Telegram.** Your old OpenClaw bot token works, since that server is gone: @BotFather →
`/mybots` → your bot → **API Token**. You can also make a new one with `/newbot`. Send the bot
any message, then open `https://api.telegram.org/bot<TOKEN>/getUpdates` and copy
`"chat":{"id": ...}`.

**3. Install: one command** (SSH into the server and paste it):
```bash
curl -fsSL https://raw.githubusercontent.com/Fxckausername1/OpenClaw-Agent/main/gex-bot/deploy/install.sh | bash
```
It asks for your ThetaData email and password plus the Telegram token and chat id. Then
it installs Java 21 and Theta Terminal v3, and starts the bot plus a job that pulls your
GitHub changes every minute. Changes only go live if the tests pass. Commits elsewhere in
OpenClaw-Agent don't touch the bot.

---

## Editing from your phone

**A. Cloud session (simplest).** Open the Claude app → **Code** → start a session on the
`OpenClaw-Agent` repo and ask for the change in `gex-bot/`, e.g. *"make wall touches 0.3 ATR"*. Claude edits,
runs the tests and pushes. About a minute later the server deploys it and Telegram says
🚀 Deployed. This route can't reach ThetaData live, so it tests against mock data.

**B. Remote Control on the server (live data).** Run this once over SSH:
```bash
curl -fsSL https://claude.ai/install.sh | bash
claude mcp add --transport sse ThetaData http://localhost:25503/mcp/sse
tmux new -s claude 'cd ~/OpenClaw-Agent/gex-bot && claude remote-control --name gex-bot'
```
Then in the Claude app → **Code**, open **gex-bot** (it shows a green dot when it's online).
That session runs on the server, so it can pull live ThetaData through the MCP. Use it to
ask about the data or test ideas against real chains. Make code changes through A so
they go through GitHub.

---

## Handy commands (on the server)
```bash
./venv/bin/python -m gexbot once          # levels right now
./venv/bin/python -m gexbot once --mock   # fake data, works anytime
./venv/bin/python -m gexbot check         # Theta / Yahoo / Telegram health
./venv/bin/python -m gexbot simulate      # replay a fake day, count alerts
journalctl -u gexbot -f                   # live logs
sudo systemctl restart gexbot             # restart
```

## Tuning (`config.yaml`)
- `symbols`: add or remove tickers
- `poll_seconds`: how often it recalcs (60 by default)
- `bias.long_threshold` / `short_threshold`: how strong a lean has to be before it calls LONG or SHORT
- `bias.wall_touch_atr`, `stop_atr`, `target_atr`: distances in 5m ATRs
- `alerts.*`: turn alert types on or off, plus cooldowns and summaries
- `theta.max_dte` / `strike_range`: how much of the chain goes into GEX

## Limits to know
- Open interest updates once a day (overnight), so intraday GEX shifts with price and IV, not new positioning.
- GEX assumes dealers are long calls and short puts. That's the industry convention, not a fact about any given day.
- ATR, VWAP and EMA use free Yahoo bars, which can lag a bit. Spot itself comes live from ThetaData.
- This is a decision aid, not advice. Size your trades like the levels can fail, because sometimes they will.
