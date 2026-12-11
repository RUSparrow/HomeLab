// Веб-плеер HomeLab в стиле VLC Modern: свои кнопки, дорожки и субтитры, качество, серии, «продолжить».
// Видео приходит потоком /stream/<путь>?t=&a=&q= — в браузере время идёт от 0 с момента t,
// поэтому позиция в фильме = offset + video.currentTime.
(() => {
  const PATH = document.body.dataset.path;
  const enc = (p) => p.split("/").map(encodeURIComponent).join("/");
  const $ = (s, el = document) => el.querySelector(s);
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const coarse = matchMedia("(pointer: coarse)").matches;
  // Браузеры телевизоров (Samsung Tizen, LG webOS) говорят «HEVC умею», а оригинал не показывают
  const tv = /SMART-TV|Tizen|Web0S|webOS|HbbTV|BRAVIA/i.test(navigator.userAgent);

  // Иконки из VLC Modern (theme.py), 24×24, линия 1.8
  const F = 'fill="currentColor" stroke="none"';
  const ICONS = {
    play: `<path d="M7 4.8v14.4c0 .8.9 1.3 1.6.9l11.3-7.2c.6-.4.6-1.3 0-1.7L8.6 3.9C7.9 3.5 7 4 7 4.8z" ${F}/>`,
    pause: `<rect x="6" y="4.5" width="4.2" height="15" rx="1.2" ${F}/><rect x="13.8" y="4.5" width="4.2" height="15" rx="1.2" ${F}/>`,
    prev: `<path d="M18.5 5.6v12.8c0 .8-.9 1.2-1.5.8L8 13c-.6-.4-.6-1.3 0-1.7l9-6.4c.6-.5 1.5 0 1.5.7z" ${F}/><rect x="5" y="5" width="2.6" height="14" rx="1.1" ${F}/>`,
    next: `<path d="M5.5 5.6v12.8c0 .8.9 1.2 1.5.8L16 13c.6-.4.6-1.3 0-1.7l-9-6.4c-.6-.5-1.5 0-1.5.7z" ${F}/><rect x="16.4" y="5" width="2.6" height="14" rx="1.1" ${F}/>`,
    volume: `<path d="M3.5 9.6c0-.6.4-1 1-1h2.8L11.4 5c.6-.5 1.6-.1 1.6.7v12.6c0 .8-1 1.2-1.6.7l-4.1-3.6H4.5c-.6 0-1-.4-1-1z" ${F}/><path d="M16 9a4.2 4.2 0 0 1 0 6"/><path d="M18.8 6.2a8.2 8.2 0 0 1 0 11.6"/>`,
    mute: `<path d="M3.5 9.6c0-.6.4-1 1-1h2.8L11.4 5c.6-.5 1.6-.1 1.6.7v12.6c0 .8-1 1.2-1.6.7l-4.1-3.6H4.5c-.6 0-1-.4-1-1z" ${F}/><path d="M16.5 9.5l5 5M21.5 9.5l-5 5"/>`,
    subtitles: '<rect x="3" y="5" width="18" height="14" rx="2.5"/><path d="M7 15h4M13.5 15H17M7 11.5h2.5M12 11.5h5"/>',
    settings: (() => {
      const pts = [];
      for (let i = 0; i < 8; i++) {
        const a = (i * 45 * Math.PI) / 180;
        for (const [da, r] of [[-13, 9.6], [13, 9.6], [13.5, 7.2], [31.5, 7.2]]) {
          const b = a + (da * Math.PI) / 180;
          pts.push(`${(12 + r * Math.cos(b)).toFixed(2)} ${(12 + r * Math.sin(b)).toFixed(2)}`);
        }
      }
      return `<path d="M${pts.join(" L")} Z"/><circle cx="12" cy="12" r="3"/>`;
    })(),
    list: '<path d="M4 6h16M4 12h16M4 18h10"/>',
    back: '<path d="M19 12H5M11 6l-6 6 6 6"/>',
    check: '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
    close: '<path d="M6.5 6.5l11 11M17.5 6.5l-11 11"/>',
    fullscreen: '<path d="M4 9V5.5C4 4.7 4.7 4 5.5 4H9M15 4h3.5c.8 0 1.5.7 1.5 1.5V9M20 15v3.5c0 .8-.7 1.5-1.5 1.5H15M9 20H5.5C4.7 20 4 19.3 4 18.5V15"/>',
    "exit-fullscreen": '<path d="M9 4v3.5C9 8.3 8.3 9 7.5 9H4M20 9h-3.5C15.7 9 15 8.3 15 7.5V4M15 20v-3.5c0-.8.7-1.5 1.5-1.5H20M4 15h3.5c.8 0 1.5.7 1.5 1.5V20"/>',
    "skip-back": `<path d="M5.2 9.2A7.8 7.8 0 1 1 4.6 14"/><path d="M4.4 4.8v4.6H9"/><text x="13" y="15.6" font-family="Segoe UI, system-ui, sans-serif" font-size="8.4" font-weight="700" text-anchor="middle" ${F}>10</text>`,
    "skip-fwd": `<path d="M18.8 9.2A7.8 7.8 0 1 0 19.4 14"/><path d="M19.6 4.8v4.6H15"/><text x="11" y="15.6" font-family="Segoe UI, system-ui, sans-serif" font-size="8.4" font-weight="700" text-anchor="middle" ${F}>30</text>`,
  };
  const icon = (n) => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[n]}</svg>`;
  const btn = (id, ic, title, cls = "ib") => `<button type="button" class="${cls}" id="${id}" title="${title}" aria-label="${title}">${icon(ic)}</button>`;

  document.body.insertAdjacentHTML("beforeend", `
<div class="pl" id="pl">
  <video id="v" playsinline preload="auto"></video>
  <div class="pl__subs" id="subs" aria-live="off"></div>
  <div class="pl__spin" id="spin" hidden></div>
  <div class="pl__osd" id="osd" hidden></div>
  <div class="pl__msg" id="msg" hidden></div>
  <header class="pl__top">
    <a class="ib" href="${esc(document.body.dataset.back)}" title="К файлам" aria-label="К файлам">${icon("back")}</a>
    <div class="pl__title"><b id="title"></b><span id="info"></span></div>
  </header>
  <div class="pl__bar" id="bar">
    <div class="pl__seekrow">
      <span class="t" id="tcur">0:00</span>
      <div class="seek" id="seek" role="slider" aria-label="Перемотка" tabindex="0"><div class="seek__track"><i class="seek__buf" id="buf"></i><i class="seek__fill" id="fill"></i></div><i class="seek__knob" id="knob"></i><span class="seek__tip" id="tip"></span></div>
      <span class="t" id="tlen">0:00</span>
    </div>
    <div class="pl__row">
      <div class="pl__side">${btn("mute", "volume", "Без звука (M)")}<input type="range" class="vol" id="vol" min="0" max="1" step="0.02" aria-label="Громкость"></div>
      <div class="pl__mid">${btn("prev", "prev", "Предыдущая серия (P)", "ib ib--sm")}${btn("back10", "skip-back", "Назад на 10 секунд (←)", "ib ib--lg")}${btn("play", "play", "Пауза / играть (пробел)", "playbtn")}${btn("fwd30", "skip-fwd", "Вперёд на 30 секунд (→)", "ib ib--lg")}${btn("next", "next", "Следующая серия (N)", "ib ib--sm")}</div>
      <div class="pl__side pl__side--r">${btn("tracks", "subtitles", "Субтитры и аудио")}${btn("gear", "settings", "Качество и скорость")}${btn("epsb", "list", "Серии")}${btn("fs", "fullscreen", "Во весь экран (F)")}</div>
    </div>
  </div>
  <div class="pop" id="pop" hidden></div>
  <aside class="eps" id="eps" hidden><div class="eps__head"><b>Серии</b>${btn("epsx", "close", "Закрыть")}</div><div class="eps__list" id="epslist"></div></aside>
</div>`);

  const v = $("#v"), pl = $("#pl"), pop = $("#pop");
  const S = {
    info: null, offset: 0, a: 0, mode: "", forced: "", sub: null, cues: [], subDelay: 0, subTimer: 0,
    q: localStorage.getItem("pl-q") || "auto", pref: JSON.parse(localStorage.getItem("pl-pref") || "{}"),
    dragging: false, lastSave: 0, retried: 0, nextTimer: 0,
  };
  const dur = () => S.info?.duration || 0;
  const pos = () => S.offset + (v.currentTime || 0);
  const fmt = (t) => {
    t = Math.max(0, Math.floor(t));
    const h = Math.floor(t / 3600), m = Math.floor((t % 3600) / 60), s = t % 60;
    return h ? `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}` : `${m}:${String(s).padStart(2, "0")}`;
  };
  const nice = (name) => name.replace(/\.[^.]+$/, "").replace(/[._]+/g, " ").trim();

  // ---------- сообщения ----------
  let osdT;
  function osd(text, ms = 1400) {
    const o = $("#osd");
    o.textContent = text;
    o.hidden = false;
    clearTimeout(osdT);
    osdT = setTimeout(() => (o.hidden = true), ms);
  }
  function message(html, ms = 0) {
    const m = $("#msg");
    m.className = "pl__msg";
    m.innerHTML = html;
    m.hidden = !html;
    if (ms) setTimeout(() => { if (m.innerHTML === html) m.hidden = true; }, ms);
    return m;
  }

  // ---------- качество ----------
  function canOrig() {
    const mime = S.info?.video?.mime;
    return !!mime && v.canPlayType(`video/mp4; codecs="${mime}, mp4a.40.2"`) !== "";
  }
  function resolveMode() {
    if (S.forced) return S.forced;
    if (S.q === "orig") return canOrig() ? "orig" : autoQ();
    if (S.q !== "auto") return S.q;
    // Авто: оригинал, если браузер его тянет; на телефоне 4K — перекодировать (меньше трафика и батареи)
    const big = (S.info.video?.width || 0) > 1920;
    return canOrig() && !tv && !(coarse && big) ? "orig" : autoQ();
  }
  // 4K HDR сервер перекодирует в 1080p лишь в 1,2 раза быстрее фильма — впритык; 720p — с запасом
  const autoQ = () => ((S.info.video?.width || 0) > 1920 && S.info.video?.hdr ? "720" : "1080");
  function describe() {
    const vi = S.info.video;
    const src = vi ? `${vi.width > 1920 ? "4K" : vi.height >= 1000 ? "1080p" : vi.height + "p"}${vi.hdr ? " HDR" : ""} ${vi.codec.toUpperCase()}` : "";
    const how = S.mode === "orig" ? "оригинал" : vi && vi.height <= +S.mode ? "перекодирование" : `перекодирование в ${S.mode}p`;
    $("#info").textContent = [src, how].filter(Boolean).join(" · ");
  }

  // ---------- загрузка потока ----------
  let loadSeq = 0;
  async function load(t, autoplay = true) {
    const seq = ++loadSeq;
    t = Math.max(0, Math.min(t, dur() - 1));
    S.mode = resolveMode();
    describe();
    spin(true);
    if (S.mode === "orig" && t > 0) {
      // без перекодирования поток может начаться только с ключевого кадра
      try { t = (await (await fetch(`/api/seek/${enc(PATH)}?t=${t.toFixed(2)}`)).json()).t; } catch { /* как есть */ }
      if (seq !== loadSeq) return;
    }
    S.offset = t;
    v.src = `/stream/${enc(PATH)}?t=${t.toFixed(3)}&a=${S.a}&q=${S.mode}`;
    if (autoplay) v.play().catch(() => { spin(false); showBar(); });
    renderTime();
    // оригинал не пошёл за 15 с (браузер принял поток, но не показывает) — перекодируем
    if (S.mode === "orig") {
      setTimeout(() => {
        if (seq === loadSeq && S.mode === "orig" && S.playedSeq !== seq && !(v.paused && v.readyState >= 3)) fallback();
      }, 15000);
    }
  }
  function seekTo(t) {
    t = Math.max(0, Math.min(t, dur() - 1));
    const rel = t - S.offset;
    for (let i = 0; i < v.buffered.length; i++) {
      if (rel >= v.buffered.start(i) && rel <= v.buffered.end(i) - 0.5) { v.currentTime = rel; renderTime(); return; }
    }
    load(t, !v.paused || v.readyState === 0);
  }
  const skip = (d) => { seekTo(pos() + d); osd(`${d > 0 ? "+" : "−"}${Math.abs(d)} с · ${fmt(pos() + d)}`); };

  function spin(on) { $("#spin").hidden = !on; }
  v.addEventListener("waiting", () => spin(true));
  v.addEventListener("playing", () => { spin(false); S.retried = 0; S.playedSeq = loadSeq; });
  v.addEventListener("canplay", () => spin(false));
  v.addEventListener("loadeddata", () => {
    // звук есть, а картинки нет — браузер не смог декодировать оригинал
    if (S.mode === "orig" && S.info.video && !v.videoWidth) fallback();
  });
  v.addEventListener("error", () => {
    if (!v.src || !S.info) return;
    $("#play").innerHTML = icon("play");
    if (S.mode === "orig") return fallback();
    if (S.retried++ < 3) return setTimeout(() => load(S.lastPos ?? pos(), true), 1500);
    spin(false);
    message(`<p>Не получается воспроизвести.</p><button type="button" class="btn" onclick="location.reload()">Ещё раз</button>`);
  });
  function fallback() {
    S.forced = autoQ();
    osd(`Браузер не тянет оригинал — перекодирую в ${S.forced}p`, 3500);
    load(S.lastPos ?? S.offset);
  }
  v.addEventListener("ended", () => {
    if (pos() < dur() - 20) return load(pos());   // связь оборвалась посреди фильма — продолжаем
    save(true);
    const n = neighbour(1);
    if (n) countdown(n);
  });

  // ---------- время и полоса перемотки ----------
  const seek = $("#seek");
  function renderTime(at) {
    const p = at ?? pos();
    if (!S.dragging || at !== undefined) {
      const f = dur() ? (p / dur()) * 100 : 0;
      $("#fill").style.width = `${f}%`;
      $("#knob").style.left = `${f}%`;
    }
    $("#tcur").textContent = fmt(p);
    let end = 0;
    for (let i = 0; i < v.buffered.length; i++) end = Math.max(end, v.buffered.end(i));
    $("#buf").style.left = `${(S.offset / dur()) * 100 || 0}%`;
    $("#buf").style.width = `${Math.max(0, (end / dur()) * 100) || 0}%`;
    seek.setAttribute("aria-valuetext", fmt(p));
  }
  v.addEventListener("timeupdate", () => {
    if (!S.dragging) renderTime();
    S.lastPos = pos();
    if (!v.paused && Date.now() - S.lastSave > 10000) save();
  });
  const atX = (x) => { const r = seek.getBoundingClientRect(); return Math.max(0, Math.min(1, (x - r.left) / r.width)) * dur(); };
  seek.addEventListener("pointerdown", (e) => {
    S.dragging = true;
    seek.setPointerCapture(e.pointerId);
    seek.classList.add("is-drag");
    renderTime(atX(e.clientX));
  });
  seek.addEventListener("pointermove", (e) => {
    const t = atX(e.clientX), tip = $("#tip");
    tip.textContent = fmt(t);
    tip.style.left = `${(t / dur()) * 100}%`;
    if (S.dragging) renderTime(t);
  });
  seek.addEventListener("pointerup", (e) => {
    if (!S.dragging) return;
    S.dragging = false;
    seek.classList.remove("is-drag");
    seekTo(atX(e.clientX));
  });
  seek.addEventListener("keydown", (e) => {
    if (e.key === "ArrowLeft" || e.key === "ArrowRight") { e.preventDefault(); e.stopPropagation(); skip(e.key === "ArrowLeft" ? -10 : 30); }
  });

  // ---------- кнопки ----------
  function togglePlay() {
    if (v.paused) { v.play().catch(() => load(pos())); } else v.pause();
  }
  v.addEventListener("play", () => { $("#play").innerHTML = icon("pause"); pl.classList.add("is-playing"); hideSoon(); });
  v.addEventListener("pause", () => { $("#play").innerHTML = icon("play"); pl.classList.remove("is-playing"); showBar(); save(); });
  $("#play").onclick = togglePlay;
  $("#back10").onclick = () => skip(-10);
  $("#fwd30").onclick = () => skip(30);

  const vol = $("#vol");
  v.volume = +(localStorage.getItem("pl-vol") ?? 1);
  v.muted = localStorage.getItem("pl-muted") === "1";
  function syncVol() {
    vol.value = v.muted ? 0 : v.volume;
    vol.style.setProperty("--v", `${(v.muted ? 0 : v.volume) * 100}%`);
    $("#mute").innerHTML = icon(v.muted || v.volume === 0 ? "mute" : "volume");
    localStorage.setItem("pl-vol", v.volume);
    localStorage.setItem("pl-muted", v.muted ? "1" : "0");
  }
  vol.oninput = () => { v.volume = +vol.value; v.muted = v.volume === 0; syncVol(); };
  $("#mute").onclick = () => { v.muted = !v.muted; syncVol(); osd(v.muted ? "Без звука" : `Громкость ${Math.round(v.volume * 100)}%`); };
  syncVol();

  function toggleFs() {
    if (document.fullscreenElement) return document.exitFullscreen();
    pl.requestFullscreen?.().then(() => screen.orientation?.lock?.("landscape").catch(() => {})).catch(() => {});
  }
  $("#fs").onclick = toggleFs;
  document.addEventListener("fullscreenchange", () => { $("#fs").innerHTML = icon(document.fullscreenElement ? "exit-fullscreen" : "fullscreen"); });

  // ---------- скрытие панели ----------
  let hideT;
  function showBar() { pl.classList.remove("is-idle"); hideSoon(); }
  function hideSoon() {
    clearTimeout(hideT);
    hideT = setTimeout(() => { if (!v.paused && pop.hidden && !S.dragging) pl.classList.add("is-idle"); }, coarse ? 3500 : 2500);
  }
  pl.addEventListener("pointermove", (e) => { if (e.pointerType === "mouse") showBar(); });
  v.addEventListener("click", () => {
    if (!pop.hidden) return closePop();
    if (coarse) { pl.classList.contains("is-idle") ? showBar() : pl.classList.add("is-idle"); } else togglePlay();
  });
  v.addEventListener("dblclick", (e) => {
    if (!coarse) return toggleFs();
    const x = e.clientX / innerWidth;   // двойное касание: слева — назад, справа — вперёд
    if (x < 0.35) skip(-10); else if (x > 0.65) skip(10); else toggleFs();
  });

  // ---------- всплывающие меню ----------
  let popFor = "";
  function closePop() { pop.hidden = true; popFor = ""; hideSoon(); }
  function openPop(kind, render) {
    if (popFor === kind) return closePop();
    popFor = kind;
    render();
    pop.hidden = false;
    clearTimeout(hideT);
  }
  const row = (text, on, act, extra = "") =>
    `<button type="button" class="opt${on ? " is-on" : ""}" data-act="${esc(act)}">${icon("check")}<span>${esc(text)}${extra}</span></button>`;
  const label = (t) => `<p class="pop__label">${esc(t)}</p>`;
  const langName = { rus: "русский", eng: "английский", ukr: "украинский", est: "эстонский", ger: "немецкий", deu: "немецкий", fre: "французский", fra: "французский", spa: "испанский", ita: "итальянский", jpn: "японский", kor: "корейский", chi: "китайский", zho: "китайский" };
  const trackName = (t, i, kind) => {
    const parts = [t.title, langName[t.lang] || (t.lang && t.lang !== "und" ? t.lang : "")].filter(Boolean);
    return parts.join(" · ") || `${kind} ${i + 1}`;
  };
  function subList() {
    const list = [];
    S.info.subs.forEach((s, i) => list.push({ key: `s${i}`, name: trackName(s, i, "Субтитры") + (s.forced ? " (надписи)" : ""), ok: s.text, s }));
    S.info.external.forEach((x) => list.push({ key: `x:${x.path}`, name: `${x.name} (файл)`, ok: true, x }));
    return list;
  }
  function renderTracks() {
    let h = label("Субтитры") + row("Выкл.", !S.sub, "sub:");
    for (const s of subList()) {
      h += s.ok ? row(s.name, S.sub?.key === s.key, `sub:${s.key}`, S.sub?.key === s.key && S.sub.status ? `<small>${esc(S.sub.status)}</small>` : "")
        : `<div class="opt is-off">${icon("check")}<span>${esc(s.name)}<small>картинками — браузер не покажет</small></span></div>`;
    }
    if (S.sub) h += `<div class="pop__delay"><button type="button" class="btn" data-act="delay:-0.1">−0.1 с</button><span>Задержка ${S.subDelay >= 0 ? "+" : ""}${S.subDelay.toFixed(1)} с</span><button type="button" class="btn" data-act="delay:0.1">+0.1 с</button></div>`;
    h += `<hr>${label("Аудио")}`;
    if (!S.info.audio.length) h += `<div class="opt is-off"><span>Нет дорожек</span></div>`;
    S.info.audio.forEach((a, i) => { h += row(trackName(a, i, "Дорожка") + (a.channels > 2 ? ` · ${a.channels === 6 ? "5.1" : a.channels === 8 ? "7.1" : a.channels + " кан."}` : ""), i === S.a, `audio:${i}`); });
    pop.innerHTML = h;
    pop.className = "pop pop--tracks";
  }
  function renderGear() {
    const qs = [["auto", "Авто"], ["orig", "Оригинал"], ["1080", "1080p"], ["720", "720p"]];
    const rates = [0.5, 0.75, 1, 1.25, 1.5, 2];
    let h = label("Качество") + `<div class="seg">${qs.map(([k, t]) => `<button type="button" class="${S.q === k ? "is-on" : ""}" data-act="q:${k}"${k === "orig" && !canOrig() ? " disabled" : ""}>${t}</button>`).join("")}</div>`;
    h += `<p class="pop__hint">${canOrig() ? "Оригинал — без нагрузки на сервер, но нужен быстрый интернет." : "Этот браузер не умеет показывать оригинал — сервер перекодирует."} Сейчас: ${S.mode === "orig" ? "оригинал" : S.mode + "p"}.</p>`;
    h += label("Скорость") + `<div class="seg">${rates.map((r) => `<button type="button" class="${v.playbackRate === r ? "is-on" : ""}" data-act="rate:${r}">${r === 1 ? "1×" : r}</button>`).join("")}</div>`;
    pop.innerHTML = h;
    pop.className = "pop pop--gear";
  }
  $("#tracks").onclick = () => openPop("tracks", renderTracks);
  $("#gear").onclick = () => openPop("gear", renderGear);
  pop.addEventListener("click", (e) => {
    const b = e.target.closest("[data-act]");
    if (!b) return;
    const [k, ...rest] = b.dataset.act.split(":");
    const val = rest.join(":");
    if (k === "sub") { pickSub(val); renderTracks(); }
    if (k === "delay") { S.subDelay = Math.round((S.subDelay + +val) * 10) / 10; renderTracks(); }
    if (k === "audio") {
      S.a = +val;
      remember();
      osd(`Аудио: ${trackName(S.info.audio[S.a], S.a, "Дорожка")}`);
      load(pos(), !v.paused);
      renderTracks();
    }
    if (k === "q") {
      S.q = val;
      S.forced = "";
      localStorage.setItem("pl-q", val);
      const was = S.mode;
      if (resolveMode() !== was) load(pos(), !v.paused);
      renderGear();
    }
    if (k === "rate") { v.playbackRate = +val; osd(`Скорость ${val}×`); renderGear(); }
  });
  document.addEventListener("pointerdown", (e) => {
    if (!pop.hidden && !pop.contains(e.target) && !e.target.closest("#tracks, #gear")) closePop();
  });

  // ---------- субтитры ----------
  function parseCues(text) {
    const cues = [];
    const time = (s) => { const p = s.trim().replace(",", ".").split(":").map(Number); return p.reduce((a, b) => a * 60 + b, 0); };
    for (const block of text.replace(/\r/g, "").split(/\n\n+/)) {
      const lines = block.split("\n");
      const i = lines.findIndex((l) => l.includes("-->"));
      if (i < 0) continue;
      const [a, b] = lines[i].split("-->");
      const body = lines.slice(i + 1).join("\n").replace(/\\N/gi, "\n").replace(/\{[^}]*\}/g, "").replace(/<[^>]+>/g, "").trim();
      if (body) cues.push({ start: time(a), end: time(b.trim().split(/\s+/)[0]), text: body });
    }
    return cues.sort((x, y) => x.start - y.start);
  }
  async function pickSub(key) {
    clearTimeout(S.subTimer);
    S.cues = [];
    $("#subs").textContent = "";
    const s = subList().find((x) => x.key === key);
    S.sub = s ? { key, status: "" } : null;
    remember();
    if (!s) return;
    if (s.x) {
      try {
        // старые .srt часто в Windows-1251
        const buf = await (await fetch(`/raw/${enc(s.x.path)}`)).arrayBuffer();
        let text;
        try { text = new TextDecoder("utf-8", { fatal: true }).decode(buf); } catch { text = new TextDecoder("windows-1251").decode(buf); }
        S.cues = parseCues(text);
      } catch { S.sub.status = "не загрузились"; }
      return;
    }
    const n = +key.slice(1);
    const poll = async () => {
      if (S.sub?.key !== key) return;
      try {
        const r = await (await fetch(`/api/subs/${enc(PATH)}?s=${n}`)).json();
        S.cues = parseCues(r.vtt);
        const upto = S.cues.length ? S.cues[S.cues.length - 1].end : 0;
        S.sub.status = r.done ? "" : `достаю из файла… готово до ${fmt(upto)}`;
        if (!r.done) S.subTimer = setTimeout(poll, 5000);
      } catch { S.sub.status = "не загрузились"; }
      if (popFor === "tracks") renderTracks();
    };
    S.sub.status = "достаю из файла…";
    poll();
  }
  let lastSubText = "";
  (function subLoop() {
    let t = "";
    if (S.cues.length) {
      const p = pos() - S.subDelay;
      for (const c of S.cues) { if (c.start > p) break; if (p <= c.end) t += (t ? "\n" : "") + c.text; }
    }
    if (t !== lastSubText) { $("#subs").textContent = t; lastSubText = t; }
    requestAnimationFrame(subLoop);
  })();

  // ---------- выбор дорожек как в прошлый раз (сериалы) ----------
  function remember() {
    const a = S.info.audio[S.a];
    const s = S.sub && subList().find((x) => x.key === S.sub.key);
    S.pref = { audio: a ? { title: a.title, lang: a.lang } : null, sub: s ? (s.x ? { ext: true } : { title: s.s.title, lang: s.s.lang, forced: s.s.forced }) : null };
    localStorage.setItem("pl-pref", JSON.stringify(S.pref));
  }
  function applyPref() {
    const A = S.info.audio, p = S.pref;
    let i = p.audio ? A.findIndex((a) => a.title === p.audio.title && a.lang === p.audio.lang) : -1;
    if (i < 0 && p.audio) i = A.findIndex((a) => a.lang === p.audio.lang);
    if (i < 0) i = Math.max(0, A.findIndex((a) => a.default));
    S.a = i;
    if (!p.sub) return null;
    const list = subList();
    if (p.sub.ext) return list.find((x) => x.x)?.key || null;
    const m = list.find((x) => x.s && x.ok && x.s.title === p.sub.title && x.s.lang === p.sub.lang)
      || list.find((x) => x.s && x.ok && x.s.lang === p.sub.lang && x.s.forced === p.sub.forced);
    return m?.key || null;
  }

  // ---------- где остановился ----------
  function save(finished = false) {
    if (!S.info || !dur()) return;
    S.lastSave = Date.now();
    fetch("/api/watch", {
      method: "POST", keepalive: true,
      headers: { "Content-Type": "application/json", "X-Files-Action": "1" },
      body: JSON.stringify({ path: PATH, pos: finished ? dur() : pos(), dur: dur() }),
    }).catch(() => {});
  }
  addEventListener("pagehide", () => { if (v.currentTime) save(); });

  // ---------- серии ----------
  const eps = () => S.info.episodes;
  function neighbour(d) {
    const i = eps().findIndex((x) => x.path === PATH);
    return i < 0 ? null : eps()[i + d] || null;
  }
  const go = (ep) => { save(); location.href = `/play/${enc(ep.path)}`; };
  function renderEps() {
    $("#epslist").innerHTML = eps().map((x) => {
      const w = x.watch, p = w && w.dur ? Math.min(100, (w.pos / w.dur) * 100) : 0;
      return `<a class="ep${x.path === PATH ? " is-cur" : ""}" href="/play/${esc(enc(x.path))}"><span>${esc(nice(x.name))}</span>${p ? `<i style="--p:${p.toFixed(1)}%"></i>` : ""}</a>`;
    }).join("");
    $(".ep.is-cur")?.scrollIntoView({ block: "center" });
  }
  $("#epsb").onclick = () => { const e = $("#eps"); e.hidden = !e.hidden; if (!e.hidden) renderEps(); };
  $("#epsx").onclick = () => ($("#eps").hidden = true);
  $("#prev").onclick = () => { const n = neighbour(-1); if (n) go(n); };
  $("#next").onclick = () => { const n = neighbour(1); if (n) go(n); };
  function countdown(ep) {
    let left = 8;
    const tick = () => {
      if (left <= 0) return go(ep);
      const m = message(`<p>Следующая серия через ${left}</p><b>${esc(nice(ep.name))}</b><div><button type="button" class="btn btn--accent" data-now>Смотреть</button><button type="button" class="btn" data-cancel>Отмена</button></div>`);
      m.querySelector("[data-now]").onclick = () => go(ep);
      m.querySelector("[data-cancel]").onclick = () => { clearTimeout(S.nextTimer); message(""); };
      left--;
      S.nextTimer = setTimeout(tick, 1000);
    };
    tick();
  }

  // ---------- клавиатура ----------
  document.addEventListener("keydown", (e) => {
    if (e.target.closest("input, textarea") && e.target.type !== "range") return;
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    const k = e.key.toLowerCase();
    const acts = {
      " ": togglePlay, k: togglePlay, arrowleft: () => skip(-10), arrowright: () => skip(30), j: () => skip(-10), l: () => skip(10),
      arrowup: () => { v.muted = false; v.volume = Math.min(1, v.volume + 0.05); syncVol(); osd(`Громкость ${Math.round(v.volume * 100)}%`); },
      arrowdown: () => { v.volume = Math.max(0, v.volume - 0.05); syncVol(); osd(`Громкость ${Math.round(v.volume * 100)}%`); },
      f: toggleFs, m: () => $("#mute").click(), n: () => $("#next").click(), p: () => $("#prev").click(),
      escape: () => { closePop(); $("#eps").hidden = true; },
    };
    if (acts[k]) { e.preventDefault(); acts[k](); showBar(); }
  });

  // ---------- старт ----------
  (async () => {
    $("#title").textContent = nice(PATH.split("/").pop());
    spin(true);
    let info;
    try {
      const r = await fetch(`/api/media/${enc(PATH)}`);
      info = await r.json();
      if (!r.ok) throw new Error(info.error || `Ошибка ${r.status}`);
    } catch (err) {
      spin(false);
      return message(`<p>${esc(err.message)}</p>`);
    }
    S.info = info;
    if (!info.episodes.length) { for (const id of ["prev", "next", "epsb"]) $(`#${id}`).hidden = true; }
    $("#tlen").textContent = fmt(dur());
    const sub = applyPref();
    if (sub) pickSub(sub);
    const w = info.watch;
    const resume = w && w.pos > 30 && w.pos < dur() - 120 ? w.pos : 0;
    await load(resume);
    if (resume) {
      const m = message(`<p>Продолжаю с ${fmt(resume)}</p><div><button type="button" class="btn" data-start>С начала</button></div>`, 7000);
      m.classList.add("pl__msg--corner");
      m.querySelector("[data-start]").onclick = () => { message(""); load(0); };
    }
  })();
})();
