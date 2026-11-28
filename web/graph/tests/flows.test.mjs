// node --test web/graph/tests/
import { test } from "node:test";
import assert from "node:assert/strict";
import { buildServiceLayer } from "../js/flows.js";

const spec = {
  services: [
    { id: "prom", label: "Prometheus", dir: "monitoring/prometheus", about: "метрики" },
    { id: "node", label: "node-exporter" },
  ],
  routes: [
    { from: "node", to: "prom", what: "метрики хоста" },
    { from: "node", to: "ghost", what: "никуда" },
  ],
};
const code = [
  { id: "small", source_file: "monitoring/prometheus/a.yml", _deg: 1 },
  { id: "big", source_file: "monitoring/prometheus/b.yml", _deg: 9 },
  { id: "other", source_file: "web/x.js", _deg: 50 },
];

test("buildServiceLayer: узлы и маршрут", () => {
  const s = buildServiceLayer(spec, code);
  assert.deepEqual(s.nodes.map((n) => n.id), ["svc:prom", "svc:node"]);
  assert.ok(s.nodes.every((n) => n.service));
  const routes = s.links.filter((l) => l.relation === "route");
  assert.equal(routes.length, 1);
  assert.deepEqual([routes[0].source, routes[0].target, routes[0].what], ["svc:node", "svc:prom", "метрики хоста"]);
});

test("buildServiceLayer: неизвестный сервис — предупреждение", () => {
  const s = buildServiceLayer(spec, code);
  assert.equal(s.warnings.length, 1);
  assert.match(s.warnings[0], /ghost/);
});

test("buildServiceLayer: якорь — самый связанный узел папки, без dir — нет", () => {
  const anchors = buildServiceLayer(spec, code).links.filter((l) => l.relation === "anchor");
  assert.deepEqual(anchors.map((l) => [l.source, l.target]), [["svc:prom", "big"]]);
});
