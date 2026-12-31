"""Помощник qBittorrent: делает «как надо» каждый новый торрент и сообщает в Telegram.

Раз в несколько секунд опрашивает API qBittorrent (localhost — без пароля):
- новый торрент: фильм или сериал (сериал → /mnt/media/Serials), последовательная загрузка,
  первый и последний кусок, хватит ли места, сообщение «начал качать»;
- сериал: качаем по порядку серий (S01E01, S01E02…) через приоритеты файлов;
- как только есть начало видео — ffprobe и вердикт «пойдёт ли в Plex на каждом ТВ»;
- скачано — сообщение; серии с другим вердиктом, чем у первой, — отдельно;
- завис (2 дня без новых байт) — переопросить трекеры; 7 дней — сообщение.
"""
import json
import queue
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
import re
import shutil
import subprocess
import time
import urllib.parse
import urllib.error
import urllib.request

QBT = os.environ.get("QBT_URL", "http://127.0.0.1:8093")
TG_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TG_CHAT = os.environ.get("TELEGRAM_CHAT_ID", "")
STATE_FILE = "/data/state.json"
MEDIA = "/mnt/media"
SERIALS = "/mnt/media/Serials"
DROPS = ["/drop", "/mnt/media/torrents"]        # папки-приёмники .torrent (сами следим: inotify через Docker ненадёжен)
VIDEO_EXT = (".mkv", ".mp4", ".m4v", ".avi", ".ts", ".m2ts", ".mov", ".wmv", ".mpg", ".mpeg", ".webm")
TAG = "auto"
STALL_REANNOUNCE = 2 * 86400
STALL_NOTIFY = 7 * 86400


# ---------- qBittorrent и Telegram ----------

def api(path, **data):
    url = f"{QBT}/api/v2/{path}"
    body = urllib.parse.urlencode(data).encode() if data else None
    with urllib.request.urlopen(url, body, timeout=20) as r:
        raw = r.read().decode()
    try:
        return json.loads(raw)
    except ValueError:
        return raw


def add_torrent(path):
    """Добавить .torrent через API (multipart) и удалить файл."""
    boundary = "----homelab" + str(int(time.time() * 1000))
    data = open(path, "rb").read()
    body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"torrents\"; filename=\"x.torrent\"\r\n"
            f"Content-Type: application/x-bittorrent\r\n\r\n").encode() + data + f"\r\n--{boundary}--\r\n".encode()
    req = urllib.request.Request(f"{QBT}/api/v2/torrents/add", body,
                                 {"Content-Type": f"multipart/form-data; boundary={boundary}"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            answer = r.read().decode()
    except urllib.error.HTTPError as e:      # 409 — такой торрент уже есть, 415 — не торрент
        answer = f"Fails ({e.code})"
    if answer.strip().startswith("Fails"):
        notify(f"❗ Не смог добавить {os.path.basename(path)}: файл не похож на торрент (или такой уже качается). Удалил его.")
    os.remove(path)


def scan_drops():
    for d in DROPS:
        try:
            names = os.listdir(d)
        except OSError:
            continue
        for n in names:
            p = os.path.join(d, n)
            if n.lower().endswith(".torrent") and time.time() - os.path.getmtime(p) > 3:   # дописан до конца
                add_torrent(p)


def log(text):
    print(text.replace("\n", " | "), flush=True)


def notify(text):
    """В Telegram — только проблемы (просьба пользователя); остальное — в docker logs."""
    log(text)
    if not (TG_TOKEN and TG_CHAT):
        return
    body = urllib.parse.urlencode({"chat_id": TG_CHAT, "text": text}).encode()
    try:
        urllib.request.urlopen(f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage", body, timeout=15).read()
    except OSError as e:
        print("telegram:", e, flush=True)


def gb(n):
    return f"{n / 1e9:.1f} ГБ"


# ---------- Фильм или сериал, порядок серий ----------

EP_RE = re.compile(r"[Ss](\d{1,2})[ ._-]?[Ee](\d{1,3})|(\d{1,2})x(\d{2,3})|(?:серия|series|episode|ep)[ ._-]?(\d{1,3})", re.I)
SERIES_HINT = re.compile(r"[Ss]\d{1,2}([Ee]\d|[ ._-]|$)|сезон|season|серии|сериал|complete", re.I)


def is_video(name):
    return name.lower().endswith(VIDEO_EXT) and "sample" not in name.lower()


def episode_key(name):
    m = EP_RE.search(os.path.basename(name)) or EP_RE.search(name)
    if m:
        g = [int(x) if x else None for x in m.groups()]
        season = g[0] if g[0] is not None else (g[2] if g[2] is not None else 0)
        ep = g[1] if g[1] is not None else (g[3] if g[3] is not None else g[4])
        return (season, ep, name)
    nums = [int(x) for x in re.findall(r"\d+", os.path.basename(name))]
    return (999, nums[-1] if nums else 0, name)


def is_series(name, videos):
    big = max((f.get("size", 1) for f in videos), default=0)
    videos = [f for f in videos if f.get("size", 1) >= big * 0.3]   # трейлеры и «доп. материалы» не в счёт
    return len(videos) >= 2 or bool(SERIES_HINT.search(name)) or any(EP_RE.search(f["name"]) for f in videos)


def order_episodes(t, files, st):
    """Текущая серия — максимум, следующая — высокий, остальные — обычный. Пропущенные (0) не трогаем."""
    vids = sorted((f for f in files if is_video(f["name"]) and f["priority"] > 0), key=lambda f: episode_key(f["name"]))
    left = [f for f in vids if f["progress"] < 1]
    want = {}
    for i, f in enumerate(left):
        want[f["index"]] = 7 if i == 0 else 6 if i == 1 else 1
    by = {}
    for idx, p in want.items():
        if next(f for f in files if f["index"] == idx)["priority"] != p:
            by.setdefault(p, []).append(str(idx))
    for p, ids in by.items():
        api("torrents/filePrio", hash=t["hash"], id="|".join(ids), priority=p)


# ---------- Пойдёт ли в Plex ----------

# Телевизоры из Plex (plex.tv/devices). Plex Pass нет → перекодирует только процессор i7-4770.
TVS = [
    {"name": "Samsung 43\" 2019 (провод)", "uhd": True, "hdr10p": True, "mbps": 120},  # Remux 80 Мбит/с идёт без проблем
    {"name": "Samsung 55\" 2017 (Wi-Fi)", "uhd": True, "hdr10p": True, "mbps": 45},
    {"name": "Samsung 32\" 2020 (Wi-Fi)", "uhd": False, "hdr10p": False, "mbps": 30},
]
TV_CODECS = {"h264", "hevc", "mpeg4", "mpeg2video", "vc1", "vp9", "mjpeg"}
IMAGE_SUBS = {"hdmv_pgs_subtitle", "dvd_subtitle", "dvb_subtitle", "ass", "ssa"}


def ffprobe(path):
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_format",
             "-show_frames", "-read_intervals", "%+#1", "-select_streams", "v:0", path],
            capture_output=True, text=True, timeout=120).stdout
        v = json.loads(out)
        out = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", path],
                             capture_output=True, text=True, timeout=120).stdout
        v["all"] = json.loads(out).get("streams", [])
        return v if v.get("streams") else None
    except (subprocess.SubprocessError, ValueError):
        return None


def describe(p, size):
    s = p["streams"][0]
    side = [d.get("side_data_type", "") for d in s.get("side_data_list", [])]
    for fr in p.get("frames", []):
        side += [d.get("side_data_type", "") for d in fr.get("side_data_list", [])]
    dovi = next((d for d in s.get("side_data_list", []) if "DOVI" in d.get("side_data_type", "")), None)
    dur = float(p.get("format", {}).get("duration") or 0)
    return {
        "codec": s.get("codec_name", "?"),
        "w": int(s.get("width") or 0), "h": int(s.get("height") or 0),
        "bit10": "10" in (s.get("pix_fmt") or "") or "12" in (s.get("pix_fmt") or ""),
        "pq": s.get("color_transfer") == "smpte2084",
        "hlg": s.get("color_transfer") == "arib-std-b67",
        "hdr10p": any("2094-40" in x or "HDR10+" in x for x in side),
        "dv": dovi and int(dovi.get("dv_profile", 0)),
        "dv_compat": dovi and int(dovi.get("dv_bl_signal_compatibility_id", 0)),
        "interlaced": s.get("field_order", "progressive") not in ("progressive", "unknown"),
        "mbps": size * 8 / dur / 1e6 if dur else 0,
        "audio": sorted({a.get("codec_name", "?") for a in p["all"] if a.get("codec_type") == "audio"}),
        "subs": sorted({a.get("codec_name", "?") for a in p["all"] if a.get("codec_type") == "subtitle"}),
    }


def cpu_transcode(d):
    """До какого качества процессор (i7-4770, без Plex Pass) успеет перекодировать в реальном времени."""
    if d["dv"] == 5 or d["codec"] == "av1" and d["w"] > 1920:
        return None
    if d["w"] > 1920:
        return "1080p" if d["codec"] == "h264" and not d["bit10"] else None
    if d["codec"] in ("hevc", "vp9", "av1"):
        return "720p" if d["bit10"] or d["pq"] else "1080p"
    return "1080p" if d["w"] > 1280 else "720p"


def verdict(d):
    """→ (заголовок, строки по ТВ, главный ТВ без перекодирования?, совет)"""
    res = "4K" if d["w"] > 1920 else "1080p" if d["w"] > 1280 else "720p" if d["w"] > 720 else f"SD {d['h']}p"
    hdr = ("Dolby Vision " + str(d["dv"]) + (" + HDR10" if d["pq"] and d["dv_compat"] in (1, 6) else "")) if d["dv"] else \
        "HDR10+" if d["hdr10p"] else "HDR10" if d["pq"] else "HLG" if d["hlg"] else "SDR"
    head = f"{res} {hdr}, {d['codec'].upper()} {'10-bit' if d['bit10'] else '8-bit'}"
    if d["mbps"]:
        head += f", ~{d['mbps']:.0f} Мбит/с"
    if d["interlaced"]:
        head += ", чересстрочное"
    # фиолетовая картинка: DV без HDR10-слоя на ТВ без Dolby Vision (у Samsung DV нет совсем)
    purple = d["dv"] and not (d["pq"] and d["dv_compat"] in (1, 6)) and d["dv_compat"] != 2
    tc = cpu_transcode(d)
    lines, ok_main = [], False
    for i, tv in enumerate(TVS):
        problems = []
        if purple:
            problems.append("Dolby Vision без HDR10 — будет фиолетово-зелёная картинка")
        if d["codec"] not in TV_CODECS:
            problems.append(f"ТВ не умеет {d['codec']}")
        if d["w"] > 1920 and not tv["uhd"]:
            problems.append("ТВ Full HD, 4K не примет")
        if (d["pq"] or d["hlg"]) and not tv["uhd"]:
            problems.append("ТВ без HDR — блёклые цвета")
        if d["mbps"] > tv["mbps"]:
            problems.append(f"поток {d['mbps']:.0f} Мбит/с, сеть до ~{tv['mbps']} — будет подгружаться")
        if not problems:
            shown = "HDR10" if d["dv"] or (d["hdr10p"] and not tv["hdr10p"]) else hdr   # Dolby Vision Samsung не умеет
            lines.append(f"✅ {tv['name']}: как есть, {res} {shown}")
            ok_main |= i == 0
        elif tc and not purple:
            lines.append(f"⚠️ {tv['name']}: {problems[0]}; сервер перекодирует до {tc}")
            ok_main |= i == 0
        else:
            lines.append(f"❌ {tv['name']}: {problems[0]}; перекодировать процессор не потянет")
    notes = []
    bad_audio = sorted(set(d["audio"]) & {"dts", "truehd", "mlp"})
    if bad_audio:
        notes.append(f"звук {'/'.join(bad_audio).upper()} Samsung не играет — Plex перекодирует только звук, это легко")
    if set(d["subs"]) & IMAGE_SUBS:
        notes.append("субтитры PGS/ASS: если их включить, видео перекодируется" + (" — на 4K не пойдёт" if d["w"] > 1920 else ""))
    tip = ""
    if purple:
        tip = "Ищи раздачу с HDR10 или SDR (не «DV» без «HDR»)."
    elif not ok_main and d["mbps"] > TVS[0]["mbps"]:
        tip = f"Слишком тяжёлый файл (Remux?). Ищи WEB-DL или BDRip до ~{TVS[0]['mbps'] // 2} Мбит/с."
    elif not ok_main:
        tip = "Ищи раздачу 1080p H.264/HEVC или 4K HEVC HDR10 без Dolby Vision."
    return head, lines, ok_main, notes, tip


def report(title, d):
    head, lines, ok, notes, tip = verdict(d)
    msg = f"{title}\n{head}\n" + "\n".join(lines)
    if notes:
        msg += "\n" + "\n".join("• " + n for n in notes)
    if tip:
        msg += "\n" + tip
    return msg, ok


# ---------- Главный цикл ----------

def load():
    try:
        return json.load(open(STATE_FILE))
    except (OSError, ValueError):
        return {}


def save(state):
    tmp = STATE_FILE + ".tmp"
    json.dump(state, open(tmp, "w"), ensure_ascii=False)
    os.replace(tmp, STATE_FILE)


def fpath(t, f):
    return os.path.join(t["save_path"], f["name"])


def setup(t, files, st):
    videos = [f for f in files if is_video(f["name"])]
    series = is_series(t["name"], videos)
    if series and os.path.normpath(t["save_path"]) == MEDIA:
        api("torrents/setLocation", hashes=t["hash"], location=SERIALS)
    if not t.get("seq_dl"):
        api("torrents/toggleSequentialDownload", hashes=t["hash"])
    if not t.get("f_l_piece_prio"):
        api("torrents/toggleFirstLastPiecePrio", hashes=t["hash"])
    api("torrents/addTags", hashes=t["hash"], tags=TAG)
    free = shutil.disk_usage(MEDIA).free
    need = t.get("amount_left") or t["size"]
    msg = f"⬇️ Начал качать {'сериал' if series else 'фильм'}: {t['name']}\n{gb(t['size'])}"
    if series:
        msg += f", серий: {len(videos)} — по порядку, начиная с первой"
    msg += f" → {'Serials' if series else 'Фильмы'}"
    log(msg)
    if need > free:
        notify(f"❗ {t['name']}: не хватит места — нужно {gb(need)}, свободно {gb(free)}")
    st.update(series=series, added=time.time())


def probe_first(t, files, st):
    vids = sorted((f for f in files if is_video(f["name"]) and f["priority"] > 0),
                  key=lambda f: episode_key(f["name"]) if st.get("series") else -f["size"])
    if not vids:
        st["probed"] = True
        return
    f = vids[0]
    if f["progress"] * f["size"] < min(30e6, f["size"]):
        return
    p = ffprobe(fpath(t, f))
    if not p:
        if f["progress"] >= 1:
            notify(f"❓ {t['name']}: ffprobe не смог прочитать {f['name']} — файл, похоже, битый")
            st["probed"] = True
        return
    d = describe(p, f["size"])
    msg, ok = report(f"🎬 Проверка для Plex: {os.path.basename(f['name'])}", d)
    (log if ok else notify)(msg)          # пишем, только если на основном ТВ не пойдёт
    st.update(probed=True, head=verdict(d)[0], ok=ok)


def finish(t, files, st):
    took = time.time() - st.get("added", time.time())
    took = f"{took / 3600:.1f} ч" if took >= 3600 else f"{took / 60:.0f} мин"
    log(f"✅ Скачано: {t['name']} ({gb(t['size'])} за {took})")
    msg = f"⚠️ {t['name']} скачан, но"
    if st.get("series"):
        odd = []
        for f in files:
            if is_video(f["name"]) and f["priority"] > 0:
                p = ffprobe(fpath(t, f))
                if p:
                    h, _, ok, _, _ = verdict(describe(p, f["size"]))
                    if not ok and st.get("ok", True):    # первая серия шла — о плохих сериях не знаешь
                        odd.append(f"{os.path.basename(f['name'])}: {h}")
        if odd:
            notify(msg + " на основном ТВ не пойдут серии:\n" + "\n".join(odd[:10]))
    st["done"] = True


def stalled(t, st, now):
    got = t.get("downloaded", 0)
    if got != st.get("last_bytes"):
        st.update(last_bytes=got, last_change=now, reannounced=False, stall_told=False)
        return
    idle = now - st.get("last_change", now)
    if idle > STALL_REANNOUNCE and not st.get("reannounced"):
        api("torrents/reannounce", hashes=t["hash"])
        st["reannounced"] = True
    if idle > STALL_NOTIFY and not st.get("stall_told"):
        av = t.get("availability", -1)
        why = "ни у кого нет полной копии — докачать не получится" if 0 <= av < 1 else "сидов нет или они не отвечают"
        notify(f"🐢 {t['name']} стоит {idle / 86400:.0f} дн. на {t['progress'] * 100:.0f}%: {why}.\n"
               f"Лучше найти другую раздачу и удалить эту в /torrent.")
        st["stall_told"] = True


def tick(state):
    now = time.time()
    scan_drops()
    torrents = api("torrents/info")
    alive = set()
    for t in torrents:
        h = t["hash"]
        alive.add(h)
        st = state.setdefault(h, {})
        if not t.get("has_metadata", True) or t["size"] <= 0:
            continue                     # магнит ещё ищет описание
        if t["progress"] >= 1 and not t["state"].startswith(("moving", "checking")) \
                and not os.path.exists(t["content_path"]):
            st["gone"] = st.get("gone", 0) + 1
            if st["gone"] >= 3:                      # 30 с подряд нет на диске — удалили через Файлы/Plex
                api("torrents/delete", hashes=h, deleteFiles="false")
                log(f"🗑 {t['name']}: файлы удалены с диска — убрал и торрент")
            continue
        st["gone"] = 0
        files = api("torrents/files", hash=h)
        if TAG not in (t.get("tags") or "").split(", ") and "series" not in st:
            setup(t, files, st)
            continue
        if t["progress"] < 1:
            if st.get("series"):
                order_episodes(t, files, st)
            if not t["state"].startswith(("paused", "stopped", "queued", "checking")):
                stalled(t, st, now)
            else:
                st["last_change"] = now
        if not st.get("probed"):
            probe_first(t, files, st)
        if t["progress"] >= 1 and not st.get("done"):
            finish(t, files, st)
    pause_tick(state, now)
    for h in list(state):
        if h not in alive and not h.startswith("_"):
            del state[h]


def apply_prefs():
    """Настройки qBittorrent живут в git (prefs.json) — применяем при каждом старте помощника."""
    os.makedirs(f"{MEDIA}/torrents", exist_ok=True)       # папка-приёмник .torrent
    prefs = open(os.path.join(os.path.dirname(__file__), "prefs.json")).read()
    for _ in range(60):
        try:
            api("app/setPreferences", json=prefs)
            return
        except OSError:
            time.sleep(5)


# ---------- Пауза на время: кнопки на сайте /torrent (шлюз → 172.17.0.1:8094) ----------

commands = queue.Queue()
status = {"paused_until": None}


def pause_tick(state, now):
    while not commands.empty():
        cmd, hours = commands.get()
        p = state.get("_pause")
        if cmd == "pause":
            active = [t["hash"] for t in api("torrents/info")
                      if not t["state"].startswith(("stopped", "paused"))]
            hashes = sorted(set(active) | set(p["hashes"] if p else []))
            if active:
                api("torrents/stop", hashes="|".join(active))
            state["_pause"] = {"until": now + hours * 3600, "hashes": hashes}
        elif cmd == "resume" and p:
            state["_pause"].update(until=now, manual=True)
    p = state.get("_pause")
    if p and now >= p["until"]:
        if p["hashes"]:
            api("torrents/start", hashes="|".join(p["hashes"]))
        del state["_pause"]
        if not p.get("manual"):
            log("▶️ Пауза кончилась: торренты снова качают")
        p = None
    status["paused_until"] = p["until"] if p else None


class Control(BaseHTTPRequestHandler):
    def _send(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self._send(200, status)

    def do_POST(self):
        q = urllib.parse.urlparse(self.path)
        hours = float((urllib.parse.parse_qs(q.query).get("hours") or ["1"])[0])
        if q.path.endswith("/pause") and 0 < hours <= 24:
            commands.put(("pause", hours))
            status["paused_until"] = time.time() + hours * 3600
        elif q.path.endswith("/resume"):
            commands.put(("resume", 0))
            status["paused_until"] = None
        else:
            return self._send(400, {"error": "pause?hours=1..24 или resume"})
        self._send(200, status)

    def log_message(self, *a):
        pass


def main():
    apply_prefs()
    state = load()
    server = ThreadingHTTPServer((os.environ.get("CONTROL_ADDR", "172.17.0.1"), 8094), Control)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    while True:
        try:
            tick(state)
            save(state)
        except Exception as e:           # qBittorrent перезапускается — подождём
            print("ошибка:", repr(e), flush=True)
        time.sleep(10)


if __name__ == "__main__":
    main()
