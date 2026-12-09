"""Тесты osta-bot: решения Baitguard (кнопки) и ограниченный режим osta-ssh.

Запуск: python3 -m unittest tools/osta-bot/test_osta_bot.py
"""
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import osta_bot  # noqa: E402

ID = "pc-20261209-153012-4321"


class BgTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p = [mock.patch.object(osta_bot, "STATE", Path(self.tmp.name) / "state.json"),
             mock.patch.object(osta_bot, "owner_id", return_value="42")]
        self.calls = []
        p.append(mock.patch.object(osta_bot, "api", side_effect=lambda m, **kw: self.calls.append((m, kw)) or {}))
        for x in p:
            x.start()
            self.addCleanup(x.stop)

    def click(self, data, user=42):
        osta_bot.handle_click({"id": "c1", "data": data, "from": {"id": user},
                               "message": {"chat": {"id": 42}, "message_id": 7, "text": "алерт"}}, "42")

    def answers(self):
        return [kw.get("text") for m, kw in self.calls if m == "answerCallbackQuery"]

    def test_bg_click_records_decision(self):
        self.click(f"bq:{ID}")
        self.assertEqual(osta_bot.load_state()["bg"], {ID: "quarantine"})
        self.click(f"br:{ID}")  # передумал — последнее решение
        self.assertEqual(osta_bot.load_state()["bg"], {ID: "release"})

    def test_bg_click_bad_id_rejected(self):
        self.click("bq:../x")
        self.assertEqual(osta_bot.load_state().get("bg", {}), {})
        self.assertEqual(self.answers(), ["Нет доступа"])

    def test_bg_click_other_user_rejected(self):
        self.click(f"bd:{ID}", user=666)
        self.assertEqual(osta_bot.load_state().get("bg", {}), {})
        self.assertEqual(self.answers(), ["Нет доступа"])

    def test_lot_click_still_works(self):
        self.click("w:123456")
        self.assertEqual(osta_bot.load_state()["watch"], ["123456"])

    def test_bglist_and_done(self):
        self.click(f"bq:{ID}")
        self.click("bd:pc-20261209-153013-1")
        out = io.StringIO()
        with redirect_stdout(out):
            osta_bot.cmd_bglist()
        self.assertEqual(json.loads(out.getvalue()), {ID: "quarantine", "pc-20261209-153013-1": "delete"})
        osta_bot.cmd_bgdone(ID)
        self.assertEqual(osta_bot.load_state()["bg"], {"pc-20261209-153013-1": "delete"})

    def test_bgsend_rejects_bad_id(self):
        with self.assertRaises(SystemExit):
            osta_bot.cmd_bgsend("../../etc")

    def test_bgsend_has_three_buttons(self):
        with mock.patch("sys.stdin", io.StringIO("вор пойман")):
            osta_bot.cmd_bgsend(ID)
        m, kw = self.calls[-1]
        self.assertEqual(m, "sendMessage")
        row = kw["reply_markup"]["inline_keyboard"][0]
        self.assertEqual([b["callback_data"] for b in row], [f"bq:{ID}", f"bd:{ID}", f"br:{ID}"])


class OstaSshTest(unittest.TestCase):
    def run_ssh(self, mode, cmd):
        env = dict(os.environ, SSH_ORIGINAL_COMMAND=cmd)
        return subprocess.run(["bash", str(HERE / "osta-ssh"), *mode], env=env,
                              capture_output=True, text=True, timeout=20)

    def test_baitguard_mode_refuses_lot_commands(self):
        self.assertEqual(self.run_ssh(["baitguard"], "list").returncode, 2)
        self.assertEqual(self.run_ssh(["baitguard"], "").returncode, 2)

    def test_baitguard_mode_checks_id(self):
        self.assertEqual(self.run_ssh(["baitguard"], "bg-done ../x").returncode, 2)
        self.assertEqual(self.run_ssh(["baitguard"], f"bg-alert {ID} extra").returncode, 2)

    def test_baitguard_note_takes_no_args(self):
        self.assertEqual(self.run_ssh(["baitguard"], "bg-note x").returncode, 2)

    def test_lot_mode_refuses_bg_commands(self):
        self.assertEqual(self.run_ssh([], "bg-decisions").returncode, 2)


if __name__ == "__main__":
    unittest.main()
