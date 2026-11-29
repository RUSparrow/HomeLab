"""FTP для сайта «Файлы»: та же папка HomeLab и те же правила, что на сайте. Скрытое .gitignore
не видно и недоступно, удалённое уходит в корзину. Включается кнопкой на сайте; при каждом
включении — новый пароль. После перезапуска контейнера FTP выключен.
"""
import errno
import os
import secrets
import socket
import threading

from pyftpdlib.authorizers import DummyAuthorizer
from pyftpdlib.filesystems import AbstractedFS
from pyftpdlib.handlers import FTPHandler
from pyftpdlib.servers import ThreadedFTPServer

from ops import OpError

USER = "homelab"
HOST = os.environ.get("FTP_HOST", "spalab.duckdns.org")   # что показать для входа
PORT = int(os.environ.get("FTP_PORT", "21"))              # снаружи (шлюз Docker → 2121 внутри)
INNER_PORT = 2121                                          # контейнер не root — 21 занять не может
PASSIVE = range(30000, 30010)                              # те же порты проброшены в docker-compose.yml


class HomeLabFS(AbstractedFS):
    ops = None   # ставит start()

    def _rel(self, path):
        rel = os.path.relpath(path, self.root).replace(os.sep, "/")
        return "" if rel == "." else rel

    def validpath(self, path):
        if not super().validpath(path):
            return False
        rel = self._rel(path)
        return not rel or not self.ops.hidden_many([rel])

    def listdir(self, path):
        names = super().listdir(path)
        base = self._rel(path)
        rels = {f"{base}/{n}" if base else n: n for n in names}
        hidden = self.ops.hidden_many(list(rels))
        return [n for r, n in rels.items() if r not in hidden]

    listdirinfo = listdir

    def _trash(self, path):
        try:
            self.ops.delete([self._rel(path)])
        except OpError as exc:
            raise OSError(errno.EACCES, str(exc))

    remove = rmdir = _trash


_lock = threading.Lock()
_state = {"server": None, "password": None}


def info():
    on = _state["server"] is not None
    return {"on": on, "host": HOST, "port": PORT, "user": USER, "password": _state["password"] if on else None}


def start(ops):
    with _lock:
        if _state["server"]:
            return info()
        password = secrets.token_urlsafe(9)
        auth = DummyAuthorizer()
        auth.add_user(USER, password, ops.repo, perm="elradfmw")   # без смены прав (chmod)
        HomeLabFS.ops = ops
        handler = type("Handler", (FTPHandler,), {
            "authorizer": auth, "abstracted_fs": HomeLabFS, "passive_ports": PASSIVE,
            "banner": "HomeLab FTP", "masquerade_address": socket.gethostbyname(HOST),
        })
        server = ThreadedFTPServer(("0.0.0.0", INNER_PORT), handler)
        threading.Thread(target=server.serve_forever, kwargs={"handle_exit": False}, daemon=True).start()
        _state.update(server=server, password=password)
        return info()


def stop():
    with _lock:
        if _state["server"]:
            _state["server"].close_all()
        _state.update(server=None, password=None)
        return info()
