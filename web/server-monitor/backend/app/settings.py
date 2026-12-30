"""Названия клиентов и сетевые настройки Server Monitor."""

# LAN-адрес сервера. Фронтенд подменяет его на адрес, по которому
# открыта панель, поэтому ссылки работают и через VPN.
SERVER_IP = "192.168.0.176"

DUCKDNS_DOMAIN = "rusparrow.duckdns.org"
GAME_SERVER_ADDRESS = f"{DUCKDNS_DOMAIN}:55555"

AMNEZIA_CLIENT_NAMES = {
    "10.8.1.1": "Ubuntu Admin",
    "10.8.1.2": "Pasha",
    "10.8.1.3": "Windows Admin",
    "10.8.1.4": "OnePlus",
    "10.8.1.5": "Legion",
    "10.8.1.6": "Karina",
    "10.8.1.7": "Jano4ka",
}

DOCKER_DESCRIPTIONS = {
    "aperisolve-web": "AperiSolve (:8089): поиск скрытых данных в картинках",
    "aperisolve-worker": "AperiSolve: анализаторы (zsteg, binwalk…), без интернета",
    "aperisolve-cron": "AperiSolve: чистка старых результатов",
    "aperisolve-postgres": "AperiSolve: база",
    "aperisolve-redis": "AperiSolve: очередь задач",
    "alloy": "Сбор логов и телеметрии",
    "autodealfinder": "Выгодные авто с ss.com → Telegram",
    "cargo": "Сайты грузоперевозок (:8085–8087) в интернет через Tailscale Funnel",
    "isponsorblocktv": "Пропуск рекламы YouTube на ТВ Samsung",
    "amnezia-awg2": "VPN-сервер Amnezia",
    "clamav": "Антивирусная проверка файлов",
    "deploy-agent": "Агент развертывания",
    "duckdns": "Обновление домена DuckDNS",
    "qbittorrent": "Торренты (:8092): qBittorrent + VueTorrent, качает прямо в медиатеку Plex",
    "torrent-helper": "Торренты: фильм/сериал, порядок серий, проверка «пойдёт ли в Plex», зависшие → Telegram",
    "files-browser": "Файлы проекта (:8088): просмотр, правка, загрузка, FTP по кнопке (:21)",
    "ollama": "Локальный ИИ: подсказки кода в редакторе :8088",
    "fail2ban-exporter": "Метрики Fail2ban",
    "grafana": "Панели мониторинга",
    "languagetool": "Проверка орфографии и грамматики",
    "loki": "Хранение и поиск логов",
    "minecraft": "Игровой сервер Minecraft",
    "minecraft-backup": "Резервные копии Minecraft",
    "node-exporter": "Метрики системы",
    "plex": "Медиасервер Plex",
    "pricefinder-api": "API мониторинга цен",
    "pricefinder-web": "Веб-интерфейс PriceFinder",
    "filecheck-api": "Проверка файлов (:8095): страница, очередь, поиск хэшей в MalwareBazaar/VirusTotal",
    "filecheck-worker": "Проверка файлов: распаковка, ClamAV, YARA, capa — без сети",
    "print-api": "Печать (:8091): Word → PDF (LibreOffice) и отправка на принтер",
    "prometheus": "Сбор и хранение метрик",
    "server-monitor": "Панель мониторинга сервера",
    "smartctl-exporter": "Метрики состояния дисков",
    "syncthing": "Синхронизация файлов",
    "homeassistant": "Home Assistant (:8123): умный дом — свет и питание ПК, MCP для Claude",
    "tailscale": "Tailscale Funnel: HTTPS-адрес *.ts.net для MCP-сервера Home Assistant (Claude)",
    "ts-line": "Tailscale Funnel: сайт «Белая линия» (:8085) в интернет, line.*.ts.net",
    "ts-furgon": "Tailscale Funnel: сайт «Фургон за час» (:8086) в интернет, furgon.*.ts.net",
    "ts-tent": "Tailscale Funnel: сайт «Тент Б» (:8087) в интернет, tent.*.ts.net",
    "matchbox": "Мэтчбокс (:8096): виш-лист фильмов и сериалов, свайпы вместе",
    "transfer": "Передача файлов (:8097): по ссылке через сервер или напрямую между устройствами",
    "ts-send": "Tailscale Funnel: передача файлов (:8097) в интернет, send.*.ts.net",
    "ts-matchbox": "Tailscale Funnel: Мэтчбокс (:8096) в интернет, matchbox.*.ts.net",
    "textcheck-api": "Формы слов и эстонская орфография (Vabamorf)",
    "website": "Веб-сайт",
    "websites": "Веб-шлюз для сайтов",
}

# Порты контейнеров с network_mode: host — Docker их не показывает.
HOST_NETWORK_PORTS = {
    "amnezia-awg2": ["45180/udp"],
    "plex": ["32400/tcp"],
}

# Явные ссылки для сервисов, у которых их нельзя надёжно угадать по портам.
# {ip} заменяется на SERVER_IP. Пустая строка — ссылки нет, только подпись.
# Сайты за шлюзом — по HTTPS на его портах (на голый HTTP порт с TLS не отвечает).
TS_NET = "tail360cae.ts.net"
LINK_OVERRIDES = {
    "plex": ("http://{ip}:32400/web", None),
    "server-monitor": ("https://{ip}:8080", None),
    "grafana": ("https://{ip}:8080/grafana/", None),
    "languagetool": ("https://{ip}:8084", None),
    "pricefinder-api": ("https://{ip}:8082", None),
    "files-browser": ("https://{ip}:8088", None),
    "aperisolve-web": ("https://{ip}:8089", None),
    "print-api": ("https://{ip}:8091", None),
    "qbittorrent": ("https://{ip}:8092", None),
    "filecheck-api": ("https://{ip}:8095", None),
    "matchbox": ("https://{ip}:8096", None),
    "transfer": ("https://{ip}:8097", None),
    "homeassistant": ("http://{ip}:8123", None),
    "websites": ("https://{ip}:8080", None),
    # Наружу через Tailscale Funnel
    "ts-line": (f"https://line.{TS_NET}", None),
    "ts-furgon": (f"https://furgon.{TS_NET}", None),
    "ts-tent": (f"https://tent.{TS_NET}", None),
    "ts-send": (f"https://send.{TS_NET}", None),
    "ts-matchbox": (f"https://matchbox.{TS_NET}", None),
    # Группа простая, бот в ней не админ — приглашение не создать, ведём в чат бота.
    "autodealfinder": ("https://t.me/AutoDealFinderBot", None),
    "minecraft": ("", GAME_SERVER_ADDRESS),
    "duckdns": ("", DUCKDNS_DOMAIN),
    # Своя ссылка: сам клиент AmneziaVPN на ПК её не регистрирует, это делает vpn/amnezia/amnezia-open.reg (один раз на ПК)
    "amnezia-awg2": ("amneziavpn:open", "Открыть AmneziaVPN на ПК"),
}
