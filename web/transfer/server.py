"""Передача файлов (:8097 через шлюз, короткий адрес /send).

Через сервер: POST /api/transfers → PUT кусками (докачка с места обрыва) → ссылка /f/<id>, скачивание с Range.
Всё о передаче лежит в её папке: DATA/<id>/meta.json и файлы 0, 1, 2… Просроченное удаляет sweep(); когда скачали всё, жить остаётся AFTER.
Заголовки безопасности ставит шлюз (web/gateway/nginx.conf).
Напрямую: /api/direct/<комната> сводит два браузера (WebRTC); если прямого соединения нет,
те же куски идут через этот WebSocket, на диск ничего не пишется.
"""
import asyncio
import contextlib
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import shutil
import string
import threading
import time
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field
from starlette.requests import ClientDisconnect

GB = 1024 ** 3
DATA = Path(os.environ.get("DATA", "/data"))
WEB = Path(os.environ.get("WEB", "/web"))
MAX_FILE = int(float(os.environ.get("MAX_FILE_GB", 20)) * GB)
MAX_TOTAL = int(float(os.environ.get("MAX_TOTAL_GB", 50)) * GB)
KEEP_FREE = 10 * GB            # столько на дисках медиатеки оставляем всегда
STALLED = 3600                 # брошенная загрузка: столько без новых данных
AFTER = 4 * 3600               # после скачивания всех файлов
GUEST_LINKS = 50               # ссылок с одного адреса из интернета; по объёму — не больше MAX_FILE
PUBLIC = os.environ.get("PUBLIC_URL", "")
ALNUM = string.ascii_letters + string.digits   # без «-»: адрес /f/wp-… шлюз принял бы за взлом и забанил гостя
HOURS = (1, 24, 72, 168)
ID = re.compile(r"[\w-]{12}", re.ASCII)

create_lock = threading.Lock()
meta_lock = threading.Lock()
writing: set[Path] = set()     # файлы, в которые прямо сейчас идёт запись
attempts: dict[str, list[float]] = {}   # неверные пароли: передача → времена
rooms: dict[str, dict[str, WebSocket]] = {}


@contextlib.asynccontextmanager
async def lifespan(_app):
    async def loop():
        while True:
            try:
                await run_in_threadpool(sweep)
            except OSError as exc:
                print("уборка:", exc, flush=True)
            await asyncio.sleep(300)
    task = asyncio.create_task(loop())
    yield
    task.cancel()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


def fail(status: int, code: str, **params) -> HTTPException:
    """Текст ошибки показывает страница на языке гостя (web/lang.js, err_<code>)."""
    return HTTPException(status, {"code": code, **params})


# ---------- Хранилище ----------
def load(tid: str) -> dict:
    if not ID.fullmatch(tid):
        raise fail(404, "gone")
    try:
        meta = json.loads((DATA / tid / "meta.json").read_text())
    except (OSError, ValueError):
        raise fail(404, "gone")
    if meta["expires"] and meta["expires"] < time.time():
        raise fail(404, "gone")
    return meta


def save(tid: str, meta: dict) -> None:
    tmp = DATA / tid / "meta.tmp"
    tmp.write_text(json.dumps(meta, ensure_ascii=False))
    tmp.replace(DATA / tid / "meta.json")


def have(tid: str, n: int) -> int:
    try:
        return (DATA / tid / str(n)).stat().st_size
    except FileNotFoundError:
        return 0


def all_transfers():
    for path in DATA.iterdir():
        if ID.fullmatch(path.name):
            try:
                yield path.name, json.loads((path / "meta.json").read_text())
            except (OSError, ValueError):
                continue


def sweep() -> None:
    now = time.time()
    for tid, meta in list(all_transfers()):
        if meta["expires"]:
            old = meta["expires"] < now
        else:
            old = max(f.stat().st_mtime for f in (DATA / tid).iterdir()) < now - STALLED
        if old:
            shutil.rmtree(DATA / tid, ignore_errors=True)
            attempts.pop(tid, None)


def pw_hash(password: str, salt: str) -> str:
    return hashlib.scrypt(password.encode(), salt=salt.encode(), n=2 ** 14, r=8, p=1).hex()


def own(meta: dict, key: str) -> None:
    if not hmac.compare_digest(meta["key"].encode(), key.encode()):
        raise fail(403, "key")


# ---------- Через сервер ----------
class NewFile(BaseModel):
    name: str = Field(max_length=1000)
    size: int = Field(ge=0)


class NewTransfer(BaseModel):
    files: list[NewFile] = Field(min_length=1, max_length=500)
    hours: int = 24
    password: str = Field("", max_length=200)


def clean_name(name: str) -> str:
    name = re.sub(r"[\x00-\x1f\x7f]", "", re.split(r"[/\\]", name)[-1]).strip()
    return name[-200:] or "file"


def guest(ip: str) -> str | None:
    """Адрес гостя из интернета (IPv6 — вся его сеть /64); для своих, дома и через VPN, — None."""
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return ip or None
    if addr.is_private:
        return None
    return str(ipaddress.ip_network(f"{ip}/64", strict=False)) if addr.version == 6 else ip


@app.post("/api/transfers")
def create(new: NewTransfer, x_real_ip: str = Header("")):
    if new.hours not in HOURS:
        raise fail(400, "hours")
    if any(f.size > MAX_FILE for f in new.files):
        raise fail(413, "big", size=MAX_FILE)
    size = sum(f.size for f in new.files)
    who = guest(x_real_ip)
    with create_lock:
        sweep()
        promised = left = theirs = links = 0
        for tid, meta in all_transfers():
            total = sum(f["size"] for f in meta["files"])
            promised += total
            if who and meta.get("who") == who:
                theirs += total
                links += 1
            left += sum(f["size"] - have(tid, n) for n, f in enumerate(meta["files"]))
        if who and (theirs + size > MAX_FILE or links >= GUEST_LINKS):
            raise fail(429, "guest", size=max(0, MAX_FILE - theirs))
        if promised + size > MAX_TOTAL:
            raise fail(507, "full", size=max(0, MAX_TOTAL - promised))
        if shutil.disk_usage(DATA).free - left - size < KEEP_FREE:
            raise fail(507, "disk")
        tid = "".join(secrets.choice(ALNUM) for _ in range(12))
        salt = secrets.token_hex(8)
        meta = {
            "key": secrets.token_urlsafe(18), "secret": secrets.token_urlsafe(18),
            "who": who, "got": [], "hours": new.hours, "expires": None, "salt": salt,
            "password": pw_hash(new.password, salt) if new.password else None,
            "files": [{"name": clean_name(f.name), "size": f.size} for f in new.files],
        }
        (DATA / tid).mkdir()
        save(tid, meta)
    for n, f in enumerate(new.files):
        if f.size == 0:
            (DATA / tid / str(n)).touch()
    finish(tid)                    # все файлы пустые — загружать нечего
    return {"id": tid, "key": meta["key"]}


def finish(tid: str) -> None:
    """Загружено всё — с этого момента идёт срок хранения."""
    with meta_lock:
        meta = load(tid)
        if not meta["expires"] and all(have(tid, n) == f["size"] for n, f in enumerate(meta["files"])):
            meta["expires"] = time.time() + meta["hours"] * 3600
            save(tid, meta)
            print(f"загружено: файлов {len(meta['files'])}, байт {sum(f['size'] for f in meta['files'])}", flush=True)


def downloaded(tid: str, n: int) -> None:
    """Файл скачан до конца. Скачали все — остаётся AFTER, если срок не кончится раньше."""
    try:
        with meta_lock:
            meta = load(tid)
            if n in meta["got"]:
                return
            meta["got"].append(n)
            if done(meta):
                meta["expires"] = min(meta["expires"] or float("inf"), time.time() + AFTER)
                print(f"скачано: файлов {len(meta['files'])}", flush=True)
            save(tid, meta)
    except (HTTPException, OSError):       # удалили, пока качали
        pass


def done(meta: dict) -> bool:
    return len(meta["got"]) == len(meta["files"])


@app.put("/api/transfers/{tid}/files/{n}")
async def upload(tid: str, n: int, offset: int, request: Request, x_key: str = Header("")):
    """Кусок файла строго с того места, где файл кончается. Не совпало — 409 и сколько уже есть."""
    meta = load(tid)
    own(meta, x_key)
    if not 0 <= n < len(meta["files"]):
        raise fail(404, "gone")
    path, size = DATA / tid / str(n), meta["files"][n]["size"]
    if path in writing or offset != have(tid, n):
        return JSONResponse({"have": have(tid, n)}, 409)
    writing.add(path)
    try:
        with path.open("ab", buffering=0) as out:
            buf = bytearray()

            async def flush():
                nonlocal offset
                if offset + len(buf) > size:
                    raise fail(413, "changed")
                view = memoryview(bytes(buf))
                offset += len(view)
                buf.clear()
                while view:
                    view = view[await run_in_threadpool(out.write, view):]

            async for chunk in request.stream():
                buf += chunk
                if len(buf) >= 1 << 20:
                    await flush()
            await flush()
    except ClientDisconnect:       # связь оборвалась: записанное остаётся, браузер продолжит с него
        return JSONResponse({"have": have(tid, n)}, 499)
    except OSError as exc:
        print("запись:", exc, flush=True)
        raise fail(507, "disk")
    finally:
        writing.discard(path)
    finish(tid)
    return {"have": have(tid, n)}


def unlocked(meta: dict, secret: str | None) -> bool:
    return not meta["password"] or hmac.compare_digest(meta["secret"].encode(), (secret or "").encode())


@app.get("/api/transfers/{tid}")
def info(tid: str, request: Request, x_key: str = Header("")):
    meta = load(tid)
    if x_key:
        own(meta, x_key)
    elif not unlocked(meta, request.cookies.get(f"t_{tid}")):
        return {"locked": True}
    return {"expires": meta["expires"], "downloaded": done(meta),
            "files": [{**f, "have": have(tid, n)} for n, f in enumerate(meta["files"])]}


class Password(BaseModel):
    password: str = Field(max_length=200)


@app.post("/api/transfers/{tid}/unlock")
def unlock(tid: str, body: Password):
    meta = load(tid)
    now = time.time()
    bad = attempts[tid] = [t for t in attempts.get(tid, []) if t > now - 600]
    if len(bad) >= 10:
        raise fail(429, "tries")
    bad.append(now)                # до проверки: параллельные попытки тоже считаются
    if meta["password"] and not hmac.compare_digest(pw_hash(body.password, meta["salt"]), meta["password"]):
        raise fail(403, "password")
    bad.remove(now)
    response = JSONResponse({"ok": True})
    response.set_cookie(f"t_{tid}", meta["secret"], path=f"/api/transfers/{tid}",
                        httponly=True, secure=True, samesite="lax")
    return response


class ClientGone(Exception):
    pass


class Download(FileResponse):
    """FileResponse, который знает, дошёл ли файл до конца: uvicorn молча глотает данные для ушедшего клиента."""

    def __init__(self, *args, on_done, **kw):
        super().__init__(*args, **kw)
        self.on_done = on_done

    async def __call__(self, scope, receive, send):
        async def left():
            while (await receive())["type"] != "http.disconnect":
                pass

        gone, to_end, sent = asyncio.ensure_future(left()), False, False

        async def watch(msg):
            nonlocal to_end, sent
            if gone.done():
                raise ClientGone
            if msg["type"] == "http.response.start":
                span = dict(msg["headers"]).get(b"content-range", b"").decode()      # bytes 5-10/11
                m = re.fullmatch(r"bytes \d+-(\d+)/(\d+)", span)
                to_end = msg["status"] == 200 or bool(m and int(m[1]) + 1 == int(m[2]))
            last = msg["type"] == "http.response.body" and not msg.get("more_body")
            await send(msg)
            sent = sent or last

        try:
            await super().__call__(scope, receive, watch)
        except ClientGone:
            return
        finally:
            gone.cancel()
        if sent and to_end:
            await run_in_threadpool(self.on_done)


@app.get("/api/transfers/{tid}/files/{n}")
def download(tid: str, n: int, request: Request):
    meta = load(tid)
    if not unlocked(meta, request.cookies.get(f"t_{tid}")):
        raise fail(403, "password")
    if not 0 <= n < len(meta["files"]) or have(tid, n) != meta["files"][n]["size"]:
        raise fail(404, "gone")
    # Всегда «скачать», не показывать: чужой HTML не должен выполниться на адресе HomeLab
    return Download(DATA / tid / str(n), media_type="application/octet-stream", filename=meta["files"][n]["name"],
                    on_done=lambda: downloaded(tid, n))


@app.delete("/api/transfers/{tid}")
def delete(tid: str, x_key: str = Header("")):
    own(load(tid), x_key)
    shutil.rmtree(DATA / tid)
    return {"ok": True}


# ---------- Напрямую ----------
@app.websocket("/api/direct/{room}")
async def direct(ws: WebSocket, room: str, role: str):
    """Комната на двоих: send и recv. Всё, что прислал один, уходит другому как есть."""
    await ws.accept()
    if not ID.fullmatch(room) or role not in ("send", "recv"):
        return await ws.close(4400)
    peers = rooms.setdefault(room, {})
    if role in peers:
        await ws.send_json({"type": "busy"})
        return await ws.close(4409)
    peers[role] = ws
    other = "recv" if role == "send" else "send"
    try:
        if other in peers:
            await peers[other].send_json({"type": "peer"})
            await ws.send_json({"type": "peer"})
        else:
            await ws.send_json({"type": "alone"})
        while True:
            msg = await ws.receive()
            if msg["type"] == "websocket.disconnect":
                break
            if to := peers.get(other):
                with contextlib.suppress(WebSocketDisconnect, RuntimeError):   # собеседник ушёл — его цикл скажет «gone»
                    if msg.get("bytes") is not None:
                        await to.send_bytes(msg["bytes"])
                    else:
                        await to.send_text(msg["text"])
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        del peers[role]
        if to := peers.get(other):
            with contextlib.suppress(WebSocketDisconnect, RuntimeError):
                await to.send_json({"type": "gone"})
        elif rooms.get(room) is peers:
            del rooms[room]


# ---------- Страница ----------
@app.get("/api/health")
def health():
    return {"ok": DATA.is_dir() and (WEB / "index.html").is_file()}


@app.get("/api/limits")
def limits():
    return {"file": MAX_FILE, "public": PUBLIC}


@app.get("/")
@app.get("/f/{_id}")
@app.get("/d/{_id}")
def page(_id: str = ""):
    return FileResponse(WEB / "index.html")


@app.get("/{name}")
def asset(name: str):
    if name not in ("app.js", "lang.js", "style.css"):
        raise HTTPException(404)
    return FileResponse(WEB / name)
