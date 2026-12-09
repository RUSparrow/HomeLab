# osta-bot

Алерты по лотам osta.ee с кнопками **«👀 Следить» / «🚫 Забыть»**. Сами лоты ищет сторож на игровом ПК
(через Chrome: osta.ee закрыт для запросов не из браузера); сервер только отправляет сообщения и запоминает выбор.

Отдельный бот, а не @sparrow_homelab_bot: в том нажатия кнопок забирает плагин Claude и выбрасывает чужие.

## Части

- `osta_bot.py serve` — служба `osta-bot.service` (systemd --user): ловит нажатия, пишет выбор в
  `~/.local/share/osta-bot/state.json`, отмечает выбор в сообщении (кнопки остаются — выбор можно поменять).
- `osta-ssh` — принудительная команда SSH-ключа ПК (`authorized_keys`: `command="…/osta-ssh",restrict`). Ключ умеет только:
  - `ssh sparrow@spalab.duckdns.org` + текст в stdin → обычное уведомление `tg-notify` (как раньше);
  - `ssh sparrow@spalab.duckdns.org alert <лот>` + текст в stdin → алерт с кнопками;
  - `ssh sparrow@spalab.duckdns.org list` → `{"watch": [...], "forget": [...]}`.
- Baitguard на ПК (`security/baitguard/windows`) ходит своим ключом с `command="…/osta-ssh baitguard",restrict`. Этот ключ умеет только:
  - `bg-alert <id>` + текст → алерт с кнопками **«🗄 Карантин / 🗑 Удалить / ✅ Отпустить»**;
  - `bg-decisions` → `{id: "quarantine"|"delete"|"release"}` (ключ `bg` в `state.json`);
  - `bg-done <id>` → ПК выполнил решение;
  - `bg-note` + текст → обычное уведомление (обучение, «приманку вернул»).
- Тесты: `python3 -m unittest tools/osta-bot/test_osta_bot.py`.
- Нажимать кнопки может только ID из `~/.claude/channels/telegram/access.json`.

## Установка

1. Бот у @BotFather → токен в `tools/osta-bot/.env` (`TELEGRAM_BOT_TOKEN=…`, chmod 600, не в git).
2. Написать боту что угодно (иначе Telegram не даст ему писать первым).
3. `systemctl --user enable --now osta-bot`.

На ПК сторож вместо `tg-notify` для лотов вызывает `alert <лот>` и перед проверкой берёт `list`:
лоты из `forget` больше не присылает.
