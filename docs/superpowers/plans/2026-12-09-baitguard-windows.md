# Baitguard для Windows — план

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** приманки на игровом ПК с Windows: чужая программа у приманки замораживается и теряет сеть, а хозяин решает её судьбу из окна на ПК или кнопкой в Telegram.

**Architecture:**
- Логика без WinAPI лежит в `bg-core.ps1`: белый список, корень атаки, id, решения, режим, очередь, выбор приманок, текст алерта. Её тестирует Pester на `pwsh` здесь же, на сервере.
- Windows-часть `baitguard.ps1` подключает ядро через dot-source. Она делает SACL и событие 4663, заморозку, брандмауэр, улики, карантин и агент. Здесь проверяется только синтаксис, работа проверяется на ПК.
- Сервер добавляет к osta-bot алерты с кнопками и хранение решений. Отдельный ключ ПК умеет только `bg-alert`, `bg-decisions` и `bg-done`.

**Tech Stack:** PowerShell 5.1 (код для ПК), Pester 5 на pwsh 7 (тесты), Python 3 stdlib + unittest (osta-bot).

**Spec:** `docs/superpowers/specs/2026-12-08-baitguard-windows-design.md`

## Global Constraints
- **Только PowerShell 5.1 и встроенное в Windows.** Запрещены `??`, `?.`, тернарный `? :`, `ConvertFrom-Json -AsHashtable`, `-Parallel`, `using namespace` после кода, `Join-Path` с 3+ аргументами. Тест T3 ловит первые четыре.
- **Пути на ПК:** код в `C:\Program Files\Baitguard\`, данные в `C:\ProgramData\Baitguard\` (`incidents\<id>\incident.json`, `quarantine\<id>\`, `outbox\`, `status.json`, `mode.json`, `allow.json`, `baits.json`, `ssh\id_ed25519`). Запись сюда разрешена только Administrators и SYSTEM.
- **Формат id:** `pc-ГГГГММДД-ччммсс-<pid>`, регулярное выражение `^pc-\d{8}-\d{6}-\d{1,7}$`.
- **Решения:** `quarantine`, `delete`, `release`, `restore`. В Telegram у каждого действия своя кнопка: `🗄 Карантин` / `🗑 Удалить` / `✅ Отпустить`, в callback передаются `bq:<id>` / `bd:<id>` / `br:<id>`.
- **Хосты скриптов** по подписи не разрешаются никогда: `powershell`, `pwsh`, `cmd`, `wscript`, `cscript`, `mshta`, `rundll32`, `regsvr32`, `python`, `pythonw`, `node`.
- **Подъём по цепочке родителей** останавливается на `explorer.exe`, `services.exe`, `svchost.exe`, `wininit.exe`, `steam.exe`, `claude.exe` и на разрешённых программах.
- **Обучение** длится 14 дней. О каждой программе сообщается не чаще раза в час.
- **Опрос решений** раз в 30 с, `status.json` тоже раз в 30 с. Квота карантина 30 дней.
- **Брандмауэр** получает правило только для не системных путей. Системными считаются пути под `C:\Windows\` и хосты скриптов.
- **Сервер:** ключ ПК для Baitguard прописан в `command=".../osta-ssh baitguard",restrict`. В этом режиме разрешены только `bg-alert <id>` (текст из stdin), `bg-decisions` (JSON `{"<id>":"quarantine",...}`) и `bg-done <id>`.

## Review Focus
1. **Вор пишет в `allow.json` или нажимает «Отпустить» от имени пользователя.** Нужны права только для SYSTEM/Administrators, а действия из агента должны идти через UAC. Тест T5 проверяет, что `install.ps1` задаёт ACL. Дальше — ручная проверка на ПК.
2. **Свой процесс ловится на приманке:** Защитник, индексатор или сама служба при проверке приманки. Белый список по пути, служба исключена по собственному PID. Тест T2.
3. **Решение пришло с телефона для неизвестного или уже закрытого id.** Его нужно пропустить и отметить `bg-done`, а не падать. Тест T4.
4. **Сервер недоступен.** Алерт остаётся в `outbox` и уходит позже, причём один раз. Тест T3.
5. **Приманку нельзя класть в папку живой программы или в OneDrive.** Тест T3 через `Test-BaitPlaceable`.

---

### Task 1: osta-bot — алерты Baitguard и решения

**Files:**
- Modify: `tools/osta-bot/osta_bot.py`, `tools/osta-bot/osta-ssh`, `tools/osta-bot/README.md`
- Test: `tools/osta-bot/test_osta_bot.py` (unittest; `osta_bot.STATE` и `osta_bot.api` подменяются)

**Interfaces:**
- Produces:
  - Команды `osta_bot.py bgsend <id>` (stdin → сообщение с тремя кнопками), `bglist` (печатает JSON `{id: action}` нерешённых) и `bgdone <id>`.
  - В `state.json` появляется ключ `"bg": {id: action}`.
  - `handle_click` понимает `b[qdr]:<id>`.
  - `osta-ssh baitguard`: `bg-alert <id>` → `bgsend`, `bg-decisions` → `bglist`, `bg-done <id>` → `bgdone`. Остальное получает exit 2.

- [ ] **Step 1: тесты.**
  - `test_bg_click_records_decision`: клик `bq:pc-20261209-153012-4321` от владельца → `load_state()["bg"] == {"pc-20261209-153012-4321": "quarantine"}`.
  - `test_bg_click_bad_id_rejected`: `bq:../x` → в state ничего, `answerCallbackQuery` с текстом «Нет доступа».
  - `test_bg_click_other_user_rejected`.
  - `test_bglist_and_done`: после двух решений `bglist` печатает оба; `bgdone <id>` убирает одно.
  - `test_bgsend_rejects_bad_id`: `SystemExit`.
  - `test_osta_ssh_baitguard_mode` (через subprocess с `SSH_ORIGINAL_COMMAND`): `list` → exit 2, `bg-done bad` → exit 2.
- [ ] **Step 2:** `python3 -m unittest tools/osta-bot/test_osta_bot.py` → FAIL.
- [ ] **Step 3: реализация.**
  - `BG_ID = r"pc-\d{8}-\d{6}-\d{1,7}"`, `BG_ACT = {"q":"quarantine","d":"delete","r":"release"}`.
  - Подпись выбора в сообщении: «🗄 В карантин» / «🗑 Удалить» / «✅ Отпустить».
  - `load_state` возвращает `bg: {}`, если ключа нет.
  - Новое решение по тому же id заменяет старое.
- [ ] **Step 4:** тесты → PASS. Старые команды `send`/`list` работают как раньше.
- [ ] **Step 5:** commit `osta-bot: алерты Baitguard с кнопками и решения для ПК`.

### Task 2: ядро — белый список и корень атаки

**Files:**
- Create: `security/baitguard/windows/bg-core.ps1`, `security/baitguard/windows/allow.json`
- Test: `security/baitguard/windows/tests/core.Tests.ps1`
- Подготовка: поставить pwsh и Pester 5 для пользователя (`snap install powershell --classic`, `Install-Module Pester -Scope CurrentUser -MinimumVersion 5 -Force`).

**Interfaces:**
- Produces:
  - Процесс — это hashtable `@{Pid=[int]; ParentPid=[int]; Name='x.exe'; Path='C:\..'; Signer='CN-строка или $null'; CommandLine=''}`.
  - Правила — `$rules = Get-Content allow.json | ConvertFrom-Json`, поля `signers` (подстроки издателя, `-like "*$s*"`) и `paths` (шаблоны `-like`, регистр не важен).
  - `Test-Allowed $proc $rules -> [bool]`.
  - `Test-ScriptHost $proc -> [bool]`: имя без `.exe` входит в список хостов.
  - `Get-AttackRoot $chain $rules -> [array]`. `$chain[0]` — пойманный, дальше родители по порядку. Возвращает процессы, которые надо заморозить: пойманный и родителей до первого стоп-процесса, первого разрешённого или первого подписанного не-хоста. Если цепочка пуста, возвращает `@()`.

- [ ] **Step 1: тесты.**
  - Подписанный `Google LLC` chrome.exe → allowed.
  - `powershell.exe` с подписью Microsoft → НЕ allowed.
  - Путь `C:\Program Files\Windows Defender\MsMpEng.exe` → allowed по `paths`.
  - Неподписанный `C:\Users\u\AppData\Local\Temp\x.exe` → не allowed.
  - Корень атаки:
    - цепочка [stealer.exe (без подписи), cmd.exe, explorer.exe] → [stealer, cmd];
    - [stealer, steam.exe] → [stealer];
    - [stealer, python.exe, cheat.exe (без подписи), explorer] → три процесса;
    - [stealer, chrome (подписан Google)] → [stealer].
- [ ] **Step 2:** `pwsh -NoProfile -Command "Invoke-Pester security/baitguard/windows/tests -Output Detailed"` → FAIL.
- [ ] **Step 3: реализация.**
  - В `allow.json` подписи: Microsoft Windows, Microsoft Corporation, Google LLC, Valve, Discord Inc., Mozilla Corporation, NVIDIA Corporation, Advanced Micro Devices, Anthropic, Epic Games, Riot Games, Electronic Arts, Ubisoft, Telegram FZ-LLC.
  - Пути в `allow.json`: Защитник `C:\ProgramData\Microsoft\Windows Defender\Platform\*`, `C:\Program Files\Windows Defender\*`, `C:\Windows\explorer.exe`, `C:\Windows\System32\SearchProtocolHost.exe`, `C:\Windows\System32\SearchIndexer.exe`, `*\Microsoft\OneDrive\*`.
- [ ] **Step 4:** тесты → PASS.
- [ ] **Step 5:** commit.

### Task 3: ядро — id, режим, решения, очередь, приманки, текст

**Files:**
- Modify: `security/baitguard/windows/bg-core.ps1`
- Create: `security/baitguard/windows/baits.json`
- Test: `security/baitguard/windows/tests/core.Tests.ps1`

**Interfaces:**
- Produces:
  - `New-IncidentId [datetime]$t [int]$procId -> 'pc-20261209-153012-4321'`.
  - `Test-IncidentId [string] -> [bool]`.
  - `Get-Mode $modeFile [datetime]$now -> 'learn'|'enforce'`. Файл: `{"mode":"learn","until":"2026-12-23T15:00:00"}`. По истечении `until` режим становится `enforce`. Если файла нет, режим `enforce`.
  - `Set-Mode $modeFile 'learn'|'enforce' [int]$days`.
  - `ConvertFrom-Decisions [string]$json -> [array] of @{Id;Action}`. Пропускает плохие id и действия; на битый JSON возвращает `@()`.
  - `Add-Outbox $dir $id $text`. Пишет `<dir>\<id>.txt`; если файл уже есть, не дублирует.
  - `Send-Outbox $dir [scriptblock]$send -> [int]` отправлено. `$send` получает `($id,$text)` и возвращает `$true`, если ушло; тогда файл удаляется. Если `$send` вернул `$false` или бросил исключение, файл остаётся.
  - `Test-BaitPlaceable $bait $envmap -> [bool]`:
    - `$bait` — запись из `baits.json`: `{"path":"%APPDATA%\\Exodus\\exodus.wallet\\passphrase.json","kind":"exodus","skip_if":"%APPDATA%\\Exodus\\exodus.wallet"}`;
    - `$envmap` — hashtable переменных (APPDATA, LOCALAPPDATA, USERPROFILE, OneDrive);
    - `false`, если `skip_if` существует или путь лежит под `OneDrive`.
  - `Expand-BaitPath $path $envmap -> [string]`.
  - `Get-BaitContent $kind -> [string]` (содержимое-подделка). Виды:
    - `ssh`, `chrome-login`, `cookies`, `metamask`, `discord`, `exodus`, `electrum`, `filezilla`, `passwords`;
    - SQLite-файлы делать не надо: достаточно похожего текста, вор всё равно прочитает и попадётся.
  - `Format-Alert $incident $mode -> [string]`. Текст на русском. Первая строка `🪤 Baitguard (ПК): <имя> открыл приманку <файл>`; дальше путь, подпись, родители, «Заморожено: N», id. В режиме обучения первая строка: «🪤 Baitguard (ПК, обучение): попался бы <имя>».
  - `Test-LearnReportDue $stateHash $path [datetime]$now -> [bool]`: не чаще раза в час на путь.

- [ ] **Step 1: тесты** на каждую функцию:
  - id-круг: `New-IncidentId` → `Test-IncidentId` = true; `pc-1` = false.
  - Режим: learn до `until` → learn; после → enforce; нет файла → enforce; `Set-Mode learn 14` → until ≈ now+14d.
  - Решения: `'{"pc-20261209-153012-1":"delete","bad":"delete","pc-20261209-153012-2":"format"}'` → только одно; `'not json'` → пусто.
  - Очередь: sender падает → файл остался, 0; sender ок → 1, файла нет; повторный `Add-Outbox` того же id → один файл.
  - Приманки: `skip_if` существует → false; путь под OneDrive → false; иначе true; `%APPDATA%` раскрывается.
  - Алерт: содержит имя, id, «обучение» в learn.
  - Частота: второй раз в течение часа → false; через 61 мин → true.
  - Синтаксис 5.1: ни один `*.ps1` в `windows/` не содержит `-AsHashtable`, ` ?? `, `?.` или тернарный `) ? `.
- [ ] **Step 2:** FAIL.
- [ ] **Step 3:** реализация. `baits.json` — 9 приманок из спеки, Chrome и Edge, профиль `Profile 23`; MetaMask id `nkbihfbeogaeaoehlefnkodbefgpgknn`.
- [ ] **Step 4:** PASS.
- [ ] **Step 5:** commit.

### Task 4: служба `baitguard.ps1` (Windows-часть)

**Files:**
- Create: `security/baitguard/windows/baitguard.ps1`
- Test: `security/baitguard/windows/tests/scripts.Tests.ps1` (все `*.ps1` разбираются `Parser::ParseFile` без ошибок; `baitguard.ps1` dot-source-ит `bg-core.ps1` из `$PSScriptRoot`)

**Interfaces:**
- Consumes: всё из задач 2–3.
- Produces: `baitguard.ps1 <команда>`:
  - `run` — служба;
  - `plant` — разложить приманки, поставить SACL, включить аудит;
  - `mode learn|enforce [-Days N]`;
  - `list`;
  - `quarantine|delete|release|restore <id> [-Trust]`;
  - `agent` — окно для пользователя;
  - `test-thief` — безопасный тест: копия `findstr.exe` в `%TEMP%\bg-thief.exe` читает приманку.

Как устроено (решения, которые исполнитель не угадает):
- **Аудит.** `auditpol /set /subcategory:"{0CCE921D-69AE-11D9-BED3-505054503030}" /success:enable` — «Файловая система», по GUID, чтобы не зависеть от языка Windows. SACL на каждый файл-приманку: `Everyone`, `ReadData`, `Success`.
- **Слежение.** `System.Diagnostics.Eventing.Reader.EventLogWatcher` на запрос `*[System[EventID=4663]]` в журнале `Security`. Из события берутся `ObjectName`, `ProcessId` (hex) и `ProcessName`. Обрабатываются только пути из списка приманок.
- **Данные процесса.** `Get-CimInstance Win32_Process` даёт `ParentProcessId`, `CommandLine` и `ExecutablePath`. Подпись: `Get-AuthenticodeSignature`, поле `SignerCertificate.Subject`, только при `Status -eq 'Valid'`.
- **Заморозка.** `Add-Type` с `ntdll!NtSuspendProcess` / `NtResumeProcess` и `OpenProcess(PROCESS_SUSPEND_RESUME=0x0800)`. Потомки берутся по `ParentProcessId` рекурсивно.
- **Сеть.** `New-NetFirewallRule -DisplayName "Baitguard <id>" -Program <path> -Action Block`, по одному правилу Outbound и Inbound, только для не системных путей. Плюс `Get-NetTCPConnection -OwningProcess` — в улики.
- **Сам себя не ловит.** События со своим PID (`$PID`) пропускаются.
- **Самопроверка раз в 30 с.**
  - Приманка пропала или изменилась (хэш из `plant`) — положить заново и сообщить.
  - `Send-Outbox` через `ssh.exe -i C:\ProgramData\Baitguard\ssh\id_ed25519 -o BatchMode=yes -o ConnectTimeout=10 sparrow@spalab.duckdns.org bg-alert <id>`.
  - `bg-decisions` → выполнить → `bg-done <id>`.
  - Записать `status.json`.
- **Карантин.**
  - Убить дерево процессов.
  - Перенести файлы: exe, если он не под `C:\Windows\` и не подписан разрешённым издателем, и скрипт из командной строки хоста.
  - Папка `quarantine\<id>\` получает ACL только для SYSTEM. Рядом `files.json` с исходными путями.
  - Автозапуски (`HKCU/HKLM\...\Run`, `Get-ScheduledTask`, где встречается путь) идут в отчёт.
  - Удаление старше 30 дней — в той же 30-секундной проверке.
- **`release`** — разморозить и убрать правила `Baitguard <id>`. С `-Trust` добавить путь в `allow.json`.
- **Кто выполняет решение.** Решение из агента приходит процессом с повышением прав и выполняется сразу. Служба замечает, что статус в `incident.json` уже `done`, и шлёт `bg-done`.

- [ ] **Step 1:** тест разбора скриптов → FAIL (файла нет).
- [ ] **Step 2:** написать `baitguard.ps1` по описанию выше.
- [ ] **Step 3:** весь Pester → PASS.
- [ ] **Step 4:** commit.

### Task 5: агент, установка, документация, сервер

**Files:**
- Create: `security/baitguard/windows/install.ps1`, `uninstall.ps1`, `README.md`
- Modify: `security/baitguard/README.md` (ссылка на Windows), `CLAUDE.md` (строка `security/`), `tools/osta-bot/README.md`
- Test: `scripts.Tests.ps1` дополняется: `install.ps1` содержит `SetAccessRuleProtection` и регистрирует два задания — `Baitguard` и `Baitguard-Agent`.

Как устроено:
- **Агент** (`baitguard.ps1 agent`, задание при входе пользователя, без повышения прав).
  - Каждые 5 с смотрит `incidents\*\incident.json` со статусом `frozen`, которые ещё не показаны. Показанные id хранятся в `%LOCALAPPDATA%\Baitguard\seen.txt`.
  - Окно WinForms поверх всех окон: текст `Format-Alert` и кнопки «В карантин / Удалить / Отпустить / Позже».
  - Кнопка запускает `Start-Process powershell -Verb RunAs -ArgumentList '-NoProfile','-File',"$PSScriptRoot\baitguard.ps1",<действие>,<id>`.
- **`install.ps1`** (запуск от администратора).
  - Копирует файлы в `Program Files\Baitguard` и json в `ProgramData\Baitguard`. ACL обеих папок: наследование выключено, SYSTEM и Administrators — FullControl, Users — ReadAndExecute.
  - Создаёт ключ `ssh-keygen -t ed25519 -N '""' -f ...\ssh\id_ed25519` и выставляет ACL только для SYSTEM. Печатает публичный ключ со строкой для сервера: `command="/home/sparrow/HomeLab/tools/osta-bot/osta-ssh baitguard",restrict <ключ> gaming-pc baitguard`.
  - Добавляет `known_hosts` сервера: `ssh-keyscan` в файл службы.
  - Регистрирует задания `Baitguard` (SYSTEM, при загрузке, перезапуск при сбое каждую минуту, без лимита времени) и `Baitguard-Agent` (при входе, интерактивно).
  - Вызывает `plant` и `mode learn -Days 14`.
- **`uninstall.ps1`** — снять задания, правила `Baitguard *`, SACL и приманки (по списку из `plant`); данные оставить.
- **README:** установка, проверка из спеки, команды, как добавить ключ на сервер.

- [ ] **Step 1:** тест → FAIL.
- [ ] **Step 2:** написать `install.ps1`, `uninstall.ps1`, агента и README.
- [ ] **Step 3:** весь Pester + unittest osta-bot → PASS.
- [ ] **Step 4:** перезапустить `osta-bot.service`. Проверка вживую: `osta_bot.py bgsend pc-20261209-000000-1 <<< "тест"` даёт сообщение с тремя кнопками в Telegram, затем `bglist`/`bgdone`.
- [ ] **Step 5:** MAINTENANCE: commit + push, граф.
