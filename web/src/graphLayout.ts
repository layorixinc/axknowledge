export type Point = { x: number; y: number };
export type Size = { w: number; h: number };
export type Box = { x1: number; y1: number; x2: number; y2: number };

const FIRST_RING = 170;
const RING_STEP = 60;
const SLOT_ARC = 70;
const MAX_RINGS = 60;

function clear(p: Point, s: Size, gap: number, boxes: Box[]): boolean {
  const x1 = p.x - s.w / 2 - gap,
    x2 = p.x + s.w / 2 + gap,
    y1 = p.y - s.h / 2 - gap,
    y2 = p.y + s.h / 2 + gap;
  return boxes.every((b) => x2 <= b.x1 || x1 >= b.x2 || y2 <= b.y1 || y1 >= b.y2);
}

/**
 * Positions for new nodes around `center` that overlap neither `occupied` nor each other.
 * Rings widen outward; on each ring slots are tried nearest first to the direction pointing
 * away from `away` (usually the centroid of what is already drawn), so expansions grow outward.
 */
export function placeAround(
  center: Point,
  away: Point | null,
  sizes: Size[],
  occupied: Box[],
  gap = 16,
): Point[] {
  const boxes = [...occupied];
  const prefer =
    away && (away.x !== center.x || away.y !== center.y)
      ? Math.atan2(center.y - away.y, center.x - away.x)
      : -Math.PI / 2;
  return sizes.map((size) => {
    let p: Point = { x: center.x, y: center.y + FIRST_RING + MAX_RINGS * RING_STEP };
    search: for (let ring = 0; ring < MAX_RINGS; ring++) {
      const r = FIRST_RING + ring * RING_STEP;
      const slots = Math.max(8, Math.floor((2 * Math.PI * r) / SLOT_ARC));
      for (let k = 0; k < slots; k++) {
        const step = Math.ceil(k / 2) * (k % 2 ? 1 : -1);
        const a = prefer + (2 * Math.PI * step) / slots;
        const candidate = { x: center.x + r * Math.cos(a), y: center.y + r * Math.sin(a) };
        if (clear(candidate, size, gap, boxes)) {
          p = candidate;
          break search;
        }
      }
    }
    boxes.push({ x1: p.x - size.w / 2, y1: p.y - size.h / 2, x2: p.x + size.w / 2, y2: p.y + size.h / 2 });
    return p;
  });
}
