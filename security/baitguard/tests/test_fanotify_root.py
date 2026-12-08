"""Нужен root: sudo python3 -m unittest discover -s tests"""
import os, shutil, subprocess, sys, tempfile, threading, time, unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
import baitguard as bg  # noqa: E402


@unittest.skipUnless(os.geteuid() == 0, "нужен root")
class WatcherTest(unittest.TestCase):
    def start(self, mode, rules=()):
        self.home = tempfile.mkdtemp(); os.chown(self.home, 1000, 1000)
        self.baits = [bg.Bait("~/.aws/credentials", "aws")]
        bg.plant_as_owner(self.baits, self.home)
        self.bait = bg.resolve(self.baits[0], self.home)
        self.caught, self.tampered = [], []
        self.w = bg.Watcher(self.baits, self.home, list(rules), mode,
                            on_catch=lambda p, b, m: self.caught.append((p, b, m)),
                            on_tamper=lambda p, b, pid: self.tampered.append((p, b, pid)))
        threading.Thread(target=self.w.run, daemon=True).start()
        time.sleep(0.3)
        self.tool = Path(self.home, "evilcat")      # «чужая» программа: копия cat вне системных папок
        shutil.copy("/usr/bin/cat", self.tool)

    def tearDown(self):
        self.w.stop()

    def test_enforce_denies_and_reports(self):
        self.start("enforce")
        r = subprocess.run([str(self.tool), self.bait], capture_output=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(r.stdout, b"")
        self.assertEqual(len(self.caught), 1)
        proc, bait, mode = self.caught[0]
        self.assertEqual(proc.exe, str(self.tool))
        self.assertEqual(bait.kind, "aws")
        self.assertEqual(mode, "enforce")

    def test_learn_allows_and_reports(self):
        self.start("learn")
        r = subprocess.run([str(self.tool), self.bait], capture_output=True)
        self.assertEqual(r.returncode, 0)
        self.assertIn(b"AKIA", r.stdout)
        self.assertEqual(self.caught[0][2], "learn")

    def test_allowlisted_program_passes_silently(self):
        self.start("enforce")
        rules = [{"exe": str(self.tool)}]
        self.w.rules = rules
        r = subprocess.run([str(self.tool), self.bait], capture_output=True)
        self.assertEqual(r.returncode, 0)
        self.assertEqual(self.caught, [])

    def test_own_process_not_caught(self):
        self.start("enforce")
        self.assertIn(b"AKIA", Path(self.bait).read_bytes())
        self.assertEqual(self.caught, [])

    def wait_restored(self):
        for _ in range(30):
            if os.path.exists(self.bait) and self.tampered:
                return
            time.sleep(0.1)

    def test_deleted_bait_restored_and_still_guarded(self):
        self.start("enforce")
        subprocess.run(["rm", "-f", self.bait], check=True)
        self.wait_restored()
        self.assertTrue(os.path.exists(self.bait))
        self.assertGreater(self.tampered[0][2], 0)          # pid известен, даже если процесс уже завершился
        r = subprocess.run([str(self.tool), self.bait], capture_output=True)
        self.assertNotEqual(r.returncode, 0)

    def test_live_deleter_identified(self):
        self.start("enforce")
        p = subprocess.Popen([sys.executable, "-c", f"import os,time; os.remove({self.bait!r}); time.sleep(3)"])
        self.wait_restored()
        p.kill()
        self.assertEqual(self.tampered[0][0].pid, p.pid)

if __name__ == "__main__":
    unittest.main()
