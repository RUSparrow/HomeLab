"""Файлы проекта (:8088 через веб-шлюз): что сейчас лежит в ~/HomeLab.

Показывает только то, что не исключено .gitignore (git ls-files: в индексе + новые),
поэтому .env, profile.json, папки с данными и .git сюда не попадают. Просмотр и изменения.
Пометки «изменён / новый / удалён» — из git status.
"""
import html
import json
import mimetypes
import os
import posixpath
import shutil
import subprocess
import threading
import time
import urllib.request
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, unquote, urlsplit

import media
from ops import MEDIA, Ops, OpError

try:
    import ftp
except ImportError:   # pyftpdlib есть только в контейнере; в тестах на хосте — без FTP
    ftp = None

REPO = os.environ.get("REPO_PATH", "/repo")
PORT = int(os.environ.get("PORT", "8000"))
MAX_PREVIEW = 512 * 1024
SNAPSHOT_TTL = 5  # секунд: чаще git не дёргаем
STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
IMAGES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".ico"}
TRASH_DAYS = 30
MEDIA_TRASH_DAYS = 1   # фильмы большие: место на медиадисках нужно быстро вернуть
# Подсказки кода — локальная модель в Ollama (стек web/textcheck). Контекст короткий: процессор слабый.
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://ollama:11434")
AI_MODEL = os.environ.get("AI_MODEL", "qwen2.5-coder:1.5b-base")
AI_PREFIX, AI_SUFFIX = 1500, 500
MAX_HIGHLIGHT = 200 * 1024   # больше — показываем без подсветки, чтобы страница не тормозила
LANGS = {  # расширение → язык highlight.js
    "py": "python", "js": "javascript", "mjs": "javascript", "cjs": "javascript", "ts": "typescript",
    "tsx": "typescript", "sh": "bash", "bash": "bash", "yml": "yaml", "yaml": "yaml", "json": "json",
    "md": "markdown", "css": "css", "html": "xml", "htm": "xml", "xml": "xml", "svg": "xml", "sql": "sql",
    "ini": "ini", "cfg": "ini", "toml": "ini", "service": "ini", "timer": "ini", "local": "ini",
    "example": "ini", "env": "ini", "go": "go", "rs": "rust", "java": "java",
}
WATCH = media.Watch(os.environ.get("WATCH_FILE", os.path.join(REPO, "web/files/data/watch.json")))
MARKS = {"M": "изменён", "A": "новый", "?": "новый", "D": "удалён", "R": "переименован"}


def clean_path(raw):
    """Путь внутри репозитория без «..»; None — если пытаются выйти наружу."""
    parts = [p for p in raw.replace("\\", "/").split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        return None
    return "/".join(parts)


def _git(repo, *args):
    return subprocess.run(["git", "-C", repo, *args], capture_output=True, check=True).stdout


class Snapshot:
    """Что видно из репозитория в данный момент."""

    def __init__(self, repo):
        self.repo = repo
        files = _git(repo, "ls-files", "-z", "--cached", "--others", "--exclude-standard").split(b"\0")
        self.files = {f.decode("utf-8", "replace") for f in files if f}
        self.dirs = {""}
        for f in self.files:
            d = posixpath.dirname(f)
            while d not in self.dirs:
                self.dirs.add(d)
                d = posixpath.dirname(d)
        self.marks = {}
        out = _git(repo, "status", "--porcelain=v1", "-z", "--untracked-files=all").split(b"\0")
        i = 0
        while i < len(out):
            entry = out[i].decode("utf-8", "replace")
            i += 1
            if len(entry) < 4:
                continue
            code, path = entry[:2], entry[3:]
            if code[0] == "R":
                i += 1  # следующий элемент — старое имя
            if path.startswith(MEDIA + "/"):
                continue   # медиадиски не в git — «новый» на каждом фильме не нужен
            key = "?" if code == "??" else (code[1].strip() or code[0])
            self.marks[path] = MARKS.get(key, "изменён")
        log = subprocess.run(["git", "-C", repo, "log", "-1", "--format=%h%x00%s%x00%ct"], capture_output=True).stdout
        commit = log.decode("utf-8", "replace").strip().split("\0")   # пустой репозиторий — без коммита
        self.commit = commit if len(commit) == 3 else None

    def visible(self, path):
        return path in self.files

    def is_dir(self, path):
        return path in self.dirs

    def listing(self, folder):
        prefix = folder + "/" if folder else ""
        entries = {}
        for f in self.files:
            if not f.startswith(prefix):
                continue
            head, _, rest = f[len(prefix):].partition("/")
            full = os.path.join(self.repo, f)
            st = os.stat(full) if os.path.exists(full) else None
            if rest:
                # У папки — общий размер и время самого свежего файла внутри, как в проводнике
                e = entries.setdefault(head, {"name": head, "kind": "dir", "count": 0, "mark": "", "size": 0, "mtime": None})
                e["count"] += 1
                if st:
                    e["size"] += st.st_size
                    e["mtime"] = max(e["mtime"] or 0, st.st_mtime)
                if self.marks.get(f):
                    e["mark"] = "есть изменения"
            else:
                entries[head] = {
                    "name": head, "kind": "file", "size": st.st_size if st else None,
                    "mtime": st.st_mtime if st else None,
                    "mark": "удалён" if st is None else self.marks.get(f, ""),
                }
        # Папка Plex (медиадиски) всегда первой в корне
        return sorted(entries.values(), key=lambda e: (bool(prefix) or e["name"] != MEDIA, e["kind"] != "dir", e["name"].lower()))


_cache = {"at": 0.0, "snap": None}
_lock = threading.Lock()


def snapshot():
    with _lock:
        if _cache["snap"] is None or time.monotonic() - _cache["at"] > SNAPSHOT_TTL:
            _cache["snap"] = Snapshot(REPO)
            _cache["at"] = time.monotonic()
        return _cache["snap"]


# ---------- HTML ----------
e = html.escape


def human_size(n):
    if n is None:
        return "—"
    for unit in ("Б", "КБ", "МБ", "ГБ", "ТБ"):
        if n < 1024 or unit == "ТБ":
            return f"{n:.0f} {unit}" if unit == "Б" else f"{n:.1f} {unit}"
        n /= 1024


def when(ts):
    if ts is None:
        return "—"
    sec = time.time() - ts
    if sec < 60:
        return "только что"
    if sec < 3600:
        return f"{int(sec // 60)} мин назад"
    if sec < 86400:
        return f"{int(sec // 3600)} ч назад"
    return datetime.fromtimestamp(ts).strftime("%d.%m.%Y")


def crumbs(path):
    parts = [f'<a href="/">HomeLab</a>']
    acc = ""
    for p in path.split("/") if path else []:
        acc = f"{acc}/{p}" if acc else p
        parts.append(f'<a href="/browse/{quote(acc)}">{e(p)}</a>')
    return '<span class="sep">/</span>'.join(parts)


def page(title, path, body, snap, folder=None):
    commit = ""
    if snap.commit:
        h, subj, ts = snap.commit
        commit = f'<p class="commit">Последний коммит <code>{e(h)}</code> · {e(subj)} · {when(int(ts))}</p>'
    changed = sum(1 for m in snap.marks.values() if m)
    status = f'<span class="badge">{changed} не закоммичено</span>' if changed else '<span class="badge badge--ok">всё закоммичено</span>'
    return f"""<!DOCTYPE html>
<html lang="ru"><head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="theme-color" content="#0e0e11">
<title>{e(title)} · Файлы HomeLab</title>
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Crect width='32' height='32' rx='8' fill='%2317181c'/%3E%3Cpath d='M7 10h7l2 2h9v11H7z' fill='none' stroke='%23fbb26a' stroke-width='2' stroke-linejoin='round'/%3E%3C/svg%3E">
<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=IBM+Plex+Mono:wght@400;500&family=IBM+Plex+Sans:wght@400;500;600&display=swap">
<link rel="stylesheet" href="/static/style.css?v=12">
</head><body{f' data-folder="{e(folder)}"' if folder is not None else ""}>
<div class="lab-bar">
  <a class="lab-bar__brand" data-port="8080"><svg viewBox="0 0 32 32" aria-hidden="true"><rect width="32" height="32" rx="8" fill="#1c1d21"/><path d="M7 10h7l2 2h9v11H7z" fill="none" stroke="#fbb26a" stroke-width="2" stroke-linejoin="round"/></svg>HomeLab</a>
  <nav class="lab-nav" aria-label="Сайты HomeLab"><a data-port="8080">Панель</a><a data-port="8082">Цены</a><a data-port="8084">Текст</a><a data-port="8088" href="/" aria-current="page">Файлы</a><a data-port="8097">Передача</a><a data-port="8091">Печать</a><a data-port="8092">Торренты</a><a data-port="8095">Проверка</a><a data-port="8089">Стего</a><a data-port="8083">Граф</a><a data-port="8080" data-path="/network.html">Сеть</a></nav>
</div>
<header class="top">
  <div class="top__title"><h1>Файлы HomeLab</h1>{status}</div>
  {commit}
  <nav class="crumbs" aria-label="Путь">{crumbs(path)}</nav>
</header>
<main>{body}</main>
<p class="note">Показано то, что не скрыто .gitignore: секретов (.env), данных сервисов и .git здесь нет и изменить их отсюда нельзя. Удалённое хранится в корзине {TRASH_DAYS} дней, из «Plex» — {MEDIA_TRASH_DAYS} день.</p>
<script>document.querySelectorAll(".lab-bar [data-port]:not([aria-current])").forEach((a) => {{ a.href = `${{location.protocol}}//${{location.hostname}}:${{a.dataset.port}}${{a.dataset.path || "/"}}`; }});</script>
<script src="/static/app.js?v=5"></script>
</body></html>"""


def disks(folder):
    """Сколько занято и свободно: медиадиски (Plex) и диск сервера (всё остальное)."""
    parts = [("Plex", os.path.join(REPO, MEDIA))] if folder == "" or folder == MEDIA or folder.startswith(MEDIA + "/") else []
    if not folder.startswith(MEDIA):
        parts.append(("Сервер", REPO))
    out = []
    for name, path in parts:
        try:
            u = shutil.disk_usage(path)
        except OSError:
            continue
        pct = round(u.used / u.total * 100)
        out.append(f'<div class="disk{" disk--low" if u.free < u.total * 0.1 else ""}" title="{name}: занято {human_size(u.used)} из {human_size(u.total)}">'
                   f'<span>{name}: свободно <b>{human_size(u.free)}</b> из {human_size(u.total)}</span>'
                   f'<i style="--p:{pct}%"></i></div>')
    return f'<div class="disks">{"".join(out)}</div>' if out else ""


def dir_body(snap, folder, trash_count):
    rows = []
    for it in snap.listing(folder):
        full = f"{folder}/{it['name']}" if folder else it["name"]
        gone = it["mark"] == "удалён"
        mark = f'<span class="mark mark--{"del" if gone else "new" if it["mark"] == "новый" else "mod"}">{e(it["mark"])}</span>' if it["mark"] else ""
        is_dir = it["kind"] == "dir"
        pin = full == MEDIA
        ext = "" if is_dir else (posixpath.splitext(it["name"])[1][1:].lower())
        kind = f"Папка · {it['count']} файл." if is_dir else (ext.upper() if ext else "Файл")
        href = f"/browse/{quote(full)}" if is_dir else f"/{'play' if media.is_video(full) else 'view'}/{quote(full)}"
        ico = f'<i class="ico{" ico--plex" if pin else " ico--dir" if is_dir else ""}"></i>'
        name = f'{ico}{e(it["name"])}' if gone else f'<a href="{href}">{ico}{e(it["name"])}</a>'
        if pin:
            kind = "Медиадиски · " + kind
        rows.append(
            f'<tr class="row{" is-dir" if is_dir else ""}{" is-gone" if gone else ""}" data-path="{e(full)}" data-name="{e(it["name"])}" '
            f'data-kind="{it["kind"]}"{" data-pin" if pin else ""} data-ext="{e(ext)}" data-size="{it["size"] or 0}" data-mtime="{it["mtime"] or 0}"{" data-gone" if gone else ""}>'
            f'<td class="name">{name}{mark}</td><td class="type">{e(kind)}</td>'
            f'<td class="num">{human_size(it["size"])}</td><td class="num">{when(it["mtime"])}</td>'
            f'<td class="more"><button type="button" class="dots" aria-label="Действия">⋯</button></td></tr>')
    if not rows:
        rows.append('<tr class="empty-row"><td colspan="5" class="empty">Пусто — перетащите сюда файлы или нажмите «Загрузить»</td></tr>')
    up = ""
    if folder:
        parent = posixpath.dirname(folder)
        up = f'<a class="btn" href="{"/browse/" + quote(parent) if parent else "/"}" data-drop="{e(parent)}">↑ Наверх</a>'
    on = ftp and ftp.info()["on"]
    trash = "" if ftp is None else f'<button type="button" class="btn btn--ghost" id="ftp-btn"><i class="dot{" dot--on" if on else ""}"></i>FTP {"вкл" if on else "выкл"}</button>'
    trash = '<button type="button" class="btn btn--ghost" id="sync-btn">Syncthing</button>' + trash
    trash += f'<a class="btn btn--ghost" href="/trash">Корзина{f" ({trash_count})" if trash_count else ""}</a>'
    head = "".join(f'<th class="{c}"><button type="button" data-sort="{k}">{t}<i></i></button></th>'
                   for k, t, c in (("name", "Имя", ""), ("type", "Тип", "type"), ("size", "Размер", "num"), ("mtime", "Изменён", "num")))
    return f"""<div class="bar">{up}
  <button type="button" class="btn btn--accent" id="upload-btn">Загрузить</button>
  <button type="button" class="btn" id="newfile-btn">Новый файл</button>
  <button type="button" class="btn" id="mkdir-btn">Новая папка</button>
  <span class="bar__sel" id="sel-info"></span>{trash}
  <input type="file" id="upload-input" multiple hidden>
</div>
{disks(folder)}{continue_strip(snap) if folder == MEDIA else ""}<table class="list" id="list"><thead><tr>{head}<th class="more"></th></tr></thead><tbody>{"".join(rows)}</tbody></table>
<div class="drop" id="drop" hidden><p>Отпустите, чтобы загрузить в «{e(folder or "HomeLab")}»</p></div>"""


def continue_strip(snap):
    """«Продолжить просмотр» над списком папки Plex."""
    items = WATCH.recent(snap.visible)
    if not items:
        return ""
    cards = "".join(
        f'<a class="cw" href="/play/{quote(p)}"><b>{e(posixpath.splitext(posixpath.basename(p))[0])}</b>'
        f'<span>{e(posixpath.dirname(p)[len(MEDIA) + 1:] or "Фильмы")} · осталось {round((w["dur"] - w["pos"]) / 60)} мин</span>'
        f'<i style="--p:{w["pos"] / w["dur"] * 100:.1f}%"></i></a>' for p, w in items)
    return f'<h2 class="cw-title">Продолжить просмотр</h2><div class="cw-row">{cards}</div>'


def play_page(path):
    folder = posixpath.dirname(path)
    return f"""<!DOCTYPE html>
<html lang="ru"><head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="theme-color" content="#0e0e0e">
<title>{e(posixpath.basename(path))} · Плеер</title>
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24'%3E%3Cpath d='M9.7 2.8h4.6c.5 0 .9.3 1 .7l4.6 13.7H4.1L8.7 3.5c.1-.4.5-.7 1-.7z' fill='%23ff8800'/%3E%3Crect x='2.5' y='17.2' width='19' height='3.6' rx='1.2' fill='%23ff8800'/%3E%3C/svg%3E">
<link rel="stylesheet" href="/static/player.css?v=2">
</head><body class="pl-body" data-path="{e(path)}" data-back="{e("/browse/" + quote(folder) if folder else "/")}">
<script src="/static/player.js?v=4"></script>
</body></html>"""


def trash_body(items):
    if not items:
        return '<p class="empty">Корзина пуста.</p><p><a class="btn" href="/">← К файлам</a></p>'
    rows = "".join(
        f'<tr data-id="{e(i["id"])}"><td class="name"><i class="ico{" ico--dir" if i["dir"] else ""}"></i>{e(i["path"])}</td>'
        f'<td class="num">{human_size(i["size"]) if not i["dir"] else "папка"}</td><td class="num">{when(i["deleted_at"])}</td>'
        f'<td class="num"><button type="button" class="btn btn--small" data-restore>Восстановить</button> '
        f'<button type="button" class="btn btn--small btn--danger" data-purge>Стереть</button></td></tr>' for i in items)
    return f"""<div class="bar"><a class="btn" href="/">← К файлам</a><span class="bar__sel">Удалённое хранится {TRASH_DAYS} дней (из «Plex» — {MEDIA_TRASH_DAYS} день), потом стирается само.</span>
  <button type="button" class="btn btn--danger" id="purge-all">Очистить корзину</button></div>
<table class="list" id="trash"><thead><tr><th>Что и откуда</th><th class="num">Размер</th><th class="num">Удалено</th><th></th></tr></thead><tbody>{rows}</tbody></table>"""


def language_for(path):
    """Язык подсветки по имени файла; пусто — без подсветки."""
    name = posixpath.basename(path).lower()
    if name == "dockerfile" or name.startswith("dockerfile."):
        return "dockerfile"
    ext = posixpath.splitext(name)[1][1:]
    if ext == "conf":
        return "nginx" if ("nginx" in path or "gateway" in path) else "ini"
    return LANGS.get(ext, "")


def editable(full):
    """Текстовый файл не больше MAX_PREVIEW — можно править в браузере."""
    if not os.path.isfile(full) or os.path.getsize(full) > MAX_PREVIEW:
        return False
    with open(full, "rb") as f:
        head = f.read(4096)
    if b"\0" in head:
        return False
    try:
        head.decode("utf-8")
    except UnicodeDecodeError as exc:
        return exc.start > len(head) - 4   # оборвали посреди символа — это нормально
    return True


def edit_body(path):
    full = os.path.join(REPO, path)
    if not editable(full):
        return '<p class="empty">Этот файл нельзя править в браузере: он двоичный или больше 512 КБ.</p>'
    with open(full, "rb") as f:
        data = f.read()
    text = data.decode("utf-8", "replace")
    eol = "crlf" if b"\r\n" in data else "lf"
    lang = language_for(path)
    return f"""<div class="bar"><a class="btn" href="/view/{quote(path)}">← Закрыть</a>
  <button type="button" class="btn btn--accent" id="save">Сохранить</button>
  <span class="bar__sel" id="edit-state">Ctrl+S — сохранить · Ctrl+F — найти</span></div>
<textarea id="editor" data-path="{e(path)}" data-mtime="{os.path.getmtime(full)!r}" data-lang="{lang}" data-eol="{eol}"
  data-name="{e(posixpath.basename(path))}" spellcheck="false">{e(text)}</textarea>
<link rel="stylesheet" href="/static/vendor/codemirror.bundle.css?v=5.65.21b">
<script src="/static/vendor/codemirror.min.js?v=5.65.21b"></script>
<script src="/static/edit.js?v=2"></script>"""


def file_body(snap, path):
    full = os.path.join(REPO, path)
    if not os.path.exists(full):
        return '<p class="empty">Файл удалён в рабочей копии (ещё есть в git).</p>'
    st = os.stat(full)
    ext = posixpath.splitext(path)[1].lower()
    mark = snap.marks.get(path, "")
    meta = (f'<p class="meta">{human_size(st.st_size)} · изменён {when(st.st_mtime)}'
            f'{" · <b>" + e(mark) + "</b>" if mark else ""} · <a href="/raw/{quote(path)}" download>скачать</a>'
            f'{f" · <a class=edit-link href=/edit/{quote(path)}>редактировать</a>" if editable(full) else ""}</p>')
    if media.is_video(path):
        return meta + f'<p><a class="btn btn--accent" href="/play/{quote(path)}">▶ Смотреть</a></p>'
    if ext in IMAGES:
        return meta + f'<div class="image"><img src="/raw/{quote(path)}" alt="{e(path)}"></div>'
    if st.st_size > MAX_PREVIEW:
        return meta + '<p class="empty">Файл большой — только скачать.</p>'
    with open(full, "rb") as f:
        data = f.read()
    if b"\0" in data[:4096]:
        return meta + '<p class="empty">Двоичный файл — только скачать.</p>'
    text = data.decode("utf-8", "replace")
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    nums = "\n".join(str(i) for i in range(1, len(lines) + 1))
    lang = language_for(path) if len(data) <= MAX_HIGHLIGHT else ""
    code = f'<code class="language-{lang}">{e(chr(10).join(lines))}</code>' if lang else e(chr(10).join(lines))
    script = ('<script src="/static/vendor/highlight.min.js?v=11.12.0"></script>'
              '<script src="/static/vendor/dockerfile.min.js?v=11.12.0"></script>'
              '<script src="/static/vendor/nginx.min.js?v=11.12.0"></script>'
              '<script>document.querySelectorAll("code[class^=language-]").forEach((c) => hljs.highlightElement(c));</script>') if lang else ""
    return meta + f'<div class="code"><pre class="code__nums" aria-hidden="true">{nums}</pre><pre class="code__text">{code}</pre></div>{script}'


class Handler(BaseHTTPRequestHandler):
    server_version = "homelab-files"

    def log_message(self, fmt, *args):  # без шума в логах на каждый запрос
        pass

    def send(self, code, body, ctype="text/html; charset=utf-8", extra=None):
        data = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def not_found(self, snap):
        self.send(404, page("Не найдено", "", '<p class="empty">Такого файла нет или он скрыт.</p>', snap))

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        url = unquote(urlsplit(self.path).path)
        if url == "/health":
            return self.send(200, "ok", "text/plain")
        if url.startswith("/static/"):
            name = clean_path(url[len("/static/"):])
            f = os.path.join(STATIC, name or "")
            if not name or not os.path.isfile(f):
                return self.send(404, "нет", "text/plain")
            with open(f, "rb") as fh:
                return self.send(200, fh.read(), mimetypes.guess_type(f)[0] or "application/octet-stream")
        try:
            snap = snapshot()
        except subprocess.CalledProcessError:
            return self.send(500, "git недоступен", "text/plain; charset=utf-8")
        for prefix in ("/browse/", "/view/", "/edit/", "/raw/", "/play/", "/stream/", "/api/media/", "/api/seek/", "/api/subs/", "/"):
            if url.startswith(prefix):
                path = clean_path(url[len(prefix):])
                break
        if path is None:
            return self.not_found(snap)
        if url == "/trash":
            return self.send(200, page("Корзина", "", trash_body(OPS.trash_list()), snap))
        if url == "/api/ftp" and ftp:
            return self.send(200, json.dumps(ftp.info()), "application/json")
        if url == "/api/folders":
            dirs = sorted(snap.dirs - {""}, key=str.lower)
            return self.send(200, json.dumps(dirs, ensure_ascii=False), "application/json; charset=utf-8")
        if url == "/" or url.startswith("/browse/"):
            if not snap.is_dir(path):
                return self.not_found(snap)
            body = dir_body(snap, path, len(OPS.trash_list()))
            return self.send(200, page(path or "HomeLab", path, body, snap, folder=path))
        if url.startswith("/edit/"):
            if not snap.visible(path):
                return self.not_found(snap)
            return self.send(200, page(f"✎ {posixpath.basename(path)}", path, edit_body(path), snap))
        if url.startswith("/view/"):
            if not snap.visible(path):
                return self.not_found(snap)
            return self.send(200, page(posixpath.basename(path), path, file_body(snap, path), snap))
        if url.startswith(("/play/", "/stream/", "/api/media/", "/api/seek/", "/api/subs/")):
            return self.play_media(url, path, snap)
        if url.startswith("/raw/"):
            full = os.path.join(REPO, path)
            if not snap.visible(path) or not os.path.isfile(full):
                return self.not_found(snap)
            ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
            if ctype.startswith("text/") or ctype in ("application/json", "application/javascript"):
                ctype = "text/plain; charset=utf-8"   # код из репозитория — показать, а не выполнить
            # Потоком, а не целиком в память: фильмы с медиадисков весят десятки гигабайт.
            # sandbox: SVG и прочее из репозитория не может выполнить скрипт на этом сайте
            self.send_response(200)
            for k, v in (("Content-Type", ctype), ("Content-Length", str(os.path.getsize(full))),
                         ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff"),
                         ("Content-Security-Policy", "sandbox")):
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                with open(full, "rb") as fh:
                    try:
                        shutil.copyfileobj(fh, self.wfile, 1024 * 1024)
                    except (BrokenPipeError, ConnectionResetError):
                        pass   # скачивание отменили
            return
        return self.not_found(snap)


    def play_media(self, url, path, snap):
        full = os.path.join(REPO, path)
        if not snap.visible(path) or not media.is_video(path) or not os.path.isfile(full):
            return self.not_found(snap)
        if url.startswith("/play/"):
            return self.send(200, play_page(path))
        q = {k: v[0] for k, v in parse_qs(urlsplit(self.path).query).items()}
        num = lambda k: float(q.get(k) or 0)
        js = lambda obj: self.send(200, json.dumps(obj, ensure_ascii=False), "application/json; charset=utf-8")
        try:
            info = media.probe(full)
        except (subprocess.SubprocessError, ValueError, OSError):
            return self.send(500, json.dumps({"error": "ffprobe не смог прочитать файл — возможно, он повреждён"},
                                             ensure_ascii=False), "application/json; charset=utf-8")
        if url.startswith("/api/media/"):
            folder = posixpath.dirname(path)
            stem = posixpath.splitext(posixpath.basename(path))[0]
            names = [it["name"] for it in snap.listing(folder) if it["kind"] == "file"]
            join = lambda n: f"{folder}/{n}" if folder else n
            eps = sorted((n for n in names if media.is_video(n)), key=media.natural)
            return js({**info, "path": path,
                       "external": [{"name": n, "path": join(n)} for n in sorted(names)
                                    if posixpath.splitext(n)[1].lower() in media.SUB_FILES and n.startswith(stem)],
                       "episodes": [{"name": n, "path": join(n), "watch": WATCH.get(join(n))} for n in eps] if len(eps) > 1 and folder != MEDIA else [],   # в корне Plex — фильмы, не серии
                       "watch": WATCH.get(path)})
        if url.startswith("/api/seek/"):
            return js({"t": media.keyframe(full, num("t"), info["start"])})
        if url.startswith("/api/subs/"):
            n = int(num("s"))
            if not (0 <= n < len(info["subs"])) or not info["subs"][n]["text"]:
                return self.not_found(snap)
            text, done = media.subtitles(full, n, info)
            return js({"vtt": text, "done": done})
        # /stream/: поток fMP4 до конца файла; длина заранее неизвестна — конец ответа = закрытие соединения
        cmd = media.stream_cmd(full, num("t"), int(num("a")), q.get("q", "1080"), info)
        self.send_response(200)
        for k, v in (("Content-Type", "video/mp4"), ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff")):
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            media.stream(self.wfile.write, cmd, f"{self.headers.get('X-Real-IP') or self.client_address[0]} {q.get('q')} t={num('t'):.0f} {posixpath.basename(path)}")


# ---------- подсказки кода ----------
_ai_lock = threading.Lock()


def complete(prefix, suffix):
    """Дописать код с места курсора. Одна подсказка за раз: занято — пустой ответ, без очереди."""
    if not _ai_lock.acquire(blocking=False):
        return ""
    try:
        body = {"model": AI_MODEL, "prompt": prefix[-AI_PREFIX:], "suffix": suffix[:AI_SUFFIX], "stream": False,
                "options": {"num_predict": 48, "temperature": 0.2, "num_ctx": 2048, "stop": ["\n\n"]}}
        req = urllib.request.Request(f"{OLLAMA_URL}/api/generate", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.load(resp).get("response", "")
    finally:
        _ai_lock.release()


# ---------- изменения ----------
OPS = Ops(REPO)


def _forget_snapshot():
    with _lock:
        _cache["snap"] = None


def _same_site(handler):
    """Изменения — только со страниц этого сайта. Пароля нет, поэтому защищаемся от того,
    что чужая открытая вкладка тайком пошлёт запрос: нужен свой заголовок (браузер не даст
    его поставить с чужого сайта без разрешения CORS) и Origin того же хоста."""
    if handler.headers.get("X-Files-Action") != "1":
        return False
    origin = handler.headers.get("Origin")
    if origin:
        host = (handler.headers.get("Host") or "").split(":")[0]
        return urlsplit(origin).hostname == host
    return True


def _api(handler, action, data):
    if action == "delete":
        return {"done": OPS.delete(data.get("paths") or [])}
    if action == "move":
        return {"done": OPS.move(data.get("paths") or [], data.get("dest", ""))}
    if action == "rename":
        return {"done": OPS.rename(data.get("path", ""), data.get("name", ""))}
    if action == "mkdir":
        return {"done": OPS.mkdir(data.get("folder", ""), data.get("name", ""))}
    if action == "save":
        return {"done": OPS.save(data.get("path", ""), str(data.get("content", "")).encode("utf-8"), data.get("mtime"))}
    if action == "newfile":
        return {"done": OPS.new_file(data.get("folder", ""), data.get("name", ""))}
    if action == "complete":
        try:
            return {"text": complete(str(data.get("prefix", "")), str(data.get("suffix", "")))}
        except OSError:
            raise OpError("ИИ недоступен")
    if action == "ftp" and ftp:
        return {"ftp": ftp.start(OPS) if data.get("on") else ftp.stop()}
    if action == "watch":
        path = clean_path(str(data.get("path", "")))
        if not path or not media.is_video(path) or not snapshot().visible(path):
            raise OpError("Нет такого видео")
        WATCH.set(path, data.get("pos", 0), data.get("dur", 0))
        return {"text": ""}   # как у подсказок: файлы не менялись, снимок git не сбрасываем
    if action == "restore":
        return {"done": OPS.restore(data.get("id", ""))}
    if action == "purge":
        if data.get("all"):
            return {"done": OPS.purge(max_age_days=-1)}
        return {"done": OPS.purge(item_id=data.get("id", ""))}
    raise OpError("Неизвестное действие")


def _handle_change(handler, run):
    if not _same_site(handler):
        return handler.send(403, json.dumps({"error": "Запрос не со страницы сайта"}, ensure_ascii=False), "application/json; charset=utf-8")
    try:
        result = run()
        code = 200
    except OpError as exc:
        result, code = {"error": str(exc)}, 400
    except (OSError, ValueError) as exc:
        result, code = {"error": f"Не получилось: {exc}"}, 500
    if not (isinstance(result, dict) and "text" in result):   # подсказка ничего не меняет
        _forget_snapshot()
    handler.send(code, json.dumps(result, ensure_ascii=False), "application/json; charset=utf-8")


def do_POST(self):
    url = urlsplit(self.path).path
    if not url.startswith("/api/"):
        return self.send(404, "нет", "text/plain")
    length = int(self.headers.get("Content-Length") or 0)
    if length > 4 * MAX_PREVIEW:   # правка файла до 512 КБ (в JSON русский текст раздувается)
        return self.send(413, "слишком большой запрос", "text/plain; charset=utf-8")
    raw = self.rfile.read(length) if length else b"{}"

    def run():
        try:
            data = json.loads(raw or b"{}")
        except ValueError:
            raise OpError("Неверный запрос")
        return _api(self, url[len("/api/"):], data)
    _handle_change(self, run)


def do_PUT(self):
    parts = urlsplit(self.path)
    if parts.path != "/api/upload":
        return self.send(404, "нет", "text/plain")
    q = parse_qs(parts.query)
    length = int(self.headers.get("Content-Length") or 0)
    _handle_change(self, lambda: {"done": OPS.upload(q.get("dir", [""])[0], q.get("name", [""])[0], self.rfile, length)})


Handler.do_POST = do_POST
Handler.do_PUT = do_PUT


def _purge_loop():
    while True:
        try:
            OPS.purge(TRASH_DAYS, media_days=MEDIA_TRASH_DAYS)
        except OSError:
            pass
        time.sleep(3600)   # раз в час: корзина «Plex» — сутки


if __name__ == "__main__":
    threading.Thread(target=_purge_loop, daemon=True).start()
    print(f"Файлы HomeLab: {REPO} на :{PORT}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
