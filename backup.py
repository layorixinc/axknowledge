"""Snapshot knowledge:v1 graphs and the vector index; prove them by isolated restore.

Only graphs named knowledge:v1:* and vectors.sqlite are read. Credentials, other
graphs and other keys never enter a snapshot. Restores refuse existing spaces.
"""

import argparse
import contextlib
import fcntl
import gzip
import hashlib
import itertools
import json
import os
import re
import secrets
import shutil
import sqlite3
import subprocess
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

from falkordb import FalkorDB

from graph import PREFIX, SPACE

FORMAT = 1
PAGE = 5000
BATCH = 256
FILES = ("graphs.json.gz", "vectors.sqlite")
HOME = Path(os.getenv("KG_HOME", Path.home() / ".local/share/axknowledge"))
PORT = int(os.getenv("KG_DB_PORT", "16379"))
VECTORS = (HOME / f"db-{PORT}" if "KG_DB_PORT" in os.environ else HOME) / "vectors.sqlite"
BACKUPS = Path(os.getenv("KG_BACKUP_DIR", Path.home() / ".local/share/axknowledge-backups"))
CONTAINER = os.getenv("KG_DB_CONTAINER", "gamestudio-gt-db")
NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")
SNAPSHOT = re.compile(r"knowledge-\d{8}T\d{12}Z")


class IntegrityError(Exception):
    pass


def dumps(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def identifier(value):
    if not isinstance(value, str) or not NAME.fullmatch(value):
        raise IntegrityError(f"Unsupported label, type or field: {value!r}")
    return value


def pages(g, query, params, page):
    offset = 0
    while True:
        rows = g.ro_query(
            f"{query} SKIP $offset LIMIT {int(page)}", {**params, "offset": offset}
        ).result_set
        yield from rows
        if len(rows) < page:
            return
        offset += len(rows)


def read_graph(g, page=PAGE):
    indexes = []
    for row in g.ro_query("CALL db.indexes()").result_set:
        label, types, kind = row[0], dict(row[2]), row[6]
        if kind not in ("NODE", "RELATIONSHIP") or any(
            list(t) != ["RANGE"] for t in types.values()
        ):
            raise IntegrityError(f"Unsupported index on {label}: {kind} {types}")
        indexes.append([kind, identifier(label), sorted(map(identifier, types))])
    nodes = [
        [nid, [identifier(x) for x in labels], dict(props)]
        for nid, labels, props in pages(
            g, "MATCH (n) RETURN id(n),labels(n),properties(n) ORDER BY id(n)", {}, page
        )
    ]
    edges = [
        [rid, src, identifier(kind), dict(props), dst]
        for rid, src, kind, props, dst in pages(
            g,
            "MATCH (a)-[r]->(b) RETURN id(r),id(a),type(r),properties(r),id(b) ORDER BY id(r)",
            {},
            page,
        )
    ]
    return {"indexes": sorted(indexes), "nodes": nodes, "edges": edges}


def export(db, page=PAGE, attempts=5):
    """Read every space until two complete passes agree (a consistent cut)."""
    previous = None
    for _ in range(attempts):
        current = {}
        for key in sorted(k for k in db.list_graphs() if k.startswith(PREFIX)):
            space = key[len(PREFIX) :]
            if not SPACE.fullmatch(space):
                raise IntegrityError(f"Invalid space name: {space!r}")
            current[space] = read_graph(db.select_graph(key), page)
        if current == previous:
            return current
        previous = current
    raise RuntimeError("Spaces kept changing during export; retry later")


def model(graph):
    """Validate one space's structure and return its claim-level view."""
    nodes = {}
    for nid, labels, props in graph["nodes"]:
        if nid in nodes:
            raise IntegrityError("Duplicate node id")
        nodes[nid] = (labels, props)
    out = {}
    for _, src, kind, props, dst in graph["edges"]:
        if src not in nodes or dst not in nodes:
            raise IntegrityError("Dangling relationship")
        out.setdefault(src, []).append((kind, dst, props))
    groups = {"Claim": {}, "Version": {}, "Entity": {}, "Audit": {}}
    for nid, (labels, props) in nodes.items():
        if len(labels) != 1 or labels[0] not in groups:
            raise IntegrityError(f"Unexpected node labels {labels}")
        groups[labels[0]][nid] = props
    claims, versions, entities, events = groups.values()
    for nid, event in events.items():
        if nid in out or event.get("operation") not in ("link", "unlink"):
            raise IntegrityError("Malformed relationship audit event")
    names = [p.get("name") for p in entities.values()]
    ids = [p.get("id") for p in claims.values()]
    if len(set(names)) != len(names) or len(set(ids)) != len(ids):
        raise IntegrityError("Duplicate entity name or claim id")
    view, used, links = {}, set(), []
    for nid, claim in claims.items():
        history = []
        for kind, dst, props in out.get(nid, []):
            if kind == "LINK" and dst in claims:
                links.append([claim["id"], props.get("relation"), claims[dst]["id"]])
            elif kind == "HAS" and dst in versions and dst not in used:
                used.add(dst)
                ends = sorted((k, d) for k, d, _ in out.get(dst, []))
                if [k for k, _ in ends] != ["OBJECT", "SUBJECT"] or not all(
                    d in entities for _, d in ends
                ):
                    raise IntegrityError(f"Version without subject/object in {claim['id']}")
                v = versions[dst]
                history.append(
                    [v["rev"], v["deleted"], v["at"], v["body"], v["relation"]]
                    + [entities[d]["name"] for _, d in reversed(ends)]
                )
            else:
                raise IntegrityError(f"Unexpected {kind} relationship from claim")
        history.sort()
        if [h[0] for h in history] != list(range(1, claim["rev"] + 1)):
            raise IntegrityError(f"Revision gap in {claim['id']}")
        view[claim["id"]] = history
    if used != versions.keys() or any(e in out for e in entities):
        raise IntegrityError("Orphan version or stray relationship")
    return {"claims": view, "links": sorted(links), "entities": sorted(names)}


def canonical(graph):
    """Hash of the graph independent of internal ids."""
    content = {nid: dumps([labels, props]) for nid, labels, props in graph["nodes"]}
    edges = sorted(
        dumps([content[s], kind, props, content[d]]) for _, s, kind, props, d in graph["edges"]
    )
    h = hashlib.sha256()
    for line in [dumps(graph["indexes"]), *sorted(content.values()), "", *edges]:
        h.update(line.encode() + b"\n")
    return h.hexdigest()


def stats(graph):
    view = model(graph)
    return dict(
        nodes=len(graph["nodes"]),
        edges=len(graph["edges"]),
        claims=len(view["claims"]),
        versions=sum(map(len, view["claims"].values())),
        entities=len(view["entities"]),
        links=len(view["links"]),
        sha256=canonical(graph),
    )


def ro(path):
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=60)


def copy_sqlite(src, dst):
    """Online-safe copy through the SQLite backup API; never writes the source."""
    if not src.is_file():
        raise FileNotFoundError(f"Missing vector index: {src}")
    source = ro(src)
    target = sqlite3.connect(dst)
    try:
        source.backup(target)
    finally:
        target.close()
        source.close()
    os.chmod(dst, 0o600)


def sqlite_check(path):
    db = ro(path)
    try:
        if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise IntegrityError("Vector index failed integrity_check")
        return dict(db.execute("SELECT space,count(*) FROM vectors GROUP BY space ORDER BY space"))
    except sqlite3.DatabaseError as error:
        raise IntegrityError(f"Vector index unreadable: {error}") from error
    finally:
        db.close()


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def private(path, flags):
    return os.open(path, flags, 0o600)


def fsync(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def create(db, vectors=VECTORS, root=BACKUPS, page=PAGE):
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(root, 0o700)
    if not vectors.is_file():
        raise FileNotFoundError(f"Missing vector index: {vectors}")
    if shutil.disk_usage(root).free < 2 * vectors.stat().st_size + (256 << 20):
        raise OSError("Not enough free space for a snapshot")
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    tmp = root / f".tmp-{stamp}"
    tmp.mkdir(mode=0o700)
    try:
        data = export(db, page)
        spaces = {space: stats(graph) for space, graph in data.items()}
        with (
            open(tmp / FILES[0], "xb", opener=private) as f,
            gzip.GzipFile(fileobj=f, mode="wb", mtime=0) as z,
        ):
            z.write(dumps({"format": FORMAT, "graphs": data}).encode())
        copy_sqlite(vectors, tmp / FILES[1])
        manifest = dict(
            format=FORMAT,
            created=datetime.now(UTC).isoformat(),
            spaces=spaces,
            vectors=sqlite_check(tmp / FILES[1]),
            files={n: dict(sha256=sha256(tmp / n), bytes=(tmp / n).stat().st_size) for n in FILES},
        )
        with open(tmp / "manifest.json", "x", opener=private) as f:
            f.write(json.dumps(manifest, indent=1, sort_keys=True))
        for n in (*FILES, "manifest.json", "."):
            fsync(tmp / n)
        final = root / f"knowledge-{stamp}"
        os.rename(tmp, final)
        fsync(root)
        return final
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise


def verify(path):
    """Check hashes, structure and counts; return (manifest, graphs)."""
    try:
        manifest = json.loads((path / "manifest.json").read_text())
    except (OSError, ValueError) as error:
        raise IntegrityError(f"Unreadable manifest: {error}") from error
    if manifest.get("format") != FORMAT or set(manifest.get("files", {})) != set(FILES):
        raise IntegrityError("Unsupported snapshot format")
    for n, meta in manifest["files"].items():
        f = path / n
        if not f.is_file() or f.stat().st_size != meta["bytes"] or sha256(f) != meta["sha256"]:
            raise IntegrityError(f"Checksum mismatch: {n}")
    try:
        payload = json.loads(gzip.decompress((path / FILES[0]).read_bytes()))
    except (OSError, ValueError) as error:
        raise IntegrityError(f"Unreadable graphs: {error}") from error
    if payload.get("format") != FORMAT:
        raise IntegrityError("Unsupported graph format")
    data = payload["graphs"]
    if {s: stats(g) for s, g in data.items()} != manifest["spaces"]:
        raise IntegrityError("Graph contents differ from manifest")
    if sqlite_check(path / FILES[1]) != manifest["vectors"]:
        raise IntegrityError("Vector rows differ from manifest")
    return manifest, data


def load_graph(g, graph, batch=BATCH):
    g.query("RETURN 1")  # creates the key, so empty spaces survive
    for kind, label, fields in graph["indexes"]:
        pattern = f"(n:{identifier(label)})" if kind == "NODE" else f"()-[n:{identifier(label)}]-()"
        g.query(f"CREATE INDEX FOR {pattern} ON ({','.join('n.' + identifier(f) for f in fields)})")
    ids, groups = {}, {}
    for nid, labels, props in graph["nodes"]:
        groups.setdefault(tuple(labels), []).append({"k": nid, "p": props})
    for labels, items in groups.items():
        tag = "".join(":" + identifier(x) for x in labels)
        for i in range(0, len(items), batch):
            ids.update(
                g.query(
                    f"UNWIND $rows AS r CREATE (n{tag}) SET n=r.p RETURN r.k,id(n)",
                    {"rows": items[i : i + batch]},
                ).result_set
            )
    groups = {}
    for _, src, kind, props, dst in graph["edges"]:
        groups.setdefault(kind, []).append({"a": ids[src], "b": ids[dst], "p": props})
    for kind, items in groups.items():
        for i in range(0, len(items), batch):
            chunk = items[i : i + batch]
            made = g.query(
                f"""UNWIND $rows AS r MATCH (a) WHERE id(a)=r.a MATCH (b) WHERE id(b)=r.b
                CREATE (a)-[e:{identifier(kind)}]->(b) SET e=r.p RETURN count(e)""",
                {"rows": chunk},
            ).result_set[0][0]
            if made != len(chunk):
                raise IntegrityError(f"Created {made}/{len(chunk)} {kind} relationships")


def restore(db, data, spaces=None, batch=BATCH):
    """Restore into absent spaces only, then prove each by re-reading it."""
    chosen = sorted(data) if spaces is None else sorted(set(spaces))
    unknown = [s for s in chosen if s not in data]
    if unknown:
        raise ValueError(f"Spaces not in snapshot: {unknown}")
    existing = set(db.list_graphs())
    clash = [s for s in chosen if PREFIX + s in existing]
    if clash:
        raise ValueError(f"Target already has spaces {clash}; refusing to overwrite")
    created = []
    try:
        for space in chosen:
            g = db.select_graph(PREFIX + space)
            created.append(g)
            load_graph(g, data[space], batch)
            if canonical(read_graph(g)) != canonical(data[space]):
                raise IntegrityError(f"Restored {space} differs from snapshot")
    except BaseException:
        for g in created:
            with contextlib.suppress(Exception):
                g.delete()
        raise
    return chosen


def docker(*args):
    return subprocess.run(
        ["docker", *args], check=True, capture_output=True, text=True, timeout=300
    ).stdout.strip()


@contextlib.contextmanager
def ephemeral(image=None, timeout=90):
    """Throwaway FalkorDB from the production image; nothing is mounted."""
    image = image or os.getenv("KG_BACKUP_IMAGE") or docker("inspect", "-f", "{{.Image}}", CONTAINER)
    name = "axk-restore-check-" + secrets.token_hex(4)
    docker(
        "run", "-d", "--rm", "--name", name, "--label", "axknowledge-backup=verify",
        "-p", "127.0.0.1::6379", "--memory", "4g", "--pids-limit", "512", image,
    )
    try:
        port = int(docker("port", name, "6379/tcp").splitlines()[0].rsplit(":", 1)[1])
        if port == PORT:
            raise RuntimeError("Ephemeral database collides with the source port")
        deadline = time.monotonic() + timeout
        while True:
            try:
                db = FalkorDB(host="127.0.0.1", port=port, socket_timeout=120)
                db.connection.ping()
                break
            except Exception:
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.5)
        yield db, port
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=120)


def knowledge(port):
    """The service's own Knowledge class bound to another database port."""
    from graph import Knowledge

    old = os.environ.get("KG_DB_PORT")
    os.environ["KG_DB_PORT"] = str(port)
    try:
        return Knowledge()
    finally:
        if old is None:
            os.environ.pop("KG_DB_PORT")
        else:
            os.environ["KG_DB_PORT"] = old


def exercise(port, data, sample=50):
    """Read restored claims back through the service's own Knowledge class."""
    store = knowledge(port)
    if store.spaces() != sorted(data):
        raise IntegrityError("Restored space list differs")
    for space, graph in data.items():
        view = model(graph)
        active = {cid for cid, h in view["claims"].items() if not h[-1][1]}
        linked = sorted({x for a, _, b in view["links"] for x in (a, b)} & active)
        for cid in dict.fromkeys(itertools.chain(sorted(view["claims"])[:sample], linked[:sample])):
            got = [
                [d["revision"], d["deleted"], d["timestamp"], d["relation"], d["subject"], d["target"]]
                for d in reversed(store.history(space, cid))
            ]
            want = [[r, dl, at, rel, json.loads(body)["subject"], json.loads(body)["target"]]
                    for r, dl, at, body, rel, *_ in view["claims"][cid]]
            if got != want:
                raise IntegrityError(f"History mismatch {space}/{cid}")
        for cid in linked[:sample]:
            got = sorted([d["id"], d["relation"], d["target_id"]] for d in store.neighbors(space, cid)["links"])
            want = sorted(x for x in view["links"] if cid in (x[0], x[2]) and {x[0], x[2]} <= active)
            if got != want:
                raise IntegrityError(f"Link mismatch {space}/{cid}")


def verify_restore(path, image=None):
    manifest, data = verify(path)
    with ephemeral(image) as (db, port):
        restore(db, data)
        exercise(port, data)
    with tempfile.TemporaryDirectory(prefix="axk-restore-") as tmp:
        copy_sqlite(path / FILES[1], Path(tmp) / FILES[1])
        if sqlite_check(Path(tmp) / FILES[1]) != manifest["vectors"]:
            raise IntegrityError("Restored vector index differs")
    record = dict(at=datetime.now(UTC).isoformat(), spaces=len(data))
    with open(path / "verified.json", "w", opener=private) as f:
        f.write(json.dumps(record))
    return record


def snapshots(root):
    if not root.is_dir():
        return []
    return sorted(p for p in root.iterdir() if p.is_dir() and SNAPSHOT.fullmatch(p.name))


def prune(root=BACKUPS, keep=7):
    """Keep the newest `keep` snapshots and always the newest verified one."""
    if keep < 1:
        raise ValueError("keep must be >= 1")
    snaps = snapshots(root)
    verified = [p for p in snaps if (p / "verified.json").is_file()]
    protect = set(snaps[-keep:]) | set(verified[-1:])
    removed = [p for p in snaps if p not in protect]
    for p in [*removed, *root.glob(".tmp-*")]:
        shutil.rmtree(p)
    return removed


@contextlib.contextmanager
def locked(root):
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(root / ".lock", "a", opener=private) as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("Another backup is running") from None
        yield


def source():
    return FalkorDB(host="127.0.0.1", port=PORT, socket_timeout=120)


def report(path, manifest):
    totals = {k: sum(s[k] for s in manifest["spaces"].values()) for k in ("claims", "versions", "links")}
    print(json.dumps(dict(snapshot=path.name, spaces=len(manifest["spaces"]), **totals,
                          vectors=sum(manifest["vectors"].values()))), flush=True)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--dir", type=Path, default=BACKUPS)
    sub = p.add_subparsers(dest="cmd", required=True)
    run = sub.add_parser("run", help="create, check, verify by isolated restore, prune")
    run.add_argument("--keep", type=int, default=7)
    sub.add_parser("create")
    sub.add_parser("list")
    prn = sub.add_parser("prune")
    prn.add_argument("--keep", type=int, default=7)
    for cmd in ("check", "verify-restore"):
        sub.add_parser(cmd).add_argument("snapshot", type=Path)
    rst = sub.add_parser("restore", help="restore into absent spaces of an explicit database")
    rst.add_argument("snapshot", type=Path)
    rst.add_argument("--port", type=int, required=True)
    rst.add_argument("--space", action="append")
    rst.add_argument("--vectors-to", type=Path)
    a = p.parse_args(argv)
    os.umask(0o077)
    if a.cmd in ("run", "create"):
        with locked(a.dir):
            path = create(source(), root=a.dir)
            manifest, _ = verify(path)
            report(path, manifest)
            if a.cmd == "run":
                verify_restore(path)
                print(json.dumps(dict(verified=path.name, pruned=[x.name for x in prune(a.dir, a.keep)])))
    elif a.cmd == "list":
        for path in snapshots(a.dir):
            print(path.name, "verified" if (path / "verified.json").is_file() else "unverified")
    elif a.cmd == "prune":
        with locked(a.dir):
            print(json.dumps([x.name for x in prune(a.dir, a.keep)]))
    elif a.cmd == "check":
        report(a.snapshot, verify(a.snapshot)[0])
    elif a.cmd == "verify-restore":
        print(json.dumps(verify_restore(a.snapshot)))
    else:
        manifest, data = verify(a.snapshot)
        if a.vectors_to and a.vectors_to.exists():
            raise SystemExit(f"{a.vectors_to} exists; refusing to overwrite")
        db = FalkorDB(host="127.0.0.1", port=a.port, socket_timeout=120)
        print(json.dumps({"restored": restore(db, data, a.space)}))
        if a.vectors_to:
            copy_sqlite(a.snapshot / FILES[1], a.vectors_to)
            sqlite_check(a.vectors_to)
            print(json.dumps({"vectors": str(a.vectors_to)}))


if __name__ == "__main__":
    main()
