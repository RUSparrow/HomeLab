"""Файлы проекта (:8088 через веб-шлюз): что сейчас лежит в ~/HomeLab.

Показывает только то, что не исключено .gitignore (git ls-files: в индексе + новые),
поэтому .env, profile.json, папки с данными и .git сюда не попадают. Только чтение.
Пометки «изменён / новый / удалён» — из git status.
"""
import html
import mimetypes
import os
import posixpath
import subprocess
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote, unquote, urlsplit

REPO = os.environ.get("REPO_PATH", "/repo")
PORT = int(os.environ.get("PORT", "8000"))
MAX_PREVIEW = 512 * 1024
SNAPSHOT_TTL = 5  # секунд: чаще git не дёргаем
STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
IMAGES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".ico"}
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
            key = "?" if code == "??" else (code[1].strip() or code[0])
            self.marks[path] = MARKS.get(key, "изменён")
        commit = _git(repo, "log", "-1", "--format=%h%x00%s%x00%ct").decode("utf-8", "replace").strip().split("\0")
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
            if rest:
                e = entries.setdefault(head, {"name": head, "kind": "dir", "count": 0, "mark": ""})
                e["count"] += 1
                if self.marks.get(f):
                    e["mark"] = "есть изменения"
            else:
                full = os.path.join(self.repo, f)
                st = os.stat(full) if os.path.exists(full) else None
                entries[head] = {
                    "name": head, "kind": "file", "size": st.st_size if st else None,
                    "mtime": st.st_mtime if st else None,
                    "mark": "удалён" if st is None else self.marks.get(f, ""),
                }
        return sorted(entries.values(), key=lambda e: (e["kind"] != "dir", e["name"].lower()))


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
    for unit in ("Б", "КБ", "МБ", "ГБ"):
        if n < 1024 or unit == "ГБ":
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


def page(title, path, body, snap):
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
<link rel="stylesheet" href="/static/style.css?v=1">
</head><body>
<header class="top">
  <a class="back" id="back" href="#">← Мониторинг</a>
  <div class="top__title"><h1>Файлы HomeLab</h1>{status}</div>
  {commit}
  <nav class="crumbs" aria-label="Путь">{crumbs(path)}</nav>
</header>
<main>{body}</main>
<p class="note">Показано то, что не скрыто .gitignore: секретов (.env), данных сервисов и .git здесь нет. Только просмотр.</p>
<script>document.getElementById("back").href = location.protocol + "//" + location.hostname + ":8080";</script>
</body></html>"""


def dir_body(snap, folder):
    rows = []
    if folder:
        up = posixpath.dirname(folder)
        rows.append(f'<tr><td colspan="4"><a class="up" href="{"/browse/" + quote(up) if up else "/"}">.. наверх</a></td></tr>')
    for it in snap.listing(folder):
        full = f"{folder}/{it['name']}" if folder else it["name"]
        mark = f'<span class="mark mark--{"del" if it["mark"] == "удалён" else "new" if it["mark"] == "новый" else "mod"}">{e(it["mark"])}</span>' if it["mark"] else ""
        if it["kind"] == "dir":
            rows.append(f'<tr class="is-dir"><td><a href="/browse/{quote(full)}"><i class="ico ico--dir"></i>{e(it["name"])}</a>{mark}</td>'
                        f'<td class="num">{it["count"]} файл.</td><td></td><td></td></tr>')
        elif it["mark"] == "удалён":
            rows.append(f'<tr class="is-gone"><td><i class="ico"></i>{e(it["name"])}{mark}</td><td></td><td></td><td></td></tr>')
        else:
            rows.append(f'<tr><td><a href="/view/{quote(full)}"><i class="ico"></i>{e(it["name"])}</a>{mark}</td>'
                        f'<td class="num">{human_size(it["size"])}</td><td class="num">{when(it["mtime"])}</td>'
                        f'<td class="num"><a class="raw" href="/raw/{quote(full)}" download>скачать</a></td></tr>')
    if len(rows) == (1 if folder else 0):
        rows.append('<tr><td colspan="4" class="empty">Пусто</td></tr>')
    return f'<table class="list"><thead><tr><th>Имя</th><th class="num">Размер</th><th class="num">Изменён</th><th></th></tr></thead><tbody>{"".join(rows)}</tbody></table>'


def file_body(snap, path):
    full = os.path.join(REPO, path)
    if not os.path.exists(full):
        return '<p class="empty">Файл удалён в рабочей копии (ещё есть в git).</p>'
    st = os.stat(full)
    ext = posixpath.splitext(path)[1].lower()
    mark = snap.marks.get(path, "")
    meta = (f'<p class="meta">{human_size(st.st_size)} · изменён {when(st.st_mtime)}'
            f'{" · <b>" + e(mark) + "</b>" if mark else ""} · <a href="/raw/{quote(path)}" download>скачать</a></p>')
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
    return meta + f'<div class="code"><pre class="code__nums" aria-hidden="true">{nums}</pre><pre class="code__text">{e(chr(10).join(lines))}</pre></div>'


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
        for prefix in ("/browse/", "/view/", "/raw/", "/"):
            if url.startswith(prefix):
                path = clean_path(url[len(prefix):])
                break
        if path is None:
            return self.not_found(snap)
        if url == "/" or url.startswith("/browse/"):
            if not snap.is_dir(path):
                return self.not_found(snap)
            return self.send(200, page(path or "HomeLab", path, dir_body(snap, path), snap))
        if url.startswith("/view/"):
            if not snap.visible(path):
                return self.not_found(snap)
            return self.send(200, page(posixpath.basename(path), path, file_body(snap, path), snap))
        if url.startswith("/raw/"):
            full = os.path.join(REPO, path)
            if not snap.visible(path) or not os.path.isfile(full):
                return self.not_found(snap)
            with open(full, "rb") as fh:
                data = fh.read()
            ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
            if ctype.startswith("text/") or ctype in ("application/json", "application/javascript"):
                ctype = "text/plain; charset=utf-8"   # код из репозитория — показать, а не выполнить
            # sandbox: SVG и прочее из репозитория не может выполнить скрипт на этом сайте
            return self.send(200, data, ctype, {"Content-Security-Policy": "sandbox"})
        return self.not_found(snap)


if __name__ == "__main__":
    print(f"Файлы HomeLab: {REPO} на :{PORT}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
