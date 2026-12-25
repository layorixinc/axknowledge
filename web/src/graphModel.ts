import type { Summary } from "./types.ts";

/** Upper bound on nodes drawn at once; pages that would exceed it are refused whole. */
export const MAX_NODES = 300;
/** Owner token of the root node; the root survives every collapse. */
const ROOT_OWNER = "@root";

export type Link = { id: string; relation: string; target_id: string };
export type Shared = { entity: string; id: string; relation: string };
/** Studio `neighbors` response. */
export type NeighborsPage = {
  center: Summary | null;
  links: Link[];
  links_more: boolean;
  shared_entities: Shared[];
  nodes: Summary[];
  more: boolean;
};
/** Studio `entity` response. */
export type EntityPage = {
  claims: { id: string; relation: string }[];
  nodes: Summary[];
  more: boolean;
};
export type ClaimCursor = { kind: "claim"; linkOffset: number; offset: number };
export type EntityCursor = { kind: "entity"; offset: number };
export type Cursor = ClaimCursor | EntityCursor;
/** Pages already loaded for one expanded node, and where the next one starts (null: none left). */
export type Expansion = { pages: Cursor[]; next: Cursor | null };

export type GNode = {
  id: string;
  kind: "claim" | "entity";
  label: string;
  summary?: Summary;
  unknown?: boolean;
  deleted?: boolean;
};
export type GEdge = {
  id: string;
  source: string;
  target: string;
  kind: "link" | "member";
  label: string;
  /** Full relation of an explicit link (the label may be clipped). */
  relation?: string;
};
/**
 * Accumulated exploration graph. Every node and edge records which expansions contributed it,
 * so collapsing one expansion removes exactly what is no longer reachable from the root.
 */
export type Model = {
  rootId: string;
  nodes: Map<string, GNode>;
  edges: Map<string, GEdge>;
  owners: Map<string, Set<string>>;
  expansions: Map<string, Expansion>;
};
export type PageResult = { model: Model; added: string[] } | { refused: true; needed: number };
/** Plain Cytoscape element definition. */
export type Element = {
  data: { id: string; label: string; source?: string; target?: string; level?: number };
  classes: string;
};
export type ReplayStep = { id: string; cursor: Cursor };

export const FIRST_CLAIM_PAGE: ClaimCursor = { kind: "claim", linkOffset: 0, offset: 0 };
export const FIRST_ENTITY_PAGE: EntityCursor = { kind: "entity", offset: 0 };

export function entityId(name: string): string {
  return `e:${name}`;
}

export function isEntity(id: string): boolean {
  return id.startsWith("e:");
}

export function clip(text: string, max: number): string {
  const t = text.trim();
  return t.length > max ? `${t.slice(0, max - 1)}…` : t;
}

export function shortId(id: string): string {
  return id.length > 10 ? `${id.slice(0, 8)}…` : id;
}

export function summaryLabel(s: Pick<Summary, "subject" | "relation" | "target">): string {
  return `${clip(s.subject, 22)}\n${clip(s.relation, 18)} → ${clip(s.target, 22)}`;
}

function claimNode(id: string, summary?: Summary): GNode {
  return summary
    ? { id, kind: "claim", label: summaryLabel(summary), summary }
    : { id, kind: "claim", label: `(미확인)\n${shortId(id)}`, unknown: true };
}

function clone(m: Model): Model {
  return {
    rootId: m.rootId,
    nodes: new Map(m.nodes),
    edges: new Map(m.edges),
    owners: new Map([...m.owners].map(([k, v]) => [k, new Set(v)])),
    expansions: new Map(m.expansions),
  };
}

export function createModel(root: Summary): Model {
  return {
    rootId: root.id,
    nodes: new Map([[root.id, claimNode(root.id, root)]]),
    edges: new Map(),
    owners: new Map([[root.id, new Set([ROOT_OWNER])]]),
    expansions: new Map(),
  };
}

/** Collects one page's nodes and edges, then commits them under `owner` unless the cap is hit. */
class Batch {
  nodes = new Map<string, GNode>();
  edges = new Map<string, GEdge>();
  readonly base: Model;
  readonly summaries: Map<string, Summary>;
  constructor(base: Model, summaries: Map<string, Summary>) {
    this.base = base;
    this.summaries = summaries;
  }

  claim(id: string) {
    if (!this.nodes.has(id)) this.nodes.set(id, this.base.nodes.get(id) ?? claimNode(id, this.summaries.get(id)));
  }

  entity(id: string, name: string) {
    if (!this.nodes.has(id))
      this.nodes.set(id, this.base.nodes.get(id) ?? { id, kind: "entity", label: clip(name, 28) });
  }

  member(claim: string, entity: string) {
    const id = `m:${claim}|${entity}`;
    this.edges.set(id, { id, source: claim, target: entity, kind: "member", label: "" });
  }

  commit(owner: string, center: string, next: Cursor | null, cursor: Cursor): PageResult {
    const added = [...this.nodes.keys()].filter((id) => !this.base.nodes.has(id));
    if (this.base.nodes.size + added.length > MAX_NODES)
      return { refused: true, needed: this.base.nodes.size + added.length };
    const m = clone(this.base);
    const own = (id: string) => {
      const set = m.owners.get(id) ?? new Set<string>();
      set.add(owner);
      m.owners.set(id, set);
    };
    for (const [id, node] of this.nodes) {
      m.nodes.set(id, node);
      if (id !== center) own(id);
    }
    for (const [id, edge] of this.edges) {
      m.edges.set(id, edge);
      own(id);
    }
    // Refresh labels of every node the page describes, wherever it was first drawn.
    for (const [id, summary] of this.summaries)
      if (m.nodes.has(id) && id !== center) m.nodes.set(id, claimNode(id, summary));
    const previous = m.expansions.get(owner)?.pages ?? [];
    m.expansions.set(owner, { pages: [...previous, cursor], next });
    return { model: m, added };
  }
}

export function applyClaimPage(
  model: Model,
  id: string,
  page: NeighborsPage,
  cursor: ClaimCursor,
): PageResult {
  const batch = new Batch(model, new Map(page.nodes.map((n) => [n.id, n])));
  const center = model.nodes.get(id) ?? claimNode(id);
  batch.nodes.set(
    id,
    page.center
      ? claimNode(id, page.center)
      : { ...center, deleted: true, label: center.summary ? `(삭제됨)\n${summaryLabel(center.summary)}` : center.label },
  );
  for (const l of page.links) {
    batch.claim(l.id);
    batch.claim(l.target_id);
    const edge = `l:${l.id}|${l.relation}|${l.target_id}`;
    batch.edges.set(edge, {
      id: edge,
      source: l.id,
      target: l.target_id,
      kind: "link",
      label: clip(l.relation, 24),
      relation: l.relation,
    });
  }
  for (const s of page.shared_entities) {
    const e = entityId(s.entity);
    batch.entity(e, s.entity);
    batch.claim(s.id);
    batch.member(id, e);
    batch.member(s.id, e);
  }
  const next: ClaimCursor | null =
    page.center && (page.links_more || page.more)
      ? {
          kind: "claim",
          linkOffset: cursor.linkOffset + page.links.length,
          offset: cursor.offset + page.shared_entities.length,
        }
      : null;
  return batch.commit(id, id, next, cursor);
}

export function applyEntityPage(
  model: Model,
  id: string,
  page: EntityPage,
  cursor: EntityCursor,
): PageResult {
  const batch = new Batch(model, new Map(page.nodes.map((n) => [n.id, n])));
  batch.entity(id, id.slice(2));
  for (const c of page.claims) {
    batch.claim(c.id);
    batch.member(c.id, id);
  }
  const next: EntityCursor | null = page.more
    ? { kind: "entity", offset: cursor.offset + page.claims.length }
    : null;
  return batch.commit(id, id, next, cursor);
}

/** Drops everything not reachable from the root through expansion ownership (cycles included). */
function prune(m: Model): Model {
  const alive = new Set([m.rootId]);
  const owned = new Map<string, string[]>();
  for (const [element, set] of m.owners)
    for (const owner of set) owned.set(owner, [...(owned.get(owner) ?? []), element]);
  const queue = [ROOT_OWNER, m.rootId];
  while (queue.length) {
    const owner = queue.pop()!;
    if (owner !== ROOT_OWNER && !m.expansions.has(owner)) continue;
    for (const element of owned.get(owner) ?? [])
      if (m.nodes.has(element) && !alive.has(element)) {
        alive.add(element);
        queue.push(element);
      }
  }
  for (const id of [...m.nodes.keys()])
    if (!alive.has(id)) {
      m.nodes.delete(id);
      m.owners.delete(id);
      m.expansions.delete(id);
    }
  for (const [id, set] of m.owners) {
    if (m.nodes.has(id)) continue;
    for (const owner of [...set]) if (owner !== ROOT_OWNER && !m.nodes.has(owner)) set.delete(owner);
  }
  for (const [id, edge] of [...m.edges]) {
    const set = m.owners.get(id);
    if (!set?.size || !m.nodes.has(edge.source) || !m.nodes.has(edge.target)) {
      m.edges.delete(id);
      m.owners.delete(id);
    }
  }
  return m;
}

/** Removes what `id` added (and anything only reachable through it). The root node always stays. */
export function collapse(model: Model, id: string): Model {
  if (!model.expansions.has(id)) return model;
  const m = clone(model);
  m.expansions.delete(id);
  for (const set of m.owners.values()) set.delete(id);
  return prune(m);
}

/** Every loaded page, in expansion order, to rebuild the same view after a change notification. */
export function replayPlan(model: Model): ReplayStep[] {
  return [...model.expansions].flatMap(([id, e]) => e.pages.map((cursor) => ({ id, cursor })));
}

export function toElements(model: Model, selectedId: string | null): Element[] {
  const nodes: Element[] = [...model.nodes.values()].map((n) => {
    const expansion = model.expansions.get(n.id);
    const classes = [
      n.kind,
      n.id === model.rootId && "root",
      expansion && "expanded",
      expansion?.next && "more",
      n.id === selectedId && "selected",
      n.unknown && "unknown",
      n.deleted && "deleted",
    ];
    return {
      data: { id: n.id, label: n.label, level: n.id === model.rootId ? 3 : n.kind === "entity" ? 2 : 1 },
      classes: classes.filter(Boolean).join(" "),
    };
  });
  const edges: Element[] = [...model.edges.values()].map((e) => ({
    data: { id: e.id, source: e.source, target: e.target, label: e.label },
    classes: e.kind,
  }));
  return [...nodes, ...edges];
}
