"""Печать документов (:8091): Word → PDF через LibreOffice и отправка PDF на принтер сервера (CUPS).

Всё остальное (предпросмотр, поля, масштаб, сдвиг, сборка PDF) делает браузер.
Без multipart: файл приходит телом запроса, имя — в заголовке X-Filename.
"""
import json
import os
import re
import subprocess
import tempfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

MAX_BYTES = 50 * 1024 * 1024
WORD_EXT = {".doc", ".docx", ".odt", ".rtf", ".txt"}
MEDIA = {"A3", "A4", "A5", "Letter"}


def printers() -> list[dict]:
    """Принтеры CUPS: имя, по умолчанию ли, готов ли."""
    out = subprocess.run(["lpstat", "-p", "-d"], capture_output=True, text=True, timeout=10).stdout
    default = (re.search(r"system default destination: (\S+)", out) or [None, None])[1]
    found = re.findall(r"^printer (\S+) (?:is )?(.*?)\.", out, re.M)
    return [{"name": n, "default": n == default or len(found) == 1, "state": s} for n, s in found]


def convert(data: bytes, ext: str) -> bytes:
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp, "document" + ext)
        src.write_bytes(data)
        subprocess.run(
            ["soffice", "--headless", "--norestore", "--convert-to", "pdf", "--outdir", tmp, str(src)],
            env={**os.environ, "HOME": tmp}, capture_output=True, timeout=120, check=True)
        return Path(tmp, "document.pdf").read_bytes()


class Handler(BaseHTTPRequestHandler):
    def send(self, code: int, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def body(self) -> bytes | None:
        size = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(size) if 0 < size <= MAX_BYTES else None

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/api/health":
            return self.send(200, {"ok": True})
        if path == "/api/printers":
            try:
                return self.send(200, printers())
            except Exception:
                return self.send(200, [])
        self.send(404, {"error": "нет такого адреса"})

    def do_POST(self):
        url = urlparse(self.path)
        # Свой заголовок: чужой сайт не сможет прислать его без разрешения CORS (защита от чужих страниц)
        if self.headers.get("X-Print-Action") != "1":
            return self.send(403, {"error": "нет заголовка X-Print-Action"})
        data = self.body()
        if data is None:
            return self.send(413, {"error": "файл пустой или больше 50 МБ"})

        if url.path == "/api/convert":
            ext = Path(self.headers.get("X-Filename", "")).suffix.lower()
            if ext not in WORD_EXT:
                return self.send(415, {"error": f"не умею открывать {ext or 'этот файл'}"})
            try:
                return self.send(200, convert(data, ext), "application/pdf")
            except subprocess.TimeoutExpired:
                return self.send(504, {"error": "LibreOffice не успел за 2 минуты"})
            except Exception:
                return self.send(422, {"error": "LibreOffice не смог открыть документ"})

        if url.path == "/api/print":
            q = parse_qs(url.query)
            name = q.get("printer", [""])[0]
            copies = max(1, min(99, int(q.get("copies", ["1"])[0] or 1)))
            media = q.get("media", ["A4"])[0]
            if name not in {p["name"] for p in printers()} or media not in MEDIA or not data.startswith(b"%PDF"):
                return self.send(400, {"error": "неверный принтер, бумага или файл"})
            # PDF уже точного размера листа: принтер не должен ничего масштабировать
            r = subprocess.run(["lp", "-d", name, "-n", str(copies), "-o", f"media={media}",
                                "-o", "print-scaling=none", "-t", "HomeLab печать", "-"],
                               input=data, capture_output=True, timeout=30)
            if r.returncode:
                return self.send(502, {"error": r.stderr.decode(errors="replace").strip() or "CUPS отказал"})
            return self.send(200, {"ok": True, "job": r.stdout.decode().strip()})
        self.send(404, {"error": "нет такого адреса"})

    def log_message(self, fmt, *args):  # одна строка на запрос в docker logs
        print(f"{self.command} {urlparse(self.path).path} → {args[1] if len(args) > 1 else ''}", flush=True)


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8000), Handler).serve_forever()
