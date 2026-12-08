"""Тесты на находки финального ревью. Часть — только от root."""
import json, os, pwd, shutil, subprocess, sys, tempfile, threading, time, unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
import baitguard as bg  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_allow import fake_proc  # noqa: E402

ROOT = os.geteuid() == 0
SPARROW = pwd.getpwnam("sparrow")


def wait(cond, t=5):
    end = time.time() + t
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


class NonRootFixes(unittest.TestCase):
    def setUp(self):
        bg.STATE_DIR = Path(tempfile.mkdtemp())
        bg.NOTIFY = lambda m: None

    # C1c: внешние команды не могут повесить сторожа
    def test_run_times_out_instead_of_hanging(self):
        t = time.time()
        r = bg._run("sleep", "30", timeout=0.5)
        self.assertLess(time.time() - t, 5)
        self.assertNotEqual(r.returncode, 0)

    # I1: корень атаки не поднимается в Claude, tmux, sshd и в разрешённые процессы
    def test_attack_root_stops_at_claude(self):
        root = tempfile.mkdtemp()
        claude = "/home/sparrow/.local/share/claude/versions/2.1.335"
        fake_proc(root, 1, 0, "/usr/lib/systemd/systemd", "/init.scope")
        fake_proc(root, 50, 1, claude, "/a.scope", comm="claude")
        fake_proc(root, 60, 50, "/home/sparrow/.nvm/node", "/a.scope", cmdline=("node", "/home/x/mcp.js"))
        ident = lambda pid: bg.identify(pid, proc_root=root, docker_names=lambda c: None)  # noqa: E731
        rules = [{"exe": "/home/sparrow/.local/share/claude/versions/*"}]
        r = bg.attack_root(ident(60), rules, ident=ident)
        self.assertEqual(r.pid, 60)

    def test_attack_root_stops_at_unreadable_exe(self):
        root = tempfile.mkdtemp()
        fake_proc(root, 2, 0, "", "/")
        fake_proc(root, 70, 2, "/tmp/evil", "/a.scope")
        ident = lambda pid: bg.identify(pid, proc_root=root, docker_names=lambda c: None)  # noqa: E731
        self.assertEqual(bg.attack_root(ident(70), [], ident=ident).pid, 70)

    # I2: интерпретатор вне системных папок не трогаем; у контейнера файлы не трогаем
    def test_interpreter_exe_never_removed(self):
        d = Path(tempfile.mkdtemp())
        node, js = d / "node", d / "stealer.js"
        node.write_text("bin"); js.write_text("evil")
        inc = {"id": "i2", "proc": {"exe": str(node), "container": None}, "script": str(js), "files": [], "root": {}}
        bg._remove_files(inc, keep=True)
        self.assertTrue(node.exists())
        self.assertFalse(js.exists())

    def test_container_files_never_touched(self):
        d = Path(tempfile.mkdtemp())
        f = d / "evil"
        f.write_text("x")
        inc = {"id": "i3", "proc": {"exe": str(f), "container": "web"}, "script": None, "files": [], "root": {}}
        bg._remove_files(inc, keep=False)
        self.assertTrue(f.exists())

    def test_symlinked_script_quarantines_target_not_link_target_outside(self):
        d = Path(tempfile.mkdtemp())
        victim = d / "victim.txt"
        victim.write_text("keep me")
        link = d / "evil.sh"
        link.symlink_to(victim)
        inc = {"id": "i4", "proc": {"exe": "/usr/bin/bash", "container": None}, "script": str(link), "files": [], "root": {}}
        bg._remove_files(inc, keep=True)
        self.assertEqual(victim.read_text(), "keep me")
        self.assertEqual(os.stat(victim).st_mode & 0o777 != 0, True)

    # I3: юниты не выключаем
    def test_kill_never_disables_units(self):
        calls = []
        orig = bg._run
        bg._run = lambda *c, **k: calls.append(c) or subprocess.CompletedProcess(c, 0, "", "")
        try:
            bg._kill({"id": "nope", "proc": {"unit": "ssh.service", "uid": 0, "container": None}})
        finally:
            bg._run = orig
        self.assertFalse(any("systemctl" in c for c in calls), calls)

    # I4: битый инцидент не роняет список и сводку
    def test_corrupt_incident_skipped(self):
        d = bg.STATE_DIR / "incidents" / "bad"
        d.mkdir(parents=True)
        (d / "incident.json").write_text('{"id": "bad", "sta')
        self.assertEqual(bg.list_incidents(), [])
        bg.write_status(Path(tempfile.mkdtemp(), "s.json"))


@unittest.skipUnless(ROOT, "нужен root")
class RootFixes(unittest.TestCase):
    def setUp(self):
        bg.STATE_DIR = Path(tempfile.mkdtemp())
        bg.NOTIFY = lambda m: None
        self.home = tempfile.mkdtemp(dir="/tmp")
        os.chown(self.home, SPARROW.pw_uid, SPARROW.pw_gid)
        self.procs = []

    def tearDown(self):
        for p in self.procs:
            p.kill()
        for i in bg.list_incidents():
            if i["status"] in ("frozen", "containing"):
                bg.quarantine(i["id"])

    # C2: plant от root не идёт по ссылкам и не меняет чужие файлы
    def test_plant_does_not_follow_planted_tmp_symlink(self):
        victim = Path(tempfile.mkdtemp(), "shadow")
        victim.write_text("root:secret\n")
        os.chmod(victim, 0o640)
        aws = Path(self.home, ".aws")
        aws.mkdir()
        os.chown(aws, SPARROW.pw_uid, SPARROW.pw_gid)
        (aws / "credentials.bg-tmp").symlink_to(victim)
        bg.plant_as_owner([bg.Bait("~/.aws/credentials", "aws")], self.home)
        self.assertEqual(victim.read_text(), "root:secret\n")
        self.assertEqual(victim.stat().st_uid, 0)
        self.assertTrue(Path(aws, "credentials").is_file())
        self.assertEqual(Path(aws, "credentials").stat().st_uid, SPARROW.pw_uid)

    def test_plant_does_not_chown_symlinked_parent(self):
        target = Path(tempfile.mkdtemp())          # «/etc» — принадлежит root
        Path(self.home, ".aws").symlink_to(target)
        bg.plant_as_owner([bg.Bait("~/.aws/credentials", "aws")], self.home)
        self.assertEqual(target.stat().st_uid, 0)
        self.assertFalse(Path(target, "credentials").exists())

    # C1a: скрипт — ссылка на приманку: сторож не зависает
    def test_symlink_to_bait_as_script_does_not_deadlock(self):
        baits = [bg.Bait("~/wallets/seed-phrase.txt", "wallet_seed")]
        w = bg.Watcher(baits, self.home, [], "enforce", on_catch=lambda p, b, m: bg.contain(p, b))
        threading.Thread(target=w.run, daemon=True).start()
        link = Path(tempfile.mkdtemp(), "x.sh")
        link.symlink_to(bg.resolve(baits[0], self.home))
        p = subprocess.Popen(["bash", str(link)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.procs.append(p)
        try:
            self.assertTrue(wait(lambda: len(bg.list_incidents()) == 1), "сторож завис")
        finally:
            w.stop()

    # C1b: замена папки приманки файлом не убивает сторожа
    def test_watcher_survives_bait_dir_replaced_by_file(self):
        baits = [bg.Bait("~/wallets/seed-phrase.txt", "wallet_seed")]
        caught = []
        w = bg.Watcher(baits, self.home, [], "enforce", on_catch=lambda p, b, m: caught.append(p))
        t = threading.Thread(target=w.run, daemon=True)
        t.start()
        wallets = Path(self.home, "wallets")
        shutil.rmtree(wallets)
        wallets.write_text("not a dir")
        time.sleep(1)
        self.assertTrue(t.is_alive())
        w.stop()

    # I4: сбой посреди изоляции оставляет запись, по которой можно отпустить
    def test_contain_failure_leaves_releasable_record(self):
        p = subprocess.Popen(["sleep", "300"])
        self.procs.append(p)
        orig = bg._nft_block
        bg._nft_block = lambda iid: (_ for _ in ()).throw(RuntimeError("nft сломан"))
        try:
            with self.assertRaises(RuntimeError):
                bg.contain(bg.identify(p.pid), bg.Bait("~/.aws/credentials", "aws"))
        finally:
            bg._nft_block = orig
        incs = bg.list_incidents()
        self.assertEqual(len(incs), 1)
        bg.release(incs[0]["id"])
        self.assertFalse(Path(bg.CG_ROOT, incs[0]["id"]).exists())


if __name__ == "__main__":
    unittest.main()
