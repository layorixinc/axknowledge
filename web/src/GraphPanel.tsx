import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import cytoscape, { type Core, type ElementDefinition } from "cytoscape";
import type { Api, Row, Summary } from "./types";
import "./GraphPanel.css";

type Link = { id: string; relation: string; target_id: string };
type Shared = { entity: string; id: string; relation: string };
type Neighbors = {
  links: Link[];
  shared_entities: Shared[];
  nodes: Summary[];
  more: boolean;
};

type Props = {
  api: Api;
  row: Row | null;
  writable: boolean;
  onSelect: (id: string) => void;
  onChanged: (id: string) => void;
  epoch: number;
  results: Summary[];
};

const LIMIT = 20;

function clip(text: string, max: number): string {
  const t = text.trim();
  return t.length > max ? `${t.slice(0, max - 1)}…` : t;
}

function errorText(err: unknown): string {
  if (err && typeof err === "object" && "status" in err && err.status === 409)
    return "다른 변경과 충돌했습니다. 새로고침 후 다시 시도하세요.";
  return err instanceof Error ? err.message : String(err);
}

function summaryLabel(
  s: Pick<Summary, "subject" | "relation" | "target">,
): string {
  return `${clip(s.subject, 22)}\n${clip(s.relation, 18)} → ${clip(s.target, 22)}`;
}

function shortId(id: string): string {
  return id.length > 10 ? `${id.slice(0, 8)}…` : id;
}

const STYLE: cytoscape.StylesheetJson = [
  {
    selector: "node",
    style: {
      label: "data(label)",
      "text-wrap": "wrap",
      "text-max-width": "150px",
      "text-valign": "center",
      "text-halign": "center",
      "font-size": "10px",
      "line-height": 1.3,
      color: "#172c39",
      "background-color": "#ffffff",
      "border-width": 1,
      "border-color": "#9fb3bd",
      shape: "round-rectangle",
      width: "label",
      height: "label",
      padding: "8px",
    },
  },
  {
    selector: "node.center",
    style: {
      "background-color": "#08796c",
      "border-color": "#055a50",
      color: "#ffffff",
      "font-weight": "bold",
      "font-size": "11px",
    },
  },
  {
    selector: "node.row",
    style: { "border-color": "#08796c" },
  },
  {
    selector: "node.row:active, node.row.hover",
    style: { "background-color": "#e6f3f1", "border-width": 2 },
  },
  {
    selector: "node.entity",
    style: {
      shape: "round-tag",
      "background-color": "#f3f6f7",
      "border-color": "#dce5e9",
      "border-style": "dashed",
      color: "#617486",
      "font-size": "9px",
      padding: "6px",
    },
  },
  {
    selector: "node.unknown",
    style: { "border-style": "dotted", color: "#617486" },
  },
  {
    selector: "edge",
    style: {
      width: 1.5,
      "line-color": "#9fb3bd",
      "curve-style": "bezier",
      label: "data(label)",
      "font-size": "9px",
      color: "#617486",
      "text-background-color": "#ffffff",
      "text-background-opacity": 1,
      "text-background-padding": "2px",
      "text-rotation": "autorotate",
    },
  },
  {
    selector: "edge.link",
    style: {
      "line-color": "#08796c",
      "target-arrow-color": "#08796c",
      "target-arrow-shape": "triangle",
      color: "#08796c",
      width: 2,
    },
  },
  {
    selector: "edge.shared",
    style: { "line-style": "dashed" },
  },
];

function recordElements(row: Row, data: Neighbors): ElementDefinition[] {
  const known = new Map<string, Summary>(data.nodes.map((n) => [n.id, n]));
  const els: ElementDefinition[] = [];
  const seen = new Set<string>();
  const addRow = (id: string) => {
    if (seen.has(id)) return;
    seen.add(id);
    if (id === row.id) {
      els.push({
        data: { id, label: summaryLabel(row), level: 3 },
        classes: "center",
      });
      return;
    }
    const s = known.get(id);
    els.push({
      data: {
        id,
        label: s ? summaryLabel(s) : `(미확인)\n${shortId(id)}`,
        level: 1,
      },
      classes: s ? "row" : "row unknown",
    });
  };
  addRow(row.id);
  for (const l of data.links) {
    addRow(l.id);
    addRow(l.target_id);
    els.push({
      data: {
        id: `l:${l.id}|${l.relation}|${l.target_id}`,
        source: l.id,
        target: l.target_id,
        label: clip(l.relation, 24),
      },
      classes: "link",
    });
  }
  const entities = new Set<string>();
  const centerEdges = new Set<string>();
  for (const s of data.shared_entities) {
    const eid = `e:${s.entity}`;
    if (!entities.has(eid)) {
      entities.add(eid);
      els.push({
        data: { id: eid, label: clip(s.entity, 28), level: 2 },
        classes: "entity",
      });
    }
    if (!centerEdges.has(eid)) {
      centerEdges.add(eid);
      els.push({
        data: { id: `c:${eid}`, source: row.id, target: eid, label: "" },
        classes: "shared",
      });
    }
    addRow(s.id);
    els.push({
      data: {
        id: `s:${eid}|${s.id}|${s.relation}`,
        source: eid,
        target: s.id,
        label: clip(s.relation, 20),
      },
      classes: "shared",
    });
  }
  return els;
}

function resultElements(results: Summary[]): ElementDefinition[] {
  const els: ElementDefinition[] = results.map((r) => ({
    data: { id: r.id, label: summaryLabel(r), level: 1 },
    classes: "row",
  }));
  const ids = new Set(results.map((r) => r.id));
  const byEntity = new Map<string, Set<string>>();
  for (const r of results) {
    for (const v of [r.subject, r.target]) {
      const key = v.trim();
      if (!key) continue;
      let set = byEntity.get(key);
      if (!set) byEntity.set(key, (set = new Set()));
      set.add(r.id);
    }
  }
  for (const [entity, members] of byEntity) {
    if (members.size < 2) continue;
    const eid = `e:${entity}`;
    if (ids.has(eid)) continue;
    els.push({
      data: { id: eid, label: clip(entity, 28), level: 2 },
      classes: "entity",
    });
    for (const m of members)
      els.push({
        data: { id: `s:${eid}|${m}`, source: eid, target: m, label: "" },
        classes: "shared",
      });
  }
  return els;
}

export default function GraphPanel({
  api,
  row,
  writable,
  onSelect,
  onChanged,
  epoch,
  results,
}: Props) {
  const container = useRef<HTMLDivElement>(null);
  const cyRef = useRef<Core | null>(null);
  const selectRef = useRef(onSelect);
  selectRef.current = onSelect;
  const centerRef = useRef<string | null>(null);
  centerRef.current = row?.id ?? null;
  const loadSeq = useRef(0);

  const [offset, setOffset] = useState(0);
  const [data, setData] = useState<Neighbors | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [relation, setRelation] = useState("");
  const [targetChoice, setTargetChoice] = useState("");
  const [typedTarget, setTypedTarget] = useState("");
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

  const rowId = row?.id ?? null;

  useEffect(() => {
    if (!rowId) {
      setData(null);
      setError(null);
      setLoading(false);
      return;
    }
    const seq = ++loadSeq.current;
    setLoading(true);
    setError(null);
    api<Neighbors>("neighbors", { id: rowId, offset, limit: LIMIT })
      .then((res) => {
        if (seq !== loadSeq.current) return;
        setData(res);
      })
      .catch((e: unknown) => {
        if (seq !== loadSeq.current) return;
        setError(e instanceof Error ? e.message : String(e));
      })
      .finally(() => {
        if (seq === loadSeq.current) setLoading(false);
      });
    return () => {
      // invalidate in-flight request on dependency change / unmount
      loadSeq.current++;
    };
  }, [api, rowId, offset, epoch]);

  useEffect(() => {
    if (!container.current) return;
    const cy = cytoscape({
      container: container.current,
      style: STYLE,
      minZoom: 0.15,
      maxZoom: 4,
      // About 10% zoom per mouse-wheel notch in Chrome (0.3 was about 1.4%).
      wheelSensitivity: 2,
    });
    cy.on("tap", "node.row", (evt) => {
      const id = evt.target.id() as string;
      if (id !== centerRef.current) selectRef.current(id);
    });
    cy.on("mouseover", "node.row", (evt) => {
      evt.target.addClass("hover");
      if (container.current) container.current.style.cursor = "pointer";
    });
    cy.on("mouseout", "node.row", (evt) => {
      evt.target.removeClass("hover");
      if (container.current) container.current.style.cursor = "";
    });
    cyRef.current = cy;
    const ro = new ResizeObserver(() => cy.resize());
    ro.observe(container.current);
    return () => {
      ro.disconnect();
      cy.destroy();
      cyRef.current = null;
    };
  }, []);

  const elements = useMemo<ElementDefinition[]>(() => {
    if (row) return data ? recordElements(row, data) : [];
    return resultElements(results);
  }, [row, data, results]);

  useEffect(() => {
    const cy = cyRef.current;
    if (!cy) return;
    cy.batch(() => {
      cy.elements().remove();
      cy.add(elements);
    });
    if (elements.length === 0) return;
    const layout = row
      ? cy.layout({
          name: "concentric",
          concentric: (n: cytoscape.NodeSingular) =>
            Number(n.data("level") ?? 1),
          levelWidth: () => 1,
          minNodeSpacing: 30,
          animate: false,
          fit: true,
          padding: 30,
        })
      : cy.layout({
          name: "cose",
          animate: false,
          fit: true,
          padding: 30,
          nodeRepulsion: () => 9000,
          idealEdgeLength: () => 90,
        });
    layout.run();
  }, [elements, row]);

  const zoomBy = (factor: number) => {
    const cy = cyRef.current;
    if (!cy) return;
    cy.zoom({
      level: cy.zoom() * factor,
      renderedPosition: { x: cy.width() / 2, y: cy.height() / 2 },
    });
  };

  const linkTargets = useMemo(
    () => results.filter((r) => r.id !== rowId),
    [results, rowId],
  );
  const nodeMap = useMemo(
    () => new Map((data?.nodes ?? []).map((n) => [n.id, n])),
    [data],
  );
  const describe = (id: string) => {
    if (id === rowId && row)
      return clip(`${row.subject} ${row.relation} ${row.target}`, 48);
    const s = nodeMap.get(id);
    return s ? clip(`${s.subject} ${s.relation} ${s.target}`, 48) : shortId(id);
  };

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
      await api("unlink", {
        id: l.id,
        relation: l.relation,
        target_id: l.target_id,
      });
      onChanged(row.id);
    } catch (err) {
      setActionError(errorText(err));
    } finally {
      setBusy(false);
    }
  };

  const sharedCount = data?.shared_entities.length ?? 0;
  const empty = elements.length === 0;

  return (
    <section className="gp-panel">
      <header className="gp-head">
        <div className="gp-title">
          <h2>{row ? "관계 그래프" : "검색 결과 그래프"}</h2>
          <span className="gp-sub">
            {row
              ? data
                ? `연결 ${data.links.length} · 공유 엔티티 ${sharedCount}${offset > 0 || data.more ? ` (${offset + 1}–${offset + sharedCount})` : ""}`
                : loading
                  ? "불러오는 중…"
                  : ""
              : `결과 ${results.length}건`}
          </span>
        </div>
        <div className="gp-tools">
          <button
            type="button"
            onClick={() => zoomBy(1.25)}
            title="확대"
            aria-label="확대"
          >
            ＋
          </button>
          <button
            type="button"
            onClick={() => zoomBy(0.8)}
            title="축소"
            aria-label="축소"
          >
            －
          </button>
          <button
            type="button"
            onClick={() => cyRef.current?.fit(undefined, 30)}
            title="화면에 맞춤"
          >
            맞춤
          </button>
          {row && (
            <>
              <button
                type="button"
                disabled={offset === 0 || loading}
                onClick={() => setOffset((o) => Math.max(0, o - LIMIT))}
              >
                이전
              </button>
              <button
                type="button"
                disabled={!data?.more || loading}
                onClick={() => setOffset((o) => o + LIMIT)}
              >
                다음
              </button>
            </>
          )}
        </div>
      </header>

      <div className="gp-canvas-wrap">
        <div ref={container} className="gp-canvas" aria-label="관계 그래프" />
        {loading && <div className="gp-overlay gp-loading">불러오는 중…</div>}
        {error && !loading && (
          <div className="gp-overlay gp-error">
            그래프를 불러오지 못했습니다: {error}
          </div>
        )}
        {empty && !loading && !error && (
          <div className="gp-overlay gp-empty">
            {row
              ? "표시할 관계가 없습니다."
              : "검색 결과가 없습니다. 검색하거나 레코드를 선택하면 관계가 여기에 표시됩니다."}
          </div>
        )}
      </div>
      <p className="gp-hint">
        {row
          ? "노드를 클릭하면 해당 레코드로 이동해 관계를 확장합니다. 점선은 같은 엔티티를 공유하는 레코드입니다."
          : "노드를 클릭하면 레코드를 엽니다. 점선 노드는 여러 결과가 공유하는 엔티티입니다."}
      </p>

      {row && (
        <div className="gp-links">
          <h3>명시적 연결</h3>
          {data && data.links.length === 0 && (
            <p className="gp-muted">연결이 없습니다.</p>
          )}
          <ul>
            {data?.links.map((l) => (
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
                  onClick={() =>
                    l.target_id !== row.id && onSelect(l.target_id)
                  }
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
                  {linkTargets.length
                    ? "검색 결과에서 대상 선택…"
                    : "검색 결과 없음"}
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
          {!writable && actionError && (
            <p className="gp-error-text">{actionError}</p>
          )}
        </div>
      )}
    </section>
  );
}
