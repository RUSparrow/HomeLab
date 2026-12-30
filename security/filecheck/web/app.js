// Проверка файлов: загрузка, очередь, отчёт. Всё, что пришло из проверяемого файла (имена, строки, адреса),
// вставляется только через esc() — это данные злоумышленника.
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const HDR = { "X-FileCheck": "1" };
const VERDICT = { danger: "Опасно", suspicious: "Подозрительно", unknown: "Нет данных", clean: "Чисто" };
const LEVEL = { fast: "быстрая", deep: "глубокая", sandbox: "песочница" };

// Ссылки меню HomeLab: тот же хост, свой порт
document.querySelectorAll(".lab-nav [data-port]:not([aria-current])").forEach((a) => {
  a.href = `${location.protocol}//${location.hostname}:${a.dataset.port}${a.dataset.path || "/"}`;
});

function size(n) {
  if (n == null) return "";
  const u = ["Б", "КБ", "МБ", "ГБ"];
  let i = 0;
  while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
  return `${n.toFixed(i && n < 10 ? 1 : 0)} ${u[i]}`;
}
const when = (t) => new Date(t * 1000).toLocaleString("ru-RU", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
const badge = (v) => v ? `<span class="badge v-${esc(v)}">${esc(VERDICT[v] || v)}</span>` : `<span class="badge v-wait">проверяется</span>`;

async function api(path, opts = {}) {
  const r = await fetch(path, opts);
  const body = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(body.detail || `HTTP ${r.status}`);
  return body;
}

// ---------- Главная ----------
const form = $("form"), fileInput = $("file"), drop = $("drop");
function pick(f) {
  if (!f) return;
  const dt = new DataTransfer(); dt.items.add(f); fileInput.files = dt.files;
  $("dropTitle").textContent = f.name;
  $("dropHint").textContent = size(f.size);
  drop.classList.add("has");
  $("go").disabled = false;
}
// Пустая форма: после отправки прошлый файл не должен оставаться выбранным
const EMPTY = [$("dropTitle").textContent, $("dropHint").textContent];
function clearForm() {
  form.reset();
  [$("dropTitle").textContent, $("dropHint").textContent] = EMPTY;
  drop.classList.remove("has");
  $("go").disabled = true;
  status("");
}
fileInput.addEventListener("change", () => pick(fileInput.files[0]));
["dragenter", "dragover"].forEach((e) => drop.addEventListener(e, (ev) => { ev.preventDefault(); drop.classList.add("drag"); }));
["dragleave", "drop"].forEach((e) => drop.addEventListener(e, () => drop.classList.remove("drag")));
drop.addEventListener("drop", (ev) => { ev.preventDefault(); pick(ev.dataTransfer.files[0]); });

// Уход со страницы обрывает отправку файла (саму проверку — нет, она идёт на сервере)
let uploading = false;
window.addEventListener("beforeunload", (ev) => { if (uploading) ev.preventDefault(); });

form.addEventListener("submit", (ev) => {
  ev.preventDefault();
  const f = fileInput.files[0];
  if (!f) return;
  const fd = new FormData();
  fd.append("file", f);
  fd.append("level", form.level.value);
  fd.append("password", $("password").value);
  $("go").disabled = true;
  uploading = true;
  // XHR, а не fetch: у fetch нет прогресса отправки
  const xhr = new XMLHttpRequest();
  xhr.open("POST", "/api/scan");
  xhr.setRequestHeader("X-FileCheck", "1");
  xhr.upload.onprogress = (e) => { if (e.lengthComputable) status(`Загрузка… ${Math.round(e.loaded / e.total * 100)}% · не закрывайте страницу, пока файл не загрузится`); };
  xhr.onloadend = () => { uploading = false; };
  xhr.onload = () => {
    $("go").disabled = false;
    let body = {};
    try { body = JSON.parse(xhr.responseText); } catch { /* пусто */ }
    if (xhr.status !== 200) return status(body.detail || `Ошибка ${xhr.status}`, true);
    clearForm();
    location.hash = `#/r/${body.id}`;
  };
  xhr.onerror = () => { $("go").disabled = false; status("Не удалось отправить файл", true); };
  status("Загрузка…");
  xhr.send(fd);
});
function status(text, err = false) { $("status").textContent = text; $("status").classList.toggle("err", err); }

async function showHome() {
  clearTimeout(timer);
  $("home").hidden = false; $("report").hidden = $("again").hidden = true;
  document.title = "Проверка файлов";
  try {
    const jobs = await api("/api/jobs?limit=30");
    if (location.hash.startsWith("#/r/")) return;
    const running = jobs.filter((j) => j.status === "queued" || j.status === "running");
    $("active").hidden = !running.length;
    $("active").innerHTML = `<h2>Сейчас проверяется</h2>` + running.map((j) => `
      <a class="hrow" href="#/r/${esc(j.id)}">
        <div class="spinner" aria-hidden="true"></div>
        <span class="hrow__name">${esc(j.name)}</span>
        <span class="hrow__meta">${esc(j.stage)} · ${mmss(Date.now() / 1000 - j.created)}</span>
        <span class="hrow__open">Открыть</span>
      </a>`).join("");
    clearTimeout(timer);
    if (running.length) timer = setTimeout(showHome, 3000);
    if (!jobs.length) return;
    $("history").innerHTML = jobs.map((j) => `
      <a class="hrow" href="#/r/${esc(j.id)}">
        ${j.status === "error" ? '<span class="badge v-danger">ошибка</span>' : badge(j.verdict && j.status === "done" ? j.verdict : null)}
        <span class="hrow__name">${esc(j.name)}</span>
        <span class="hrow__meta">${j.status === "done" ? `${j.score}/100 · ` : ""}${esc(LEVEL[j.level])} · ${size(j.size)}</span>
        <span class="hrow__meta">${when(j.created)}</span>
      </a>`).join("");
  } catch (e) { $("history").innerHTML = `<p class="muted">Не загрузилась история: ${esc(e.message)}</p>`; }
}

// ---------- Отчёт ----------
let timer = null;
async function showReport(id) {
  $("home").hidden = true; $("report").hidden = $("again").hidden = false;
  clearTimeout(timer);
  let j;
  try { j = await api(`/api/jobs/${encodeURIComponent(id)}`); }
  catch (e) { $("report").innerHTML = `<div class="card"><p>Не нашёл проверку: ${esc(e.message)}</p></div>`; return; }
  if (location.hash !== `#/r/${id}`) return;
  if (j.status === "error") {
    $("report").innerHTML = `<div class="card"><h2>Проверка не удалась</h2><p class="muted">${esc(j.name)}</p><pre class="mono">${esc(j.error)}</pre></div>`;
    return;
  }
  if (j.status !== "done") {
    document.title = `Проверяю… ${j.name}`;
    $("report").innerHTML = progressCard(j);
    timer = setTimeout(() => showReport(id), 1500);
    return;
  }
  render(j, j.report);
  // Пересказ Claude пишется после отчёта (служба на хосте) — ждём его до 4 минут
  if (!j.report.ai && Date.now() / 1000 - (j.finished || 0) < 240) timer = setTimeout(() => showReport(id), 4000);
}

const mmss = (sec) => `${Math.floor(sec / 60)}:${String(Math.floor(sec % 60)).padStart(2, "0")}`;
const ICON = { done: "✓", run: "", todo: "○", skip: "—", timeout: "⏱" };

function progressCard(j) {
  const p = j.progress;
  const now = Date.now() / 1000;
  const hint = j.level === "deep" ? "Глубокая проверка обычно идёт 2–5 минут, большие установщики — до 15."
    : "Быстрая проверка обычно занимает до минуты.";
  const head = j.status === "queued"
    ? `в очереди${j.queue ? `, перед вами ${j.queue}` : ", сейчас начнётся"}`
    : `идёт ${mmss(now - (p?.started || j.created))}`;
  const steps = (p?.steps || []).map((s) => {
    const counted = s.state === "run" && s.total;
    const pct = counted ? Math.round((s.done || 0) / s.total * 100) : 0;
    return `<li class="step step--${esc(s.state)}">
      <span class="step__icon" aria-hidden="true">${s.state === "run" ? '<span class="dot"></span>' : ICON[s.state] || ""}</span>
      <div class="step__body">
        <div class="step__title">${esc(s.title)}${s.seconds != null && s.state !== "run" ? ` <span class="muted">· ${s.seconds} с</span>` : ""}
          ${s.state === "run" && s.t0 ? ` <span class="muted">· ${mmss(now - s.t0)}${s.limit ? ` из ${mmss(s.limit)} на файл` : ""}</span>` : ""}</div>
        ${counted ? `<div class="pbar"><span style="width:${pct}%"></span></div><div class="muted step__note">${s.done || 0} из ${s.total}</div>` : ""}
        ${s.note ? `<div class="step__note">${esc(s.note)}</div>` : ""}
        ${s.state === "run" && s.current ? `<div class="step__note muted mono">${esc(s.current)}</div>` : ""}
      </div></li>`;
  }).join("");
  return `<div class="card">
    <div class="progress"><div class="spinner" aria-hidden="true"></div>
      <div><h2 style="margin:0">${esc(j.name)}</h2>
      <p class="muted" style="margin:2px 0 0">${esc(LEVEL[j.level])} проверка · ${size(j.size)} · ${head}</p></div></div>
    ${steps ? `<ol class="steps">${steps}</ol>` : ""}
    ${p?.notes?.length ? `<ul class="warns">${p.notes.map((n) => `<li>${esc(n)}</li>`).join("")}</ul>` : ""}
    <p class="muted" style="font-size:.84rem;margin:12px 0 0">${hint} Страницу можно закрыть — отчёт останется в «Последних проверках».</p>
  </div>`;
}

function aiCard(j, r) {
  const a = r.ai;
  if (!a) {
    return Date.now() / 1000 - (j.finished || 0) < 240
      ? `<section class="card progress"><div class="spinner" aria-hidden="true"></div><div><h2 style="margin:0">Простыми словами</h2>
         <p class="muted" style="margin:2px 0 0">Claude пишет объяснение по найденному, обычно до минуты…</p></div></section>` : "";
  }
  if (a.error) return `<section class="card"><h2>Простыми словами</h2><p class="muted">Объяснение сейчас недоступно (${esc(a.error)}). Оценка выше от этого не зависит; попробую ещё раз через час.</p></section>`;
  const list = (xs) => xs?.length ? `<ul>${xs.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : "";
  return `<section class="card ai">
    <h2>Простыми словами</h2>
    <p>${esc(a.what)}</p>
    ${a.danger?.length ? `<h3>Что опасного</h3>${list(a.danger)}` : ""}
    <h3>Куда могут уходить данные</h3><p>${esc(a.data)}</p>
    <h3>Ставить или нет</h3><p>${esc(a.install)}</p>
    ${a.if_installed?.length ? `<h3>Если уже запускал</h3>${list(a.if_installed)}` : ""}
    <p class="ai__note">Пересказ написал Claude по результатам проверок выше. Вердикт и баллы ставят правила, ИИ их не меняет.</p>
  </section>`;
}

function render(j, r) {
  document.title = `${VERDICT[r.verdict]} — ${r.name}`;
  const lk = r.lookups || {};
  const ext = [
    `<a class="btn" href="https://www.virustotal.com/gui/file/${esc(r.sha256)}" target="_blank" rel="noopener noreferrer">VirusTotal</a>`,
    `<a class="btn" href="https://bazaar.abuse.ch/sample/${esc(r.sha256)}/" target="_blank" rel="noopener noreferrer">MalwareBazaar</a>`,
  ].join("");
  $("report").innerHTML = `
    <section class="card">
      <div class="hero ${esc(r.verdict)}">
        <div class="meter" style="--v:${Math.max(r.score, 2)}" role="img" aria-label="Оценка ${r.score} из 100"><span>${r.score}<small>из 100</small></span></div>
        <div>
          <h1>${esc(r.verdict_title)}</h1>
          <p>${esc(r.verdict_text)}</p>
          <div class="facts">
            <span><b>${esc(r.name)}</b></span><span>${size(r.size)}</span>
            <span>${esc(LEVEL[r.level])} проверка · ${r.duration} с</span>
            <span>файлов внутри: ${r.files.length - 1}</span><span>${when(r.created)}</span>
          </div>
        </div>
      </div>
      ${r.limits?.length ? `<ul class="warns">${r.limits.map((n) => `<li>${esc(n)}</li>`).join("")}</ul>` : ""}
      <div class="actions">
        ${r.level === "fast" ? `<button class="btn" data-rescan="deep" ${j.sample ? "" : "disabled"}>Проверить глубже</button>` : ""}
        <button class="btn" data-rescan="${esc(r.level)}" ${j.sample ? "" : "disabled"}>Проверить заново</button>
        <a class="btn" href="/api/jobs/${esc(r.job)}" target="_blank">JSON</a>
      </div>
    </section>

    ${aiCard(j, r)}

    <section class="card">
      <h2>Почему такая оценка</h2>
      ${r.reasons.length ? `<div class="reasons">${r.reasons.map(reason).join("")}</div>` : `<p class="muted">Ни одна проверка ничего не нашла.</p>`}
      ${r.trusted.length ? `<ul class="trusted">${r.trusted.map((t) => `<li>${esc(t)}</li>`).join("")}</ul>` : ""}
    </section>

    ${iocs(r.iocs)}

    <section class="card">
      <h2>Что внутри</h2>
      <div class="tree">${tree(r.files)}</div>
      ${r.limits?.length ? `<p class="muted">${r.limits.map(esc).join("; ")}</p>` : ""}
    </section>

    <section class="cols">
      <div class="card">
        <h2>Хэш в базах</h2>
        <dl class="kv">
          <dt>SHA-256</dt><dd class="mono">${esc(r.sha256)}</dd>
          <dt>MD5</dt><dd class="mono">${esc(r.md5)}</dd>
          <dt>MalwareBazaar</dt><dd>${lookupText(lk.malwarebazaar?.[r.sha256], lk.malwarebazaar_off, "mb")}</dd>
          <dt>VirusTotal</dt><dd>${lookupText(lk.virustotal?.[r.sha256], lk.virustotal_off, "vt")}</dd>
          <dt>CIRCL</dt><dd>${lk.circl?.[r.sha256] ? `известный чистый файл: ${esc(lk.circl[r.sha256])}` : lk.circl ? "не знает этот файл" : esc(lk.circl_error || "—")}</dd>
        </dl>
        <p class="muted" style="font-size:.82rem">${esc(lk.sent || "")}</p>
        <div class="links">${ext}</div>
      </div>
      <div class="card">
        <h2>Чем проверяли</h2>
        <dl class="kv">${Object.entries(r.tools).map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v || "не запускался")}</dd>`).join("")}</dl>
      </div>
    </section>`;
  $("report").querySelectorAll("[data-rescan]").forEach((b) => b.addEventListener("click", async () => {
    b.disabled = true;
    const fd = new FormData(); fd.append("level", b.dataset.rescan);
    try { const x = await api(`/api/jobs/${encodeURIComponent(r.job)}/rescan`, { method: "POST", body: fd, headers: HDR }); location.hash = `#/r/${x.id}`; }
    catch (e) { b.disabled = false; alert(e.message); }
  }));
}

function lookupText(x, off, kind) {
  if (off) return `<span class="muted">${esc(off)}</span>`;
  if (!x) return "—";
  if (x.error) return `ошибка: ${esc(x.error)}`;
  if (!x.found) return "не знает этот файл";
  if (kind === "mb") return `<b class="v-danger">известный вредонос ${esc(x.signature || "")}</b> ${esc((x.tags || []).join(", "))}`;
  return `${x.malicious ? `<b class="v-danger">${x.malicious}</b>` : "0"} из ${x.total} антивирусов считают опасным ${x.label ? `(${esc(x.label)})` : ""}`;
}

function reason(x) {
  const cls = x.points >= 30 ? "hi" : x.points >= 10 ? "mid" : x.points <= 0 ? "zero" : "";
  const files = (x.files || []).filter(Boolean);
  return `<article class="reason">
    <div class="pts ${cls}" title="${x.counted !== x.points ? `в оценку вошло ${x.counted}: у этой группы признаков есть потолок` : ""}">+${x.points}</div>
    <div>
      <h3>${esc(x.title)}</h3>
      <p>${esc(x.explain)}</p>
      ${x.evidence?.length ? `<div class="ev">${x.evidence.filter(Boolean).map((e) => `<code>${esc(e)}</code>`).join("")}</div>` : ""}
      ${files.length ? `<div class="where">Где: ${files.slice(0, 5).map(esc).join(", ")}${files.length > 5 ? ` и ещё ${files.length - 5}` : ""}</div>` : ""}
    </div>
  </article>`;
}

const IOC_TITLES = {
  telegram_tokens: "Токены Telegram-ботов", discord_webhooks: "Discord-вебхуки",
  urls: "Адреса (URL)", domains: "Домены", ips: "IP-адреса",
};
function iocs(all) {
  const keys = Object.keys(IOC_TITLES).filter((k) => all?.[k]?.length);
  if (!keys.length) return "";
  const hot = new Set(["telegram_tokens", "discord_webhooks"]);
  return `<section class="card"><h2>Куда может уходить информация</h2>
    <p class="muted" style="margin-top:-6px">Адреса и ключи, найденные внутри файлов. Не каждый адрес — угроза: у честных программ это сайт разработчика и обновления.</p>
    ${keys.map((k) => `<div class="ioc-group"><h3>${IOC_TITLES[k]} (${all[k].length})</h3><ul>
      ${all[k].slice(0, 40).map((x) => `<li class="${hot.has(k) ? "hot" : ""}">${esc(x.value)} <span>— ${x.files.slice(0, 2).map(esc).join(", ")}</span></li>`).join("")}
      ${all[k].length > 40 ? `<li><span>и ещё ${all[k].length - 40}</span></li>` : ""}</ul></div>`).join("")}
  </section>`;
}

// ---------- Дерево распакованных файлов ----------
function tree(files) {
  const kids = {};
  files.forEach((f) => (kids[f.parent ?? "root"] ||= []).push(f));
  const pts = (f) => f.findings.reduce((s, x) => s + x.points, 0);
  const hot = {};
  const mark = (f) => (hot[f.id] = pts(f) + (kids[f.id] || []).reduce((s, c) => s + mark(c), 0));
  (kids.root || []).forEach(mark);
  const node = (f) => {
    const p = pts(f), sub = kids[f.id] || [];
    const sig = f.signature;
    const tags = [
      f.clamav ? `<span class="badge v-danger">ClamAV</span>` : "",
      p >= 30 ? `<span class="badge v-danger">+${p}</span>` : p >= 10 ? `<span class="badge v-suspicious">+${p}</span>` : "",
      sig?.valid ? `<span class="badge v-clean" title="${esc(sig.subject)}">подпись</span>` : sig?.signed ? `<span class="badge v-suspicious">подпись не сходится</span>` : "",
    ].join("");
    const open = f.parent == null || (hot[f.id] >= 10 && sub.length) ? "open" : "";
    const info = [
      ["Тип", f.type], ["SHA-256", `<span class="mono">${esc(f.sha256)}</span>`, true],
      f.die?.some((d) => !d.string.startsWith("Unknown")) && ["Сборка", f.die.filter((d) => !d.string.startsWith("Unknown")).map((d) => d.string).join("; ")],
      f.archive && ["Архив", `${f.archive.type}, файлов: ${f.archive.entries}, распаковано ${size(f.archive.unpacked_size)}${f.archive.encrypted ? ", под паролем" : ""}`],
      f.unpack && ["Распаковка", f.unpack],
      sig?.signed && ["Подпись", `${sig.signer || "?"} — ${sig.valid ? "верна" : "НЕ сходится: " + (sig.error || sig.status)}`],
      f.pe && !f.pe.error && ["PE", `${f.pe.machine}${f.pe.dotnet ? ", .NET" : ""}${f.pe.dll ? ", DLL" : ""}, импортов: ${f.pe.imports}${f.pe.overlay ? `, хвост ${size(f.pe.overlay)}` : ""}`],
      f.yara?.length && ["YARA", f.yara.map((y) => y.rule).join(", ")],
      f.ssdeep && ["ssdeep", `<span class="mono">${esc(f.ssdeep)}</span>`, true],
    ].filter(Boolean);
    const caps = f.capa?.capabilities?.length ? `<div class="more"><b>Умения по capa:</b><ul>${f.capa.capabilities.map((c) =>
      `<li>${esc(c.title)}: <span class="muted">${c.rules.slice(0, 8).map(esc).join("; ")}</span></li>`).join("")}</ul></div>`
      : f.capa?.error ? `<div class="more muted">capa: ${esc(f.capa.error)}</div>` : "";
    const finds = f.findings.length ? `<div class="more"><b>Находки:</b><ul>${f.findings.map((x) => `<li>+${x.points} ${esc(x.title)}</li>`).join("")}</ul></div>` : "";
    return `<details class="node" ${open}>
      <summary><span class="node__name" title="${esc(f.path || f.name)}">${esc(f.name)}</span><span>${tags}</span><span class="node__size">${size(f.size)}</span></summary>
      <div class="node__body">
        <dl class="kv">${info.map(([k, v, raw]) => `<dt>${k}</dt><dd>${raw ? v : esc(v)}</dd>`).join("")}</dl>
        ${finds}${caps}
        ${sub.length ? `<div class="more"><b>Внутри (${sub.length}):</b></div>${sub.sort((a, b) => hot[b.id] - hot[a.id]).slice(0, 300).map(node).join("")}${sub.length > 300 ? `<p class="muted">и ещё ${sub.length - 300}</p>` : ""}` : ""}
      </div>
    </details>`;
  };
  return (kids.root || []).map(node).join("");
}

// ---------- Маршруты ----------
function route() {
  const m = location.hash.match(/^#\/r\/([\w-]+)$/);
  if (m) showReport(m[1]); else { clearTimeout(timer); showHome(); }
}
window.addEventListener("hashchange", route);
route();
