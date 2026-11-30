#!/usr/bin/env bash
# Runs every minute (gexbot-autopull.timer). If GitHub has new commits:
#   pull -> if anything under gex-bot/ changed: run tests -> restart the bot.
#   If tests fail, roll back and tell you on Telegram.
set -euo pipefail
REPO="$1"
USER_NAME="$2"
cd "$REPO"
as_user() { sudo -u "$USER_NAME" -H "$@"; }
notify() { as_user ./venv/bin/python -m gexbot notify "$1" >/dev/null 2>&1 || true; }

as_user git fetch -q origin
LOCAL=$(as_user git rev-parse HEAD)
REMOTE=$(as_user git rev-parse '@{u}')
[ "$LOCAL" = "$REMOTE" ] && exit 0
[ -f .last_failed ] && [ "$(cat .last_failed)" = "$REMOTE" ] && exit 0   # already tried this one

CHANGED=$(as_user git diff --name-only --relative "$LOCAL" "$REMOTE")   # only files in this folder
as_user git merge --ff-only -q "$REMOTE"
[ -z "$CHANGED" ] && exit 0   # other parts of the repo changed; bot untouched
if echo "$CHANGED" | grep -q '^requirements.txt$'; then
  as_user ./venv/bin/pip install -q -r requirements.txt
fi

SHORT=$(as_user git log -1 --format='%h %s' "$REMOTE")
if as_user ./venv/bin/python -m pytest -q tests > /tmp/gexbot-tests.log 2>&1; then
  systemctl restart gexbot.service
  rm -f .last_failed
  notify "🚀 Deployed: $SHORT"
else
  as_user git reset -q --hard "$LOCAL"
  echo "$REMOTE" > .last_failed
  notify "❌ Tests failed, kept the old version running: $SHORT
$(tail -5 /tmp/gexbot-tests.log)"
fi
