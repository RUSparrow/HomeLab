<!-- OPENWIKI:START -->

## OpenWiki

See [AGENTS.md](AGENTS.md) for OpenWiki agent instructions.

## Граф проекта (graphify)

Перед широким поиском по репозиторию сначала смотри граф, а не читай файлы подряд: это экономит токены.
- `graphify-out/GRAPH_REPORT.md`: хабы, сообщества, связи.
- `graphify query "<вопрос>"`, `graphify explain "<узел>"`, `graphify path "A" "B"`, `graphify affected "<узел>"`: точечные ответы по `graphify-out/graph.json`.

После изменений кода пересобери граф (только AST, без LLM) и обнови страницу на :8083:
`graphify update . --force && cp graphify-out/graph.html graph.html`. `graph.html` и `graphify-out/` в git не хранятся.

<!-- OPENWIKI:END -->

## Чек-лист изменений

После любого изменения сервера пройди [MAINTENANCE.md](MAINTENANCE.md): git, манифест Ansible, `.env.example`, списки Server Monitor, граф.

## Карта проекта (читать в начале каждой сессии)

Сервер ProDesk (Ubuntu, LAN 192.168.0.176). Сайты — https://spalab.duckdns.org/<сайт> (/graph, /files, /print, /torrent, /prices, /text, /card, /send, /line, /furgon, /tent, /matchbox, /grafana; корень — панель): шлюз перекидывает на https://spalab.duckdns.org:<порт>. Имя указывает на LAN-адрес. Claude — единственный, кто его ведёт: git — источник правды,
каждое изменение коммитится и пушится. Пользователь пишет по-русски и часто с телефона.

| Папка | Что там | Где смотреть |
|---|---|---|
| `web/gateway` | nginx: все сайты на портах 8080–8097 по HTTPS (Let's Encrypt, имя в `tls.conf`, продление — `homelab-cert.timer`); Grafana через `/grafana/` | `nginx.conf`, `tls.conf` |
| `web/server-monitor` | панель :8080 (FastAPI + JS), спидтест, экспорт в Prometheus; вкладка «Сеть» — устройства домашней сети без входа в роутер (ARP хоста, mDNS/NetBIOS/UPnP, порты, проброшенные порты роутера; `lan.py`) | `backend/app/*.py`, `frontend/js/app.js` |
| `web/business-card` | визитка :8081 (данные в `profile.json`, не в git) | |
| `web/pricefinder` | поисковик цен :8082, API на 172.30.0.1:8003, база PostgreSQL на хосте | `bot.py`, `stores.py`, `api/main.py` |
| `web/graph` | 3D-граф проекта :8083 | |
| `web/files` | файлы проекта :8088 + папка «Plex» (медиадиски, всегда первая `/mnt/media`, своя корзина на тех же дисках, 1 день): просмотр, правка (CodeMirror, подсказки + локальный ИИ), загрузка, перенос, удаление в корзину `.trash/` (30 дней); скрытое .gitignore не видно и не трогается; без пароля, защита от чужих сайтов — заголовок `X-Files-Action`; FTP :21 (пассивные 30000–30009) включается кнопкой, пароль новый при каждом включении, там же «Открыть в FileZilla / WinSCP»; кнопка Syncthing — пауза папки на ПК пользователя (ссылки `homelab:` → `tools/pc-links`); веб-плеер `/play/…` в стиле VLC Modern (ffmpeg: оригинал или 1080p/720p с HDR→SDR, кодирует iGPU через VAAPI, на ТВ и для 4K HDR по умолчанию 720p, строка на поток в `docker logs files-browser`; дорожки, субтитры из MKV и .srt, серии, «продолжить» в `data/watch.json`) | `server.py`, `ops.py`, `ftp.py`, `media.py`, `static/player.js` |
| `web/transfer` | передача файлов :8097 (`/send`): файл до 20 ГБ, загрузка кусками с докачкой и ссылка `/f/…` (24 ч, до 7 дней, пароль по желанию, всего до 50 ГБ, лежат в `/mnt/media/.transfer`) или напрямую `/d/…` — WebRTC между браузерами, иначе через WebSocket сервера без записи на диск; скачали все файлы — удаляются через 4 часа; языки — `web/lang.js`; открыта всем в интернете через Funnel `ts-send`: https://send.tail360cae.ts.net, гостям — до 20 ГБ и 50 ссылок с адреса; правка страницы — пересборка образа | `server.py`, `web/app.js` |
| `web/print` | печать :8091 (`/print`): PDF и Word (LibreOffice → PDF в `print-api`, без интернета), предпросмотр листов, поля, масштаб, сдвиг перетаскиванием; готовый PDF собирает браузер (pdf.js + pdf-lib), печать — диалог браузера или на HP Laser через CUPS хоста; то же приложением для Windows/macOS/Linux (Electron, `desktop/`, сборки в `web/download/`, не в git) | `web/js/app.js`, `api/server.py`, `desktop/README.md` |
| `web/textcheck` | проверка текста :8084 (LanguageTool; эстонский — Vabamorf в `textcheck-api`) + локальный ИИ Ollama (Qwen2.5-Coder 1.5B, 4 ядра, модели в `ollama/`): подсказки кода в редакторе :8088; порты наружу не открыты | |
| `web/matchbox` | Мэтчбокс :8096 (`/matchbox`): виш-лист фильмов и свайпы вместе; Rust, свой приватный репозиторий RUSparrow/matchbox (в `.gitignore`), наружу — Tailscale Funnel `ts-matchbox` | `README.md` там |
| `web/cargo` | сайты грузоперевозок :8085–8087, общий 3D-планировщик | `shared/` |
| `monitoring/` | Prometheus :9090, Grafana :3000, Loki, Alloy, экспортёры | дашборды: `grafana/dashboards/build.py` → JSON |
| `tools/autodealfinder` | выгодные авто с ss.com → Telegram-группа | |
| `tools/claude-rc`, `claude-telegram`, `graphify-watch` | службы `systemd --user`: Remote Control, Telegram-бот, автообновление графа | |
| `tools/syncthing` :8384 | | |
| `tools/pc-links` | обработчик ссылок `homelab:` на Windows-ПК (FileZilla с входом, пауза Syncthing); ставится там `install.ps1` | `README.md` |
| `vpn/amnezia`, `vpn/duckdns` | VPN — путь пользователя к серверу; имена клиентов на панели — по диапазонам портов, `name-ports.sh` (повторить, если Amnezia пересоздала контейнер) | **не трогать без подтверждения** |
| `security/` | fail2ban (SSH: час → сутки → чёрный список, ступень общая у соседей по /24, скрипт `ban-step`; сайты из интернета: `/.env`, `wp-…`, `.php` → сразу чёрный список, через `web/gateway/guard.inc`; разбанить — `sudo fail2ban-client unban <IP>`), `ssh-alert` (вход по SSH → Telegram; чужой вход → обрыв связи и SSH только из дома и VPN; вернуть — `sudo ssh-alert open`; служба root), ClamAV (ночной таймер, только изменённые файлы), Baitguard — приманки для программ-воров (служба root; версия для игрового ПК — `baitguard/windows`, кнопки через osta-bot) | `baitguard/README.md` |
| `media/` | Plex (нативный, не Docker), Samba; торренты :8092 (`/torrent`): qBittorrent в сети хоста + помощник (папки-приёмники `~/HomeLab/torrents` и `/mnt/media/torrents`, фильм/сериал, порядок серий, ffprobe-проверка «пойдёт ли в Plex» и зависшие → Telegram; настройки — `helper/prefs.json`) | `torrent/README.md`, `torrent/helper/helper.py` |
| `games/minecraft` | :55555, запускается вручную | |
| `ansible/` | манифест: установка всего сервера на новый ПК | `README.md`, `group_vars/all.yml` |

С чего начинать:
- Где что лежит в коде — сначала граф: `graphify query "…"` или `graphify-out/GRAPH_REPORT.md`, а не чтение файлов подряд.
- Как живой сервер: `docker ps`, `curl -s localhost:8080/api/metrics`, логи — `docker logs <имя>`.
- Сайт поменял — посмотри результат сам: скриншот через Playwright (см. память `browser-screenshots`).
- Закончил изменение — пройди [MAINTENANCE.md](MAINTENANCE.md).
- Пароль sudo — в `~/.config/homelab/credentials`; секреты — только в `.env` (репозиторий публичный).
- Готово или нужен ответ — короткое push-уведомление на телефон.
