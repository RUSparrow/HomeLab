"""Общее для API и воркера: пути, база заданий (SQLite в общей папке data/), отчёты."""
import json
import os
import sqlite3
import time
from pathlib import Path

DATA = Path(os.environ.get("FILECHECK_DATA", "/data"))
QUARANTINE = DATA / "quarantine"   # загруженные файлы: <job>.bin, права 0600, никогда не запускаются
WORK = DATA / "work"               # распаковка, удаляется после проверки
REPORTS = DATA / "reports"         # <job>.json
RULES = DATA / "rules"             # YARA Forge (core, extended), обновляет API раз в сутки
DB = DATA / "filecheck.db"

LEVELS = ("fast", "deep", "sandbox")
for d in (QUARANTINE, WORK, REPORTS, RULES):
    d.mkdir(parents=True, exist_ok=True)


def db() -> sqlite3.Connection:
    con = sqlite3.connect(DB, timeout=30, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("""CREATE TABLE IF NOT EXISTS jobs (
        id TEXT PRIMARY KEY, sha256 TEXT, name TEXT, size INTEGER, level TEXT,
        password TEXT, status TEXT, stage TEXT, score INTEGER, verdict TEXT, error TEXT,
        created REAL, finished REAL)""")
    con.execute("CREATE INDEX IF NOT EXISTS jobs_status ON jobs(status)")
    cols = {r[1] for r in con.execute("PRAGMA table_info(jobs)")}
    for col, kind in (("progress", "TEXT"), ("started", "REAL")):
        if col not in cols:
            con.execute(f"ALTER TABLE jobs ADD COLUMN {col} {kind}")
    return con


def set_job(con, job_id: str, **fields) -> None:
    keys = ", ".join(f"{k} = ?" for k in fields)
    con.execute(f"UPDATE jobs SET {keys} WHERE id = ?", (*fields.values(), job_id))


def claim(con, status_from: str, status_to: str):
    """Взять самое старое задание в статусе status_from (атомарно, на случай двух воркеров)."""
    con.execute("BEGIN IMMEDIATE")
    row = con.execute("SELECT * FROM jobs WHERE status = ? ORDER BY created LIMIT 1", (status_from,)).fetchone()
    if row:
        con.execute("UPDATE jobs SET status = ? WHERE id = ?", (status_to, row["id"]))
    con.execute("COMMIT")
    return row


STEPS = [("upload", "Загрузка"), ("unpack", "Распаковка"), ("clamav", "ClamAV"),
         ("files", "YARA, подпись, строки и адреса"), ("capa", "capa: умения программ"),
         ("lookup", "Внешние базы: VirusTotal, MalwareBazaar, ThreatFox"), ("summary", "Итог")]


class Progress:
    """Ход проверки для страницы: шаги (done / run / todo / skip / timeout), счётчик, текущий файл, заметки.
    Пишется в jobs.progress (JSON) не чаще раза в секунду, смена шага — сразу."""

    def __init__(self, con, job_id, level=None):
        self.con, self.job_id, self.last = con, job_id, 0
        row = con.execute("SELECT progress, level FROM jobs WHERE id = ?", (job_id,)).fetchone()
        self.p = json.loads(row["progress"]) if row and row["progress"] else None
        if not self.p:
            level = level or (row["level"] if row else "fast")
            self.p = {"steps": [{"key": k, "title": t, "state": "skip" if k == "capa" and level == "fast" else "todo"}
                                for k, t in STEPS], "started": time.time(), "notes": []}
            self.step("upload", "done")

    def _get(self, key):
        return next(s for s in self.p["steps"] if s["key"] == key)

    def step(self, key, state, note=None, **kw):
        s = self._get(key)
        if state == "run" and s["state"] != "run":
            s["t0"] = time.time()
        if state in ("done", "timeout", "skip") and "t0" in s:
            s["seconds"] = round(time.time() - s["t0"], 1)
        s["state"] = state
        if note is not None:
            s["note"] = note
        s.update(kw)
        self.save(force=True)

    def update(self, key, note=None, **kw):
        s = self._get(key)
        if note is not None:
            s["note"] = note
        s.update(kw)
        self.save()

    def note(self, text):
        self.p["notes"].append(text)
        self.save(force=True)

    def save(self, force=False):
        if force or time.time() - self.last >= 1:
            self.last = time.time()
            current = next((s for s in self.p["steps"] if s["state"] == "run"), None)
            set_job(self.con, self.job_id, progress=json.dumps(self.p, ensure_ascii=False),
                    stage=(current["title"] if current else "готово"))


def load_report(job_id: str) -> dict | None:
    p = REPORTS / f"{job_id}.json"
    return json.loads(p.read_text()) if p.exists() else None


def save_report(job_id: str, report: dict) -> None:
    tmp = REPORTS / f".{job_id}.tmp"
    tmp.write_text(json.dumps(report, ensure_ascii=False))
    tmp.replace(REPORTS / f"{job_id}.json")


def now() -> float:
    return time.time()
