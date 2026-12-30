"""Кто заходил на сайты за сутки (по журналу шлюза) и кого заблокировал fail2ban."""
import ipaddress
import re
import sqlite3
import time
from collections import defaultdict
from datetime import datetime

import docker
import requests

from app import lan
from app.metrics import ttl_cache
from app.settings import SERVER_IP

GATEWAY = "websites"
F2B_DB = "/data/fail2ban/fail2ban.sqlite3"
DAY = 86400

SITES = {
    "8080": "Панель", "8081": "Визитка", "8082": "Цены", "8083": "Граф", "8084": "Текст",
    "8085": "Белая линия", "8086": "Фургон", "8087": "Тент", "8088": "Файлы", "8089": "Стего",
    "8090": "Paperclip", "8091": "Печать", "8092": "Торренты", "8095": "Проверка", "8096": "Мэтчбокс",
    "8097": "Передача",
}

# Новый формат шлюза — с портом сайта; старый (main) — без него.
LINE = re.compile(r'^(\S+) (?:(\d+)|- \S+) \[([^\]]+)\] "(\S+) (\S+)[^"]*" (\d{3}) \S+ "[^"]*" "([^"]*)"')
ASSET = re.compile(r"^/(api|static|assets|grafana/(api|public|avatar))/|\.(js|css|map|png|jpe?g|svg|ico|webp|woff2?|json|wasm|mjs)(\?|$)")
BOT_UA = re.compile(r"bot|crawl|spider|scan|curl|wget|python|go-http|zgrab|censys|nmap|masscan|httpx|java/|libwww|^-$|^$", re.I)


def _where(ip: str) -> str:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return "интернет"
    if str(addr).startswith("192.168."):
        return "дом"
    if addr.is_private or addr.is_loopback:
        return "VPN"  # VPN и запросы с самого сервера приходят через шлюз Docker
    return "интернет"


def _device(ua: str) -> str:
    for key, name in (("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"), ("Windows", "Windows"),
                      ("Macintosh", "Mac"), ("CrKey", "Chromecast"), ("Tizen", "ТВ Samsung"), ("Linux", "Linux")):
        if key in ua:
            return name
    return "браузер"


def _site(port: str | None, path: str) -> str:
    if port == "8080" and path.startswith("/grafana"):
        return "Grafana"
    if port == "8080" and path.startswith("/network"):
        return "Сеть"
    return SITES.get(port or "", "")


@ttl_cache(60)
def visits() -> dict:
    try:
        raw = docker.from_env().containers.get(GATEWAY).logs(since=int(time.time()) - DAY, stderr=False)
    except Exception as exc:
        return {"available": False, "error": str(exc)}

    net = lan.status()
    names = {d["ip"]: d.get("name") for d in net.get("devices", []) if d.get("name")}
    own_ip = (net.get("router") or {}).get("external_ip")  # сам сервер по внешнему адресу
    assets = defaultdict(set)
    people = {}
    bots = defaultdict(lambda: {"requests": 0, "last": 0, "path": ""})
    site_views = defaultdict(int)
    site_people = defaultdict(set)

    for line in raw.decode("utf-8", "replace").splitlines():
        m = LINE.match(line)
        if not m:
            continue
        ip, port, ts, method, path, status, ua = m.groups()
        when = int(datetime.strptime(ts, "%d/%b/%Y:%H:%M:%S %z").timestamp())
        where, script = _where(ip), bool(BOT_UA.search(ua))
        if ip in (own_ip, SERVER_IP):
            continue
        if where == "интернет" and (script or int(status) >= 400):
            b = bots[ip]
            b["requests"] += 1
            if when >= b["last"]:
                b["last"], b["path"] = when, f"{method} {path}"[:80]
            continue
        if script or port in ("80", "443"):  # свои скрипты; короткие адреса — лишь редиректы
            continue
        key = (ip, ua)
        if ASSET.search(path):
            assets[key].add(when)  # настоящий браузер подгружает стили и скрипты, сканер — нет
            continue
        if method != "GET" or int(status) >= 400:
            continue
        site = _site(port, path)
        p = people.setdefault(key, {"ip": ip, "where": where, "device": _device(ua), "name": names.get(ip, ""),
                                    "views": 0, "last": 0, "times": set(), "sites": defaultdict(int)})
        p["views"] += 1
        p["times"].add(when)
        p["last"] = max(p["last"], when)
        if site:
            p["sites"][site] += 1
            site_views[site] += 1
            site_people[site].add(key)

    uas = defaultdict(int)
    for ip, _ in people:
        uas[ip] += 1
    for key, p in list(people.items()):
        # браузер грузит стили и скрипты сразу вместе со страницей, а не через часы
        loaded = any(t + d in assets[key] for t in p.pop("times") for d in range(-5, 31))
        # сканер: без стилей/скриптов или меняет «браузер» на каждом запросе
        if p["where"] == "интернет" and (not loaded or uas[p["ip"]] >= 3):
            b = bots[p["ip"]]
            b["requests"] += p["views"]
            b["last"] = max(b["last"], p["last"])
            for site in p["sites"]:
                site_views[site] -= p["sites"][site]
                site_people[site].discard(key)
            del people[key]
    site_views = {s: v for s, v in site_views.items() if v > 0}

    plist = sorted(people.values(), key=lambda p: -p["last"])
    for p in plist:
        p["sites"] = [s for s, _ in sorted(p["sites"].items(), key=lambda kv: -kv[1])]
    blist = sorted(({"ip": ip, **b} for ip, b in bots.items()), key=lambda b: -b["requests"])
    return {
        "available": True,
        "hours": 24,
        "visitors": len(plist),
        "views": sum(p["views"] for p in plist),
        "sites": [{"name": s, "views": v, "visitors": len(site_people[s])}
                  for s, v in sorted(site_views.items(), key=lambda kv: -kv[1])],
        "people": plist[:30],
        "bots": {"ips": len(blist), "requests": sum(b["requests"] for b in blist), "top": blist[:15]},
    }


_geo = {}  # ip → страна и город; адреса в банах повторяются, спрашиваем один раз


def _locate(ips: list[str]) -> dict:
    """Страна и город по IP (ip-api.com, без ключа). Наружу уходят только адреса из банов."""
    new = [ip for ip in ips if ip not in _geo]
    if new:
        try:
            res = requests.post("http://ip-api.com/batch?lang=ru&fields=status,query,country,countryCode,city",
                                json=new, timeout=4)
            res.raise_for_status()
            for r in res.json():
                _geo[r["query"]] = ({"code": r["countryCode"].lower(), "country": r["country"], "city": r["city"]}
                                    if r["status"] == "success" else None)
        except (requests.RequestException, ValueError, KeyError):
            pass  # без геолокации список всё равно полезен; повторим через минуту
    return _geo


@ttl_cache(60)
def fail2ban() -> dict:
    try:
        con = sqlite3.connect(f"file:{F2B_DB}?mode=ro", uri=True, timeout=2)
        now = int(time.time())
        rows = con.execute(
            "SELECT ip, jail, MAX(timeofban), COUNT(*), MAX(timeofban + bantime) FROM bans "
            "WHERE timeofban >= ? GROUP BY ip ORDER BY MAX(timeofban) DESC", (now - DAY,)).fetchall()
        bans_24h = con.execute("SELECT COUNT(*) FROM bans WHERE timeofban >= ?", (now - DAY,)).fetchone()[0]
        current = con.execute("SELECT COUNT(*) FROM bips WHERE bantime < 0 OR timeofban + bantime > ?", (now,)).fetchone()[0]
        con.close()
    except Exception as exc:
        return {"available": False, "error": str(exc)}
    ips_24h, rows = len(rows), rows[:40]
    geo = _locate([r[0] for r in rows])
    return {
        "available": True,
        "banned_now": current,
        "bans_24h": bans_24h,
        "ips_24h": ips_24h,
        "list": [{"ip": ip, "jail": jail, "time": t, "count": n, "active": until > now,
                  "geo": geo.get(ip)}
                 for ip, jail, t, n, until in rows],
    }
