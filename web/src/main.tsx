import { useEffect, useMemo, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import "./main.css";
import GraphPanel from "./GraphPanel";
import EditorPanel from "./EditorPanel";
import type { Api, Row, Summary } from "./types";

type Space = { name: string; cursor: string };
type Page = {
  result: Summary[];
  more?: boolean;
  mode?: string;
  reason?: string;
};
/** KG-42: no credentials; the server admits LAN clients with a matching Host and Origin. */
async function request<T>(method: string, args: object, signal?: AbortSignal): Promise<T> {
  const res = await fetch("/api/" + method, {
    method: "POST",
    signal,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(args),
  });
  if (!res.ok) {
    const msg = await res.json().catch(() => null);
    throw Object.assign(new Error(msg || `요청 실패 (${res.status})`), {
      status: res.status,
    });
  }
  return res.json();
}
function Brand() {
  return (
    <strong className="brand">
      <svg viewBox="0 0 36 36" width="32" aria-hidden="true">
        <path
          d="M8 9L28 17L11 28Z"
          fill="none"
          stroke="currentColor"
          strokeWidth="2.5"
        />
        {[
          [8, 9],
          [28, 17],
          [11, 28],
        ].map(([x, y]) => (
          <circle key={x} cx={x} cy={y} r="5" fill="currentColor" />
        ))}
      </svg>
      axknowledge
    </strong>
  );
}
function App() {
  const [spaces, set] = useState<Space[] | null>(null),
    [error, fail] = useState(""),
    [busy, wait] = useState(false);
  const [index, choose] = useState(0);
  async function connect() {
    wait(true);
    fail("");
    try {
      const found = await request<Space[]>("spaces", {});
      if (!found.length) throw Error("지식 공간이 없습니다.");
      set(found);
    } catch (e) {
      fail((e as Error).message);
    } finally {
      wait(false);
    }
  }
  useEffect(() => {
    void connect();
  }, []);
  if (spaces)
    return <Workspace key={index} spaces={spaces} index={index} choose={choose} />;
  return (
    <main className="login">
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void connect();
        }}
      >
        <Brand />
        <h1>지식 공간에 연결</h1>
        <p>{busy ? "공간 목록을 불러오는 중…" : "Knowledge 서비스에 연결하지 못했습니다."}</p>
        {error && <p role="alert">{error}</p>}
        <button className="primary" type="submit" disabled={busy}>
          다시 시도
        </button>
        <small>인증 없이 LAN에 열린 서비스입니다. HTTP 연결이므로 신뢰하는 내부망에서만 사용하세요.</small>
      </form>
    </main>
  );
}
function Workspace({
  spaces,
  index,
  choose,
}: {
  spaces: Space[];
  index: number;
  choose: (i: number) => void;
}) {
  const space = spaces[index],
    { name } = space;
  const api = useMemo<Api>(
    () => (method, args) => request(method, { ...args, space: name }),
    [name],
  );
  const [epoch, bump] = useState(0),
    [online, status] = useState(true),
    [notice, notify] = useState("");
  const [page, show] = useState<Page>({ result: [] }),
    [query, type] = useState(""),
    [relationInput, typeRelation] = useState(""),
    [view, setView] = useState({
      query: "",
      offset: 0,
      deleted: false,
      mode: "local",
      relation: "",
      limit: 50,
      revisions: "current",
    });
  const [row, open] = useState<Row | null>(null),
    [root, setRoot] = useState<Summary | null>(null),
    /** KG-44: the graph is rooted at this entity instead (the editor keeps its record). */
    [rootEntity, setRootEntity] = useState<string | null>(null),
    [creating, create] = useState(false),
    [loading, load] = useState(false),
    [error, fail] = useState("");
  const dirty = useRef(false),
    seq = useRef(0),
    [selectionError, warn] = useState("");
  const discard = () =>
    !dirty.current || confirm("저장하지 않은 변경 내용을 버릴까요?");
  useEffect(() => {
    const prevent = (e: BeforeUnloadEvent) => {
      if (dirty.current) e.preventDefault();
    };
    window.addEventListener("beforeunload", prevent);
    const controller = new AbortController(),
      signal = controller.signal;
    async function listen() {
      let cursor = space.cursor;
      while (!signal.aborted) {
        try {
          const next = await request<{ cursor: string }>(
            "changes",
            { space: name, cursor },
            signal,
          );
          status(true);
          if (cursor !== next.cursor) {
            cursor = next.cursor;
            bump((n) => n + 1);
            notify("변경 감지 · " + new Date().toLocaleTimeString("ko-KR"));
          }
        } catch (e) {
          if (signal.aborted) return;
          status(false);
          if (
            e instanceof Error &&
            "status" in e &&
            [403, 409].includes(Number(e.status))
          ) {
            notify("페이지를 새로고침하세요.");
            return;
          }
          const { promise, resolve } = Promise.withResolvers<void>();
          setTimeout(resolve, 3000);
          await promise;
        }
      }
    }
    void listen();
    return () => {
      controller.abort();
      window.removeEventListener("beforeunload", prevent);
    };
  }, [space, name]);
  useEffect(() => {
    let active = true;
    load(true);
    fail("");
    const { query, deleted, offset, mode, relation, limit, revisions } = view;
    api<Page>(
      query ? "search" : "browse",
      query
        ? { query, mode, limit, revisions, ...(relation ? { relation } : {}) }
        : { deleted, offset },
    )
      .then((p) => {
        if (active) show(p);
      })
      .catch((e) => {
        if (active) {
          show({ result: [] });
          fail(e.message);
        }
      })
      .finally(() => {
        if (active) load(false);
      });
    return () => {
      active = false;
    };
  }, [api, view, epoch]);
  /** Opens a record in the editor; `asRoot` also restarts the graph from it. */
  async function select(id: string, force = false, asRoot = false) {
    if (!force && id === row?.id) {
      if (asRoot) {
        setRootEntity(null);
        if (root?.id !== id) setRoot(row);
      }
      return;
    }
    if (!force && !discard()) return;
    const n = ++seq.current;
    warn("");
    try {
      const next = await api<Row>("read", { id });
      if (seq.current === n) {
        dirty.current = false;
        open(next);
        create(false);
        if (asRoot) {
          setRootEntity(null);
          setRoot(next);
        }
      }
    } catch (e) {
      if (seq.current === n) warn((e as Error).message);
    }
  }
  function reset(newRow = false) {
    if (!discard()) return;
    seq.current++;
    dirty.current = false;
    open(null);
    setRoot(null);
    setRootEntity(null);
    create(newRow);
    warn("");
  }
  const shared = { api, row, onSelect: select, epoch };
  const browse = (deleted: boolean) => {
    type("");
    setView({ ...view, query: "", offset: 0, deleted });
  };
  return (
    <div className="workspace">
      <header className="top">
        <Brand />
        <select
          aria-label="지식 공간"
          value={index}
          onChange={(e) => {
            if (discard()) choose(Number(e.target.value));
          }}
        >
          {spaces.map((s, i) => (
            <option value={i} key={s.name}>
              {s.name}
            </option>
          ))}
        </select>
        <span className="open-access" title="KG-42: 인증·권한 없이 같은 LAN의 모든 기기가 읽고 쓸 수 있습니다.">
          인증 없음 · LAN 개방
        </span>
        <span className={"live " + (online ? "" : "down")} role="status">
          {online ? "실시간 연결" : "연결 끊김"} <small>{notice}</small>
        </span>
      </header>
      <main className="panes">
        <aside className="library">
          <div className="filters">
            <div className="heading">
              <h2>지식 목록</h2>
              <button id="new" className="primary" onClick={() => reset(true)}>
                ＋ 새 지식
              </button>
            </div>
            <form
              onSubmit={(e) => {
                e.preventDefault();
                setView({
                  ...view,
                  query: query.trim(),
                  relation: relationInput.trim(),
                  offset: 0,
                  deleted: false,
                });
              }}
            >
              <input
                id="query"
                aria-label="검색어"
                placeholder="주체, 관계, 내용 검색"
                value={query}
                maxLength={400}
                onChange={(e) => type(e.target.value)}
              />
              <select
                aria-label="검색 방식"
                value={view.mode}
                onChange={(e) => setView({ ...view, mode: e.target.value })}
              >
                <option value="local">로컬 검색</option>
                <option value="hybrid">하이브리드 · 외부 API</option>
                <option value="auto">자동 판정 · 외부 API</option>
              </select>
              <button type="submit">검색</button>
              <details className="search-options">
                <summary>검색 옵션</summary>
                <label>
                  관계
                  <input
                    aria-label="관계 필터"
                    placeholder="예: Decision (비우면 전체)"
                    value={relationInput}
                    maxLength={100}
                    onChange={(e) => typeRelation(e.target.value)}
                  />
                </label>
                <label>
                  결과 수
                  <select
                    aria-label="결과 수"
                    value={view.limit}
                    onChange={(e) => setView({ ...view, limit: Number(e.target.value) })}
                  >
                    <option value={10}>10</option>
                    <option value={25}>25</option>
                    <option value={50}>50</option>
                  </select>
                </label>
                <label className="check">
                  <input
                    type="checkbox"
                    aria-label="이전 버전 포함"
                    checked={view.revisions === "all"}
                    onChange={(e) =>
                      setView({ ...view, revisions: e.target.checked ? "all" : "current" })
                    }
                  />
                  이전 버전 포함 <small>(로컬 검색)</small>
                </label>
              </details>
            </form>
            <div className="tabs">
              <button
                aria-pressed={!view.deleted && !view.query}
                onClick={() => browse(false)}
              >
                최근 지식
              </button>
              <button aria-pressed={view.deleted} onClick={() => browse(true)}>
                휴지통
              </button>
              <button onClick={() => reset()}>전체 선택 해제</button>
            </div>
            {!view.query && (
              <small data-testid="list-hint">
                {view.deleted ? "삭제된 지식" : "최근 변경 순"} · 점수는 검색 결과에 표시됩니다
              </small>
            )}
            {view.query && (
              <small>
                ‘{view.query}’ 상위 {page.result.length}건{" "}
                {page.mode === "local" ? "· 로컬" : ""}
                {view.relation ? ` · 관계 ${view.relation}` : ""}
                {view.revisions === "all" ? " · 이전 버전 포함" : ""}
              </small>
            )}
            {loading && <small>불러오는 중…</small>}
            {(error || selectionError) && (
              <p role="alert">{error || selectionError}</p>
            )}
          </div>
          <div className="items">
            {!loading && !page.result.length && <p>표시할 지식이 없습니다.</p>}
            {page.result.map((s) => (
              <button
                className={"result" + (s.superseded ? " past" : "")}
                aria-current={s.id === row?.id && !s.superseded}
                key={`${s.id}@${s.revision}`}
                onClick={() => select(s.id, false, true)}
                title={`${s.subject} → ${s.target}`}
              >
                <span className="result-head">
                  {s.score !== undefined && (
                    <em
                      className="score"
                      data-testid="score"
                      title="검색 점수: 이 검색 안에서만 비교할 수 있는 로컬 순위 점수"
                    >
                      {s.score.toFixed(2)}
                    </em>
                  )}
                  <b>{s.subject}</b>
                  <code className="rid" title={s.id}>
                    {s.id.slice(0, 8)}
                  </code>
                </span>
                <span>
                  {s.relation} → {s.target}
                </span>
                {s.score !== undefined && (
                  <span className="match" data-testid="match">
                    {s.superseded && (
                      <em className="past-badge">
                        이전 r{s.revision} · 현재 r{s.current_revision}
                      </em>
                    )}
                    {!!s.matched?.length && <>일치 {s.matched.join(", ")}</>}
                    {!!s.unmatched?.length && (
                      <i> · 없음 {s.unmatched.join(", ")}</i>
                    )}
                  </span>
                )}
              </button>
            ))}
          </div>
          {!view.query && (
            <div className="pages">
              <button
                disabled={!view.offset}
                onClick={() => setView({ ...view, offset: view.offset - 25 })}
              >
                이전
              </button>
              <small>{view.offset / 25 + 1} 페이지</small>
              <button
                disabled={!page.more}
                onClick={() => setView({ ...view, offset: view.offset + 25 })}
              >
                다음
              </button>
            </div>
          )}
        </aside>
        <GraphPanel
          key={rootEntity ? `e:${rootEntity}` : (root?.id ?? "overview")}
          {...shared}
          root={root}
          rootEntity={rootEntity}
          onOpenEntity={setRootEntity}
          writable={!row?.deleted}
          results={page.result}
          onOpen={(id) => void select(id, false, true)}
          onChanged={() => bump((n) => n + 1)}
        />
        <div className="detail">
          {row || creating ? (
            <EditorPanel
              key={row ? row.id + ":" + row.revision : "new"}
              {...shared}
              onDirty={(v) => {
                dirty.current = v;
              }}
              onReload={() => row && select(row.id, true)}
              onChanged={(id) => {
                bump((n) => n + 1);
                void select(id, true, creating);
              }}
            />
          ) : (
            <div className="empty">
              <h2>지식 상세</h2>
              <p>
                목록이나 그래프에서 지식을 선택하면 내용과 변경 이력을 볼 수
                있습니다.
              </p>
              <p>
                실선은 직접 연결한 관계, 점선은 같은 주체나 대상을 공유하는
                관계입니다.
              </p>
            </div>
          )}
        </div>
      </main>
    </div>
  );
}
createRoot(document.getElementById("root")!).render(<App />);
