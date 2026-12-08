import io, json, os, sys, tempfile, time, unittest
from contextlib import redirect_stdout
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
import baitguard as bg  # noqa: E402

PROC = bg.Proc(4242, "/tmp/x/evil", ["/tmp/x/evil"], "foo.service", None, 1000, [(1, "/usr/lib/systemd/systemd")])


class CliTest(unittest.TestCase):
    def setUp(self):
        bg.STATE_DIR = Path(tempfile.mkdtemp())
        self.msgs = []
        bg.NOTIFY = self.msgs.append
        bg._LEARN_SEEN.clear()

    def incident(self, iid, status="frozen", reminded_h=0):
        bg._save({"id": iid, "time": time.time(), "status": status, "bait": "~/.aws/credentials", "kind": "aws",
                  "proc": PROC.__dict__, "files": [], "last_reminder": time.time() - reminded_h * 3600})

    def test_learn_report_is_rate_limited_per_program(self):
        bait = bg.Bait("~/.aws/credentials", "aws")
        bg.report_learn(PROC, bait)
        bg.report_learn(PROC, bait)
        self.assertEqual(len(self.msgs), 1)
        self.assertIn("/tmp/x/evil", self.msgs[0])
        self.assertEqual(len(bg.list_incidents()), 1)
        self.assertEqual(bg.list_incidents()[0]["status"], "learn")

    def test_tick_reminds_about_frozen_after_24h(self):
        self.incident("a", reminded_h=25)
        self.incident("b", reminded_h=2)
        bg.tick()
        self.assertEqual(len(self.msgs), 1)
        self.assertIn("a", self.msgs[0])
        bg.tick()
        self.assertEqual(len(self.msgs), 1)

    def test_tick_purges_old_quarantine(self):
        old = bg.STATE_DIR / "quarantine" / "old"
        new = bg.STATE_DIR / "quarantine" / "new"
        for d in (old, new):
            d.mkdir(parents=True)
            (d / "f").write_text("x")
        t = time.time() - 31 * 86400
        os.utime(old, (t, t))
        bg.tick()
        self.assertFalse(old.exists())
        self.assertTrue(new.exists())

    def test_cli_list_shows_incidents(self):
        self.incident("20261208-120000-4242")
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(bg.main(["list"]), 0)
        self.assertIn("20261208-120000-4242", buf.getvalue())
        self.assertIn("frozen", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
