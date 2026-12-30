// Передача файлов. Через сервер: загрузка кусками с докачкой, ссылка /f/<id>.
// Напрямую: ссылка /d/<комната>, WebRTC между браузерами; не соединились — те же куски через WebSocket сервера.
const $ = (id) => document.getElementById(id);
const PART = 32 << 20;             // кусок загрузки на сервер
const CHUNK = 64 << 10;            // кусок WebRTC: столько принимает любой браузер
const WINDOW = 8 << 20;            // напрямую: столько отправляем вперёд, пока получатель не записал
const IN_MEMORY = 1 << 30;         // напрямую без записи сразу на диск (Safari, Firefox, телефоны)
let limits = { file: 20 * 2 ** 30, public: "" };   // public — адрес сайта в интернете

// Язык: выбранный раньше, иначе первый подходящий из языков браузера, иначе английский
let lang = localStorage.getItem("lang");
if (!LANGS[lang]) lang = navigator.languages.map((l) => l.slice(0, 2)).find((l) => LANGS[l]) || "en";
const t = (key, vars = {}) => TEXT[lang][key].replace(/\{(\w+)\}/g, (_, k) => vars[k]);
document.documentElement.lang = lang;
document.title = t("title");
document.querySelectorAll("[data-t]").forEach((e) => { e.textContent = t(e.dataset.t); });
document.querySelectorAll("[data-label]").forEach((e) => { e.ariaLabel = t(e.dataset.label); });
$("lang").replaceChildren(...Object.entries(LANGS).map(([k, name]) => new Option(name, k, false, k === lang)));
$("lang").onchange = () => { localStorage.setItem("lang", $("lang").value); location.reload(); };

document.querySelectorAll(".lab-nav [data-port]:not([aria-current])").forEach((a) => {
  a.href = `${location.protocol}//${location.hostname}:${a.dataset.port}${a.dataset.path || "/"}`;
});

function size(n) {
  let i = 0;
  while (n >= 1024 && i < 3) { n /= 1024; i++; }
  return `${n.toLocaleString(lang, { maximumFractionDigits: i && n < 10 ? 1 : 0 })} ${t(`u${i}`)}`;
}
const when = (at) => new Date(at * 1000).toLocaleString(lang, { day: "numeric", month: "long", hour: "2-digit", minute: "2-digit" });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function el(tag, props = {}, ...children) {
  const e = Object.assign(document.createElement(tag), props);
  e.append(...children);
  return e;
}
const row = (name, meta, ...rest) => el("li", {}, el("span", { className: "name", textContent: name }), el("span", { className: "meta", textContent: meta }), ...rest);

async function api(path, opts) {
  const r = await fetch(path, opts);
  const body = await r.json().catch(() => ({}));
  if (!r.ok) throw Object.assign(new Error(reason(r.status, body.detail)), { status: r.status });
  return body;
}
const reason = (status, d) => d?.code ? t(`err_${d.code}`, { size: size(d.size) }) : t("err", { status });
const json = (body) => ({ method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

// Полоса, проценты, скорость и сколько осталось
function progress(bar, note, total) {
  const marks = [[performance.now(), null]];
  bar.hidden = false;
  return (done, extra = "") => {
    const now = performance.now();
    if (marks[0][1] === null) marks[0][1] = done;
    marks.push([now, done]);
    while (marks.length > 2 && now - marks[0][0] > 5000) marks.shift();
    const speed = (done - marks[0][1]) / Math.max(0.2, (now - marks[0][0]) / 1000);
    const left = speed > 0 ? (total - done) / speed : 0;
    bar.firstElementChild.style.width = `${total ? done / total * 100 : 100}%`;
    const parts = [t("of", { done: size(done), total: size(total) })];
    if (speed > 0 && done < total) {
      parts.push(t("perSec", { size: size(speed) }), left < 60 ? t("leftMin") : left < 3600 ? t("leftMins", { n: Math.round(left / 60) })
        : t("leftHours", { n: (left / 3600).toLocaleString(lang, { maximumFractionDigits: 1 }) }));
    }
    if (extra) parts.push(extra);
    note.textContent = parts.join(" · ");
  };
}

// Экран телефона не гаснет, пока идёт передача
let awake = false;
async function keepAwake(on) {
  awake = on;
  if (on && !document.hidden) await navigator.wakeLock?.request("screen").catch(() => {});
}
document.addEventListener("visibilitychange", () => { if (awake) keepAwake(true); });
let busy = false;
window.addEventListener("beforeunload", (e) => { if (busy) e.preventDefault(); });

// ---------- Отправка: форма ----------
let files = [];
function showPicked() {
  $("picked").hidden = !files.length;
  $("picked").replaceChildren(...files.map((f, i) => row(f.name, size(f.size),
    el("button", { type: "button", className: "x", textContent: "✕", ariaLabel: t("remove", { name: f.name }), onclick: () => { files.splice(i, 1); showPicked(); } }))));
  const big = files.find((f) => f.size > limits.file);
  fail(big && t("err_name", { name: big.name, size: size(limits.file) }));
  $("go").disabled = !files.length || !!big;
}
function fail(text) { $("error").hidden = !text; $("error").textContent = text || ""; }

function setupHome() {
  $("home").hidden = false;
  const add = (list) => { files.push(...list); showPicked(); };
  $("file").onchange = (e) => { add(e.target.files); e.target.value = ""; };
  const drop = $("drop");
  ["dragenter", "dragover"].forEach((n) => drop.addEventListener(n, (e) => { e.preventDefault(); drop.classList.add("drag"); }));
  ["dragleave", "drop"].forEach((n) => drop.addEventListener(n, () => drop.classList.remove("drag")));
  drop.addEventListener("drop", (e) => { e.preventDefault(); add(e.dataTransfer.files); });
  $("form").onchange = () => { $("opts").hidden = $("form").mode.value === "direct"; };
  $("form").onsubmit = (e) => {
    e.preventDefault();
    fail("");
    ($("form").mode.value === "direct" ? sendDirect : sendServer)().catch((err) => { stopWork(); fail(err.message); });
  };
  $("copy").onclick = async () => {
    $("link").select();
    await navigator.clipboard.writeText($("link").value);
    $("copy").textContent = t("copied");
    setTimeout(() => { $("copy").textContent = t("copy"); }, 1500);
  };
  $("again").onclick = () => { stopWork(); files = []; showPicked(); };
  $("pickHint").textContent = t("pickHint", { size: size(limits.file) });
  showMine();
}

let cancel = () => {};             // что остановить кнопкой «Отменить»
function startWork(title) {
  $("form").hidden = true;
  $("work").hidden = false;
  $("linkRow").hidden = $("homeLink").hidden = $("bar").hidden = true;
  $("workTitle").textContent = title;
  $("workNote").textContent = "";
  $("again").textContent = t("cancel");
  busy = true;
  keepAwake(true);
}
function stopWork() {
  cancel();
  cancel = () => {};
  $("form").hidden = false;
  $("work").hidden = true;
  busy = awake = false;
}
// Ссылка — всегда на адрес в интернете; дома показываем и местный, он быстрее
function showLink(path) {
  $("linkRow").hidden = false;
  $("link").value = (limits.public || location.origin) + path;
  $("homeLink").hidden = !limits.public || limits.public === location.origin;
  $("homeLink").replaceChildren(`${t("homeLink")} `, el("a", { href: path, textContent: location.origin + path }));
}

// ---------- Отправка через сервер ----------
function putPart(url, key, blob, onprogress, signal) {
  return new Promise((resolve, reject) => {        // XHR: у fetch нет прогресса отправки
    const x = new XMLHttpRequest();
    x.open("PUT", url);
    x.setRequestHeader("X-Key", key);
    x.responseType = "json";
    x.upload.onprogress = (e) => onprogress(e.loaded);
    x.onload = () => resolve({ status: x.status, body: x.response || {} });
    x.onerror = x.onabort = () => reject(new Error("offline"));
    signal.addEventListener("abort", () => x.abort());
    x.send(blob);
  });
}

async function sendServer() {
  startWork(t("uploading"));
  const stop = new AbortController();
  const list = files.slice(), total = list.reduce((s, f) => s + f.size, 0);
  const { id, key } = await api("/api/transfers", json({
    files: list.map((f) => ({ name: f.name, size: f.size })), hours: +$("hours").value, password: $("password").value,
  }));
  const remove = () => fetch(`/api/transfers/${id}`, { method: "DELETE", headers: { "X-Key": key } });
  cancel = () => { stop.abort(); remove(); };
  const show = progress($("bar"), $("workNote"), total);
  let before = 0;
  for (const [n, f] of list.entries()) {
    let at = 0, fails = 0;
    while (at < f.size) {
      let r;
      try {
        r = await putPart(`/api/transfers/${id}/files/${n}?offset=${at}`, key, f.slice(at, at + PART), (sent) => show(before + at + sent), stop.signal);
      } catch { r = { status: 0, body: {} }; }
      if (stop.signal.aborted) return;
      if (r.status === 200) { at = r.body.have; fails = 0; continue; }
      if (r.status === 409 && r.body.have !== at) { at = r.body.have; continue; }
      // Связь пропала или сервер перезапускается — ждём и продолжаем с того же места
      if (r.status && r.status !== 409 && r.status < 502) throw new Error(reason(r.status, r.body.detail));
      if (r.status === 507) throw new Error(reason(507, r.body.detail));
      if (++fails > 60) throw new Error(t("err_net"));
      if ((await f.slice(at, at + 1).arrayBuffer().catch(() => null)) === null) throw new Error(t("err_read", { name: f.name }));
      $("workNote").textContent = t("offline");
      await sleep(Math.min(1000 * fails, 5000));
    }
    before += f.size;
  }
  cancel = () => {};
  busy = awake = false;
  $("bar").hidden = true;
  $("workTitle").textContent = t("ready");
  const { expires } = await api(`/api/transfers/${id}`, { headers: { "X-Key": key } });
  $("workNote").textContent = t("readyNote", { date: when(expires) }) + ($("password").value ? ` ${t("pwApart")}` : "");
  $("again").textContent = t("sendMore");
  showLink(`/f/${id}`);
  const mine = readMine();
  mine.unshift({ id, key, name: list[0].name, count: list.length, size: total, expires });
  localStorage.setItem("transfers", JSON.stringify(mine));
  showMine();
}

function readMine() {
  try { return JSON.parse(localStorage.getItem("transfers") || "[]").filter((m) => m.expires > Date.now() / 1000); } catch { return []; }
}
const forget = (id) => localStorage.setItem("transfers", JSON.stringify(readMine().filter((m) => m.id !== id)));
function showMine() {
  const mine = readMine();
  $("mine").hidden = !mine.length;
  $("mineList").replaceChildren(...mine.map((m) => {
    const opts = { headers: { "X-Key": m.key } };
    const li = row("", `${size(m.size)} · ${t("until", { date: when(m.expires) })}`, el("button", {
      type: "button", className: "x", textContent: "✕", ariaLabel: `${t("removeServer")}: ${m.name}`, title: t("removeServer"),
      onclick: async () => {
        const r = await fetch(`/api/transfers/${m.id}`, { ...opts, method: "DELETE" });
        if (r.ok || r.status === 404) { forget(m.id); li.remove(); $("mine").hidden = !$("mineList").children.length; }
      },
    }));
    li.firstChild.append(el("a", { href: `/f/${m.id}`, textContent: m.count > 1 ? t("more", { name: m.name, n: m.count - 1 }) : m.name }));
    // Срок на сервере мог сократиться: после скачивания остаётся 4 часа
    api(`/api/transfers/${m.id}`, opts).then((now) => {
      if (now.downloaded) li.children[1].textContent = `${size(m.size)} · ${t("gotUntil", { date: when(now.expires) })}`;
    }, (err) => { if (err.status === 404) { forget(m.id); li.remove(); $("mine").hidden = !$("mineList").children.length; } });
    return li;
  }));
}

// ---------- Получение через сервер ----------
function getServer(id) {
  $("get").hidden = false;
  const url = `/api/transfers/${id}`;
  let timer;
  $("unlock").onsubmit = async (e) => {
    e.preventDefault();
    try {
      await api(`${url}/unlock`, json({ password: $("unlockPw").value }));
      $("getStatus").textContent = "";
      load();
    } catch (err) { $("getStatus").textContent = err.message; $("getStatus").className = "status err"; }
  };
  async function load() {
    clearTimeout(timer);
    let d;
    try { d = await api(url); } catch (err) {
      $("getTitle").textContent = t(err.status === 404 ? "dead" : "openFailed");
      $("getNote").textContent = err.status === 404 ? t("deadNote") : err.message;
      $("getList").replaceChildren();
      return;
    }
    $("unlock").hidden = !d.locked;
    if (d.locked) { $("getTitle").textContent = t("needPw"); $("getNote").textContent = t("needPwNote"); $("unlockPw").focus(); return; }
    $("getTitle").textContent = d.files.length > 1 ? t("gotN", { n: d.files.length }) : t("got1");
    $("getNote").textContent = !d.expires ? t("stillUp") : t(d.downloaded ? "getDone" : "getNote", { date: when(d.expires) });
    $("getList").replaceChildren(...d.files.map((f, n) => row(f.name, size(f.size), f.have === f.size
      ? el("a", { className: "btn btn--primary", href: `${url}/files/${n}`, download: f.name, textContent: t("download"),
        onclick: () => { timer ??= setTimeout(load, 15000); } })
      : el("span", { className: "meta", textContent: t("uploaded", { n: Math.floor(f.have / f.size * 100) }) }))));
    // Ждём конца загрузки; после «Скачать» — пока сервер не отметит, что скачано всё
    timer = !d.expires ? setTimeout(load, 3000) : timer && !d.downloaded ? setTimeout(load, 15000) : undefined;
  }
  load();
}

// ---------- Напрямую: общее ----------
const socket = (room, role) => {
  const ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/api/direct/${room}?role=${role}`);
  ws.binaryType = "arraybuffer";
  ws.say = (m) => { if (ws.readyState === 1) ws.send(JSON.stringify(m)); };
  return ws;
};
// STUN сообщает браузеру его внешний адрес: без него через интернет напрямую не соединиться. Сами файлы туда не идут
function peerConnection(ws) {
  const pc = new RTCPeerConnection({ iceServers: [{ urls: "stun:stun.cloudflare.com:3478" }] });
  const early = [];
  pc.onicecandidate = (e) => ws.say({ type: "ice", ice: e.candidate });
  pc.signal = async (m) => {
    if (m.type === "ice") { if (pc.remoteDescription) await pc.addIceCandidate(m.ice); else early.push(m.ice); return; }
    await pc.setRemoteDescription(m.sdp);
    if (m.sdp.type === "offer") { await pc.setLocalDescription(); ws.say({ type: "sdp", sdp: pc.localDescription }); }
    for (const ice of early.splice(0)) await pc.addIceCandidate(ice);
  };
  return pc;
}

// ---------- Напрямую: отправитель ----------
async function sendDirect() {
  const list = files.slice();
  const room = Array.from(crypto.getRandomValues(new Uint8Array(12)), (b) => (b % 32).toString(32)).join("");
  let ws, pc, dc, job = null, closed = false;
  startWork(t("dWait"));
  showLink(`/d/${room}`);
  const idle = (text) => { $("bar").hidden = true; $("workNote").textContent = text; };

  async function send(m) {
    const f = list[m.n], me = job = { acked: 0, wake: () => {} };
    if (!f) return;
    const out = dc?.readyState === "open" ? dc : ws;
    const how = t(out === dc ? "viaP2p" : "viaRelay");
    const show = progress($("bar"), $("workNote"), f.size);
    $("workTitle").textContent = t("dSending", { name: f.name });
    out.send(JSON.stringify({ type: "start", job: m.job }));
    for (let at = 0; at < f.size;) {
      const block = await f.slice(at, at + (4 << 20)).arrayBuffer();
      for (let i = 0; i < block.byteLength; i += CHUNK) {
        while (job === me && at + i - me.acked >= WINDOW) await new Promise((r) => { me.wake = r; });
        if (job !== me || out.readyState !== (out === dc ? "open" : 1)) return;
        out.send(block.slice(i, i + CHUNK));
      }
      at += block.byteLength;
      show(me.acked, how);
    }
  }
  function ack(m) {
    if (!job) return;
    job.acked = m.bytes;
    job.wake();
  }
  function drop() { const j = job; job = null; j?.wake(); pc?.close(); pc = dc = null; }

  function connect() {
    ws = socket(room, "send");
    ws.onmessage = async (e) => {
      const m = JSON.parse(e.data);
      if (m.type === "alone") idle(t("dWaitNote"));
      if (m.type === "peer") {
        drop();
        idle(t("dHere"));
        ws.say({ type: "files", files: list.map((f) => ({ name: f.name, size: f.size })) });
        pc = peerConnection(ws);
        dc = pc.createDataChannel("file");
        await pc.setLocalDescription();
        ws.say({ type: "sdp", sdp: pc.localDescription });
      }
      if (m.type === "sdp" || m.type === "ice") pc?.signal(m).catch(console.warn);
      if (m.type === "get") send(m).catch((err) => { drop(); ws.say({ type: "failed" }); $("workTitle").textContent = t("dBroken"); idle(err.message); });
      if (m.type === "ack") ack(m);
      if (m.type === "done") { job = null; $("workTitle").textContent = t("dSent", { name: list[m.n].name }); idle(t("dSentNote")); $("again").textContent = t("finish"); }
      if (m.type === "gone") { const cut = job; drop(); $("workTitle").textContent = t(cut ? "dLeft" : "dWait"); idle(t("dWaitNote")); }
    };
    ws.onclose = async () => { drop(); if (closed) return; idle(t("reconnect")); await sleep(2000); if (!closed) connect(); };
  }
  cancel = () => { closed = true; ws.close(); drop(); };
  connect();
}

// ---------- Напрямую: получатель ----------
async function openSink(f) {
  if (window.showSaveFilePicker) {
    const w = await (await showSaveFilePicker({ suggestedName: f.name })).createWritable();
    return { write: (d) => w.write(d), close: () => w.close(), abort: () => w.abort() };
  }
  const parts = [];
  return {
    write: (d) => { parts.push(d); },
    close: () => {
      const a = el("a", { href: URL.createObjectURL(new Blob(parts)), download: f.name });
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 60000);
    },
    abort: () => { parts.length = 0; },
  };
}

function getDirect(room) {
  $("get").hidden = false;
  let ws, pc, dc, list = [], rx = null, over = false;
  const say = (title, note = "") => { $("getTitle").textContent = title; $("getNote").textContent = note; };
  const status = (text, cls = "") => { $("getStatus").textContent = text; $("getStatus").className = `status ${cls}`; };

  function buttons() {
    $("getList").replaceChildren(...list.map((f, n) => row(f.name, size(f.size),
      !window.showSaveFilePicker && f.size > IN_MEMORY
        ? el("span", { className: "meta", textContent: t("tooBig") })
        : el("button", { type: "button", className: "btn btn--primary", textContent: t(f.got ? "again" : "download"), disabled: !!rx, onclick: () => take(n) }))));
    if (!window.showSaveFilePicker && list.some((f) => f.size > IN_MEMORY)) {
      status(t("tooBigNote"));
    }
  }
  function stop(text) {
    if (rx) { rx.sink?.abort(); rx = null; busy = awake = false; $("getBar").hidden = true; status(text, "err"); }
    buttons();
  }
  async function take(n) {
    const f = list[n], me = rx = { n, job: Math.random(), got: 0, acked: 0, started: false, queue: Promise.resolve() };
    buttons();
    try { me.sink = await openSink(f); } catch { if (rx === me) rx = null; buttons(); return; }   // окно «Сохранить» закрыли
    if (rx !== me) { me.sink.abort(); return; }
    busy = true;
    keepAwake(true);
    status(t("connecting"));
    for (let i = 0; i < 25 && dc?.readyState !== "open"; i++) await sleep(200);     // 5 с на прямое соединение, дальше через сервер
    if (rx !== me) return;
    me.show = progress($("getBar"), $("getStatus"), f.size);
    ws.say({ type: "get", n, job: me.job });
    if (!f.size) finish(me, f);
  }
  async function finish(me, f) {
    await me.sink.close();
    rx = null;
    busy = awake = false;
    f.got = true;
    ws.say({ type: "done", n: me.n });
    $("getBar").hidden = true;
    status(t("dGot", { name: f.name }), "ok");
    buttons();
  }
  function data(d, how) {
    if (typeof d === "string") { if (rx) rx.started = JSON.parse(d).job === rx.job; return; }
    const me = rx;
    if (!me?.started) return;       // хвост прерванной передачи
    const f = list[me.n];
    me.queue = me.queue.then(async () => {
      if (rx !== me) return;
      await me.sink.write(d);
      me.got += d.byteLength;
      if (me.got - me.acked >= 1 << 20 || me.got === f.size) { me.acked = me.got; ws.say({ type: "ack", bytes: me.got }); me.show(me.got, how); }
      if (me.got === f.size) await finish(me, f);
    }).catch((err) => { if (rx === me) { stop(t("saveFailed", { error: err.message })); ws.close(); } });
  }

  function connect() {
    ws = socket(room, "recv");
    ws.onmessage = async (e) => {
      if (typeof e.data !== "string") return data(e.data, t("viaRelay"));
      const m = JSON.parse(e.data);
      if (m.type === "start") data(e.data);
      if (m.type === "busy") { over = true; say(t("busy"), t("busyNote")); }
      if (m.type === "alone") say(t("alone"), t("aloneNote"));
      if (m.type === "peer") {
        pc?.close();
        dc = null;
        pc = peerConnection(ws);
        pc.ondatachannel = (ev) => { dc = ev.channel; dc.binaryType = "arraybuffer"; dc.onmessage = (x) => data(x.data, t("viaP2p")); };
      }
      if (m.type === "files") { list = m.files; say(list.length > 1 ? t("dGetN", { n: list.length }) : t("dGet1"), t("dGetNote")); buttons(); }
      if (m.type === "sdp" || m.type === "ice") pc?.signal(m).catch(console.warn);
      if (m.type === "failed") stop(t("readFailed"));
      if (m.type === "gone") { list = []; stop(t("cut")); say(t("gone"), t("goneNote")); }
    };
    ws.onclose = async () => { list = []; stop(t("cutNet")); if (over) return; await sleep(2000); connect(); };
  }
  connect();
}

// ---------- Что открыли ----------
const [, kind, id] = location.pathname.split("/");
api("/api/limits").then((l) => { limits = l; }).catch(() => {}).then(() => {
  // Меню HomeLab — только на домашнем адресе: из интернета эти сайты не открываются
  document.querySelector(".lab-nav").hidden = !!kind || location.origin === limits.public;
  if (kind === "f") getServer(id);
  else if (kind === "d") getDirect(id);
  else setupHome();
});
