#!/usr/bin/env -S bash -c 'exec "$(dirname "$0")/.venv/bin/python" "$0" "$@"'
"""Поиск собственных данных в сети. Данные — вне git: ~/.config/homelab/privacy/.

  scan.py scan [names|emails|phones|usernames]  — искать (по умолчанию всё)
  scan.py report [all]                          — нумерованный список находок (по умолчанию только новые)
  scan.py mark mine|notmine|removed ID...       — отметить находки
  scan.py drafts                                — тексты запросов на удаление для 'mine'
"""
import hashlib, json, re, subprocess, sys, tempfile
from pathlib import Path
from urllib.parse import urlparse

HERE = Path(__file__).parent
BIN = HERE / ".venv/bin"
DATA = Path.home() / ".config/homelab/privacy"
SEEDS, FINDINGS = DATA / "seeds.json", DATA / "findings.json"


def load(p, default):
    return json.loads(p.read_text()) if p.exists() else default


def add(found, source, seed, url, title=""):
    fid = hashlib.sha1(url.encode()).hexdigest()[:6]
    if fid not in found:
        found[fid] = dict(url=url, source=source, seed=seed, title=title, status="new")


def run(cmd, timeout=900):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout
    except subprocess.TimeoutExpired:
        return ""


def scan_usernames(seeds, found):
    for u in seeds.get("usernames", []):
        with tempfile.TemporaryDirectory() as d:
            run([BIN / "maigret", u, "--top-sites", "800", "--timeout", "15", "--no-progressbar",
                 "--no-color", "--no-recursion", "--json", "simple", "--folderoutput", d])
            for f in Path(d).glob("*.json"):
                for site, v in json.loads(f.read_text()).items():
                    if v.get("status", {}).get("status") == "Claimed" and u.lower() in v["url_user"].lower():
                        add(found, "username:" + site, u, v["url_user"])


def scan_emails(seeds, found):
    for e in seeds.get("emails", []):
        out = run([BIN / "holehe", e, "--only-used", "--no-color"])
        for site in re.findall(r"^\[\+\]\s+(\S+)", out, re.M):
            if site == "Email": continue
            add(found, "email-account", e, f"account://{site}/{e}", f"Аккаунт на {site}")


def scan_web(seeds, found, kinds):
    from ddgs import DDGS
    queries = []
    for k in kinds:
        for v in seeds.get(k, []):
            for c in (seeds.get("cities", [""]) if k == "names" else [""]):
                queries.append((v, f'"{v}" {c}'.strip()))
    with DDGS() as d:
        for seed, q in queries:
            try:
                res = d.text(q, max_results=30)
            except Exception as ex:
                print("поиск не удался:", q, ex, file=sys.stderr)
                continue
            key = re.sub(r"\D", "", seed) if re.fullmatch(r"[+\d\s()-]+", seed) else seed.lower()
            for r in res:
                text = f"{r['title']} {r['body']} {r['href']}".lower()
                text = re.sub(r"\D", "", text) if key.isdigit() else text
                if key in text:  # отсекаем выдачу без самой строки
                    add(found, "web", seed, r["href"], r["title"])


def cmd_scan(kinds):
    seeds, found = load(SEEDS, {}), load(FINDINGS, {})
    if not seeds:
        sys.exit(f"Нет {SEEDS}")
    kinds = kinds or ["names", "emails", "phones", "usernames"]
    before = len(found)
    if "usernames" in kinds:
        scan_usernames(seeds, found)
    if "emails" in kinds:
        scan_emails(seeds, found)
    scan_web(seeds, found, kinds)
    FINDINGS.write_text(json.dumps(found, ensure_ascii=False, indent=1))
    print(f"Найдено новых: {len(found) - before}, всего: {len(found)}")


def cmd_report(show_all):
    found = load(FINDINGS, {})
    for fid, f in sorted(found.items(), key=lambda x: (x[1]["source"], x[1]["url"])):
        if show_all or f["status"] == "new":
            print(f"{fid} [{f['status']}] {f['source']} ← {f['seed']}\n    {f['url']}  {f['title'][:70]}")


def cmd_mark(status, ids):
    found = load(FINDINGS, {})
    for i in ids:
        if i in found:
            found[i]["status"] = status
    FINDINGS.write_text(json.dumps(found, ensure_ascii=False, indent=1))


def cmd_drafts():
    seeds, found = load(SEEDS, {}), load(FINDINGS, {})
    me = (seeds.get("names") or ["<имя>"])[0]
    by_host = {}
    for f in found.values():
        if f["status"] == "mine":
            by_host.setdefault(urlparse(f["url"]).netloc, []).append(f)
    for host, items in by_host.items():
        urls = "\n".join(f"- {i['url']}" for i in items)
        print(f"=== {host} ===\nSubject: Erasure request under GDPR Article 17\n\n"
              f"Hello,\n\nI am {me}. Under Article 17 of the GDPR I request erasure of my personal data "
              f"published at:\n{urls}\n\nPlease confirm deletion within one month (Art. 12(3)). "
              f"If you need identity verification, tell me what you require.\n\nRegards,\n{me}\n")


if __name__ == "__main__":
    a = sys.argv[1:] or ["report"]
    if a[0] == "scan": cmd_scan(a[1:])
    elif a[0] == "report": cmd_report(a[1:] == ["all"])
    elif a[0] == "mark": cmd_mark(a[1], a[2:])
    elif a[0] == "drafts": cmd_drafts()
    else: print(__doc__)
