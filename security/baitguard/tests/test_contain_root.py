"""Нужен root: sudo python3 -m unittest discover -s tests"""
import json, os, socket, stat, subprocess, sys, tempfile, threading, time, unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
import baitguard as bg  # noqa: E402

EVIL = """
import socket, sys, time
port, out = int(sys.argv[1]), sys.argv[2]
while True:
    try:
        socket.create_connection(("127.0.0.1", port), timeout=0.5).close(); r = "ok"
    except OSError:
        r = "fail"
    with open(out, "a") as f: f.write(r + "\\n")
    time.sleep(0.2)
"""


def wait(cond, t=10):
    end = time.time() + t
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.1)
    return False


@unittest.skipUnless(os.geteuid() == 0, "нужен root")
class ContainTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        bg.STATE_DIR = Path(self.tmp, "state")
        self.msgs = []
        bg.NOTIFY = self.msgs.append
        self.srv = socket.socket()
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(50)
        self.port = self.srv.getsockname()[1]
        threading.Thread(target=self._accept, daemon=True).start()
        self.bait = bg.Bait("~/.aws/credentials", "aws")
        self.procs = []

    def _accept(self):
        while True:
            try:
                self.srv.accept()[0].close()
            except OSError:
                return

    def tearDown(self):
        self.srv.close()
        for p in self.procs:
            p.kill()
        for i in bg.list_incidents():
            if i["status"] == "frozen":
                bg.quarantine(i["id"])

    def spawn(self):
        script = Path(self.tmp, f"evil{time.time_ns()}.py")
        script.write_text(EVIL)
        out = Path(self.tmp, script.stem + ".out")
        p = subprocess.Popen([sys.executable, str(script), str(self.port), str(out)],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.procs.append(p)
        self.assertTrue(wait(lambda: out.exists() and "ok" in out.read_text()))
        return p, script, out

    def lines_after_reset(self, out, secs=2.0):
        out.write_text("")
        time.sleep(secs)
        return out.read_text().split()

    def test_contain_freezes_cuts_network_and_records(self):
        p, script, out = self.spawn()
        iid = bg.contain(bg.identify(p.pid), self.bait)
        cg = Path(bg.CG_ROOT, iid)
        self.assertIn("frozen 1", (cg / "cgroup.events").read_text())
        nft = subprocess.run(["nft", "list", "table", "inet", "baitguard"], capture_output=True, text=True).stdout
        self.assertIn(iid, nft)
        inc = json.loads(Path(bg.STATE_DIR, "incidents", iid, "incident.json").read_text())
        self.assertEqual(inc["status"], "frozen")
        self.assertEqual(inc["proc"]["pid"], p.pid)
        self.assertEqual(len(inc["script_sha256"]), 64)
        self.assertTrue(any(iid in m for m in self.msgs))
        self.assertEqual(self.lines_after_reset(out, 1.0), [])          # заморожен: ничего не пишет
        (cg / "cgroup.freeze").write_text("0")                          # разморозить только для проверки сети
        lines = self.lines_after_reset(out, 2.0)
        self.assertTrue(lines and set(lines) == {"fail"}, lines)

    def test_quarantine_kills_and_isolates_script(self):
        p, script, out = self.spawn()
        iid = bg.contain(bg.identify(p.pid), self.bait)
        bg.quarantine(iid)
        self.assertTrue(wait(lambda: p.poll() is not None))
        self.assertFalse(script.exists())
        q = list(Path(bg.STATE_DIR, "quarantine", iid).glob("*"))
        self.assertEqual(len(q), 1)
        self.assertEqual(stat.S_IMODE(q[0].stat().st_mode), 0)
        self.assertFalse(Path(bg.CG_ROOT, iid).exists())
        nft = subprocess.run(["nft", "list", "table", "inet", "baitguard"], capture_output=True, text=True).stdout
        self.assertNotIn(iid, nft)
        self.assertTrue(Path(sys.executable).exists())                  # системный python не тронут
        bg.restore(iid)
        self.assertTrue(script.exists())

    def test_release_resumes_with_network(self):
        p, script, out = self.spawn()
        iid = bg.contain(bg.identify(p.pid), self.bait)
        bg.release(iid)
        self.assertIn("ok", self.lines_after_reset(out, 2.0))
        self.assertFalse(Path(bg.CG_ROOT, iid).exists())
        p.kill()

    def test_release_after_manual_kill_cleans_up(self):
        p, script, out = self.spawn()
        iid = bg.contain(bg.identify(p.pid), self.bait)
        p.kill()
        self.assertTrue(wait(lambda: p.poll() is not None))
        bg.release(iid)
        self.assertFalse(Path(bg.CG_ROOT, iid).exists())
        nft = subprocess.run(["nft", "list", "table", "inet", "baitguard"], capture_output=True, text=True).stdout
        self.assertNotIn(iid, nft)


if __name__ == "__main__":
    unittest.main()
