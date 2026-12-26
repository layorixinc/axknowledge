#!/home/lordkeios/PROJECTS/axknowledge-service/.venv/bin/python
"""Incremental GameStudio -> knowledge graph sync through the MCP API (axk.run_session/axk.call).

Records come from import_studio.records(root) exactly as migrate.py imported them. Each record is
tracked by a logical key (subject, relation, file#chunk) in a local state file holding the claim id,
the revision and a hash of the content this tool last saw on the server. Changed records are
patched with knowledge_update, vanished ones are soft-deleted with knowledge_delete, returning ones
are restored with knowledge_restore. A claim whose server revision or content differs from the
state was changed by someone else and is never touched again.

  incremental.py ROOT --init            read-only check of the existing graph (no state written)
  incremental.py ROOT --init --apply    write the baseline state; never writes the graph
  incremental.py ROOT                   dry run: local plan only, no server calls
  incremental.py ROOT --apply           apply the plan

Output is a JSON summary of counts and file paths; record contents are never printed.
"""

from __future__ import annotations

import argparse
import asyncio
import fcntl
import hashlib
import json
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable

import axk
from graph import FIELDS, prepare
from import_studio import records, verify

SPACE = "gamestudio"
STATE_VERSION = 1
DEFAULT_STATE = Path(
    os.getenv("KG_HOME", Path.home() / ".local/share/axknowledge")
) / "incremental-state.json"
DEFAULT_MAX_DELETES = 100
DELETE_RATIO = 0.25
MAX_ERRORS = 10
CHUNK = re.compile(r"#(\d+)/\d+$")
SHA = re.compile(r"sha256=([0-9a-f]{16,64})")
EXTRACTOR = re.compile(r"extractor=(\S+)")
FIRST_EXTRACTOR = "import_studio/1"  # state entries written before extractors were recorded
SUSPICIOUS = re.compile(
    r"(?i)(?:sk-(?:or-)?[a-z0-9_-]{24,}|bearer\s+[a-z0-9_.-]{24,}|-----BEGIN [A-Z ]*PRIVATE KEY|[?&](?:token|x-amz-signature|access_token|api_key)=\S{8,}|AIza[\w-]{30,})"
)

LIVE, DELETED, USER = "live", "deleted", "user"


class SyncError(Exception):
    """Aborts the run before (or between) graph mutations."""


# ---------------------------------------------------------------------------
# Pure helpers


def logical_key(rec: dict) -> str:
    """Chunk count is not part of the identity so a growing file updates rather than replaces."""
    return "\0".join((rec["subject"], rec["relation"], CHUNK.sub(r"#\1", rec["target"])))


def file_of(rec: dict) -> str:
    return CHUNK.sub("", rec["target"])


def file_sha(rec: dict) -> str | None:
    m = SHA.search(rec["source"])
    return m.group(1) if m else None


def extractor_of(rec: dict) -> str | None:
    m = EXTRACTOR.search(rec["source"])
    return m.group(1) if m else None


def content_hash(rec: dict) -> str:
    return hashlib.sha256(
        json.dumps([rec[k] for k in FIELDS], ensure_ascii=False).encode()
    ).hexdigest()


def snapshot(root: Path, source: Callable[[Path], Iterable[dict]] = records) -> dict[str, dict]:
    """Extract every record or raise; a partial extraction must never reach the planner."""
    root = Path(root)
    if not root.is_dir():
        raise SyncError(f"root is not a directory: {root}")
    current: dict[str, dict] = {}
    for n, rec in enumerate(source(root)):
        problems = verify(rec)
        if problems:
            raise SyncError(f"invalid record {n}: {'; '.join(problems)}")
        if SUSPICIOUS.search(str(rec)):
            raise SyncError(f"sensitive content in record {n} ({file_of(rec)})")
        key = logical_key(rec)
        if key in current:
            raise SyncError(f"duplicate logical key in record {n} ({file_of(rec)})")
        current[key] = rec
    if not current:
        raise SyncError(f"no records extracted from {root}")
    return current


@dataclass
class Plan:
    adds: list[str] = field(default_factory=list)
    updates: list[str] = field(default_factory=list)
    deletes: list[str] = field(default_factory=list)
    revives: list[str] = field(default_factory=list)
    unchanged: int = 0
    user_owned: int = 0
    files: dict[str, list[str]] = field(default_factory=dict)

    @property
    def operations(self) -> int:
        return len(self.adds) + len(self.updates) + len(self.deletes) + len(self.revives)


def extractor_only(entries: dict[str, dict], current: dict[str, dict]) -> set[str]:
    """Files whose bytes are unchanged but were cut by a different extractor version.

    Re-splitting them would rewrite every part of every multi-part file (WO-03), so their
    existing records stay until the file itself changes.
    """
    old: dict[str, set] = {}
    for e in entries.values():
        if e["status"] != DELETED:
            old.setdefault(e["file"], set()).add((e.get("sha"), e.get("extractor", FIRST_EXTRACTOR)))
    new: dict[str, set] = {}
    for rec in current.values():
        new.setdefault(file_of(rec), set()).add((file_sha(rec), extractor_of(rec)))
    return {
        f for f in old.keys() & new.keys()
        if {s for s, _ in old[f]} == {s for s, _ in new[f]} and old[f] != new[f]
    }


def make_plan(entries: dict[str, dict], current: dict[str, dict]) -> Plan:
    plan = Plan()
    kept = extractor_only(entries, current)
    plan.unchanged += sum(file_of(r) in kept for r in current.values())
    current = {k: r for k, r in current.items() if file_of(r) not in kept}
    entries = {k: e for k, e in entries.items() if e["file"] not in kept}
    for key, rec in current.items():
        entry = entries.get(key)
        if entry is None:
            plan.adds.append(key)
        elif entry["status"] == USER:
            plan.user_owned += 1
        elif entry["status"] == DELETED:
            plan.revives.append(key)
        elif entry["hash"] == content_hash(rec):
            plan.unchanged += 1
        else:
            plan.updates.append(key)
    for key, entry in entries.items():
        if key not in current:
            if entry["status"] == LIVE:
                plan.deletes.append(key)
            elif entry["status"] == USER:
                plan.user_owned += 1
    old: dict[str, set] = {}
    for e in entries.values():
        if e["status"] != DELETED:
            old.setdefault(e["file"], set()).add(e.get("sha"))
    new: dict[str, set] = {}
    for rec in current.values():
        new.setdefault(file_of(rec), set()).add(file_sha(rec))
    plan.files = dict(
        added=sorted(new.keys() - old.keys()),
        removed=sorted(old.keys() - new.keys()),
        changed=sorted(f for f in new.keys() & old.keys() if new[f] != old[f]),
    )
    return plan


def check_deletes(plan: Plan, entries: dict[str, dict], max_deletes: int, allow_mass: bool) -> None:
    if allow_mass or not plan.deletes:
        return
    live = sum(e["status"] == LIVE for e in entries.values())
    n = len(plan.deletes)
    if n > max_deletes or (n > 5 and n > DELETE_RATIO * live):
        raise SyncError(
            f"refusing {n} deletions of {live} live records (limit {max_deletes}, ratio {DELETE_RATIO}); "
            "check the root, then rerun with --allow-mass-delete"
        )


# ---------------------------------------------------------------------------
# State


def load_state(path: Path) -> dict | None:
    if not path.exists():
        return None
    state = json.loads(path.read_text(encoding="utf-8"))
    if state.get("version") != STATE_VERSION or state.get("space") != SPACE:
        raise SyncError(f"unsupported state file {path}")
    return state


def save_state(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(state, fh, ensure_ascii=False, separators=(",", ":"))
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def entry_for(rec: dict, cid: str, revision: int, status: str, digest: str) -> dict:
    return dict(id=cid, rev=revision, status=status, hash=digest, file=file_of(rec), sha=file_sha(rec),
                extractor=extractor_of(rec))


# ---------------------------------------------------------------------------
# Remote


class Remote:
    """Thin knowledge_* wrapper over an MCP client from axk.run_session."""

    def __init__(self, client: Any, tools: list[Any]):
        self.client, self.tools = client, tools

    async def _call(self, tool: str, **arguments: Any) -> dict:
        return await axk.call(self.client, tool, dict(space=SPACE, **arguments), self.tools)

    async def read(self, cid: str) -> dict | None:
        try:
            row = await self._call("knowledge_read", id=cid, offset=0, length=12000)
        except axk.CliError as exc:
            if exc.exit_code == axk.EXIT_TOOL and "not found" in str(exc):
                return None
            raise
        if row.get("truncated"):
            raise SyncError(f"unexpected partial read of {cid}")
        return row

    async def write(self, rec: dict) -> dict:
        return await self._call("knowledge_write", **{k: rec[k] for k in FIELDS})

    async def update(self, cid: str, revision: int, patch: dict) -> dict:
        return await self._call("knowledge_update", id=cid, revision=revision, **patch)

    async def delete(self, cid: str, revision: int) -> dict:
        return await self._call("knowledge_delete", id=cid, revision=revision)

    async def restore(self, cid: str, revision: int, version: int) -> dict:
        return await self._call("knowledge_restore", id=cid, revision=revision, version=version)


def untouched(entry: dict, row: dict | None, deleted: bool) -> bool:
    """True when the server still holds exactly what this tool last saw."""
    return (
        row is not None
        and row["revision"] == entry["rev"]
        and bool(row["deleted"]) == deleted
        and content_hash(row) == entry["hash"]
    )


async def apply_plan(plan: Plan, state: dict, current: dict, remote: Any, persist: Callable[[], None]) -> dict:
    entries = state["entries"]
    done = dict(added=0, updated=0, deleted=0, revived=0, conflicts=0, user_deleted=0, errors=0)

    def surrender(key: str, row: dict | None) -> None:
        entry = entries[key]
        entry["status"] = USER
        if row is not None:
            entry.update(rev=row["revision"], hash=content_hash(row))
        done["conflicts"] += 1

    async def add(key: str) -> None:
        rec = current[key]
        row = await remote.write(rec)
        status = LIVE if not row["deleted"] and content_hash(row) == content_hash(rec) else USER
        # A tombstone or edited claim with this content id predates the state: never resurrect it.
        entries[key] = entry_for(rec, row["id"], row["revision"], status, content_hash(row))
        done["added" if status == LIVE else "user_deleted" if row["deleted"] else "conflicts"] += 1

    async def update(key: str) -> None:
        rec, entry = current[key], entries[key]
        row = await remote.read(entry["id"])
        if not untouched(entry, row, deleted=False):
            return surrender(key, row)
        patch = {k: rec[k] for k in FIELDS if row[k] != rec[k]}
        if patch:
            row = await remote.update(entry["id"], entry["rev"], patch)
        entries[key] = entry_for(rec, entry["id"], row["revision"], LIVE, content_hash(rec))
        done["updated"] += 1

    async def delete(key: str) -> None:
        entry = entries[key]
        row = await remote.read(entry["id"])
        if not untouched(entry, row, deleted=False):
            return surrender(key, row)
        row = await remote.delete(entry["id"], entry["rev"])
        entry.update(rev=row["revision"], status=DELETED)
        done["deleted"] += 1

    async def revive(key: str) -> None:
        rec, entry = current[key], entries[key]
        row = await remote.read(entry["id"])
        if not untouched(entry, row, deleted=True) or entry["rev"] < 2:
            return surrender(key, row)
        row = await remote.restore(entry["id"], entry["rev"], entry["rev"] - 1)
        patch = {k: rec[k] for k in FIELDS if row[k] != rec[k]}
        if patch:
            row = await remote.update(entry["id"], row["revision"], patch)
        entries[key] = entry_for(rec, entry["id"], row["revision"], LIVE, content_hash(rec))
        done["revived"] += 1

    for action, keys in ((delete, plan.deletes), (update, plan.updates), (revive, plan.revives), (add, plan.adds)):
        for key in keys:
            try:
                await action(key)
            except axk.CliError as exc:
                if exc.exit_code != axk.EXIT_TOOL:
                    raise
                done["errors"] += 1
                print(json.dumps({"error": str(exc), "file": entries.get(key, {}).get("file") or file_of(current[key])},
                                 ensure_ascii=False), file=sys.stderr, flush=True)
                if done["errors"] >= MAX_ERRORS:
                    raise SyncError(f"stopping after {MAX_ERRORS} tool errors") from None
            persist()
    return done


async def baseline(current: dict, remote: Any) -> tuple[dict, dict]:
    """Match extracted records to the ids migrate.py created. Read-only."""
    entries: dict[str, dict] = {}
    counts = dict(matched=0, user_modified=0, user_deleted=0, absent=0)
    for key, rec in current.items():
        cid = prepare(SPACE, rec)["id"]
        row = await remote.read(cid)
        if row is None:
            counts["absent"] += 1  # added (idempotently) by the first --apply run
            continue
        same = not row["deleted"] and content_hash(row) == content_hash(rec)
        entries[key] = entry_for(rec, cid, row["revision"], LIVE if same else USER, content_hash(row))
        counts["matched" if same else "user_deleted" if row["deleted"] else "user_modified"] += 1
    return entries, counts


# ---------------------------------------------------------------------------
# Orchestration


async def sync(
    root: Path,
    state_path: Path,
    *,
    apply: bool,
    init: bool = False,
    max_deletes: int = DEFAULT_MAX_DELETES,
    allow_mass_delete: bool = False,
    source: Callable[[Path], Iterable[dict]] = records,
    connect: Callable[[Callable[[Any], Any]], Any] | None = None,
) -> dict:
    """connect(action) runs action(remote) inside one server session and returns its result."""
    state = load_state(state_path)
    if init and state is not None:
        raise SyncError(f"state already exists: {state_path}")
    if not init and state is None:
        raise SyncError(f"no state at {state_path}; run --init first")
    if state is not None and Path(state["root"]).resolve() != root.resolve():
        raise SyncError("state belongs to a different root")
    current = snapshot(root, source)
    summary: dict[str, Any] = dict(root=str(root), state=str(state_path), apply=apply, records=len(current))

    if init:
        entries, counts = await connect(lambda remote: baseline(current, remote))
        summary["init"] = counts
        if apply:
            save_state(state_path, dict(version=STATE_VERSION, space=SPACE, root=str(root), entries=entries))
        return summary

    plan = make_plan(state["entries"], current)
    summary.update(
        plan=dict(add=len(plan.adds), update=len(plan.updates), delete=len(plan.deletes),
                  revive=len(plan.revives), unchanged=plan.unchanged, user_owned=plan.user_owned),
        files={k: dict(count=len(v), paths=v[:50]) for k, v in plan.files.items()},
    )
    check_deletes(plan, state["entries"], max_deletes, allow_mass_delete)
    if not apply or not plan.operations:
        return summary
    summary["applied"] = await connect(
        lambda remote: apply_plan(plan, state, current, remote, lambda: save_state(state_path, state))
    )
    save_state(state_path, state)
    return summary


def mcp_connect(url: str) -> Callable[[Callable[[Any], Any]], Any]:
    async def connect(action):
        async def session(client):
            return await action(Remote(client, await axk.list_all_tools(client)))

        return await axk.run_session(url, session)

    return connect


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("root", type=Path)
    p.add_argument("--apply", action="store_true", help="mutate (graph, or state with --init)")
    p.add_argument("--init", action="store_true", help="build the baseline from the existing graph")
    p.add_argument("--state", type=Path, default=DEFAULT_STATE)
    p.add_argument("--max-deletes", type=axk.nonneg_int, default=DEFAULT_MAX_DELETES)
    p.add_argument("--allow-mass-delete", action="store_true")
    args = p.parse_args(argv)
    state_path = args.state.expanduser().resolve()
    state_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    lock = open(state_path.with_name(state_path.name + ".lock"), "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return axk.fail("another incremental run holds the lock", 4)
    try:
        summary = asyncio.run(
            sync(args.root.expanduser().resolve(), state_path, apply=args.apply, init=args.init,
                 max_deletes=args.max_deletes, allow_mass_delete=args.allow_mass_delete,
                 connect=mcp_connect(os.environ.get("KG_URL") or axk.DEFAULT_URL))
        )
    except SyncError as exc:
        return axk.fail(str(exc), 2)
    except axk.CliError as exc:
        return axk.fail(str(exc), exc.exit_code)
    finally:
        lock.close()
    axk.emit(summary)
    return 1 if summary.get("applied", {}).get("errors") else 0


if __name__ == "__main__":
    sys.exit(main())
