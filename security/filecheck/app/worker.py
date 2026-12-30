"""FileCheck: воркер. Работает без сети; берёт задания из базы, распаковывает и проверяет файлы.

Результат — отчёт data/reports/<job>.json со статусом «lookup»: дальше API ищет хэши во внешних
базах (у воркера сети нет) и выставляет итоговую оценку (score.py).
"""
import hashlib
import json
import os
import re
import resource
import shutil
import signal
import socket
import subprocess
import time
import traceback
import unicodedata
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import pefile
import yara

import common
import iocs
import score

# Лимиты распаковки (защита от zip-бомб и «матрёшек»)
MAX_DEPTH = 6
MAX_FILES = 5000
MAX_TOTAL = 3 * 1024**3          # всего распаковано, байт
MAX_RATIO = 200                  # во сколько раз распакованное больше архива — бомба
JOB_DEADLINE = 15 * 60           # секунд на одно задание
CLAMD_SOCK = "/tmp/clamd.sock"

EXEC_EXT = {".exe", ".dll", ".scr", ".com", ".sys", ".cpl", ".ocx", ".msi", ".msix", ".appx", ".jar", ".apk", ".elf", ".so", ".dylib"}
SCRIPT_EXT = {".ps1", ".psm1", ".bat", ".cmd", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".wsh", ".hta", ".lnk", ".py", ".pyw", ".sh", ".reg", ".url", ".scf", ".iso", ".img", ".vhd", ".vhdx"}
OFFICE_EXT = {".doc", ".docm", ".dot", ".dotm", ".xls", ".xlsm", ".xlsb", ".xlam", ".ppt", ".pptm", ".ppsm", ".rtf", ".docx", ".xlsx", ".pptx", ".one"}
DOC_EXT = OFFICE_EXT | {".pdf", ".txt", ".jpg", ".jpeg", ".png", ".gif", ".mp3", ".mp4", ".avi", ".mkv", ".zip", ".rar"}
MEDIA_MIME = ("image/", "video/", "audio/", "font/")
NO_UNPACK_TYPES = {"PE", "ELF", "MachO", "COFF", "TE", "Compound", "Base64", "Hxs", "Ar", "Dmg"}
NO_UNPACK_ZIP_EXT = {".docx", ".xlsx", ".pptx", ".odt", ".ods", ".odp", ".epub"}


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def run(cmd, timeout=120, limit_bytes=None, cwd=None, stdin=""):
    """Запуск инструмента с таймаутом; limit_bytes — максимум записанного на диск (RLIMIT_FSIZE)."""
    def pre():
        if limit_bytes:
            resource.setrlimit(resource.RLIMIT_FSIZE, (limit_bytes, limit_bytes))
    # Своя группа процессов: по таймауту убиваем и детей (capa — самораспаковка, настоящий процесс — дочерний)
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, preexec_fn=pre, cwd=cwd, start_new_session=True)
    try:
        out, err = p.communicate(stdin.encode(), timeout=timeout)
        return p.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")
    except subprocess.TimeoutExpired:
        os.killpg(p.pid, signal.SIGKILL)
        p.communicate()
        return -1, "", f"timeout {timeout}s"


# ---------- ClamAV (clamd внутри контейнера, базы — из security/clamav/database только для чтения) ----------
CLAMD_CONF = """LocalSocket /tmp/clamd.sock
DatabaseDirectory /clamdb
TemporaryDirectory /tmp
Foreground yes
LogSyslog no
LogVerbose no
SelfCheck 3600
MaxThreads 4
MaxScanSize 2000M
MaxFileSize 1000M
MaxRecursion 16
MaxFiles 20000
AlertBrokenExecutables no
AlertEncrypted no
DetectPUA yes
"""


def start_clamd():
    Path("/tmp/clamd.conf").write_text(CLAMD_CONF)
    subprocess.Popen(["clamd", "-c", "/tmp/clamd.conf"], stdout=subprocess.DEVNULL)
    for _ in range(240):
        if os.path.exists(CLAMD_SOCK):
            try:
                s = socket.socket(socket.AF_UNIX)
                s.connect(CLAMD_SOCK)
                s.sendall(b"zVERSION\0")
                ver = s.recv(200).decode().strip("\0\n")
                s.close()
                log("clamd готов:", ver)
                return ver
            except OSError:
                pass
        time.sleep(1)
    log("clamd не запустился")
    return None


def clamav_scan(paths):
    """{путь: имя сигнатуры} по каждому файлу (clamdscan сам смотрит и внутрь архивов)."""
    found = {}
    rc, out, err = run(["clamdscan", "--config-file=/tmp/clamd.conf", "--multiscan", "--infected", "--no-summary", *map(str, paths)], timeout=600)
    for line in out.splitlines():
        m = re.match(r"(.+?): (.+) FOUND$", line)
        if m:
            found[m.group(1)] = m.group(2)
    if rc == 2:
        log("clamdscan error:", err[:300])
    return found, rc != 2


# ---------- YARA (YARA Forge core / extended, обновляет API) ----------
_yara = {}


def yara_rules(kind):
    """Скомпилированные правила; перекомпилируются, если API скачал новый файл."""
    p = common.RULES / f"yara-forge-{kind}.yar"
    if not p.exists():
        return None, None
    mtime = p.stat().st_mtime
    cached = _yara.get(kind)
    if cached and cached[0] == mtime:
        return cached[1], cached[2]
    t = time.time()
    try:
        rules = yara.compile(filepath=str(p))
    except yara.Error as e:
        log("YARA compile error", kind, e)
        return None, None
    version = (common.RULES / "version.txt").read_text().strip() if (common.RULES / "version.txt").exists() else "?"
    _yara[kind] = (mtime, rules, version)
    log(f"YARA {kind}: правила загружены за {time.time() - t:.0f} с")
    return rules, version


def yara_scan(rules, path):
    try:
        matches = rules.match(str(path), timeout=30, fast=True)
    except yara.TimeoutError:
        return [{"rule": "timeout", "score": 0, "description": "YARA не успела за 30 с"}]
    except yara.Error:
        return []
    out = []
    for m in matches:
        meta = m.meta
        out.append({"rule": m.rule, "score": int(meta.get("score", 60) or 60), "description": meta.get("description", ""),
                    "author": meta.get("author", ""), "reference": meta.get("reference", ""), "tags": list(m.tags)})
    return out


# ---------- Тип файла ----------
def file_types(paths):
    out = {}
    for chunk in range(0, len(paths), 500):
        part = paths[chunk:chunk + 500]
        _, desc, _ = run(["file", "-b", "-N", *map(str, part)], timeout=120)
        _, mime, _ = run(["file", "-b", "-N", "--mime-type", *map(str, part)], timeout=120)
        for p, d, m in zip(part, desc.splitlines(), mime.splitlines()):
            out[p] = (d.strip(), m.strip())
    return out


def die(path):
    rc, out, _ = run(["diec", "-j", str(path)], timeout=60)
    try:
        d = json.loads(out)
    except ValueError:
        return []
    return [{"type": v.get("type", ""), "name": v.get("name", ""), "string": v.get("string", "")}
            for x in d.get("detects", []) for v in x.get("values", [])]


def hashes(path):
    h = {"md5": hashlib.md5(), "sha1": hashlib.sha1(), "sha256": hashlib.sha256()}
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            for x in h.values():
                x.update(chunk)
    return {k: v.hexdigest() for k, v in h.items()}


def ssdeep(paths):
    out = {}
    if not paths:
        return out
    _, text, _ = run(["ssdeep", "-s", "-c", *map(str, paths)], timeout=300)
    for line in text.splitlines()[1:]:
        m = re.match(r'([^,]+),"(.+)"$', line)
        if m:
            out[m.group(2)] = m.group(1)
    return out


# ---------- PE: импорты, секции, подпись ----------
SUSPICIOUS_IMPORTS = [
    ({"VirtualAllocEx", "WriteProcessMemory"}, {"CreateRemoteThread", "NtCreateThreadEx", "QueueUserAPC", "SetThreadContext", "RtlCreateUserThread"},
     20, "Умеет внедряться в другие процессы",
     "Набор функций Windows для записи своего кода в чужой процесс (process injection). Так вредоносы прячутся внутри explorer.exe или браузера."),
    ({"GetAsyncKeyState"}, {"SetWindowsHookExA", "SetWindowsHookExW", "GetForegroundWindow"}, 10, "Может следить за нажатиями клавиш",
     "Опрос клавиатуры вместе с перехватом или слежкой за активным окном — так устроены кейлоггеры. "
     "Встречается и в играх и горячих клавишах, поэтому балл небольшой."),
    ({"CryptUnprotectData"}, set(), 6, "Расшифровывает данные, защищённые Windows (DPAPI)",
     "Так читают сохранённые пароли браузеров и Wi-Fi. Бывает и у честных программ, поэтому балл небольшой."),
    ({"URLDownloadToFileA"}, set(), 6, "Скачивает файлы из интернета", "Прямое скачивание файла функцией URLDownloadToFile."),
    ({"URLDownloadToFileW"}, set(), 6, "Скачивает файлы из интернета", "Прямое скачивание файла функцией URLDownloadToFile."),
]


_roots = None


def trusted_roots():
    """Корневые сертификаты Microsoft. signify 0.7 бросает загрузку списка на первом корне с новым
    алгоритмом (ML-DSA), и дальше у честных подписей «нет издателя» — поэтому такие корни пропускаем."""
    global _roots
    if _roots is None:
        import mscerts
        from asn1crypto import pem
        from signify.authenticode.authroot import CertificateTrustList
        from signify.x509 import Certificate, CertificateStore
        good, skipped = [], 0
        for _, _, der in pem.unarmor(Path(mscerts.where()).read_bytes(), multiple=True):
            try:
                good.append(Certificate.from_der(der))
            except Exception:
                skipped += 1
        _roots = CertificateStore(good, trusted=True, ctl=CertificateTrustList.from_stl_file())
        log(f"корневых сертификатов: {len(good)}, пропущено с неизвестным алгоритмом: {skipped}")
    return _roots


def signature(path):
    from signify.authenticode import SignedPEFile, AuthenticodeVerificationResult as R
    try:
        with open(path, "rb") as f:
            pe = SignedPEFile(f)
            status, err = pe.explain_verify(trusted_certificate_store=trusted_roots())
            signer = issuer = None
            for sd in pe.signed_datas:
                si = sd.signer_info
                for c in sd.certificates:
                    if c.serial_number == si.serial_number and c.issuer == si.issuer:
                        signer = c.subject.dn
                        issuer = c.issuer.dn
                break
    except Exception as e:      # битая подпись тоже результат
        return {"signed": False, "valid": False, "error": str(e)[:200]}
    if status == R.NOT_SIGNED:
        return {"signed": False, "valid": False}
    # Только OK. При COUNTERSIGNER_ERROR signify останавливается до проверки издателя: так прошла бы и самодельная подпись
    valid = status == R.OK
    cn = re.search(r"CN=((?:\\.|[^,])+)", signer or "")
    return {"signed": True, "valid": valid, "status": status.name, "error": "" if valid else str(err)[:200],
            "signer": (cn.group(1).replace("\\", "") if cn else signer), "subject": signer, "issuer": issuer}


def pe_info(path):
    try:
        pe = pefile.PE(str(path), fast_load=True)
        pe.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_IMPORT"],
                                               pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_COM_DESCRIPTOR"]])
    except Exception as e:
        return {"error": str(e)[:200]}, []
    findings = []
    imports = set()
    for entry in getattr(pe, "DIRECTORY_ENTRY_IMPORT", []):
        for imp in entry.imports:
            if imp.name:
                imports.add(imp.name.decode(errors="ignore"))
    sections = []
    for s in pe.sections:
        name = s.Name.rstrip(b"\0").decode(errors="ignore")
        sections.append({"name": name, "size": s.SizeOfRawData, "entropy": round(s.get_entropy(), 2),
                         "exec": bool(s.Characteristics & 0x20000000)})
    dotnet = hasattr(pe, "DIRECTORY_ENTRY_COM_DESCRIPTOR")
    overlay = pe.get_overlay_data_start_offset()
    size = os.path.getsize(path)
    info = {"machine": pefile.MACHINE_TYPE.get(pe.FILE_HEADER.Machine, hex(pe.FILE_HEADER.Machine)),
            "dll": pe.is_dll(), "dotnet": dotnet, "timestamp": pe.FILE_HEADER.TimeDateStamp,
            "imports": len(imports), "sections": sections, "overlay": size - overlay if overlay else 0}
    pe.close()
    for need, any_of, pts, title, expl in SUSPICIOUS_IMPORTS:
        if need <= imports and (not any_of or any_of & imports):
            findings.append(dict(cat="pe-api", points=pts, title=title, explain=expl, evidence=sorted((need | any_of) & imports)))
    packed = [s["name"] for s in sections if s["exec"] and s["entropy"] > 7.2] + [s["name"] for s in sections if s["name"].upper().startswith("UPX")]
    if packed:
        findings.append(dict(cat="packed", points=8, title="Код программы сжат или зашифрован (упаковщик)",
                             explain="Упакованный код не прочитать без запуска. Честные программы тоже так делают (UPX), "
                                     "но вредоносы — гораздо чаще, чтобы спрятаться от антивирусов.",
                             evidence=sorted(set(packed))))
    if not dotnet and len(imports) < 5 and size > 50_000:
        findings.append(dict(cat="packed", points=6, title="Почти нет импортов",
                             explain="Программа не объявляет нужные ей функции Windows — значит, находит их сама после распаковки.",
                             evidence=[f"импортов: {len(imports)}"]))
    return info, findings


# ---------- Документы ----------
def office_macros(path):
    try:
        from oletools.olevba import VBA_Parser
        vp = VBA_Parser(str(path))
        if not vp.detect_vba_macros():
            vp.close()
            return None, []
        results = vp.analyze_macros()
        vp.close()
    except Exception as e:
        return {"error": str(e)[:200]}, []
    kinds = {}
    for kind, kw, desc in results:
        kinds.setdefault(kind, []).append(f"{kw}: {desc}"[:160])
    findings = [dict(cat="macro", points=10, title="В документе есть макросы",
                     explain="Макрос — программа внутри документа. Через макросы часто заражают компьютер при открытии файла.",
                     evidence=[])]
    if "AutoExec" in kinds:
        findings.append(dict(cat="macro", points=20, title="Макрос запускается сам при открытии",
                             explain="Код выполнится, как только нажмёте «Включить содержимое».", evidence=kinds["AutoExec"][:5]))
    if "Suspicious" in kinds:
        findings.append(dict(cat="macro", points=20, title="Макрос делает подозрительные вещи",
                             explain="Запуск команд, скачивание файлов, запись на диск или обфускация кода макроса.",
                             evidence=kinds["Suspicious"][:6]))
    return {k: v[:10] for k, v in kinds.items()}, findings


PDF_KEYS = {b"/JavaScript": 15, b"/JS": 10, b"/OpenAction": 5, b"/AA": 5, b"/Launch": 25, b"/EmbeddedFile": 10, b"/RichMedia": 10, b"/XFA": 5}


def pdf_info(path):
    data = open(path, "rb").read(64 * 1024 * 1024)
    counts = {k.decode(): len(re.findall(re.escape(k) + rb"(?![A-Za-z])", data)) for k in PDF_KEYS}
    counts = {k: v for k, v in counts.items() if v}
    findings = []
    active = [k for k in counts if k in ("/JavaScript", "/JS", "/Launch", "/EmbeddedFile", "/RichMedia")]
    if active:
        pts = min(35, sum(PDF_KEYS[k.encode()] for k in counts))
        findings.append(dict(cat="pdf", points=pts, title="PDF с активным содержимым",
                             explain="JavaScript, запуск программ или вложенные файлы внутри PDF. Обычным документам это не нужно.",
                             evidence=[f"{k} ×{v}" for k, v in counts.items()]))
    return counts, findings


# ---------- Имя файла ----------
def name_findings(rel, desc, mime):
    name = Path(rel).name
    low = name.lower()
    out = []
    for m in iocs.extract(name)["markers"]:
        if m["cat"] == "inject":
            out.append(dict(m, cat="str-inject", evidence=[name]))
    if "‮" in name or any(unicodedata.category(ch) == "Cf" for ch in name):
        out.append(dict(cat="name", points=30, title="В имени файла скрытые символы",
                        explain="Символ смены направления текста (RTLO) делает «gpj.exe» похожим на «exe.jpg».", evidence=[repr(name)]))
    parts = low.split(".")
    if len(parts) >= 3 and "." + parts[-1] in EXEC_EXT | SCRIPT_EXT and "." + parts[-2] in DOC_EXT:
        out.append(dict(cat="name", points=25, title="Двойное расширение",
                        explain="Файл притворяется документом или картинкой, а на деле это программа.", evidence=[name]))
    if re.search(r"\s{6,}\S", name):
        out.append(dict(cat="name", points=15, title="Много пробелов в имени",
                        explain="Пробелы прячут настоящее расширение файла за краем окна.", evidence=[name]))
    ext = Path(low).suffix
    is_exe = desc.startswith(("PE32", "MS-DOS executable")) or mime in ("application/x-dosexec", "application/vnd.microsoft.portable-executable")
    if is_exe and ext and ext not in EXEC_EXT | {".bin", ".dat", ".tmp", ".mui", ".efi", ".drv", ".node", ".pyd", ".ax", ".acm", ".tlb", ".winmd", ".xll", ".wll", ".mod", ".ime"} and ext[1:].isalpha() and ext in DOC_EXT:
        out.append(dict(cat="name", points=25, title="Программа под видом документа",
                        explain=f"Расширение «{ext}», а внутри исполняемый файл Windows.", evidence=[name]))
    return out


# ---------- Распаковка ----------
class Budget:
    def __init__(self):
        self.bytes = MAX_TOTAL
        self.files = MAX_FILES
        self.notes = []


def list_archive(path, password):
    rc, out, err = run(["7zz", "l", "-slt", "-sccUTF-8", f"-p{password}", str(path)], timeout=120)
    types = re.findall(r"^Type = (.+)$", out, re.M)
    entries = out.split("----------", 1)[1] if "----------" in out else ""
    sizes = [int(x) for x in re.findall(r"^Size = (\d+)$", entries, re.M)]
    encrypted = bool(re.search(r"^Encrypted = \+", entries, re.M)) or "Can not open encrypted archive" in err + out
    return (types[-1] if types else None), sizes, encrypted, (err + out)[-400:]


def unpack(node, path, outdir, password, budget):
    """Распаковать файл, если это архив или установщик. Возвращает (папка | None, заметка)."""
    desc, mime = node["type"], node["mime"]
    dies = " ".join(d["string"] for d in node.get("die", []))
    ext = Path(node["path"] or node["name"]).suffix.lower()
    if budget.files <= 0 or budget.bytes <= 0:
        return None, "лимит распаковки исчерпан"
    if "Inno Setup" in dies or "Inno Setup" in desc:
        outdir.mkdir()
        # binary-refinery знает и новые версии Inno Setup; innoextract — запасной
        rc, out, err = run(["/opt/inno/bin/python", "-I", str(Path(__file__).with_name("inno_unpack.py")), str(path), str(outdir),
                            str(budget.bytes), str(budget.files)], timeout=300, limit_bytes=budget.bytes, stdin=password or "")
        if rc in (0, 2):
            return outdir, f"Inno Setup, {out.strip()}" + ("" if rc == 0 else f": ошибка {err[-200:]}")
        if err.startswith("password:"):
            node["findings"].append(dict(cat="encrypted", points=15, title="Установщик под паролем",
                                         explain="Содержимое зашифровано, его не может проверить ни один антивирус. "
                                                 "Укажите пароль при загрузке, чтобы проверить содержимое.",
                                         evidence=["пароль не подошёл" if password else "зашифрованные файлы"]))
            return None, "Inno Setup: ошибка, содержимое под паролем"
        why = err.strip()[-200:]
        rc, out, err = run(["innoextract", "-e", "-q", "-s", "-d", str(outdir), *([f"--password={password}"] if password else []), str(path)],
                           timeout=300, limit_bytes=budget.bytes)
        if rc == 0 and any(outdir.iterdir()):
            return outdir, "Inno Setup (innoextract)"
        return outdir, f"Inno Setup: ошибка, не распакован ({why})"
    if "MSI Installer" in desc:
        outdir.mkdir()
        rc, _, err = run(["msiextract", "-C", str(outdir), str(path)], timeout=300, limit_bytes=budget.bytes)
        if rc == 0 and any(outdir.iterdir()):
            return outdir, "MSI (msiextract)"
    if ext in NO_UNPACK_ZIP_EXT:
        return None, None
    is_container = (mime.startswith("application/") and any(x in mime for x in ("zip", "rar", "7z", "cab", "tar", "gzip", "bzip", "xz", "iso9660", "msi", "cpio", "lzma", "zstd", "java-archive", "android", "x-ole-storage")) or
                    any(d["type"].lower() in ("installer", "sfx", "archive") for d in node.get("die", [])) or
                    ext in (".zip", ".7z", ".rar", ".cab", ".iso", ".img", ".vhd", ".vhdx", ".tar", ".gz", ".tgz", ".xz", ".bz2", ".jar", ".apk", ".nupkg", ".msix", ".appx", ".chm", ".wim", ".dmg", ".zst", ".lzh", ".arj"))
    if not is_container:
        return None, None
    atype, sizes, encrypted, tail = list_archive(path, password)
    if not atype or atype in NO_UNPACK_TYPES:
        return None, None
    total = sum(sizes)
    node["archive"] = {"type": atype, "entries": len(sizes), "unpacked_size": total, "encrypted": encrypted}
    size = max(1, node["size"])
    if total > budget.bytes or len(sizes) > budget.files:
        if total / size > MAX_RATIO:
            node["findings"].append(dict(cat="bomb", points=40, title="Похоже на архив-бомбу",
                                         explain="Маленький архив разворачивается в огромный объём, чтобы забить диск или "
                                                 "сломать антивирус. Распаковку остановили.",
                                         evidence=[f"{size} байт → {total} байт, файлов: {len(sizes)}"]))
        return None, f"не распакован: {total // 1024**2} МБ и {len(sizes)} файлов — больше лимита"
    outdir.mkdir()
    rc, out, err = run(["7zz", "x", "-y", "-bd", "-snld", "-sccUTF-8", f"-p{password}", f"-o{outdir}", str(path)],
                       timeout=600, limit_bytes=min(budget.bytes, 2 * 1024**3))
    msg = f"{atype} (7-Zip)"
    if rc != 0:
        bad_pw = "Wrong password" in err + out
        if encrypted or bad_pw:
            node["findings"].append(dict(cat="encrypted", points=15, title="Архив под паролем",
                                         explain="Содержимое зашифровано, его не может проверить ни один антивирус. "
                                                 "Так часто присылают вредоносы («пароль от архива: 1234»). "
                                                 "Укажите пароль при загрузке, чтобы проверить содержимое.",
                                         evidence=["пароль не подошёл" if bad_pw else "зашифрованные файлы"]))
        msg += f": ошибка {(err or out).strip()[-200:]}"
    return outdir, msg


def walk(outdir):
    for root, dirs, files in os.walk(outdir):
        dirs.sort()
        for f in sorted(files):
            p = Path(root) / f
            if p.is_symlink() or not p.is_file():
                continue
            yield p


# ---------- capa (уровень «Глубокая») ----------
# Память «писать и выполнять» берут и JIT, и распаковщики видео; capa кладёт это правило в process/inject,
# но внедрение в чужой процесс — это другие правила той же группы
CAPA_NS = {"allocate or change RWX memory": "load-code"}
CAPA_GROUPS = [
    ("collection/keylog", 25, "Записывает нажатия клавиш (кейлоггер)"),
    ("collection/screenshot", 10, "Делает снимки экрана"),
    ("collection/webcam", 20, "Включает веб-камеру"),
    ("collection/microphone", 20, "Записывает микрофон"),
    ("collection/browser", 20, "Собирает данные браузеров"),
    ("collection", 5, "Собирает данные о системе и пользователе"),
    ("credential-access", 20, "Добывает пароли и учётные данные"),
    ("host-interaction/clipboard", 8, "Читает или подменяет буфер обмена"),
    ("host-interaction/process/inject", 20, "Внедряется в другие процессы"),
    ("persistence", 10, "Закрепляется в системе (автозапуск)"),
    ("impact", 25, "Вредит системе (шифрует, стирает, мешает восстановлению)"),
    ("communication/c2", 20, "Получает команды с сервера управления"),
    ("anti-analysis/anti-vm", 10, "Прячется от виртуальных машин и песочниц"),
    ("anti-analysis/anti-debugging", 5, "Мешает отладке"),
    ("anti-analysis/anti-av", 15, "Борется с антивирусом"),
    ("anti-analysis", 3, "Мешает анализу (обфускация)"),
    ("load-code", 4, "Загружает код в память"),
    ("communication", 0, "Работает с сетью"),
    ("host-interaction", 0, "Работает с файлами, процессами и реестром"),
    ("data-manipulation", 0, "Шифрует, кодирует, сжимает данные"),
]


def capa(path, timeout):
    rc, out, err = run(["capa", "-j", "-q", str(path)], timeout=timeout)
    if rc == -1:
        return {"error": f"не успел за {timeout} с — программа слишком большая для разбора"}, []
    if rc != 0:
        return {"error": (err or "нет вывода")[-300:]}, []
    try:
        data = json.loads(out)
    except ValueError:
        return {"error": "не разобрал вывод capa"}, []
    groups = {}
    for name, r in data.get("rules", {}).items():
        meta = r.get("meta", {})
        ns = CAPA_NS.get(name) or meta.get("namespace") or ""
        if meta.get("lib") or ns.startswith("internal") or not ns:
            continue
        for prefix, pts, title in CAPA_GROUPS:
            if ns.startswith(prefix):
                g = groups.setdefault(prefix, {"title": title, "points": pts, "rules": [], "attack": set()})
                g["rules"].append(name)
                for a in meta.get("attack", []):
                    g["attack"].add(f'{a.get("id", "")} {a.get("technique", "")}'.strip())
                break
    caps = [{"group": k, "title": g["title"], "points": g["points"], "rules": sorted(g["rules"]), "attack": sorted(g["attack"])}
            for k, g in groups.items()]
    findings = [dict(cat="capa", points=c["points"], title=c["title"],
                     explain="Найдено анализатором capa по коду программы: " + "; ".join(c["rules"][:6]),
                     evidence=c["attack"][:5]) for c in caps if c["points"]]
    return {"capabilities": caps}, findings


# ---------- Задание ----------
def analyze(job):
    start = time.time()
    job_id, level, password = job["id"], job["level"], job["password"] or "infected"
    sample = common.QUARANTINE / f"{job_id}.bin"
    work = common.WORK / job_id
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir()
    budget = Budget()
    con = common.db()

    common.set_job(con, job_id, started=start)
    prog = common.Progress(con, job_id, level)
    files_deadline = JOB_DEADLINE - (6 * 60 if level != "fast" else 2 * 60)   # запас на capa и итог

    # 1. Дерево файлов: распаковываем рекурсивно
    prog.step("unpack", "run", note="")
    nodes = []
    queue = [(None, sample, "", 0)]                      # (родитель, путь на диске, путь в архиве, глубина)
    types = {}
    while queue:
        if time.time() - start > JOB_DEADLINE / 2:
            budget.notes.append("распаковка остановлена по времени")
            break
        parent, path, rel, depth = queue.pop(0)
        t = types.get(path) or file_types([path])[path]
        node = {"id": len(nodes), "parent": parent, "path": rel, "name": job["name"] if parent is None else Path(rel).name,
                "depth": depth, "size": path.stat().st_size, "type": t[0][:200], "mime": t[1], "findings": [], "disk": str(path)}
        nodes.append(node)
        prog.update("unpack", note=f"найдено файлов: {len(nodes)}", current=node["name"])
        budget.bytes -= node["size"] if parent is not None else 0
        budget.files -= 1
        is_bin = t[0].startswith(("PE32", "MS-DOS", "ELF", "Mach-O")) or "executable" in t[0]
        if is_bin or parent is None or "installer" in t[0].lower():
            node["die"] = die(path)
        if depth >= MAX_DEPTH:
            continue
        out = work / f"x{node['id']}"
        try:
            outdir, note = unpack(node, path, out, password, budget)
        except Exception as e:
            outdir, note = None, f"ошибка распаковки: {e}"
        if note:
            node["unpack"] = note
            # Непроверенное содержимое должно быть видно в отчёте, а не только в строке файла
            if re.search("ошибка|не распакован|лимит", note):
                budget.notes.append(f"{node['name']}: {note} — содержимое проверено не полностью")
        if outdir and outdir.exists():
            subprocess.run(["chmod", "-R", "u+rwX,go-rwx", str(outdir)])
            children = list(walk(outdir))
            child_types = file_types(children) if children else {}
            types.update(child_types)
            for c in children:
                if budget.files <= 0:
                    budget.notes.append(f"больше {MAX_FILES} файлов — остальные не проверены")
                    break
                queue.append((node["id"], c, str(Path(rel) / c.relative_to(outdir)) if rel else str(c.relative_to(outdir)), depth + 1))

    prog.step("unpack", "done", note=f"файлов: {len(nodes)}" + (f" ({'; '.join(budget.notes)})" if budget.notes else ""), current="")

    # 2. Проверки каждого файла
    prog.step("clamav", "run", note="ClamAV проверяет все файлы разом")
    clam_ver = None
    try:
        s = socket.socket(socket.AF_UNIX); s.connect(CLAMD_SOCK); s.sendall(b"zVERSION\0"); clam_ver = s.recv(200).decode().strip("\0\n"); s.close()
        clam, clam_ok = clamav_scan([sample, work])
    except OSError:
        clam, clam_ok = {}, False

    prog.step("clamav", "done" if clam_ok else "skip", note=f"найдено: {len(clam)}" if clam_ok else "clamd недоступен")
    prog.step("files", "run", done=0, total=len(nodes))
    rules, yara_ver = yara_rules("extended" if level != "fast" else "core")
    exe_paths = []
    stopped = None
    for i, node in enumerate(nodes):
        path = Path(node["disk"])
        node.update(hashes(path))
        prog.update("files", done=i, current=node["path"] or node["name"])
        desc, mime = node["type"], node["mime"]
        ext = Path(node["name"]).suffix.lower()
        is_pe = desc.startswith("PE32") or (desc.startswith("MS-DOS") and "PE" in desc)
        is_exec = is_pe or desc.startswith(("ELF", "Mach-O"))
        if node["disk"] in clam or (node["parent"] is None and str(sample) in clam):
            sig = clam.get(node["disk"]) or clam.get(str(sample))
            pua = sig.startswith("PUA.")
            node["clamav"] = sig
            node["findings"].append(dict(cat="clamav-pua" if pua else "clamav", points=25 if pua else 100,
                                         title=("Нежелательная программа по ClamAV: " if pua else "ClamAV: известный вредонос — ") + sig,
                                         explain="Сигнатура ClamAV совпала с известным образцом." if not pua else
                                         "ClamAV считает это потенциально нежелательной программой (реклама, взломщики, «оптимизаторы»).",
                                         evidence=[sig]))
        if stopped is None and time.time() - start > files_deadline:
            stopped = i
            msg = f"лимит времени: подробно проверено {i} файлов из {len(nodes)}, у остальных только хэши и ClamAV"
            budget.notes.append(msg)
            prog.note(msg)
        if stopped is not None:
            node["skipped"] = True
            continue
        if rules and node["size"] <= 256 * 1024**2:
            node["yara"] = yara_scan(rules, path)
            for y in node["yara"]:
                if y["rule"] == "timeout":
                    continue
                pts = 60 if y["score"] >= 80 else 25 if y["score"] >= 65 else 8
                node["findings"].append(dict(cat="yara", points=pts, title=f"Правило YARA: {y['rule']}",
                                             explain=y["description"] or "Совпадение с правилом YARA Forge.",
                                             evidence=[f"оценка правила {y['score']}/100", y["author"]]))
        text_like = mime.startswith("text/") or ext in SCRIPT_EXT
        if (is_exec or text_like or ext in OFFICE_EXT or mime in ("application/octet-stream", "application/pdf", "application/x-ms-shortcut")
                or node["parent"] is None) and not mime.startswith(MEDIA_MIME) and node["size"] <= 512 * 1024**2:
            found = iocs.extract(iocs.strings(path))
            node["iocs"] = {k: v for k, v in found["iocs"].items() if v}
            # В документации и настройках (xml, html, справка) слова вроде «Add-MpPreference» — просто текст:
            # там считаем только зашитые токены и вебхуки
            data_text = text_like and ext not in SCRIPT_EXT and not is_exec
            for m in found["markers"]:
                if not data_text or m["title"].startswith("Внутри зашит"):
                    node["findings"].append(dict(m, cat="str-" + m["cat"]))
        if is_pe:
            node["pe"], f = pe_info(path)
            node["findings"] += f
            node["signature"] = signature(path)
            exe_paths.append(path)
        elif is_exec:
            exe_paths.append(path)
        if ext in OFFICE_EXT or "Composite Document" in desc and "MSI" not in desc or "Microsoft Word" in desc or "Microsoft Excel" in desc:
            node["macros"], f = office_macros(path)
            node["findings"] += f
        if mime == "application/pdf":
            node["pdf"], f = pdf_info(path)
            node["findings"] += f
        if ext == ".lnk" or mime == "application/x-ms-shortcut":
            node["findings"].append(dict(cat="lnk", points=10, title="Ярлык Windows (.lnk)",
                                         explain="Ярлыки в архивах часто запускают PowerShell или скачивают вредонос вместо документа.",
                                         evidence=[node["name"]]))
        elif ext in SCRIPT_EXT and node["parent"] is not None and ext not in (".py", ".sh", ".reg", ".url"):
            node["findings"].append(dict(cat="script", points=4, title="Скрипт внутри архива",
                                         explain="Скрипт запускается двойным щелчком, как программа.", evidence=[node["name"]]))
        node["findings"] += name_findings(node["path"] or node["name"], desc, mime)

    prog.step("files", "timeout" if stopped is not None else "done", done=len(nodes), current="",
              note=f"проверено {stopped if stopped is not None else len(nodes)} из {len(nodes)}")
    for path, h in ssdeep(exe_paths[:300]).items():
        for node in nodes:
            if node["disk"] == path:
                node["ssdeep"] = h

    # 3. capa — только «Глубокая»: самые подозрительные исполняемые файлы
    capa_ver = None
    if level != "fast":
        prog.step("capa", "run", note="выбираю программы")
        # Заглушки установщиков (то, что распаковали) одинаковы у всех — смотрим сами программы, крупные и подозрительные первыми
        candidates = [n for n in nodes if n["type"].startswith(("PE32", "ELF")) and n["size"] <= 20 * 1024**2 and "archive" not in n
                      and "$PLUGINSDIR" not in n["path"]]   # стандартные плагины NSIS (System.dll) — не программа автора
        for n in candidates:
            score.discount_signed(n)
        # При равных баллах сначала неподписанные: библиотеки Qt и VLC известны, а программа автора — нет
        candidates.sort(key=lambda n: (-sum(f["points"] for f in n["findings"]),
                                       bool((n.get("signature") or {}).get("valid")), -n["size"]))
        capa_ver = run(["capa", "--version"], timeout=60)[1].strip()
        # capa однопоточный и медленный: три программы параллельно (у воркера 3 ядра), до 4 минут каждая
        left = JOB_DEADLINE - (time.time() - start)
        limit = max(30, min(240, int(left - 60)))
        chosen = candidates[:3]
        if not chosen:
            prog.step("capa", "skip", note="программ для разбора нет")
        else:
            prog.step("capa", "run", done=0, total=len(chosen), limit=limit, current=", ".join(n["name"] for n in chosen),
                      note=f"разбираю {len(chosen)} программы параллельно, до {limit // 60} мин на каждую")
            with ThreadPoolExecutor(3) as pool:
                futures = {pool.submit(capa, Path(n["disk"]), limit): n for n in chosen}
                left_names = [n["name"] for n in chosen]
                for k, fut in enumerate(as_completed(futures), 1):
                    n = futures[fut]
                    n["capa"], f = fut.result()
                    n["findings"] += f
                    left_names.remove(n["name"])
                    if n["capa"].get("error", "").startswith("не успел"):
                        msg = f"capa не успел за {limit // 60} мин для {n['name']} — пропущено"
                        budget.notes.append(msg)
                        prog.note(msg)
                    prog.update("capa", done=k, current=", ".join(left_names))
            timeouts = sum(1 for n in chosen if n["capa"].get("error", "").startswith("не успел"))
            prog.step("capa", "timeout" if timeouts else "done", current="",
                      note=f"разобрано {len(chosen) - timeouts} из {len(chosen)}" + (f", не успел: {timeouts}" if timeouts else ""))

    # 4. Отчёт
    for n in nodes:
        n.pop("disk", None)
        n["findings"].sort(key=lambda f: -f["points"])
    top = nodes[0]
    report = {
        "job": job_id, "name": job["name"], "size": top["size"], "level": level,
        "sha256": top["sha256"], "md5": top["md5"], "sha1": top["sha1"],
        "created": job["created"], "analyzed": time.time(), "duration": round(time.time() - start, 1),
        "tools": {"clamav": clam_ver if clam_ok else None, "yara": f"YARA Forge {'extended' if level != 'fast' else 'core'} {yara_ver}" if rules else None,
                  "capa": capa_ver, "die": "Detect It Easy 4.0", "7zip": "7-Zip 26.06"},
        "limits": budget.notes, "files": nodes,
    }
    score.finalize(report)        # предварительная оценка; API пересчитает с внешними базами
    common.save_report(job_id, report)
    shutil.rmtree(work, ignore_errors=True)
    prog.step("lookup", "run", note="")
    common.set_job(con, job_id, status="lookup", score=report["score"], verdict=report["verdict"])
    log(f"{job_id}: {len(nodes)} файлов, {report['score']} баллов, {report['duration']} с")


def main():
    start_clamd()
    con = common.db()
    con.execute("UPDATE jobs SET status = 'queued' WHERE status = 'running'")   # прерванные перезапуском
    for kind in ("core", "extended"):
        yara_rules(kind)
    while True:
        job = common.claim(con, "queued", "running")
        if not job:
            time.sleep(1)
            continue
        log("задание", job["id"], job["level"], job["name"])
        try:
            analyze(job)
        except Exception:
            log(traceback.format_exc())
            common.set_job(con, job["id"], status="error", error=traceback.format_exc()[-500:], finished=time.time())
            shutil.rmtree(common.WORK / job["id"], ignore_errors=True)


if __name__ == "__main__":
    main()
