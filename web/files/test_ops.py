"""Тесты операций с файлами: python3 -m unittest web/files/test_ops.py"""
import io
import os
import subprocess
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ops  # noqa: E402
import server  # noqa: E402


def git(repo, *args):
    subprocess.run(["git", "-C", repo, *args], check=True, capture_output=True)


def write(repo, path, body="x"):
    full = os.path.join(repo, path)
    os.makedirs(os.path.dirname(full) or repo, exist_ok=True)
    with open(full, "w") as f:
        f.write(body)


class OpsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        r = self.r = self.tmp.name
        git(r, "init", "-q")
        git(r, "config", "user.email", "t@t")
        git(r, "config", "user.name", "t")
        write(r, ".gitignore", ".env\ndata/\n.trash/\n")
        write(r, "a.txt", "aaa")
        write(r, "docs/b.md", "bbb")
        write(r, "svc/app.py", "print()")
        write(r, "svc/.env", "SECRET=1")        # скрытый файл внутри видимой папки
        write(r, "svc/data/db", "x")
        git(r, "add", ".gitignore", "a.txt", "docs", "svc/app.py")
        git(r, "commit", "-qm", "init")
        self.ops = ops.Ops(r)

    def tearDown(self):
        self.tmp.cleanup()

    def exists(self, p):
        return os.path.exists(os.path.join(self.r, p))

    # --- удаление и корзина ---
    def test_delete_to_trash_and_restore(self):
        self.ops.delete(["a.txt"])
        self.assertFalse(self.exists("a.txt"))
        items = self.ops.trash_list()
        self.assertEqual([i["path"] for i in items], ["a.txt"])
        self.ops.restore(items[0]["id"])
        self.assertTrue(self.exists("a.txt"))
        self.assertEqual(self.ops.trash_list(), [])

    def test_media_trash_on_media_disk(self):
        write(self.r, "Медиа/film.mkv", "f")
        self.ops.delete(["Медиа/film.mkv"])
        self.assertTrue(os.listdir(os.path.join(self.r, "Медиа", ".trash")))   # корзина на медиадиске
        self.assertFalse(os.path.isdir(os.path.join(self.r, ".trash")))
        item = self.ops.trash_list()[0]
        self.assertEqual(item["path"], "Медиа/film.mkv")
        self.ops.restore(item["id"])
        self.assertTrue(self.exists("Медиа/film.mkv"))
        self.ops.delete(["Медиа/film.mkv"])
        self.assertEqual(self.ops.purge(max_age_days=0, now=time.time() + 1), 1)
        self.assertEqual(self.ops.trash_list(), [])

    def test_media_trash_kept_one_day(self):
        write(self.r, "Медиа/film.mkv", "f")
        self.ops.delete(["Медиа/film.mkv", "a.txt"])
        two_days = time.time() + 2 * 86400
        self.assertEqual(self.ops.purge(30, now=two_days, media_days=1), 1)   # фильм стёрт, a.txt ещё лежит
        self.assertEqual([i["path"] for i in self.ops.trash_list()], ["a.txt"])

    def test_media_root_and_crossing_refused(self):
        write(self.r, "Медиа/film.mkv", "f")
        for call in (lambda: self.ops.delete(["Медиа"]), lambda: self.ops.rename("Медиа", "x"),
                     lambda: self.ops.move(["Медиа"], "docs")):
            with self.assertRaisesRegex(ops.OpError, "Медиа"):
                call()
        with self.assertRaisesRegex(ops.OpError, "переносить нельзя"):
            self.ops.move(["Медиа/film.mkv"], "docs")
        with self.assertRaisesRegex(ops.OpError, "переносить нельзя"):
            self.ops.move(["a.txt"], "Медиа")
        os.mkdir(os.path.join(self.r, "Медиа", "Serials"))
        self.assertEqual(self.ops.move(["Медиа/film.mkv"], "Медиа/Serials"), ["Медиа/Serials/film.mkv"])

    def test_media_upload_temp_on_media_disk(self):
        os.mkdir(os.path.join(self.r, "Медиа"))
        self.ops.upload("Медиа", "new.mkv", io.BytesIO(b"abc"), 3)
        self.assertTrue(self.exists("Медиа/new.mkv"))
        self.assertTrue(os.path.isdir(os.path.join(self.r, "Медиа", ".trash", "uploads")))

    def test_delete_folder_with_hidden_files_refused(self):
        with self.assertRaisesRegex(ops.OpError, "скрыт"):
            self.ops.delete(["svc"])
        self.assertTrue(self.exists("svc/.env"))

    def test_delete_plain_folder(self):
        self.ops.delete(["docs"])
        self.assertFalse(self.exists("docs"))

    def test_hidden_path_not_allowed(self):
        for bad in ([".env"], ["svc/.env"], ["svc/data"], [".git"], ["../x"], ["nope.txt"]):
            with self.assertRaises(ops.OpError, msg=bad):
                self.ops.delete(bad)

    def test_restore_conflict(self):
        self.ops.delete(["a.txt"])
        write(self.r, "a.txt", "new")
        with self.assertRaisesRegex(ops.OpError, "уже есть"):
            self.ops.restore(self.ops.trash_list()[0]["id"])

    def test_purge_old(self):
        self.ops.delete(["a.txt"])
        self.ops.purge(max_age_days=30, now=time.time() + 31 * 86400)
        self.assertEqual(self.ops.trash_list(), [])

    # --- перенос, переименование, папки ---
    def test_move(self):
        self.ops.move(["a.txt", "docs/b.md"], "svc")
        self.assertTrue(self.exists("svc/a.txt"))
        self.assertTrue(self.exists("svc/b.md"))
        self.ops.move(["svc/a.txt"], "")
        self.assertTrue(self.exists("a.txt"))

    def test_move_errors(self):
        with self.assertRaises(ops.OpError):
            self.ops.move(["a.txt"], "missing")
        with self.assertRaises(ops.OpError):
            self.ops.move(["docs"], "docs")           # в саму себя
        write(self.r, "docs/a.txt", "dup")
        with self.assertRaisesRegex(ops.OpError, "уже есть"):
            self.ops.move(["a.txt"], "docs")

    def test_rename(self):
        self.ops.rename("a.txt", "c.txt")
        self.assertTrue(self.exists("c.txt"))
        for bad in ("x/y", "..", "", ".git", ".env"):
            with self.assertRaises(ops.OpError, msg=bad):
                self.ops.rename("c.txt", bad)

    def test_mkdir(self):
        self.ops.mkdir("docs", "new")
        self.assertTrue(os.path.isdir(os.path.join(self.r, "docs/new")))
        with self.assertRaisesRegex(ops.OpError, "уже есть"):
            self.ops.mkdir("docs", "new")
        with self.assertRaises(ops.OpError):
            self.ops.mkdir("", "data")                # скрыто .gitignore

    # --- загрузка ---
    def test_upload_and_conflict_name(self):
        name = self.ops.upload("docs", "b.md", io.BytesIO(b"hello"), 5)
        self.assertEqual(name, "b (1).md")
        with open(os.path.join(self.r, "docs/b (1).md"), "rb") as f:
            self.assertEqual(f.read(), b"hello")
        self.assertEqual(self.ops.upload("", "photo.jpg", io.BytesIO(b"12"), 2), "photo.jpg")

    def test_upload_hidden_name_refused(self):
        with self.assertRaises(ops.OpError):
            self.ops.upload("", ".env", io.BytesIO(b"x"), 1)
        self.assertFalse(os.path.exists(os.path.join(self.r, ".env")))

    def test_upload_short_body_leaves_nothing(self):
        with self.assertRaises(ops.OpError):
            self.ops.upload("", "big.bin", io.BytesIO(b"12"), 10)
        self.assertFalse(self.exists("big.bin"))


class EditTest(OpsTest):
    def test_save_text(self):
        mtime = os.path.getmtime(os.path.join(self.r, "a.txt"))
        self.ops.save("a.txt", "новый текст\n".encode(), mtime)
        with open(os.path.join(self.r, "a.txt"), encoding="utf-8") as f:
            self.assertEqual(f.read(), "новый текст\n")

    def test_save_keeps_exec_bit(self):
        full = os.path.join(self.r, "svc/app.py")
        os.chmod(full, 0o755)
        self.ops.save("svc/app.py", b"print(1)\n", os.path.getmtime(full))
        self.assertEqual(os.stat(full).st_mode & 0o777, 0o755)

    def test_save_conflict(self):
        full = os.path.join(self.r, "a.txt")
        old = os.path.getmtime(full)
        os.utime(full, (old + 5, old + 5))           # кто-то поменял файл после открытия
        with self.assertRaisesRegex(ops.OpError, "изменился"):
            self.ops.save("a.txt", b"x", old)

    def test_save_hidden_or_folder_refused(self):
        for path in ("svc/.env", "docs", "nope.txt"):
            with self.assertRaises(ops.OpError, msg=path):
                self.ops.save(path, b"x", None)

    def test_new_file(self):
        self.assertEqual(self.ops.new_file("docs", "note.md"), "docs/note.md")
        self.assertEqual(os.path.getsize(os.path.join(self.r, "docs/note.md")), 0)
        with self.assertRaisesRegex(ops.OpError, "уже есть"):
            self.ops.new_file("docs", "note.md")
        with self.assertRaises(ops.OpError):
            self.ops.new_file("", ".env")


class ListingTest(unittest.TestCase):
    def test_folder_mtime_and_size(self):
        with tempfile.TemporaryDirectory() as r:
            git(r, "init", "-q")
            write(r, "d/x.txt", "12345")
            write(r, "d/y.txt", "123")
            os.utime(os.path.join(r, "d/x.txt"), (1000, 1000))
            os.utime(os.path.join(r, "d/y.txt"), (2000, 2000))
            d = server.Snapshot(r).listing("")[0]
            self.assertEqual((d["name"], d["kind"], d["size"], d["mtime"]), ("d", "dir", 8, 2000))


if __name__ == "__main__":
    unittest.main()
