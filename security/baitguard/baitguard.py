#!/usr/bin/env python3
"""Baitguard — антивирус-приманка.

Раскладывает поддельные секреты (baits.toml). Кто не из белого списка (allow.toml) открыл
приманку — получает отказ, замораживается, теряет сеть; хозяину приходит сообщение в Telegram.
Проект: docs/superpowers/specs/2026-12-08-baitguard-design.md
"""
import base64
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
