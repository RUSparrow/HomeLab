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

    def test_catch_with_bait_in_cmdline_does_not_deadlock(self):
        home = tempfile.mkdtemp(); os.chown(home, 1000, 1000)
        baits = [bg.Bait("~/wallets/seed-phrase.txt", "wallet_seed")]
        w = bg.Watcher(baits, home, [], "enforce", on_catch=lambda p, b, m: bg.contain(p, b))
        threading.Thread(target=w.run, daemon=True).start()
        bait = bg.resolve(baits[0], home)
        tool = Path(home, "evilcat")
        tool.write_bytes(Path("/usr/bin/cat").read_bytes())
        tool.chmod(0o755)
        p = subprocess.Popen([str(tool), bait], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.procs.append(p)
        try:
            self.assertTrue(wait(lambda: len(bg.list_incidents()) == 1, 5), "contain завис")
        finally:
            w.stop()
        inc = bg.list_incidents()[0]
        self.assertIsNone(inc["script"])            # приманка — не «скрипт» программы
        bg.quarantine(inc["id"])
        self.assertTrue(wait(lambda: p.poll() is not None))
        self.assertEqual(p.stdout.read(), b"")

    def test_parent_script_frozen_and_quarantined(self):
        sh = Path(self.tmp, "loop.sh")
        sh.write_text("#!/bin/bash\nwhile true; do sleep 1000; done\n")
        sh.chmod(0o755)
        parent = subprocess.Popen([str(sh)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.procs.append(parent)
        self.assertTrue(wait(lambda: subprocess.run(["pgrep", "-P", str(parent.pid)], capture_output=True).returncode == 0))
        child = int(subprocess.run(["pgrep", "-P", str(parent.pid)], capture_output=True, text=True).stdout.split()[0])
        iid = bg.contain(bg.identify(child), self.bait)
        procs = (Path(bg.CG_ROOT, iid) / "cgroup.procs").read_text().split()
        self.assertIn(str(parent.pid), procs)                      # корень атаки тоже заморожен
        self.assertEqual(bg.load_incident(iid)["root"]["script"], str(sh))
        bg.quarantine(iid)
        self.assertTrue(wait(lambda: parent.poll() is not None))
        self.assertFalse(sh.exists())                               # сам скрипт — в карантине


if __name__ == "__main__":
    unittest.main()
