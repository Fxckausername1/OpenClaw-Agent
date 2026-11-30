#!/usr/bin/env bash
# One-time server setup (Ubuntu 22.04 / 24.04). Run from inside the cloned repo:
#   bash deploy/setup_server.sh
set -euo pipefail

REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
USER_NAME="$(whoami)"
THETA_DIR="$HOME/ThetaTerminal"

echo "==> Installing Java 21, Python, git, tmux"
sudo apt-get update -q
sudo apt-get install -y -q openjdk-21-jre python3-venv python3-pip git tmux curl

echo "==> Theta Terminal v3"
mkdir -p "$THETA_DIR"
curl -fL -o "$THETA_DIR/ThetaTerminalv3.jar" https://downloads.thetadata.us/ThetaTerminalv3.jar
if [ ! -f "$THETA_DIR/creds.txt" ]; then
  read -rp "ThetaData email: " TD_EMAIL < /dev/tty
  read -rsp "ThetaData password: " TD_PASS < /dev/tty; echo
  printf '%s\n%s\n' "$TD_EMAIL" "$TD_PASS" > "$THETA_DIR/creds.txt"
  chmod 600 "$THETA_DIR/creds.txt"
fi

echo "==> Python environment"
cd "$REPO_DIR"
python3 -m venv venv
./venv/bin/pip install -q -U pip
./venv/bin/pip install -q -r requirements.txt
if [ ! -f .env ]; then
  cp .env.example .env
  chmod 600 .env
  read -rp "Telegram bot token (blank to skip): " TG_TOKEN < /dev/tty
  read -rp "Telegram chat id (blank to skip): " TG_CHAT < /dev/tty
  sed -i "s#^TELEGRAM_BOT_TOKEN=.*#TELEGRAM_BOT_TOKEN=$TG_TOKEN#; s#^TELEGRAM_CHAT_ID=.*#TELEGRAM_CHAT_ID=$TG_CHAT#" .env
fi
chmod +x deploy/autopull.sh

echo "==> systemd services"
for unit in theta-terminal.service gexbot.service gexbot-autopull.service gexbot-autopull.timer; do
  sed -e "s#__USER__#$USER_NAME#g" -e "s#__REPO__#$REPO_DIR#g" -e "s#__THETA__#$THETA_DIR#g" \
    "deploy/$unit" | sudo tee "/etc/systemd/system/$unit" >/dev/null
done
sudo systemctl daemon-reload
sudo systemctl enable --now theta-terminal.service
echo "    waiting 30s for Theta Terminal to log in..."
sleep 30
sudo systemctl enable --now gexbot.service gexbot-autopull.timer

echo "==> Health check"
./venv/bin/python -m gexbot check || true
cat <<EOF

Done. Useful commands:
  sudo systemctl status theta-terminal gexbot     # are they running
  journalctl -u gexbot -f                         # live bot logs
  ./venv/bin/python -m gexbot once                # print levels right now
EOF
