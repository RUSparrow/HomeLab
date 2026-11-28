// Слой сервисов графа — без DOM, чтобы его можно было проверить в node (tests/flows.test.mjs).
// Узлы-сервисы и маршруты данных между ними берутся из services.json.

export const CALL_RELATIONS = new Set(["calls", "indirect_call"]);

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
    links.push({ source: `svc:${r.from}`, target: `svc:${r.to}`, relation: "route", what: r.what || "" });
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
