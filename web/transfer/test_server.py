"""python -m pytest web/transfer — нужны fastapi, httpx, pytest."""
import os
import tempfile
import time

os.environ["DATA"] = tempfile.mkdtemp()
os.environ["WEB"] = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")

import pytest
from fastapi.testclient import TestClient

import server


@pytest.fixture
def c(monkeypatch, tmp_path):
    monkeypatch.setattr(server, "DATA", tmp_path)
    monkeypatch.setattr(server, "KEEP_FREE", 0)
    server.attempts.clear()
    return TestClient(server.app, base_url="https://test")


def make(c, body=b"hello world", name="a.txt", **kw):
    t = c.post("/api/transfers", json={"files": [{"name": name, "size": len(body)}], **kw}).json()
    return t["id"], {"X-Key": t["key"]}


def put(c, tid, key, offset, data, n=0):
    return c.put(f"/api/transfers/{tid}/files/{n}?offset={offset}", content=data, headers=key)


def test_upload_in_parts_and_download(c):
    tid, key = make(c, name="Отчёт.txt")
    assert put(c, tid, key, 0, b"hello").json() == {"have": 5}
    assert c.get(f"/api/transfers/{tid}/files/0").status_code == 404      # ещё не весь
    r = put(c, tid, key, 0, b"hello")                                     # повтор куска после обрыва
    assert r.status_code == 409 and r.json() == {"have": 5}
    assert c.get(f"/api/transfers/{tid}").json()["expires"] is None
    put(c, tid, key, 5, b" world")
    r = c.get(f"/api/transfers/{tid}/files/0")
    assert r.content == b"hello world"
    assert r.headers["content-disposition"].startswith("attachment")
    r = c.get(f"/api/transfers/{tid}/files/0", headers={"Range": "bytes=6-"})
    assert r.status_code == 206 and r.content == b"world"
    assert c.get(f"/api/transfers/{tid}").json()["expires"] > time.time() + 23 * 3600


def test_not_more_than_declared(c):
    tid, key = make(c)
    assert put(c, tid, key, 0, b"x" * 12).status_code == 413
    assert put(c, tid, {"X-Key": "чужой".encode()}, 0, b"x").status_code == 403


def test_limits(c, monkeypatch):
    def new(size):
        return c.post("/api/transfers", json={"files": [{"name": "a", "size": size}]}).status_code
    assert new(server.MAX_FILE + 1) == 413
    monkeypatch.setattr(server, "MAX_TOTAL", 100)
    assert new(60) == 200
    assert new(60) == 507
    monkeypatch.setattr(server, "KEEP_FREE", 1 << 60)
    assert new(1) == 507


def test_password(c):
    tid, key = make(c, password="тайна")
    put(c, tid, key, 0, b"hello world")
    assert c.get(f"/api/transfers/{tid}").json() == {"locked": True}
    assert c.get(f"/api/transfers/{tid}/files/0").status_code == 403
    assert c.post(f"/api/transfers/{tid}/unlock", json={"password": "нет"}).status_code == 403
    assert c.post(f"/api/transfers/{tid}/unlock", json={"password": "тайна"}).status_code == 200
    assert c.get(f"/api/transfers/{tid}/files/0").content == b"hello world"
    c.cookies.clear()
    codes = [c.post(f"/api/transfers/{tid}/unlock", json={"password": "нет"}).status_code for _ in range(10)]
    assert codes[-1] == 429


def test_expire_and_delete(c, tmp_path):
    tid, key = make(c)
    put(c, tid, key, 0, b"hello world")
    meta = server.load(tid)
    meta["expires"] = time.time() - 1
    server.save(tid, meta)
    assert c.get(f"/api/transfers/{tid}").status_code == 404
    stalled, _ = make(c)
    for f in (tmp_path / stalled).iterdir():
        os.utime(f, (0, 0))
    fresh, fkey = make(c)
    server.sweep()
    assert [p.name for p in tmp_path.iterdir()] == [fresh]
    assert c.delete(f"/api/transfers/{fresh}").status_code == 403
    assert c.delete(f"/api/transfers/{fresh}", headers=fkey).status_code == 200
    assert not list(tmp_path.iterdir())


def test_bad_ids_and_names(c, tmp_path):
    assert c.get("/api/transfers/..%2F..%2Fetc").status_code == 404
    tid, _ = make(c, name="../../etc/pass\nwd")
    assert server.load(tid)["files"][0]["name"] == "passwd"
    assert c.get("/server.py").status_code == 404
    assert c.get("/f/abc").status_code == 200


def test_direct_relay(c):
    url = "/api/direct/abcdefghijkl?role="
    with c.websocket_connect(url + "send") as a:
        assert a.receive_json() == {"type": "alone"}
        with c.websocket_connect(url + "recv") as b:
            assert a.receive_json() == b.receive_json() == {"type": "peer"}
            with c.websocket_connect(url + "recv") as third:
                assert third.receive_json() == {"type": "busy"}
            a.send_text("hi")
            assert b.receive_text() == "hi"
            b.send_bytes(b"\0\1")
            assert a.receive_bytes() == b"\0\1"
        assert a.receive_json() == {"type": "gone"}
    assert not server.rooms
