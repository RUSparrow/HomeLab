#!/usr/bin/env bash
# Сессия Claude Code, которая слушает Telegram-бота (плагин telegram, канал).
# Запускается в tmux-сессии "telegram" службой claude-telegram.service.
# Remote Control не умеет --channels, поэтому это отдельная сессия.
cd "$HOME/HomeLab" || exit 1
export PATH="$HOME/.bun/bin:$HOME/.local/bin:$PATH"   # плагин запускается через bun
# Ждём сеть и DNS (VPN, DuckDNS могут подниматься дольше)
for _ in $(seq 60); do getent hosts api.telegram.org >/dev/null && getent hosts api.anthropic.com >/dev/null && break; sleep 5; done
# Кнопка «Панель» в чате: панель Docker-стеков на 5 минут (panel.py), Claude в это время на паузе.
PANEL_RULE='Если из Telegram пришло сообщение ровно «Панель», выполни только `systemctl --user start tg-panel` и ничего не отвечай в Telegram: панель ответит сама, а плагин Telegram на 5 минут заморожен.'
while true; do
  claude --channels plugin:telegram@claude-plugins-official --permission-mode bypassPermissions \
    --append-system-prompt "$PANEL_RULE"
  echo "claude (telegram) exited ($?), restarting in 15s..."
  sleep 15
done
