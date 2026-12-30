"""Оценка 0–100 и вердикт. Решают только правила: никакой текст из файла на вердикт не влияет.

Находки одного вида из разных файлов складываются в одну причину (берётся самый высокий балл),
у каждой категории свой потолок — тысяча одинаковых строк не превращается в «Опасно».
"""
CAPS = {"clamav": 100, "clamav-pua": 40, "lookup-ioc": 80, "lookup-low": 20, "yara": 80, "lookup": 100, "capa": 60, "pe-api": 30, "packed": 12,
        "macro": 40, "pdf": 35, "name": 30, "encrypted": 15, "bomb": 40, "lnk": 10, "script": 8, "combo": 30}
STR_CAP, STR_TOTAL_CAP = 40, 70
DATA_CATS = {"str-browser", "str-telegram", "str-discord", "str-wallet", "str-steam", "str-creds"}

VERDICTS = {
    "danger": ("Опасно", "Найдены явные признаки вредоносной программы. Не запускайте и не устанавливайте."),
    "suspicious": ("Подозрительно", "Есть признаки, которые часто встречаются у вредоносов. Запускать только если вы уверены в источнике."),
    "unknown": ("Нет данных", "Локальные проверки ничего опасного не нашли, но эту программу не знают ни базы, ни подпись "
                              "разработчика. Полной уверенности нет — для неизвестной программы стоит сделать глубокую проверку."),
    "clean": ("Чисто", "Ничего опасного не найдено."),
}


# Слабые признаки: так умеют и вредоносы, и обычные библиотеки (Qt, VLC, Python)
WEAK_CATS = {"capa", "pe-api", "packed", "str-antivm"}
WEAK_MAX = 10


def discount_signed(node):
    """У файла с верной подписью разработчика слабые признаки остаются в отчёте, но баллов не дают.

    Подпись не оправдывает сильные находки (вирус по ClamAV, YARA, кража паролей, кейлоггер по capa…):
    сертификаты крадут, поэтому их баллы не меняются.
    """
    sig = node.get("signature") or {}
    if not sig.get("valid"):
        return
    for f in node["findings"]:
        weak = f["cat"] in WEAK_CATS and f["points"] <= WEAK_MAX
        packer = f["cat"] == "clamav-pua" and (node.get("clamav") or "").startswith("PUA.Win.Packer.")
        if (weak or packer) and f["points"]:
            f["points"] = 0
            f["signed"] = sig.get("signer") or "разработчик"


def drop_inherited_pua(nodes):
    """ClamAV смотрит и внутрь архивов: метка «нежелательная» на архиве — та же, что на файле внутри.

    Оставляем её только у самого файла, иначе одна находка считается дважды.
    """
    by_id = {n["id"]: n for n in nodes}
    inside = {}
    for n in nodes:
        parent = by_id.get(n["parent"])
        while parent and n.get("clamav"):
            inside.setdefault(parent["id"], set()).add(n["clamav"])
            parent = by_id.get(parent["parent"])
    for n in nodes:
        if n.get("clamav") in inside.get(n["id"], ()):
            n["findings"] = [f for f in n["findings"] if f["cat"] != "clamav-pua"]


def _reasons(report):
    merged = {}
    for n in report["files"]:
        where = n["path"] or n["name"]
        for f in n["findings"]:
            if f["cat"] == "str-browser" and len(f.get("evidence", [])) < 2:
                continue                       # одна строка «Login Data» бывает у кого угодно
            key = (f["cat"], f["title"])
            r = merged.get(key)
            if not r:
                merged[key] = r = dict(f, files=[], evidence=list(f.get("evidence", [])))
            r["points"] = max(r["points"], f["points"])
            if where not in r["files"]:
                r["files"].append(where)
            for e in f.get("evidence", []):
                if e and e not in r["evidence"] and len(r["evidence"]) < 8:
                    r["evidence"].append(e)
    for r in merged.values():
        signer = r.pop("signed", None)
        if signer and not r["points"]:
            r["explain"] += f" В оценку не вошло: файл подписан разработчиком ({signer}), подпись верна."
    return list(merged.values())


def _lookup_reasons(report):
    out, trusted = [], []
    lk = report.get("lookups") or {}
    top = report["sha256"]
    for sha, mb in (lk.get("malwarebazaar") or {}).items():
        if mb.get("found"):
            out.append(dict(cat="lookup", points=100, title=f"MalwareBazaar: известный вредонос {mb.get('signature') or ''}".strip(),
                            explain="Хэш файла есть в базе вредоносов abuse.ch. Это точное совпадение с уже пойманным образцом.",
                            evidence=[x for x in (mb.get("signature"), ", ".join(mb.get("tags") or [])[:80], mb.get("first_seen")) if x],
                            files=[_name(report, sha)]))
    for sha, vt in (lk.get("virustotal") or {}).items():
        if not vt.get("found"):
            continue
        mal, total = vt.get("malicious", 0), vt.get("total", 0)
        if mal >= 5:
            out.append(dict(cat="lookup", points=90, title=f"VirusTotal: опасным считают {mal} из {total} антивирусов",
                            explain="Много независимых антивирусов уже знают этот файл как вредоносный.",
                            evidence=[vt.get("label") or ""], files=[_name(report, sha)]))
        elif mal >= 1:
            out.append(dict(cat="lookup-low", points=20, title=f"VirusTotal: опасным считают {mal} из {total} антивирусов",
                            explain="Срабатывают единичные антивирусы. Бывает ложной тревогой у малоизвестных программ.",
                            evidence=[vt.get("label") or ""], files=[_name(report, sha)]))
        elif sha == top and total >= 20:
            trusted.append(f"VirusTotal знает файл: 0 из {total} антивирусов считают его опасным")
    for kind, title in (("threatfox", "ThreatFox"), ("urlhaus", "URLhaus")):
        for ioc, x in (lk.get(kind) or {}).items():
            out.append(dict(cat="lookup-ioc", points=60, title=f"Адрес из файла известен в {title} как вредоносный",
                            explain="Программа обращается к адресу, который уже числится в базе серверов вредоносов abuse.ch "
                                    "(серверы управления, раздача заражённых файлов).",
                            evidence=[ioc, x.get("malware") or x.get("threat") or "", ", ".join(x.get("tags") or [])],
                            files=[]))
    circl = (lk.get("circl") or {}).get(top)
    if circl:
        trusted.append(f"Файл есть в базе известных чистых файлов CIRCL ({circl})")
    return out, trusted


def _name(report, sha):
    for n in report["files"]:
        if n.get("sha256") == sha:
            return n["path"] or n["name"]
    return sha[:12]


def finalize(report):
    drop_inherited_pua(report["files"])
    for n in report["files"]:
        discount_signed(n)
    reasons = _reasons(report)
    lookups, trusted = _lookup_reasons(report)
    reasons += lookups

    cats = {r["cat"] for r in reasons}
    has_exfil = "str-exfil" in cats or any(n.get("iocs", {}).get(k) for n in report["files"] for k in ("telegram_tokens", "discord_webhooks"))
    if cats & DATA_CATS and has_exfil:
        reasons.append(dict(cat="combo", points=30, title="Ищет ваши данные и знает, куда их отправить",
                            explain="В одной проверке и пути к паролям или сессиям, и канал отправки (Telegram-бот, "
                                    "вебхук, файлообменник). Такое сочетание — почерк стилера.",
                            evidence=sorted(c.replace("str-", "") for c in cats & DATA_CATS), files=[]))

    total, by_cat = 0, {}
    for r in sorted(reasons, key=lambda r: -r["points"]):
        cap = STR_CAP if r["cat"].startswith("str-") else CAPS.get(r["cat"], 30)
        used = by_cat.get(r["cat"], 0)
        r["counted"] = max(0, min(r["points"], cap - used))
        by_cat[r["cat"]] = used + r["counted"]
    str_sum = sum(v for k, v in by_cat.items() if k.startswith("str-"))
    total = sum(v for k, v in by_cat.items() if not k.startswith("str-")) + min(str_sum, STR_TOTAL_CAP)

    top = report["files"][0]
    sig = top.get("signature") or {}
    if sig.get("valid"):
        trusted.append(f"Подписан разработчиком: {sig.get('signer')}")
    hard = any(r["cat"] in ("clamav", "lookup") and r["points"] >= 90 for r in reasons) or \
        any(r["cat"] == "lookup-ioc" for r in reasons) or \
        any(r["cat"] == "yara" and r["points"] >= 60 for r in reasons)
    if trusted and not hard:
        total -= 20
    score = max(0, min(100, total))
    if hard:
        score = max(score, 85)

    executable = any(n["type"].startswith(("PE32", "MS-DOS", "ELF", "Mach-O")) or n.get("macros") or
                     n["name"].lower().endswith((".ps1", ".bat", ".cmd", ".vbs", ".js", ".hta", ".lnk", ".jar", ".msi"))
                     for n in report["files"])
    if hard or score >= 70:
        verdict = "danger"
    elif score >= 30:
        verdict = "suspicious"
    elif executable and not trusted:
        verdict = "unknown"
    else:
        verdict = "clean"

    reasons.sort(key=lambda r: (-r["points"], r["title"]))
    report.update(score=score, verdict=verdict, verdict_title=VERDICTS[verdict][0], verdict_text=VERDICTS[verdict][1],
                  reasons=reasons, trusted=trusted, iocs=_iocs(report))
    return report


def _iocs(report):
    agg = {}
    for n in report["files"]:
        for k, vals in (n.get("iocs") or {}).items():
            for v in vals:
                agg.setdefault(k, {}).setdefault(v, []).append(n["path"] or n["name"])
    return {k: [{"value": v, "files": f[:5]} for v, f in sorted(d.items())][:200] for k, d in agg.items()}
