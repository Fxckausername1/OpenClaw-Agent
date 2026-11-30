# gex-bot (folder inside the OpenClaw-Agent repo)

HEFF's scalping levels bot for SPY / QQQ / IWM. Pulls option data from ThetaData (Options
Standard, **no stock subscription**), computes GEX levels + ATR/VWAP/EMA, scores a direction,
and sends alerts to Telegram. He edits it from his phone, so keep changes small and explain
them in plain words.

## How it works
- `gexbot/theta.py`: Theta Terminal v3 REST client (`http://127.0.0.1:25503/v3`). Uses
  `option/snapshot/greeks/implied_volatility` (bid, ask, underlying_price) and
  `option/snapshot/open_interest`. Spot comes from `underlying_price`, falling back to
  put-call parity. Options Standard has no gamma endpoint, so gamma is computed locally.
- `gexbot/gex.py`: per-contract GEX = sign × gamma × OI × 100 × S² × 1% (calls +, puts −).
  Net GEX and the gamma flip use gamma at current spot. Walls use gamma at S = strike so
  they stay on real OI concentrations instead of following price.
- `gexbot/bars.py`: Yahoo bars for ATR(5m, daily), VWAP, EMA 9/21, opening range. Falls back
  to bars built from ThetaData spot (no VWAP) if Yahoo fails.
- `gexbot/bias.py`: votes (VWAP, EMA, opening range break, gamma flip, wall proximity) →
  LONG / SHORT / CHOP + playbook text + zone/stop/targets from ATR.
- `gexbot/runner.py`: live loop, alerts (bias change confirmed over N polls, flip cross,
  wall touch with re-arm), Telegram commands `/levels`, `/levels SPY`, `/status`.
- Tunables live in `config.yaml`. Prefer changing config over code.

## Rules
- Run `python -m pytest -q` and `python -m gexbot once --mock` before every push.
  The server auto-deploys `main` within a minute, but only if tests pass.
- Keep `.env` and `creds.txt` out of git (already git-ignored) so logins stay on the server.
- Run commands from this `gex-bot/` folder. The server only redeploys when files here change.
- No order placement. This bot only reads data and alerts.
- `python -m gexbot simulate` replays a fake day to check alert volume after alert changes.

## On the server
- Theta Terminal MCP (live ThetaData from Claude Code):
  `claude mcp add --transport sse ThetaData http://localhost:25503/mcp/sse`
- Logs: `journalctl -u gexbot -f`. Restart: `sudo systemctl restart gexbot`.
