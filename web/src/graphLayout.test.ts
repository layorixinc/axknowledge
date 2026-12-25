import { test } from "node:test";
import assert from "node:assert/strict";
import { placeAround, type Box } from "./graphLayout.ts";

const box = (x: number, y: number, w: number, h: number): Box => ({
  x1: x - w / 2,
  y1: y - h / 2,
  x2: x + w / 2,
  y2: y + h / 2,
});
const overlaps = (a: Box, b: Box) => a.x1 < b.x2 && b.x1 < a.x2 && a.y1 < b.y2 && b.y1 < a.y2;

test("L-U1 new nodes never overlap drawn nodes or each other", () => {
  // Parent at the origin surrounded by a full ring of existing neighbours.
  const occupied = [box(0, 0, 150, 40)];
  for (let i = 0; i < 20; i++) {
    const a = (2 * Math.PI * i) / 20;
    occupied.push(box(220 * Math.cos(a), 220 * Math.sin(a), 150, 40));
  }
  const sizes = Array.from({ length: 30 }, () => ({ w: 150, h: 40 }));
  const placed = placeAround({ x: 0, y: 0 }, null, sizes, occupied);
  assert.equal(placed.length, 30);
  const boxes = placed.map((p, i) => box(p.x, p.y, sizes[i].w, sizes[i].h));
  for (const [i, b] of boxes.entries()) {
    for (const o of occupied) assert.ok(!overlaps(b, o), `node ${i} overlaps a drawn node`);
    for (const c of boxes.slice(i + 1)) assert.ok(!overlaps(b, c), `node ${i} overlaps a new node`);
  }
});

test("L-U2 placement grows away from the rest of the graph", () => {
  const occupied = [box(0, 0, 150, 40), box(-300, 0, 150, 40)];
  const [p] = placeAround({ x: 0, y: 0 }, { x: -300, y: 0 }, [{ w: 150, h: 40 }], occupied);
  assert.ok(p.x > 0, `expected the new node right of the parent, got ${p.x}`);
});

test("L-U3 placement is deterministic", () => {
  const occupied = [box(10, 20, 150, 40)];
  const sizes = [{ w: 120, h: 30 }, { w: 80, h: 30 }];
  assert.deepEqual(
    placeAround({ x: 10, y: 20 }, { x: 0, y: 0 }, sizes, occupied),
    placeAround({ x: 10, y: 20 }, { x: 0, y: 0 }, sizes, occupied),
  );
});
