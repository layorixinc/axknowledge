import { test } from "node:test";
import assert from "node:assert/strict";
import { forceLayout, type ForceNode } from "./graphForce.ts";

function overlaps(nodes: ForceNode[], pos: Map<string, { x: number; y: number }>): number {
  let n = 0;
  for (let i = 0; i < nodes.length; i++)
    for (let j = i + 1; j < nodes.length; j++) {
      const a = nodes[i], b = nodes[j], p = pos.get(a.id)!, q = pos.get(b.id)!;
      if (Math.abs(p.x - q.x) < (a.w + b.w) / 2 && Math.abs(p.y - q.y) < (a.h + b.h) / 2) n++;
    }
  return n;
}

const label = (i: number) => ({ w: 90 + ((i * 37) % 70), h: 42 });

test("T1 a hub with 40 long-labelled neighbours has no overlaps", () => {
  const nodes: ForceNode[] = [{ id: "hub", w: 160, h: 55 }, ...Array.from({ length: 40 }, (_, i) => ({ id: `n${i}`, ...label(i) }))];
  const edges = nodes.slice(1).map((n) => ({ source: "hub", target: n.id }));
  assert.equal(overlaps(nodes, forceLayout(nodes, edges)), 0);
});

test("T2 fifty results grouped by shared entities have no overlaps", () => {
  const nodes: ForceNode[] = Array.from({ length: 50 }, (_, i) => ({ id: `r${i}`, ...label(i) }));
  const edges: { source: string; target: string }[] = [];
  for (let e = 0; e < 8; e++) {
    nodes.push({ id: `e${e}`, w: 110, h: 28 });
    for (let k = 0; k < 6; k++) edges.push({ source: `r${(e * 6 + k) % 50}`, target: `e${e}` });
  }
  assert.equal(overlaps(nodes, forceLayout(nodes, edges)), 0);
});

test("T3 the same input gives the same layout", () => {
  const nodes: ForceNode[] = Array.from({ length: 12 }, (_, i) => ({ id: `n${i}`, ...label(i) }));
  const edges = nodes.slice(1).map((n, i) => ({ source: `n${i}`, target: n.id }));
  assert.deepEqual([...forceLayout(nodes, edges)], [...forceLayout(nodes, edges)]);
});

test("T4 tidying starts from current positions and ends without overlaps", () => {
  // Everyone stacked on one point, as after many expansions in a corner.
  const nodes: ForceNode[] = Array.from({ length: 20 }, (_, i) => ({ id: `n${i}`, ...label(i), x: 5, y: 5 }));
  const edges = nodes.slice(1).map((n) => ({ source: "n0", target: n.id }));
  const pos = forceLayout(nodes, edges);
  assert.ok([...pos.values()].every((p) => Number.isFinite(p.x) && Number.isFinite(p.y)));
  assert.equal(overlaps(nodes, pos), 0);
});

test("an empty graph and a single node are fine", () => {
  assert.equal(forceLayout([], []).size, 0);
  assert.deepEqual([...forceLayout([{ id: "a", w: 10, h: 10 }], [])], [["a", { x: 0, y: 0 }]]);
});
