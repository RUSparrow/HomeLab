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
      Tab: (ed) => (ed.somethingSelected() ? ed.indentSelection("add") : ed.replaceSelection(" ".repeat(ed.getOption("indentUnit")))),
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
  addEventListener("beforeunload", (e) => { if (dirty()) { e.preventDefault(); e.returnValue = ""; } });
})();
