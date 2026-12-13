// Полоска HomeLab на сайте торрентов: ← Панель, 🐢 медленно (черепаха qBittorrent), пауза на 1/3/8 ч.
// Черепаха — прямо API qBittorrent; пауза на время — помощник (/homelab/api/, он сам возобновит).
(() => {
  const bar = document.createElement('div');
  bar.id = 'hl-bar';
  bar.innerHTML = `
    <a href="https://${location.hostname}:8080/" title="Панель сервера">← Панель</a><span class="sep"></span>
    <button id="hl-turtle" title="Ограничить до 2 МБ/с, например на время игр">🐢 Медленно</button><span class="sep"></span>
    <span id="hl-pause"></span>`;
  document.body.appendChild(bar);
  const turtle = bar.querySelector('#hl-turtle'), pause = bar.querySelector('#hl-pause');
  const post = (url) => fetch(url, { method: 'POST' }).then(refresh);
  const hhmm = (t) => new Date(t * 1000).toLocaleTimeString('ru', { hour: '2-digit', minute: '2-digit' });

  async function refresh() {
    try {
      const alt = await (await fetch('/api/v2/transfer/speedLimitsMode')).text();
      turtle.classList.toggle('on', alt.trim() === '1');
      const st = await (await fetch('/homelab/api/status')).json();
      pause.innerHTML = st.paused_until
        ? `<span class="state">⏸ до ${hhmm(st.paused_until)}</span><button class="on" data-resume>▶ Продолжить</button>`
        : `<button data-h="1">⏸ 1 ч</button><button data-h="3">⏸ 3 ч</button><button data-h="8">⏸ 8 ч</button>`;
    } catch (e) { /* сервер перезапускается — попробуем позже */ }
  }
  turtle.onclick = () => post('/api/v2/transfer/toggleSpeedLimitsMode');
  pause.onclick = (e) => {
    const b = e.target.closest('button');
    if (!b) return;
    post(b.dataset.resume !== undefined ? '/homelab/api/resume' : `/homelab/api/pause?hours=${b.dataset.h}`);
  };
  refresh();
  setInterval(refresh, 15000);
})();
