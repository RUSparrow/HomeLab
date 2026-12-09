#!/usr/bin/env bash
# Ставит бота для мамы: sudo tools/mama-bot/install.sh (повторный запуск обновляет файлы).
# Токены (не в git) — вручную, см. README.md.
set -euo pipefail
SRC="$(cd "$(dirname "$0")" && pwd)"; H=/home/mama
id mama >/dev/null 2>&1 || useradd -m -s /bin/bash -c "Mama Telegram bot" mama
chmod 700 $H; loginctl enable-linger mama
as() { sudo -u mama -H env XDG_RUNTIME_DIR=/run/user/$(id -u mama) PATH=$H/.bun/bin:$H/.local/bin:/usr/bin:/bin "$@"; }
[ -x $H/.local/bin/claude ] || as bash -c 'cd ~ && curl -fsSL https://claude.ai/install.sh | bash'
install -d -o mama -g mama $H/.bun/bin $H/.local/bin $H/.config/systemd/user $H/.config/mama-bot $H/.claude/channels/telegram
[ -x $H/.bun/bin/bun ] || { curl -fsSL https://bun.sh/install | as bash; }
install -o mama -g mama -m 644 "$SRC/CLAUDE.md" $H/CLAUDE.md
install -o mama -g mama -m 755 "$SRC/remind" "$SRC/mama-send" "$SRC/mama-bot.sh" $H/.local/bin/
install -o mama -g mama -m 644 "$SRC/settings.json" $H/.claude/settings.json
# первый запуск без вопросов (тема, доверие папке)
python3 - $H/.claude.json <<'PY'
import json, sys, os
p = sys.argv[1]; d = json.load(open(p)) if os.path.exists(p) else {}
d["hasCompletedOnboarding"] = True
d.setdefault("projects", {}).setdefault("/home/mama", {})["hasTrustDialogAccepted"] = True
json.dump(d, open(p, "w"), indent=2)
PY
install -o mama -g mama -m 644 "$SRC/mama-bot.service" $H/.config/systemd/user/
as $H/.local/bin/claude plugin list 2>/dev/null | grep -q telegram@ || {
  as $H/.local/bin/claude plugin marketplace add anthropics/claude-plugins-official || true
  as $H/.local/bin/claude plugin install telegram@claude-plugins-official; }
chown -R mama:mama $H
as systemctl --user daemon-reload
as systemctl --user enable mama-bot.service
echo "Готово. Токены: $H/.claude/channels/telegram/.env и $H/.config/mama-bot/oauth.env, затем: sudo -u mama XDG_RUNTIME_DIR=/run/user/$(id -u mama) systemctl --user restart mama-bot"
