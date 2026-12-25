import { test } from "node:test";
import assert from "node:assert/strict";
import type { Summary } from "./types.ts";
import {
  MAX_NODES,
  applyClaimPage,
  applyEntityPage,
  collapse,
  createModel,
  entityId,
  replayPlan,
  toElements,
  type EntityPage,
  type Model,
  type NeighborsPage,
  type PageResult,
} from "./graphModel.ts";

const s = (id: string, subject = id, target = "t"): Summary => ({
  id,
  revision: 1,
  subject,
  relation: "r",
  target,
});
const claimPage = (
  center: Summary | null,
  links: [string, string][] = [],
  shared: [string, string][] = [],
  more = { links: false, shared: false },
): NeighborsPage => {
  const ids = new Set([...links.flat(), ...shared.map(([, id]) => id)]);
  if (center) ids.delete(center.id);
  return {
    center,
    links: links.map(([from, to]) => ({ id: from, relation: "근거", target_id: to })),
    links_more: more.links,
    shared_entities: shared.map(([entity, id]) => ({ entity, id, relation: "r" })),
    nodes: [...ids].map((id) => s(id)),
    more: more.shared,
  };
};
const first = { kind: "claim", linkOffset: 0, offset: 0 } as const;
function ok(r: PageResult): Model {
  if ("refused" in r) throw new Error("page refused");
  return r.model;
}
const ids = (m: Model) => [...m.nodes.keys()].sort();

test("U1 expanding a child accumulates and keeps the root", () => {
  let m = createModel(s("R"));
  m = ok(applyClaimPage(m, "R", claimPage(s("R"), [["R", "A"], ["R", "B"]]), first));
  m = ok(applyClaimPage(m, "A", claimPage(s("A"), [["R", "A"], ["A", "C"]]), first));
  assert.deepEqual(ids(m), ["A", "B", "C", "R"]);
  assert.equal(m.rootId, "R");
  const again = ok(applyClaimPage(m, "A", claimPage(s("A"), [["R", "A"], ["A", "C"]]), first));
  assert.equal(again.nodes.size, m.nodes.size);
  assert.equal(again.edges.size, m.edges.size);
});

test("U2 collapsing one path keeps nodes reachable through another", () => {
  let m = createModel(s("R"));
  m = ok(applyClaimPage(m, "R", claimPage(s("R"), [["R", "A"], ["R", "B"]]), first));
  m = ok(applyClaimPage(m, "A", claimPage(s("A"), [["A", "X"], ["A", "Y"]]), first));
  m = ok(applyClaimPage(m, "B", claimPage(s("B"), [["B", "X"]]), first));
  m = collapse(m, "A");
  assert.deepEqual(ids(m), ["A", "B", "R", "X"]);
  assert.ok(!m.expansions.has("A"));
  assert.ok(![...m.edges.keys()].some((e) => e.includes("|Y")));
});

test("U3 collapsing cascades to sub-expansions and cycles, never the root", () => {
  let m = createModel(s("R"));
  m = ok(applyClaimPage(m, "R", claimPage(s("R"), [["R", "X"]]), first));
  m = ok(applyClaimPage(m, "X", claimPage(s("X"), [["X", "N"]]), first));
  m = ok(applyClaimPage(m, "N", claimPage(s("N"), [["N", "Y"]]), first));
  m = ok(applyClaimPage(m, "Y", claimPage(s("Y"), [["Y", "N"]]), first));
  m = collapse(m, "X");
  assert.deepEqual(ids(m), ["R", "X"]);
  assert.deepEqual([...m.expansions.keys()], ["R"]);
  for (const e of m.edges.values()) assert.ok(m.nodes.has(e.source) && m.nodes.has(e.target));
  const root = collapse(m, "R");
  assert.ok(root.nodes.has("R"));
});

test("U4 a page that would exceed the node cap is refused without changes", () => {
  let m = createModel(s("R"));
  const many = Array.from({ length: MAX_NODES }, (_, i) => ["R", `n${i}`] as [string, string]);
  const r = applyClaimPage(m, "R", claimPage(s("R"), many), first);
  assert.ok("refused" in r);
  assert.equal(m.nodes.size, 1);
  m = ok(applyClaimPage(m, "R", claimPage(s("R"), many.slice(1)), first));
  assert.equal(m.nodes.size, MAX_NODES);
});

test("U5 a deleted centre is marked and stops further pages", () => {
  let m = createModel(s("R"));
  m = ok(applyClaimPage(m, "R", claimPage(s("R"), [["R", "A"]]), first));
  m = ok(applyClaimPage(m, "A", claimPage(null), first));
  assert.equal(m.nodes.get("A")?.deleted, true);
  assert.equal(m.expansions.get("A")?.next, null);
  const a = toElements(m, null).find((e) => e.data.id === "A");
  assert.match(a?.classes ?? "", /\bdeleted\b/);
});

test("U6 entity membership edges are shared across directions", () => {
  let m = createModel(s("R", "R", "검"));
  m = ok(applyClaimPage(m, "R", claimPage(s("R", "R", "검"), [], [["검", "A"]]), first));
  const e = entityId("검");
  const page: EntityPage = { claims: [{ id: "R", relation: "r" }, { id: "A", relation: "r" }, { id: "B", relation: "r" }], nodes: [s("R"), s("A"), s("B")], more: true };
  m = ok(applyEntityPage(m, e, page, { kind: "entity", offset: 0 }));
  const members = [...m.edges.values()].filter((x) => x.kind === "member").map((x) => x.id).sort();
  assert.deepEqual(members, [`m:A|${e}`, `m:B|${e}`, `m:R|${e}`]);
  assert.deepEqual(m.expansions.get(e)?.next, { kind: "entity", offset: 3 });
  const el = toElements(m, "A");
  assert.match(el.find((x) => x.data.id === e)?.classes ?? "", /\bentity\b.*\bexpanded\b.*\bmore\b/);
  assert.match(el.find((x) => x.data.id === "A")?.classes ?? "", /\bselected\b/);
  assert.match(el.find((x) => x.data.id === "R")?.classes ?? "", /\broot\b/);
});

test("U7 replay plan lists every loaded page in expansion order", () => {
  let m = createModel(s("R"));
  const page1 = claimPage(s("R"), [["R", "A"]], [], { links: true, shared: false });
  m = ok(applyClaimPage(m, "R", page1, first));
  const next = m.expansions.get("R")?.next;
  assert.deepEqual(next, { kind: "claim", linkOffset: 1, offset: 0 });
  if (next?.kind !== "claim") throw new Error("expected a claim cursor");
  m = ok(applyClaimPage(m, "R", claimPage(s("R"), [["R", "B"]]), next));
  m = ok(applyClaimPage(m, "A", claimPage(s("A")), first));
  assert.deepEqual(replayPlan(m), [
    { id: "R", cursor: first },
    { id: "R", cursor: next },
    { id: "A", cursor: first },
  ]);
  assert.equal(m.expansions.get("R")?.next, null);
});
