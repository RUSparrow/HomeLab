# Граф :8083 — два слоя потоков. План реализации

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** вместо постоянных точек на всех связях — цепочки вызовов (янтарь) и маршруты между сервисами (холодный цвет) в своём ритме.

**Architecture:** чистая логика — в новом ES-модуле `web/graph/js/flows.js` (без DOM и без графа, тестируется `node --test`). `app.js` подмешивает слой сервисов в данные в `prepare()` и запускает планировщики, которые зовут `graph.emitParticle(link)`. Маршруты — в `web/graph/data/services.json`.

**Tech Stack:** vanilla JS (ES-модули), 3d-force-graph 1.73.4 (`emitParticle`), `node --test`, Playwright для скриншота.

**Spec:** `docs/superpowers/specs/2026-11-28-graph-flows-design.md`

## Global Constraints
- Палитра Amnezia: функции — янтарь `#fbb26a` (как сейчас); сервисы — холодный `#9fe3ff`, частица крупнее (ширина 3 против 1.6).
- Одновременно не больше 6 цепочек функций; новая — раз в ~1,5 с; ветвление ≤ 2; глубина ≤ 6.
- «Поток» выключает оба слоя; при `prefers-reduced-motion` выключено по умолчанию.
- Узлы-сервисы: id `svc:<id>`, переживают перезагрузку graph.json (8 с).
- Новых библиотек не добавляем. Отступление от дизайна: формы узлов не будет (нет THREE). Сервис выделяется размером, цветом и постоянной подписью.

## Review Focus
1. Перезагрузка graph.json посреди цепочки: таймер шлёт частицу по связи, которой уже нет, — не должно падать (ищем связь заново по id концов).
2. Вкладка в фоне: таймеры копятся и потом «выстреливают» пачкой — в `document.hidden` не запускать новое.
3. Маршрут в services.json ссылается на несуществующий сервис — пропустить с `console.warn`, страница работает.
4. Цикл вызовов (A→B→A) — цепочка не ходит по кругу: узел в цепочке посещается один раз.
5. Телефон: слой не должен тормозить — лимит цепочек соблюдается и при большом числе точек входа.

---

### Task 1: Логика потоков `flows.js` + тесты

**Files:**
- Create: `web/graph/js/flows.js`
- Test: `web/graph/tests/flows.test.mjs`

**Interfaces — Produces:**
- `CALL_RELATIONS = new Set(["calls", "indirect_call"])`
- `entryPoints(links) -> string[]` — id узлов, у которых есть исходящие call-связи и нет входящих (концы — строки или объекты с `.id`).
- `callIndex(links) -> Map<string, link[]>` — исходящие call-связи по id источника.
- `nextHops(nodeId, index, visited:Set, rnd=Math.random) -> link[]` — до 2 случайных исходящих связей, цель которых не в `visited`.
- `buildServiceLayer(spec, codeNodes) -> { nodes, links, warnings:string[] }` — узлы `{id:"svc:"+s.id, label, service:true, about, source_file: s.dir||""}`; связи маршрутов `{source:"svc:from", target:"svc:to", relation:"route", what, every, wave}`; якорные `{relation:"anchor"}` к узлу кода с наибольшим `_deg` среди `source_file.startsWith(dir+"/")`, если `dir` задан и такой есть.
- `nextDelay(every, rnd=Math.random) -> ms` — число секунд → `every*1000`; `[min,max]` → случайно в диапазоне.

- [ ] **Step 1: тесты** (`node:test`, `assert`):
  - `entryPoints`: связи a→b, b→c (calls), x→a (imports) → `["a"]`; цикл a→b, b→a → `[]`.
  - `nextHops`: у a три цели → возвращает ≤ 2; цель в `visited` не возвращается; нет исходящих → `[]`.
  - `buildServiceLayer`: маршрут к неизвестному сервису → нет в `links`, есть 1 строка в `warnings`; якорь выбирает узел с большим `_deg` в папке `dir`; без `dir` — якоря нет.
  - `nextDelay(15)` = 15000; `nextDelay([3,10], () => 0.5)` = 6500.
- [ ] **Step 2:** `node --test web/graph/tests/` → FAIL (модуля нет).
- [ ] **Step 3:** реализовать `flows.js`.
- [ ] **Step 4:** `node --test web/graph/tests/` → все PASS.
- [ ] **Step 5:** коммит.

### Task 2: Маршруты `services.json`

**Files:** Create `web/graph/data/services.json`

Формат: `{ "services":[{id,label,dir?,about}], "routes":[{from,to,what,every,wave?}] }`. Сервисы и маршруты — из дизайна (шлюз, Server Monitor, deploy-agent, Docker, PriceFinder API/бот, PostgreSQL, проверка текста, LanguageTool, Prometheus, node/smartctl/fail2ban/fail2ban-detail/cadvisor-экспортёры, Alloy, Loki, Grafana, ClamAV, AutoDealFinder, ss.com, Telegram, graphify-watch, этот граф, сайты визитки и грузоперевозок). Экспортёры → Prometheus: `every: 15, wave: "scrape"`; Grafana: `every: 30`; Alloy → Loki: `every: [1,3]`; шлюз → сайты: `every: [3,12]`; остальное: `[5,20]`.

- [ ] **Step 1:** файл; проверка `node -e` с `buildServiceLayer` на реальном graph.json → `warnings` пуст.
- [ ] **Step 2:** коммит.

### Task 3: Подключение в `app.js`, легенда, проверка в браузере

**Files:** Modify `web/graph/js/app.js`, `web/graph/index.html` (подпись слоёв, `?v=` у скриптов), `web/graph/css/style.css`, `MAINTENANCE.md`.

- `prepare()` добавляет слой сервисов (spec грузится один раз до первого `load()`; при ошибке — без слоя).
- Частицы: `linkDirectionalParticles` — только у выбранного/наведённого узла (как сейчас), иначе 0. Цвет/ширина/скорость по связи: `route` → `#9fe3ff`/3/0.012; иначе `#fbb26a`/1.6/0.02. Связи `anchor` невидимы (`linkVisibility`), длина 12. Связи `route` видны всегда: `rgba(159,227,255,0.35)`.
- Цепочки: `setInterval` 1500 мс; если `flowOn && !document.hidden && active < 6` — старт со случайной точки входа; шаг: `emitParticle`, через 800 мс — `nextHops` для цели. Связь берётся из актуального `graph.graphData()` по id.
- Маршруты: для каждого свой `setTimeout(nextDelay(every))`; маршруты с одинаковым `wave` стреляют вместе.
- Узлы-сервисы: `nodeVal` 14, цвет `#9fe3ff`; подписи сервисов в слое подписей видны всегда (не только при «Подписи»). `legendKey` → «Сервисы». В карточке: вид «Сервис», вместо файла — `about`; `RELATION.route = "шлёт данные"`.
- Легенда: под переключателем — две строки «● функции — вызовы в коде», «● сервисы — сеть между контейнерами».
- MAINTENANCE.md, «Новый Docker-сервис»: пункт «маршруты → `web/graph/data/services.json`».

- [ ] **Step 1:** реализовать.
- [ ] **Step 2:** `node --test web/graph/tests/` → PASS; открыть :8083 в Playwright, 12 с подождать, ошибок в консоли нет, скриншот (десктоп и телефон).
- [ ] **Step 3:** коммит, пуш, граф пересобрать.
