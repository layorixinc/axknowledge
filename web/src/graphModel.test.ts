import { test } from "node:test";
import assert from "node:assert/strict";
import type { Summary } from "./types.ts";
import {
  MAX_NODES,
  applyClaimPage,
  applyEntityPage,
  collapse,
  createEntityModel,
  createModel,
  edgeInfo,
  entityId,
  isEntity,
  UP_CLAIM_PAGE,
  UP_ENTITY_PAGE,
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
// Record nodes only: since KG-44 every record's first page also draws its own subject and target.
const ids = (m: Model) => [...m.nodes.keys()].filter((id) => !isEntity(id)).sort();
const all = (m: Model) => [...m.nodes.keys()].sort();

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
  // R, its two entities (R, t) and 297 linked records fill the cap exactly.
  m = ok(applyClaimPage(m, "R", claimPage(s("R"), many.slice(3)), first));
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
  const members = [...m.edges.values()].filter((x) => x.kind === "member" && x.target === e).map((x) => x.id).sort();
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

// KG-44: entity roots, membership roles and expanding toward what refers to a node.
const role = (m: Model, claim: string, entity: string) => m.edges.get(`m:${claim}|${entityId(entity)}`)?.role;

test("KG-44 U0 a record's first page draws its own subject and target, even unshared", () => {
  let m = createModel(s("L", "고대 상자", "전설 보상"));
  m = ok(applyClaimPage(m, "L", claimPage(s("L", "고대 상자", "전설 보상")), first));
  assert.deepEqual(all(m), ["L", entityId("고대 상자"), entityId("전설 보상")]);
  assert.equal(role(m, "L", "전설 보상"), "object");
  assert.equal(role(m, "L", "고대 상자"), "subject");
  // Later pages and upward pages do not add them again (nothing changes).
  const next = ok(applyClaimPage(m, "L", claimPage(s("L", "고대 상자", "전설 보상")), { ...first, offset: 20 }));
  assert.equal(next.nodes.size, 3);
});

test("KG-44 U1 an entity can be the root; its page labels each claim's role", () => {
  const e = entityId("전설 보상");
  let m = createEntityModel("전설 보상");
  assert.equal(m.rootId, e);
  assert.deepEqual(all(m), [e]);
  const page: EntityPage = {
    claims: [{ id: "S5", relation: "포함", role: "object" }, { id: "X", relation: "r", role: "subject" }],
    nodes: [s("S5", "고대 상자", "전설 보상"), s("X", "전설 보상", "t")],
    more: false,
  };
  m = ok(applyEntityPage(m, e, page, { kind: "entity", offset: 0 }));
  assert.equal(role(m, "S5", "전설 보상"), "object");
  assert.equal(role(m, "X", "전설 보상"), "subject");
  const edge = toElements(m, null).find((x) => x.data.id === `m:S5|${e}`);
  assert.match(edge?.classes ?? "", /\bmember\b.*\bobject\b/);
  assert.equal(edge?.data.label, "대상");
  assert.match(toElements(m, null).find((x) => x.data.id === e)?.classes ?? "", /\bentity\b.*\broot\b/);
  // An entity root survives collapse like a claim root.
  assert.ok(collapse(m, e).nodes.has(e));
});

test("KG-44 U2 claim pages give the centre's and the other claim's role", () => {
  let m = createModel(s("C", "버려진 사원", "봉인된 방"));
  const page = claimPage(s("C", "버려진 사원", "봉인된 방"), [], [["버려진 사원", "P"], ["봉인된 방", "N"]]);
  page.shared_entities[0].role = "object";
  page.shared_entities[1].role = "subject";
  m = ok(applyClaimPage(m, "C", page, first));
  assert.equal(role(m, "C", "버려진 사원"), "subject");
  assert.equal(role(m, "C", "봉인된 방"), "object");
  assert.equal(role(m, "P", "버려진 사원"), "object");
  assert.equal(role(m, "N", "봉인된 방"), "subject");
  const self = createModel(s("Z", "같음", "같음"));
  const both = ok(applyClaimPage(self, "Z", claimPage(s("Z", "같음", "같음"), [], [["같음", "W"]]), first));
  assert.equal(role(both, "Z", "같음"), "both");
});

test("KG-44 U3 expanding upward adds incoming links and the centre's subject entity", () => {
  let m = createModel(s("S4", "봉인된 방", "고대 상자"));
  const up = claimPage(s("S4", "봉인된 방", "고대 상자"), [["S3", "S4"]], [], { links: true, shared: false });
  m = ok(applyClaimPage(m, "S4", up, UP_CLAIM_PAGE));
  assert.deepEqual(all(m), ["S3", "S4", entityId("봉인된 방")]);
  assert.equal(role(m, "S4", "봉인된 방"), "subject");
  assert.ok(!m.nodes.has(entityId("고대 상자")), "the target is below, not above");
  assert.deepEqual(m.expansions.get("S4")?.next, { kind: "claim", linkOffset: 1, offset: 0, direction: "in" });
  assert.deepEqual(UP_ENTITY_PAGE, { kind: "entity", offset: 0, role: "object" });
  const e = entityId("봉인된 방");
  const refer: EntityPage = { claims: [{ id: "S3", relation: "포함", role: "object" }], nodes: [s("S3", "버려진 사원", "봉인된 방")], more: true };
  m = ok(applyEntityPage(m, e, refer, UP_ENTITY_PAGE));
  assert.deepEqual(m.expansions.get(e)?.next, { kind: "entity", offset: 1, role: "object" });
});

test("KG-44 U4 replay keeps each page's direction; edge info names both ends", () => {
  let m = createModel(s("S4", "봉인된 방", "고대 상자"));
  m = ok(applyClaimPage(m, "S4", claimPage(s("S4", "봉인된 방", "고대 상자"), [["S3", "S4"]]), UP_CLAIM_PAGE));
  const e = entityId("봉인된 방");
  m = ok(applyEntityPage(m, e, { claims: [], nodes: [], more: false }, UP_ENTITY_PAGE));
  assert.deepEqual(replayPlan(m), [{ id: "S4", cursor: UP_CLAIM_PAGE }, { id: e, cursor: UP_ENTITY_PAGE }]);
  assert.deepEqual(edgeInfo(m, "l:S3|근거|S4"), { kind: "link", source: "S3", relation: "근거", target: "S4" });
  assert.deepEqual(edgeInfo(m, `m:S4|${e}`), { kind: "member", claim: "S4", entity: "봉인된 방", role: "subject" });
  assert.equal(edgeInfo(m, "nope"), null);
});
