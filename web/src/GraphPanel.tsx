import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import cytoscape, { type Core } from "cytoscape";
import type { Api, Row, Summary } from "./types";
import GraphLegend from "./GraphLegend";
import { GRAPH_STYLE } from "./graphStyle";
import { placeAround, type Box, type Point } from "./graphLayout";
import { forceLayout } from "./graphForce";
import {
  FIRST_CLAIM_PAGE,
  FIRST_ENTITY_PAGE,
  MAX_NODES,
  UP_CLAIM_PAGE,
  UP_ENTITY_PAGE,
  applyClaimPage,
  applyEntityPage,
  clip,
  collapse,
  createEntityModel,
  createModel,
  edgeInfo,
  entityId,
  isEntity,
  replayPlan,
  roleLabel,
  shortId,
  summaryLabel,
  toElements,
  type Cursor,
  type Element,
  type EntityPage,
  type Link,
  type Model,
  type NeighborsPage,
  type PageResult,
} from "./graphModel";
import { copyText } from "./copy";
import "./GraphPanel.css";

type Props = {
  api: Api;
  /** Graph root; fixed for the lifetime of the panel (the parent keys the panel by it). */
  root: Summary | null;
  /** KG-44: root the graph at this entity instead of `root`. */
  rootEntity: string | null;
  /** Restart the graph from an entity. */
  onOpenEntity: (name: string) => void;
  /** Record open in the editor. */
  row: Row | null;
  writable: boolean;
  /** Open a record in the editor without changing the root. */
  onSelect: (id: string) => void;
  /** Open a record and make it the new root. */
  onOpen: (id: string) => void;
  onChanged: (id: string) => void;
  epoch: number;
  results: Summary[];
};

const LIMIT = 20;

function errorText(err: unknown): string {
  if (err && typeof err === "object" && "status" in err && err.status === 409)
    return "다른 변경과 충돌했습니다. 새로고침 후 다시 시도하세요.";
  return err instanceof Error ? err.message : String(err);
}

/** Search-result overview: results plus subjects/targets shared by two or more of them. */
function resultElements(hits: Summary[]): Element[] {
  // A record is one node even when a past revision of it also matched the search.
  const results = [...new Map(hits.map((r) => [r.id, r])).values()];
  const els: Element[] = results.map((r) => ({
    data: { id: r.id, label: summaryLabel(r) },
    classes: "claim",
  }));
  const byEntity = new Map<string, Set<string>>();
  for (const r of results)
    for (const v of [r.subject, r.target]) {
      const key = v.trim();
      if (!key) continue;
      byEntity.set(key, (byEntity.get(key) ?? new Set()).add(r.id));
    }
  for (const [entity, members] of byEntity) {
    if (members.size < 2) continue;
    const eid = entityId(entity);
    els.push({ data: { id: eid, label: clip(entity, 28) }, classes: "entity" });
    for (const m of members)
      els.push({
        data: { id: `m:${m}|${eid}`, source: m, target: eid, label: "" },
        classes: "member",
      });
  }
  return els;
}

/**
 * Puts newly drawn nodes next to `parentId` (an expansion) or, after a refresh, next to a
 * neighbour that kept its place, without overlapping anything already on screen.
 */
/**
 * KG-43: lays out every drawn node with d3-force from rendered box sizes, then fits the view.
 * `fromCurrent` starts from the positions on screen (auto tidy); otherwise from d3's fixed spiral.
 */
function arrange(cy: Core, fromCurrent: boolean) {
  const nodes = cy.nodes().map((n) => ({
    id: n.id(),
    w: n.outerWidth(),
    h: n.outerHeight(),
    ...(fromCurrent ? n.position() : {}),
  }));
  const edges = cy.edges().map((e) => ({ source: e.source().id(), target: e.target().id() }));
  const pos = forceLayout(nodes, edges);
  cy.batch(() =>
    cy.nodes().forEach((n) => {
      const p = pos.get(n.id());
      if (p) n.position(p);
    }),
  );
  cy.fit(undefined, 30);
}

function placeFresh(cy: Core, fresh: cytoscape.NodeCollection, parentId: string | null) {
  const old = cy.nodes().difference(fresh);
  const occupied: Box[] = old.map((n) => n.boundingBox());
  const centroid: Point = { x: 0, y: 0 };
  old.forEach((n) => {
    centroid.x += n.position().x / old.length;
    centroid.y += n.position().y / old.length;
  });
  const size = (n: cytoscape.NodeSingular) => {
    const bb = n.boundingBox();
    return { w: bb.w, h: bb.h };
  };
  const parent = parentId ? old.getElementById(parentId) : null;
  if (parent?.nonempty()) {
    const points = placeAround(parent.position(), centroid, fresh.map(size), occupied);
    fresh.forEach((n, i) => {
      n.position(points[i]);
    });
    return;
  }
  const ids = new Set(fresh.map((n) => n.id()));
  fresh.forEach((n) => {
    const anchor = n
      .neighborhood()
      .nodes()
      .filter((m) => !ids.has(m.id()));
    const [p] = placeAround(
      anchor.nonempty() ? anchor[0].position() : centroid,
      centroid,
      [size(n)],
      occupied,
    );
    n.position(p);
    occupied.push(n.boundingBox());
  });
}

export default function GraphPanel({
  api,
  root,
  rootEntity,
  onOpenEntity,
  row,
  writable,
  onSelect,
  onOpen,
  onChanged,
  epoch,
  results,
}: Props) {
  const container = useRef<HTMLDivElement>(null);
  const cyRef = useRef<Core | null>(null);
  /** True while the view still shows an automatic layout the user has not panned or zoomed. */
  const follow = useRef(false);
  const initial = () => (rootEntity ? createEntityModel(rootEntity) : root ? createModel(root) : null);
  const [model, setModel] = useState<Model | null>(initial);
  const modelRef = useRef(model);
  modelRef.current = model;
  const selectedId = row?.id ?? null;
  const selectedRef = useRef(selectedId);
  selectedRef.current = selectedId;
  /** Node last tapped in the graph (entities included); cleared when the editor selection changes. */
  // An entity root starts focused (the toolbar acts on it, not on the record open in the editor).
  const [picked, setPicked] = useState<string | null>(rootEntity ? entityId(rootEntity) : null);
  const firstSelection = useRef(true);
  useEffect(() => {
    if (firstSelection.current) {
      firstSelection.current = false;
      return;
    }
    setPicked(null);
  }, [selectedId]);
  /** KG-44: edge last tapped (its ids are shown in the info line). */
  const [pickedEdge, setPickedEdge] = useState<string | null>(null);
  /** KG-44: "참조 따라 올라가기" progress: levels climbed, the nodes to climb from next, nodes done. */
  const [climb, setClimb] = useState<{ level: number; frontier: string[]; seen: string[] } | null>(null);
  const [copied, setCopied] = useState<string | null>(null);
  /** Expansion whose new nodes the next render should place around its node. */
  const pending = useRef<string | null>(null);
  const seq = useRef(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [relation, setRelation] = useState("");
  const [targetChoice, setTargetChoice] = useState("");
  const [typedTarget, setTypedTarget] = useState("");
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

  async function fetchPage(m: Model, id: string, cursor: Cursor): Promise<PageResult> {
    if (cursor.kind === "entity") {
      const page = await api<EntityPage>("entity", {
        name: id.slice(2),
        offset: cursor.offset,
        limit: LIMIT,
        ...(cursor.role ? { role: cursor.role } : {}),
      });
      return applyEntityPage(m, id, page, cursor);
    }
    const page = await api<NeighborsPage>("neighbors", {
      id,
      offset: cursor.offset,
      link_offset: cursor.linkOffset,
      limit: LIMIT,
      ...(cursor.direction ? { direction: cursor.direction } : {}),
    });
    return applyClaimPage(m, id, page, cursor);
  }

  /** The next page for `id`: its expansion's next page, else the first (upward when `up`). */
  function cursorFor(m: Model, id: string, up = false): Cursor | null {
    if (m.expansions.has(id)) return m.expansions.get(id)!.next;
    if (isEntity(id)) return up ? UP_ENTITY_PAGE : FIRST_ENTITY_PAGE;
    return up ? UP_CLAIM_PAGE : FIRST_CLAIM_PAGE;
  }

  async function expand(id: string) {
    const m = modelRef.current;
    if (!m || loading) return;
    const cursor = cursorFor(m, id);
    if (!cursor) return;
    const n = ++seq.current;
    setLoading(true);
    setError(null);
    setNotice(null);
    try {
      const result = await fetchPage(m, id, cursor);
      if (n !== seq.current) return;
      if ("refused" in result) {
        setNotice(
          `노드 상한 ${MAX_NODES}개를 넘습니다(필요 ${result.needed}개). 다른 노드를 접은 뒤 다시 시도하세요.`,
        );
        return;
      }
      pending.current = id;
      setModel(result.model);
    } catch (e) {
      if (n === seq.current) setError(errorText(e));
    } finally {
      if (n === seq.current) setLoading(false);
    }
  }

  /** What refers to `id` among drawn nodes: incoming links, object memberships, the subject entity. */
  function parents(m: Model, id: string): string[] {
    const out: string[] = [];
    for (const e of m.edges.values()) {
      if (e.kind === "link" && e.target === id) out.push(e.source);
      if (e.kind === "member" && e.target === id && (e.role === "object" || e.role === "both")) out.push(e.source);
      if (e.kind === "member" && e.source === id && (e.role === "subject" || e.role === "both")) out.push(e.target);
    }
    return [...new Set(out)];
  }

  /**
   * KG-44 "참조 따라 올라가기": expand the frontier upward, then step to its parents. Steps that
   * only reach nodes already drawn continue, so every click shows at least one new level.
   */
  async function climbUp(start: string) {
    let m = modelRef.current;
    if (!m || loading) return;
    let state = climb ?? { level: 0, frontier: [start], seen: [] as string[] };
    const n = ++seq.current;
    setLoading(true);
    setError(null);
    setNotice(null);
    try {
      for (;;) {
        const before = m.nodes.size;
        for (const id of state.frontier) {
          if (m.expansions.has(id) || m.nodes.get(id)?.deleted) continue;
          const cursor = cursorFor(m, id, true);
          if (!cursor) continue;
          const result = await fetchPage(m, id, cursor);
          if (n !== seq.current) return;
          if ("refused" in result) {
            setNotice(`노드 상한 ${MAX_NODES}개에 닿아 여기서 멈춥니다(필요 ${result.needed}개). 다른 노드를 접은 뒤 이어 가세요.`);
            setModel(m);
            setClimb(state);
            return;
          }
          m = result.model;
        }
        const seen = [...state.seen, ...state.frontier];
        const next = [...new Set(state.frontier.flatMap((id) => parents(m!, id)))].filter((id) => !seen.includes(id));
        // A step that reaches nothing above does not count as a level.
        const climbed = next.length > 0 || m.nodes.size > before;
        state = { level: state.level + (climbed ? 1 : 0), frontier: next, seen };
        if (!next.length) {
          if (m.nodes.size === before) setNotice("더 위에서 참조하는 지식이 없습니다.");
          break;
        }
        if (m.nodes.size > before) break;
      }
      if (n === seq.current) {
        pending.current = null;
        setModel(m);
        setClimb(state);
      }
    } catch (e) {
      if (n === seq.current) setError(errorText(e));
    } finally {
      if (n === seq.current) setLoading(false);
    }
  }

  // The root's first page; the panel remounts whenever the root changes.
  useEffect(() => {
    if (model) void expand(model.rootId);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Change notification: reload every page already shown, keeping the explored shape.
  const firstEpoch = useRef(true);
  useEffect(() => {
    if (firstEpoch.current) {
      firstEpoch.current = false;
      return;
    }
    const current = modelRef.current;
    if (!current) return;
    const n = ++seq.current;
    setLoading(true);
    void (async () => {
      let m = rootEntity
        ? createEntityModel(rootEntity)
        : createModel(current.nodes.get(root!.id)?.summary ?? root!);
      try {
        for (const step of replayPlan(current)) {
          if (!m.nodes.has(step.id)) continue;
          const result = await fetchPage(m, step.id, step.cursor);
          if (n !== seq.current) return;
          if ("refused" in result) break;
          m = result.model;
        }
        if (n === seq.current) setModel(m);
      } catch (e) {
        if (n === seq.current) setError(errorText(e));
      } finally {
        if (n === seq.current) setLoading(false);
      }
    })();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [epoch]);

  const expandRef = useRef(expand);
  expandRef.current = expand;
  const openRef = useRef({ onSelect, onOpen });
  openRef.current = { onSelect, onOpen };

  useEffect(() => {
    if (!container.current) return;
    const cy = cytoscape({
      container: container.current,
      style: GRAPH_STYLE,
      minZoom: 0.15,
      maxZoom: 4,
      // About 10% zoom per mouse-wheel notch in Chrome (0.3 was about 1.4%).
      wheelSensitivity: 2,
    });
    cy.on("tap", "node", (evt) => {
      const id = evt.target.id() as string;
      const m = modelRef.current;
      if (!m) {
        if (!isEntity(id)) openRef.current.onOpen(id);
        return;
      }
      setPicked(id);
      setPickedEdge(null);
      if (!isEntity(id) && id !== selectedRef.current) openRef.current.onSelect(id);
      if (!m.expansions.has(id) && !m.nodes.get(id)?.deleted) void expandRef.current(id);
    });
    cy.on("tap", "edge", (evt) => setPickedEdge(evt.target.id() as string));
    cy.on("mouseover", "node", (evt) => {
      evt.target.addClass("hover");
      if (container.current) container.current.style.cursor = "pointer";
    });
    cy.on("mouseout", "node", (evt) => {
      evt.target.removeClass("hover");
      if (container.current) container.current.style.cursor = "";
    });
    cyRef.current = cy;
    // Until the user moves the view, keep an automatic layout fitted when the canvas resizes
    // (e.g. the link list below loads after the graph).
    cy.on("tapstart scrollzoom pinchzoom", () => (follow.current = false));
    const ro = new ResizeObserver(() => {
      cy.resize();
      if (follow.current) cy.fit(undefined, 30);
    });
    ro.observe(container.current);
    return () => {
      ro.disconnect();
      cy.destroy();
      cyRef.current = null;
    };
  }, []);

  // Toolbar target: the tapped node, else the open record, else the root — whichever is drawn.
  const focus = model
    ? ([picked, selectedId].find((id) => id && model.nodes.has(id)) ?? model.rootId)
    : null;
  const focusExpansion = focus ? model?.expansions.get(focus) : undefined;
  // A new focus starts a new climb.
  useEffect(() => {
    setClimb(null);
    setCopied(null);
  }, [focus]);

  useEffect(() => {
    const cy = cyRef.current;
    if (!cy) return;
    const els = model ? toElements(model, focus) : resultElements(results);
    const ids = new Set(els.map((e) => e.data.id));
    const before = new Set(cy.nodes().map((n) => n.id()));
    cy.batch(() => {
      cy.elements()
        .filter((e) => !ids.has(e.id()))
        .remove();
      for (const el of els) {
        const existing = cy.getElementById(el.data.id);
        if (existing.nonempty()) {
          existing.data("label", el.data.label);
          existing.classes(el.classes);
        } else {
          cy.add({ group: el.data.source ? "edges" : "nodes", data: el.data, classes: el.classes });
        }
      }
    });
    if (pickedEdge) cy.getElementById(pickedEdge).addClass("picked");
    const fresh: cytoscape.NodeCollection = cy.nodes().filter((n) => !before.has(n.id()));
    const parent = pending.current;
    pending.current = null;
    if (fresh.empty()) return;
    if (!model || before.size <= 1) {
      // Search overview or a record's first view: whole-graph force layout.
      arrange(cy, false);
      follow.current = true;
    } else {
      placeFresh(cy, fresh, parent);
      const view = cy.extent();
      let hidden = false;
      fresh.forEach((n) => {
        const p = n.position();
        hidden ||= p.x < view.x1 || p.x > view.x2 || p.y < view.y1 || p.y > view.y2;
      });
      if (hidden) cy.fit(undefined, 30);
    }
  }, [model, focus, results, pickedEdge]);

  const zoomBy = (factor: number) => {
    const cy = cyRef.current;
    if (!cy) return;
    cy.zoom({
      level: cy.zoom() * factor,
      renderedPosition: { x: cy.width() / 2, y: cy.height() / 2 },
    });
  };

  const describe = (id: string) => {
    const n = model?.nodes.get(id);
    return n?.summary
      ? `${clip(`${n.summary.subject} ${n.summary.relation} ${n.summary.target}`, 40)} · ${id.slice(0, 8)}`
      : shortId(id);
  };

  const copy = (text: string) => void copyText(text).then((ok) => setCopied(ok ? "복사됨" : "복사 실패"));
  const idChip = (id: string) => <code title={id}>{id.slice(0, 8)}</code>;
  /** KG-44: the last tapped edge, else the focused node, with ids. Text only, never HTML. */
  const info = (() => {
    if (!model) return null;
    const edge = pickedEdge ? edgeInfo(model, pickedEdge) : null;
    if (edge?.kind === "link")
      return (
        <>
          <span>직접 연결</span> {idChip(edge.source)} <span>—[{edge.relation}]→</span> {idChip(edge.target)}
        </>
      );
    if (edge?.kind === "member")
      return (
        <>
          <span>엔티티 소속</span> 지식 {idChip(edge.claim)}
          <span className={edge.role === "subject" ? "" : "gp-role-object"}>· {roleLabel(edge.role) || "역할 미상"}</span>
          <span>→ 엔티티 “{edge.entity}”</span>
        </>
      );
    if (!focus) return null;
    if (isEntity(focus)) {
      const name = focus.slice(2);
      const refs = [...model.edges.values()].filter(
        (e) => e.kind === "member" && e.target === focus && (e.role === "object" || e.role === "both"),
      ).length;
      return (
        <>
          <span>엔티티 “{name}”</span>
          <span>· 표시된 참조 지식 {refs}</span>
          <button type="button" onClick={() => copy(name)}>이름 복사</button>
        </>
      );
    }
    const node = model.nodes.get(focus);
    return (
      <>
        <span>지식</span> {idChip(focus)}
        {node?.summary && <span>r{node.summary.revision}</span>}
        <button type="button" data-testid="graph-copy-id" onClick={() => copy(focus)}>ID 복사</button>
      </>
    );
  })();
  const links = useMemo<Link[]>(
    () =>
      model && selectedId
        ? [...model.edges.values()]
            .filter((e) => e.kind === "link" && (e.source === selectedId || e.target === selectedId))
            .map((e) => ({ id: e.source, relation: e.relation ?? e.label, target_id: e.target }))
        : [],
    [model, selectedId],
  );
  const linkTargets = useMemo(
    () => results.filter((r) => r.id !== selectedId),
    [results, selectedId],
  );
  const target = (typedTarget.trim() || targetChoice).trim();

  const addLink = async (e: FormEvent) => {
    e.preventDefault();
    if (!row || busy) return;
    const rel = relation.trim();
    if (!rel || !target) return;
    if (target === row.id) {
      setActionError("자기 자신에게는 연결할 수 없습니다.");
      return;
    }
    setBusy(true);
    setActionError(null);
    try {
      await api("link", { id: row.id, relation: rel, target_id: target });
      setRelation("");
      setTypedTarget("");
      setTargetChoice("");
      onChanged(row.id);
    } catch (err) {
      setActionError(errorText(err));
    } finally {
      setBusy(false);
    }
  };

  const removeLink = async (l: Link) => {
    if (!row || busy) return;
    if (
      !window.confirm(
        `연결을 삭제할까요?\n${describe(l.id)}\n—[${l.relation}]→\n${describe(l.target_id)}`,
      )
    )
      return;
    setBusy(true);
    setActionError(null);
    try {
      await api("unlink", { id: l.id, relation: l.relation, target_id: l.target_id });
      onChanged(row.id);
    } catch (err) {
      setActionError(errorText(err));
    } finally {
      setBusy(false);
    }
  };

  const empty = model ? model.nodes.size <= 1 && !loading : results.length === 0;

  return (
    <section className="gp-panel">
      <header className="gp-head">
        <div className="gp-title">
          <h2>{model ? "관계 그래프" : "검색 결과 그래프"}</h2>
          <span className="gp-sub" data-testid="graph-status">
            {model
              ? `노드 ${model.nodes.size}/${MAX_NODES} · 펼침 ${model.expansions.size}${climb?.level ? ` · 위로 ${climb.level}단계` : ""}${loading ? " · 불러오는 중…" : ""}`
              : `결과 ${results.length}건`}
          </span>
        </div>
        <div className="gp-tools">
          <button type="button" onClick={() => zoomBy(1.25)} title="확대" aria-label="확대">
            ＋
          </button>
          <button type="button" onClick={() => zoomBy(0.8)} title="축소" aria-label="축소">
            －
          </button>
          <button
            type="button"
            onClick={() => cyRef.current?.fit(undefined, 30)}
            title="화면에 맞춤"
          >
            맞춤
          </button>
          <button
            type="button"
            data-testid="graph-relayout"
            onClick={() => {
              if (!cyRef.current) return;
              arrange(cyRef.current, true);
              follow.current = true;
            }}
            title="현재 그래프 전체를 겹치지 않게 다시 배치 (펼친 노드의 위치도 바뀝니다)"
          >
            자동 정리
          </button>
          {model && focus && (
            <>
              <button
                type="button"
                data-testid="graph-more"
                disabled={loading || !focusExpansion?.next}
                onClick={() => void expand(focus)}
                title="선택한 노드의 다음 이웃 페이지"
              >
                더 보기
              </button>
              <button
                type="button"
                data-testid="graph-collapse"
                disabled={loading || !focusExpansion || focus === model.rootId}
                onClick={() => setModel(collapse(model, focus))}
                title="선택한 노드가 펼친 이웃 접기"
              >
                접기
              </button>
              <button
                type="button"
                data-testid="graph-recenter"
                disabled={loading || focus === model.rootId}
                onClick={() => (isEntity(focus) ? onOpenEntity(focus.slice(2)) : onOpen(focus))}
                title="선택한 노드(지식 또는 엔티티)를 루트로 새로 시작"
              >
                중심으로
              </button>
              <button
                type="button"
                data-testid="graph-up"
                disabled={loading || model.nodes.get(focus)?.deleted || (climb !== null && climb.frontier.length === 0)}
                onClick={() => void climbUp(focus)}
                title="선택한 노드를 참조하는 쪽만 한 단계씩 위로 펼칩니다 (엔티티를 대상으로 둔 지식, 들어오는 연결, 지식의 주체)"
              >
                참조 따라 올라가기
              </button>
            </>
          )}
        </div>
      </header>
      {model && <GraphLegend />}
      {model && (
        <p className="gp-info" data-testid="graph-info" aria-live="polite">
          {info}
          {copied && <small role="status">{copied}</small>}
        </p>
      )}

      <div className="gp-canvas-wrap">
        <div ref={container} className="gp-canvas" aria-label="관계 그래프" />
        {error && (
          <div className="gp-overlay gp-error" role="alert">
            그래프를 불러오지 못했습니다: {error}
          </div>
        )}
        {notice && !error && (
          <div className="gp-overlay gp-error" role="status">
            {notice}
          </div>
        )}
        {empty && !error && !notice && (
          <div className="gp-overlay gp-empty">
            {model
              ? "표시할 관계가 없습니다."
              : "검색 결과가 없습니다. 검색하거나 레코드를 선택하면 관계가 여기에 표시됩니다."}
          </div>
        )}
      </div>
      <p className="gp-hint">
        {model
          ? "노드를 누르면 열고 이웃을 펼칩니다. 엔티티를 누르면 그 엔티티를 쓰는 지식을 펼칩니다. 점선은 엔티티 소속(주황은 대상 = 참조), 실선 화살표는 직접 연결입니다. 노드나 선을 누르면 id가 위 정보 줄에 나옵니다."
          : "노드를 클릭하면 그 지식을 루트로 관계 그래프를 엽니다. 점선 노드는 여러 결과가 공유하는 엔티티입니다."}
      </p>

      {row && model && (
        <div className="gp-links">
          <h3>명시적 연결</h3>
          {links.length === 0 && <p className="gp-muted">표시된 연결이 없습니다.</p>}
          <ul>
            {links.map((l) => (
              <li key={`${l.id}|${l.relation}|${l.target_id}`}>
                <button
                  type="button"
                  className="gp-node-btn"
                  onClick={() => l.id !== row.id && onSelect(l.id)}
                  disabled={l.id === row.id}
                >
                  {describe(l.id)}
                </button>
                <span className="gp-rel">{l.relation} →</span>
                <button
                  type="button"
                  className="gp-node-btn"
                  onClick={() => l.target_id !== row.id && onSelect(l.target_id)}
                  disabled={l.target_id === row.id}
                >
                  {describe(l.target_id)}
                </button>
                {writable && (
                  <button
                    type="button"
                    className="danger gp-remove"
                    data-testid="unlink"
                    disabled={busy}
                    onClick={() => void removeLink(l)}
                  >
                    삭제
                  </button>
                )}
              </li>
            ))}
          </ul>

          {writable && (
            <form className="gp-add" onSubmit={(e) => void addLink(e)}>
              <h3>연결 추가</h3>
              <input
                data-testid="link-relation"
                value={relation}
                onChange={(e) => setRelation(e.target.value)}
                placeholder="관계 (예: depends_on)"
                aria-label="관계"
              />
              <select
                value={targetChoice}
                onChange={(e) => setTargetChoice(e.target.value)}
                disabled={linkTargets.length === 0}
                aria-label="검색 결과에서 대상 선택"
              >
                <option value="">
                  {linkTargets.length ? "검색 결과에서 대상 선택…" : "검색 결과 없음"}
                </option>
                {linkTargets.map((r) => (
                  <option key={r.id} value={r.id}>
                    {clip(`${r.subject} ${r.relation} ${r.target}`, 60)}
                  </option>
                ))}
              </select>
              <input
                data-testid="link-target"
                value={typedTarget}
                onChange={(e) => setTypedTarget(e.target.value)}
                placeholder="또는 대상 ID 직접 입력"
                aria-label="대상 ID"
              />
              <button
                type="submit"
                className="primary"
                data-testid="link-add"
                disabled={busy || !relation.trim() || !target}
              >
                {busy ? "처리 중…" : "연결"}
              </button>
              {actionError && <p className="gp-error-text">{actionError}</p>}
            </form>
          )}
          {!writable && actionError && <p className="gp-error-text">{actionError}</p>}
        </div>
      )}
    </section>
  );
}
