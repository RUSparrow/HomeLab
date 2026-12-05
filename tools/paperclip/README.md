# Paperclip

ИИ-агенты как компания: задачи, оргструктура, расписания, бюджеты на токены.
Сайт https://spalab.duckdns.org:8090 (`/paperclip`), вход по паролю.
Код — npm-пакет `paperclipai` (Node 24 из nvm), данные и конфиг — `~/.paperclip` (не в git).

## Первый запуск на новом сервере

Манифест ставит пакет и службу. Конфиг создаётся мастером, потом его надо поправить:

```bash
export PATH=~/.nvm/versions/node/v24.23.0/bin:$PATH
umask 022
timeout 60 paperclipai onboard --yes --bind lan --no-install-service   # создаст ~/.paperclip, потом прервётся
python3 - <<'PY'
import json, os
p = os.path.expanduser('~/.paperclip/instances/default/config.json'); d = json.load(open(p))
d['server'].update(bind='custom', host='172.17.0.1', port=3110, allowedHostnames=['spalab.duckdns.org', 'host.docker.internal'])
d['auth'].update(baseUrlMode='explicit', publicBaseUrl='https://spalab.duckdns.org:8090')
d['telemetry']['enabled'] = False
json.dump(d, open(p, 'w'), indent=2)
PY
systemctl --user restart paperclip
journalctl --user -u paperclip | grep 'Invite URL' | tail -1   # ссылка для первого админа
```

- Порт 3100 занят Loki, поэтому 3110. Адрес 172.17.0.1 (docker0) виден только с самого сервера
  и из контейнеров: шлюз ходит туда через `host.docker.internal`.
- После регистрации админа можно закрыть регистрацию: `auth.disableSignUp: true` в конфиге.
