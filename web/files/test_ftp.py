"""Тест FTP сайта «Файлы»: нужен pyftpdlib (есть в контейнере). python3 -m unittest web/files/test_ftp.py"""
import ftplib
import io
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("FTP_HOST", "127.0.0.1")
try:
    import ftp
except ImportError:
    ftp = None
from ops import Ops  # noqa: E402


@unittest.skipIf(ftp is None, "нет pyftpdlib")
class FtpTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        r = self.repo = self.tmp.name
        subprocess.run(["git", "init", "-q", r], check=True)
        for path, body in {".gitignore": ".env\ndata/\n", "README.md": "hi", ".env": "S=1", "data/x": "x", "web/a.py": "a"}.items():
            os.makedirs(os.path.join(r, os.path.dirname(path)), exist_ok=True)
            with open(os.path.join(r, path), "w") as f:
                f.write(body)
        self.info = ftp.start(Ops(r))
        self.c = ftplib.FTP()
        self.c.connect("127.0.0.1", ftp.INNER_PORT)
        self.c.login(ftp.USER, self.info["password"])

    def tearDown(self):
        self.c.close()
        ftp.stop()
        self.tmp.cleanup()

    def test_hidden_not_listed_or_reachable(self):
        self.assertEqual(sorted(self.c.nlst()), [".gitignore", "README.md", "web"])
        for bad in (".env", "data/x", ".git/config"):
            with self.assertRaises(ftplib.error_perm):
                self.c.retrbinary(f"RETR {bad}", lambda b: None)
        with self.assertRaises(ftplib.error_perm):
            self.c.storbinary("STOR web/.env", io.BytesIO(b"x"))

    def test_delete_goes_to_trash(self):
        self.c.storbinary("STOR web/new.txt", io.BytesIO(b"hello"))
        self.c.delete("web/new.txt")
        self.assertEqual([t["path"] for t in Ops(self.repo).trash_list()], ["web/new.txt"])

    def test_off_and_new_password(self):
        self.assertIsNone(ftp.stop()["password"])
        self.assertNotEqual(ftp.start(Ops(self.repo))["password"], self.info["password"])


if __name__ == "__main__":
    unittest.main()
