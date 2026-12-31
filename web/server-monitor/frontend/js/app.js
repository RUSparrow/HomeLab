"use strict";

/* =========================================================
   Server Monitor — фронтенд
   ========================================================= */

const REFRESH_INTERVAL = 5000;
const IDLE_REFRESH = 15000;   // вкладка открыта, но минуту без действий — реже
const IDLE_AFTER = 60000;
const HISTORY_REFRESH = 30000;
const RANGE_LABELS = { "1h": "1 ч", "6h": "6 ч", "24h": "24 ч" };
const API_HEADERS = { "X-Requested-With": "server-monitor" };

const $ = (id) => document.getElementById(id);
let lastData = null;

const state = {
  history: null,             // ответ /api/history
  range: "1h",
  historyTimer: null,
  serverIp: "",
  expanded: new Set(),      // раскрытые стеки
  busy: new Set(),          // стеки, для которых идёт запрос
  pending: new Map(),       // ожидание целевого состояния после команды
  stackOrder: "",
  lastOk: null,
  timer: null,
  inFlight: false,
};

/* ---------- Форматирование ---------- */

const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (ch) => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
}[ch]));

function fmtBytes(bytes) {
  const units = ["Б", "КБ", "МБ", "ГБ", "ТБ"];
  let value = Number(bytes) || 0;
  let i = 0;
  while (value >= 1024 && i < units.length - 1) {
    value /= 1024;
    i += 1;
  }
  const digits = i === 0 ? 0 : value >= 100 ? 0 : 1;
  return `${value.toFixed(digits).replace(".", ",")} ${units[i]}`;
}

/** Склонение: plural(1, ["работает", "работают", "работают"]). */
function plural(n, forms) {
  const a = Math.abs(n) % 100;
  const b = a % 10;
  if (a > 10 && a < 20) return forms[2];
  if (b > 1 && b < 5) return forms[1];
  if (b === 1) return forms[0];
  return forms[2];
}

function fmtNumber(value, digits = 1) {
  return Number(value).toFixed(digits).replace(".", ",");
}

/** «78 д 13 ч», «5 ч 12 мин», «3 мин» — две старшие единицы. */
function fmtDuration(seconds) {
  let s = Math.max(0, Math.floor(Number(seconds) || 0));
  if (!s) return "—";
  const parts = [];
  const units = [[86400, "д"], [3600, "ч"], [60, "мин"], [1, "с"]];
  for (const [size, label] of units) {
    if (s >= size) {
      parts.push(`${Math.floor(s / size)} ${label}`);
      s %= size;
    }
    if (parts.length === 2) break;
  }
  return parts.join(" ");
}

function fmtAgo(unixSeconds) {
  if (!unixSeconds) return "никогда";
  const diff = Math.max(0, Math.floor(Date.now() / 1000 - unixSeconds));
  if (diff < 60) return "только что";
  return `${fmtDuration(diff)} назад`;
}

function fmtDate(date) {
  return date.toLocaleString("ru-RU", { day: "numeric", month: "long", hour: "2-digit", minute: "2-digit" });
}

/** Ссылки строятся бэкендом от LAN-адреса; подставляем адрес, по которому открыта панель. */
function localizeUrl(url) {
  if (!url || !state.serverIp) return url;
  try {
    const parsed = new URL(url);
    if (parsed.hostname === state.serverIp && location.hostname) {
      parsed.hostname = location.hostname;
    }
    return parsed.toString().replace(/\/$/, "");
  } catch {
    return url;
  }
}

function level(percent, warn, crit) {
  if (percent >= crit) return "lvl-crit";
  if (percent >= warn) return "lvl-warn";
  return "lvl-ok";
}

function setLevel(card, cls) {
  card.classList.remove("lvl-ok", "lvl-warn", "lvl-crit");
  card.classList.add(cls);
}

/** Меняет innerHTML только при реальном изменении — не сбивает выделение и hover. */
function patch(el, html) {
  if (el._html !== html) {
    el.innerHTML = html;
    el._html = html;
  }
}

function setText(el, text) {
  if (el.textContent !== text) el.textContent = text;
}

/* ---------- История и мини-графики ---------- */

function loadRange() {
  try {
    const saved = localStorage.getItem("sm-range");
    if (saved && RANGE_LABELS[saved]) state.range = saved;
  } catch {
    // localStorage может быть недоступен — работаем с периодом по умолчанию
  }
}

async function fetchHistory() {
  try {
    const res = await fetch(`/api/history?range=${state.range}`, { cache: "no-store" });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    state.history = await res.json();
    if (lastData) renderSystem(lastData);
  } catch (err) {
    console.error("History fetch error:", err);
  }
}

function setRange(range) {
  state.range = range;
  try { localStorage.setItem("sm-range", range); } catch { /* не критично */ }
  document.querySelectorAll(".range__btn[data-range]").forEach((b) => b.classList.toggle("is-active", b.dataset.range === range));
  document.querySelectorAll("[data-range-label]").forEach((el) => { el.textContent = RANGE_LABELS[range]; });
  fetchHistory();
}

/** Серия из истории + текущее значение в конце. null — пропуски (сервер был выключен). */
function seriesWithNow(field, now) {
  const line = state.history?.series?.[field] ? [...state.history.series[field]] : [];
  if (now != null && line.length) line[line.length - 1] = now;
  return line;
}

function sparkPath(values, min, max) {
  const n = Math.max(values.length - 1, 1);
  const y = (v) => 28 - ((Math.min(Math.max(v, min), max) - min) / (max - min || 1)) * 26 - 1;
  const segments = [];
  let current = [];
  values.forEach((v, i) => {
    if (v == null) {
      if (current.length) segments.push(current);
      current = [];
    } else {
      current.push([((i / n) * 100).toFixed(2), y(v).toFixed(2)]);
    }
  });
  if (current.length) segments.push(current);
  return segments;
}

function renderSpark(svg, values, min = 0, max = 100, cls = "") {
  if (!svg) return;
  const segments = sparkPath(values, min, max).filter((seg) => seg.length > 1);
  if (!segments.length) {
    svg.innerHTML = "";
    return;
  }
  let html = "";
  for (const seg of segments) {
    const pts = seg.map(([x, y]) => `${x},${y}`).join(" L");
    if (!cls) html += `<path class="area" d="M${seg[0][0]},28 L${pts} L${seg[seg.length - 1][0]},28 Z"></path>`;
    html += `<path class="line ${cls}" d="M${pts}"></path>`;
  }
  return html;
}

function setSpark(svg, html) {
  if (svg && html !== undefined) patch(svg, html || "");
}

/** «Ср. 12,3 % · пик 61 %» за выбранный период. */
function statsLine(field, unit, digits = 1, format = null) {
  const st = state.history?.stats?.[field];
  if (!st) return "Собираю историю…";
  const f = format || ((v) => `${fmtNumber(v, digits)}${unit}`);
  const covered = state.history.covered_seconds;
  const partial = covered && covered < state.history.seconds * 0.9 ? ` (за ${fmtDuration(covered)})` : "";
  return `Ср. <b>${f(st.avg)}</b> · пик <b>${f(st.max)}</b>${partial}`;
}

function fmtRate(bytesPerSec) {
  if (bytesPerSec == null) return "—";
  const bits = bytesPerSec * 8;
  if (bits >= 1e6) return `${fmtNumber(bits / 1e6, bits >= 1e8 ? 0 : 1)} Мбит/с`;
  if (bits >= 1e3) return `${fmtNumber(bits / 1e3, 0)} Кбит/с`;
  return `${Math.round(bits)} бит/с`;
}

function cpuName(model) {
  return (model || "CPU").replace(/\(R\)|\(TM\)/g, "").replace(/\s+CPU\s+@.*/, "").replace(/\s+/g, " ").trim();
}

/* ---------- Системные карточки ---------- */

function renderSystem(data) {
  const cpu = data.cpu || {};
  patch($("cpu-value"), `${fmtNumber(cpu.percent)}<small>%</small>`);
  $("cpu-bar").style.width = `${cpu.percent}%`;
  setLevel($("card-cpu"), level(cpu.percent, 70, 90));
  setSpark($("cpu-spark"), renderSpark($("cpu-spark"), seriesWithNow("cpu", cpu.percent)));
  const load = (cpu.load_avg || []).map((v) => fmtNumber(v, 2)).join(" / ");
  patch($("cpu-meta"), `${esc(cpuName(cpu.model))} · ${cpu.physical_cores || "?"} ядра / ${cpu.cores} потоков<br>${statsLine("cpu", " %")}${load ? `<br>Load avg: ${load}` : ""}`);

  const mem = data.memory || {};
  patch($("ram-value"), `${fmtNumber(mem.percent)}<small>%</small>`);
  $("ram-bar").style.width = `${mem.percent}%`;
  setLevel($("card-ram"), level(mem.percent, 75, 90));
  setSpark($("ram-spark"), renderSpark($("ram-spark"), seriesWithNow("ram", mem.percent)));
  patch($("ram-meta"), `${fmtBytes(mem.used)} из ${fmtBytes(mem.total)} · доступно ${fmtBytes(mem.available)}<br>${statsLine("ram", " %")}`);

  const temp = data.temperature;
  if (temp) {
    patch($("temp-value"), `${fmtNumber(temp.celsius)}<small>°C</small>`);
    $("temp-bar").style.width = `${Math.min(temp.celsius, 100)}%`;
    setLevel($("card-temp"), level(temp.celsius, 70, 85));
    setSpark($("temp-spark"), renderSpark($("temp-spark"), seriesWithNow("temp", temp.celsius), 20, 100));
    const cores = (temp.cores || []).map((c, i) => `<span title="Ядро ${i}">${Math.round(c)}°</span>`).join("");
    const extra = [
      temp.board != null ? `плата ${fmtNumber(temp.board)} °C` : "",
      temp.crit ? `предел ${Math.round(temp.crit)} °C` : "",
    ].filter(Boolean).join(" · ");
    patch($("temp-meta"),
      `${temp.is_cpu ? esc(cpuName(temp.label)) : `Датчик ${esc(temp.label)}`}${extra ? ` · ${extra}` : ""}` +
      `<br>${statsLine("temp", " °C")}` +
      (cores ? `<div class="cores" title="Температура по ядрам">${cores}</div>` : ""));
  } else {
    setText($("temp-value"), "н/д");
    setText($("temp-meta"), "Датчики температуры не найдены");
  }

  const net = data.network || {};
  patch($("net-value"), `<span class="rx">↓ ${fmtRate(net.rx)}</span><span class="tx">↑ ${fmtRate(net.tx)}</span>`);
  const rx = seriesWithNow("rx", net.rx);
  const tx = seriesWithNow("tx", net.tx);
  const maxNet = Math.max(1, ...rx.filter((v) => v != null), ...tx.filter((v) => v != null));
  const netSvg = $("net-spark");
  setSpark(netSvg, (renderSpark(netSvg, rx, 0, maxNet) || "") + (renderSpark(netSvg, tx, 0, maxNet, "tx") || ""));
  const link = net.link_mbit ? ` · ${net.link_mbit >= 1000 ? `${net.link_mbit / 1000} Гбит/с` : `${net.link_mbit} Мбит/с`}` : "";
  setText($("net-hint"), `${net.interface || "eno1"}${link}`);
  const vpn = net.vpn || {};
  patch($("net-meta"), `Ср. ↓ <b>${fmtRate(state.history?.stats?.rx?.avg)}</b> · ↑ <b>${fmtRate(state.history?.stats?.tx?.avg)}</b>` +
    `<br>Пик ↓ ${fmtRate(state.history?.stats?.rx?.max)} · ↑ ${fmtRate(state.history?.stats?.tx?.max)}` +
    (vpn.rx != null ? `<br>Из них VPN ↓ <b>${fmtRate(vpn.rx)}</b> · ↑ <b>${fmtRate(vpn.tx)}</b>` : ""));
  renderSpeedtest(data.speedtest || {});

  const uptime = data.uptime || {};
  setText($("uptime-value"), fmtDuration(uptime.seconds));
  const bootDate = new Date((data.timestamp - uptime.seconds) * 1000);
  setText($("uptime-meta"), `Запущен ${fmtDate(bootDate)}`);
}

function renderSpeedtest(st) {
  const ok = st.last_ok;
  const last = st.last;
  const btn = $("inet-run");
  btn.disabled = !!st.running;
  setText(btn, st.running ? "Идёт замер…" : "Замерить");
  if (ok) {
    patch($("inet-value"), `<span class="rx">↓ ${fmtRate(ok.down_bps / 8)}</span><span class="tx">↑ ${fmtRate(ok.up_bps / 8)}</span>`);
    setText($("inet-hint"), ok.colo ? `узел ${ok.colo}` : "Cloudflare");
    const hist = st.history || [];
    const max = Math.max(1, ...hist.map((r) => Math.max(r[1], r[2])));
    const svg = $("inet-spark");
    setSpark(svg, hist.length > 1 ? (renderSpark(svg, hist.map((r) => r[1]), 0, max) || "") + (renderSpark(svg, hist.map((r) => r[2]), 0, max, "tx") || "") : "");
  } else {
    setText($("inet-value"), st.running ? "замер…" : "—");
  }
  const every = st.interval ? `каждые ${Math.round(st.interval / 3600)} ч` : "";
  const failed = last && last.error ? `<br><span class="is-bad">Последний замер не удался: нет связи</span>` : "";
  patch($("inet-meta"), ok
    ? `Пинг <b>${fmtNumber(ok.ping_ms)} мс</b> · джиттер ${fmtNumber(ok.jitter_ms)} мс<br>Замер ${fmtAgo(ok.ts)} · ${every}${failed}`
    : `Замеров ещё не было · ${every}${failed}`);
}

function renderDisks(data) {
  const disks = [];
  if (data.disk && data.disk.total) disks.push({ ...data.disk, title: "Системный диск" });
  for (const disk of data.storage_disks || []) {
    disks.push({ ...disk, title: `Диск ${disk.mount}` });
  }

  const html = disks.map((disk) => {
    const smart = disk.smart || {};
    const smartBad = smart.healthy === false;
    const lvl = smartBad ? "lvl-crit" : level(disk.percent, 80, 90);
    const nominal = disk.nominal_total ? ` · ${fmtBytes(disk.nominal_total)}` : "";
    const health = smart.healthy == null ? "" :
      `<span class="badge badge--${smartBad ? "bad" : "ok"}" title="Самодиагностика диска">${smartBad ? "SMART: ошибка" : "SMART в норме"}</span>`;
    const facts = [
      smart.temperature != null ? `${Math.round(smart.temperature)} °C` : "",
      smart.power_on_hours ? `наработка ${fmtDuration(smart.power_on_hours * 3600).replace(/ \d+ ч$/, "")} (${Math.round(smart.power_on_hours).toLocaleString("ru-RU")} ч)` : "",
    ].filter(Boolean).join(" · ");
    return `
      <article class="card ${lvl}">
        <div class="card__head">
          <span class="card__label">${esc(disk.title)}</span>
          <span class="card__tag" title="Устройство">${esc(disk.device)}</span>
        </div>
        <div class="card__value">${fmtNumber(disk.percent)}<small>%</small></div>
        <div class="bar"><div class="bar__fill" style="width:${Number(disk.percent) || 0}%"></div></div>
        <p class="card__meta">Свободно <b>${fmtBytes(disk.free)}</b> из ${fmtBytes(disk.total)}<br>${esc(disk.model)}${nominal}</p>
        <div class="card__stats">${health}${facts ? `<span>${facts}</span>` : ""}</div>
      </article>`;
  }).join("");

  patch($("disks"), html || '<p class="muted">Диски не найдены</p>');
}

/* ---------- Docker ---------- */

const STACK_STATES = {
  running: { label: "Работает", cls: "running" },
  partial: { label: "Меняет состояние", cls: "partial" },
  stopped: { label: "Остановлен", cls: "stopped" },
  mixed: { label: "Часть контейнеров остановлена", cls: "mixed" },
  unhealthy: { label: "Проверка здоровья не пройдена", cls: "unhealthy" },
};

const CONTAINER_STATES = {
  running: ["Работает", "ok"],
  exited: ["Остановлен", "off"],
  created: ["Создан", "off"],
  paused: ["Приостановлен", "warn"],
  restarting: ["Перезапускается", "warn"],
  removing: ["Удаляется", "warn"],
  dead: ["Сбой", "bad"],
};

const HEALTH_STATES = {
  healthy: ["в норме", "ok"],
  unhealthy: ["ошибка", "bad"],
  starting: ["проверяется", "warn"],
};

const ICONS = {
  power: '<svg viewBox="0 0 24 24"><path d="M12 3v8"/><path d="M6.3 7.3a8 8 0 1 0 11.4 0"/></svg>',
  play: '<svg viewBox="0 0 24 24"><path d="M7 5v14l11-7z"/></svg>',
  restart: '<svg viewBox="0 0 24 24"><path d="M20 11a8 8 0 1 0-2.3 5.7"/><path d="M20 4v7h-7"/></svg>',
  chevron: '<svg viewBox="0 0 24 24"><path d="m6 9 6 6 6-6"/></svg>',
};

const stackKey = (s) => (s.kind === "compose" ? `compose:${s.project}` : `${s.kind}:${s.name}`);

/** Сведения о сервисе: по имени стека, затем по любому его контейнеру. */
function stackInsight(s, data) {
  const all = data?.insights || {};
  if (all[s.name]) return all[s.name];
  for (const name of s.container_names || []) {
    if (all[name]) return all[name];
  }
  return null;
}

/** Состояние стека с учётом «выключен — и это нормально». */
function stackState(s, insight, busy) {
  if (busy) return { label: "Выполняется операция", cls: "busy" };
  if (s.status === "stopped" && insight?.expected_stopped) {
    return { label: s.name === "clamav" ? "Запускается по расписанию" : "Выключен", cls: "idle", idle: true };
  }
  return STACK_STATES[s.status] || { label: "Неизвестно", cls: "stopped" };
}

function renderInsightLine(insight) {
  if (!insight?.summary) return "";
  return `<div class="insight insight--${esc(insight.level)}" title="${esc(insight.summary)}"><span>${esc(insight.summary)}</span></div>`;
}

function renderInsightCard(insight) {
  if (!insight || (!insight.facts?.length && !insight.items?.length)) return "";
  const levelText = { ok: "Всё в порядке", warn: "Есть замечания", bad: "Проблема", idle: "Выключен" }[insight.level] || "";
  const badge = { ok: "ok", warn: "warn", bad: "bad", idle: "off" }[insight.level] || "off";
  const facts = (insight.facts || []).map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join("");
  const items = insight.items?.length ? `<div class="dcard__items">${insight.items.map((i) => `<span>${esc(i)}</span>`).join("")}</div>` : "";
  return `
    <article class="dcard dcard--wide dcard--insight is-${esc(insight.level)}">
      <div class="dcard__head">
        <div class="dcard__title"><span>${esc(insight.summary)}</span></div>
        <span class="badge badge--${badge}">${levelText}</span>
      </div>
      ${facts ? `<dl class="kv">${facts}</dl>` : ""}
      ${items}
    </article>`;
}

function renderOneLink(rawUrl, rawLabel) {
  if (rawUrl) {
    const url = localizeUrl(rawUrl);
    const label = rawLabel === rawUrl ? url.replace(/^https?:\/\//, "") : rawLabel;
    return `<a class="link" href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(label)}</a>`;
  }
  return `<code class="link" data-copy="${esc(rawLabel)}" title="Нажмите, чтобы скопировать">${esc(rawLabel)}</code>`;
}

function renderLink(s) {
  const links = s.links?.length ? s.links : (s.link_url || s.link_label ? [{ url: s.link_url, label: s.link_label }] : []);
  if (!links.length) return '<span class="muted">—</span>';
  return `<div class="links">${links.map((l) => renderOneLink(l.url, l.label)).join("")}</div>`;
}

function renderPorts(ports) {
  const items = String(ports || "").split(",").map((p) => p.trim()).filter(Boolean);
  if (!items.length) return '<span class="muted">—</span>';
  return `<div class="ports">${items.map((item) => {
    const [port, proto = "tcp"] = item.split("/");
    return `<span class="port" data-copy="${esc(port)}" title="Скопировать порт">${esc(port)}<i>${esc(proto)}</i></span>`;
  }).join("")}</div>`;
}

function renderStackRow(s, insight) {
  const key = stackKey(s);
  const busy = state.busy.has(key) || state.pending.has(key);
  const st = stackState(s, insight, busy);
  const isHost = s.kind === "host";
  const allRunning = Number(s.running_count) === Number(s.container_count);
  const locked = busy || s.status === "partial";
  const open = state.expanded.has(key);
  const name = s.name || s.project || "Без имени";
  const bad = ["mixed", "unhealthy"].includes(s.status);

  const services = s.container_count > 1 ? `<div class="stack__services">${esc((s.services || []).join(", "))}</div>` : "";

  const toggleTitle = allRunning ? `Выключить ${name}` : `Включить ${name}`;
  const data = `data-key="${esc(key)}" data-kind="${esc(s.kind)}" data-name="${esc(name)}" data-project="${esc(s.project || "")}"`;

  return `
    <div class="stack__row">
      <div class="stack__cell stack__cell--name">
        <div class="stack__name">
          <span class="dot dot--${st.cls}" title="${esc(st.label)}"></span>
          <b data-copy="${esc(name)}" title="${esc(name)}">${esc(name)}</b>
        </div>
        ${s.description ? `<div class="stack__desc">${esc(s.description)}</div>` : ""}
        ${renderInsightLine(insight)}
      </div>
      <div class="stack__cell stack__cell--count">
        <span class="stack__label">Контейнеры</span>
        <div>
          <div class="stack__count">${isHost ? '<span class="kind-tag">служба</span>' : `<span class="${bad ? "is-bad" : ""}">${s.running_count}/${s.container_count}</span>`} <span class="stack__state ${bad ? "is-bad" : ""}">· ${esc(st.label.toLowerCase())}</span></div>
          ${services}
        </div>
      </div>
      <div class="stack__cell stack__cell--link"><span class="stack__label">Адрес</span>${renderLink(s)}</div>
      <div class="stack__cell stack__cell--ports"><span class="stack__label">Порты</span>${renderPorts(s.ports)}</div>
      <div class="stack__actions">
        ${isHost ? "" : `<button type="button" class="icon-btn ${allRunning ? "icon-btn--stop" : "icon-btn--start"} ${busy ? "is-busy" : ""}"
          data-action="toggle" ${data} title="${esc(toggleTitle)}" aria-label="${esc(toggleTitle)}" ${locked ? "disabled" : ""}>
          ${allRunning ? ICONS.power : ICONS.play}
        </button>
        <button type="button" class="icon-btn" data-action="restart" ${data}
          title="Перезапустить ${esc(name)}" aria-label="Перезапустить ${esc(name)}" ${locked ? "disabled" : ""}>
          ${ICONS.restart}
        </button>`}
        <button type="button" class="icon-btn icon-btn--details" data-action="details" data-key="${esc(key)}"
          title="${open ? "Скрыть подробности" : "Подробнее"}" aria-expanded="${open}">
          ${ICONS.chevron}
        </button>
      </div>
    </div>`;
}

function renderContainerCard(c) {
  const [stateLabel, stateCls] = CONTAINER_STATES[c.status] || [c.status || "неизвестно", "off"];
  const health = HEALTH_STATES[c.health];
  return `
    <article class="dcard">
      <div class="dcard__head">
        <div class="dcard__title"><span data-copy="${esc(c.name)}">${esc(c.name)}</span></div>
        <span class="badge badge--${stateCls}">${esc(stateLabel)}</span>
      </div>
      <dl class="kv">
        <dt>Образ</dt><dd><code data-copy="${esc(c.image)}">${esc(c.image || "—")}</code></dd>
        <dt>Работает</dt><dd>${c.status === "running" ? esc(fmtDuration(c.uptime_seconds)) : "—"}</dd>
        <dt>Healthcheck</dt><dd>${health ? `<span class="badge badge--${health[1]}">${health[0]}</span>` : '<span class="muted">не настроен</span>'}</dd>
        <dt>ID</dt><dd><code data-copy="${esc(c.id)}">${esc(c.id)}</code></dd>
        <dt>Порты</dt><dd>${esc(c.ports || "—")}</dd>
        ${c.restart_count ? `<dt>Перезапусков</dt><dd><span class="badge badge--warn">${esc(c.restart_count)}</span> (автоматических)</dd>` : ""}
        ${c.status !== "running" && c.exit_code != null && c.exit_code !== 0 ? `<dt>Код выхода</dt><dd>${esc(c.exit_code)}</dd>` : ""}
      </dl>
    </article>`;
}

function renderPlexCard(plex) {
  if (!plex || !plex.found) {
    return '<article class="dcard dcard--wide"><p class="muted">Plex Media Server не найден</p></article>';
  }
  const running = plex.status === "running";
  const web = plex.web || {};
  const webUrl = localizeUrl(`http://${state.serverIp}:${web.port || 32400}/web`);
  return `
    <article class="dcard dcard--wide">
      <div class="dcard__head">
        <div class="dcard__title"><span>Plex Media Server</span></div>
        <span class="badge badge--${running ? "ok" : "off"}">${running ? "Работает" : "Остановлен"}</span>
      </div>
      <dl class="kv">
        <dt>Источник</dt><dd>${plex.source === "systemd" ? `служба ${esc(plex.service)}` : `контейнер ${esc(plex.service)}`}</dd>
        <dt>Работает</dt><dd>${running ? esc(fmtDuration(plex.uptime?.seconds)) : "—"}</dd>
        <dt>Веб-интерфейс</dt><dd>${web.available
          ? `<span class="badge badge--ok">доступен</span> <a class="link" href="${esc(webUrl)}" target="_blank" rel="noopener noreferrer">открыть</a>`
          : '<span class="badge badge--bad">недоступен</span>'}</dd>
        ${plex.pid ? `<dt>PID</dt><dd>${esc(plex.pid)}</dd>` : ""}
      </dl>
    </article>`;
}

function renderAmneziaCard(vpn) {
  if (!vpn || !vpn.available) {
    return `<article class="dcard dcard--wide"><p class="muted">Amnezia VPN недоступна: ${esc(vpn?.error || "нет данных")}</p></article>`;
  }
  const peers = vpn.peers || [];
  const rows = peers.map((p) => {
    const status = p.online ? ["running", "активен"] : p.handshake ? ["stopped", "нет активности"] : ["stopped", "не подключался"];
    const key = p.public_key || "";
    return `
      <div class="peer">
        <div class="peer__name">
          <span class="dot dot--${status[0]}" title="${status[1]}"></span>
          <div><b>${esc(p.name)}</b><small><code data-copy="${esc(key)}" title="Скопировать публичный ключ">${esc(key.slice(0, 12))}…</code></small></div>
        </div>
        <div>${esc(p.ip)}<small>${esc(p.endpoint || "endpoint неизвестен")}</small></div>
        <div>${esc(status[1])}<small>${esc(fmtAgo(p.handshake))}</small></div>
        <div><span class="rx">↓ ${fmtBytes(p.received_bytes)}</span> · <span class="tx">↑ ${fmtBytes(p.sent_bytes)}</span></div>
      </div>`;
  }).join("");

  return `
    <article class="dcard dcard--wide">
      <div class="dcard__head">
        <div class="dcard__title"><span>VPN-клиенты</span></div>
        <span class="dcard__sub">${vpn.online_count ?? peers.filter((p) => p.online).length} из ${vpn.count} активны · ${esc(vpn.interface)} · ${esc(vpn.port)}/udp · работает ${esc(fmtDuration(vpn.uptime?.seconds))}</span>
      </div>
      <div class="peers">${rows || '<p class="muted">Клиенты не настроены</p>'}</div>
    </article>`;
}

function renderStackDetails(s, containers, data, insight) {
  const names = new Set(s.container_names || []);
  const members = containers.filter((c) => names.has(c.name));
  const cards = [renderInsightCard(insight)];
  if (s.kind === "host" && s.name === "plex") cards.push(renderPlexCard(data.plex));
  if (members.some((c) => c.name === "amnezia-awg2")) cards.push(renderAmneziaCard(data.amnezia));
  cards.push(...members.map(renderContainerCard));
  return `<div class="details-grid">${cards.join("") || '<p class="muted">Подробности недоступны</p>'}</div>`;
}

function resolvePending(stacks) {
  const now = Date.now();
  for (const s of stacks) {
    const key = stackKey(s);
    const p = state.pending.get(key);
    if (!p) continue;
    const elapsed = now - p.startedAt;
    const verb = { start: "Запуск", stop: "Остановка", restart: "Перезапуск" }[p.action];

    if (s.status === p.targetStatus && elapsed > (p.action === "restart" ? 5000 : 1500)) {
      state.pending.delete(key);
      toast(`${verb} выполнен: ${p.name}`);
    } else if (
      elapsed > 600000 ||
      (p.action !== "stop" && elapsed > 30000 && ["stopped", "unhealthy", "mixed"].includes(s.status))
    ) {
      state.pending.delete(key);
      toast(`${verb} не подтвердился: ${p.name}`, false);
    }
  }
}

function renderDocker(data) {
  const docker = data.docker || {};
  const list = $("stacks");
  const errorEl = $("docker-error");

  if (!docker.available) {
    patch(list, '<p class="muted" style="padding:16px">Docker недоступен</p>');
    state.stackOrder = "";
    patch($("docker-summary"), "");
    errorEl.hidden = false;
    errorEl.textContent = docker.error || "Не удалось подключиться к Docker";
    return;
  }
  errorEl.hidden = true;

  const stacks = Array.isArray(docker.stacks) ? docker.stacks : [];
  const containers = Array.isArray(docker.containers) ? docker.containers : [];
  resolvePending(stacks);

  // Сводка: «требуют внимания» — сбой контейнера или проблема по сведениям сервиса.
  const insightsBy = new Map(stacks.map((s) => [stackKey(s), stackInsight(s, data)]));
  let running = 0, idle = 0, stopped = 0, attention = 0;
  const issues = [];
  for (const s of stacks) {
    const ins = insightsBy.get(stackKey(s));
    if (s.status === "running") running += 1;
    else if (s.status === "stopped" && ins?.expected_stopped) idle += 1;
    else if (s.status === "stopped") stopped += 1;
    if (["mixed", "unhealthy"].includes(s.status) || ["bad", "warn"].includes(ins?.level)) {
      attention += 1;
      issues.push({
        text: `${s.name}: ${ins?.summary && ins.level !== "ok" ? ins.summary : "контейнер работает не полностью"}`,
        bad: s.status === "unhealthy" || ins?.level === "bad",
        jump: stackKey(s),
      });
    }
  }
  state.docker = { running, total: stacks.length, issues };
  patch($("docker-summary"), [
    `<span class="chip chip--ok">${running} ${plural(running, ["работает", "работают", "работают"])}</span>`,
    idle ? `<span class="chip chip--off" title="Выключены намеренно или запускаются по расписанию">${idle} в ожидании</span>` : "",
    stopped ? `<span class="chip chip--off">${stopped} ${plural(stopped, ["остановлен", "остановлены", "остановлены"])}</span>` : "",
    attention ? `<button type="button" class="chip chip--bad" data-jump="${esc(issues.map((i) => i.jump).join("|"))}" title="Показать, где проблема">${attention} ${plural(attention, ["требует", "требуют", "требуют"])} внимания</button>` : "",
  ].join(""));

  if (!stacks.length) {
    patch(list, '<p class="muted" style="padding:16px">Контейнеры не найдены</p>');
    state.stackOrder = "";
    return;
  }

  // Каркас строк пересоздаём только при изменении состава стеков.
  const order = stacks.map(stackKey).join("|");
  if (order !== state.stackOrder) {
    list.innerHTML = stacks.map((s) => `
      <div class="stack" data-stack="${esc(stackKey(s))}">
        <div class="stack__main"></div>
        <div class="stack__details" hidden></div>
      </div>`).join("");
    list._html = null;
    state.stackOrder = order;
  }

  const elements = list.querySelectorAll(":scope > .stack");
  stacks.forEach((s, i) => {
    const el = elements[i];
    const key = stackKey(s);
    const open = state.expanded.has(key);
    el.classList.toggle("is-open", open);
    const insight = insightsBy.get(key);
    patch(el.querySelector(".stack__main"), renderStackRow(s, insight));
    const details = el.querySelector(".stack__details");
    details.hidden = !open;
    if (open) patch(details, renderStackDetails(s, containers, data, insight));
  });
}

/* ---------- Загрузка данных ---------- */

/** Перезапускает CSS-анимацию: класс снимается и ставится заново. */
function replay(el, cls) {
  el.classList.remove(cls);
  void el.offsetWidth;
  el.classList.add(cls);
}

function setConnection(ok) {
  const conn = $("conn");
  conn.classList.toggle("is-ok", ok);
  conn.classList.toggle("is-error", !ok);
  conn.classList.remove("is-late");
  $("dashboard").classList.toggle("is-stale", !ok && state.lastOk !== null);
  if (ok) {
    // Живой индикатор: волна от точки и полоска до следующего обновления
    replay(conn, "is-tick");
    replay($("stacks"), "is-tick");
  }
  renderConnText();
}

function renderConnText() {
  const conn = $("conn");
  if (!state.lastOk) return setText($("conn-text"), conn.classList.contains("is-error") ? "Нет связи с сервером" : "Подключение…");
  const ago = Math.round((Date.now() - state.lastOk) / 1000);
  const time = state.lastOk.toLocaleTimeString("ru-RU");
  if (conn.classList.contains("is-error")) return setText($("conn-text"), `Нет связи · данные на ${time}`);
  // Ответ задерживается дольше трёх циклов — сервер жив, но данные не свежие
  const late = ago * 1000 > currentInterval() * 3;
  conn.classList.toggle("is-late", late);
  setText($("conn-text"), late ? `Задержка · данные ${fmtAgoShort(ago)}` : `Онлайн · ${ago < 2 ? "только что" : fmtAgoShort(ago)}`);
  conn.title = `Последнее обновление: ${time}. Данные обновляются каждые ${currentInterval() / 1000} с.`;
}

function fmtAgoShort(sec) {
  return sec < 60 ? `${sec} с назад` : `${Math.floor(sec / 60)} мин назад`;
}

setInterval(() => { if (!document.hidden) renderConnText(); }, 1000);

/* ---------- Сводка «всё ли в порядке» ---------- */
// Сработавшие оповещения Grafana (правила в monitoring/grafana/provisioning/alerting).
async function fetchAlerts() {
  try {
    const res = await fetch("/grafana/api/prometheus/grafana/api/v1/rules", { cache: "no-store" });
    const groups = (await res.json()).data?.groups || [];
    state.alerts = groups.flatMap((g) => g.rules || []).filter((r) => r.state === "firing").map((r) => r.name);
  } catch {
    state.alerts = null;
  }
  if (lastData) renderPulse(lastData);
}

// Куда ведёт оповещение Grafana. «Диск почти полон» не ведёт никуда: диски и так видны сразу.
const ALERT_CARD = { "Процессор горячий": "#card-temp", "Диск горячий": "#disks" };

/** Показывает место проблемы: раскрывает подробности сервисов, прокручивает к первому и подсвечивает. */
function jumpTo(target) {
  const keys = target.split("|");
  const isCard = target.startsWith("#");
  if (!isCard) {
    setFold($("docker-fold"), true);
    keys.forEach((k) => state.expanded.add(k));
    renderDocker(lastData);
  }
  const els = isCard ? [document.querySelector(target)]
    : [...document.querySelectorAll("#stacks > .stack")].filter((el) => keys.includes(el.dataset.stack));
  els[0]?.scrollIntoView({ behavior: "smooth", block: "center" });
  els.forEach((el) => replay(el, "is-found"));
}

document.addEventListener("click", (event) => {
  // Нажатие мимо текста на самой плашке ведёт к первой проблеме
  const el = event.target.closest("[data-jump]") || event.target.closest("#pulse")?.querySelector("[data-jump]");
  if (el) jumpTo(el.dataset.jump);
});

function renderPulse(data) {
  const disks = [data.disk && data.disk.total ? { ...data.disk, mount: "/" } : null, ...(data.storage_disks || [])].filter(Boolean);
  const fullest = disks.reduce((a, d) => (!a || d.percent > a.percent ? d : a), null);
  const docker = state.docker || { running: 0, total: 0, issues: [] };
  const alerts = state.alerts;

  const issues = [
    ...(alerts || []).map((name) => ({ text: `Grafana: ${name}`, bad: true, jump: ALERT_CARD[name] })),
    ...(fullest && fullest.percent >= 90 ? [{ text: `Диск ${fullest.mount} заполнен на ${fmtNumber(fullest.percent)} %`, bad: fullest.percent >= 95 }] : []),
    ...docker.issues,
  ];
  const bad = issues.some((i) => i.bad);
  const n = issues.length;
  const pulse = $("pulse");
  // Плашка только при проблемах: цифры «всё ок» и так видны в карточках ниже.
  pulse.hidden = !n;
  if (!n) return;
  pulse.className = `pulse pulse--${bad ? "bad" : "warn"}`;
  setText($("pulse-title"), bad ? "Есть проблема" : `Есть ${n} ${plural(n, ["замечание", "замечания", "замечаний"])}`);
  pulse.classList.toggle("is-link", issues.some((i) => i.jump));
  patch($("pulse-sub"), issues.map((i) => i.jump
    ? `<button type="button" class="pulse__link" data-jump="${esc(i.jump)}">${esc(i.text)}</button>` : esc(i.text)).join(" · "));
}

async function fetchMetrics() {
  if (state.inFlight) return;
  state.inFlight = true;
  try {
    const res = await fetch("/api/metrics", { cache: "no-store" });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    lastData = data;
    state.serverIp = data.server_ip || state.serverIp;
    state.lastOk = new Date();
    document.body.classList.remove("is-loading");
    setText($("host-name"), `${data.hostname || ""}${data.server_ip ? ` · ${data.server_ip}` : ""}`);
    renderSystem(data);
    renderDisks(data);
    renderDocker(data);
    renderPulse(data);
    setConnection(true);
  } catch (err) {
    console.error("Metrics fetch error:", err);
    setConnection(false);
  } finally {
    state.inFlight = false;
  }
}

// Без движения мыши, касаний и клавиш минуту — опрос раз в 15 с, при действии сразу снова 5 с.
let lastActive = Date.now(), lastFetch = 0;
const isIdle = () => Date.now() - lastActive > IDLE_AFTER;
const currentInterval = () => (isIdle() ? IDLE_REFRESH : REFRESH_INTERVAL);
function pollTick() {
  if (Date.now() - lastFetch < currentInterval() - 500) return;
  lastFetch = Date.now();
  fetchMetrics();
}
for (const ev of ["pointermove", "pointerdown", "keydown", "wheel", "touchstart"]) {
  document.addEventListener(ev, () => {
    const wasIdle = isIdle();
    lastActive = Date.now();
    if (wasIdle && !document.hidden) pollTick();
  }, { passive: true });
}

function startPolling() {
  clearInterval(state.timer);
  clearInterval(state.historyTimer);
  lastFetch = 0;
  pollTick();
  fetchHistory();
  state.timer = setInterval(pollTick, REFRESH_INTERVAL);
  state.historyTimer = setInterval(fetchHistory, HISTORY_REFRESH);
}

// В фоновой вкладке не опрашиваем сервер, при возвращении — сразу обновляем.
document.addEventListener("visibilitychange", () => {
  if (document.hidden) {
    clearInterval(state.timer);
    clearInterval(state.historyTimer);
  }
  else startPolling();
});

/* ---------- Уведомления и копирование ---------- */

let toastTimer = null;
function toast(message, ok = true) {
  const el = $("toast");
  el.textContent = message;
  el.classList.toggle("is-error", !ok);
  el.classList.add("is-visible");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove("is-visible"), ok ? 3000 : 5000);
}

async function copyText(value) {
  try {
    await navigator.clipboard.writeText(value);
  } catch {
    // http-страница в LAN: clipboard API недоступен, используем старый способ.
    const area = document.createElement("textarea");
    area.value = value;
    area.style.cssText = "position:fixed;opacity:0";
    document.body.appendChild(area);
    area.select();
    const ok = document.execCommand("copy");
    area.remove();
    if (!ok) return toast("Не удалось скопировать", false);
  }
  toast(`Скопировано: ${value}`);
}

/* ---------- Действия ---------- */

async function dockerAction(button) {
  const key = button.dataset.key;
  if (state.busy.has(key) || state.pending.has(key)) return;
  const restarting = button.dataset.action === "restart";
  state.busy.add(key);
  if (lastData) renderDocker(lastData);

  try {
    const res = await fetch("/api/docker/toggle", {
      method: "POST",
      headers: { "Content-Type": "application/json", ...API_HEADERS },
      body: JSON.stringify({
        kind: button.dataset.kind,
        name: button.dataset.name,
        project: button.dataset.project,
        action: restarting ? "restart" : "toggle",
      }),
    });
    const result = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(result.detail || `HTTP ${res.status}`);
    const action = result.action || "start";
    state.pending.set(key, {
      targetStatus: result.target_status || (action === "stop" ? "stopped" : "running"),
      action,
      name: button.dataset.name,
      startedAt: Date.now(),
    });
    toast(result.message || `${button.dataset.name}: команда отправлена`);
  } catch (err) {
    toast(err.message || "Не удалось изменить состояние", false);
  } finally {
    state.busy.delete(key);
    await fetchMetrics();
  }
}

$("stacks").addEventListener("click", (event) => {
  const button = event.target.closest("button[data-action]");
  if (button) {
    if (button.disabled) return;
    if (button.dataset.action === "details") {
      const key = button.dataset.key;
      if (state.expanded.has(key)) state.expanded.delete(key);
      else state.expanded.add(key);
      if (lastData) renderDocker(lastData);
    } else {
      dockerAction(button);
    }
    return;
  }

  if (event.target.closest("a")) return;
  const copyEl = event.target.closest("[data-copy]");
  if (copyEl && copyEl.dataset.copy && copyEl.dataset.copy !== "—") {
    // Не мешаем выделять текст мышью.
    if (String(window.getSelection())) return;
    copyText(copyEl.dataset.copy);
  }
});

$("inet-run").addEventListener("click", async () => {
  const btn = $("inet-run");
  btn.disabled = true;
  setText(btn, "Идёт замер…");
  try {
    const res = await fetch("/api/speedtest/run", { method: "POST", headers: API_HEADERS });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    toast("Замер запущен, займёт около 20 секунд");
  } catch (err) {
    toast("Не удалось запустить замер", false);
    btn.disabled = false;
  }
});

$("update-project").addEventListener("click", async () => {
  const button = $("update-project");
  button.disabled = true;
  button.textContent = "Запуск…";
  try {
    const res = await fetch("/api/actions/update", { method: "POST", headers: API_HEADERS });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
    if (data.status !== "started") throw new Error(data.message || "Обновление не запущено");
    location.href = "/update-status";
  } catch (err) {
    toast(`Не удалось запустить обновление: ${err.message}`, false);
    button.disabled = false;
    button.textContent = "Обновить проект";
  }
});

document.querySelectorAll(".lab-nav a").forEach((a) => {
  a.href = `${location.protocol}//${location.hostname}:${a.dataset.port}${a.dataset.path || "/"}`;
});
fetchAlerts();
setInterval(() => { if (!document.hidden) fetchAlerts(); }, 60000);

// На телефоне карточки системы короткие; нажатие раскрывает подробности.
document.querySelector(".cards--system").addEventListener("click", (e) => {
  if (e.target.closest("button, a")) return;
  e.target.closest(".card")?.classList.toggle("is-open");
});

document.querySelectorAll(".range__btn[data-range]").forEach((btn) => {
  btn.addEventListener("click", () => setRange(btn.dataset.range));
});
loadRange();
setRange(state.range);
startPolling();


/* ---------- Графики Grafana (встроенные дашборды) ---------- */

// Высота дашборда на широком экране; на телефоне Grafana ставит панели
// в одну колонку, поэтому там окно фиксированной высоты с прокруткой.
const DASHBOARDS = {
  server: { uid: "homelab-server", height: 1640 },
  containers: { uid: "homelab-containers", height: 1060 },
  services: { uid: "homelab-services", height: 1180, minRange: "24h" },
  logs: { uid: "homelab-logs", height: 1040, maxRange: "6h" },
};
const RANGE_ORDER = ["1h", "6h", "24h"];

const charts = { dash: "server", loaded: false };

function grafanaUrl(dash, embed) {
  const cfg = DASHBOARDS[dash];
  let range = state.range;
  if (cfg.minRange && RANGE_ORDER.indexOf(range) < RANGE_ORDER.indexOf(cfg.minRange)) range = cfg.minRange;
  if (cfg.maxRange && RANGE_ORDER.indexOf(range) > RANGE_ORDER.indexOf(cfg.maxRange)) range = cfg.maxRange;
  // Grafana идёт через шлюз по тому же адресу, что и панель (HTTPS без смешанного содержимого)
  const base = `${location.origin}/grafana/d/${cfg.uid}`;
  const params = new URLSearchParams({ from: `now-${range}`, to: "now", theme: "dark" });
  if (embed) params.set("kiosk", "");
  return `${base}?${params.toString().replace("kiosk=", "kiosk")}`;
}

function renderCharts() {
  const frame = document.getElementById("charts-frame");
  const open = document.getElementById("charts-open");
  if (!frame) return;
  open.href = grafanaUrl(charts.dash, false);
  if (!charts.loaded) return;
  const mobile = window.matchMedia("(max-width: 768px)").matches;
  let iframe = frame.querySelector("iframe");
  if (!iframe) {
    frame.innerHTML = "";
    iframe = document.createElement("iframe");
    iframe.title = "Графики Grafana";
    frame.appendChild(iframe);
  }
  iframe.style.height = mobile ? "80vh" : `${DASHBOARDS[charts.dash].height}px`;
  const url = grafanaUrl(charts.dash, true);
  if (iframe.dataset.src !== url) {
    iframe.dataset.src = url;
    iframe.src = url;
  }
}

function setupCharts() {
  const frame = document.getElementById("charts-frame");
  if (!frame) return;
  try {
    const saved = localStorage.getItem("sm-dash");
    if (saved && DASHBOARDS[saved]) charts.dash = saved;
  } catch { /* не критично */ }

  const tabs = document.querySelectorAll("#chart-tabs [data-dash]");
  const markTabs = () => tabs.forEach((b) => {
    const active = b.dataset.dash === charts.dash;
    b.classList.toggle("is-active", active);
    b.setAttribute("aria-selected", String(active));
  });
  tabs.forEach((btn) => btn.addEventListener("click", () => {
    charts.dash = btn.dataset.dash;
    try { localStorage.setItem("sm-dash", charts.dash); } catch { /* не критично */ }
    markTabs();
    renderCharts();
  }));
  markTabs();

  // Раздел свёрнут по умолчанию: Grafana тяжёлая и грузится только при открытии.
  setupFold(document.getElementById("charts"), true, () => { charts.loaded = true; renderCharts(); });
  renderCharts();

  // Переключатель периода наверху страницы действует и на графики.
  document.querySelectorAll(".range__btn[data-range]").forEach((b) =>
    b.addEventListener("click", () => setTimeout(renderCharts, 0)));
}

setupCharts();

/* ---------- Сворачиваемые блоки: «Посещения и защита», Docker, «Графики» ---------- */

function setFold(fold, open) {
  fold.classList.toggle("is-open", open);
  const toggle = fold.querySelector(".fold__toggle");
  toggle.setAttribute("aria-expanded", String(open));
  toggle.title = open ? "Свернуть" : "Показать";
}

function setupFold(fold, openOnHover, onOpen) {
  let timer = 0, openedAt = 0, waitLeave = false;
  const set = (open) => { setFold(fold, open); if (open) onOpen?.(); };
  const stop = () => { clearTimeout(timer); timer = 0; fold.classList.remove("is-shaking"); };
  const toggle = () => {
    stop();
    // Блок только что открылся сам под мышкой: щелчок по стрелке не должен его тут же закрыть
    if (Date.now() - openedAt < 700) return;
    waitLeave = true;
    set(!fold.classList.contains("is-open"));
  };
  fold.querySelector(".fold__toggle").addEventListener("click", toggle);
  fold.querySelector(".section__title").addEventListener("click", toggle);
  if (!openOnHover) return;
  // Мышь на свёрнутом блоке: он дрожит и открывается. Пальцем на телефоне — только нажатием.
  // pointermove, а не pointerenter: блок, проехавший под неподвижной мышью при прокрутке, не открывается.
  fold.addEventListener("pointermove", (event) => {
    if (event.pointerType !== "mouse" || timer || waitLeave || fold.classList.contains("is-open")) return;
    fold.classList.add("is-shaking");
    timer = setTimeout(() => { stop(); set(true); openedAt = Date.now(); }, 600);
  });
  fold.addEventListener("pointerleave", () => { stop(); waitLeave = false; });
}

setupFold($("visits-fold"), false);
setupFold($("docker-fold"), true);


/* ---------- Посещения сайтов и fail2ban за сутки ---------- */

const count = (n, one, few, many) => `${n} ${plural(n, [one, few, many])}`;

const visitView = { where: "", sort: "last" };
const VISIT_SORT = {
  last: ["Сначала недавние", (a, b) => b.last - a.last],
  views: ["Больше страниц", (a, b) => b.views - a.views],
  country: ["По странам", (a, b) => (a.geo?.country || "").localeCompare(b.geo?.country || "") || b.last - a.last],
};

// Кто сейчас в VPN; остальные клиенты — одной строкой. Связь считается по обмену ключами за 3 минуты.
function renderVpn(vpn) {
  if (!vpn?.available) return '<div class="vpn"><b>VPN</b><small>нет данных</small></div>';
  const online = vpn.peers.filter((p) => p.online);
  const offline = vpn.peers.filter((p) => !p.online && p.last).map((p) => `${esc(p.name)} (${esc(fmtAgo(p.last))})`);
  const never = vpn.peers.filter((p) => !p.last).map((p) => esc(p.name));
  return `
      <div class="vpn">
        <div><b>Сейчас в VPN: ${online.length || "никого"}</b></div>
        ${online.map((p) => `<div class="vpn__peer"><span class="dot dot--running"></span><b>${esc(p.name)}</b><small><code data-copy="${esc(p.ip)}">${esc(p.ip)}</code></small>${place(p.geo)}
          <small title="С запуска VPN">скачал ${fmtBytes(p.tx)} · отправил ${fmtBytes(p.rx)}</small></div>`).join("")}
        ${offline.length ? `<small>Были в сети: ${offline.join(", ")}</small>` : ""}
        ${never.length ? `<small>Не подключались с запуска VPN: ${never.join(", ")}</small>` : ""}
      </div>`;
}

function renderVisitors(v, vpn) {
  if (!v?.available) return `<article class="dcard"><p class="muted">Журнал шлюза недоступен: ${esc(v?.error || "нет данных")}</p></article>`;
  const sites = v.sites.map((s) => `<button type="button" class="site-chip" data-visit="site:${esc(s.name)}">${esc(s.name)} <b>${s.views}</b><i>${s.visitors} чел.</i></button>`).join("");
  const { where, sort } = visitView;
  const people = v.people.filter((p) => !where || p.where === where).sort(VISIT_SORT[sort][1]);
  const rows = people.map((p) => `
    <div class="vrow${p.where === "VPN" ? " vrow--vpn" : ""}" data-visit="who:${esc(p.ip)} ${esc(p.browser)}" tabindex="0" role="button">
      <div><b>${esc(p.name || p.device)}</b>${p.where === "VPN" ? ' <span class="badge badge--ok">VPN</span>' : ""}<small>${p.where === "VPN" ? "" : `${esc(p.where)} · `}<code data-copy="${esc(p.ip)}">${esc(p.ip)}</code></small>${place(p.geo)}</div>
      <div class="vrow__sites">${esc(p.sites.map((s) => s.name).join(", ") || "—")}<small>${count(p.views, "страница", "страницы", "страниц")} · ${esc(fmtAgo(p.last))}</small></div>
    </div>`).join("");
  const tabs = [["", "Все"], ["VPN", "VPN"], ["дом", "Дом"], ["интернет", "Интернет"]].map(([key, label]) =>
    `<button type="button" class="range__btn${where === key ? " is-active" : ""}" data-where="${key}" aria-pressed="${where === key}">${label} ${key ? v.people.filter((p) => p.where === key).length : v.people.length}</button>`).join("");
  const sorts = Object.entries(VISIT_SORT).map(([key, [label]]) => `<option value="${key}"${sort === key ? " selected" : ""}>${label}</option>`).join("");
  return `
    <article class="dcard">
      <div class="dcard__head">
        <div class="dcard__title"><span>Посетители</span></div>
        <span class="dcard__sub">${count(v.visitors, "устройство", "устройства", "устройств")} · ${count(v.views, "страница", "страницы", "страниц")}</span>
      </div>
      ${renderVpn(vpn)}
      ${sites ? `<div class="site-chips">${sites}</div>` : ""}
      <div class="vlist-tools"><div class="range" role="group" aria-label="Откуда зашли">${tabs}</div><select id="visit-sort" aria-label="Порядок списка">${sorts}</select></div>
      <div class="vlist">${rows || '<p class="muted">Никого за сутки</p>'}</div>
    </article>`;
}

/* Окошко с подробностями: кто, откуда, с чего и что делал. Мышью — при наведении, пальцем — по нажатию. */
const hm = (t) => new Date(t * 1000).toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" });
const WHERE = { "дом": "домашняя сеть", VPN: "через VPN", "интернет": "из интернета", "сервер": "с самого сервера" };

const visitWho = (p) => `
  <h3>${esc(p.name || p.device)}</h3>
  <dl class="kv">
    <dt>Откуда</dt><dd>${esc(WHERE[p.where] || p.where)} · <code data-copy="${esc(p.ip)}">${esc(p.ip)}</code></dd>
    ${p.geo ? `<dt>Страна</dt><dd>${place(p.geo)}</dd>` : ""}
    ${p.host ? `<dt>Провайдер</dt><dd>${esc(p.host)}</dd>` : ""}
    <dt>Устройство</dt><dd>${esc(p.browser || p.device)}</dd>
  </dl>`;

const visitStay = (s) => `
  <dl class="kv">
    <dt>Когда</dt><dd>${hm(s.first)}${hm(s.first) === hm(s.last) ? "" : ` – ${hm(s.last)}`} · ${esc(fmtAgo(s.last))}</dd>
    <dt>Открыто</dt><dd>${count(s.views, "страница", "страницы", "страниц")} · ${fmtBytes(s.bytes)}</dd>
    ${s.ref ? `<dt>Пришёл с</dt><dd>${esc(s.ref)}</dd>` : ""}
  </dl>
  <ul class="visit-log">${s.log.map((l) => `<li${l.page ? "" : ' class="is-action"'}><time>${hm(l.time)}</time><span>${l.what === "/" ? "главная страница" : esc(l.what)}</span><i>${l.n > 1 ? `×${l.n}` : ""}</i></li>`).join("")}</ul>`;

function visitDetails(id) {
  const people = state.visits?.people || [];
  if (id.startsWith("site:")) {
    const name = id.slice(5);
    const found = people.flatMap((p) => p.sites.filter((s) => s.name === name).map((s) => [p, s]));
    return found.map(([p, s]) => `<section class="visit-pop__one">${visitWho(p)}${visitStay(s)}</section>`).join("");
  }
  const p = people.find((x) => `who:${x.ip} ${x.browser}` === id);
  return p ? visitWho(p) + p.sites.map((s) => `<section class="visit-pop__one"><h3>${esc(s.name)}</h3>${visitStay(s)}</section>`).join("") : "";
}

function setupVisitPop() {
  const pop = $("visit-pop"), box = $("visits");
  let timer = 0, openId = "";
  const hide = () => {
    clearTimeout(timer);
    pop.hidden = true;
    openId = "";
    box.querySelector("[data-visit].is-active")?.classList.remove("is-active");
  };
  const show = (el) => {
    const html = visitDetails(el.dataset.visit);
    if (!html) return;
    hide();
    openId = el.dataset.visit;
    el.classList.add("is-active");
    pop.innerHTML = html;
    pop.hidden = false;
    pop.scrollTop = 0;
    // Под строкой или над ней — где больше места; саму строку не закрывает, длинное прокручивается
    const r = el.getBoundingClientRect(), gap = 18;
    const below = innerHeight - r.bottom - gap, above = r.top - gap;
    pop.style.maxHeight = "";
    const under = pop.offsetHeight <= below || below >= above;
    pop.style.maxHeight = `${Math.min(460, under ? below : above)}px`;
    pop.style.top = `${under ? r.bottom + 6 : r.top - 6 - pop.offsetHeight}px`;
    pop.style.left = `${Math.max(12, Math.min(r.left, innerWidth - pop.offsetWidth - 12))}px`;
  };
  const later = (fn, ms) => { clearTimeout(timer); timer = setTimeout(fn, ms); };

  box.addEventListener("pointerover", (event) => {
    const el = event.target.closest("[data-visit]");
    if (event.pointerType !== "mouse" || !el) return;
    if (el.dataset.visit === openId) clearTimeout(timer); else later(() => show(el), 200);
  });
  box.addEventListener("pointerout", (event) => { if (event.pointerType === "mouse") later(hide, 250); });
  pop.addEventListener("pointerenter", () => clearTimeout(timer)); // в окошко можно зайти мышью и прокрутить его
  pop.addEventListener("pointerleave", (event) => { if (event.pointerType === "mouse") later(hide, 250); });

  document.addEventListener("click", (event) => {
    const el = event.target.closest("#visits [data-visit]");
    if (event.target.closest("#visit-pop, [data-copy]")) return;
    if (!el) hide();
    else if (el.dataset.visit !== openId) show(el);
    else if (event.pointerType !== "mouse") hide();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") hide();
    if (event.key === "Enter" && event.target.matches?.("div[data-visit]")) show(event.target);
  });
  addEventListener("scroll", () => { if (openId) hide(); }, { passive: true });
}
setupVisitPop();

$("visits").addEventListener("click", (event) => {
  const tab = event.target.closest("[data-where]");
  if (tab) { visitView.where = tab.dataset.where; state.renderVisits(); }
});
$("visits").addEventListener("change", (event) => {
  if (event.target.id === "visit-sort") { visitView.sort = event.target.value; state.renderVisits(); }
});

// Флаг картинкой: Windows не рисует флаги-эмодзи. Место по IP примерное.
const place = (g) => g ? `<small title="Примерно, по базе IP-адресов"><img class="flag" src="https://flagcdn.com/20x15/${esc(g.code)}.png" alt="">${esc([g.country, g.city].filter(Boolean).join(", "))}</small>` : "";

// Ступени банов: час → сутки → чёрный список; ступень общая у соседних адресов
const BAN_STEP = [["бан на час", "warn"], ["бан на сутки", "bad"], ["чёрный список", "black"]];
const BAN_NEXT = ["час", "сутки", "чёрный список"];

function renderBan(b) {
  const [label, cls] = BAN_STEP[b.step];
  return `
        <div class="vrow">
          <div><code data-copy="${esc(b.ip)}">${esc(b.ip)}</code>${place(b.geo)}</div>
          <div>${b.active ? `<span class="badge badge--${cls}">${label}</span>` : '<span class="badge badge--off">отпущен</span>'}
            <small>${esc(b.where)} · ${esc(fmtAgo(b.time))}${b.step < 2 ? ` · в следующий раз: ${BAN_NEXT[b.next]}` : ""}</small></div>
        </div>`;
}

function renderGuard(f, bots) {
  const f2b = f?.available ? `
      <dl class="kv">
        <dt>Сейчас в бане</dt><dd>на час: <b>${f.hour}</b> · на сутки: <b>${f.day}</b> · чёрный список: <b>${f.black}</b></dd>
        <dt>Банов за сутки</dt><dd>${f.bans_24h} · ${count(f.ips_24h, "адрес", "адреса", "адресов")}</dd>
      </dl>
      <div class="vlist">${f.list.map(renderBan).join("") || '<p class="muted">За сутки никого</p>'}</div>
      ${f.black ? `<div class="dcard__head dcard__head--sub"><div class="dcard__title"><span>Чёрный список</span></div>
        <span class="dcard__sub">${count(f.black, "адрес", "адреса", "адресов")}${f.black > f.blacklist.length ? ` · последние ${f.blacklist.length}` : ""}</span></div>
      <div class="vlist">${f.blacklist.map(renderBan).join("")}</div>` : ""}`
    : `<p class="muted">База fail2ban недоступна: ${esc(f?.error || "нет данных")}</p>`;
  const b = bots?.top?.length ? `
      <div class="dcard__head dcard__head--sub"><div class="dcard__title"><span>Боты и сканеры у сайтов</span></div>
        <span class="dcard__sub">${count(bots.requests, "запрос", "запроса", "запросов")} с ${count(bots.ips, "адреса", "адресов", "адресов")}</span></div>
      <div class="vlist">${bots.top.map((x) => `
        <div class="vrow">
          <div><code data-copy="${esc(x.ip)}">${esc(x.ip)}</code>${place(x.geo)}
            ${x.geo?.org ? `<small title="Кому принадлежит адрес. Запросы мог делать арендатор сервера, а не владелец">${esc(x.geo.org)}${x.geo.hosting ? " · дата-центр" : ""}</small>` : ""}</div>
          <div>${x.probe ? '<span class="badge badge--bad">искал секреты и дыры</span>'
            : x.known ? '<span class="badge badge--off">известный сканер</span>' : '<span class="badge badge--warn">похоже на бота</span>'}
            <small>${esc(x.sites.join(", ") || "—")} · ${count(x.requests, "запрос", "запроса", "запросов")} · ${esc(fmtAgo(x.last))}</small>
            <small class="mono">${esc(x.path || "—")}</small></div>
        </div>`).join("")}</div>` : "";
  return `
    <article class="dcard">
      <div class="dcard__head"><div class="dcard__title"><span>Fail2ban · SSH и сайты</span></div></div>
      ${f2b}${b}
    </article>`;
}

async function loadVisits() {
  const box = document.getElementById("visits");
  if (!box) return;
  try {
    const res = await fetch("/api/visits", { cache: "no-store" });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    state.visits = data.visits;
    state.renderVisits = () => patch(box, renderVisitors(data.visits, data.vpn) + renderGuard(data.fail2ban, data.visits?.bots));
    state.renderVisits();
  } catch (err) {
    patch(box, `<article class="dcard"><p class="muted">Нет данных: ${esc(err.message)}</p></article>`);
  }
}

loadVisits();
setInterval(() => { if (!document.hidden) loadVisits(); }, 60000);
