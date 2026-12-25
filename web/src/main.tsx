import { useEffect, useMemo, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import "./main.css";
import GraphPanel from "./GraphPanel";
import EditorPanel from "./EditorPanel";
import type { Api, Row, Summary } from "./types";

type Space = { name: string; writable: boolean; cursor: string };
type Session = { token: string; spaces: Space[] };
type Page = {
  result: Summary[];
  more?: boolean;
  mode?: string;
  reason?: string;
};
async function request<T>(
  token: string,
  method: string,
  args: object,
  signal?: AbortSignal,
): Promise<T> {
  const res = await fetch("/api/" + method, {
    method: "POST",
    signal,
    headers: {
      Authorization: "Bearer " + token,
      "Content-Type": "application/json",
    },
    body: JSON.stringify(args),
  });
  if (!res.ok) {
    const msg = await res.json().catch(() => null);
    throw Object.assign(
      new Error(
        res.status === 401
          ? "인증 토큰이 올바르지 않습니다."
          : msg || `요청 실패 (${res.status})`,
      ),
      { status: res.status },
    );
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
      Knowledge Studio
    </strong>
  );
}
function App() {
  const [session, set] = useState<Session | null>(null),
    [error, fail] = useState(""),
    [busy, wait] = useState(false);
  const [index, choose] = useState(0);
  if (session)
    return (
      <Workspace
        key={index}
        session={session}
        index={index}
        choose={choose}
        logout={() => {
          set(null);
          choose(0);
        }}
      />
    );
  return (
    <main className="login">
      <form
        onSubmit={async (e) => {
          e.preventDefault();
          const token = String(
            new FormData(e.currentTarget).get("token"),
          ).trim();
          wait(true);
          fail("");
          try {
            const spaces = await request<Space[]>(token, "spaces", {});
            if (!spaces.length)
              throw Error("접근 가능한 지식 공간이 없습니다.");
            set({ token, spaces });
          } catch (e) {
            fail((e as Error).message);
          } finally {
            wait(false);
          }
        }}
      >
        <Brand />
        <h1>지식 공간에 연결</h1>
        <p>Knowledge 서비스에서 발급한 토큰을 입력하세요.</p>
        <label htmlFor="token">접근 토큰</label>
        <input
          id="token"
          name="token"
          autoComplete="off"
          type="password"
          required
          placeholder="토큰 붙여넣기"
        />
        <button className="primary" type="submit" disabled={busy}>
          {busy ? "연결 중…" : "연결하기"}
        </button>
        {error && <p role="alert">{error}</p>}
        <small>
          토큰은 이 탭의 메모리에만 유지됩니다. HTTP 연결이므로 신뢰하는
          내부망에서만 사용하세요.
        </small>
      </form>
    </main>
  );
}
function Workspace({
  session,
  index,
  choose,
  logout,
}: {
  session: Session;
  index: number;
  choose: (i: number) => void;
  logout: () => void;
}) {
  const { token, spaces } = session,
    space = spaces[index],
    { name, writable } = space;
  const api = useMemo<Api>(
    () => (method, args) => request(token, method, { ...args, space: name }),
    [token, name],
  );
  const [epoch, bump] = useState(0),
    [online, status] = useState(true),
    [notice, notify] = useState("");
  const [page, show] = useState<Page>({ result: [] }),
    [query, type] = useState(""),
    [view, setView] = useState({
      query: "",
      offset: 0,
      deleted: false,
      mode: "local",
    });
  const [row, open] = useState<Row | null>(null),
    [root, setRoot] = useState<Summary | null>(null),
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
            token,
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
            [401, 403, 409].includes(Number(e.status))
          ) {
            notify("다시 로그인하세요.");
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
  }, [space, token, name]);
  useEffect(() => {
    let active = true;
    load(true);
    fail("");
    const { query, deleted, offset, mode } = view;
    api<Page>(
      query ? "search" : "browse",
      query ? { query, mode } : { deleted, offset },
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
      if (asRoot && root?.id !== id) setRoot(row);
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
        if (asRoot) setRoot(next);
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
    create(newRow);
    warn("");
  }
  const shared = { api, row, writable, onSelect: select, epoch };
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
        <span className="permission">
          {writable ? "편집 가능" : "읽기 전용"}
        </span>
        <span className={"live " + (online ? "" : "down")} role="status">
          {online ? "실시간 연결" : "연결 끊김"} <small>{notice}</small>
        </span>
        <button onClick={() => discard() && logout()}>로그아웃</button>
      </header>
      <main className="panes">
        <aside className="library">
          <div className="filters">
            <div className="heading">
              <h2>지식 목록</h2>
              <button
                id="new"
                className="primary"
                disabled={!writable}
                onClick={() => reset(true)}
              >
                ＋ 새 지식
              </button>
            </div>
            <form
              onSubmit={(e) => {
                e.preventDefault();
                setView({
                  ...view,
                  query: query.trim(),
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
            {view.query && (
              <small>
                ‘{view.query}’ 상위 {page.result.length}건{" "}
                {page.mode === "local" ? "· 로컬" : ""}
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
                className="result"
                aria-current={s.id === row?.id}
                key={s.id}
                onClick={() => select(s.id, false, true)}
                title={`${s.subject} → ${s.target}`}
              >
                <b>{s.subject}</b>
                <span>
                  {s.relation} → {s.target}
                </span>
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
          key={root?.id ?? "overview"}
          {...shared}
          root={root}
          writable={writable && !row?.deleted}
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
