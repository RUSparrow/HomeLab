// Файлы HomeLab: сортировка, выделение, меню правой кнопки, загрузка и перенос.
// Все изменения идут через /api/* с заголовком X-Files-Action — без него сервер откажет.
(() => {
  const $ = (s, el = document) => el.querySelector(s);
  const $$ = (s, el = document) => [...el.querySelectorAll(s)];
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const folder = document.body.dataset.folder;     // undefined — не страница папки
  const list = $("#list");

  // ---------- уведомления ----------
  const toasts = document.createElement("div");
  toasts.className = "toasts";
  document.body.appendChild(toasts);
  function toast(text, kind = "") {
    const t = document.createElement("div");
    t.className = `toast ${kind}`;
    t.textContent = text;
    toasts.appendChild(t);
    setTimeout(() => t.remove(), kind === "error" ? 7000 : 3500);
    return t;
  }

  // ---------- запросы ----------
  async function api(action, body) {
    const res = await fetch(`/api/${action}`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Files-Action": "1" },
      body: JSON.stringify(body),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || `Ошибка ${res.status}`);
    return data;
  }
  async function run(action, body, okText) {
    try {
      await api(action, body);
      sessionStorage.setItem("files-toast", okText);
      location.reload();
    } catch (err) {
      toast(err.message, "error");
    }
  }
  const flash = sessionStorage.getItem("files-toast");
  if (flash) { sessionStorage.removeItem("files-toast"); toast(flash, "ok"); }

  // ---------- диалоги ----------
  function dialog({ title, text = "", input = null, okText = "OK", danger = false, extra = "" }) {
    return new Promise((resolve) => {
      const wrap = document.createElement("div");
      wrap.className = "modal";
      wrap.innerHTML = `<form class="modal__box" method="dialog">
        <h2>${esc(title)}</h2>${text ? `<p>${text}</p>` : ""}
        ${input !== null ? `<input class="modal__input" value="${esc(input)}" autocomplete="off" spellcheck="false">` : ""}${extra}
        <div class="modal__btns"><button type="button" class="btn" data-cancel>Отмена</button>
        <button type="submit" class="btn ${danger ? "btn--danger" : "btn--accent"}">${esc(okText)}</button></div></form>`;
      document.body.appendChild(wrap);
      const field = $(".modal__input:not(.modal__filter):not(.ftp__input)", wrap);
      const close = (val) => { wrap.remove(); document.removeEventListener("keydown", onKey); resolve(val); };
      const onKey = (e) => { if (e.key === "Escape") close(null); };
      document.addEventListener("keydown", onKey);
      $("[data-cancel]", wrap).onclick = () => close(null);
      wrap.addEventListener("mousedown", (e) => { if (e.target === wrap) close(null); });
      $("form", wrap).onsubmit = (e) => { e.preventDefault(); close(field ? field.value.trim() : wrap.dataset.value ?? true); };
      if (field) {
        field.focus();
        const dot = field.value.lastIndexOf(".");
        field.setSelectionRange(0, dot > 0 ? dot : field.value.length);   // как в проводнике: без расширения
      } else {
        $("button[type=submit]", wrap).focus();
      }
      dialog.current = wrap;
    });
  }

  async function pickFolder(paths) {
    const all = await fetch("/api/folders").then((r) => r.json());
    const blocked = (d) => paths.some((p) => d === p || d.startsWith(p + "/"));
    const opts = [["", "HomeLab (корень)"], ...all.filter((d) => !blocked(d)).map((d) => [d, d])];
    const extra = `<input class="modal__input modal__filter" id="pick-filter" placeholder="Найти папку…" autocomplete="off">
      <ul class="pick" id="pick">${opts.map(([v, t]) => `<li><button type="button" data-v="${esc(v)}">${esc(t)}</button></li>`).join("")}</ul>`;
    const p = dialog({ title: `Переместить (${paths.length})`, text: "Куда:", okText: "Переместить", extra });
    const box = dialog.current;
    const pick = $("#pick", box);
    const choose = (b) => { $$("button", pick).forEach((x) => x.classList.toggle("is-on", x === b)); box.dataset.value = b.dataset.v; };
    pick.addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) choose(b); });
    pick.addEventListener("dblclick", (e) => { if (e.target.closest("button")) $("form", box).requestSubmit(); });
    $("#pick-filter", box).addEventListener("input", (e) => {
      const q = e.target.value.toLowerCase();
      $$("li", pick).forEach((li) => { li.hidden = !li.textContent.toLowerCase().includes(q); });
    });
    $("#pick-filter", box).focus();
    const cur = $(`button[data-v="${CSS.escape(folder || "")}"]`, pick);
    choose(cur || $("button", pick));
    return p;
  }

  // ---------- действия ----------
  const rows = () => (list ? $$("tbody tr.row", list) : []);
  const selected = () => rows().filter((r) => r.classList.contains("is-sel"));
  const live = (rs) => rs.filter((r) => !r.hasAttribute("data-gone"));
  const join = (dir, name) => (dir ? `${dir}/${name}` : name);

  const actions = {
    open(rs) { const a = $("a", rs[0]); if (a) location.href = a.href; },
    download(rs) { rs.filter((r) => r.dataset.kind === "file").forEach((r) => {
      const a = document.createElement("a"); a.href = `/raw/${encodeURI(r.dataset.path)}`; a.download = r.dataset.name; a.click(); }); },
    async rename(rs) {
      const r = rs[0];
      const name = await dialog({ title: "Переименовать", input: r.dataset.name, okText: "Переименовать" });
      if (name && name !== r.dataset.name) run("rename", { path: r.dataset.path, name }, `Переименовано в «${name}»`);
    },
    async move(rs) {
      const paths = rs.map((r) => r.dataset.path);
      const dest = await pickFolder(paths);
      if (dest !== null && dest !== undefined) run("move", { paths, dest: dest === true ? "" : dest }, `Перемещено: ${paths.length}`);
    },
    async remove(rs) {
      const names = rs.map((r) => r.dataset.name);
      const what = names.length === 1 ? `«${esc(names[0])}»` : `${names.length} объекта(ов)`;
      const ok = await dialog({ title: "Удалить?", text: `${what} уйдёт в корзину. Восстановить можно 30 дней.`, okText: "Удалить", danger: true });
      if (ok) run("delete", { paths: rs.map((r) => r.dataset.path) }, `В корзине: ${names.length}`);
    },
    async mkdir() {
      const name = await dialog({ title: "Новая папка", input: "Новая папка", okText: "Создать" });
      if (name) run("mkdir", { folder, name }, `Папка «${name}» создана`);
    },
    upload() { $("#upload-input")?.click(); },
    edit(rs) { location.href = `/edit/${encodeURI(rs[0].dataset.path)}`; },
    async newfile() {
      const name = await dialog({ title: "Новый файл", input: "новый.txt", okText: "Создать" });
      if (!name) return;
      try {
        const { done } = await api("newfile", { folder, name });
        location.href = `/edit/${encodeURI(done)}`;            // сразу в редактор
      } catch (err) { toast(err.message, "error"); }
    },
  };

  // ---------- сортировка ----------
  const SORT_KEY = "files-sort";
  let sort = JSON.parse(localStorage.getItem(SORT_KEY) || '{"key":"name","dir":1}');
  const coll = new Intl.Collator("ru", { numeric: true, sensitivity: "base" });
  function applySort() {
    if (!list) return;
    const { key, dir } = sort;
    const val = (r) => key === "size" || key === "mtime" ? Number(r.dataset[key]) : key === "type" ? r.dataset.ext : r.dataset.name;
    const rs = rows().sort((a, b) => {
      const pa = "pin" in a.dataset, pb = "pin" in b.dataset;
      if (pa !== pb) return pa ? -1 : 1;                                  // Plex всегда первым
      const da = a.dataset.kind === "dir", db = b.dataset.kind === "dir";
      if (da !== db) return da ? -1 : 1;                                  // папки всегда сверху
      const va = val(a), vb = val(b);
      const c = typeof va === "number" ? va - vb : coll.compare(va, vb);
      return (c || coll.compare(a.dataset.name, b.dataset.name)) * dir;
    });
    const body = $("tbody", list);
    rs.forEach((r) => body.appendChild(r));
    $$("[data-sort]", list).forEach((b) => {
      const on = b.dataset.sort === key;
      b.parentElement.setAttribute("aria-sort", on ? (dir > 0 ? "ascending" : "descending") : "none");
      $("i", b).textContent = on ? (dir > 0 ? "▲" : "▼") : "";
    });
  }
  list?.addEventListener("click", (e) => {
    const b = e.target.closest("[data-sort]");
    if (!b) return;
    const key = b.dataset.sort;
    // Даты и размеры по умолчанию — сначала новые/большие, как в проводнике
    sort = { key, dir: sort.key === key ? -sort.dir : key === "mtime" || key === "size" ? -1 : 1 };
    localStorage.setItem(SORT_KEY, JSON.stringify(sort));
    applySort();
  });
  applySort();

  // ---------- выделение ----------
  let anchor = null;
  function updateSel() {
    const s = selected();
    const info = $("#sel-info");
    if (info) info.textContent = s.length ? `Выбрано: ${s.length}` : "";
  }
  function select(row, e) {
    const all = rows();
    if (e && (e.ctrlKey || e.metaKey)) row.classList.toggle("is-sel");
    else if (e && e.shiftKey && anchor) {
      const [a, b] = [all.indexOf(anchor), all.indexOf(row)].sort((x, y) => x - y);
      all.forEach((r, i) => r.classList.toggle("is-sel", i >= a && i <= b));
    } else {
      all.forEach((r) => r.classList.toggle("is-sel", r === row));
    }
    if (!e || !e.shiftKey) anchor = row;
    updateSel();
  }
  list?.addEventListener("click", (e) => {
    const row = e.target.closest("tr.row");
    if (!row || e.target.closest("a, button")) return;
    select(row, e);
  });
  list?.addEventListener("dblclick", (e) => {
    const row = e.target.closest("tr.row");
    if (row && !e.target.closest("a, button")) actions.open([row]);
  });
  document.addEventListener("mousedown", (e) => {
    if (list && !e.target.closest("#list, .menu, .modal, .bar")) { rows().forEach((r) => r.classList.remove("is-sel")); updateSel(); }
  });

  // ---------- меню правой кнопки ----------
  const menu = document.createElement("div");
  menu.className = "menu";
  menu.hidden = true;
  document.body.appendChild(menu);
  function showMenu(x, y, items) {
    menu.innerHTML = items.map((it) => it === "-" ? '<hr>' :
      `<button type="button" data-act="${it.act}" class="${it.danger ? "is-danger" : ""}">${esc(it.text)}<span>${esc(it.key || "")}</span></button>`).join("");
    menu.hidden = false;
    const r = menu.getBoundingClientRect();
    menu.style.left = `${Math.min(x, innerWidth - r.width - 8)}px`;
    menu.style.top = `${Math.min(y, innerHeight - r.height - 8)}px`;
    $("button", menu)?.focus();
  }
  const hideMenu = () => { menu.hidden = true; };
  let menuRows = [];
  function rowMenu(x, y, row) {
    if (!row.classList.contains("is-sel")) select(row);
    menuRows = live(selected());
    if (!menuRows.length) return;
    const one = menuRows.length === 1;
    const hasFile = menuRows.some((r) => r.dataset.kind === "file");
    showMenu(x, y, [
      ...(one ? [{ act: "open", text: "Открыть", key: "Enter" }] : []),
      ...(one && hasFile ? [{ act: "edit", text: "Редактировать" }] : []),
      ...(hasFile ? [{ act: "download", text: "Скачать" }] : []),
      "-",
      ...(one ? [{ act: "rename", text: "Переименовать", key: "F2" }] : []),
      { act: "move", text: `Переместить${one ? "" : ` (${menuRows.length})`}…` },
      { act: "remove", text: `Удалить${one ? "" : ` (${menuRows.length})`}`, key: "Del", danger: true },
    ]);
  }
  function areaMenu(x, y) {
    menuRows = [];
    showMenu(x, y, [{ act: "upload", text: "Загрузить файлы…" }, { act: "newfile", text: "Новый файл" }, { act: "mkdir", text: "Новая папка" }]);
  }
  if (list) {
    document.addEventListener("contextmenu", (e) => {
      if (e.target.closest(".modal, input, textarea")) return;
      const row = e.target.closest("tr.row");
      if (row) { e.preventDefault(); rowMenu(e.clientX, e.clientY, row); }
      else if (e.target.closest("main")) { e.preventDefault(); areaMenu(e.clientX, e.clientY); }
    });
    list.addEventListener("click", (e) => {
      const dots = e.target.closest(".dots");
      if (!dots) return;
      const r = dots.getBoundingClientRect();
      rowMenu(r.left - 150, r.bottom + 4, dots.closest("tr"));
      e.stopPropagation();
    });
  }
  menu.addEventListener("click", (e) => {
    const b = e.target.closest("[data-act]");
    if (!b) return;
    hideMenu();
    actions[b.dataset.act](menuRows);
  });
  document.addEventListener("mousedown", (e) => { if (!e.target.closest(".menu")) hideMenu(); });
  addEventListener("scroll", hideMenu, { passive: true });
  addEventListener("resize", hideMenu);

  // ---------- клавиатура ----------
  document.addEventListener("keydown", (e) => {
    if (!list || e.target.closest("input, textarea, .modal")) return;
    if (e.key === "Escape") { hideMenu(); rows().forEach((r) => r.classList.remove("is-sel")); updateSel(); }
    const s = live(selected());
    if (!s.length) return;
    if (e.key === "Delete") actions.remove(s);
    if (e.key === "F2" && s.length === 1) { e.preventDefault(); actions.rename(s); }
    if (e.key === "Enter" && s.length === 1) actions.open(s);
  });

  // ---------- кнопки панели ----------
  $("#upload-btn")?.addEventListener("click", actions.upload);
  $("#mkdir-btn")?.addEventListener("click", actions.mkdir);
  $("#newfile-btn")?.addEventListener("click", actions.newfile);

  // ---------- загрузка ----------
  function uploadOne(file) {
    return new Promise((resolve) => {
      const t = toast(`${file.name}: 0%`, "progress");
      const xhr = new XMLHttpRequest();
      xhr.open("PUT", `/api/upload?dir=${encodeURIComponent(folder)}&name=${encodeURIComponent(file.name)}`);
      xhr.setRequestHeader("X-Files-Action", "1");
      xhr.upload.onprogress = (e) => { if (e.lengthComputable) t.textContent = `${file.name}: ${Math.round((e.loaded / e.total) * 100)}%`; };
      xhr.onload = () => {
        t.remove();
        let data = {};
        try { data = JSON.parse(xhr.responseText); } catch { /* пусто */ }
        if (xhr.status === 200) resolve(true);
        else { toast(`${file.name}: ${data.error || `ошибка ${xhr.status}`}`, "error"); resolve(false); }
      };
      xhr.onerror = () => { t.remove(); toast(`${file.name}: нет связи с сервером`, "error"); resolve(false); };
      xhr.send(file);
    });
  }
  async function uploadAll(files) {
    files = [...files];
    if (!files.length || folder === undefined) return;
    let ok = 0;
    for (const f of files) ok += (await uploadOne(f)) ? 1 : 0;   // по одному — проще следить и не душить сеть
    if (ok) { sessionStorage.setItem("files-toast", `Загружено: ${ok} из ${files.length}`); location.reload(); }
  }
  $("#upload-input")?.addEventListener("change", (e) => uploadAll(e.target.files));

  // ---------- перетаскивание ----------
  const drop = $("#drop");
  let dragPaths = null;
  rows().forEach((r) => { if (!r.hasAttribute("data-gone")) r.draggable = true; });
  // Куда можно бросить строки: папки в списке, «Наверх» и путь сверху
  $$(".crumbs a").forEach((a) => {
    const p = decodeURIComponent(new URL(a.href).pathname.replace(/^\/browse\/?/, ""));
    a.dataset.drop = p;
  });
  const dropTarget = (el) => el.closest("tr.is-dir:not([data-gone]), [data-drop]");
  const targetPath = (el) => (el.matches("tr") ? el.dataset.path : el.dataset.drop);

  document.addEventListener("dragstart", (e) => {
    const row = e.target.closest?.("tr.row");
    if (!row) return;
    if (!row.classList.contains("is-sel")) select(row);
    dragPaths = live(selected()).map((r) => r.dataset.path);
    e.dataTransfer.effectAllowed = "move";
    e.dataTransfer.setData("text/plain", dragPaths.join("\n"));
  });
  document.addEventListener("dragend", () => { dragPaths = null; $$(".is-target").forEach((x) => x.classList.remove("is-target")); });
  const isFiles = (e) => [...(e.dataTransfer?.types || [])].includes("Files");

  document.addEventListener("dragover", (e) => {
    if (folder === undefined) return;
    if (dragPaths) {
      const t = dropTarget(e.target);
      $$(".is-target").forEach((x) => x !== t && x.classList.remove("is-target"));
      if (t && !dragPaths.includes(targetPath(t))) { e.preventDefault(); t.classList.add("is-target"); }
    } else if (isFiles(e)) {
      e.preventDefault();
      drop.hidden = false;
    }
  });
  document.addEventListener("dragleave", (e) => { if (!dragPaths && e.target === drop) drop.hidden = true; });
  document.addEventListener("drop", (e) => {
    if (folder === undefined) return;
    if (dragPaths) {
      const t = dropTarget(e.target);
      if (t) {
        e.preventDefault();
        const dest = targetPath(t);
        run("move", { paths: dragPaths, dest }, `Перемещено в «${dest || "HomeLab"}»: ${dragPaths.length}`);
      }
      return;
    }
    if (isFiles(e)) { e.preventDefault(); drop.hidden = true; uploadAll(e.dataTransfer.files); }
  });

  // ---------- FTP ----------
  const ftpBtn = $("#ftp-btn");
  async function ftpDialog() {
    const info = await fetch("/api/ftp").then((r) => r.json());
    const login = `${info.user}:${info.password}@${info.host}:${info.port}`;
    const url = `ftp://${login}/`;
    const field = (label, value) => `<label class="ftp__row"><span>${label}</span><input class="modal__input ftp__input" value="${esc(value)}" readonly>
      <button type="button" class="btn btn--small" data-copy="${esc(value)}">Копировать</button></label>`;
    const extra = info.on
      ? `<div class="ftp">${field("Сервер", info.host)}${field("Порт", info.port)}${field("Логин", info.user)}${field("Пароль", info.password)}
         <button type="button" class="btn ftp__all" data-copy="${esc(url)}">Скопировать ссылку для входа</button>
         <div class="ftp__open"><a class="btn btn--accent" href="${esc(`homelab:filezilla/${login}`)}">Открыть в FileZilla</a>
         <a class="btn btn--accent" href="${esc(`winscp-ftp://${login}/`)}">Открыть в WinSCP</a></div>
         <small class="ftp__hint">Для FileZilla на ПК один раз запустите tools/pc-links/install.ps1</small></div>`
      : "";
    const text = info.on
      ? "Включён. Видна папка HomeLab без скрытого .gitignore, удалённое уходит в корзину. Пароль новый при каждом включении."
      : "Выключен. При включении появятся адрес, логин и новый пароль.";
    const p = dialog({ title: "FTP-сервер", text, extra, okText: info.on ? "Выключить" : "Включить", danger: info.on });
    dialog.current.addEventListener("click", async (e) => {
      const b = e.target.closest("[data-copy]");
      if (!b) return;
      try { await navigator.clipboard.writeText(b.dataset.copy); toast("Скопировано", "ok"); }
      catch { b.previousElementSibling?.select?.(); toast("Не вышло — выделено, скопируйте вручную", "error"); }
    });
    $("[data-cancel]", dialog.current).textContent = "Закрыть";
    if (!(await p)) return;
    try {
      const { ftp } = await api("ftp", { on: !info.on });
      ftpBtn.innerHTML = `<i class="dot${ftp.on ? " dot--on" : ""}"></i>FTP ${ftp.on ? "вкл" : "выкл"}`;
      toast(ftp.on ? "FTP включён" : "FTP выключен", "ok");
      if (ftp.on) ftpDialog();
    } catch (err) { toast(err.message, "error"); }
  }
  ftpBtn?.addEventListener("click", ftpDialog);

  // ---------- Syncthing на этом ПК ----------
  // Сайт не видит состояние Syncthing на компьютере: ссылку homelab: выполняет tools/pc-links, он же показывает результат
  $("#sync-btn")?.addEventListener("click", () => {
    dialog({
      title: "Syncthing на этом ПК",
      text: "Пауза останавливает синхронизацию папки HomeLab на компьютере, с которого открыт сайт. Сервер продолжает работать. Результат покажет окно Windows.",
      extra: `<div class="ftp__open"><a class="btn btn--accent" href="homelab:syncthing/on">Включить</a>
        <a class="btn btn--danger" href="homelab:syncthing/off">Пауза</a></div>
        <small class="ftp__hint">Ничего не происходит? На этом ПК один раз запустите tools/pc-links/install.ps1</small>`,
      okText: "Закрыть",
    });
    $("[data-cancel]", dialog.current).hidden = true;
  });

  // ---------- корзина ----------
  const trash = $("#trash");
  if (trash) {
    trash.addEventListener("click", async (e) => {
      const b = e.target.closest("[data-restore], [data-purge]");
      if (!b) return;
      const id = b.closest("tr").dataset.id;
      if (b.hasAttribute("data-restore")) return run("restore", { id }, "Восстановлено");
      const ok = await dialog({ title: "Стереть навсегда?", text: "Вернуть будет нельзя.", okText: "Стереть", danger: true });
      if (ok) run("purge", { id }, "Стёрто");
    });
    $("#purge-all")?.addEventListener("click", async () => {
      const ok = await dialog({ title: "Очистить корзину?", text: "Всё из корзины сотрётся навсегда.", okText: "Очистить", danger: true });
      if (ok) run("purge", { all: true }, "Корзина очищена");
    });
  }
})();
