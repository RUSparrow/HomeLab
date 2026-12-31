// Диагностика (идёт ПЕРЕД скриптом TizenTube): шлёт события на сервер — docker logs websites | grep /log?
(function () {
  if (window.__hlDiag) return; window.__hlDiag = 1;
  var t0 = Date.now(), n = 0;
  function b(k, v) {
    if (++n > 200) return;
    try { (new Image()).src = 'http://192.168.0.176:8098/log?k=' + encodeURIComponent(k) + '&v=' + encodeURIComponent(String(v).slice(0, 300)) + '&t=' + (Date.now() - t0) + '&top=' + (window.top === window ? 1 : 0); } catch (e) {}
  }
  window.__hlBeacon = b;
  b('start', document.readyState + ' ' + location.href.slice(0, 60));
  window.addEventListener('error', function (e) { b('error', (e.message || '') + ' @' + String(e.filename || '').slice(-50) + ':' + e.lineno); });
  // сырой JSON.parse (до TizenTube): видно, приходит ли реклама через него
  var raw = JSON.parse;
  JSON.parse = function () { var r = raw.apply(this, arguments);
    try { if (r && (r.adPlacements || r.playerAds || r.adSlots)) b('ads-json', (r.videoDetails && r.videoDetails.videoId) || '?'); } catch (e) {}
    return r; };
  // ответы /player через fetch и XHR: есть ли там реклама
  var of = window.fetch;
  if (of) window.fetch = function (u) { var p = of.apply(this, arguments), s = String(u && u.url || u);
    if (s.indexOf('/youtubei/v1/player') >= 0) p.then(function (r) { r.clone().text().then(function (t) { b('player-fetch', 'ads=' + (t.indexOf('"adPlacements"') >= 0)); }); }, function () {});
    return p; };
  var oo = XMLHttpRequest.prototype.open;
  XMLHttpRequest.prototype.open = function (m, u) { var x = this, s = String(u);
    if (s.indexOf('/youtubei/v1/player') >= 0) x.addEventListener('load', function () { b('player-xhr', 'type=' + x.responseType + ' ads=' + (typeof x.responseText === 'string' && x.responseText.indexOf('"adPlacements"') >= 0)); });
    return oo.apply(this, arguments); };
  // раз в 2 с первые 3 минуты: идёт ли реклама в плеере (по классам и подписям)
  var last = '';
  var iv = setInterval(function () {
    var v = document.querySelector('video'), ad = document.querySelector('[class*="ad-showing"],[class*="AdBadge"],[class*="ad-badge"],[class*="adSlot"],[class*="AdSlot"],[class*="ad-overlay"]');
    var st = (v ? 'video t=' + v.currentTime.toFixed(0) : 'no video') + (ad ? ' AD:' + String(ad.className).slice(0, 60) : '');
    if (st.indexOf('AD:') >= 0 && st !== last) b('ad-ui', st);
    last = st;
    if (Date.now() - t0 > 180000) clearInterval(iv);
  }, 2000);
})();
