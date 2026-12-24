"""Устройства домашней сети: кто подключён сейчас, как называется и что на нём открыто.

Без входа в роутер. Раз в 5 минут (и по кнопке) панель шлёт по пакету на каждый адрес
подсети — ядро хоста при этом спрашивает MAC по ARP. Таблицу ARP хоста видно через
/proc/1/net/arp (у контейнера pid: host). Дальше по каждому живому адресу:
имя из mDNS (телефоны, колонки, принтеры, ТВ) и NetBIOS (Windows), модель из UPnP,
производитель по MAC (база IEEE из пакета ieee-data), открытые порты из короткого списка.
У роутера по UPnP ещё внешний IP и проброшенные порты. Кого видели раньше — помним
30 дней в /state/lan.json: так видно новые устройства и тех, кто ушёл из сети.
"""
import csv
import json
import os
import re
import socket
import struct
import threading
import time
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from ipaddress import IPv4Address, IPv4Network
from pathlib import Path

IFACE = os.getenv("LAN_IFACE", "eno1")
STATE_FILE = Path(os.getenv("LAN_FILE", "/state/lan.json"))
OUI_FILE = Path("/usr/share/ieee-data/oui.csv")
INTERVAL = 300
FORGET_AFTER = 30 * 86400
HISTORY = 86400  # сколько хранить отметки «кто был в сети» и трафик роутера
HOST = "/proc/1/net"  # сеть хоста (pid: host)

# Порт → что это значит для человека
PORTS = {
    22: "SSH", 53: "DNS", 80: "веб", 443: "веб HTTPS", 139: "NetBIOS", 445: "общие папки (SMB)",
    548: "AFP (Mac)", 554: "видео RTSP (камера)", 631: "печать IPP", 1883: "MQTT",
    3389: "удалённый рабочий стол", 5000: "NAS / веб", 5900: "VNC", 7000: "AirPlay",
    8001: "Samsung TV", 8008: "Chromecast", 8009: "Chromecast", 8080: "веб",
    8123: "Home Assistant", 9100: "печать RAW", 32400: "Plex", 62078: "iPhone / iPad",
}

KINDS = {
    "router": "Роутер", "server": "Сервер", "computer": "Компьютер", "phone": "Телефон",
    "tv": "Телевизор", "speaker": "Колонка", "printer": "Принтер", "iot": "Умный дом",
    "unknown": "Устройство",
}

_lock = threading.Lock()
_running = threading.Event()
_state = {"devices": {}, "router": {}, "scanned_at": None, "duration": None, "error": None}
_oui: dict | None = None


# ---------- адреса хоста ----------

def _host_net() -> tuple[IPv4Network, str, str]:
    """Подсеть, адрес сервера и роутер на IFACE — из таблиц хоста."""
    net = gw = None
    for line in open(f"{HOST}/route").read().splitlines()[1:]:
        f = line.split()
        if f[0] != IFACE:
            continue
        dest, gate, mask = (str(IPv4Address(struct.pack("<I", int(x, 16)))) for x in (f[1], f[2], f[7]))
        if dest == "0.0.0.0":
            gw = gate
        elif net is None:
            net = IPv4Network(f"{dest}/{mask}")
    if net is None:
        raise RuntimeError(f"нет маршрута через {IFACE}")
    # Свой адрес: в fib_trie за ним идёт строка «/32 host LOCAL»
    trie = open(f"{HOST}/fib_trie").read()
    me = next((ip for ip in re.findall(r"\|-- ([\d.]+)\n\s+/32 host LOCAL", trie)
               if IPv4Address(ip) in net), "")
    return net, me, gw or ""


def _arp() -> dict[str, str]:
    out = {}
    for line in open(f"{HOST}/arp").read().splitlines()[1:]:
        ip, _, flags, mac, _, dev = line.split()
        if dev == IFACE and int(flags, 16) & 2 and mac != "00:00:00:00:00:00":
            out[ip] = mac
    return out


def _hostname() -> str:
    try:
        return open("/host/etc/hostname").read().strip()
    except OSError:
        return socket.gethostname()


def _vendor(mac: str) -> str:
    global _oui
    if int(mac[1], 16) & 2:
        return "случайный MAC"  # телефоны и ноутбуки прячут настоящий MAC
    if _oui is None:
        _oui = {}
        try:
            with OUI_FILE.open(encoding="utf-8", errors="ignore") as f:
                for row in csv.reader(f):
                    if len(row) > 2:
                        _oui[row[1].upper()] = row[2].strip()
        except OSError:
            pass
    return _oui.get(mac.replace(":", "")[:6].upper(), "")


# ---------- имена ----------

def _dns_name(data: bytes, pos: int) -> tuple[str, int]:
    labels, end = [], None
    while data[pos]:
        if data[pos] >= 0xC0:  # сжатие: указатель на имя выше
            end = end or pos + 2
            pos = ((data[pos] & 0x3F) << 8) | data[pos + 1]
            continue
        labels.append(data[pos + 1:pos + 1 + data[pos]].decode(errors="ignore"))
        pos += data[pos] + 1
    return ".".join(labels), end or pos + 1


def _mdns(ip: str) -> str:
    """Обратный запрос PTR прямо на устройство (порт 5353): «yandex-station-….local»."""
    qname = b"".join(bytes([len(p)]) + p.encode() for p in reversed(ip.split("."))) + b"\x07in-addr\x04arpa\x00"
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(1.5)
            s.sendto(b"\x12\x34\x00\x00\x00\x01\x00\x00\x00\x00\x00\x00" + qname + b"\x00\x0c\x00\x01", (ip, 5353))
            data = s.recv(2048)
        if struct.unpack(">H", data[6:8])[0] == 0:
            return ""
        pos = _dns_name(data, 12)[1] + 4 if struct.unpack(">H", data[4:6])[0] else 12
        pos = _dns_name(data, pos)[1] + 10  # имя ответа, type, class, ttl, rdlength
        return _dns_name(data, pos)[0].removesuffix(".local")
    except (OSError, IndexError, struct.error):
        return ""


def _netbios(ip: str) -> str:
    """Имя компьютера Windows (запрос NBSTAT на 137/udp)."""
    q = b"\xab\xcd\x00\x00\x00\x01\x00\x00\x00\x00\x00\x00\x20CKAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA\x00\x00\x21\x00\x01"
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(1.5)
            s.sendto(q, (ip, 137))
            data = s.recv(2048)
        pos = 12 + 34 + 4 + 6  # заголовок, имя, type+class, ttl+rdlength
        for i in range(data[pos]):
            entry = data[pos + 1 + i * 18:pos + 19 + i * 18]
            if entry[15] == 0 and not entry[16] & 0x80:  # имя компьютера, не группа
                return entry[:15].decode(errors="ignore").strip()
    except (OSError, IndexError):
        pass
    return ""


def _ssdp(ips: list[str]) -> dict[str, str]:
    """UPnP: кто отозвался на M-SEARCH и где лежит его описание (XML)."""
    msg = (b'M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: "ssdp:discover"\r\n'
           b"MX: 1\r\nST: upnp:rootdevice\r\n\r\n")
    found = {}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.settimeout(0.3)
        for ip in ips:
            try:
                s.sendto(msg, (ip, 1900))
            except OSError:
                pass
        end = time.monotonic() + 2.5
        while time.monotonic() < end:
            try:
                data, (ip, _) = s.recvfrom(4096)
            except socket.timeout:
                continue
            m = re.search(rb"(?im)^location:\s*(\S+)", data)
            if m and ip not in found:
                found[ip] = m.group(1).decode(errors="ignore")
    return found


def _upnp_info(url: str) -> dict:
    try:
        with urllib.request.urlopen(url, timeout=3) as r:
            root = ET.fromstring(r.read(200_000))
    except Exception:
        return {}
    ns = {"u": root.tag[1:].split("}")[0]} if root.tag.startswith("{") else {}
    p = "u:" if ns else ""
    dev = root.find(f"{p}device", ns)
    if dev is None:
        return {}
    info = {k: (dev.findtext(f"{p}{k}", "", ns) or "").strip()
            for k in ("friendlyName", "manufacturer", "modelName", "modelNumber")}
    # Служба WAN у роутера: через неё внешний IP и проброшенные порты
    for svc in root.iter(f"{{{ns['u']}}}service" if ns else "service"):
        stype = svc.findtext(f"{p}serviceType", "", ns)
        if "WANIPConnection" in stype or "WANPPPConnection" in stype:
            info["wan"] = (urllib.request.urljoin(url, svc.findtext(f"{p}controlURL", "", ns)), stype)
        if "WANCommonInterfaceConfig" in stype:  # счётчики байт интернета
            info["wancfg"] = (urllib.request.urljoin(url, svc.findtext(f"{p}controlURL", "", ns)), stype)
    return {k: v for k, v in info.items() if v}


def _soap(url: str, stype: str, action: str, args: str = "") -> str:
    body = (f'<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
            f's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
            f'<u:{action} xmlns:u="{stype}">{args}</u:{action}></s:Body></s:Envelope>').encode()
    req = urllib.request.Request(url, body, {"Content-Type": 'text/xml; charset="utf-8"',
                                             "SOAPAction": f'"{stype}#{action}"'})
    with urllib.request.urlopen(req, timeout=3) as r:
        return r.read(50_000).decode(errors="ignore")


def _router_wan(wan: tuple[str, str], cfg: tuple[str, str] | None) -> dict:
    url, stype = wan
    out = {"forwards": []}
    if cfg:  # всего байт через интернет с включения роутера (у TP-Link счётчик 32-битный)
        for key, action in (("rx", "GetTotalBytesReceived"), ("tx", "GetTotalBytesSent")):
            try:
                out[key] = int(re.search(r"<NewTotalBytes\w+>(\d+)<", _soap(*cfg, action)).group(1))
            except Exception:
                pass
    try:
        m = re.search(r"<NewExternalIPAddress>([^<]*)<", _soap(url, stype, "GetExternalIPAddress"))
        out["external_ip"] = m.group(1) if m else ""
        for i in range(64):
            xml = _soap(url, stype, "GetGenericPortMappingEntry",
                        f"<NewPortMappingIndex>{i}</NewPortMappingIndex>")
            get = lambda tag: (re.search(rf"<{tag}>([^<]*)<", xml) or [None, ""])[1]
            out["forwards"].append({"port": get("NewExternalPort"), "proto": get("NewProtocol"),
                                    "to": get("NewInternalClient"), "to_port": get("NewInternalPort"),
                                    "what": get("NewPortMappingDescription")})
    except Exception:
        pass  # после последней записи роутер отвечает ошибкой — это конец списка
    return out


def _ports(ip: str) -> list[int]:
    def probe(port):
        try:
            with socket.create_connection((ip, port), timeout=0.8):
                return port
        except OSError:
            return None
    with ThreadPoolExecutor(len(PORTS)) as ex:
        return [p for p in ex.map(probe, PORTS) if p]


def _kind(d: dict, ip: str, me: str, gw: str) -> str:
    text = " ".join([d.get("name", ""), d.get("vendor", ""), d.get("model", "")]).lower()
    ports = set(d.get("ports", []))
    if ip == gw:
        return "router"
    if ip == me:
        return "server"
    if ports & {631, 9100} or "printer" in text or "laserjet" in text:
        return "printer"
    if 8001 in ports or re.search(r"\btv\b|television|bravia|webos|tizen", text) or "samsung" in text and d.get("upnp"):
        return "tv"
    if re.search(r"station|speaker|sonos|echo|homepod|alexa|nest", text):
        return "speaker"
    if 62078 in ports or re.search(r"iphone|ipad|android|galaxy|pixel|redmi", text):
        return "phone"
    if d.get("netbios") or ports & {445, 3389, 548, 22}:
        return "computer"
    if re.search(r"espressif|tuya|shelly|xiaomi|yeelight|sonoff|ring|tp-link.*plug|aqara", text):
        return "iot"
    if d.get("vendor") == "случайный MAC":
        return "phone"
    return "unknown"


# ---------- скан ----------

def scan() -> None:
    if _running.is_set():
        return
    _running.set()
    t0 = time.time()
    try:
        net, me, gw = _host_net()
        ips = [str(ip) for ip in net.hosts() if str(ip) != me]
        # Пакет на каждый адрес: ядро хоста спросит MAC по ARP. Кого нет — за ~8 с станет FAILED.
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            for ip in ips:
                try:
                    s.sendto(b"", (ip, 9))
                except OSError:
                    pass
        time.sleep(9)
        arp = _arp()
        alive = sorted(arp, key=lambda ip: IPv4Address(ip))
        locations = _ssdp(alive)

        def probe(ip):
            mdns, nb = _mdns(ip), _netbios(ip)
            upnp = _upnp_info(locations[ip]) if ip in locations else {}
            d = {"ip": ip, "mac": arp[ip], "vendor": _vendor(arp[ip]), "ports": _ports(ip),
                 "mdns": mdns, "netbios": nb, "upnp": {k: v for k, v in upnp.items() if k not in ("wan", "wancfg")}}
            d["model"] = " ".join(x for x in (upnp.get("manufacturer"), upnp.get("modelName"),
                                              upnp.get("modelNumber")) if x)
            if 8001 in d["ports"]:  # Samsung TV сам говорит имя и модель
                try:
                    with urllib.request.urlopen(f"http://{ip}:8001/api/v2/", timeout=3) as r:
                        tv = json.load(r).get("device", {})
                    upnp.setdefault("friendlyName", tv.get("name", ""))
                    d["model"] = d["model"] or tv.get("modelName", "")
                except Exception:
                    pass
            d["name"] = upnp.get("friendlyName") or mdns or nb
            if ip == gw and "wan" in upnp:
                d["wan"] = _router_wan(upnp["wan"], upnp.get("wancfg"))
            return d

        with ThreadPoolExecutor(16) as ex:
            found = list(ex.map(probe, alive))
        if me:  # сам сервер в своей таблице ARP не значится
            found.append({"ip": me, "mac": open(f"/sys/class/net/{IFACE}/address").read().strip(),
                          "vendor": "", "ports": _ports(me), "mdns": "", "netbios": "", "upnp": {},
                          "model": "", "name": _hostname()})

        now = int(time.time())
        with _lock:
            devices = _state["devices"]
            router = next((d.get("wan") for d in found if d.get("wan")), {})
            hist = [h for h in _state.get("history", []) if now - h["t"] <= HISTORY]
            hist.append({"t": now, "on": [d["mac"] for d in found], "rx": router.get("rx"), "tx": router.get("tx")})
            _state["history"] = hist
            for d in found:
                wan = d.pop("wan", None)
                if wan is not None:
                    _state["router"] = wan
                old = devices.get(d["mac"], {})
                d["name"] = d["name"] or old.get("name", "")  # имя могло не прийти в этот раз
                d["kind"] = _kind(d, d["ip"], me, gw)
                d["first_seen"] = old.get("first_seen", now)
                d["last_seen"] = now
                devices[d["mac"]] = d
            for mac in [m for m, d in devices.items() if now - d["last_seen"] > FORGET_AFTER]:
                del devices[mac]
            _state.setdefault("since", now)  # с какого скана помним: «новое» — только после него
            _state.update(scanned_at=now, duration=round(time.time() - t0, 1), error=None,
                          subnet=str(net), server_ip=me, gateway=gw)
            _save()
    except Exception as exc:
        with _lock:
            _state["error"] = str(exc)
    finally:
        _running.clear()


def _save():
    try:
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = STATE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(_state, ensure_ascii=False))
        tmp.replace(STATE_FILE)
    except OSError:
        pass


def _loop():
    time.sleep(30)  # не мешать старту панели
    while True:
        scan()
        time.sleep(INTERVAL)


def start():
    try:
        _state.update(json.loads(STATE_FILE.read_text()))
    except (OSError, ValueError):
        pass
    _state["error"] = None
    threading.Thread(target=_loop, name="lan", daemon=True).start()


def status() -> dict:
    with _lock:
        devs = [dict(d, online=d["last_seen"] == _state["scanned_at"]) for d in _state["devices"].values()]
        out = {k: v for k, v in _state.items() if k not in ("devices", "history")}
        hist = list(_state.get("history", []))
    devs.sort(key=lambda d: (not d["online"], IPv4Address(d["ip"])))
    for d in devs:
        d["kind_label"] = KINDS[d["kind"]]
        d["services"] = [f"{p} {PORTS[p]}" for p in d["ports"]]
        d["presence"] = "".join("1" if d["mac"] in h["on"] else "0" for h in hist)
    # Трафик между соседними сканами; счётчик роутера переполняется на 4 ГБ и сбрасывается при перезагрузке
    def delta(p, h, key):
        if not p or h["t"] - p["t"] > 3 * INTERVAL or p.get(key) is None or h.get(key) is None:
            return None  # первый замер или долгий перерыв
        n = h[key] - p[key] if h[key] >= p[key] else h[key] + 2**32 - p[key]
        return n if n < 2**31 else None
    # Трафик между соседними сканами, по отметке на каждый скан (как presence у устройств)
    timeline = [[h["t"], delta(p, h, "rx"), delta(p, h, "tx")] for p, h in zip([None] + hist[:-1], hist)]
    out.update(devices=devs, timeline=timeline, running=_running.is_set(), interval=INTERVAL)
    return out
