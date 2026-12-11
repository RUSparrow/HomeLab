// Печать PDF и Word: предпросмотр листов, поля, масштаб, сдвиг; готовый PDF собирается в браузере
// (pdf-lib кладёт исходные страницы на лист векторно) и печатается диалогом браузера или на принтер сервера.
import * as pdfjs from "/vendor/pdf.min.mjs";
import { PDFDocument, degrees } from "/vendor/pdf-lib.esm.min.js";

pdfjs.GlobalWorkerOptions.workerSrc = "/vendor/pdf.worker.min.mjs";

const PAPER = { A4: [210, 297], A5: [148, 210], A3: [297, 420], Letter: [215.9, 279.4] };
const PT = 25.4 / 72;                       // мм в одном пункте PDF
const $ = (id) => document.getElementById(id);
const D = window.desktop;                    // есть только в приложении HomeLab Print (Electron)
if (D) document.documentElement.classList.add("desktop");

// Ссылки меню HomeLab: тот же хост, свой порт
document.querySelectorAll(".lab-nav [data-port]:not([aria-current])").forEach((a) => {
  a.href = `${location.protocol}//${location.hostname}:${a.dataset.port}${a.dataset.path || "/"}`;
});

const DEFAULTS = { paper: "A4", orient: "auto", fit: "fit", scale: 100, mt: 10, mb: 10, ml: 10, mr: 10, dx: 0, dy: 0, copies: 1 };
const st = { ...DEFAULTS, ...JSON.parse(localStorage.getItem("print-settings") || "{}"), dx: 0, dy: 0 };
let doc = null;          // pdf.js документ (предпросмотр)
let bytes = null;        // исходный PDF (для pdf-lib)
let pages = [];          // [{w, h}] видимый размер страниц в мм (с учётом поворота)
let sheets = [];         // элементы предпросмотра
let printer = null;

function status(text, err = false) { $("status").textContent = text; $("status").classList.toggle("err", err); }
function save() { const { dx, dy, ...keep } = st; localStorage.setItem("print-settings", JSON.stringify(keep)); }

// ---------- Раскладка: одна формула для предпросмотра и для PDF ----------
function sheetSize(p) {
  const [a, b] = PAPER[st.paper];
  const land = st.orient === "landscape" || (st.orient === "auto" && p.w > p.h);
  return land ? [b, a] : [a, b];
}
function layout(p) {
  const [W, H] = sheetSize(p);
  const aw = Math.max(1, W - st.ml - st.mr), ah = Math.max(1, H - st.mt - st.mb);
  const s = st.fit === "fit" ? Math.min(aw / p.w, ah / p.h) : st.scale / 100;
  const w = p.w * s, h = p.h * s;
  const x = st.ml + (aw - w) / 2 + st.dx, y = st.mt + (ah - h) / 2 + st.dy;
  const cut = x < -0.5 || y < -0.5 || x + w > W + 0.5 || y + h > H + 0.5;
  return { W, H, s, x, y, w, h, cut };
}

// ---------- Какие страницы печатать ----------
function selected() {
  const n = pages.length, txt = $("pages").value.trim();
  if (!txt) return [...Array(n).keys()];
  const out = new Set();
  for (const part of txt.split(/[,;\s]+/).filter(Boolean)) {
    const m = part.match(/^(\d+)?\s*[-–]\s*(\d+)?$/) || part.match(/^(\d+)$/);
    if (!m) continue;
    const a = +(m[1] || 1), b = m.length > 2 ? +(m[2] || n) : a;
    for (let i = Math.max(1, a); i <= Math.min(n, b); i++) out.add(i - 1);
  }
  return [...out].sort((a, b) => a - b);
}

// ---------- Предпросмотр ----------
function pxPerMm() {
  const avail = $("preview").clientWidth - 8;
  const widest = Math.max(...pages.map((p) => sheetSize(p)[0]));
  return Math.min(avail, 640) / widest;
}

function draw() {
  if (!doc) return;
  const k = pxPerMm(), sel = new Set(selected());
  sheets.forEach((el, i) => {
    const L = layout(pages[i]);
    const wrap = el.parentElement;
    wrap.hidden = !sel.has(i);
    Object.assign(el.style, { width: L.W * k + "px", height: L.H * k + "px" });
    Object.assign(el.querySelector("canvas").style, { left: L.x * k + "px", top: L.y * k + "px", width: L.w * k + "px", height: L.h * k + "px" });
    Object.assign(el.querySelector(".margins").style, {
      left: st.ml * k + "px", top: st.mt * k + "px",
      width: Math.max(0, L.W - st.ml - st.mr) * k + "px", height: Math.max(0, L.H - st.mt - st.mb) * k + "px",
    });
    wrap.querySelector(".sheet-label").innerHTML =
      `Лист ${i + 1} · ${st.paper} ${L.W > L.H ? "альбомная" : "книжная"} · ${Math.round(L.s * 100)}%` +
      (L.cut ? ` · <span class="warn">часть не поместится</span>` : "");
  });
  const n = sel.size;
  status(n ? `К печати: ${n} ${plural(n, "лист", "листа", "листов")}` : "Не выбрано ни одной страницы", !n);
  ["printBrowser", "printServer", "download"].forEach((id) => ($(id).disabled = !n));
}
const plural = (n, a, b, c) => (n % 10 === 1 && n % 100 !== 11 ? a : n % 10 >= 2 && n % 10 <= 4 && (n % 100 < 10 || n % 100 >= 20) ? b : c);

function buildSheets() {
  const box = $("preview");
  box.querySelectorAll(".sheet-wrap").forEach((e) => e.remove());
  $("empty").hidden = true;
  sheets = pages.map((_, i) => {
    const wrap = document.createElement("div");
    wrap.className = "sheet-wrap";
    wrap.innerHTML = `<div class="sheet"><canvas data-i="${i}"></canvas><div class="margins"></div></div><div class="sheet-label"></div>`;
    box.append(wrap);
    const sheet = wrap.firstChild;
    sheet.addEventListener("pointerdown", startDrag);
    lazy.observe(sheet);
    return sheet;
  });
  draw();
}

// Страницы рисуем, когда лист попадает на экран (большие документы не забивают память)
const lazy = new IntersectionObserver((entries) => {
  for (const e of entries) if (e.isIntersecting) { lazy.unobserve(e.target); render(e.target.querySelector("canvas")); }
}, { rootMargin: "600px" });

async function render(canvas) {
  const page = await doc.getPage(+canvas.dataset.i + 1);
  const base = page.getViewport({ scale: 1 });
  const vp = page.getViewport({ scale: Math.min(3, 1400 / Math.max(base.width, base.height)) });
  canvas.width = vp.width; canvas.height = vp.height;
  await page.render({ canvasContext: canvas.getContext("2d"), viewport: vp }).promise;
}

// ---------- Перетаскивание: двигает содержимое на всех листах ----------
function startDrag(e) {
  if (e.target.tagName !== "CANVAS") return;
  const sheet = e.currentTarget, k = pxPerMm();
  const x0 = e.clientX, y0 = e.clientY, dx0 = st.dx, dy0 = st.dy;
  sheet.setPointerCapture(e.pointerId);
  sheet.classList.add("dragging");
  const move = (ev) => {
    st.dx = Math.round(((ev.clientX - x0) / k + dx0) * 2) / 2;
    st.dy = Math.round(((ev.clientY - y0) / k + dy0) * 2) / 2;
    $("dx").value = st.dx; $("dy").value = st.dy;
    draw();
  };
  const up = () => { sheet.classList.remove("dragging"); sheet.removeEventListener("pointermove", move); };
  sheet.addEventListener("pointermove", move);
  sheet.addEventListener("pointerup", up, { once: true });
  sheet.addEventListener("pointercancel", up, { once: true });
}

// ---------- Открытие файла ----------
async function open(file) {
  if (!file) return;
  $("filename").hidden = false;
  $("filename").textContent = file.name;
  try {
    let data = new Uint8Array(await file.arrayBuffer());
    if (!/\.pdf$/i.test(file.name) && file.type !== "application/pdf") {
      status("Перевожу документ в PDF…");
      if (D) data = new Uint8Array(await D.convert(file.name, data));
      else {
        const r = await fetch("/api/convert", {
          method: "POST", body: data,
          headers: { "X-Print-Action": "1", "X-Filename": encodeURIComponent(file.name) },
        });
        if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || `ошибка ${r.status}`);
        data = new Uint8Array(await r.arrayBuffer());
      }
    }
    status("Открываю…");
    bytes = data;
    doc = await pdfjs.getDocument({
      data: data.slice(), cMapUrl: "/vendor/cmaps/", cMapPacked: true, standardFontDataUrl: "/vendor/standard_fonts/",
    }).promise;
    pages = [];
    for (let i = 1; i <= doc.numPages; i++) {
      const v = (await doc.getPage(i)).getViewport({ scale: 1 });
      pages.push({ w: v.width * PT, h: v.height * PT });
    }
    st.dx = st.dy = 0; $("dx").value = 0; $("dy").value = 0; $("pages").value = "";
    buildSheets();
  } catch (err) {
    status("Не получилось открыть: " + err.message, true);
  }
}

// ---------- Готовый PDF: исходные страницы на листах нужного размера ----------
async function buildPdf() {
  const src = await PDFDocument.load(bytes, { ignoreEncryption: true });
  const out = await PDFDocument.create();
  for (const i of selected()) {
    const sp = src.getPage(i);
    const c = sp.getCropBox(), rot = ((sp.getRotation().angle % 360) + 360) % 360;
    const emb = await out.embedPage(sp, { left: c.x, bottom: c.y, right: c.x + c.width, top: c.y + c.height });
    const L = layout(pages[i]);
    const page = out.addPage([L.W / PT, L.H / PT]);
    const s = L.s, x = L.x / PT, y = (L.H - L.y - L.h) / PT;     // низ-лево видимой страницы, пункты
    const w0 = c.width * s, h0 = c.height * s;                    // исходная страница без поворота
    const at = { 0: [x, y], 90: [x, y + w0], 180: [x + w0, y + h0], 270: [x + h0, y] }[rot] || [x, y];
    page.drawPage(emb, { x: at[0], y: at[1], xScale: s, yScale: s, rotate: degrees(-rot) });
  }
  return new Blob([await out.save()], { type: "application/pdf" });
}

async function withPdf(label, fn) {
  status(label);
  try { await fn(await buildPdf()); }
  catch (err) { status("Ошибка: " + err.message, true); }
}

// Приложение: листы картинками 300 dpi в #printArea, печатает само окно (системный диалог или сразу)
async function desktopPrint(blob, silent) {
  const area = $("printArea"), pdf = await pdfjs.getDocument({ data: new Uint8Array(await blob.arrayBuffer()) }).promise;
  const sizes = new Set(), urls = [];
  area.replaceChildren();
  for (let i = 1; i <= pdf.numPages; i++) {
    const page = await pdf.getPage(i), vp = page.getViewport({ scale: 300 / 72 });
    const c = document.createElement("canvas"); c.width = vp.width; c.height = vp.height;
    await page.render({ canvasContext: c.getContext("2d"), viewport: vp }).promise;
    const url = URL.createObjectURL(await new Promise((r) => c.toBlob(r, "image/png")));
    const w = Math.round(page.view[2] * PT), h = Math.round(page.view[3] * PT), name = `s${w}x${h}`;
    sizes.add(`@page ${name} { size: ${w}mm ${h}mm; margin: 0 }`);
    const sheet = document.createElement("div");
    sheet.className = "print-sheet"; Object.assign(sheet.style, { page: name, width: w + "mm", height: h + "mm" });
    sheet.innerHTML = `<img src="${url}" alt="">`; area.append(sheet); urls.push(url);
  }
  $("printPages").textContent = [...sizes].join("\n");
  await Promise.all([...area.querySelectorAll("img")].map((im) => im.decode()));
  try { return await D.print({ deviceName: silent ? printer.name : undefined, copies: st.copies, silent }); }
  finally { area.replaceChildren(); urls.forEach(URL.revokeObjectURL); }
}

$("printBrowser").onclick = () => withPdf("Готовлю печать…", async (blob) => {
  if (D) { await desktopPrint(blob, false); status("Готово."); return; }
  const url = URL.createObjectURL(blob);
  if (matchMedia("(pointer: coarse)").matches) {       // телефон: печать из встроенного просмотрщика PDF
    window.open(url, "_blank");
    status("PDF открыт в новой вкладке — печать из её меню.");
    return;
  }
  const frame = $("printFrame");
  frame.onload = () => { frame.contentWindow.focus(); frame.contentWindow.print(); };
  frame.src = url;
  status("В диалоге печати выберите масштаб 100% (или «по размеру страницы» — лист уже нужного размера).");
});

$("download").onclick = () => withPdf("Собираю PDF…", async (blob) => {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = ($("filename").textContent || "document").replace(/\.[^.]+$/, "") + " (печать).pdf";
  a.click();
  status("PDF скачан.");
});

$("printServer").onclick = () => withPdf(`Отправляю на ${printer.label}…`, async (blob) => {
  if (D) { await desktopPrint(blob, true); status(`Отправлено на ${printer.label}.`); return; }
  const q = new URLSearchParams({ printer: printer.name, copies: st.copies, media: st.paper });
  const r = await fetch("/api/print?" + q, { method: "POST", body: blob, headers: { "X-Print-Action": "1" } });
  const res = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(res.error || `ошибка ${r.status}`);
  status(`Отправлено на ${printer.label}: ${st.copies} ${plural(st.copies, "копия", "копии", "копий")}.`);
});

// ---------- Настройки ----------
function syncInputs() {
  $("paper").value = st.paper;
  for (const id of ["mt", "mb", "ml", "mr", "dx", "dy", "copies", "scale"]) $(id).value = st[id];
  $("scaleRange").value = st.scale;
  document.querySelectorAll(".seg").forEach((g) =>
    g.querySelectorAll("button").forEach((b) => b.setAttribute("aria-checked", b.dataset.value === st[g.dataset.name])));
  $("scaleRow").hidden = st.fit !== "scale";
}
function set(key, value) { st[key] = value; save(); syncInputs(); draw(); }

$("paper").onchange = (e) => set("paper", e.target.value);
document.querySelectorAll(".seg").forEach((g) => g.addEventListener("click", (e) => {
  const b = e.target.closest("button"); if (b) set(g.dataset.name, b.dataset.value);
}));
for (const id of ["mt", "mb", "ml", "mr", "dx", "dy"]) $(id).addEventListener("input", (e) => {
  const v = parseFloat(e.target.value); if (!Number.isNaN(v)) { st[id] = v; save(); draw(); }
});
$("scale").addEventListener("input", (e) => { const v = +e.target.value; if (v >= 10) { st.scale = v; $("scaleRange").value = v; save(); draw(); } });
$("scaleRange").addEventListener("input", (e) => { st.scale = +e.target.value; $("scale").value = st.scale; save(); draw(); });
$("copies").addEventListener("input", (e) => { st.copies = Math.max(1, Math.min(99, +e.target.value || 1)); save(); });
$("pages").addEventListener("input", draw);
$("marginPresets").addEventListener("click", (e) => {
  const b = e.target.closest("button"); if (!b) return;
  const m = +b.dataset.m; Object.assign(st, { mt: m, mb: m, ml: m, mr: m }); save(); syncInputs(); draw();
});
$("resetShift").onclick = () => { st.dy = 0; set("dx", 0); };

$("file").onchange = (e) => open(e.target.files[0]);
const drop = $("drop");
["dragenter", "dragover"].forEach((t) => document.addEventListener(t, (e) => { e.preventDefault(); drop.classList.add("drag"); }));
["dragleave", "drop"].forEach((t) => document.addEventListener(t, (e) => { e.preventDefault(); drop.classList.remove("drag"); }));
document.addEventListener("drop", (e) => open(e.dataTransfer.files[0]));
let resizeTimer;
addEventListener("resize", () => { clearTimeout(resizeTimer); resizeTimer = setTimeout(draw, 100); });

syncInputs();
(D ? D.printers() : fetch("/api/printers").then((r) => r.json())).then((list) => {
  list.forEach((p) => (p.label = (p.label || p.name).replace(/_[A-Z0-9]{10,}$/, "").replace(/_/g, " ")));
  const choose = (p) => { printer = p; $("printServer").textContent = `На принтер ${p.label}`; };
  if (!list.length) return;
  choose(list.find((p) => p.default) || list[0]);
  $("printServer").hidden = false;
  if (list.length > 1) {
    const sel = $("printerSel");
    sel.innerHTML = list.map((p, i) => `<option value="${i}">${p.label.replace(/</g, "&lt;")}</option>`).join("");
    sel.value = list.indexOf(printer); sel.hidden = false;
    sel.onchange = () => choose(list[+sel.value]);
  }
}).catch(() => {});
D?.onOpenFile((name, bytes) => open(new File([bytes], name)));
