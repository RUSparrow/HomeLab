#!/usr/bin/env python3
"""Панель Docker-стеков в Telegram на 5 минут.

Бот @sparrow_homelab_bot обычно слушает плагин Claude (claude-telegram).
Читать обновления бота может только одна программа, поэтому панель
замораживает плагин (SIGSTOP), сама отвечает на кнопки и через 5 минут
(или по «Закрыть») размораживает его (SIGCONT). Разговор Claude не теряется.
Запуск: systemctl --user start tg-panel (служба ещё раз размораживает плагин
в ExecStopPost, даже если скрипт упадёт).

Стеки и кнопки — через API Server Monitor (те же проверки, что на сайте).
"""
import json
import os
import signal
import ssl
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

STATE = Path.home() / ".claude/channels/telegram"
TOKEN = (STATE / ".env").read_text().split("TELEGRAM_BOT_TOKEN=")[1].split()[0]
ALLOWED = set(json.loads((STATE / "access.json").read_text())["allowFrom"])
CHAT = int(sorted(ALLOWED)[0])
MONITOR = "https://localhost:8080"  # шлюз; сертификат выписан на имя, поэтому без проверки
NO_TOUCH = {"amnezia-awg2", "duckdns"}  # VPN и DNS — путь к серверу, не трогаем
LIFETIME = 300
KEYBOARD = {"keyboard": [[{"text": "Панель"}]], "resize_keyboard": True, "is_persistent": True}

_insecure = ssl.create_default_context()
_insecure.check_hostname = False
_insecure.verify_mode = ssl.CERT_NONE


def tg(method, **params):
    req = urllib.request.Request(f"https://api.telegram.org/bot{TOKEN}/{method}",
                                 json.dumps(params).encode(), {"Content-Type": "application/json"})
    try:
        return json.load(urllib.request.urlopen(req, timeout=40))
    except urllib.error.HTTPError as e:
        return json.load(e)


def monitor(path, payload=None):
    req = urllib.request.Request(MONITOR + path, json.dumps(payload).encode() if payload else None,
                                 {"Content-Type": "application/json", "X-Requested-With": "server-monitor"})
    try:
        return json.load(urllib.request.urlopen(req, timeout=20, context=_insecure))
    except urllib.error.HTTPError as e:
        return {"detail": json.load(e).get("detail", f"HTTP {e.code}")}


def plugin_pid():
    try:
        pid = int((STATE / "bot.pid").read_text())
        args = subprocess.run(["ps", "-p", str(pid), "-o", "args="], capture_output=True, text=True).stdout
        return pid if "server.ts" in args else None
    except (OSError, ValueError):
        return None


def stacks():
    return [s for s in monitor("/api/metrics").get("docker", {}).get("stacks", []) if s["kind"] != "host"]


DOT = {"running": "🟢", "stopped": "⚪", "mixed": "🟡", "unhealthy": "🔴"}
STATUS = {"running": "работает", "stopped": "выключен", "mixed": "частично", "unhealthy": "ошибка"}


def _btn(text, data, style=None):
    b = {"text": text, "callback_data": data[:64]}
    if style:
        b["style"] = style
    return {"type": "button", "button": b}


def main_view(deadline, note=""):
    st = stacks()
    up = sum(s["status"] == "running" for s in st)
    blocks = [
        {"type": "heading", "size": 2, "text": "🐳 Docker-стеки"},
        {"type": "paragraph", "text": [
            "Работают ", {"type": "bold", "text": f"{up} из {len(st)}"},
            ". Панель закроется в ", {"type": "bold", "text": time.strftime("%H:%M", time.localtime(deadline))},
            ", пока она открыта, Claude на паузе."]},
    ]
    if note:
        blocks.append({"type": "blockquote", "blocks": [{"type": "paragraph", "text": note}]})
    # Таблица, а не кнопки под сообщением: в ней название ровно по левому краю.
    cells = []
    for s in st:
        n = s["name"]
        row = [{"text": [DOT.get(s["status"], "🟡") + " ", _btn(n, f"s:{n}", "link")], "align": "left", "valign": "middle"}]
        if n in NO_TOUCH:
            row += [{"align": "center", "valign": "middle"}] * 2  # пустые ячейки
        else:
            row.append({"text": _btn("Выкл", f"off:{n}:h", "danger") if s["status"] == "running"
                        else _btn("Вкл", f"on:{n}:h", "success"), "align": "center", "valign": "middle"})
            row.append({"text": _btn("Рестарт", f"re:{n}:h", "primary"), "align": "center", "valign": "middle"})
        cells.append(row)
    blocks.append({"type": "table", "cells": cells, "is_compact": True})
    blocks.append({"type": "buttons", "align": "center", "buttons": [
        _btn("Обновить", "home", "primary")["button"], _btn("Закрыть", "close")["button"]]})
    return {"blocks": blocks}, {"inline_keyboard": []}


def stack_view(name, note=""):
    s = next((x for x in stacks() if x["name"] == name), None)
    if not s:
        return {"markdown": f"Стек `{name}` не найден."}, {"inline_keyboard": [[{"text": "← Назад", "callback_data": "home"}]]}
    md = (f"## {DOT.get(s['status'], '🟡')} {s['name']}\n\n{s.get('description') or ''}\n\n"
          f"| | |\n|---|---|\n| Состояние | **{STATUS.get(s['status'], s['status'])}** |\n"
          f"| Контейнеры | {s['running_count']} из {s['container_count']} |\n"
          f"| Порты | {s.get('ports') or '—'} |")
    if note:
        md += f"\n\n> {note}"
    row = []
    if name in NO_TOUCH:
        md += "\n\nVPN и DNS из Telegram не трогаю: через них ты попадаешь на сервер."
    elif s["status"] == "running":
        row = [{"text": "Выключить", "callback_data": f"off:{name}"[:64], "style": "danger"},
               {"text": "Перезапустить", "callback_data": f"re:{name}"[:64], "style": "primary"}]
    else:
        row = [{"text": "Включить", "callback_data": f"on:{name}"[:64], "style": "success"}]
    rows = [row] if row else []
    rows.append([{"text": "Обновить", "callback_data": f"s:{name}"[:64]}, {"text": "← Назад", "callback_data": "home"}])
    return {"markdown": md}, {"inline_keyboard": rows}


def act(name, action):
    s = next((x for x in stacks() if x["name"] == name), None)
    if not s or name in NO_TOUCH:
        return "Нельзя"
    r = monitor("/api/docker/toggle", {"kind": s["kind"], "name": s["name"], "project": s.get("project") or "",
                                       "action": "restart" if action == "re" else "toggle"})
    return r.get("message") or r.get("detail") or "Готово"


def main():
    pid = plugin_pid()
    if pid:
        os.kill(pid, signal.SIGSTOP)
    deadline = time.time() + LIFETIME
    offset = None
    msg_id = None
    try:
        rich, kb = main_view(deadline)
        r = tg("sendRichMessage", chat_id=CHAT, rich_message=rich, reply_markup=kb)
        msg_id = r.get("result", {}).get("message_id")
        while time.time() < deadline:
            wait = max(1, min(25, int(deadline - time.time())))
            r = tg("getUpdates", timeout=wait, offset=offset, allowed_updates=["message", "callback_query"])
            if not r.get("ok"):  # 409, пока не закрылся запрос плагина
                time.sleep(1)
                continue
            for u in r["result"]:
                offset = u["update_id"] + 1
                if "message" in u:
                    m = u["message"]
                    if str(m.get("from", {}).get("id")) in ALLOWED:
                        if msg_id:
                            tg("deleteMessage", chat_id=CHAT, message_id=msg_id)
                        note = "" if m.get("text") == "Панель" else "Сообщение не дошло до Claude: он на паузе. Нажми «Закрыть» и напиши ещё раз."
                        rich, kb = main_view(deadline, note)
                        msg_id = tg("sendRichMessage", chat_id=CHAT, rich_message=rich, reply_markup=kb).get("result", {}).get("message_id")
                    continue
                q = u.get("callback_query", {})
                if str(q.get("from", {}).get("id")) not in ALLOWED:
                    tg("answerCallbackQuery", callback_query_id=q["id"], text="Нет доступа")
                    continue
                data = q.get("data", "")
                msg_id = q["message"]["message_id"]
                if data == "close":
                    tg("answerCallbackQuery", callback_query_id=q["id"])
                    return
                kind, _, rest = data.partition(":")
                name, _, where = rest.partition(":")  # where == "h" — нажато в общем списке
                note = ""
                if kind in ("on", "off", "re"):
                    note = act(name, kind)
                    time.sleep(3)
                tg("answerCallbackQuery", callback_query_id=q["id"], text=note[:200])
                rich, kb = stack_view(name, note) if name and not where else main_view(deadline, note)
                tg("editMessageText", chat_id=CHAT, message_id=msg_id, rich_message=rich, reply_markup=kb)
    finally:
        if offset:  # подтверждаем прочитанное, чтобы Claude не получил нажатия кнопок
            tg("getUpdates", offset=offset, timeout=0)
        if msg_id:
            tg("deleteMessage", chat_id=CHAT, message_id=msg_id)
        tg("sendMessage", chat_id=CHAT, text="Панель закрыта, Claude снова на связи.", reply_markup=KEYBOARD)
        if pid:
            os.kill(pid, signal.SIGCONT)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(SystemExit))
    main()
