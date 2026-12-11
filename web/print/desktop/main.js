// HomeLab Print — настольная версия сайта печати (:8091) для Windows, Linux и macOS.
// Интерфейс общий с сайтом (../web), здесь только системное: окно, принтеры компьютера, Word → PDF.
const { app, BrowserWindow, ipcMain, protocol, Menu, net } = require("electron");
const { execFile } = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { pathToFileURL } = require("node:url");

const WEB = app.isPackaged ? path.join(process.resourcesPath, "web") : path.join(__dirname, "..", "web");
const SERVER = "https://spalab.duckdns.org:8091/api/convert";   // запасной путь для Word: сервер HomeLab (дома или по VPN)
const OPENABLE = /\.(pdf|docx?|odt|rtf|txt)$/i;
const TYPES = { ".html": "text/html", ".js": "text/javascript", ".mjs": "text/javascript", ".css": "text/css",
  ".json": "application/json", ".svg": "image/svg+xml", ".bcmap": "application/octet-stream", ".pfb": "application/octet-stream", ".ttf": "font/ttf" };

protocol.registerSchemesAsPrivileged([{ scheme: "app", privileges: { standard: true, secure: true, supportFetchAPI: true } }]);

let win = null;
let pending = null;      // файл из «Открыть с помощью», пока окно грузится

function fileFromArgs(argv) { return argv.slice(1).find((a) => OPENABLE.test(a) && fs.existsSync(a)); }

function sendFile(file) {
  if (!file) return;
  if (!win || win.webContents.isLoading()) { pending = file; return; }
  win.webContents.send("open-file", path.basename(file), fs.readFileSync(file));
  if (win.isMinimized()) win.restore();
  win.focus();
}

function createWindow() {
  win = new BrowserWindow({
    width: 1400, height: 950, minWidth: 760, minHeight: 560, title: "Печать",
    backgroundColor: "#0e0e11", autoHideMenuBar: true,
    webPreferences: { preload: path.join(__dirname, "preload.js"), contextIsolation: true, sandbox: true },
  });
  win.webContents.on("did-finish-load", () => { if (pending) { const f = pending; pending = null; sendFile(f); } });
  // Ссылки наружу — в обычный браузер, не в окно приложения
  win.webContents.setWindowOpenHandler(({ url }) => {
    if (url.startsWith("blob:")) return { action: "allow" };
    require("electron").shell.openExternal(url);
    return { action: "deny" };
  });
  win.loadURL("app://print/index.html");
}

// ---------- Word → PDF: Microsoft Word (Windows), LibreOffice, сервер HomeLab ----------
function run(cmd, args, opts = {}) {
  return new Promise((ok, fail) => execFile(cmd, args, { timeout: 120000, windowsHide: true, ...opts },
    (err, _out, stderr) => (err ? fail(new Error(stderr || err.message)) : ok())));
}

function sofficePath() {
  const list = process.platform === "win32"
    ? [process.env.ProgramFiles, process.env["ProgramFiles(x86)"]].filter(Boolean).map((p) => path.join(p, "LibreOffice", "program", "soffice.exe"))
    : process.platform === "darwin" ? ["/Applications/LibreOffice.app/Contents/MacOS/soffice"]
    : ["/usr/bin/soffice", "/usr/bin/libreoffice", "/snap/bin/libreoffice", "/usr/local/bin/soffice"];
  return list.find((p) => fs.existsSync(p));
}

async function viaWord(src, out) {
  // Пути передаём через переменные окружения — в текст команды PowerShell ничего не подставляется
  const ps = "$w = New-Object -ComObject Word.Application; $w.Visible = $false; $w.DisplayAlerts = 0;" +
    "try { $d = $w.Documents.Open($env:HP_IN, $false, $true); $d.ExportAsFixedFormat($env:HP_OUT, 17); $d.Close(0) } finally { $w.Quit() }";
  await run("powershell.exe", ["-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", ps],
    { env: { ...process.env, HP_IN: src, HP_OUT: out } });
}

async function viaLibreOffice(src, dir) {
  const soffice = sofficePath();
  if (!soffice) throw new Error("LibreOffice не установлен");
  await run(soffice, ["--headless", "--norestore", "--convert-to", "pdf", "--outdir", dir, src],
    { env: { ...process.env, HOME: dir } });
}

async function viaServer(name, bytes) {
  const r = await net.fetch(SERVER, { method: "POST", body: bytes,
    headers: { "X-Print-Action": "1", "X-Filename": encodeURIComponent(name) } });
  if (!r.ok) throw new Error(`сервер ответил ${r.status}`);
  return Buffer.from(await r.arrayBuffer());
}

ipcMain.handle("convert", async (_e, name, bytes) => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "homelab-print-"));
  const src = path.join(dir, "document" + path.extname(name).toLowerCase());
  const out = path.join(dir, "document.pdf");
  fs.writeFileSync(src, Buffer.from(bytes));
  const tries = [];
  if (process.platform === "win32") tries.push(["Microsoft Word", () => viaWord(src, out)]);
  tries.push(["LibreOffice", () => viaLibreOffice(src, dir)]);
  const errors = [];
  try {
    for (const [label, fn] of tries) {
      try { await fn(); if (fs.existsSync(out)) return fs.readFileSync(out); } catch (err) { errors.push(`${label}: ${err.message.split("\n")[0]}`); }
    }
    try { return await viaServer(name, bytes); } catch (err) { errors.push(`сервер HomeLab: ${err.message}`); }
    throw new Error("Для Word нужен Microsoft Word или LibreOffice (или сеть HomeLab). " + errors.join("; "));
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

// ---------- Принтеры этого компьютера ----------
ipcMain.handle("printers", async (e) =>
  (await e.sender.getPrintersAsync()).map((p) => ({ name: p.name, label: p.displayName || p.name, default: !!p.isDefault })));

// Печатает само окно: интерфейс перед этим кладёт готовые листы в #printArea (стили @media print)
ipcMain.handle("print", (e, { deviceName, copies, silent }) => new Promise((ok, fail) => {
  // Для проверки без бумаги: HOMELAB_PRINT_TO_PDF=файл — то же, что ушло бы на принтер, в PDF
  if (process.env.HOMELAB_PRINT_TO_PDF) return e.sender.printToPDF({ preferCSSPageSize: true, printBackground: true })
    .then((pdf) => ok(fs.writeFileSync(process.env.HOMELAB_PRINT_TO_PDF, pdf) || true), fail);
  e.sender.print({ deviceName, copies, silent: !!silent, printBackground: true, margins: { marginType: "none" } },
    (success, reason) => (success || reason === "Print job canceled" || reason === "cancelled" ? ok(success) : fail(new Error(reason))));
}));

// ---------- Запуск ----------
if (!app.requestSingleInstanceLock()) app.quit();
app.on("second-instance", (_e, argv) => sendFile(fileFromArgs(argv)));
app.on("open-file", (e, file) => { e.preventDefault(); sendFile(file); });   // macOS

app.whenReady().then(() => {
  protocol.handle("app", async (req) => {
    const rel = decodeURIComponent(new URL(req.url).pathname);
    const file = path.normalize(path.join(WEB, rel));
    if (!file.startsWith(WEB + path.sep)) return new Response("нет доступа", { status: 403 });
    const r = await net.fetch(pathToFileURL(file).toString());
    return new Response(r.body, { status: r.status, headers: { "Content-Type": TYPES[path.extname(file)] || "application/octet-stream" } });
  });
  if (process.platform !== "darwin") Menu.setApplicationMenu(null);
  pending = fileFromArgs(process.argv);
  createWindow();
  app.on("activate", () => { if (!BrowserWindow.getAllWindows().length) createWindow(); });
});
app.on("window-all-closed", () => { if (process.platform !== "darwin") app.quit(); });
