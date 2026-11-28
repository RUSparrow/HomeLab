"""Тесты сайта «Файлы проекта»: python3 -m unittest web/files/test_server.py"""
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import server  # noqa: E402


def git(repo, *args):
    subprocess.run(["git", "-C", repo, *args], check=True, capture_output=True)


class RepoTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        r = self.repo = self.tmp.name
        git(r, "init", "-q")
        git(r, "config", "user.email", "t@t")
        git(r, "config", "user.name", "t")
        files = {
            ".gitignore": ".env\ndata/\n",
            "README.md": "# hi\n",
            "web/app.py": "print('x')\n",
            "web/old.txt": "old\n",
            ".env": "SECRET=1\n",
            "data/db.sqlite": "x",
        }
        for path, body in files.items():
            os.makedirs(os.path.join(r, os.path.dirname(path)), exist_ok=True)
            with open(os.path.join(r, path), "w") as f:
                f.write(body)
        git(r, "add", ".gitignore", "README.md", "web")
        git(r, "commit", "-qm", "init")
        with open(os.path.join(r, "web/app.py"), "a") as f:
            f.write("# changed\n")
        with open(os.path.join(r, "new.md"), "w") as f:
            f.write("new\n")
        os.remove(os.path.join(r, "web/old.txt"))
        self.snap = server.Snapshot(r)

    def tearDown(self):
        self.tmp.cleanup()

    def test_secrets_and_ignored_hidden(self):
        self.assertFalse(self.snap.visible(".env"))
        self.assertFalse(self.snap.visible("data/db.sqlite"))
        self.assertFalse(self.snap.visible(".git/config"))
        self.assertTrue(self.snap.visible("README.md"))
        self.assertTrue(self.snap.visible("new.md"))

    def test_traversal_rejected(self):
        self.assertIsNone(server.clean_path("../etc/passwd"))
        self.assertIsNone(server.clean_path("web/../../x"))
        self.assertEqual(server.clean_path("/web//app.py"), "web/app.py")
        self.assertEqual(server.clean_path(""), "")

    def test_listing_root(self):
        names = [(e["name"], e["kind"]) for e in self.snap.listing("")]
        self.assertEqual(names[0], ("web", "dir"))          # папки первыми
        self.assertIn(("README.md", "file"), names)
        self.assertNotIn(".env", [n for n, _ in names])
        self.assertNotIn("data", [n for n, _ in names])

    def test_git_marks(self):
        marks = {e["name"]: e["mark"] for e in self.snap.listing("web")}
        self.assertEqual(marks["app.py"], "изменён")
        self.assertEqual(marks["old.txt"], "удалён")
        root = {e["name"]: e["mark"] for e in self.snap.listing("")}
        self.assertEqual(root["new.md"], "новый")
        self.assertEqual(root["README.md"], "")

    def test_is_dir(self):
        self.assertTrue(self.snap.is_dir("web"))
        self.assertFalse(self.snap.is_dir("data"))


if __name__ == "__main__":
    unittest.main()
