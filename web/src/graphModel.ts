import type { Summary } from "./types.ts";

/** Upper bound on nodes drawn at once; pages that would exceed it are refused whole. */
export const MAX_NODES = 300;
/** Owner token of the root node; the root survives every collapse. */
const ROOT_OWNER = "@root";

export type Link = { id: string; relation: string; target_id: string };
/** KG-44: a claim's role toward an entity; `object` means the claim refers to the entity. */
export type Role = "subject" | "object" | "both";
export type Shared = { entity: string; id: string; relation: string; role?: Role };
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
  claims: { id: string; relation: string; role?: Role }[];
  nodes: Summary[];
  more: boolean;
};
/** `direction: "in"` (KG-44): only what refers to the claim (incoming links, its subject entity). */
export type ClaimCursor = { kind: "claim"; linkOffset: number; offset: number; direction?: "in" };
/** `role: "object"` (KG-44): only the claims that name the entity as their target. */
export type EntityCursor = { kind: "entity"; offset: number; role?: "object" };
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
  /** Membership: the claim's role toward the entity. */
  role?: Role;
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
  data: { id: string; label: string; source?: string; target?: string };
  classes: string;
};
export type ReplayStep = { id: string; cursor: Cursor };

export const FIRST_CLAIM_PAGE: ClaimCursor = { kind: "claim", linkOffset: 0, offset: 0 };
export const FIRST_ENTITY_PAGE: EntityCursor = { kind: "entity", offset: 0 };
export const UP_CLAIM_PAGE: ClaimCursor = { kind: "claim", linkOffset: 0, offset: 0, direction: "in" };
export const UP_ENTITY_PAGE: EntityCursor = { kind: "entity", offset: 0, role: "object" };
const ROLE_LABEL: Record<Role, string> = { subject: "주체", object: "대상", both: "주체·대상" };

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

/** KG-44: a graph rooted at an entity (its first page lists the claims using it). */
export function createEntityModel(name: string): Model {
  const id = entityId(name);
  return {
    rootId: id,
    nodes: new Map([[id, { id, kind: "entity", label: clip(name, 28) }]]),
    edges: new Map(),
    owners: new Map([[id, new Set([ROOT_OWNER])]]),
    expansions: new Map(),
  };
}

/** The role a claim with this summary has toward the entity `name`. */
function roleIn(summary: Pick<Summary, "subject" | "target">, name: string): Role {
  const subject = summary.subject === name;
  const object = summary.target === name;
  return subject && object ? "both" : object ? "object" : "subject";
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

  member(claim: string, entity: string, role?: Role) {
    const id = `m:${claim}|${entity}`;
    const known = role ?? this.edges.get(id)?.role ?? this.base.edges.get(id)?.role;
    this.edges.set(id, { id, source: claim, target: entity, kind: "member", label: known ? ROLE_LABEL[known] : "", role: known });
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
    batch.member(id, e, page.center ? roleIn(page.center, s.entity) : undefined);
    batch.member(s.id, e, s.role);
  }
  // KG-44: a record's first page also draws its own subject and target, so an entity used by no
  // other record (a leaf) can still be tapped, centred and climbed from.
  if (!cursor.direction && cursor.offset === 0 && cursor.linkOffset === 0 && page.center) {
    for (const name of new Set([page.center.subject, page.center.target])) {
      const e = entityId(name);
      batch.entity(e, name);
      batch.member(id, e, roleIn(page.center, name));
    }
  }
  // Upward: the claim's subject is the concept one level above (the chain continues from there).
  if (cursor.direction === "in" && page.center) {
    const e = entityId(page.center.subject);
    batch.entity(e, page.center.subject);
    batch.member(id, e, roleIn(page.center, page.center.subject));
  }
  const next: ClaimCursor | null =
    page.center && (page.links_more || page.more)
      ? {
          kind: "claim",
          linkOffset: cursor.linkOffset + page.links.length,
          offset: cursor.offset + page.shared_entities.length,
          ...(cursor.direction ? { direction: cursor.direction } : {}),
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
  const name = id.slice(2);
  for (const c of page.claims) {
    batch.claim(c.id);
    const summary = page.nodes.find((n) => n.id === c.id);
    batch.member(c.id, id, c.role ?? (summary ? roleIn(summary, name) : undefined));
  }
  const next: EntityCursor | null = page.more
    ? { kind: "entity", offset: cursor.offset + page.claims.length, ...(cursor.role ? { role: cursor.role } : {}) }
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
      data: { id: n.id, label: n.label },
      classes: classes.filter(Boolean).join(" "),
    };
  });
  const edges: Element[] = [...model.edges.values()].map((e) => ({
    data: { id: e.id, source: e.source, target: e.target, label: e.label },
    classes: [e.kind, e.role].filter(Boolean).join(" "),
  }));
  return [...nodes, ...edges];
}

export type EdgeInfo =
  | { kind: "link"; source: string; relation: string; target: string }
  | { kind: "member"; claim: string; entity: string; role?: Role };

/** KG-44: what an edge connects, by record id (links are identified by source, relation, target). */
export function edgeInfo(model: Model, id: string): EdgeInfo | null {
  const e = model.edges.get(id);
  if (!e) return null;
  if (e.kind === "link") return { kind: "link", source: e.source, relation: e.relation ?? e.label, target: e.target };
  return { kind: "member", claim: e.source, entity: e.target.slice(2), role: e.role };
}

export function roleLabel(role: Role | undefined): string {
  return role ? ROLE_LABEL[role] : "";
}
