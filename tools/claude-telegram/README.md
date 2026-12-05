# claude-telegram

Отдельная сессия Claude Code, которая слушает Telegram-бота (@sparrow_homelab_bot)
через канал плагина `telegram@claude-plugins-official`. Remote Control не умеет
`--channels`, поэтому это вторая сессия рядом с `claude-rc`.

- Запуск: `systemctl --user start claude-telegram` (tmux-сессия `telegram`, `tmux attach -t telegram`).
- Плагин работает на bun (`~/.bun/bin`), скрипт добавляет его в `PATH`.
- Токен бота — `~/.claude/channels/telegram/.env` (chmod 600, **не в git**).
- Кто может писать боту — `~/.claude/channels/telegram/access.json`; держим `allowlist`.

## Кнопка «Панель»

Внизу чата с ботом есть постоянная кнопка «Панель». Claude получает это слово и запускает
`systemctl --user start tg-panel`: `panel.py` замораживает плагин Telegram (SIGSTOP), сам
показывает Docker-стеки с кнопками «Включить / Выключить / Перезапустить» (через API Server Monitor,
с его же проверками) и через 5 минут или по «Закрыть» размораживает плагин (SIGCONT). Разговор Claude
при этом не теряется. VPN (`amnezia-awg2`) и `duckdns` панель не трогает, шлюз и саму панель
не даёт выключить Server Monitor. Служба размораживает плагин и в `ExecStopPost`, если скрипт упадёт.

## Уведомления из любой сессии: `tg-notify`

`tg-notify "текст"` (или `echo текст | tg-notify`) — сообщение пользователю от этого же бота.
Ссылка `~/.local/bin/tg-notify` (ставит манифест). Токен берётся из `~/.claude/channels/telegram/.env`,
получатель — единственный ID в `access.json`; в скрипте секретов нет. Отправка (`sendMessage`) не мешает
сессии `claude-telegram`, которая читает входящие (`getUpdates`). Описано в глобальном `~/.claude/CLAUDE.md`,
поэтому о команде знает любая сессия Claude на сервере.
