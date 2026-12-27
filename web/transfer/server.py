"""Передача файлов (:8097 через шлюз, короткий адрес /send).

Через сервер: POST /api/transfers → PUT кусками (докачка с места обрыва) → ссылка /f/<id>, скачивание с Range.
Всё о передаче лежит в её папке: DATA/<id>/meta.json и файлы 0, 1, 2… Просроченное удаляет sweep().
Заголовки безопасности ставит шлюз (web/gateway/nginx.conf).
Напрямую: /api/direct/<комната> сводит два браузера (WebRTC); если прямого соединения нет,
те же куски идут через этот WebSocket, на диск ничего не пишется.
"""
import asyncio
import contextlib
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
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
STALLED = 6 * 3600             # брошенная загрузка: столько без новых данных
HOURS = (1, 24, 72, 168)
ID = re.compile(r"[\w-]{12}", re.ASCII)

create_lock = threading.Lock()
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


# ---------- Хранилище ----------
def load(tid: str) -> dict:
    if not ID.fullmatch(tid):
        raise HTTPException(404, "Ссылка не найдена или срок хранения истёк")
    try:
        meta = json.loads((DATA / tid / "meta.json").read_text())
    except (OSError, ValueError):
        raise HTTPException(404, "Ссылка не найдена или срок хранения истёк")
    if meta["expires"] and meta["expires"] < time.time():
        raise HTTPException(404, "Ссылка не найдена или срок хранения истёк")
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
        raise HTTPException(403, "Это не ваша ссылка")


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
    return name[-200:] or "файл"


@app.post("/api/transfers")
def create(new: NewTransfer):
    if new.hours not in HOURS:
        raise HTTPException(400, "Такого срока хранения нет")
    if any(f.size > MAX_FILE for f in new.files):
        raise HTTPException(413, f"Один файл — не больше {MAX_FILE / GB:g} ГБ")
    size = sum(f.size for f in new.files)
    with create_lock:
        sweep()
        promised = left = 0
        for tid, meta in all_transfers():
            promised += sum(f["size"] for f in meta["files"])
            left += sum(f["size"] - have(tid, n) for n, f in enumerate(meta["files"]))
        if promised + size > MAX_TOTAL:
            raise HTTPException(507, f"На сервере осталось {max(0, MAX_TOTAL - promised) / GB:.1f} ГБ из "
                                     f"{MAX_TOTAL / GB:g}. Удалите старые ссылки или отправьте напрямую")
        if shutil.disk_usage(DATA).free - left - size < KEEP_FREE:
            raise HTTPException(507, "На диске сервера мало места. Отправьте напрямую")
        tid = secrets.token_urlsafe(9)
        salt = secrets.token_hex(8)
        meta = {
            "key": secrets.token_urlsafe(18), "secret": secrets.token_urlsafe(18),
            "hours": new.hours, "expires": None, "salt": salt,
            "password": pw_hash(new.password, salt) if new.password else None,
            "files": [{"name": clean_name(f.name), "size": f.size} for f in new.files],
        }
        (DATA / tid).mkdir()
        save(tid, meta)
    for n, f in enumerate(new.files):
        if f.size == 0:
            (DATA / tid / str(n)).touch()
    finish(tid, meta)              # все файлы пустые — загружать нечего
    return {"id": tid, "key": meta["key"]}


def finish(tid: str, meta: dict) -> None:
    """Загружено всё — с этого момента идёт срок хранения."""
    if not meta["expires"] and all(have(tid, n) == f["size"] for n, f in enumerate(meta["files"])):
        meta["expires"] = time.time() + meta["hours"] * 3600
        save(tid, meta)


@app.put("/api/transfers/{tid}/files/{n}")
async def upload(tid: str, n: int, offset: int, request: Request, x_key: str = Header("")):
    """Кусок файла строго с того места, где файл кончается. Не совпало — 409 и сколько уже есть."""
    meta = load(tid)
    own(meta, x_key)
    if not 0 <= n < len(meta["files"]):
        raise HTTPException(404, "Нет такого файла")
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
                    raise HTTPException(413, "Файл больше заявленного")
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
        raise HTTPException(507, f"Диск сервера не принял файл: {exc.strerror}")
    finally:
        writing.discard(path)
    finish(tid, meta)
    return {"have": have(tid, n)}


def unlocked(meta: dict, secret: str | None) -> bool:
    return not meta["password"] or hmac.compare_digest(meta["secret"].encode(), (secret or "").encode())


@app.get("/api/transfers/{tid}")
def info(tid: str, request: Request):
    meta = load(tid)
    if not unlocked(meta, request.cookies.get(f"t_{tid}")):
        return {"locked": True}
    return {"expires": meta["expires"], "password": bool(meta["password"]),
            "files": [{**f, "have": have(tid, n)} for n, f in enumerate(meta["files"])]}


class Password(BaseModel):
    password: str = Field(max_length=200)


@app.post("/api/transfers/{tid}/unlock")
def unlock(tid: str, body: Password):
    meta = load(tid)
    now = time.time()
    bad = attempts[tid] = [t for t in attempts.get(tid, []) if t > now - 600]
    if len(bad) >= 10:
        raise HTTPException(429, "Слишком много попыток. Попробуйте через 10 минут")
    bad.append(now)                # до проверки: параллельные попытки тоже считаются
    if meta["password"] and not hmac.compare_digest(pw_hash(body.password, meta["salt"]), meta["password"]):
        raise HTTPException(403, "Неверный пароль")
    bad.remove(now)
    response = JSONResponse({"ok": True})
    response.set_cookie(f"t_{tid}", meta["secret"], path=f"/api/transfers/{tid}",
                        httponly=True, secure=True, samesite="lax")
    return response


@app.get("/api/transfers/{tid}/files/{n}")
def download(tid: str, n: int, request: Request):
    meta = load(tid)
    if not unlocked(meta, request.cookies.get(f"t_{tid}")):
        raise HTTPException(403, "Нужен пароль")
    if not 0 <= n < len(meta["files"]) or have(tid, n) != meta["files"][n]["size"]:
        raise HTTPException(404, "Файл ещё не загружен")
    # Всегда «скачать», не показывать: чужой HTML не должен выполниться на адресе HomeLab
    return FileResponse(DATA / tid / str(n), media_type="application/octet-stream", filename=meta["files"][n]["name"])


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
    return {"ok": DATA.is_dir()}


@app.get("/api/limits")
def limits():
    return {"file": MAX_FILE}


@app.get("/")
@app.get("/f/{_id}")
@app.get("/d/{_id}")
def page(_id: str = ""):
    return FileResponse(WEB / "index.html")


@app.get("/{name}")
def asset(name: str):
    if name not in ("app.js", "style.css"):
        raise HTTPException(404)
    return FileResponse(WEB / name)
