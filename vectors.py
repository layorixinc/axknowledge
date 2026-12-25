from itertools import islice
import hashlib
import json
import sqlite3
from pathlib import Path
import numpy as np
from graph import CURRENT, claim_rows
from provider import MODEL, compact


def checked(vectors, count):
    data = np.asarray(vectors, dtype=np.float32)
    if data.shape != (count, 4096):
        raise ValueError("Unexpected embedding dimensions")
    norms = np.linalg.norm(data, axis=1, keepdims=True)
    if not np.all(np.isfinite(norms) & (norms > 0)):
        raise ValueError("Invalid embedding")
    return data / norms


class Index:
    def __init__(self, home):
        self.db = sqlite3.connect(home / "vectors.sqlite")
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS vectors(space TEXT,id TEXT,rev INTEGER,rel TEXT,model TEXT,vec BLOB,PRIMARY KEY(space,id))"
        )
        self.loaded = {}

    def reconcile(self, store, space, cache=None):
        current = {
            cid: rev
            for cid, rev in self.db.execute(
                "SELECT id,rev FROM vectors WHERE space=? AND model=?", (space, MODEL)
            )
        }
        todo = {}
        rows = claim_rows(
            store.graph(space),
            CURRENT + "RETURN c.id,v.rev" + (",v.body" if cache else ""),
        )
        with self.db:
            self.db.execute(
                "DELETE FROM vectors WHERE space=? AND model<>?", (space, MODEL)
            )
            batch = []
            for cid, rev, *body in rows:
                if current.pop(cid, None) != rev:
                    self.remove(space, cid)
                    todo[cid] = rev
                if cache:
                    batch.append((cid, rev, json.loads(body[0])))
                    if len(batch) == 64:
                        self.seed(space, batch, cache, todo)
                        batch = []
            if batch:
                self.seed(space, batch, cache, todo)
            for cid in current:
                self.remove(space, cid)
        return todo

    def seed(self, space, batch, cache, todo):
        payload = dict(
            model=MODEL,
            input=[compact(d) for _, _, d in batch],
            encoding_format="float",
        )
        filename = cache / (
            "d" + hashlib.sha256(json.dumps(payload).encode()).hexdigest() + ".npz"
        )
        if not filename.exists():
            return
        with np.load(filename, allow_pickle=False) as archive:
            matrix = checked(archive["x"], len(batch))
        for (cid, rev, d), v in zip(batch, matrix, strict=True):
            if cid in todo:
                self.put(space, cid, rev, d["relation"], v)
                todo.pop(cid)

    def remove(self, space, cid):
        self.db.execute("DELETE FROM vectors WHERE space=? AND id=?", (space, cid))
        self.loaded.pop(space, None)

    def put(self, space, cid, rev, rel, v):
        self.db.execute(
            "INSERT OR REPLACE INTO vectors VALUES(?,?,?,?,?,?)",
            (space, cid, rev, rel, MODEL, v.tobytes()),
        )
        self.loaded.pop(space, None)

    def top(self, space, query, relation, n):
        if space not in self.loaded:
            size = self.db.execute(
                "SELECT count(*) FROM vectors WHERE space=? AND model=?", (space, MODEL)
            ).fetchone()[0]
            mat = np.empty((size, 4096), dtype=np.float32)
            ids = []
            rels = []
            for i, (cid, rel, vec) in enumerate(
                self.db.execute(
                    "SELECT id,rel,vec FROM vectors WHERE space=? AND model=? ORDER BY id",
                    (space, MODEL),
                )
            ):
                ids.append(cid)
                rels.append(rel)
                mat[i] = np.frombuffer(vec, dtype=np.float32)
            self.loaded[space] = ids, rels, mat
        ids, rels, mat = self.loaded[space]
        scores = mat @ query
        matches = (
            (float(scores[i]), ids[i])
            for i in np.argsort(-scores, kind="stable")
            if not relation or rels[i] == relation
        )
        return list(islice(matches, n))


if __name__ == "__main__":
    from graph import Knowledge

    root = Path.home() / ".local/share/knowledge-service"
    index = Index(root)
    missing = index.reconcile(Knowledge(), "gamestudio", root / "s03-05")
    print(
        "Indexed,distinct IDs,vector bytes:",
        index.db.execute(
            "SELECT count(*),count(distinct id),sum(length(vec)) FROM vectors WHERE space='gamestudio'"
        ).fetchone(),
        "missing:",
        len(missing),
    )
    if missing:
        raise SystemExit("Cache incomplete; no API calls made")
