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


class ApiGuardTest(unittest.TestCase):
    """Изменения принимаются только со страниц самого сайта."""

    def setUp(self):
        import threading
        from http.server import ThreadingHTTPServer
        self.tmp = tempfile.TemporaryDirectory()
        r = self.tmp.name
        git(r, "init", "-q")
        with open(os.path.join(r, ".gitignore"), "w") as f:
            f.write(".trash/\n")
        with open(os.path.join(r, "a.txt"), "w") as f:
            f.write("a")
        self.old = (server.REPO, server.OPS)
        server.REPO, server.OPS = r, server.Ops(r)
        server._forget_snapshot()
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.httpd.server_port}"
        self.repo = r

    def tearDown(self):
        self.httpd.shutdown()
        server.REPO, server.OPS = self.old
        server._forget_snapshot()
        self.tmp.cleanup()

    def post(self, body, headers):
        import json
        import urllib.error
        import urllib.request
        req = urllib.request.Request(self.base + "/api/delete", data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json", **headers})
        try:
            with urllib.request.urlopen(req) as resp:
                return resp.status
        except urllib.error.HTTPError as exc:
            return exc.code

    def test_without_header_refused(self):
        self.assertEqual(self.post({"paths": ["a.txt"]}, {}), 403)
        self.assertTrue(os.path.exists(os.path.join(self.repo, "a.txt")))

    def test_foreign_origin_refused(self):
        code = self.post({"paths": ["a.txt"]}, {"X-Files-Action": "1", "Origin": "https://evil.example"})
        self.assertEqual(code, 403)
        self.assertTrue(os.path.exists(os.path.join(self.repo, "a.txt")))

    def test_same_site_allowed(self):
        code = self.post({"paths": ["a.txt"]}, {"X-Files-Action": "1", "Origin": "https://127.0.0.1:8088"})
        self.assertEqual(code, 200)
        self.assertFalse(os.path.exists(os.path.join(self.repo, "a.txt")))


class LanguageTest(unittest.TestCase):
    def test_language_by_name(self):
        cases = {
            "art/make_pixel_art.py": "python", "web/graph/js/app.js": "javascript", "x/run.mjs": "javascript",
            "ansible/test/run-test.sh": "bash", "ansible/group_vars/all.yml": "yaml", "a/b.json": "json",
            "README.md": "markdown", "web/files/static/style.css": "css", "web/graph/index.html": "xml",
            "web/files/Dockerfile": "dockerfile", "web/gateway/nginx.conf": "nginx", "web/gateway/tls.conf": "nginx",
            "tools/claude-rc/claude-rc.service": "ini", "x/y.timer": "ini", "pyproject.toml": "ini",
            "web/pricefinder/schema.sql": "sql", "vpn/duckdns/.env.example": "ini", "LICENSE": "",
        }
        for path, lang in cases.items():
            self.assertEqual(server.language_for(path), lang, path)


class CompleteTest(unittest.TestCase):
    """Подсказка кода: в Ollama уходит хвост до курсора и кусок после, ответ возвращается как есть."""

    def setUp(self):
        import json
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        seen = self.seen = []

        class Fake(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                seen.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                body = json.dumps({"response": "return 42"}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.old = server.OLLAMA_URL
        server.OLLAMA_URL = f"http://127.0.0.1:{self.httpd.server_port}"

    def tearDown(self):
        self.httpd.shutdown()
        server.OLLAMA_URL = self.old

    def test_complete(self):
        text = server.complete("x" * 5000 + "def f():\n    ", "\nprint(f())" + "y" * 5000)
        self.assertEqual(text, "return 42")
        sent = self.seen[0]
        self.assertTrue(sent["prompt"].endswith("def f():\n    "))
        self.assertLessEqual(len(sent["prompt"]), server.AI_PREFIX)
        self.assertTrue(sent["suffix"].startswith("\nprint(f())"))
        self.assertLessEqual(len(sent["suffix"]), server.AI_SUFFIX)
        self.assertFalse(sent["stream"])

    def test_busy_returns_empty(self):
        with server._ai_lock:
            self.assertEqual(server.complete("a", "b"), "")
