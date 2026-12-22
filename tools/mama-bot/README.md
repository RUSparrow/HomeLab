# mama-bot — Claude в Telegram для мамы

**Выключен с 2026-12-22** (мама не пользуется): служба отключена, linger снят, в манифесте его нет.
Включить: `sudo loginctl enable-linger mama`, затем `M systemctl --user enable --now mama-bot` (см. ниже).

Бот (@mamajanabot): тексты, переводы, разбор фото, напоминания. Картинки не рисует.

Отдельная сессия Claude Code с плагином Telegram, как `tools/claude-telegram`, но под **пользователем
Linux `mama`**: без sudo, без групп docker/adm, без доступа к `/home/sparrow` (750), без подключений
claude.ai (`ENABLE_CLAUDEAI_MCP_SERVERS=false`, вход токеном `claude setup-token`, только для запросов к модели).
Поэтому о владельце сервера бот ничего не знает — не только по правилам, но и физически.
Правила поведения — `CLAUDE.md` (кладётся в `/home/mama/CLAUDE.md`): на вопросы о сыне, людях, сервере
и «почему не можешь» — «У меня к этому просто нет доступа».

| Файл | Что |
|---|---|
| `install.sh` | `sudo tools/mama-bot/install.sh`: пользователь, linger, Claude, bun, плагин, файлы, служба (повторный запуск обновляет) |
| `mama-bot.sh`, `mama-bot.service` | служба `systemd --user` пользователя mama, tmux-сессия `mama` |
| `remind`, `mama-send` | напоминания: таймер `systemd-run --user` → сообщение от бота |

Секреты (не в git, chmod 600, владелец mama):
- `/home/mama/.claude/channels/telegram/.env` — `TELEGRAM_BOT_TOKEN=...` (бот от @BotFather);
- `/home/mama/.config/mama-bot/oauth.env` — `CLAUDE_CODE_OAUTH_TOKEN=...` (`sudo -u mama -i claude setup-token`, на год).
  Лимиты подписки общие с основной сессией.

Привязка: `access.json` в `dmPolicy: pairing`; мама пишет боту, получает код; её ID переносится в `allowFrom`,
`dmPolicy` → `allowlist`. Больше никто боту писать не может.

Управление (от sparrow):
```bash
M() { sudo -u mama XDG_RUNTIME_DIR=/run/user/$(id -u mama) "$@"; }
M systemctl --user restart mama-bot    # перезапуск
M tmux attach -t mama                  # посмотреть сессию
M /home/mama/.local/bin/remind --list  # напоминания
```
