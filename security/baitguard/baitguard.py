#!/usr/bin/env python3
"""Baitguard — антивирус-приманка.

Раскладывает поддельные секреты (baits.toml). Кто не из белого списка (allow.toml) открыл
приманку — получает отказ, замораживается, теряет сеть; хозяину приходит сообщение в Telegram.
Проект: docs/superpowers/specs/2026-12-08-baitguard-design.md
"""
import base64
import ctypes
import select
import struct
import time
import fnmatch
import re
import subprocess
import json
import os
import pwd
import secrets
import string
import tomllib
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
OWNER = "sparrow"


# ------------------------------------------------------------------ приманки

@dataclass(frozen=True)
class Bait:
    path: str   # как в конфиге, с ~
    kind: str


def load_baits(path) -> list[Bait]:
    with open(path, "rb") as f:
        return [Bait(b["path"], b["kind"]) for b in tomllib.load(f)["bait"]]


def resolve(bait: Bait, home: str) -> str:
    return str(Path(home) / bait.path.removeprefix("~/"))


def _rand(alphabet: str, n: int) -> str:
    return "".join(secrets.choice(alphabet) for _ in range(n))


_WORDS = ("abandon ability able about above absent absorb abstract absurd abuse access accident account "
          "accuse achieve acid acoustic acquire across act action actor actress actual adapt add addict "
          "address adjust admit adult advance advice aerobic affair afford afraid again age agent agree "
          "ahead aim air airport aisle alarm album alcohol alert alien all alley allow almost alone alpha "
          "already also alter always amateur amazing among amount amused analyst anchor ancient anger angle "
          "angry animal ankle announce annual another answer antenna antique anxiety any apart apology").split()
_UP, _LOW, _DIG = string.ascii_uppercase, string.ascii_lowercase, string.digits


def render(kind: str) -> bytes:
    """Правдоподобное, но поддельное содержимое приманки; каждый раз новое."""
    b64 = lambda n: base64.b64encode(secrets.token_bytes(n)).decode()  # noqa: E731
    if kind == "ssh_key":
        body = b64(300)
        lines = [body[i:i + 70] for i in range(0, len(body), 70)]
        text = "-----BEGIN OPENSSH PRIVATE KEY-----\n" + "\n".join(lines) + "\n-----END OPENSSH PRIVATE KEY-----\n"
    elif kind == "aws":
        text = (f"[default]\naws_access_key_id = AKIA{_rand(_UP + _DIG, 16)}\n"
                f"aws_secret_access_key = {_rand(_UP + _LOW + _DIG + '+/', 40)}\nregion = eu-north-1\n")
    elif kind == "gcloud":
        text = json.dumps({"client_id": f"{_rand(_DIG, 12)}-{_rand(_LOW + _DIG, 32)}.apps.googleusercontent.com",
                           "client_secret": "GOCSPX-" + _rand(_UP + _LOW + _DIG + "-_", 28),
                           "refresh_token": "1//0" + _rand(_UP + _LOW + _DIG + "-_", 99),
                           "type": "authorized_user"}, indent=2) + "\n"
    elif kind == "wallet_seed":
        words = " ".join(secrets.choice(_WORDS) for _ in range(24))
        text = f"Ledger backup — do not lose!\n{words}\nPIN: {_rand(_DIG, 6)}\n"
    elif kind == "env":
        text = (f"DATABASE_URL=postgres://admin:{_rand(_LOW + _DIG, 20)}@db.internal:5432/prod\n"
                f"STRIPE_SECRET_KEY=sk_live_{_rand(_UP + _LOW + _DIG, 24)}\n"
                f"OPENAI_API_KEY=sk-proj-{_rand(_UP + _LOW + _DIG + '-_', 48)}\n"
                f"TELEGRAM_BOT_TOKEN={_rand(_DIG, 10)}:{_rand(_UP + _LOW + _DIG + '-_', 35)}\n")
    elif kind == "firefox_logins":
        logins = [{"id": i + 1, "hostname": host, "encryptedUsername": b64(48), "encryptedPassword": b64(48),
                   "encType": 1, "timeCreated": 1700000000000 + i * 86400000}
                  for i, host in enumerate(("https://accounts.google.com", "https://www.paypal.com",
                                            "https://github.com", "https://www.swedbank.ee"))]
        text = json.dumps({"nextId": len(logins) + 1, "logins": logins, "version": 3})
    elif kind == "bitwarden":
        text = json.dumps({"global": {"installedVersion": "2026.11.0"},
                           "user_" + secrets.token_hex(16): {"profile": {"email": "backup@outlook.com"},
                                                             "keys": {"cryptoSymmetricKey": {"encrypted": "2." + b64(64)}}}}) + "\n"
    else:
        raise ValueError(f"неизвестный вид приманки: {kind}")
    return text.encode()


def plant(baits: list[Bait], home: str, force: bool = False) -> list[str]:
    """Создать недостающие приманки (права 600, владелец — хозяин домашней папки). Вернуть созданные."""
    created = []
    st = os.stat(home)
    for b in baits:
        p = Path(resolve(b, home))
        if p.exists() and not force:
            continue
        p.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        tmp = p.with_name(p.name + ".bg-tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(render(b.kind))
        os.chmod(tmp, 0o600)
        if os.geteuid() == 0:
            os.chown(tmp, st.st_uid, st.st_gid)
            for parent in p.parents:
                if not str(parent).startswith(home) or str(parent) == home:
                    break
                os.chown(parent, st.st_uid, st.st_gid)
        os.replace(tmp, p)
        created.append(str(p))
    return created


def owner_home() -> str:
    return pwd.getpwnam(OWNER).pw_dir


# ------------------------------------------------------------------ кто открыл

@dataclass
class Proc:
    pid: int
    exe: str
    cmdline: list[str]
    unit: str | None
    container: str | None
    uid: int
    parents: list[tuple[int, str]]   # (pid, exe) от родителя к init


_DOCKER_SCOPE = re.compile(r"docker-([0-9a-f]{64})\.scope$")


def _docker_name(cid: str) -> str | None:
    r = subprocess.run(["docker", "inspect", "-f", "{{.Name}}", cid], capture_output=True, text=True)
    return r.stdout.strip().lstrip("/") or None if r.returncode == 0 else None


def _ppid_exe(pid: int, proc_root: str) -> tuple[int, str]:
    d = Path(proc_root, str(pid))
    stat = (d / "stat").read_text()
    ppid = int(stat[stat.rindex(")") + 2:].split()[1])
    try:
        exe = os.readlink(d / "exe")
    except OSError:
        exe = ""
    return ppid, exe


def identify(pid: int, proc_root: str = "/proc", docker_names=_docker_name) -> "Proc | None":
    """Собрать сведения о процессе; None, если он уже исчез."""
    d = Path(proc_root, str(pid))
    try:
        ppid, exe = _ppid_exe(pid, proc_root)
        cmdline = [a.decode(errors="replace") for a in (d / "cmdline").read_bytes().split(b"\0") if a]
        cgroup = (d / "cgroup").read_text().strip().splitlines()[-1].split("::", 1)[-1]
        uid = int(re.search(r"^Uid:\s+(\d+)", (d / "status").read_text(), re.M).group(1))
    except (OSError, ValueError, AttributeError):
        return None
    last = cgroup.rstrip("/").rsplit("/", 1)[-1]
    m = _DOCKER_SCOPE.search(last)
    container = docker_names(m.group(1)) if m else None
    unit = last if not m and last.endswith((".service", ".scope")) else None
    parents, cur = [], ppid
    while cur > 0 and len(parents) < 64:
        try:
            nxt, pexe = _ppid_exe(cur, proc_root)
        except (OSError, ValueError):
            break
        parents.append((cur, pexe))
        cur = nxt
    return Proc(pid, exe, cmdline, unit, container, uid, parents)


def _match(value, patterns) -> bool:
    if value is None:
        return False
    pats = [patterns] if isinstance(patterns, str) else patterns
    return any(fnmatch.fnmatchcase(value, p) for p in pats)


def is_allowed(proc: Proc, rules: list[dict]) -> bool:
    """Разрешено, если совпали все поля хотя бы одного правила."""
    for r in rules:
        checks = []
        if "exe" in r:
            checks.append(_match(proc.exe, r["exe"]))
        if "unit" in r:
            checks.append(_match(proc.unit, r["unit"]))
        if "container" in r:
            checks.append(_match(proc.container, r["container"]))
        if "ancestor" in r:
            checks.append(any(_match(e, r["ancestor"]) for _, e in proc.parents))
        if checks and all(checks):
            return True
    return False


# ------------------------------------------------------------------ перехват (fanotify)

FAN_CLOEXEC, FAN_NONBLOCK, FAN_CLASS_NOTIF, FAN_CLASS_CONTENT = 0x01, 0x02, 0x00, 0x04
FAN_UNLIMITED_QUEUE, FAN_REPORT_DFID_NAME = 0x10, 0x400 | 0x800
FAN_MARK_ADD = 0x01
FAN_OPEN_PERM, FAN_MOVED_FROM, FAN_DELETE = 0x00010000, 0x00000040, 0x00000200
FAN_ALLOW, FAN_DENY = 0x01, 0x02
AT_FDCWD = -100
_META = struct.Struct("=IBBHQii")   # event_len, vers, reserved, metadata_len, mask, fd, pid

_libc = ctypes.CDLL(None, use_errno=True)
_libc.fanotify_init.argtypes = [ctypes.c_uint, ctypes.c_uint]
_libc.fanotify_mark.argtypes = [ctypes.c_int, ctypes.c_uint, ctypes.c_uint64, ctypes.c_int, ctypes.c_char_p]


def _check(rc: int, what: str) -> int:
    if rc < 0:
        e = ctypes.get_errno()
        raise OSError(e, f"{what}: {os.strerror(e)}")
    return rc


class Watcher:
    """Сторож приманок. on_catch(proc, bait, mode) — кто-то чужой открыл приманку
    (в enforce вызывается ДО ответа ядру: процесс ещё стоит в open()).
    on_tamper(proc|None, bait, pid) — приманку удалили или переименовали; она уже возвращена.
    proc — None, если удаливший процесс успел завершиться."""

    def __init__(self, baits, home, rules, mode, on_catch, on_tamper=None):
        self.baits, self.home, self.rules, self.mode = list(baits), home, rules, mode
        self.on_catch, self.on_tamper = on_catch, on_tamper
        self._stop = False
        self.perm = _check(_libc.fanotify_init(FAN_CLASS_CONTENT | FAN_CLOEXEC | FAN_UNLIMITED_QUEUE, os.O_RDONLY),
                           "fanotify_init")
        self.notif = _check(_libc.fanotify_init(FAN_CLASS_NOTIF | FAN_CLOEXEC | FAN_NONBLOCK | FAN_REPORT_DFID_NAME,
                                                os.O_RDONLY), "fanotify_init")
        self.mark_all()

    def path_of(self, bait: Bait) -> str:
        return resolve(bait, self.home)

    def mark_all(self) -> None:
        plant(self.baits, self.home)
        for b in self.baits:
            p = self.path_of(b).encode()
            _check(_libc.fanotify_mark(self.perm, FAN_MARK_ADD, FAN_OPEN_PERM, AT_FDCWD, p), "fanotify_mark")
            _check(_libc.fanotify_mark(self.notif, FAN_MARK_ADD, FAN_DELETE | FAN_MOVED_FROM, AT_FDCWD,
                                       os.path.dirname(p)), "fanotify_mark dir")

    def stop(self) -> None:
        self._stop = True

    def run(self) -> None:
        while not self._stop:
            ready, _, _ = select.select([self.perm, self.notif], [], [], 0.5)
            if self.perm in ready:
                self._handle_perm(os.read(self.perm, 4096))
            if self.notif in ready:
                self._handle_notif()
        os.close(self.perm)
        os.close(self.notif)

    def _events(self, buf: bytes):
        off = 0
        while off + _META.size <= len(buf):
            length, _, _, _, mask, fd, pid = _META.unpack_from(buf, off)
            yield mask, fd, pid
            off += length

    def _bait_by_fd(self, fd: int) -> Bait | None:
        try:
            st = os.fstat(fd)
        except OSError:
            return None
        for b in self.baits:
            try:
                bst = os.stat(self.path_of(b))
            except OSError:
                continue
            if (bst.st_dev, bst.st_ino) == (st.st_dev, st.st_ino):
                return b
        return None

    def _handle_perm(self, buf: bytes) -> None:
        for mask, fd, pid in self._events(buf):
            verdict = FAN_ALLOW
            try:
                if pid != os.getpid():
                    proc = identify(pid)
                    if proc is None or not is_allowed(proc, self.rules):
                        bait = self._bait_by_fd(fd) or self.baits[0]
                        if self.mode == "enforce":
                            verdict = FAN_DENY
                        try:
                            self.on_catch(proc or Proc(pid, "?", [], None, None, -1, []), bait, self.mode)
                        except Exception as e:  # сторож не должен падать из-за обработчика
                            log(f"on_catch: {e!r}")
            finally:
                os.write(self.perm, struct.pack("=iI", fd, verdict))
                os.close(fd)

    def _handle_notif(self) -> None:
        pids = []
        while True:
            try:
                buf = os.read(self.notif, 4096)
            except BlockingIOError:
                break
            pids += [pid for _, _, pid in self._events(buf)]
        missing = [b for b in self.baits if not os.path.exists(self.path_of(b))]
        if not missing:
            return
        pids = [pid for pid in pids if pid != os.getpid()]
        pid = pids[0] if pids else 0
        proc = identify(pid) if pid else None   # быстрый rm к этому моменту уже завершился
        plant(missing, self.home)
        for b in missing:
            p = self.path_of(b).encode()
            _check(_libc.fanotify_mark(self.perm, FAN_MARK_ADD, FAN_OPEN_PERM, AT_FDCWD, p), "fanotify_mark")
            if self.on_tamper:
                try:
                    self.on_tamper(proc, b, pid)
                except Exception as e:
                    log(f"on_tamper: {e!r}")


def log(msg: str) -> None:
    print(time.strftime("%F %T"), msg, flush=True)


# ------------------------------------------------------------------ команды

def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="baitguard")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plant", help="разложить недостающие приманки")
    p.add_argument("--home", default=None)
    args = ap.parse_args(argv)
    if args.cmd == "plant":
        for path in plant(load_baits(HERE / "baits.toml"), args.home or owner_home()):
            print("создана приманка:", path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
