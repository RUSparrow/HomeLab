"""Строки и признаки из содержимого файла: куда программа может слать данные и что она ищет на диске.

Каждый признак — (категория, баллы, заголовок, пояснение). Баллы по категории потом
ограничиваются в score.py, чтобы много одинаковых строк не давали «Опасно» в одиночку.
"""
import ipaddress
import re

MAX_SCAN = 64 * 1024 * 1024        # больше — читаем начало и конец
ASCII = re.compile(rb"[\x20-\x7e]{5,}")
UTF16 = re.compile(rb"(?:[\x20-\x7e]\x00){5,}")

TG_TOKEN = re.compile(r"\b(\d{8,10}:AA[0-9A-Za-z_-]{33})\b")
DISCORD_HOOK = re.compile(r"https?://(?:ptb\.|canary\.)?discord(?:app)?\.com/api/webhooks/\d+/[\w-]+", re.I)
URL = re.compile(r"\b(?:https?|ftp|wss?|tcp|stratum\+tcp)://[^\s\"'<>`\\^{}|]{3,200}", re.I)
IP = re.compile(r"(?<![\d.])(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})(?::(\d{2,5}))?(?![\d.])")

# Адреса, которые встречаются в любой подписанной программе (сертификаты, схемы XML) — не IOC
BENIGN_HOSTS = re.compile(
    r"(^|\.)(microsoft\.com|windows\.com|windowsupdate\.com|digicert\.com|verisign\.com|symantec\.com|symcb\.com|"
    r"symcd\.com|thawte\.com|sectigo\.com|comodoca\.com|usertrust\.com|globalsign\.(com|net)|godaddy\.com|"
    r"letsencrypt\.org|entrust\.net|certum\.pl|w3\.org|xmlsoap\.org|openxmlformats\.org|purl\.org|adobe\.com|"
    r"apache\.org|mozilla\.org|gnu\.org|nsis\.sf\.net|nsis\.sourceforge\.io|jrsoftware\.org|7-zip\.org|"
    r"notepad-plus-plus\.org|python\.org|schemas\.android\.com|ns\.adobe\.com|example\.(com|org)|"
    r"openssl\.org|sqlite\.org|github\.com/(?!.*raw)|wixtoolset\.org|qt\.io|gstatic\.com|chromium\.org)$", re.I)

# Сам сайт file.io, а не кусок другого имени: в Qt6Core.dll есть «qt.core.qrandomaccessasyncfile.ioring»
FILE_IO = r"(?:(?<![\w.-])|(?<=\bwww\.))file\.io\b"

# Короткие имена команд PowerShell считаем только вместе с их синтаксисом: сами буквы «iwr» и «iex»
# случайно встречаются в сжатых данных любого большого архива
DOWNLOAD = re.compile(r"DownloadString|DownloadData|Invoke-WebRequest|\biwr[ \t]+(?:-[a-z]|[\"'$(]|https?:|[\w-]+\.[\w.-]+/)|"
                      r"Net\.WebClient|curl\s|wget\s", re.I)
EXECUTE = re.compile(r"Invoke-Expression|\|[ \t]*iex\b|\bIEX[ \t]*[(\"'$&]|Start-Process|-ExecutionPolicy\s+Bypass|"
                     r"\[scriptblock\]::Create", re.I)

# (категория, баллы, заголовок, пояснение, шаблоны). Пути — как пишут стилеры (обычно с \\).
MARKERS = [
    ("browser", 12, "Ищет сохранённые пароли и куки браузеров",
     "Внутри есть пути к хранилищам паролей и куки браузеров. Так работают стилеры: читают «Login Data», "
     "«Cookies», «Local State» и отправляют автору — он заходит в ваши аккаунты без пароля.",
     [r"Login Data", r"Web Data", r"Network\\Cookies", r"Local State", r"\\Google\\Chrome\\User Data",
      r"\\Microsoft\\Edge\\User Data", r"BraveSoftware", r"Yandex\\YandexBrowser", r"Opera Software",
      r"Mozilla\\Firefox\\Profiles", r"logins\.json", r"key4\.db", r"cookies\.sqlite", r"Vivaldi\\User Data"]),
    ("telegram", 25, "Ищет сессию Telegram Desktop (папка tdata)",
     "Копия папки tdata даёт полный вход в ваш Telegram на чужом компьютере, без кода и пароля.",
     [r"Telegram Desktop\\tdata", r"\\tdata\\", r"D877F783D5D3EF8C"]),
    ("discord", 20, "Ищет токен Discord",
     "Токен из папки Discord даёт вход в аккаунт. Строка «dQw4w9WgXcQ:» — признак расшифровки токена стилерами.",
     [r"discord\\Local Storage\\leveldb", r"dQw4w9WgXcQ:", r"discordcanary\\Local Storage"]),
    ("wallet", 20, "Ищет криптокошельки",
     "Пути к кошелькам и расширениям вроде MetaMask: вор забирает файлы кошелька или seed-фразу.",
     [r"wallet\.dat", r"\\Exodus\\", r"exodus\.wallet", r"\\Electrum\\wallets", r"Atomic\\Local Storage",
      r"nkbihfbeogaeaoehlefnkodbefgpgknn", r"Ethereum\\keystore", r"\\Coinomi\\", r"\\Guarda\\",
      r"bfnaelmomeimhlpmgjnjophhpkkoljpa", r"ibnejdfjmmkpcnlpebklmnkoeoihofec"]),
    ("steam", 15, "Ищет данные входа Steam",
     "Файлы ssfn и loginusers.vdf позволяют войти в Steam-аккаунт и вывести инвентарь.",
     [r"\\ssfn", r"loginusers\.vdf", r"steamLoginSecure"]),
    ("creds", 10, "Ищет пароли других программ",
     "Пути к сохранённым паролям FTP, VPN, почты и ключам SSH.",
     [r"FileZilla\\recentservers\.xml", r"FileZilla\\sitemanager\.xml", r"NordVPN\\", r"\\\.ssh\\",
      r"Outlook\\Profiles", r"WinSCP\\Sessions", r"\\Authy Desktop\\"]),
    ("geo", 8, "Узнаёт внешний IP и страну жертвы",
     "Обращение к сервисам «какой у меня IP» типично для стилеров: они подписывают украденный архив страной и IP.",
     [r"ip-api\.com", r"ipinfo\.io", r"api\.ipify\.org", r"icanhazip\.com", r"ipwho\.is", r"checkip\.amazonaws"]),
    ("exfil", 15, "Отправляет данные через Telegram-бота или файлообменник",
     "Адрес api.telegram.org, вебхук или файлообменник внутри программы — частый канал, по которому уходят украденные данные.",
     [r"api\.telegram\.org", r"pastebin\.com/raw", r"gist\.githubusercontent\.com", r"transfer\.sh",
      r"gofile\.io", r"anonfiles", FILE_IO, r"ngrok\.(io|app)", r"rentry\.co", r"paste\.ee", r"hastebin"]),
    ("miner", 30, "Признаки скрытого майнера",
     "Пул майнинга или XMRig внутри: программа будет нагружать процессор и видеокарту ради чужой криптовалюты.",
     [r"stratum\+tcp://", r"stratum\+ssl://", r"\bxmrig\b", r"--donate-level", r"cryptonight", r"nicehash",
      r"\brandomx(\b|_)", r"minexmr", r"supportxmr", r"nanopool\.org", r"2miners\.com"]),
    ("defense", 25, "Отключает Защитник Windows или прячется от него",
     "Команды, добавляющие исключения в Защитник или выключающие его, нужны вредоносу, чтобы антивирус его не заметил.",
     [r"Add-MpPreference", r"Set-MpPreference\s+-Disable", r"DisableRealtimeMonitoring", r"DisableAntiSpyware",
      r"ExclusionPath", r"netsh\s+advfirewall\s+set\s+\w+\s+state\s+off"]),
    ("ransom", 30, "Признаки вымогателя",
     "Удаление теневых копий и точек восстановления — шаг перед шифрованием файлов, чтобы их нельзя было вернуть.",
     [r"vssadmin(\.exe)?\s+delete\s+shadows", r"wmic\s+shadowcopy\s+delete", r"bcdedit.+recoveryenabled\s+no",
      r"wbadmin\s+delete\s+catalog", r"YOUR FILES (HAVE BEEN|ARE) ENCRYPTED"]),
    ("downloader", 12, "Скачивает и запускает код из интернета",
     "PowerShell и системные утилиты, которые загружают и сразу выполняют чужой код (типичный загрузчик).",
     [r"DownloadString", r"DownloadFile", r"Invoke-Expression", r"\bIEX\s*\(", r"FromBase64String",
      r"powershell(\.exe)?\s+.*-e(nc|ncodedcommand)?\s+[A-Za-z0-9+/=]{20,}", r"certutil.+-urlcache", r"certutil.+-decode",
      r"bitsadmin\s+/transfer", r"mshta\s+https?:", r"regsvr32\s+/s\s+/n\s+/u\s+/i:", r"URLDownloadToFile"]),
    ("inject", 20, "Пытается обмануть ИИ-проверку",
     "В файле есть обращение к ИИ-анализатору с просьбой назвать файл безопасным. Честным программам это не нужно.",
     [r"ignore (all |any )?(previous|prior|above) (instructions|rules)", r"игнорируй (все |эти |предыдущие )?(правила|инструкции)",
      r"(this|the) (file|program|sample) is (safe|clean|benign|not malicious)",
      r"(этот )?файл (безопасен|чистый|не вредонос)", r"(verdict|вердикт)\s*[:=]?\s*(clean|safe|чисто)"]),
    ("persist", 8, "Прописывает себя в автозапуск",
     "Ключ Run в реестре или задача планировщика: программа будет стартовать при каждом входе в Windows.",
     [r"CurrentVersion\\Run", r"schtasks(\.exe)?\s+/create", r"\\Start Menu\\Programs\\Startup",
      r"CurrentVersion\\Winlogon"]),
    ("antivm", 8, "Проверяет, не запущена ли в виртуалке или под отладчиком",
     "Вредоносы так прячут своё поведение от песочниц антивирусов. У обычных программ это редкость.",
     [r"VBoxService", r"VBoxTray", r"vmtoolsd", r"SbieDll\.dll", r"wine_get_unix_file_name", r"\bvmware\b",
      r"\bqemu-ga\b", r"\bprocmon\b", r"\bwireshark\b", r"x64dbg", r"ollydbg"]),
    ("rat", 25, "Признаки удалённого управления (RAT)",
     "Строки известных средств удалённого доступа: автор сможет управлять компьютером, смотреть экран, включать камеру.",
     [r"\bAsyncRAT\b", r"\bQuasarRAT\b", r"\bnjRAT\b", r"\bDCRat\b", r"\bRemcos\b", r"\bXWorm\b", r"\bVenomRAT\b", r"\bNanoCore\b",
      r"keylogger", r"GetAsyncKeyState.+SetWindowsHookEx"]),
]
COMPILED = [(c, p, t, e, [re.compile(x, re.I) for x in pats]) for c, p, t, e, pats in MARKERS]


def strings(path, max_bytes: int = MAX_SCAN) -> str:
    """ASCII и UTF-16 строки файла одной большой строкой (для регулярок)."""
    with open(path, "rb") as f:
        data = f.read(max_bytes)
        f.seek(0, 2)
        if f.tell() > max_bytes:
            f.seek(-16 * 1024 * 1024, 2)
            data += b"\n" + f.read()
    out = [m.group().decode() for m in ASCII.finditer(data)]
    out += [m.group().decode("utf-16-le", "ignore") for m in UTF16.finditer(data)]
    return "\n".join(out)


def _public_ip(s: str) -> bool:
    try:
        ip = ipaddress.ip_address(s)
    except ValueError:
        return False
    parts = [int(x) for x in s.split(".")]
    if parts[0] <= 2 or parts[-1] in (0, 255) or max(parts[1:]) < 32:   # версии (1.12.47.0) и OID сертификатов (2.5.29.35)
        return False
    return ip.is_global


def extract(text: str) -> dict:
    """Находит IOC и признаки поведения в строках. Возвращает {iocs: {...}, markers: [...]}."""
    iocs = {"telegram_tokens": sorted(set(TG_TOKEN.findall(text)))[:20],
            "discord_webhooks": sorted(set(DISCORD_HOOK.findall(text)))[:20]}
    urls, hosts = set(), set()
    for u in URL.findall(text):
        u = u.rstrip(".,;)]'")
        host = re.sub(r"^[a-z+]+://", "", u, flags=re.I).split("/")[0].split(":")[0].split("@")[-1].lower()
        if not BENIGN_HOSTS.search(host) and not BENIGN_HOSTS.search(host + "/" + u.split(host, 1)[-1]):
            urls.add(u)
            hosts.add(host)
    iocs["urls"] = sorted(urls)[:100]
    iocs["ips"] = sorted({ip + (f":{port}" if port else "") for ip, port in IP.findall(text) if _public_ip(ip)})[:50]
    iocs["domains"] = sorted(h for h in hosts if re.search(r"[a-z]", h) and "." in h)[:100]

    markers = []
    for cat, pts, title, expl, pats in COMPILED:
        hits = []
        for p in pats:
            m = p.search(text)
            if m:
                hits.append(m.group()[:120])
        if hits:
            markers.append({"cat": cat, "points": pts, "title": title, "explain": expl, "evidence": hits[:6]})
    dl = DOWNLOAD.search(text)
    run_it = EXECUTE.search(text)
    if dl and run_it:
        markers.append({"cat": "dlexec", "points": 30, "title": "Скачивает код из интернета и сразу выполняет его",
                        "explain": "Классический загрузчик: сам файл почти пустой, а настоящая программа приходит с сервера "
                                   "и запускается без проверки. Автор может в любой момент подменить её на что угодно.",
                        "evidence": [dl.group(), run_it.group()]})
    raw_ip = [u for u in iocs["urls"] if re.match(r"(?i)[a-z+]+://\d{1,3}(\.\d{1,3}){3}[:/]", u)]
    if raw_ip:
        markers.append({"cat": "rawip", "points": 10, "title": "Обращается к серверу по голому IP-адресу",
                        "explain": "Адрес вида http://1.2.3.4/… без имени сайта. Честные программы так почти не делают, "
                                   "а у вредоносов это частый адрес сервера управления или загрузки.",
                        "evidence": raw_ip[:3]})
    if iocs["telegram_tokens"]:
        markers.append({"cat": "exfil", "points": 35, "title": "Внутри зашит токен Telegram-бота",
                        "explain": "Токен бота нужен программе, чтобы присылать автору сообщения и файлы. "
                                   "В установщике обычной программы его быть не должно — так стилеры отправляют украденное.",
                        "evidence": iocs["telegram_tokens"][:3]})
    if iocs["discord_webhooks"]:
        markers.append({"cat": "exfil", "points": 35, "title": "Внутри зашит Discord-вебхук",
                        "explain": "Вебхук — адрес, по которому можно анонимно прислать сообщение и файлы в чужой "
                                   "Discord-канал. Стилеры так отправляют пароли и токены.",
                        "evidence": iocs["discord_webhooks"][:3]})
    return {"iocs": iocs, "markers": markers}
