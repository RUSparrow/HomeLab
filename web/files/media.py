"""Веб-плеер для фильмов и сериалов с медиадисков (страница /play/…).

Браузер не умеет MKV, AC3/DTS и чаще всего HEVC, поэтому видео идёт через ffmpeg потоком fMP4:
- «Оригинал» — видео как есть (браузеры с HEVC/AV1 играют 4K сами), звук в AAC стерео;
- «1080p» / «720p» — перекодирование в H.264, HDR переводится в обычные цвета.
Перемотка — новый поток с нужной секунды (?t=). Субтитры из MKV достаются в WebVTT одним проходом
по файлу в фоне. Где остановился — в data/watch.json (папка скрыта .gitignore).
"""
import hashlib
import json
import os
import posixpath
import re
import subprocess
import threading
import time

VIDEO = {".mkv", ".mp4", ".m4v", ".avi", ".mov", ".webm", ".ts", ".m2ts", ".wmv", ".mpg", ".mpeg", ".flv"}
SUB_FILES = {".srt", ".vtt"}
TEXT_SUBS = {"subrip", "ass", "ssa", "webvtt", "mov_text", "text"}
HDR = {"smpte2084", "arib-std-b67"}
QUALITY = {"1080": (1920, "8M"), "720": (1280, "4M")}   # наибольшая ширина, предел битрейта
MAX_STREAMS = 3   # больше — гасим самый старый поток (перемотки, забытые вкладки)
SUB_CACHE = os.environ.get("SUB_CACHE", "/tmp/subs")
TONEMAP = "zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv"


def is_video(path):
    return posixpath.splitext(path)[1].lower() in VIDEO


def natural(name):
    """Серия 2 раньше серии 10."""
    return [int(p) if p.isdigit() else p.lower() for p in re.split(r"(\d+)", name)]


def codec_mime(v):
    """Строка кодека для canPlayType: по ней браузер скажет, сможет ли играть оригинал. None — только перекодировать."""
    c, prof = v.get("codec_name"), v.get("profile") or ""
    if c == "hevc":
        return "hvc1.2.4.L153.B0" if "10" in prof else "hvc1.1.6.L153.B0"
    if c == "h264":
        return "avc1.640033" if (v.get("pix_fmt") or "").startswith("yuv420p") and "10" not in prof else None
    if c == "av1":
        return "av01.0.12M.10" if "10" in (v.get("pix_fmt") or "") else "av01.0.12M.08"
    if c == "vp9":
        return "vp09.00.50.08"
    return None


# ---------- сведения о файле ----------
_probe_cache = {}


def probe(full):
    st = os.stat(full)
    key = (full, st.st_mtime, st.st_size)
    if key not in _probe_cache:
        out = subprocess.run(["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", full],
                             capture_output=True, timeout=60).stdout
        _probe_cache[key] = parse_probe(json.loads(out or b"{}"))
    return _probe_cache[key]


def parse_probe(data):
    streams = data.get("streams", [])
    fmt = data.get("format", {})
    vids = [s for s in streams if s.get("codec_type") == "video" and not (s.get("disposition") or {}).get("attached_pic")]
    v = vids[0] if vids else {}
    tag = lambda s, k: (s.get("tags") or {}).get(k) or (s.get("tags") or {}).get(k.upper()) or ""
    disp = lambda s, k: bool((s.get("disposition") or {}).get(k))
    return {
        "duration": float(fmt.get("duration") or v.get("duration") or 0),
        "start": float(fmt.get("start_time") or 0),
        "video": {
            "codec": v.get("codec_name", ""), "mime": codec_mime(v) if v else None,
            "width": v.get("width", 0), "height": v.get("height", 0),
            "hdr": v.get("color_transfer") in HDR,
        } if v else None,
        "audio": [{"title": tag(s, "title"), "lang": tag(s, "language"), "codec": s.get("codec_name", ""),
                   "channels": s.get("channels", 0), "default": disp(s, "default")}
                  for s in streams if s.get("codec_type") == "audio"],
        "subs": [{"title": tag(s, "title"), "lang": tag(s, "language"), "text": s.get("codec_name") in TEXT_SUBS,
                  "forced": disp(s, "forced")}
                 for s in streams if s.get("codec_type") == "subtitle"],
    }


def keyframe(full, t, start=0.0):
    """Ближайший ключевой кадр не позже t: «оригинал» без перекодирования может начаться только с него."""
    if t <= 0:
        return 0.0
    a = start + max(0.0, t - 20)
    # по пакетам, без декодирования: 4K HEVC иначе считается секундами
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-read_intervals",
                          f"{a:.3f}%{start + t + 0.2:.3f}", "-show_entries", "packet=pts_time,flags",
                          "-of", "csv=p=0", full], capture_output=True, timeout=30).stdout.decode()
    best = 0.0
    for line in out.split():
        pts, _, flags = line.partition(",")
        try:
            k = float(pts) - start
        except ValueError:
            continue
        if "K" in flags and k <= t + 0.05:
            best = max(best, k)
    return round(best, 3)


# ---------- поток ----------
VAAPI_DEVICE = "/dev/dri/renderD128"
_vaapi = []


def vaapi():
    """Кодирует ли встроенная видеокарта H.264 (VAAPI). Процессору остаётся декодировать 4K и переводить HDR:
    на i7-4770 это 1,2× реального времени вместо 1,0× с x264. Нет карты — кодирует процессор."""
    if not _vaapi:
        ok = os.path.exists(VAAPI_DEVICE) and subprocess.run(
            ["ffmpeg", "-nostdin", "-loglevel", "error", "-init_hw_device", f"vaapi=va:{VAAPI_DEVICE}", "-filter_hw_device", "va",
             "-f", "lavfi", "-i", "testsrc=s=320x240:d=0.2", "-vf", "format=nv12,hwupload", "-c:v", "h264_vaapi", "-f", "null", "-"],
            capture_output=True, timeout=30).returncode == 0
        _vaapi.append(ok)
        print(f"Плеер: кодирование {'видеокартой (VAAPI)' if ok else 'процессором (x264)'}", flush=True)
    return _vaapi[0]


def stream_cmd(full, t, audio, quality, info, hw=None):
    hw = vaapi() if hw is None and quality != "orig" else hw
    cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error"]
    if hw:
        cmd += ["-init_hw_device", f"vaapi=va:{VAAPI_DEVICE}", "-filter_hw_device", "va"]
    if t > 0:
        cmd += ["-ss", f"{t:.3f}"]
    cmd += ["-i", full, "-map", "0:v:0"]
    if info["audio"]:
        cmd += ["-map", f"0:a:{min(max(audio, 0), len(info['audio']) - 1)}"]
    cmd += ["-sn", "-dn", "-map_metadata", "-1", "-map_chapters", "-1"]
    v = info["video"] or {}
    if quality == "orig":
        cmd += ["-c:v", "copy"] + (["-tag:v", "hvc1"] if v.get("codec") == "hevc" else [])
    else:
        width, rate = QUALITY.get(quality, QUALITY["1080"])
        vf = f"scale='min({width},iw)':-2,setsar=1"
        if v.get("hdr"):
            vf += "," + TONEMAP
        buf = str(int(rate[:-1]) * 2) + "M"
        if hw:
            cmd += ["-vf", vf + ",format=nv12,hwupload", "-c:v", "h264_vaapi", "-b:v", rate, "-maxrate", rate,
                    "-bufsize", buf, "-g", "48", "-profile:v", "high"]
        else:
            cmd += ["-vf", vf + ",format=yuv420p", "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
                    "-maxrate", rate, "-bufsize", buf, "-g", "48", "-profile:v", "high"]
    cmd += ["-c:a", "aac", "-ac", "2", "-b:a", "192k", "-avoid_negative_ts", "make_zero",
            "-movflags", "frag_keyframe+empty_moov+default_base_moof", "-f", "mp4", "pipe:1"]
    return cmd


_streams = []
_streams_lock = threading.Lock()


def stream(write, cmd, label=""):
    """Отдаёт вывод ffmpeg, пока браузер читает. Закрыл вкладку или перемотал — ffmpeg гасим.
    В лог контейнера — строка на поток: сколько отдали и за сколько (видно, не захлебнулся ли сервер)."""
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    began, sent, why = time.monotonic(), 0, "конец файла"
    with _streams_lock:
        _streams.append(proc)
        while len(_streams) > MAX_STREAMS:
            _streams.pop(0).kill()
    try:
        while chunk := proc.stdout.read1(256 * 1024):
            write(chunk)
            sent += len(chunk)
    except (BrokenPipeError, ConnectionResetError, ValueError):
        why = "браузер закрыл"
    finally:
        proc.kill()
        err = proc.communicate()[1].decode(errors="replace").strip().splitlines()[-3:]
        print(f"Плеер: {label} · {sent / 1e6:.0f} МБ за {time.monotonic() - began:.0f} с · {why}"
              + (f" · ffmpeg: {' | '.join(err)}" if err and why == "конец файла" else ""), flush=True)
        with _streams_lock:
            if proc in _streams:
                _streams.remove(proc)


# ---------- субтитры ----------
_sub_jobs = {}
_sub_lock = threading.Lock()


def _sub_dir(full):
    st = os.stat(full)
    return os.path.join(SUB_CACHE, hashlib.sha1(f"{full}|{st.st_mtime}|{st.st_size}".encode()).hexdigest()[:16])


def subtitles(full, n, info):
    """Текст субтитров №n (WebVTT) и готовы ли они целиком. Первый запрос запускает извлечение
    всех текстовых дорожек сразу: файл всё равно читается целиком, второй раз — не нужно.
    Пишутся по мере чтения (~40× быстрее фильма), плеер подгружает готовое."""
    folder = _sub_dir(full)
    done = os.path.exists(os.path.join(folder, "done"))
    if not done:
        with _sub_lock:
            if folder not in _sub_jobs:
                os.makedirs(folder, exist_ok=True)
                cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-i", full]
                for i, s in enumerate(info["subs"]):
                    if s["text"]:
                        cmd += ["-map", f"0:s:{i}", "-c:s", "webvtt", "-flush_packets", "1", "-f", "webvtt", os.path.join(folder, f"s{i}.vtt")]

                def run():
                    if subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0:
                        open(os.path.join(folder, "done"), "w").close()
                    with _sub_lock:
                        _sub_jobs.pop(folder, None)
                _sub_jobs[folder] = threading.Thread(target=run, daemon=True)
                _sub_jobs[folder].start()
    try:
        with open(os.path.join(folder, f"s{n}.vtt"), encoding="utf-8", errors="replace") as f:
            text = f.read()
    except FileNotFoundError:
        text = ""
    return text, done


# ---------- где остановился ----------
class Watch:
    KEEP = 300

    def __init__(self, file):
        self.file = file
        self.lock = threading.Lock()
        try:
            with open(file, encoding="utf-8") as f:
                self.data = json.load(f)
        except (OSError, ValueError):
            self.data = {}

    def get(self, path):
        return self.data.get(path)

    def set(self, path, pos, dur):
        with self.lock:
            self.data[path] = {"pos": round(float(pos), 1), "dur": round(float(dur), 1), "at": int(time.time())}
            if len(self.data) > self.KEEP:
                for old in sorted(self.data, key=lambda p: self.data[p]["at"])[:len(self.data) - self.KEEP]:
                    del self.data[old]
            os.makedirs(os.path.dirname(self.file), exist_ok=True)
            tmp = self.file + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.data, f, ensure_ascii=False)
            os.replace(tmp, self.file)

    def recent(self, exists, n=8):
        """Недосмотренное, свежее первым: начато (>1 мин) и не досмотрено до титров (<95 %)."""
        items = [(p, w) for p, w in self.data.items() if w["dur"] and 60 < w["pos"] < w["dur"] * 0.95 and exists(p)]
        return sorted(items, key=lambda x: -x[1]["at"])[:n]
