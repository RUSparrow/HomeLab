"""FileCheck: API и страница (:8095 через шлюз, короткий адрес /check).

Принимает файл в карантин и ставит задание воркеру (у воркера нет сети). Сам API ходит в интернет только
за хэшами (MalwareBazaar, VirusTotal, CIRCL hashlookup) и за правилами YARA Forge. Файл наружу не уходит.
"""
import hashlib
import io
import json
import os
import re
import secrets
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import zipfile

from fastapi import FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.staticfiles import StaticFiles

import common
import score

MAX_UPLOAD = int(os.environ.get("FILECHECK_MAX_MB", "2048")) * 1024**2
KEEP_DAYS = int(os.environ.get("FILECHECK_KEEP_DAYS", "14"))     # сколько хранить сам файл (отчёт остаётся)
MB_KEY = os.environ.get("MALWAREBAZAAR_KEY", "").strip()
VT_KEY = os.environ.get("VIRUSTOTAL_KEY", "").strip()
UA = "FileCheck-HomeLab/1.0"
LOOKUP_BUDGET = 180                 # секунд на внешние базы
STUCK = 25 * 60                     # задание дольше этого в работе — воркер упал, помечаем ошибкой

app = FastAPI(title="FileCheck", docs_url=None, redoc_url=None)


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def guard(x_filecheck):
    # Чужой сайт не сможет отправить файл от имени браузера: свой заголовок требует CORS-разрешения
    if x_filecheck != "1":
        raise HTTPException(403, "нужен заголовок X-FileCheck")


def new_job(con, sha, name, size, level, password):
    job_id = time.strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(3)
    con.execute("INSERT INTO jobs (id, sha256, name, size, level, password, status, stage, created) VALUES (?,?,?,?,?,?,?,?,?)",
                (job_id, sha, name, size, level, password or None, "queued", "в очереди", time.time()))
    return job_id


@app.post("/api/scan")
async def scan(file: UploadFile = File(...), level: str = Form("fast"), password: str = Form(""), force: bool = Form(False),
               x_filecheck: str = Header(None)):
    guard(x_filecheck)
    if level not in ("fast", "deep"):
        raise HTTPException(400, "этот уровень проверки пока не готов")
    tmp = common.QUARANTINE / f".upload-{secrets.token_hex(8)}"
    h, size = hashlib.sha256(), 0
    try:
        with open(tmp, "wb") as out:
            os.chmod(tmp, 0o600)
            while chunk := await file.read(1 << 20):
                size += len(chunk)
                if size > MAX_UPLOAD:
                    raise HTTPException(413, f"файл больше {MAX_UPLOAD // 1024**2} МБ")
                h.update(chunk)
                out.write(chunk)
        sha = h.hexdigest()
        name = os.path.basename(file.filename or "file")[:200] or "file"
        con = common.db()
        if not force:
            old = con.execute("SELECT id FROM jobs WHERE sha256 = ? AND level = ? AND status != 'error' ORDER BY created DESC LIMIT 1",
                              (sha, level)).fetchone()
            if old:
                tmp.unlink()
                return {"id": old["id"], "existing": True}
        job_id = new_job(con, sha, name, size, level, password)
        tmp.rename(common.QUARANTINE / f"{job_id}.bin")
        return {"id": job_id, "existing": False}
    finally:
        tmp.unlink(missing_ok=True)


@app.post("/api/jobs/{job_id}/rescan")
def rescan(job_id: str, level: str = Form("fast"), password: str = Form(""), x_filecheck: str = Header(None)):
    guard(x_filecheck)
    if level not in ("fast", "deep"):
        raise HTTPException(400, "этот уровень проверки пока не готов")
    con = common.db()
    row = con.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    if not row:
        raise HTTPException(404, "нет такой проверки")
    # Тот же файл мог остаться от любой проверки с этим хэшем
    src = next((common.QUARANTINE / f"{r['id']}.bin" for r in con.execute("SELECT id FROM jobs WHERE sha256 = ?", (row["sha256"],))
                if (common.QUARANTINE / f"{r['id']}.bin").exists()), None)
    if not src:
        raise HTTPException(410, f"файл уже удалён (храним {KEEP_DAYS} дн.) — загрузите его снова")
    new_id = new_job(con, row["sha256"], row["name"], row["size"], level, password or row["password"])
    os.link(src, common.QUARANTINE / f"{new_id}.bin")
    return {"id": new_id}


@app.get("/api/jobs")
def jobs(limit: int = 50):
    con = common.db()
    rows = con.execute("SELECT id, sha256, name, size, level, status, stage, score, verdict, created, finished FROM jobs "
                       "ORDER BY created DESC LIMIT ?", (min(limit, 500),)).fetchall()
    return [dict(r) for r in rows]


@app.get("/api/jobs/{job_id}")
def job(job_id: str):
    con = common.db()
    row = con.execute("SELECT id, sha256, name, size, level, status, stage, score, verdict, error, created, finished, progress FROM jobs WHERE id = ?",
                      (job_id,)).fetchone()
    if not row:
        raise HTTPException(404, "нет такой проверки")
    out = dict(row)
    out["progress"] = json.loads(row["progress"]) if row["progress"] else None
    out["queue"] = con.execute("SELECT COUNT(*) FROM jobs WHERE status = 'queued' AND created < ?", (row["created"],)).fetchone()[0]
    out["sample"] = (common.QUARANTINE / f"{job_id}.bin").exists()
    if row["status"] == "done":
        out["report"] = common.load_report(job_id)
    return out


@app.get("/api/status")
def status():
    v = common.RULES / "version.txt"
    return {"yara": v.read_text().strip() if v.exists() else None, "malwarebazaar": bool(MB_KEY), "virustotal": bool(VT_KEY),
            "keep_days": KEEP_DAYS, "max_mb": MAX_UPLOAD // 1024**2, "levels": {"fast": True, "deep": True, "sandbox": False}}


@app.get("/api/health")
def health():
    return {"ok": True}


# ---------- Внешние базы: только хэши ----------
def http(url, data=None, headers=None, timeout=20):
    req = urllib.request.Request(url, data=data, headers={"User-Agent": UA, **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, None


def lookup_malwarebazaar(sha):
    code, d = http("https://mb-api.abuse.ch/api/v1/", urllib.parse.urlencode({"query": "get_info", "hash": sha}).encode(),
                   {"Auth-Key": MB_KEY})
    if code != 200 or not d:
        return {"error": f"HTTP {code}"}
    if d.get("query_status") != "ok":
        return {"found": False}
    x = d["data"][0]
    return {"found": True, "signature": x.get("signature"), "tags": x.get("tags") or [], "first_seen": x.get("first_seen"),
            "url": f"https://bazaar.abuse.ch/sample/{sha}/"}


def lookup_virustotal(sha):
    code, d = http(f"https://www.virustotal.com/api/v3/files/{sha}", headers={"x-apikey": VT_KEY})
    if code == 404:
        return {"found": False}
    if code != 200 or not d:
        return {"error": f"HTTP {code}"}
    a = d["data"]["attributes"]
    stats = a.get("last_analysis_stats", {})
    return {"found": True, "malicious": stats.get("malicious", 0), "suspicious": stats.get("suspicious", 0),
            "total": sum(stats.get(k, 0) for k in ("malicious", "suspicious", "undetected", "harmless")),
            "label": (a.get("popular_threat_classification") or {}).get("suggested_threat_label"),
            "names": (a.get("names") or [])[:5], "url": f"https://www.virustotal.com/gui/file/{sha}"}


def lookup_circl(pairs):
    """CIRCL hashlookup: база известных файлов (NSRL и др.), ключ не нужен. pairs — [(sha256, sha1)]."""
    by_sha1 = {s1.upper(): s256 for s256, s1 in pairs}
    code, d = http("https://hashlookup.circl.lu/bulk/sha1", json.dumps({"hashes": list(by_sha1)}).encode(),
                   {"Content-Type": "application/json"})
    out = {}
    for x in d or []:
        if isinstance(x, dict) and x.get("SHA-1", "").upper() in by_sha1:
            out[by_sha1[x["SHA-1"].upper()]] = x.get("FileName") or x.get("db") or "известный файл"
    return out


SHARED_HOSTS = re.compile(r"(^|\.)(github\.com|githubusercontent\.com|gitlab\.com|bitbucket\.org|discord(app)?\.com|"
                          r"telegram\.org|t\.me|google\.com|googleusercontent\.com|dropbox(usercontent)?\.com|"
                          r"onedrive\.live\.com|1drv\.ms|sharepoint\.com|amazonaws\.com|cloudfront\.net|azureedge\.net|"
                          r"pastebin\.com|mediafire\.com|mega\.nz|archive\.org|sourceforge\.net|cdn\.jsdelivr\.net|"
                          r"workers\.dev|pages\.dev|ngrok(-free)?\.(io|app)|ip-api\.com|ipinfo\.io|ipify\.org)$", re.I)


def lookup_threatfox(ioc):
    code, d = http("https://threatfox-api.abuse.ch/api/v1/", json.dumps({"query": "search_ioc", "search_term": ioc}).encode(),
                   {"Auth-Key": MB_KEY, "Content-Type": "application/json"})
    if code != 200 or not d or d.get("query_status") != "ok" or not d.get("data"):
        return None
    x = d["data"][0]
    return {"malware": x.get("malware_printable"), "threat": x.get("threat_type_desc"), "first_seen": x.get("first_seen")}


def lookup_urlhaus(kind, value):
    code, d = http(f"https://urlhaus-api.abuse.ch/v1/{kind}/", urllib.parse.urlencode({kind: value}).encode(), {"Auth-Key": MB_KEY})
    if code != 200 or not d or d.get("query_status") != "ok":
        return None
    tags = d.get("tags") or [t for u in d.get("urls", [])[:5] for t in (u.get("tags") or [])]
    return {"threat": d.get("threat") or "malware_download", "status": d.get("url_status") or f"{d.get('url_count', 0)} адресов",
            "tags": sorted(set(tags))[:6]}


def do_lookups(report, say=lambda text: None):
    t0 = time.time()
    late = lambda: time.time() - t0 > LOOKUP_BUDGET   # noqa: E731 — внешние базы не дольше 3 минут
    files = report["files"]
    interesting = [n for n in files if n["parent"] is None or n["type"].startswith(("PE32", "MS-DOS", "ELF", "Mach-O"))
                   or n.get("macros") or n["name"].lower().endswith((".ps1", ".bat", ".cmd", ".vbs", ".js", ".hta", ".lnk", ".jar", ".msi", ".apk"))]
    ranked = sorted(interesting, key=lambda n: (n["parent"] is not None, -sum(f["points"] for f in n["findings"])))
    shas = list(dict.fromkeys(n["sha256"] for n in ranked))
    sha1 = {n["sha256"]: n["sha1"] for n in files}
    lk = {"sent": "только SHA-256, сами файлы не отправлялись"}
    try:
        lk["circl"] = lookup_circl([(s, sha1[s]) for s in shas[:200]])
    except Exception as e:
        lk["circl_error"] = str(e)[:200]
    if MB_KEY:
        lk["malwarebazaar"] = {}
        for k, sha in enumerate(shas[:20], 1):
            if late():
                break
            say(f"MalwareBazaar: хэш {k} из {min(20, len(shas))}")
            try:
                lk["malwarebazaar"][sha] = lookup_malwarebazaar(sha)
            except Exception as e:
                lk["malwarebazaar"][sha] = {"error": str(e)[:200]}
    else:
        lk["malwarebazaar_off"] = "нет ключа MALWAREBAZAAR_KEY в .env"
    if VT_KEY:
        lk["virustotal"] = {}
        for i, sha in enumerate(shas[:4]):           # бесплатный ключ: 4 запроса в минуту
            if late():
                break
            if i:
                say(f"VirusTotal: пауза 16 с — лимит бесплатного ключа (4 запроса в минуту), дальше хэш {i + 1} из {min(4, len(shas))}")
                time.sleep(16)
            say(f"VirusTotal: хэш {i + 1} из {min(4, len(shas))}")
            try:
                lk["virustotal"][sha] = lookup_virustotal(sha)
            except Exception as e:
                lk["virustotal"][sha] = {"error": str(e)[:200]}
    else:
        lk["virustotal_off"] = "нет ключа VIRUSTOTAL_KEY в .env"
    if MB_KEY:          # тот же ключ abuse.ch: найденные адреса — в базах серверов вредоносов
        iocs = score._iocs(report)
        # Общие площадки (GitHub, Discord, Telegram…) есть в базах из-за чужих файлов на них — по имени не судим,
        # только по точному адресу в URLhaus. URLhaus по хосту не спрашиваем по той же причине.
        hosts = [h for h in (x["value"].split(":")[0] for k in ("domains", "ips") for x in iocs.get(k, []))
                 if not SHARED_HOSTS.search(h)][:25]
        urls = [x["value"] for x in iocs.get("urls", []) if x["value"].lower().startswith("http")][:25]
        lk["threatfox"], lk["urlhaus"] = {}, {}
        for k, h in enumerate(hosts, 1):
            if late():
                break
            say(f"ThreatFox: адрес {k} из {len(hosts)}")
            try:
                if (x := lookup_threatfox(h)):
                    lk["threatfox"][h] = x
            except Exception as e:
                lk["ioc_error"] = str(e)[:200]
        for k, u in enumerate(urls, 1):
            if late():
                break
            say(f"URLhaus: ссылка {k} из {len(urls)}")
            try:
                if (x := lookup_urlhaus("url", u)):
                    lk["urlhaus"][u] = x
            except Exception as e:
                lk["ioc_error"] = str(e)[:200]
    if late():
        lk["late"] = "внешние базы отвечали дольше 3 минут — проверена часть хэшей и адресов"
    report["lookups"] = lk


# ---------- Правила YARA Forge ----------
def update_rules():
    code, d = http("https://api.github.com/repos/YARAHQ/yara-forge/releases/latest")
    tag = (d or {}).get("tag_name")
    vfile = common.RULES / "version.txt"
    if not tag or (vfile.exists() and vfile.read_text().strip() == tag):
        return
    for kind in ("core", "extended"):
        url = f"https://github.com/YARAHQ/yara-forge/releases/download/{tag}/yara-forge-rules-{kind}.zip"
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=120) as r:
            z = zipfile.ZipFile(io.BytesIO(r.read()))
        member = next(n for n in z.namelist() if n.endswith(".yar"))
        tmp = common.RULES / f".{kind}.tmp"
        tmp.write_bytes(z.read(member))
        tmp.replace(common.RULES / f"yara-forge-{kind}.yar")
    vfile.write_text(tag)
    log("YARA Forge обновлён:", tag)


def cleanup():
    """Удаляем сами файлы старше KEEP_DAYS (отчёты остаются) и брошенные загрузки."""
    edge = time.time() - KEEP_DAYS * 86400
    for p in common.QUARANTINE.iterdir():
        if p.stat().st_mtime < edge or (p.name.startswith(".upload-") and p.stat().st_mtime < time.time() - 86400):
            p.unlink(missing_ok=True)


def background():
    con = common.db()
    last_daily = 0
    while True:
        # Сторож: воркер упал или завис — задание не крутится вечно
        con.execute("UPDATE jobs SET status = 'error', stage = 'ошибка', finished = ?, error = ? "
                    "WHERE status = 'running' AND started < ?",
                    (time.time(), "Проверка не закончилась за 25 минут — анализатор завис или перезапускался. Попробуйте ещё раз.",
                     time.time() - STUCK))
        try:
            if time.time() - last_daily > 86400:
                last_daily = time.time()
                cleanup()
                update_rules()
        except Exception:
            log("ежедневные задачи:", traceback.format_exc()[-400:])
        try:
            job = common.claim(con, "lookup", "lookup-running")
            if job:
                report = common.load_report(job["id"])
                prog = common.Progress(con, job["id"])
                prog.step("lookup", "run", note="CIRCL: известные файлы")
                try:
                    do_lookups(report, lambda text: prog.update("lookup", note=text))
                except Exception:
                    report["lookups"] = {"error": traceback.format_exc()[-300:]}
                prog.step("lookup", "done", note=report["lookups"].get("late", ""))
                if report["lookups"].get("late"):
                    report.setdefault("limits", []).append(report["lookups"]["late"])
                score.finalize(report)
                prog.step("summary", "done", note=f"{report['verdict_title']}, {report['score']} из 100")
                report["finished"] = time.time()
                common.save_report(job["id"], report)
                common.set_job(con, job["id"], status="done", stage="готово", score=report["score"], verdict=report["verdict"],
                               finished=report["finished"], password=None)
                log(f"{job['id']}: {report['verdict']} {report['score']}")
                continue
        except Exception:
            log("поиск хэшей:", traceback.format_exc()[-400:])
        time.sleep(1)


@app.on_event("startup")
def start():
    con = common.db()
    con.execute("UPDATE jobs SET status = 'lookup' WHERE status = 'lookup-running'")
    threading.Thread(target=background, daemon=True).start()


app.mount("/", StaticFiles(directory="/web", html=True), name="web")
