#!/usr/bin/env python3
"""osta-bot: алерты по лотам osta.ee с кнопками «Следить / Забыть».

Отдельный бот (не @sparrow_homelab_bot: нажатия там забирает плагин Claude).
  osta_bot.py serve        — служба: ловит нажатия кнопок, пишет выбор в state.json
  osta_bot.py send <lot>   — текст из stdin → сообщение с кнопками (вызывает osta-ssh)
  osta_bot.py list         — JSON {"watch": [...], "forget": [...]} для сторожа на ПК
  osta_bot.py bgsend <id>  — Baitguard на ПК: текст из stdin → алерт «Карантин / Удалить / Отпустить»
  osta_bot.py bglist       — JSON {id: решение} ещё не выполненных решений Baitguard
  osta_bot.py bgdone <id>  — ПК выполнил решение — забыть его

Токен — tools/osta-bot/.env (TELEGRAM_BOT_TOKEN, не в git). Получатель и единственный,
кому можно нажимать кнопки, — ID из ~/.claude/channels/telegram/access.json.
"""
import fcntl
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
STATE = Path.home() / ".local/share/osta-bot/state.json"
ACCESS = Path.home() / ".claude/channels/telegram/access.json"
LABEL = {"w": "👀 Слежу", "f": "🚫 Забыт", "q": "🗄 В карантин", "d": "🗑 Удалить", "r": "✅ Отпустить"}
BG_ID = r"pc-\d{8}-\d{6}-\d{1,7}"
BG_ACT = {"q": "quarantine", "d": "delete", "r": "release"}


def token():
    env = HERE / ".env"
    if not env.exists():
        sys.exit("osta-bot: нет файла tools/osta-bot/.env с TELEGRAM_BOT_TOKEN")
    for line in env.read_text().splitlines():
        if line.startswith("TELEGRAM_BOT_TOKEN="):
            return line.split("=", 1)[1].strip()
    sys.exit("osta-bot: нет TELEGRAM_BOT_TOKEN в tools/osta-bot/.env")


def owner_id():
    return str(json.loads(ACCESS.read_text())["allowFrom"][0])


def api(method, **params):
    data = urllib.parse.urlencode(
        {k: json.dumps(v) if isinstance(v, (dict, list)) else v for k, v in params.items()}
    ).encode()
    url = f"https://api.telegram.org/bot{token()}/{method}"
    try:
        with urllib.request.urlopen(url, data=data, timeout=70) as r:
            res = json.load(r)
    except urllib.error.HTTPError as e:  # Telegram пишет причину в теле ответа
        res = json.load(e)
    if not res.get("ok"):
        raise RuntimeError(f"{method}: {res}")
    return res["result"]


def load_state():
    try:
        s = json.loads(STATE.read_text())
    except FileNotFoundError:
        s = {"watch": [], "forget": []}
    s.setdefault("bg", {})
    return s


def save_state(s):
    STATE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(s, ensure_ascii=False, indent=1))
    tmp.replace(STATE)


def locked():
    """Служба (нажатия) и bgdone (по SSH) пишут state.json одновременно — по очереди."""
    STATE.parent.mkdir(parents=True, exist_ok=True)
    f = open(STATE.with_suffix(".lock"), "w")
    fcntl.flock(f, fcntl.LOCK_EX)
    return f


def choose(lot, kind):
    s = load_state()
    s["watch"] = [x for x in s["watch"] if x != lot]
    s["forget"] = [x for x in s["forget"] if x != lot]
    s["watch" if kind == "w" else "forget"].append(lot)
    save_state(s)


def bg_keyboard(inc):
    return {"inline_keyboard": [[
        {"text": "🗄 Карантин", "callback_data": f"bq:{inc}"},
        {"text": "🗑 Удалить", "callback_data": f"bd:{inc}"},
        {"text": "✅ Отпустить", "callback_data": f"br:{inc}"},
    ]]}


def keyboard(lot):
    return {"inline_keyboard": [[
        {"text": "👀 Следить", "callback_data": f"w:{lot}"},
        {"text": "🚫 Забыть", "callback_data": f"f:{lot}"},
    ]]}


def cmd_send(lot):
    if not re.fullmatch(r"\d{4,12}", lot):
        sys.exit("osta-bot: номер лота — только цифры")
    text = sys.stdin.read().strip()
    if not text:
        sys.exit("osta-bot: пустой текст")
    api("sendMessage", chat_id=owner_id(), text=text[:4000], reply_markup=keyboard(lot))


def bg_check(inc):
    if not re.fullmatch(BG_ID, inc):
        sys.exit("osta-bot: id инцидента — pc-ГГГГММДД-ччммсс-<pid>")


def cmd_bgsend(inc):
    bg_check(inc)
    text = sys.stdin.read().strip()
    if not text:
        sys.exit("osta-bot: пустой текст")
    api("sendMessage", chat_id=owner_id(), text=text[:4000], reply_markup=bg_keyboard(inc))


def cmd_bglist():
    print(json.dumps(load_state()["bg"], ensure_ascii=False))


def cmd_bgdone(inc):
    bg_check(inc)
    with locked():
        s = load_state()
        s["bg"].pop(inc, None)
        save_state(s)


def cmd_list():
    print(json.dumps(load_state(), ensure_ascii=False))


def cmd_serve():
    owner = owner_id()
    offset = None
    while True:
        try:
            updates = api("getUpdates", timeout=50, offset=offset or 0,
                          allowed_updates=["callback_query", "message"])
        except Exception as e:  # сеть пропала — подождать и продолжить
            print(f"getUpdates: {e}", file=sys.stderr, flush=True)
            time.sleep(10)
            continue
        for u in updates:
            offset = u["update_id"] + 1
            cq = u.get("callback_query")
            if cq:
                handle_click(cq, owner)
            elif u.get("message", {}).get("chat", {}).get("id") is not None:
                chat = str(u["message"]["chat"]["id"])
                if chat == owner:
                    api("sendMessage", chat_id=chat,
                        text="Сюда приходят лоты osta.ee. Кнопки под сообщением: следить или забыть.")


def handle_click(cq, owner):
    data = cq.get("data", "")
    m = re.fullmatch(r"([wf]):(\d{4,12})", data) or re.fullmatch(rf"b([qdr]):({BG_ID})", data)
    if str(cq["from"]["id"]) != owner or not m:
        api("answerCallbackQuery", callback_query_id=cq["id"], text="Нет доступа")
        return
    kind, lot = m.groups()
    with locked():
        if kind in BG_ACT:
            s = load_state()
            s["bg"][lot] = BG_ACT[kind]
            save_state(s)
            kb = bg_keyboard(lot)
        else:
            choose(lot, kind)
            kb = keyboard(lot)
    api("answerCallbackQuery", callback_query_id=cq["id"], text=LABEL[kind])
    msg = cq.get("message")
    if msg and msg.get("text") is not None:
        text = re.sub(r"\n\n(" + "|".join(LABEL.values()) + ")$", "", msg["text"])
        try:
            api("editMessageText", chat_id=msg["chat"]["id"], message_id=msg["message_id"],
                text=f"{text}\n\n{LABEL[kind]}", reply_markup=kb)
        except RuntimeError as e:
            print(f"edit: {e}", file=sys.stderr, flush=True)
    print(f"{kind} {lot}", flush=True)


if __name__ == "__main__":
    args = sys.argv[1:]
    if args[:1] == ["serve"]:
        cmd_serve()
    elif args[:1] == ["send"] and len(args) == 2:
        cmd_send(args[1])
    elif args[:1] == ["list"]:
        cmd_list()
    elif args[:1] == ["bgsend"] and len(args) == 2:
        cmd_bgsend(args[1])
    elif args[:1] == ["bglist"]:
        cmd_bglist()
    elif args[:1] == ["bgdone"] and len(args) == 2:
        cmd_bgdone(args[1])
    else:
        sys.exit(__doc__)
