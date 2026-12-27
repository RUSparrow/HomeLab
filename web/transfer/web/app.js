// Передача файлов. Через сервер: загрузка кусками с докачкой, ссылка /f/<id>.
// Напрямую: ссылка /d/<комната>, WebRTC между браузерами; не соединились — те же куски через WebSocket сервера.
const $ = (id) => document.getElementById(id);
const PART = 32 << 20;             // кусок загрузки на сервер
const CHUNK = 64 << 10;            // кусок WebRTC: столько принимает любой браузер
const WINDOW = 8 << 20;            // напрямую: столько отправляем вперёд, пока получатель не записал
const IN_MEMORY = 1 << 30;         // напрямую без записи сразу на диск (Safari, Firefox, телефоны)
let maxFile = 20 * 2 ** 30;

document.querySelectorAll(".lab-nav [data-port]:not([aria-current])").forEach((a) => {
  a.href = `${location.protocol}//${location.hostname}:${a.dataset.port}${a.dataset.path || "/"}`;
});

function size(n) {
  const u = ["Б", "КБ", "МБ", "ГБ"];
  let i = 0;
  while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
  return `${n.toFixed(i && n < 10 ? 1 : 0).replace(".", ",")} ${u[i]}`;
}
const when = (t) => new Date(t * 1000).toLocaleString("ru-RU", { day: "numeric", month: "long", hour: "2-digit", minute: "2-digit" });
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
  if (!r.ok) throw Object.assign(new Error(typeof body.detail === "string" ? body.detail : `Ошибка ${r.status}`), { status: r.status });
  return body;
}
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
    note.textContent = `${size(done)} из ${size(total)}` + (speed > 0 && done < total
      ? ` · ${size(speed)}/с · осталось ${left < 60 ? "меньше минуты" : left < 3600 ? `${Math.round(left / 60)} мин` : `${(left / 3600).toFixed(1).replace(".", ",")} ч`}` : "") + extra;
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
    el("button", { type: "button", className: "x", textContent: "✕", ariaLabel: `Убрать ${f.name}`, onclick: () => { files.splice(i, 1); showPicked(); } }))));
  const big = files.find((f) => f.size > maxFile);
  fail(big && `«${big.name}» больше ${size(maxFile)}`);
  $("go").disabled = !files.length || !!big;
}
function fail(text) { $("error").hidden = !text; $("error").textContent = text || ""; }

function setupHome() {
  $("home").hidden = false;
  document.querySelector(".lab-nav").hidden = false;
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
    $("copy").textContent = "Скопировано";
    setTimeout(() => { $("copy").textContent = "Скопировать"; }, 1500);
  };
  $("again").onclick = () => { stopWork(); files = []; showPicked(); };
  api("/api/limits").then((l) => { maxFile = l.file; document.querySelector(".drop__hint").textContent = `Можно несколько, каждый до ${size(maxFile)}`; });
  showMine();
}

let cancel = () => {};             // что остановить кнопкой «Отменить»
function startWork(title) {
  $("form").hidden = true;
  $("work").hidden = false;
  $("linkRow").hidden = $("bar").hidden = true;
  $("workTitle").textContent = title;
  $("workNote").textContent = "";
  $("again").textContent = "Отменить";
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
function showLink(url) {
  $("linkRow").hidden = false;
  $("link").value = url;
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
    x.onerror = x.onabort = () => reject(new Error("Нет связи"));
    signal.addEventListener("abort", () => x.abort());
    x.send(blob);
  });
}

async function sendServer() {
  startWork("Загружаю на сервер…");
  const stop = new AbortController();
  const list = files.slice(), total = list.reduce((s, f) => s + f.size, 0);
  const t = await api("/api/transfers", json({
    files: list.map((f) => ({ name: f.name, size: f.size })), hours: +$("hours").value, password: $("password").value,
  }));
  const remove = () => fetch(`/api/transfers/${t.id}`, { method: "DELETE", headers: { "X-Key": t.key } });
  cancel = () => { stop.abort(); remove(); };
  const show = progress($("bar"), $("workNote"), total);
  let before = 0;
  for (const [n, f] of list.entries()) {
    let at = 0, fails = 0;
    while (at < f.size) {
      let r;
      try {
        r = await putPart(`/api/transfers/${t.id}/files/${n}?offset=${at}`, t.key, f.slice(at, at + PART), (sent) => show(before + at + sent), stop.signal);
      } catch { r = { status: 0, body: {} }; }
      if (stop.signal.aborted) return;
      if (r.status === 200) { at = r.body.have; fails = 0; continue; }
      if (r.status === 409 && r.body.have !== at) { at = r.body.have; continue; }
      // Связь пропала или сервер перезапускается — ждём и продолжаем с того же места
      if (r.status && r.status !== 409 && r.status < 502) throw new Error(r.body.detail || `Ошибка ${r.status}`);
      if (r.status === 507) throw new Error(r.body.detail);
      if (++fails > 60) throw new Error("Связь с сервером не восстановилась. Попробуйте ещё раз");
      if ((await f.slice(at, at + 1).arrayBuffer().catch(() => null)) === null) throw new Error(`Не получается прочитать «${f.name}»: файл изменён или удалён`);
      $("workNote").textContent = "Связь пропала. Продолжу с того же места, как только она вернётся";
      await sleep(Math.min(1000 * fails, 5000));
    }
    before += f.size;
  }
  cancel = () => {};
  busy = awake = false;
  $("bar").hidden = true;
  $("workTitle").textContent = "Готово, отправьте ссылку получателю";
  const { expires } = await api(`/api/transfers/${t.id}`).then((i) => i.locked ? { expires: Date.now() / 1000 + $("hours").value * 3600 } : i);
  $("workNote").textContent = `Файлы удалятся ${when(expires)}.` + ($("password").value ? " Пароль сообщите отдельно." : "");
  $("again").textContent = "Отправить ещё";
  showLink(`${location.origin}/f/${t.id}`);
  const mine = readMine();
  mine.unshift({ id: t.id, key: t.key, name: list[0].name, count: list.length, size: total, expires });
  localStorage.setItem("transfers", JSON.stringify(mine));
  showMine();
}

function readMine() {
  try { return JSON.parse(localStorage.getItem("transfers") || "[]").filter((t) => t.expires > Date.now() / 1000); } catch { return []; }
}
function showMine() {
  const mine = readMine();
  $("mine").hidden = !mine.length;
  $("mineList").replaceChildren(...mine.map((t) => {
    const li = row("", `${size(t.size)} · до ${when(t.expires)}`, el("button", {
      type: "button", className: "x", textContent: "✕", ariaLabel: `Удалить ${t.name} с сервера`, title: "Удалить с сервера",
      onclick: async () => {
        const r = await fetch(`/api/transfers/${t.id}`, { method: "DELETE", headers: { "X-Key": t.key } });
        if (!r.ok && r.status !== 404) return;
        localStorage.setItem("transfers", JSON.stringify(readMine().filter((m) => m.id !== t.id)));
        showMine();
      },
    }));
    li.firstChild.append(el("a", { href: `/f/${t.id}`, textContent: t.name + (t.count > 1 ? ` и ещё ${t.count - 1}` : "") }));
    return li;
  }));
}

// ---------- Получение через сервер ----------
async function getServer(id) {
  $("get").hidden = false;
  const url = `/api/transfers/${id}`;
  $("unlock").onsubmit = async (e) => {
    e.preventDefault();
    try {
      await api(`${url}/unlock`, json({ password: $("unlockPw").value }));
      $("getStatus").textContent = "";
      load();
    } catch (err) { $("getStatus").textContent = err.message; $("getStatus").className = "status err"; }
  };
  async function load() {
    let t;
    try { t = await api(url); } catch (err) {
      $("getTitle").textContent = err.status === 404 ? "Ссылка не работает" : "Не получилось открыть ссылку";
      $("getNote").textContent = err.status === 404 ? "Срок хранения истёк, или отправитель удалил файлы. Попросите отправить ещё раз." : err.message;
      return;
    }
    $("unlock").hidden = !t.locked;
    if (t.locked) { $("getTitle").textContent = "Нужен пароль"; $("getNote").textContent = "Его задал отправитель."; $("unlockPw").focus(); return; }
    $("getTitle").textContent = t.files.length > 1 ? `Вам отправили файлы: ${t.files.length}` : "Вам отправили файл";
    $("getNote").textContent = t.expires ? `Можно скачать до ${when(t.expires)}.` : "Отправитель ещё загружает файлы. Кнопки появятся сами.";
    $("getList").replaceChildren(...t.files.map((f, n) => row(f.name, size(f.size), f.have === f.size
      ? el("a", { className: "btn btn--primary", href: `${url}/files/${n}`, download: f.name, textContent: "Скачать" })
      : el("span", { className: "meta", textContent: `загружено ${Math.floor(f.have / f.size * 100)}%` }))));
    if (!t.expires) setTimeout(load, 3000);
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
// Без STUN: дома браузеры находят друг друга сами, а чужим серверам адреса не сообщаем
function peerConnection(ws) {
  const pc = new RTCPeerConnection();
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
  const room = btoa(String.fromCharCode(...crypto.getRandomValues(new Uint8Array(9)))).replace(/\+/g, "-").replace(/\//g, "_");
  let ws, pc, dc, job = null, closed = false;
  startWork("Отправьте ссылку и не закрывайте страницу");
  showLink(`${location.origin}/d/${room}`);
  const idle = (text) => { $("bar").hidden = true; $("workNote").textContent = text; };

  async function send(m) {
    const f = list[m.n], me = job = { acked: 0, wake: () => {} };
    if (!f) return;
    const out = dc?.readyState === "open" ? dc : ws;
    const how = out === dc ? " · напрямую" : " · через сервер, без сохранения";
    const show = progress($("bar"), $("workNote"), f.size);
    $("workTitle").textContent = `Передаю «${f.name}»`;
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
      if (m.type === "alone") idle("Жду, когда получатель откроет ссылку.");
      if (m.type === "peer") {
        drop();
        idle("Получатель на связи. Передача начнётся, когда он нажмёт «Скачать».");
        ws.say({ type: "files", files: list.map((f) => ({ name: f.name, size: f.size })) });
        pc = peerConnection(ws);
        dc = pc.createDataChannel("file");
        await pc.setLocalDescription();
        ws.say({ type: "sdp", sdp: pc.localDescription });
      }
      if (m.type === "sdp" || m.type === "ice") pc?.signal(m).catch(console.warn);
      if (m.type === "get") send(m).catch((err) => { drop(); ws.say({ type: "failed" }); $("workTitle").textContent = "Передача прервалась"; idle(`Не получилось прочитать файл: ${err.message}`); });
      if (m.type === "ack") ack(m);
      if (m.type === "done") { job = null; $("workTitle").textContent = `«${list[m.n].name}» передан`; idle("Ссылка работает, пока открыта эта страница."); $("again").textContent = "Закончить"; }
      if (m.type === "gone") { const cut = job; drop(); $("workTitle").textContent = cut ? "Получатель отключился, файл не передан до конца" : "Отправьте ссылку и не закрывайте страницу"; idle("Жду, когда получатель откроет ссылку."); }
    };
    ws.onclose = async () => { drop(); if (closed) return; idle("Связь с сервером пропала, подключаюсь снова…"); await sleep(2000); if (!closed) connect(); };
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
        ? el("span", { className: "meta", textContent: "слишком большой" })
        : el("button", { type: "button", className: "btn btn--primary", textContent: f.got ? "Скачать ещё раз" : "Скачать", disabled: !!rx, onclick: () => take(n) }))));
    if (!window.showSaveFilePicker && list.some((f) => f.size > IN_MEMORY)) {
      status("Файлы больше 1 ГБ этот браузер напрямую не примет. Откройте ссылку в Chrome или Edge на компьютере или попросите отправить через сервер.");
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
    status("Соединяюсь…");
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
    status(`«${f.name}» получен`, "ok");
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
    }).catch((err) => { if (rx === me) { stop(`Не получилось сохранить файл: ${err.message}`); ws.close(); } });
  }

  function connect() {
    ws = socket(room, "recv");
    ws.onmessage = async (e) => {
      if (typeof e.data !== "string") return data(e.data, " · через сервер, без сохранения");
      const m = JSON.parse(e.data);
      if (m.type === "start") data(e.data);
      if (m.type === "busy") { over = true; say("Эту ссылку уже открыл другой получатель", "Напрямую файл можно отдавать одному устройству за раз. Дождитесь конца и обновите страницу."); }
      if (m.type === "alone") say("Отправителя нет на связи", "Попросите его открыть страницу отправки. Файлы появятся здесь сами.");
      if (m.type === "peer") {
        pc?.close();
        dc = null;
        pc = peerConnection(ws);
        pc.ondatachannel = (ev) => { dc = ev.channel; dc.binaryType = "arraybuffer"; dc.onmessage = (x) => data(x.data, " · напрямую"); };
      }
      if (m.type === "files") { list = m.files; say(list.length > 1 ? `Вам отправляют файлы: ${list.length}` : "Вам отправляют файл", "Не закрывайте страницу, пока файл не скачается."); buttons(); }
      if (m.type === "sdp" || m.type === "ice") pc?.signal(m).catch(console.warn);
      if (m.type === "failed") stop("Отправитель не смог прочитать файл");
      if (m.type === "gone") { list = []; stop("Отправитель отключился, файл не скачан до конца"); say("Отправитель отключился", "Если он снова откроет передачу, файлы появятся здесь."); }
    };
    ws.onclose = async () => { list = []; stop("Связь пропала, файл не скачан до конца"); if (over) return; await sleep(2000); connect(); };
  }
  connect();
}

// ---------- Что открыли ----------
const [, kind, id] = location.pathname.split("/");
if (kind === "f") getServer(id);
else if (kind === "d") getDirect(id);
else setupHome();
