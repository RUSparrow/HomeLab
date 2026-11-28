// node --test web/graph/tests/
import { test } from "node:test";
import assert from "node:assert/strict";
import { entryPoints, callIndex, nextHops, buildServiceLayer, nextDelay } from "../js/flows.js";

const L = (source, target, relation = "calls") => ({ source, target, relation });

test("entryPoints: вызывает, но сам не вызывается", () => {
  assert.deepEqual(entryPoints([L("a", "b"), L("b", "c"), L("x", "a", "imports")]), ["a"]);
});

test("entryPoints: в цикле точки входа нет", () => {
  assert.deepEqual(entryPoints([L("a", "b"), L("b", "a")]), []);
});

test("entryPoints: концы-объекты (как после раскладки)", () => {
  assert.deepEqual(entryPoints([{ source: { id: "a" }, target: { id: "b" }, relation: "calls" }]), ["a"]);
});

test("nextHops: не больше двух", () => {
  const idx = callIndex([L("a", "b"), L("a", "c"), L("a", "d")]);
  assert.ok(nextHops("a", idx, new Set()).length <= 2);
});

test("nextHops: посещённые пропускаются", () => {
  const idx = callIndex([L("a", "b"), L("a", "c")]);
  const hops = nextHops("a", idx, new Set(["b"]));
  assert.deepEqual(hops.map((l) => l.target), ["c"]);
});

test("nextHops: нет исходящих", () => {
  assert.deepEqual(nextHops("z", callIndex([L("a", "b")]), new Set()), []);
});

const spec = {
  services: [
    { id: "prom", label: "Prometheus", dir: "monitoring/prometheus", about: "метрики" },
    { id: "node", label: "node-exporter" },
  ],
  routes: [
    { from: "node", to: "prom", what: "метрики хоста", every: 15, wave: "scrape" },
    { from: "node", to: "ghost", what: "никуда", every: 5 },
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
  assert.deepEqual([routes[0].source, routes[0].target, routes[0].wave], ["svc:node", "svc:prom", "scrape"]);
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

test("nextDelay", () => {
  assert.equal(nextDelay(15), 15000);
  assert.equal(nextDelay([3, 10], () => 0.5), 6500);
});
