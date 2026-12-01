# privacy-scan: что интернет знает обо мне

Поиск своих данных (ники — Maigret, почты — Holehe, имя/телефон/почта — веб-поиск) и черновики запросов на удаление (GDPR, ст. 17).
Данные о человеке (`seeds.json`, `findings.json`) лежат в `~/.config/homelab/privacy/`, не в git.

    python3 -m venv .venv && .venv/bin/pip install maigret holehe ddgs
    .venv/bin/python scan.py scan [names|emails|phones|usernames]
    .venv/bin/python scan.py report [all]
    .venv/bin/python scan.py mark mine|notmine|removed ID...
    .venv/bin/python scan.py drafts

Формат `seeds.json`: `{"city":"","names":[],"emails":[],"phones":[],"usernames":[]}`.
