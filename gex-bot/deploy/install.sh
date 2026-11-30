#!/usr/bin/env bash
# One command on a fresh Ubuntu server:
#   curl -fsSL https://raw.githubusercontent.com/Fxckausername1/OpenClaw-Agent/main/gex-bot/deploy/install.sh | bash
set -euo pipefail
command -v git >/dev/null || { sudo apt-get update -q && sudo apt-get install -y -q git; }
if [ -d "$HOME/OpenClaw-Agent/.git" ]; then
  git -C "$HOME/OpenClaw-Agent" pull -q
else
  git clone -q https://github.com/Fxckausername1/OpenClaw-Agent.git "$HOME/OpenClaw-Agent"
fi
bash "$HOME/OpenClaw-Agent/gex-bot/deploy/setup_server.sh"
