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


def load_report(job_id: str) -> dict | None:
    p = REPORTS / f"{job_id}.json"
    return json.loads(p.read_text()) if p.exists() else None


def save_report(job_id: str, report: dict) -> None:
    tmp = REPORTS / f".{job_id}.tmp"
    tmp.write_text(json.dumps(report, ensure_ascii=False))
    tmp.replace(REPORTS / f"{job_id}.json")


def now() -> float:
    return time.time()
