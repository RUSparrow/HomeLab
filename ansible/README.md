# Ansible: HomeLab на новом компьютере

Два плейбука, общие настройки — в `group_vars/all.yml`.

| Плейбук | Что делает |
|---|---|
| `install-homelab.yml` | Ставит всё, что есть на сервере сейчас: пакеты, Docker, Plex, PostgreSQL для PriceFinder, Samba, fail2ban и его экспортёр, таймер ClamAV, Baitguard (приманки), все Docker-сервисы в правильном порядке, uv/bun/Claude Code/graphify и службы автозапуска. Повторный запуск безопасен. |
| `update-server.yml` | Скачивает новые образы и пересоздаёт изменившиеся контейнеры по тому же списку проектов. |

## Установка на новый ПК

```bash
# 1. Ubuntu Server 24.04+, пользователь sparrow. Ansible целиком (с коллекциями):
sudo apt install -y git ansible

# 2. Репозиторий
git clone https://github.com/rusparrow/homelab.git ~/HomeLab
cd ~/HomeLab

# 3. Секреты — их нет в git. Скопируйте примеры и заполните:
cp vpn/duckdns/.env.example vpn/duckdns/.env
cp tools/autodealfinder/.env.example tools/autodealfinder/.env
cp web/pricefinder/.env.example web/pricefinder/.env   # придумать пароль базы
#    плюс из бэкапа: web/business-card/profile.json

# 4. Диски медиатеки: UUID дисков (lsblk -f) — в ansible/group_vars/all.yml → data_disks

# 5. Установка
cd ansible
ansible-playbook install-homelab.yml -K
```

В конце плейбук печатает, что осталось сделать руками:

1. **VPN Amnezia** — ставится приложением AmneziaVPN по SSH. Манифест VPN, файрвол и SSH
   не трогает: ошибка там отрезает доступ к серверу (правила — в `~/.claude/CLAUDE.md`).
2. **Claude Code** — войти (`claude`) и поставить плагины `frontend-design` и `telegram`.
3. **Telegram-бот Claude** — токен в `~/.claude/channels/telegram/.env`, привязка `/telegram:access`.
4. **Plex** — привязать к аккаунту, библиотеку восстановить из бэкапа `/var/lib/plexmediaserver`.
5. **Данные из бэкапа** — мир Minecraft, Syncthing, база PriceFinder (по желанию: она пересобирается поиском).
6. **Paperclip** — первый запуск и правка конфига: `tools/paperclip/README.md`.
7. **Tailscale Funnel** — вход по ссылке из `docker logs` (контейнеры `tailscale`, `ts-line`, `ts-furgon`, `ts-tent`, `ts-send`) или их папки `data` из бэкапа.

## HTTPS сайтов

Сайты 8080–8090 работают по HTTPS с сертификатом Let's Encrypt на имя из `web/gateway/tls.conf`
(DuckDNS-имя, указывающее на LAN-адрес). Выпускает и продлевает `web/gateway/renew-cert.sh`
(DNS-проверка через токен DuckDNS, порты наружу не нужны) по таймеру `homelab-cert.timer`.
Без токена ставится временный самоподписанный сертификат — шлюз стартует, браузер предупредит.
Короткие адреса `https://<имя>/graph`, `/files` … (порт 443) шлюз перекидывает на порты сайтов; `http://` (порт 80) — на https.

## Частичный запуск

Теги: `base`, `docker`, `plex`, `storage`, `samba`, `security`, `postgres`, `clamav`, `apps`, `user`.

```bash
ansible-playbook install-homelab.yml -K --tags apps          # только Docker-сервисы
ansible-playbook install-homelab.yml -K --check --diff       # что изменится, ничего не меняя
```

## Что важно знать

- **Порядок сервисов** — `compose_projects`. Сервисы мониторинга и Server Monitor подключаются к
  сети `monitoring`, веб-шлюз — к сетям Server Monitor, PriceFinder и проверки текста, поэтому
  сети создаются заранее, а шлюз стартует последним.
- **Сеть `price-watcher_default`** создаётся с подсетью `172.30.0.0/16`: API PriceFinder слушает
  `172.30.0.1:8003`, а nginx-шлюз ходит туда.
- **Владельцы папок данных** — пользователи контейнеров (Grafana 472, Loki 10001, Prometheus 65534,
  ClamAV 100). Если поменять на `sparrow`, эти сервисы перестанут писать данные.
- **Docker** ставится из репозитория Ubuntu (`docker.io`, `docker-compose-v2`) — как на сервере.
- **Приложение ТВ «YouTube без рекламы»** (`tools/hometube`) вручную: Tizen Studio CLI, сертификат и ключи из бэкапа
  `~/.config/homelab` и `~/tizen-studio-data` (см. `tools/hometube/README.md`), затем `tools/hometube/publish.sh`.

## Проверка на «чистом ПК»

```bash
ansible/test/run-test.sh          # ~25 мин; --keep — оставить машину, --clean — удалить
```

Скрипт поднимает Ubuntu 24.04 с systemd в Docker-контейнере (настоящая ВМ на ProDesk не
поднимается: VT-x выключен в BIOS), ставит всё по шагам выше с пустыми секретами и запускает
плейбук дважды. Второй прогон должен дать `changed=0`. Сеть хоста скрипт не трогает.

Пройдено 2026-11-28: все сервисы и сайты 8080–8087 поднимаются, повтор — `changed=0`.
Рабочий сервер приведён к манифесту: `--check` на нём даёт `changed=0` (2026-11-28).
Ограничения стенда: нет дисков медиатеки, VPN, входа в Claude/Plex и настоящих токенов.
