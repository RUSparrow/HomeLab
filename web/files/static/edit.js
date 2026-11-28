// Редактор файла: CodeMirror 5, сохранение через /api/save с проверкой, что файл не поменяли.
(() => {
  const area = document.getElementById("editor");
  if (!area || !window.CodeMirror) return;
  const state = document.getElementById("edit-state");
  const saveBtn = document.getElementById("save");
  const MODES = {
    python: "python", javascript: "javascript", typescript: "text/typescript", bash: "shell",
    yaml: "yaml", json: "application/json", markdown: "markdown", css: "css", sql: "sql",
    ini: "properties", nginx: "nginx", dockerfile: "dockerfile", go: "go", rust: "rust", java: "text/x-java",
    xml: /\.(html?)$/i.test(area.dataset.name) ? "htmlmixed" : "xml",
  };
  if (/\.toml$/i.test(area.dataset.name)) MODES.ini = "toml";
  const twoSpaces = ["yaml", "javascript", "typescript", "json", "css", "xml"].includes(area.dataset.lang);

  const cm = CodeMirror.fromTextArea(area, {
    mode: MODES[area.dataset.lang] || null,
    theme: "vscode",
    lineNumbers: true,
    lineWrapping: false,
    indentUnit: twoSpaces ? 2 : 4,
    tabSize: twoSpaces ? 2 : 4,
    indentWithTabs: false,
    matchBrackets: true,
    autoCloseBrackets: true,
    styleActiveLine: true,
    lineSeparator: area.dataset.eol === "crlf" ? "\r\n" : null,
    viewportMargin: 50,
    extraKeys: {
      "Ctrl-S": () => save(), "Cmd-S": () => save(),
      Tab: (ed) => {
        if (acceptGhost()) return;
        if (ed.somethingSelected()) ed.indentSelection("add");
        else ed.replaceSelection(" ".repeat(ed.getOption("indentUnit")));
      },
      Esc: () => clearGhost(),
      "Ctrl-Space": (ed) => ed.showHint({ hint: wordHint, completeSingle: false }),
      "Shift-Tab": (ed) => ed.indentSelection("subtract"),
    },
  });
  cm.setSize(null, "calc(100vh - 290px)");
  cm.focus();

  let mtime = area.dataset.mtime;
  let clean = cm.changeGeneration();
  const dirty = () => !cm.isClean(clean);
  const show = (text, kind = "") => { state.textContent = text; state.dataset.kind = kind; };
  cm.on("change", () => show(dirty() ? "Есть несохранённые изменения" : "Без изменений", dirty() ? "dirty" : ""));

  let busy = false;
  async function save() {
    if (busy || !dirty()) { if (!dirty()) show("Нечего сохранять"); return; }
    busy = true;
    saveBtn.disabled = true;
    show("Сохраняю…");
    const gen = cm.changeGeneration();
    try {
      const res = await fetch("/api/save", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Files-Action": "1" },
        body: JSON.stringify({ path: area.dataset.path, content: cm.getValue(), mtime }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.error || `Ошибка ${res.status}`);
      mtime = String(data.done.mtime);
      clean = gen;
      show(`Сохранено в ${new Date().toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" })}`, "ok");
    } catch (err) {
      show(err.message, "error");
    } finally {
      busy = false;
      saveBtn.disabled = false;
    }
  }
  saveBtn.addEventListener("click", save);

  // ---------- простые подсказки: слова из файла + ключевые слова языка ----------
  const KEYWORDS = {
    python: "False None True and as assert async await break class continue def del elif else except finally for from global if import in is lambda nonlocal not or pass raise return try while with yield print len range enumerate open self",
    bash: "if then else elif fi for while do done case esac function return local export echo exit set readonly",
    yaml: "true false null",
    dockerfile: "FROM RUN CMD COPY ADD WORKDIR ENV ARG EXPOSE ENTRYPOINT USER VOLUME LABEL HEALTHCHECK",
    nginx: "server listen location proxy_pass root index return rewrite include alias try_files proxy_set_header",
  };
  const NATIVE = { javascript: "javascript", typescript: "javascript", css: "css", sql: "sql" };
  function wordHint(ed) {
    const base = CodeMirror.hint.anyword(ed, { word: /[\w$]+/ }) || { list: [] };
    const cur = ed.getCursor();
    const tok = ed.getTokenAt(cur);
    const word = tok.string.slice(0, cur.ch - tok.start).replace(/^[^\w$]+/, "");
    const lang = area.dataset.lang;
    let extra = (KEYWORDS[lang] || "").split(" ").filter((k) => k && k.startsWith(word) && k !== word);
    const nat = NATIVE[lang] && CodeMirror.hint[NATIVE[lang]];
    if (nat) { try { extra = extra.concat((nat(ed) || { list: [] }).list.map((x) => (typeof x === "string" ? x : x.text))); } catch { /* пусто */ } }
    const list = [...new Set([...extra, ...base.list])].filter((w) => w !== word).slice(0, 40);
    return { list, from: CodeMirror.Pos(cur.line, cur.ch - word.length), to: cur };
  }
  cm.on("inputRead", (ed, ch) => {
    if (ed.state.completionActive || !/^[\w$]$/.test(ch.text.join(""))) return;
    const cur = ed.getCursor();
    const before = ed.getLine(cur.line).slice(0, cur.ch);
    if ((before.match(/[\w$]+$/) || [""])[0].length >= 2) ed.showHint({ hint: wordHint, completeSingle: false });
  });

  // ---------- ИИ-подсказки: локальная модель на сервере, серым после курсора ----------
  const aiBtn = document.createElement("button");
  aiBtn.type = "button";
  aiBtn.className = "btn btn--ghost";
  aiBtn.title = "Подсказки кода от локальной модели (Ollama на сервере). Tab — принять, Esc — убрать";
  saveBtn.after(aiBtn);
  let aiOn = localStorage.getItem("files-ai") !== "off";
  const paintAi = (text) => { aiBtn.textContent = text || (aiOn ? "ИИ: вкл" : "ИИ: выкл"); aiBtn.classList.toggle("is-on", aiOn); };
  paintAi();
  aiBtn.addEventListener("click", () => { aiOn = !aiOn; localStorage.setItem("files-ai", aiOn ? "on" : "off"); clearGhost(); paintAi(); cm.focus(); });

  let ghost = null, timer = null, ctrl = null;
  function clearGhost() {
    if (ghost) { ghost.mark.clear(); ghost = null; }
    return false;
  }
  function acceptGhost() {
    if (!ghost) return false;
    const { text, pos } = ghost;
    clearGhost();
    cm.replaceRange(text, pos);
    return true;
  }
  function schedule() {
    clearTimeout(timer);
    if (ctrl) { ctrl.abort(); ctrl = null; }
    if (aiOn) timer = setTimeout(ask, 700);
  }
  async function ask() {
    if (cm.somethingSelected() || cm.state.completionActive) return;
    const cur = cm.getCursor();
    const after = cm.getLine(cur.line).slice(cur.ch);
    if (!/^[\s)\]}'",;:]*$/.test(after)) return;            // посреди строки не мешаем
    const last = cm.lastLine();
    const prefix = cm.getRange(CodeMirror.Pos(Math.max(0, cur.line - 80), 0), cur);
    const suffix = cm.getRange(cur, CodeMirror.Pos(Math.min(last, cur.line + 30), cm.getLine(Math.min(last, cur.line + 30)).length));
    const gen = cm.changeGeneration();
    ctrl = new AbortController();
    paintAi("ИИ думает…");
    try {
      const res = await fetch("/api/complete", {
        method: "POST", signal: ctrl.signal,
        headers: { "Content-Type": "application/json", "X-Files-Action": "1" },
        body: JSON.stringify({ prefix, suffix }),
      });
      const data = await res.json().catch(() => ({}));
      paintAi();
      const text = (data.text || "").replace(/\s+$/, "");
      const now = cm.getCursor();
      if (!text.trim() || cm.changeGeneration() !== gen || now.line !== cur.line || now.ch !== cur.ch) return;
      const span = document.createElement("span");
      span.className = "cm-ghost";
      span.textContent = text;
      ghost = { text, pos: cur, mark: cm.setBookmark(cur, { widget: span, insertLeft: true }) };
    } catch {
      paintAi();
    }
  }
  cm.on("changes", () => { clearGhost(); schedule(); });
  cm.on("cursorActivity", () => { if (ghost && CodeMirror.cmpPos(cm.getCursor(), ghost.pos) !== 0) clearGhost(); });
  cm.on("blur", () => { clearTimeout(timer); clearGhost(); });
  addEventListener("beforeunload", (e) => { if (dirty()) { e.preventDefault(); e.returnValue = ""; } });
})();
