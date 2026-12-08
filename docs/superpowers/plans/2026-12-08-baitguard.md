# Baitguard (Linux) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** служба-приманка: поддельные секреты, чужой процесс при открытии — отказ, заморозка, без сети, Telegram; хозяин решает quarantine/delete/release.

**Architecture:** один Python-файл `baitguard.py` (служба + команды), root, systemd. fanotify `FAN_OPEN_PERM` на каждую приманку (метка на inode), второй fanotify-слушатель с `FAN_REPORT_DFID_NAME` на папки приманок — кто удалил/переименовал. Заморозка — cgroup v2, сеть — своя nft-таблица `inet baitguard`.

**Tech Stack:** Python 3.12 только stdlib (ctypes, tomllib, json, subprocess), unittest, nftables, systemd.

**Spec:** `docs/superpowers/specs/2026-12-08-baitguard-design.md`

## Global Constraints

- Без сторонних зависимостей; один файл кода `security/baitguard/baitguard.py`.
- Firewall: только таблица `inet baitguard`; не трогать другие таблицы, VPN `amnezia-awg2`, SSH.
- Приманки вне `~/HomeLab`; содержимое приманок не в git (`security/baitguard/baits/` и `/var/lib/baitguard/` вне репо).
- Сообщения — `~/.local/bin/tg-notify` от имени sparrow (`runuser -u sparrow --`), по-русски, коротко.
- Режим `learn` 7 дней с установки (`learn_until` в состоянии), потом `enforce`.
- Пакетные файлы (`dpkg -S` находит) не удаляются и не переносятся — только процесс.
- Карантин: `/var/lib/baitguard/quarantine/<id>/`, права 000, хранится 30 дней; напоминание о замороженном раз в 24 ч.

## Review Focus

1. Процесс в Docker-контейнере открыл приманку через bind-mount — должен распознаваться контейнер (по cgroup `docker-<id>.scope`), правило белого списка по имени контейнера работает. → тест в Task 2.
2. Процесс завершился до того, как мы прочитали `/proc/<pid>` — ответ всё равно DENY (в enforce), служба не падает. → тест в Task 2.
3. Служба упала/перезапускается — не остаётся «висящих» open(): при старте мы заново ставим метки; таблица nft и замороженные cgroup инцидентов переживают перезапуск. → проверка в Task 5.
4. Сам Baitguard открывает приманки (plant/restore) — себя не ловит (свой pid игнорируется). → тест в Task 3.
5. `release` после того, как процесс уже убит вручную — команда не падает, чистит cgroup и nft-правило. → тест в Task 4.

---

### Task 1: Конфиг и приманки (`plant`)

**Files:** Create `security/baitguard/baitguard.py`, `security/baitguard/baits.toml`, `security/baitguard/allow.toml`, `security/baitguard/tests/test_baits.py`; Modify `.gitignore`.

**Interfaces — Produces:**
- `load_baits(path) -> list[Bait]`, `Bait(path: str, kind: str)`; kind ∈ `ssh_key, aws, gcloud, wallet_seed, env, firefox_logins, bitwarden`.
- `plant(baits, home: str, force=False) -> list[str]` — создаёт недостающие, владелец sparrow, права 600; возвращает созданные пути. Содержимое — `render(kind) -> bytes`, правдоподобное, случайное при каждой установке.
- CLI: `baitguard plant`.

- [ ] Тест: `plant` во временный home создаёт все файлы из baits.toml, права `0o600`, повторный вызов ничего не создаёт и не меняет содержимое; `render("aws")` содержит `aws_access_key_id = AKIA` + 16 символов.
- [ ] `python3 -m unittest security/baitguard/tests/test_baits.py` → FAIL; реализовать; → PASS.
- [ ] Commit.

### Task 2: Кто открыл и можно ли (`identify`, `is_allowed`)

**Files:** Modify `baitguard.py`; Create `tests/test_allow.py`.

**Interfaces — Produces:**
- `Proc(pid:int, exe:str, cmdline:list[str], unit:str|None, container:str|None, uid:int, parents:list[tuple[int,str]])`.
- `identify(pid, proc_root="/proc", docker_names=callable) -> Proc|None` — unit из `/proc/<pid>/cgroup` (`…/<name>.service`), контейнер из `docker-<64hex>.scope` → имя через `docker_names(id)`.
- `is_allowed(proc, rules) -> bool`; правило в allow.toml: `{exe="…", unit="…"}` или `{exe="…", container="…"}`; оба поля должны совпасть; `exe` допускает glob.
- Начальный allow.toml: clamd в контейнере `clamav`, syncthing в контейнере syncthing, files-browser, `claude-rc.service` + node/claude exe, `claude-telegram.service` + node/claude exe, `baitguard.service`.

- [ ] Тесты на поддельном `/proc` в tmp: юнит распознан; контейнер распознан по cgroup и имени; `cat` из юнита `claude-rc.service` с exe `/usr/bin/cat` — НЕ разрешён (правило требует exe claude); pid исчез → `identify` возвращает None.
- [ ] FAIL → реализовать → PASS → Commit.

### Task 3: Слушатель fanotify и решение

**Files:** Modify `baitguard.py`; Create `tests/test_fanotify_root.py` (запускается только от root, иначе skip).

**Interfaces:**
- Consumes: `load_baits`, `identify`, `is_allowed`.
- Produces: `class Watcher(baits, rules, mode, on_catch: Callable[[Proc, Bait], None])` с `.run()`; ответ ядру `FAN_ALLOW`/`FAN_DENY` ≤ 1 с; свой pid и pid детей службы — ALLOW без события.
- `mode == "learn"`: ALLOW + `on_catch` с пометкой learn (не чаще 1 сообщения на exe+юнит в час). `enforce`: DENY + `on_catch`.
- Второй слушатель (`FAN_REPORT_DFID_NAME`, `FAN_DELETE|FAN_MOVED_FROM` на папки приманок): удалили — `plant` за ≤1 с + сообщение с Proc.

- [ ] Root-тест: watcher в потоке, enforce, приманка в tmp; `subprocess.run(["/tmp/…/cat-copy", bait])` → код ≠ 0, `on_catch` вызван с этим exe; при learn — чтение удалось и `on_catch` вызван; открытие самим процессом теста (свой pid в исключениях) проходит.
- [ ] FAIL → реализовать (ctypes `fanotify_init(FAN_CLASS_CONTENT|FAN_CLOEXEC, O_RDONLY)`, `fanotify_mark(FAN_MARK_ADD, FAN_OPEN_PERM, …)`) → PASS → Commit.

### Task 4: Изоляция, улики, команды

**Files:** Modify `baitguard.py`; Create `tests/test_contain_root.py`.

**Interfaces — Produces:**
- `contain(proc, bait) -> str` (id `YYYYMMDD-HHMMSS-<pid>`): все потомки в `/sys/fs/cgroup/baitguard/<id>/`, `cgroup.freeze=1`; nft `table inet baitguard` с правилами `socket cgroupv2 level 2 "baitguard/<id>" drop` в output/input; контейнер → `docker pause` + `docker network disconnect` всех сетей; улики в `/var/lib/baitguard/incidents/<id>/incident.json` (Proc, приманка, sha256 exe и скрипта из cmdline, `/proc/<pid>/fd`, `ss -p`), Telegram.
- CLI: `baitguard list`, `quarantine <id>`, `delete <id>`, `release <id> [--trust]`, `restore <id>`, `tick` (чистка карантина >30 дней, напоминания раз в 24 ч).
- quarantine: SIGKILL группы, файлы (exe и скрипт, если не из пакета и вне `/usr`, `/bin`, `/lib`) → карантин 000; юнит → `systemctl stop+disable`; контейнер → `docker stop`. delete — то же с удалением. release — thaw, удалить nft-правило и cgroup, `--trust` дописывает правило в allow.toml.

- [ ] Root-тест: тестовый процесс `sleep`-скрипт из `/tmp` → `contain` → state `frozen` в cgroup.events, `nft list table inet baitguard` содержит id, `curl` из этой группы не проходит, `ping` хоста проходит; `quarantine` — процесса нет, скрипт в карантине с правами 000; `release` уже убитого — без ошибки, правило nft и cgroup удалены.
- [ ] FAIL → реализовать → PASS → Commit.

### Task 5: Служба, установка, панель

**Files:** Create `security/baitguard/baitguard.service`, `baitguard-tick.timer`/`.service`, `security/baitguard/README.md`; Modify `ansible/install-homelab.yml`, `web/server-monitor/backend/app/insights.py` (+ карточка, как у ClamAV), `MAINTENANCE.md` если нужно.

- [ ] Unit: `Type=simple`, `User=root`, `Restart=always`, `ExecStartPre=baitguard plant`; timer `tick` раз в час.
- [ ] Ansible: копия unit-файлов, enable; `--check` проходит.
- [ ] Insights: `baitguard()` — режим, дата конца обучения, число инцидентов, замороженные сейчас; статус службы.
- [ ] Ручная проверка на сервере: установка → `learn`; `cat ~/.aws/credentials` из моего терминала → сообщение «попался бы»; временно `enforce` → скрипт из `/tmp` пойман, VPN/SSH и сайты работают; `systemctl restart baitguard` — инциденты на месте; ночной ClamAV и Syncthing не пойманы. Вернуть `learn`.
- [ ] Граф, MAINTENANCE.md, commit, push, tg-notify.
