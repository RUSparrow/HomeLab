import os, sys, tempfile, tomllib, unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
import baitguard as bg  # noqa: E402

CID = "bff8223d3d8f2631c6d2862964bfcef0b6aa56c9819b42fbb123c3838d909184"


def fake_proc(root, pid, ppid, exe, cgroup, comm="x", uid=1000, cmdline=("x",)):
    d = Path(root, str(pid))
    d.mkdir(parents=True)
    if exe:
        os.symlink(exe, d / "exe")
    (d / "cgroup").write_text(f"0::{cgroup}\n")
    (d / "stat").write_text(f"{pid} ({comm}) S {ppid} 1 1 0 -1\n")
    (d / "status").write_text(f"Name:\t{comm}\nUid:\t{uid}\t{uid}\t{uid}\t{uid}\n")
    (d / "cmdline").write_bytes(b"\0".join(c.encode() for c in cmdline) + b"\0")


class AllowTest(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        with open(HERE / "allow.toml", "rb") as f:
            self.rules = tomllib.load(f)["allow"]
        names = {CID: "clamav"}
        self.ident = lambda pid: bg.identify(pid, proc_root=self.root, docker_names=names.get)
        claude = "/home/sparrow/.local/share/claude/versions/2.1.335"
        fake_proc(self.root, 1, 0, "/usr/lib/systemd/systemd", "/init.scope")
        fake_proc(self.root, 50, 1, claude, "/user.slice/app.slice/tmux-spawn-1.scope", comm="claude")
        fake_proc(self.root, 51, 50, "/usr/bin/bash", "/user.slice/app.slice/tmux-spawn-1.scope", comm="bash")

    def test_unit_recognised(self):
        fake_proc(self.root, 10, 1, "/usr/bin/python3", "/user.slice/user@1000.service/app.slice/foo.service")
        self.assertEqual(self.ident(10).unit, "foo.service")

    def test_container_recognised_and_allowed(self):
        fake_proc(self.root, 20, 1, "/usr/sbin/clamd", f"/system.slice/docker-{CID}.scope")
        p = self.ident(20)
        self.assertEqual(p.container, "clamav")
        self.assertTrue(bg.is_allowed(p, self.rules))

    def test_same_exe_outside_container_not_allowed(self):
        fake_proc(self.root, 21, 1, "/usr/sbin/clamd", "/user.slice/app.slice/tmux-spawn-9.scope")
        self.assertFalse(bg.is_allowed(self.ident(21), self.rules))

    def test_grep_run_by_claude_allowed(self):
        fake_proc(self.root, 52, 51, "/usr/bin/grep", "/user.slice/app.slice/tmux-spawn-1.scope")
        self.assertTrue(bg.is_allowed(self.ident(52), self.rules))

    def test_python_run_by_claude_not_allowed(self):
        fake_proc(self.root, 53, 51, "/usr/bin/python3", "/user.slice/app.slice/tmux-spawn-1.scope")
        self.assertFalse(bg.is_allowed(self.ident(53), self.rules))

    def test_cat_from_download_script_not_allowed(self):
        fake_proc(self.root, 60, 1, "/usr/bin/bash", "/user.slice/session-3.scope", cmdline=("bash", "/home/sparrow/Downloads/x.sh"))
        fake_proc(self.root, 61, 60, "/usr/bin/cat", "/user.slice/session-3.scope")
        p = self.ident(61)
        self.assertEqual([pid for pid, _ in p.parents][:2], [60, 1])
        self.assertFalse(bg.is_allowed(p, self.rules))

    def test_vanished_process_gives_none(self):
        self.assertIsNone(self.ident(999))


if __name__ == "__main__":
    unittest.main()
