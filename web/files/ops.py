"""Изменения файлов для сайта «Файлы проекта»: удалить (в корзину), перенести, переименовать,
новая папка, загрузка. Работает только с тем, что не скрыто .gitignore: секреты, данные
сервисов и .git недоступны. Удалённое лежит в .trash/ (в .gitignore) 30 дней.
"""
import json
import os
import shutil
import subprocess
import time
import uuid

TRASH = ".trash"
MEDIA = "Plex"   # медиадиски (/mnt/media), смонтированы внутрь проекта; у них своя корзина на тех же дисках
CHUNK = 1024 * 1024


class OpError(Exception):
    """Понятная пользователю причина отказа."""


def _clean(raw):
    parts = [p for p in str(raw).replace("\\", "/").split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        raise OpError("Путь выходит за пределы проекта")
    return "/".join(parts)


def _in_media(rel):
    return rel == MEDIA or rel.startswith(MEDIA + "/")


def _check_name(name):
    name = str(name).strip()
    if not name or name in (".", "..") or "/" in name or "\\" in name or "\0" in name:
        raise OpError("Недопустимое имя")
    if name == ".git" or name == TRASH or name.startswith(".git/"):
        raise OpError("Это имя занято служебной папкой")
    return name


class Ops:
    def __init__(self, repo):
        self.repo = repo
        self.trash = os.path.join(repo, TRASH)
        self.media_trash = os.path.join(repo, MEDIA, TRASH)

    def _trash_for(self, rel):
        """Корзина на том же диске, что и файл: фильм на 70 ГБ уходит туда мгновенно, без копирования."""
        return self.media_trash if _in_media(rel) else self.trash

    # ---------- проверки ----------
    def _git(self, *args):
        return subprocess.run(["git", "-C", self.repo, *args], capture_output=True)

    def _full(self, rel):
        return os.path.join(self.repo, rel) if rel else self.repo

    def _hidden(self, rel):
        """Скрыт ли путь .gitignore (или служебный)."""
        return bool(self.hidden_many([rel]))

    def hidden_many(self, rels):
        """Какие из путей скрыты — одним вызовом git (для списка папки по FTP)."""
        out = {r for r in rels if r.split("/", 1)[0] in (".git", TRASH)}
        rest = [r for r in rels if r not in out]
        if rest:
            # «data/» в .gitignore ловит только папки — проверяем и с косой чертой
            names = "".join(f"{p}\0" for r in rest for p in (r, r + "/"))
            res = subprocess.run(["git", "-C", self.repo, "check-ignore", "--no-index", "-z", "--stdin"],
                                 input=names.encode(), capture_output=True)
            out |= {p.rstrip("/") for p in res.stdout.decode().split("\0") if p} & set(rest)
        return out

    def _existing(self, raw):
        """Видимый существующий путь (файл или папка) внутри проекта."""
        rel = _clean(raw)
        if not rel or self._hidden(rel) or not os.path.lexists(self._full(rel)):
            raise OpError(f"Нет такого файла или папки: {raw}")
        if rel == MEDIA:
            raise OpError("Папка «Plex» — это медиадиски сервера, её саму менять нельзя")
        return rel

    def _folder(self, raw):
        rel = _clean(raw)
        if rel and (self._hidden(rel) or not os.path.isdir(self._full(rel))):
            raise OpError(f"Нет такой папки: {raw or '/'}")
        return rel

    def _target(self, folder, name):
        rel = f"{folder}/{name}" if folder else name
        if self._hidden(rel):
            raise OpError(f"«{name}» здесь скрыто .gitignore — такое имя использовать нельзя")
        return rel

    def _has_hidden_inside(self, rel):
        if not os.path.isdir(self._full(rel)):
            return False
        out = self._git("ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--directory", "--", rel).stdout
        return bool(out.strip(b"\0"))

    # ---------- корзина ----------
    def delete(self, paths):
        rels = [self._existing(p) for p in paths]
        for rel in rels:
            if self._has_hidden_inside(rel):
                raise OpError(f"В папке «{rel}» есть скрытые файлы (секреты или данные сервиса) — удалять её отсюда нельзя")
        for rel in rels:
            trash = self._trash_for(rel)
            item = f"{int(time.time() * 1000)}-{uuid.uuid4().hex[:6]}"
            dest = os.path.join(trash, item, "files", rel)
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with open(os.path.join(trash, item, "meta.json"), "w") as f:
                json.dump({"path": rel, "deleted_at": time.time()}, f, ensure_ascii=False)
            shutil.move(self._full(rel), dest)
        return rels

    def trash_list(self):
        items = []
        for trash in (self.trash, self.media_trash):
            if os.path.isdir(trash):
                items += self._trash_items(trash)
        return sorted(items, key=lambda i: -i["deleted_at"])

    def _trash_items(self, trash):
        items = []
        for item in os.listdir(trash):
            try:
                with open(os.path.join(trash, item, "meta.json")) as f:
                    meta = json.load(f)
            except (OSError, ValueError):
                continue
            src = os.path.join(trash, item, "files", meta["path"])
            size = None
            if os.path.isfile(src):
                size = os.path.getsize(src)
            items.append({"id": item, "path": meta["path"], "deleted_at": meta["deleted_at"],
                          "dir": os.path.isdir(src), "size": size})
        return items

    def _item(self, item_id):
        item = _clean(item_id)
        if not item or "/" in item:
            raise OpError("Нет такого элемента в корзине")
        for trash in (self.trash, self.media_trash):
            meta_file = os.path.join(trash, item, "meta.json")
            if os.path.isfile(meta_file):
                with open(meta_file) as f:
                    return os.path.join(trash, item), json.load(f)
        raise OpError("Нет такого элемента в корзине")

    def restore(self, item_id):
        where, meta = self._item(item_id)
        rel = meta["path"]
        if os.path.lexists(self._full(rel)):
            raise OpError(f"На месте «{rel}» уже есть файл или папка — переименуйте его сначала")
        os.makedirs(os.path.dirname(self._full(rel)) or self.repo, exist_ok=True)
        shutil.move(os.path.join(where, "files", rel), self._full(rel))
        shutil.rmtree(where)
        return rel

    def purge(self, max_age_days=30, now=None, item_id=None, media_days=None):
        """Стереть из корзины: один элемент или всё старше max_age_days (из «Plex» — старше media_days)."""
        now = now or time.time()
        if item_id:
            where, _ = self._item(item_id)
            shutil.rmtree(where)
            return 1
        gone = 0
        for it in self.trash_list():
            days = media_days if media_days is not None and _in_media(it["path"]) else max_age_days
            if now - it["deleted_at"] > days * 86400:
                shutil.rmtree(self._item(it["id"])[0])
                gone += 1
        return gone

    # ---------- перенос и имена ----------
    def move(self, paths, dest):
        folder = self._folder(dest)
        rels = [self._existing(p) for p in paths]
        plan = []
        for rel in rels:
            if folder == rel or folder.startswith(rel + "/"):
                raise OpError(f"Нельзя перенести «{rel}» в саму себя")
            if _in_media(folder) != _in_media(rel):
                # Другой диск: это копирование на десятки гигабайт, а системный диск маленький
                raise OpError("Между проектом и «Plex» переносить нельзя: скачайте и загрузите файл")
            target = self._target(folder, os.path.basename(rel))
            if target == rel:
                continue
            if os.path.lexists(self._full(target)):
                raise OpError(f"В папке «{folder or '/'}» уже есть «{os.path.basename(rel)}»")
            plan.append((rel, target))
        for rel, target in plan:
            shutil.move(self._full(rel), self._full(target))
        return [t for _, t in plan]

    def rename(self, path, new_name):
        rel = self._existing(path)
        name = _check_name(new_name)
        target = self._target(os.path.dirname(rel), name)
        if target != rel and os.path.lexists(self._full(target)):
            raise OpError(f"«{name}» уже есть в этой папке")
        os.rename(self._full(rel), self._full(target))
        return target

    def mkdir(self, folder, name):
        parent = self._folder(folder)
        target = self._target(parent, _check_name(name))
        if os.path.lexists(self._full(target)):
            raise OpError(f"«{name}» уже есть в этой папке")
        os.mkdir(self._full(target))
        return target

    # ---------- правка ----------
    def save(self, path, data, expected_mtime):
        """Записать текст в существующий файл. expected_mtime — время файла, когда его открыли:
        если с тех пор файл поменяли (Claude, git), не затираем чужие правки."""
        rel = self._existing(path)
        full = self._full(rel)
        if not os.path.isfile(full):
            raise OpError("Редактировать можно только файл")
        if expected_mtime is not None and abs(os.path.getmtime(full) - float(expected_mtime)) > 0.001:
            raise OpError("Файл изменился с момента открытия — откройте его заново, чтобы не затереть чужие правки")
        tmp = f"{full}.saving-{uuid.uuid4().hex[:6]}"
        try:
            with open(tmp, "wb") as f:
                f.write(data)
            shutil.copymode(full, tmp)          # права (в т.ч. «исполняемый») как были
            os.replace(tmp, full)
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)
        return {"path": rel, "mtime": os.path.getmtime(full)}

    def new_file(self, folder, name):
        parent = self._folder(folder)
        target = self._target(parent, _check_name(name))
        if os.path.lexists(self._full(target)):
            raise OpError(f"«{name}» уже есть в этой папке")
        open(self._full(target), "x").close()
        return target

    # ---------- загрузка ----------
    def upload(self, folder, name, stream, length):
        """Записать поток в папку. При совпадении имени — «имя (1).ext». Возвращает итоговое имя."""
        parent = self._folder(folder)
        name = _check_name(os.path.basename(str(name).replace("\\", "/")))
        self._target(parent, name)
        stem, ext = os.path.splitext(name)
        final, n = name, 1
        while os.path.lexists(self._full(f"{parent}/{final}" if parent else final)):
            final, n = f"{stem} ({n}){ext}", n + 1
        target = self._target(parent, final)
        tmp_dir = os.path.join(self._trash_for(parent), "uploads")   # тот же диск, что и папка
        os.makedirs(tmp_dir, exist_ok=True)
        tmp = os.path.join(tmp_dir, uuid.uuid4().hex)
        left = length
        try:
            with open(tmp, "wb") as f:
                while left > 0:
                    chunk = stream.read(min(CHUNK, left))
                    if not chunk:
                        raise OpError("Загрузка прервалась")
                    f.write(chunk)
                    left -= len(chunk)
            os.replace(tmp, self._full(target))
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)
        return final
