// Логика потоков графа — без DOM, чтобы её можно было проверить в node (tests/flows.test.mjs).
// Два слоя: цепочки вызовов в коде и маршруты данных между сервисами (data/services.json).

export const CALL_RELATIONS = new Set(["calls", "indirect_call"]);

const idOf = (end) => (typeof end === "object" && end !== null ? end.id : end);

// Точки входа: функции, которые вызывают другие, но сами никем не вызываются
export function entryPoints(links) {
  const out = new Set();
  const called = new Set();
  for (const l of links) {
    if (!CALL_RELATIONS.has(l.relation)) continue;
    out.add(idOf(l.source));
    called.add(idOf(l.target));
  }
  return [...out].filter((id) => !called.has(id));
}

// Исходящие вызовы по id вызывающего
export function callIndex(links) {
  const idx = new Map();
  for (const l of links) {
    if (!CALL_RELATIONS.has(l.relation)) continue;
    const s = idOf(l.source);
    if (!idx.has(s)) idx.set(s, []);
    idx.get(s).push(l);
  }
  return idx;
}

// Куда пакет пойдёт дальше: до двух случайных вызовов, не возвращаясь в уже пройденное
export function nextHops(nodeId, index, visited, rnd = Math.random) {
  const options = (index.get(nodeId) || []).filter((l) => !visited.has(idOf(l.target)));
  for (let i = options.length - 1; i > 0; i--) {
    const j = Math.floor(rnd() * (i + 1));
    [options[i], options[j]] = [options[j], options[i]];
  }
  return options.slice(0, 2);
}

// Узлы-сервисы и маршруты между ними. Якорь держит сервис в облаке его папки.
export function buildServiceLayer(spec, codeNodes) {
  const warnings = [];
  const ids = new Set(spec.services.map((s) => s.id));
  const nodes = spec.services.map((s) => ({
    id: `svc:${s.id}`, label: s.label, service: true, about: s.about || "", source_file: s.dir || "",
  }));
  const links = [];
  for (const r of spec.routes) {
    const miss = [r.from, r.to].filter((id) => !ids.has(id));
    if (miss.length) { warnings.push(`маршрут ${r.from} → ${r.to}: нет сервиса ${miss.join(", ")}`); continue; }
    links.push({ source: `svc:${r.from}`, target: `svc:${r.to}`, relation: "route", what: r.what || "", every: r.every, wave: r.wave });
  }
  for (const s of spec.services) {
    if (!s.dir) continue;
    let best = null;
    for (const n of codeNodes) {
      if ((n.source_file || "").startsWith(s.dir + "/") && (!best || (n._deg || 0) > (best._deg || 0))) best = n;
    }
    if (best) links.push({ source: `svc:${s.id}`, target: best.id, relation: "anchor" });
  }
  return { nodes, links, warnings };
}

// Пауза до следующего пакета: число — ровно столько секунд, [min, max] — случайно
export function nextDelay(every, rnd = Math.random) {
  if (Array.isArray(every)) return Math.round((every[0] + (every[1] - every[0]) * rnd()) * 1000);
  return every * 1000;
}
