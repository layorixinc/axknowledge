import {
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
} from "react";
import type { ChangeEvent, FormEvent } from "react";
import type { Api, Row } from "./types";
import { copyText } from "./copy";
import "./EditorPanel.css";

type FieldName = "subject" | "relation" | "target" | "fact" | "source";
type Fields = Record<FieldName, string>;

const FIELDS: { name: FieldName; label: string; multiline?: boolean }[] = [
  { name: "subject", label: "주체" },
  { name: "relation", label: "관계" },
  { name: "target", label: "대상" },
  { name: "fact", label: "사실", multiline: true },
  { name: "source", label: "출처" },
];

const EMPTY: Fields = {
  subject: "",
  relation: "",
  target: "",
  fact: "",
  source: "",
};

export interface EditorPanelProps {
  api: Api;
  row: Row | null;
  onSelect: (id: string) => void;
  onChanged: (id: string) => void;
  epoch: number;
  onDirty: (dirty: boolean) => void;
  onReload: () => void;
}

function fieldsOf(row: Row | null): Fields {
  if (!row) return { ...EMPTY };
  return {
    subject: row.subject,
    relation: row.relation,
    target: row.target,
    fact: row.fact,
    source: row.source,
  };
}

function sameFields(a: Fields, b: Fields): boolean {
  return FIELDS.every(({ name }) => a[name] === b[name]);
}

function message(err: unknown): string {
  return err instanceof Error ? err.message : String(err);
}

function formatTime(ts: string): string {
  const d = new Date(ts);
  return Number.isNaN(d.getTime()) ? ts : d.toLocaleString("ko-KR");
}

function actorText(row: Row): string {
  const a = row.actor;
  if (!a) return "알 수 없음";
  return [a.principal, a.ip, a.client, a.agent].filter(Boolean).join(" · ");
}

const OPERATION_LABEL: Record<string, string> = {
  write: "생성",
  create: "생성",
  update: "수정",
  delete: "삭제",
  restore: "복원",
};

export default function EditorPanel({
  api,
  row,
  onSelect,
  onChanged,
  epoch,
  onDirty,
  onReload,
}: EditorPanelProps) {
  const uid = useId();
  const creating = row === null;
  const baseline = useMemo(() => fieldsOf(row), [row]);
  const [draft, setDraft] = useState<Fields>(baseline);
  const [busy, setBusy] = useState(false);
  const [copied, setCopied] = useState<string | null>(null);
  useEffect(() => setCopied(null), [row?.id]);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [remote, setRemote] = useState<Row | null>(null);
  const [conflict, setConflict] = useState(false);
  const [history, setHistory] = useState<Row[] | null>(null);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [historyError, setHistoryError] = useState<string | null>(null);
  const [viewing, setViewing] = useState<Row | null>(null);

  const dirty = !sameFields(draft, baseline);
  const deleted = row?.deleted ?? false;
  const editable = !deleted && !busy;
  const missing = FIELDS.filter(({ name }) => draft[name].trim() === "");

  // Report dirty state to the parent.
  const dirtyRef = useRef(dirty);
  dirtyRef.current = dirty;
  useEffect(() => {
    onDirty(dirty);
  }, [dirty, onDirty]);

  const loadHistory = useCallback(async () => {
    if (!row) return;
    setHistoryError(null);
    try {
      const rows = await api<Row[]>("history", { id: row.id });
      setHistory([...rows].sort((a, b) => b.revision - a.revision));
    } catch (err) {
      setHistoryError(message(err));
    }
  }, [api, row]);

  useEffect(() => {
    if (historyOpen && history === null) void loadHistory();
  }, [historyOpen, history, loadHistory]);

  // Re-check the server copy whenever the space changes.
  const firstEpoch = useRef(true);
  useEffect(() => {
    if (firstEpoch.current) {
      firstEpoch.current = false;
      return;
    }
    if (!row) return;
    let cancelled = false;
    void (async () => {
      try {
        const latest = await api<Row>("read", { id: row.id });
        if (cancelled) return;
        if (
          latest.revision !== row.revision ||
          latest.deleted !== row.deleted
        ) {
          if (dirtyRef.current) {
            setRemote(latest);
          } else {
            onReload();
          }
        } else {
          setRemote(null);
        }
      } catch {
        // Row may have vanished from view; leave the draft untouched.
      }
      if (!cancelled && historyOpen) void loadHistory();
    })();
    return () => {
      cancelled = true;
    };
    // Only epoch drives rechecks; row identity is fixed per mount.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [epoch]);

  const setField = (name: FieldName, value: string) => {
    setDraft((d) => ({ ...d, [name]: value }));
    setNotice(null);
  };

  const fetchRemoteAfterConflict = async () => {
    if (!row) return;
    try {
      setRemote(await api<Row>("read", { id: row.id }));
    } catch (err) {
      setError(`서버 버전을 불러오지 못했습니다: ${message(err)}`);
    }
    setConflict(true);
  };

  const run = async (action: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await action();
    } catch (err) {
      if (
        typeof err === "object" &&
        err !== null &&
        "status" in err &&
        err.status === 409
      ) {
        setError(
          "다른 사용자가 먼저 변경했습니다. 서버 버전과 비교한 뒤 결정하세요.",
        );
        await fetchRemoteAfterConflict();
      } else {
        setError(message(err));
      }
    } finally {
      setBusy(false);
    }
  };

  const trimmed = (): Fields => {
    const out = { ...EMPTY };
    for (const { name } of FIELDS) out[name] = draft[name].trim();
    return out;
  };

  const save = (revision?: number) =>
    run(async () => {
      const fields = trimmed();
      if (creating) {
        const created = await api<Row>("write", fields);
        onDirty(false);
        onChanged(created.id);
      } else {
        const updated = await api<Row>("update", {
          ...fields,
          id: row.id,
          revision: revision ?? row.revision,
        });
        setRemote(null);
        setConflict(false);
        onDirty(false);
        onChanged(updated.id);
      }
    });

  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    if (!editable || missing.length > 0) return;
    if (!creating && !dirty) return;
    if (remote && remote.revision !== row?.revision) {
      setConflict(true);
      setError(
        "서버에 더 새로운 버전이 있습니다. 비교한 뒤 덮어쓰거나 다시 불러오세요.",
      );
      return;
    }
    void save();
  };

  const overwrite = () => {
    if (!remote) return;
    if (remote.deleted) {
      setError("서버에서 삭제된 항목입니다. 다시 불러온 뒤 복원하세요.");
      return;
    }
    if (
      !window.confirm(
        `서버 버전 r${remote.revision}을(를) 내 초안으로 덮어쓸까요?`,
      )
    )
      return;
    void save(remote.revision);
  };

  const reload = () => {
    if (
      dirty &&
      !window.confirm("저장하지 않은 초안을 버리고 서버 버전을 불러올까요?")
    )
      return;
    setDraft(baseline);
    setRemote(null);
    setConflict(false);
    setError(null);
    onDirty(false);
    onReload();
  };

  const discard = () => {
    if (!window.confirm("변경 내용을 버릴까요?")) return;
    setDraft(baseline);
    setError(null);
  };

  const remove = () => {
    if (!row || deleted) return;
    const extra = dirty ? "\n저장하지 않은 초안도 사라집니다." : "";
    if (
      !window.confirm(
        `"${row.subject} ${row.relation} ${row.target}" 항목을 삭제할까요?${extra}`,
      )
    )
      return;
    void run(async () => {
      const result = await api<Row>("delete", {
        id: row.id,
        revision: row.revision,
      });
      onDirty(false);
      onChanged(result.id ?? row.id);
    });
  };

  const restore = (version: Row) => {
    if (!row) return;
    const extra = dirty ? "\n저장하지 않은 초안은 사라집니다." : "";
    if (!window.confirm(`r${version.revision} 버전으로 복원할까요?${extra}`))
      return;
    void run(async () => {
      const result = await api<Row>("restore", {
        id: row.id,
        revision: row.revision,
        version: version.revision,
      });
      setViewing(null);
      setRemote(null);
      setConflict(false);
      onDirty(false);
      onChanged(result.id ?? row.id);
    });
  };

  const copyToDraft = (version: Row) => {
    if (dirty && !window.confirm("현재 초안을 이 버전의 내용으로 바꿀까요?"))
      return;
    setDraft(fieldsOf(version));
    setViewing(null);
    setNotice(
      `r${version.revision} 내용을 초안에 불러왔습니다. 저장해야 반영됩니다.`,
    );
  };

  const remoteNewer =
    remote !== null && row !== null && remote.revision !== row.revision;
  const showCompare = (conflict || remoteNewer) && remote !== null;

  return (
    <section className="ep-panel" aria-labelledby={`${uid}-title`}>
      <header className="ep-header">
        <h2 id={`${uid}-title`} className="ep-title">
          {creating ? "새 지식" : "지식 편집"}
        </h2>
        {row && (
          <span className="ep-meta">
            <code className="ep-id" data-testid="record-id" title="레코드 id (CLI·MCP의 --id)">
              {row.id}
            </code>{" "}
            · r{row.revision} · {formatTime(row.timestamp)}{" "}
            <button
              type="button"
              className="ep-copy"
              data-testid="copy-id"
              onClick={() => void copyText(row.id).then((ok) => setCopied(ok ? "복사됨" : "복사 실패"))}
            >
              ID 복사
            </button>{" "}
            {copied && (
              <small data-testid="copy-status" role="status">
                {copied}
              </small>
            )}
          </span>
        )}
        {dirty && <span className="ep-badge ep-badge-dirty">저장 안 됨</span>}
      </header>

      <div className="ep-body">
        {deleted && (
          <p className="ep-alert ep-alert-warn" role="status">
            삭제된 항목입니다. 기록에서 이전 버전을 복원할 수 있습니다.
          </p>
        )}
        {remoteNewer && !conflict && (
          <div
            className="ep-alert ep-alert-warn"
            role="status"
            data-conflict="remote"
          >
            <span>
              다른 곳에서 r{remote.revision}
              {remote.deleted ? "(삭제됨)" : ""}로 변경되었습니다. 초안은
              보존되어 있습니다.
            </span>
            <button type="button" onClick={() => setConflict(true)}>
              비교하기
            </button>
          </div>
        )}
        {error && (
          <p
            className="ep-alert ep-alert-error"
            role="alert"
            data-conflict={conflict ? "error" : undefined}
          >
            {error}
          </p>
        )}
        {notice && (
          <p className="ep-alert ep-alert-info" role="status">
            {notice}
          </p>
        )}

        {showCompare && remote && (
          <section
            className="ep-compare"
            aria-labelledby={`${uid}-cmp`}
            data-conflict="compare"
          >
            <h3 id={`${uid}-cmp`} className="ep-subtitle">
              충돌 비교 — 서버 r{remote.revision}
              {remote.deleted ? " (삭제됨)" : ""}
            </h3>
            <p className="ep-meta">
              {formatTime(remote.timestamp)} · {actorText(remote)}
            </p>
            <table className="ep-compare-table">
              <thead>
                <tr>
                  <th scope="col">항목</th>
                  <th scope="col">내 초안</th>
                  <th scope="col">서버</th>
                </tr>
              </thead>
              <tbody>
                {FIELDS.map(({ name, label }) => {
                  const differs = draft[name] !== remote[name];
                  return (
                    <tr key={name} className={differs ? "ep-diff" : undefined}>
                      <th scope="row">
                        {label}
                        {differs && <span className="ep-sr"> (다름)</span>}
                      </th>
                      <td>{draft[name]}</td>
                      <td>{remote[name]}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
            <div className="ep-actions">
              <button type="button" onClick={reload} disabled={busy}>
                서버 버전 불러오기
              </button>
              {!remote.deleted && (
                <button
                  type="button"
                  className="primary"
                  onClick={overwrite}
                  disabled={busy || missing.length > 0}
                >
                  내 초안으로 덮어쓰기
                </button>
              )}
              <button
                type="button"
                onClick={() => setConflict(false)}
                disabled={busy}
              >
                비교 닫기
              </button>
            </div>
          </section>
        )}

        <form
          className="ep-form"
          onSubmit={onSubmit}
          aria-busy={busy}
          noValidate
        >
          {FIELDS.map(({ name, label, multiline }) => {
            const id = `${uid}-${name}`;
            const invalid = draft[name].trim() === "" && (dirty || !creating);
            const common = {
              id,
              name,
              value: draft[name],
              required: true,
              disabled: !editable,
              readOnly: deleted,
              "aria-invalid": invalid || undefined,
              "aria-describedby": invalid ? `${id}-err` : undefined,
              onChange: (
                e: ChangeEvent<HTMLInputElement | HTMLTextAreaElement>,
              ) => setField(name, e.target.value),
            };
            return (
              <div className="ep-field" key={name}>
                <label htmlFor={id}>
                  {label}
                  <span aria-hidden="true" className="ep-req">
                    *
                  </span>
                </label>
                {multiline ? (
                  <textarea rows={5} {...common} />
                ) : (
                  <input type="text" {...common} />
                )}
                {invalid && (
                  <span id={`${id}-err`} className="ep-field-error">
                    {label}을(를) 입력하세요.
                  </span>
                )}
              </div>
            );
          })}

          {!deleted && (
            <div className="ep-actions">
              <button
                type="submit"
                className="primary"
                data-testid="save"
                disabled={busy || missing.length > 0 || (!creating && !dirty)}
              >
                {busy ? "처리 중…" : creating ? "생성" : "저장"}
              </button>
              {dirty && (
                <button type="button" onClick={discard} disabled={busy}>
                  변경 취소
                </button>
              )}
              {!creating && (
                <button
                  type="button"
                  className="danger"
                  data-testid="delete"
                  onClick={remove}
                  disabled={busy}
                >
                  삭제
                </button>
              )}
            </div>
          )}
        </form>

        {row && (
          <section className="ep-history" aria-labelledby={`${uid}-hist`}>
            <div className="ep-history-head">
              <h3 id={`${uid}-hist`} className="ep-subtitle">
                변경 기록
              </h3>
              <button
                type="button"
                data-testid="history"
                aria-expanded={historyOpen}
                aria-controls={`${uid}-hist-list`}
                onClick={() => setHistoryOpen((o) => !o)}
              >
                {historyOpen ? "접기" : "펼치기"}
              </button>
              {historyOpen && (
                <button
                  type="button"
                  onClick={() => void loadHistory()}
                  aria-label="변경 기록 새로고침"
                >
                  새로고침
                </button>
              )}
            </div>
            {historyOpen && (
              <div id={`${uid}-hist-list`}>
                {historyError && (
                  <p className="ep-alert ep-alert-error" role="alert">
                    {historyError}
                  </p>
                )}
                {history === null && !historyError && (
                  <p className="ep-meta">불러오는 중…</p>
                )}
                {history !== null && history.length === 0 && (
                  <p className="ep-meta">기록이 없습니다.</p>
                )}
                {history !== null && history.length > 0 && (
                  <ol className="ep-history-list">
                    {history.map((h) => {
                      const current = h.revision === row.revision;
                      const open = viewing?.revision === h.revision;
                      return (
                        <li
                          key={h.revision}
                          className={current ? "ep-history-current" : undefined}
                        >
                          <div className="ep-history-row">
                            <span className="ep-history-rev">
                              r{h.revision}
                            </span>
                            <span className="ep-badge">
                              {h.deleted
                                ? "삭제"
                                : (h.operation &&
                                    (OPERATION_LABEL[h.operation] ??
                                      h.operation)) ||
                                  "변경"}
                            </span>
                            {current && (
                              <span className="ep-badge ep-badge-current">
                                현재
                              </span>
                            )}
                            <time dateTime={h.timestamp} className="ep-meta">
                              {formatTime(h.timestamp)}
                            </time>
                          </div>
                          <div
                            className="ep-history-actor"
                            title={actorText(h)}
                          >
                            {actorText(h)}
                          </div>
                          <div className="ep-actions">
                            <button
                              type="button"
                              aria-expanded={open}
                              onClick={() => setViewing(open ? null : h)}
                              aria-label={`r${h.revision} 버전 ${open ? "닫기" : "보기"}`}
                            >
                              {open ? "닫기" : "보기"}
                            </button>
                            {!current && !h.deleted && (
                              <button
                                type="button"
                                data-testid={`restore-${h.revision}`}
                                onClick={() => restore(h)}
                                disabled={busy}
                                aria-label={`r${h.revision} 버전으로 복원`}
                              >
                                복원
                              </button>
                            )}
                          </div>
                          {open && (
                            <dl className="ep-version">
                              {FIELDS.map(({ name, label }) => (
                                <div key={name}>
                                  <dt>{label}</dt>
                                  <dd>{h[name] || "—"}</dd>
                                </div>
                              ))}
                              {!deleted && !h.deleted && (
                                <div className="ep-actions">
                                  <button
                                    type="button"
                                    onClick={() => copyToDraft(h)}
                                    disabled={busy}
                                  >
                                    초안으로 불러오기
                                  </button>
                                </div>
                              )}
                            </dl>
                          )}
                        </li>
                      );
                    })}
                  </ol>
                )}
              </div>
            )}
          </section>
        )}
      </div>
    </section>
  );
}
