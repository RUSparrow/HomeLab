#!/usr/bin/env bash
# Сессия Claude для мамы (пользователь mama): слушает своего Telegram-бота.
# Без подключений claude.ai, без доступа к /home/sparrow; правила — ~/CLAUDE.md.
cd "$HOME" || exit 1
export PATH="$HOME/.bun/bin:$HOME/.local/bin:$PATH" ENABLE_CLAUDEAI_MCP_SERVERS=false
source "$HOME/.config/mama-bot/oauth.env"   # CLAUDE_CODE_OAUTH_TOKEN (claude setup-token)
export CLAUDE_CODE_OAUTH_TOKEN
for _ in $(seq 60); do getent hosts api.telegram.org >/dev/null && getent hosts api.anthropic.com >/dev/null && break; sleep 5; done
while true; do
  claude --channels plugin:telegram@claude-plugins-official --permission-mode bypassPermissions
  echo "claude (mama) exited ($?), restarting in 15s..."; sleep 15
done
