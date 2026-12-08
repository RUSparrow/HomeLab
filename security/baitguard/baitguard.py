#!/usr/bin/env python3
"""Baitguard — антивирус-приманка.

Раскладывает поддельные секреты (baits.toml). Кто не из белого списка (allow.toml) открыл
приманку — получает отказ, замораживается, теряет сеть; хозяину приходит сообщение в Telegram.
Проект: docs/superpowers/specs/2026-12-08-baitguard-design.md
"""
import base64
import hashlib
import shutil
import stat
import signal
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
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
# Настройки службы — /etc/baitguard (только root). Из репозитория (папка рядом) — только для тестов
# и ручных команд: служба от root не должна читать то, что может переписать обычный пользователь.
CONF = Path(os.environ.get("BAITGUARD_CONF", HERE))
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


def plant(baits: list[Bait], home: str) -> list[str]:
    """Создать недостающие приманки (права 600). Не идёт по символьным ссылкам: подложенную ссылку
    вместо приманки или временного файла удаляет (удаляется сама ссылка). От root не вызывать —
    для службы есть plant_as_owner()."""
    created = []
    for b in baits:
        p = Path(resolve(b, home))
        if p.is_symlink() or (p.exists() and not p.is_file()):
            p.unlink()                         # каталог на месте приманки — ошибка, сторож её переживёт
        elif p.is_file():
            continue
        p.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        tmp = p.with_name(p.name + ".bg-tmp")
        if tmp.is_symlink() or tmp.exists():
            tmp.unlink()
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(render(b.kind))
        os.replace(tmp, p)
        created.append(str(p))
    return created


def plant_as_owner(baits: list[Bait], home: str) -> list[str]:
    """plant() в отдельном процессе с правами хозяина домашней папки: от root нельзя — вор от имени
    sparrow подложил бы ссылку на /etc/shadow. Ошибки не бросает (пишет в журнал)."""
    if os.geteuid() != 0:
        try:
            return plant(baits, home)
        except OSError as e:
            log(f"plant: {e!r}")
            return []
    st = os.stat(home)
    if st.st_uid == 0:
        log(f"plant: {home} принадлежит root — приманки не создаю")
        return []
    args = [sys.executable, "-I", str(Path(__file__).resolve()), "plant", "--home", home]
    for b in baits:
        args += ["--bait", f"{b.path}:{b.kind}"]
    r = subprocess.run(args, user=st.st_uid, group=st.st_gid, extra_groups=[], capture_output=True, text=True,
                       timeout=30, env={"PATH": "/usr/bin:/bin", "BAITGUARD_CONF": str(CONF)}, cwd=home)
    if r.returncode != 0:
        log(f"plant: {r.stderr.strip()[-300:]}")
    return [l.split(": ", 1)[1] for l in r.stdout.splitlines() if l.startswith("создана приманка: ")]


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
    try:
        r = subprocess.run(["docker", "inspect", "-f", "{{.Name}}", cid], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return None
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
FAN_MARK_ADD, FAN_MARK_DONT_FOLLOW = 0x01, 0x04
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
        plant_as_owner(self.baits, self.home)
        BAIT_PATHS.update(self.path_of(b) for b in self.baits)
        for b in self.baits:
            self._mark(b)

    def _mark(self, b: Bait) -> None:
        """Метка только на обычный файл и без перехода по ссылке: иначе вор подсунул бы ссылку на libc."""
        p = self.path_of(b)
        try:
            if not stat.S_ISREG(os.lstat(p).st_mode):
                return
            _check(_libc.fanotify_mark(self.perm, FAN_MARK_ADD | FAN_MARK_DONT_FOLLOW, FAN_OPEN_PERM, AT_FDCWD,
                                       p.encode()), "fanotify_mark")
            _check(_libc.fanotify_mark(self.notif, FAN_MARK_ADD | FAN_MARK_DONT_FOLLOW, FAN_DELETE | FAN_MOVED_FROM,
                                       AT_FDCWD, os.path.dirname(p).encode()), "fanotify_mark dir")
        except OSError as e:
            log(f"метка {p}: {e!r}")

    def stop(self) -> None:
        self._stop = True

    def run(self) -> None:
        while not self._stop:
            ready, _, _ = select.select([self.perm, self.notif], [], [], 0.5)
            if self.perm in ready:
                self._handle_perm(os.read(self.perm, 4096))
            if self.notif in ready:
                try:
                    self._handle_notif()
                except Exception as e:      # сторож не должен умирать из-за приманки
                    log(f"notif: {e!r}")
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
                if pid == os.getpid():
                    continue
                proc = identify(pid)
                if proc is None or not is_allowed(proc, self.rules):
                    bait = self._bait_by_fd(fd) or self.baits[0]
                    if self.mode == "enforce":
                        verdict = FAN_DENY
                    self.on_catch(proc or Proc(pid, "?", [], None, None, -1, []), bait, self.mode)
            except Exception as e:     # сторож не должен падать; ответ ядру — всегда, в finally
                log(f"perm pid {pid}: {e!r}")
                if self.mode == "enforce":
                    verdict = FAN_DENY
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
        missing = [b for b in self.baits if not os.path.isfile(self.path_of(b)) or os.path.islink(self.path_of(b))]
        if not missing:
            return
        pids = [pid for pid in pids if pid != os.getpid()]
        pid = pids[0] if pids else 0
        proc = identify(pid) if pid else None   # быстрый rm к этому моменту уже завершился
        plant_as_owner(missing, self.home)
        for b in missing:
            self._mark(b)
            if self.on_tamper:
                try:
                    self.on_tamper(proc, b, pid)
                except Exception as e:
                    log(f"on_tamper: {e!r}")


def log(msg: str) -> None:
    print(time.strftime("%F %T"), msg, flush=True)


# ------------------------------------------------------------------ изоляция и решения хозяина

STATE_DIR = Path("/var/lib/baitguard")
CG_ROOT = Path("/sys/fs/cgroup/baitguard")
NFT_TABLE = "baitguard"
TG_NOTIFY = "/home/sparrow/.local/bin/tg-notify"
QUARANTINE_DAYS = 30
REMIND_HOURS = 24
SYSTEM_PREFIXES = ("/usr/", "/bin/", "/sbin/", "/lib/", "/lib64/", "/snap/")


def _tg(text: str) -> None:
    subprocess.run(["runuser", "-u", OWNER, "--", TG_NOTIFY, text], timeout=30, check=False)


NOTIFY = _tg


def _run(*cmd, check=False, timeout=20) -> subprocess.CompletedProcess:
    """Внешняя команда с тайм-аутом: зависший docker/containerd не должен вешать сторожа."""
    try:
        return subprocess.run(list(cmd), capture_output=True, text=True, check=check, timeout=timeout)
    except subprocess.TimeoutExpired:
        if check:
            raise
        return subprocess.CompletedProcess(list(cmd), 124, "", "timeout")


def _is_bait(path) -> bool:
    """Это приманка (по inode — ловит и ссылки)? stat() файл не открывает, события не будет."""
    try:
        st = os.stat(path)
    except OSError:
        return False
    for b in BAIT_PATHS:
        try:
            bst = os.stat(b)
        except OSError:
            continue
        if (bst.st_dev, bst.st_ino) == (st.st_dev, st.st_ino):
            return True
    return False


def _sha256(path) -> str | None:
    if _is_bait(path):          # открыть приманку из потока сторожа = ждать самого себя
        return None
    try:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


INTERPRETERS = ("sh", "bash", "dash", "zsh", "python*", "perl*", "node", "ruby*", "php*")
BAIT_PATHS: set[str] = set()   # заполняет Watcher; служба не должна открывать приманки сама (иначе ждёт себя)


def _script_of(proc: Proc) -> str | None:
    """Скрипт, который выполняет интерпретатор (bash x.sh, python3 x.py); у прочих программ — None.
    Относительный путь — от рабочей папки процесса, не службы."""
    if not _match(os.path.basename(proc.exe), INTERPRETERS):
        return None
    try:
        cwd = os.readlink(f"/proc/{proc.pid}/cwd")
    except OSError:
        cwd = "/"
    for a in proc.cmdline[1:]:
        if a.startswith("-"):
            continue
        path = os.path.normpath(os.path.join(cwd, a))
        return path if os.path.isfile(path) and not _is_bait(path) else None
    return None


STOP_EXES = ("*/claude/versions/*", "*/tmux", "*/sshd", "*/systemd", "*/containerd-shim*", "*/dockerd",
             "*/containerd", "*/sudo", "*/su", "*/login", "*/runuser", "*/cron")


def attack_root(proc: Proc, rules=(), ident=None) -> Proc:
    """Корень атаки: поднимаемся по родителям, пока родитель — скрипт под интерпретатором
    (bash stealer.sh) или программа вне системных папок. Стоп: разрешённые белым списком,
    Claude, tmux, sshd, systemd, контейнерные шимы, `bash -c` и процессы без exe."""
    ident = ident or identify
    root = proc
    for ppid, _ in proc.parents:
        if ppid <= 1 or ppid == os.getpid():
            break
        parent = ident(ppid)
        if parent is None or not parent.exe or _match(parent.exe, STOP_EXES) or is_allowed(parent, rules):
            break
        if _script_of(parent) or not parent.exe.startswith(SYSTEM_PREFIXES):
            root = parent
        else:
            break
    return root


def _descendants(pid: int) -> list[int]:
    children: dict[int, list[int]] = {}
    for d in Path("/proc").iterdir():
        if d.name.isdigit():
            try:
                ppid, _ = _ppid_exe(int(d.name), "/proc")
            except (OSError, ValueError):
                continue
            children.setdefault(ppid, []).append(int(d.name))
    out, todo = [], [pid]
    while todo:
        cur = todo.pop()
        out.append(cur)
        todo += children.get(cur, [])
    return out


def _inc_dir(iid: str) -> Path:
    return STATE_DIR / "incidents" / iid


def _save(inc: dict) -> None:
    d = _inc_dir(inc["id"])
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = d / "incident.json.tmp"
    tmp.write_text(json.dumps(inc, ensure_ascii=False, indent=2))
    os.replace(tmp, d / "incident.json")


def load_incident(iid: str) -> dict:
    return json.loads((_inc_dir(iid) / "incident.json").read_text())


def list_incidents() -> list[dict]:
    out = []
    for f in sorted((STATE_DIR / "incidents").glob("*/incident.json")):
        try:
            out.append(json.loads(f.read_text()))
        except (OSError, ValueError):
            log(f"битый инцидент: {f}")
    return out


def _nft_ensure() -> None:
    if _run("nft", "list", "table", "inet", NFT_TABLE).returncode == 0:
        return
    spec = (f"table inet {NFT_TABLE} {{\n"
            "  chain output { type filter hook output priority 0; policy accept; }\n"
            "  chain input { type filter hook input priority 0; policy accept; }\n}\n")
    subprocess.run(["nft", "-f", "-"], input=spec, text=True, check=True)


def _nft_block(iid: str) -> None:
    _nft_ensure()
    for chain in ("output", "input"):
        _run("nft", "add", "rule", "inet", NFT_TABLE, chain, "socket", "cgroupv2", "level", "2",
             f'"baitguard/{iid}"', "drop", "comment", f'"{iid}"', check=True)


def _nft_unblock(iid: str) -> None:
    for chain in ("output", "input"):
        out = _run("nft", "-a", "list", "chain", "inet", NFT_TABLE, chain).stdout
        for m in re.finditer(rf'comment "{re.escape(iid)}" # handle (\d+)', out):
            _run("nft", "delete", "rule", "inet", NFT_TABLE, chain, "handle", m.group(1))


def _who(proc: dict) -> str:
    where = proc.get("container") and f"контейнер {proc['container']}" or proc.get("unit") or "—"
    parent = proc["parents"][0][1] if proc.get("parents") else "—"
    return f"{proc['exe']} (pid {proc['pid']}, uid {proc['uid']}, {where}, родитель {parent})\nКоманда: {' '.join(proc['cmdline'])[:300]}"


def contain(proc: Proc, bait: Bait, rules=()) -> str:
    """Заморозить процесс и корень атаки с потомками, отрезать от сети, собрать улики, сообщить. Вернуть id.
    Запись инцидента (status "containing") сохраняется до изоляции: при сбое его можно отпустить."""
    iid = time.strftime("%Y%m%d-%H%M%S") + f"-{proc.pid}"
    script = _script_of(proc)
    inc = {"id": iid, "time": time.time(), "status": "containing", "bait": bait.path, "kind": bait.kind,
           "proc": proc.__dict__, "exe_sha256": _sha256(f"/proc/{proc.pid}/exe"), "script": script,
           "script_sha256": _sha256(script) if script else None, "orig_cgroups": {}, "networks": [],
           "fds": [], "sockets": "", "files": [], "last_reminder": time.time()}
    root = attack_root(proc, rules)
    inc["root"] = {"pid": root.pid, "exe": root.exe, "cmdline": root.cmdline, "script": _script_of(root),
                   "script_sha256": _sha256(_script_of(root)) if _script_of(root) else None}
    for fd in Path(f"/proc/{proc.pid}/fd").glob("*"):
        try:
            inc["fds"].append(os.readlink(fd))
        except OSError:
            pass
    inc["sockets"] = "\n".join(l for l in _run("ss", "-tunap").stdout.splitlines() if f"pid={proc.pid}," in l)
    _save(inc)
    if proc.container:
        nets = _run("docker", "inspect", "-f", "{{range $k, $v := .NetworkSettings.Networks}}{{$k}} {{end}}",
                    proc.container).stdout.split()
        _run("docker", "pause", proc.container)
        for n in nets:
            _run("docker", "network", "disconnect", "-f", n, proc.container)
        inc["networks"] = nets
    else:
        cg = CG_ROOT / iid
        cg.mkdir(parents=True)
        for pid in _descendants(root.pid):
            try:
                inc["orig_cgroups"][str(pid)] = Path(f"/proc/{pid}/cgroup").read_text().strip().split("::", 1)[-1]
                (cg / "cgroup.procs").write_text(str(pid))
            except OSError:
                pass
        _save(inc)
        (cg / "cgroup.freeze").write_text("1")
        for _ in range(50):
            if "frozen 1" in (cg / "cgroup.events").read_text():
                break
            time.sleep(0.02)
        _nft_block(iid)
    inc["status"] = "frozen"
    _save(inc)
    origin = f"Запущена из: {' '.join(root.cmdline)[:200]} (pid {root.pid})\n" if root.pid != proc.pid else ""
    NOTIFY(f"🪤 Baitguard: поймал программу у приманки {bait.path}\n{_who(inc['proc'])}\n{origin}"
           f"Заморожена и без сети. Инцидент {iid}.\n"
           f"Ответь Claude: «в карантин {iid}», «удали {iid}» или «отпусти {iid}».")
    return iid


def _cleanup(inc: dict) -> None:
    iid = inc["id"]
    _nft_unblock(iid)
    cg = CG_ROOT / iid
    if cg.exists():
        for _ in range(50):
            try:
                cg.rmdir()
                break
            except OSError:
                time.sleep(0.05)


def _is_system_file(path: str) -> bool:
    return path.startswith(SYSTEM_PREFIXES) or _run("dpkg", "-S", path).returncode == 0


def _kill(inc: dict) -> None:
    proc = inc["proc"]
    if proc.get("container"):
        _run("docker", "unpause", proc["container"])
        _run("docker", "stop", proc["container"])
        return
    cg = CG_ROOT / inc["id"]
    if (cg / "cgroup.kill").exists():
        (cg / "cgroup.kill").write_text("1")
        for _ in range(100):
            if not (cg / "cgroup.procs").read_text().strip():
                break
            time.sleep(0.02)
    # Юниты не выключаем: пойманный ребёнок ssh/docker/cron — не повод отключать саму службу.


def _remove_files(inc: dict, keep: bool) -> None:
    """Файлы атаки — в карантин или удалить. Не трогаем: системные и пакетные файлы, интерпретаторы
    (node, python — пусть и вне /usr), файлы контейнеров (пути внутри контейнера), «(deleted)».
    Символьная ссылка переносится/удаляется сама, без перехода к цели."""
    if inc["proc"].get("container"):
        return
    qdir = STATE_DIR / "quarantine" / inc["id"]
    root = inc.get("root") or {}
    exes = {e for e in (inc["proc"]["exe"], root.get("exe")) if e and not _match(os.path.basename(e), INTERPRETERS)}
    for path in (exes | {inc.get("script"), root.get("script")}) - {None, "", "?"}:
        if path.endswith(" (deleted)"):
            continue
        link = os.path.islink(path)
        if not link and (not os.path.isfile(path) or _is_system_file(os.path.realpath(path))):
            continue
        if keep:
            qdir.mkdir(parents=True, exist_ok=True, mode=0o700)
            dst = qdir / f"{len(inc['files'])}-{os.path.basename(path)}"
            os.rename(path, dst) if os.stat(path, follow_symlinks=False).st_dev == os.stat(qdir).st_dev else shutil.move(path, dst)
            if not link:
                os.chmod(dst, 0)
            inc["files"].append({"from": path, "to": str(dst)})
        else:
            os.unlink(path)
            inc["files"].append({"from": path, "to": None})


def quarantine(iid: str, keep: bool = True) -> dict:
    """Убить процесс (и юнит/контейнер), его файлы — в карантин (keep) или удалить."""
    inc = load_incident(iid)
    _kill(inc)
    _remove_files(inc, keep)
    _cleanup(inc)
    inc.update(status="quarantined" if keep else "deleted", decided=time.time())
    _save(inc)
    return inc


def restore(iid: str) -> dict:
    """Вернуть файлы из карантина на место (процесс не запускается)."""
    inc = load_incident(iid)
    for f in inc["files"]:
        if f["to"] and os.path.lexists(f["to"]):
            if not os.path.islink(f["to"]):
                os.chmod(f["to"], 0o700)
            shutil.move(f["to"], f["from"])
    inc["status"] = "restored"
    _save(inc)
    return inc


def release(iid: str, trust: bool = False) -> dict:
    """Разморозить, вернуть сеть и прежние cgroup; trust — добавить правило в белый список."""
    inc = load_incident(iid)
    proc = inc["proc"]
    if proc.get("container"):
        _run("docker", "unpause", proc["container"])
        for n in inc["networks"]:
            _run("docker", "network", "connect", n, proc["container"])
    else:
        cg = CG_ROOT / iid
        if cg.exists():
            for pid, orig in inc["orig_cgroups"].items():
                try:
                    Path("/sys/fs/cgroup", orig.lstrip("/"), "cgroup.procs").write_text(pid)
                except OSError:
                    pass
            for pid in (cg / "cgroup.procs").read_text().split():   # потомки, родившиеся позже
                try:
                    Path("/sys/fs/cgroup/cgroup.procs").write_text(pid)
                except OSError:
                    pass
            (cg / "cgroup.freeze").write_text("0")
    _cleanup(inc)
    if trust:
        rule = {"name": f"доверено по инциденту {iid}", "exe": proc["exe"]}
        if proc.get("container"):
            rule["container"] = proc["container"]
        elif proc.get("unit"):
            rule["unit"] = proc["unit"]
        with open(CONF / "allow.toml", "a") as f:
            f.write("\n[[allow]]\n" + "".join(f"{k} = {json.dumps(v, ensure_ascii=False)}\n" for k, v in rule.items()))
    inc.update(status="released", decided=time.time())
    _save(inc)
    return inc


LEARN_DAYS = 14


def _state() -> dict:
    f = STATE_DIR / "state.json"
    if f.exists():
        return json.loads(f.read_text())
    STATE_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    st = {"learn_until": time.time() + LEARN_DAYS * 86400}
    f.write_text(json.dumps(st))
    return st


def current_mode() -> str:
    """learn — первые 14 дней после установки (только сообщать), потом enforce."""
    return "learn" if time.time() < _state()["learn_until"] else "enforce"


def set_mode(mode: str, days: float = LEARN_DAYS) -> None:
    st = _state()
    st["learn_until"] = time.time() + days * 86400 if mode == "learn" else 0
    (STATE_DIR / "state.json").write_text(json.dumps(st))


STATUS_FILE = Path("/run/baitguard/status.json")


def write_status(path: Path = None) -> None:
    """Сводка для Server Monitor (без подробностей инцидентов): режим, замороженные, обновлено."""
    path = path or STATUS_FILE
    incs = list_incidents()
    st = {"mode": current_mode(), "learn_until": _state()["learn_until"], "updated": time.time(),
          "incidents": len([i for i in incs if i["status"] != "learn"]),
          "learn_reports": len([i for i in incs if i["status"] == "learn"]),
          "frozen": [{"id": i["id"], "exe": i["proc"]["exe"], "bait": i["bait"]} for i in incs if i["status"] == "frozen"]}
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False))
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)


def _load_rules() -> list[dict]:
    with open(CONF / "allow.toml", "rb") as f:
        return tomllib.load(f).get("allow", [])


def serve() -> None:
    """Служба: сторож в отдельном потоке; раз в 30 с — режим и белый список заново."""
    import threading
    home = owner_home()
    rules_mtime = (CONF / "allow.toml").stat().st_mtime

    def on_catch(proc: Proc, bait: Bait, mode: str) -> None:
        if mode == "enforce":
            iid = contain(proc, bait, w.rules)
            log(f"пойман {proc.exe} pid {proc.pid}: {iid}")
        else:
            report_learn(proc, bait)
            log(f"обучение: {proc.exe} pid {proc.pid} открыл {bait.path}")

    def on_tamper(proc: Proc | None, bait: Bait, pid: int) -> None:
        who = _who(proc.__dict__) if proc else f"pid {pid} (уже завершился)"
        NOTIFY(f"🪤 Baitguard: приманку {bait.path} удалили или переименовали — вернул на место.\nКто: {who}")
        log(f"приманка {bait.path} удалена, кто: {who}")

    w = Watcher(load_baits(CONF / "baits.toml"), home, _load_rules(), current_mode(), on_catch, on_tamper)
    t = threading.Thread(target=w.run, daemon=True)
    t.start()
    log(f"сторожу {len(w.baits)} приманок, режим {w.mode}")
    while True:
        if not t.is_alive():          # сторож умер — пусть systemd перезапустит службу целиком
            log("поток сторожа умер, выхожу для перезапуска")
            os._exit(1)
        try:
            write_status()
            mode = current_mode()
            if mode != w.mode:
                log(f"режим: {w.mode} → {mode}")
                if mode == "enforce":
                    NOTIFY("🪤 Baitguard: две недели обучения закончились, теперь чужие программы у приманок замораживаются.")
                w.mode = mode
            m = (CONF / "allow.toml").stat().st_mtime
            if m != rules_mtime:
                rules_mtime, w.rules = m, _load_rules()
                log("белый список перечитан")
        except Exception as e:        # битый allow.toml и т. п. — работаем со старыми правилами
            log(f"служба: {e!r}")
        time.sleep(30)


_LEARN_SEEN: dict[tuple, float] = {}


def report_learn(proc: Proc, bait: Bait) -> None:
    """Режим обучения: записать «кто бы попался» и сообщить — не чаще раза в час на программу."""
    key = (proc.exe, proc.unit, proc.container)
    if time.time() - _LEARN_SEEN.get(key, 0) < 3600:
        return
    _LEARN_SEEN[key] = time.time()
    iid = time.strftime("%Y%m%d-%H%M%S") + f"-{proc.pid}"
    _save({"id": iid, "time": time.time(), "status": "learn", "bait": bait.path, "kind": bait.kind,
           "proc": proc.__dict__, "files": []})
    NOTIFY(f"🪤 Baitguard (обучение): эта программа открыла приманку {bait.path} и была бы заморожена:\n"
           f"{_who(proc.__dict__)}\nЕсли это своё — скажи Claude, добавим в белый список.")


def tick() -> None:
    """Раз в час: напомнить о замороженных (раз в сутки), почистить карантин старше 30 дней."""
    for inc in list_incidents():
        if inc["status"] == "frozen" and time.time() - inc.get("last_reminder", 0) >= REMIND_HOURS * 3600:
            NOTIFY(f"🪤 Baitguard: {inc['proc']['exe']} всё ещё заморожена (инцидент {inc['id']}). "
                   f"Ответь Claude: «в карантин {inc['id']}», «удали {inc['id']}» или «отпусти {inc['id']}».")
            inc["last_reminder"] = time.time()
            _save(inc)
    q = STATE_DIR / "quarantine"
    if q.exists():
        for d in q.iterdir():
            if time.time() - d.stat().st_mtime > QUARANTINE_DAYS * 86400:
                shutil.rmtree(d)


# ------------------------------------------------------------------ команды

def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="baitguard")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plant", help="разложить недостающие приманки")
    p.add_argument("--home", default=None)
    p.add_argument("--bait", action="append", default=[], help="путь:вид (по умолчанию — все из baits.toml)")
    sub.add_parser("list", help="инциденты")
    sub.add_parser("tick", help="напоминания и чистка карантина (по таймеру)")
    sub.add_parser("run", help="служба")
    m = sub.add_parser("mode", help="переключить режим")
    m.add_argument("mode", choices=["learn", "enforce"])
    m.add_argument("--days", type=float, default=LEARN_DAYS)
    for name, help_ in (("quarantine", "убить, файлы в карантин"), ("delete", "убить, файлы удалить"),
                        ("restore", "вернуть файлы из карантина"), ("release", "отпустить")):
        c = sub.add_parser(name, help=help_)
        c.add_argument("id")
        if name == "release":
            c.add_argument("--trust", action="store_true", help="и добавить в белый список")
    args = ap.parse_args(argv)
    if args.cmd == "plant":
        baits = [Bait(*b.rsplit(":", 1)) for b in args.bait] or load_baits(CONF / "baits.toml")
        home = args.home or owner_home()
        for path in (plant_as_owner(baits, home) if os.geteuid() == 0 else plant(baits, home)):
            print("создана приманка:", path)
    elif args.cmd == "list":
        for inc in list_incidents():
            print(inc["id"], inc["status"], inc["bait"], inc["proc"]["exe"], inc["proc"].get("unit") or inc["proc"].get("container") or "")
    elif args.cmd == "tick":
        tick()
    elif args.cmd == "run":
        serve()
    elif args.cmd == "mode":
        set_mode(args.mode, args.days)
        print("режим:", current_mode())
    elif args.cmd == "quarantine":
        print(quarantine(args.id)["status"])
    elif args.cmd == "delete":
        print(quarantine(args.id, keep=False)["status"])
    elif args.cmd == "restore":
        print(restore(args.id)["status"])
    elif args.cmd == "release":
        print(release(args.id, trust=args.trust)["status"])
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
