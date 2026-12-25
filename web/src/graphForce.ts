import { forceCollide, forceLink, forceManyBody, forceSimulation, forceX, forceY } from "d3-force";
import type { SimulationNodeDatum } from "d3-force";
import type { Point } from "./graphLayout";

/** A node box (width/height in model units) and an optional starting position. */
export type ForceNode = { id: string; w: number; h: number; x?: number; y?: number };
export type ForceEdge = { source: string; target: string };

// KG-43: tuned on real graph shapes (search overviews, a hub's neighbourhood): no overlaps,
// at most one edge crossing, about five times denser than the concentric layout.
const CHARGE = -60;
const LINK = 70;
const PULL = 0.15;
const GAP = 6;
const TICKS = 400;

type Sim = SimulationNodeDatum & { id: string; r: number };

/**
 * Force-directed positions (d3-force) with collision radii from each node's box, so boxes do not
 * overlap. Deterministic: no Math.random; nodes without a position start on d3's fixed spiral.
 */
export function forceLayout(nodes: ForceNode[], edges: ForceEdge[]): Map<string, Point> {
  if (nodes.length <= 1)
    return new Map(nodes.map((n) => [n.id, { x: n.x ?? 0, y: n.y ?? 0 }]));
  const sim: Sim[] = nodes.map((n) => ({
    id: n.id,
    r: Math.hypot(n.w, n.h) / 2 + GAP,
    ...(n.x !== undefined && n.y !== undefined ? { x: n.x, y: n.y } : {}),
  }));
  const ids = new Set(nodes.map((n) => n.id));
  const links = edges
    .filter((e) => ids.has(e.source) && ids.has(e.target) && e.source !== e.target)
    .map((e) => ({ ...e }));
  const simulation = forceSimulation(sim)
    .force("link", forceLink<Sim, { source: string; target: string }>(links).id((d) => d.id).distance(LINK))
    .force("charge", forceManyBody().strength(CHARGE))
    .force("collide", forceCollide<Sim>().radius((d) => d.r).iterations(3))
    .force("x", forceX(0).strength(PULL))
    .force("y", forceY(0).strength(PULL))
    .stop();
  simulation.tick(TICKS);
  return new Map(sim.map((d) => [d.id, { x: d.x ?? 0, y: d.y ?? 0 }]));
}
