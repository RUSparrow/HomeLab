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

### На игровом ПК (Windows)

Токен бота на ПК не копируем. ПК шлёт текст по SSH на сервер, отправляет сервер:
1. На ПК: `windows/tg-notify.ps1` → `%USERPROFILE%\.claude\tg-notify.ps1`; ключ
   `ssh-keygen -t ed25519 -f %USERPROFILE%\.ssh\homelab_notify -N "" -C "gaming-pc tg-notify"`.
2. На сервере открытый ключ — в `~/.ssh/authorized_keys` **с ограничением**:
   `command="/home/sparrow/HomeLab/tools/osta-bot/osta-ssh",restrict ssh-ed25519 AAAA... gaming-pc tg-notify`
   (`restrict` запрещает терминал, проброс портов и т. д.; ключ умеет только уведомление, алерт по лоту и список — см. `tools/osta-bot/README.md`).
3. В `%USERPROFILE%\.claude\CLAUDE.md` на ПК — раздел про `tg-notify`, чтобы о нём знала любая сессия.

Сервер ищется по имени `spalab.duckdns.org` (указывает на адрес в локальной сети), так что вне дома нужен VPN.
