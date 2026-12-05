#!/usr/bin/env python3
"""osta-bot: алерты по лотам osta.ee с кнопками «Следить / Забыть».

Отдельный бот (не @sparrow_homelab_bot: нажатия там забирает плагин Claude).
  osta_bot.py serve        — служба: ловит нажатия кнопок, пишет выбор в state.json
  osta_bot.py send <lot>   — текст из stdin → сообщение с кнопками (вызывает osta-ssh)
  osta_bot.py list         — JSON {"watch": [...], "forget": [...]} для сторожа на ПК

Токен — tools/osta-bot/.env (TELEGRAM_BOT_TOKEN, не в git). Получатель и единственный,
кому можно нажимать кнопки, — ID из ~/.claude/channels/telegram/access.json.
"""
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
LABEL = {"w": "👀 Слежу", "f": "🚫 Забыт"}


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
        return json.loads(STATE.read_text())
    except FileNotFoundError:
        return {"watch": [], "forget": []}


def save_state(s):
    STATE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(s, ensure_ascii=False, indent=1))
    tmp.replace(STATE)


def choose(lot, kind):
    s = load_state()
    s["watch"] = [x for x in s["watch"] if x != lot]
    s["forget"] = [x for x in s["forget"] if x != lot]
    s["watch" if kind == "w" else "forget"].append(lot)
    save_state(s)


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
    m = re.fullmatch(r"([wf]):(\d{4,12})", cq.get("data", ""))
    if str(cq["from"]["id"]) != owner or not m:
        api("answerCallbackQuery", callback_query_id=cq["id"], text="Нет доступа")
        return
    kind, lot = m.groups()
    choose(lot, kind)
    api("answerCallbackQuery", callback_query_id=cq["id"], text=LABEL[kind])
    msg = cq.get("message")
    if msg and msg.get("text") is not None:
        text = re.sub(r"\n\n(👀 Слежу|🚫 Забыт)$", "", msg["text"])
        try:
            api("editMessageText", chat_id=msg["chat"]["id"], message_id=msg["message_id"],
                text=f"{text}\n\n{LABEL[kind]}", reply_markup=keyboard(lot))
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
    else:
        sys.exit(__doc__)
