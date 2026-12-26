import json
import os
import re
import sqlite3
import threading
from collections import defaultdict
from contextvars import ContextVar
from retrieval import (
    CAUSE_TEXT, PASSAGE, PREVIEW, asks_cause, candidates, expand, identifiers, matched_words, passage,
    query_words, rank, short, shorten, tokens,
)
from dedupe import group
from errors import Conflict, Deleted, NotFound
from relations import suggest
from segments import parse as parse_segment, source_file
import uuid
from datetime import UTC, datetime
from functools import wraps

from falkordb import FalkorDB

FIELDS = dict(subject=512, relation=100, target=512, fact=12000, source=2000)
SPACE = re.compile(r"[a-z][a-z0-9_-]{0,63}(?::[a-z0-9][a-z0-9_-]{0,63})?")
PREFIX = "knowledge:v1:"
actor = ContextVar("actor", default=None)
CURRENT = "MATCH (c:Claim)-[:HAS]->(v:Version) WHERE v.rev=c.rev AND NOT v.deleted "
# Index tokens are already split by `words()`; "." remains only inside versions such as 4.8.
FTS = (
    "CREATE VIRTUAL TABLE docs USING fts5(id UNINDEXED,rel UNINDEXED,title,body,source,"
    "tokenize=\"unicode61 tokenchars '.'\")"
)


def claim_rows(graph, query):
    """Scan a stable graph in pages below FalkorDB's result cap."""
    offset = 0
    while True:
        rows = graph.ro_query(
            query + " ORDER BY c.id SKIP $offset LIMIT 1000", {"offset": offset}
        ).result_set
        yield from rows
        if len(rows) < 1000:
            return
        offset += len(rows)


def name(value):
    if not SPACE.fullmatch(value):
        raise ValueError("Invalid space name")
    return PREFIX + value


def clean(field, value):
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > FIELDS[field]
        or "\x00" in value
    ):
        raise ValueError(f"{field}: expected 1..{FIELDS[field]} characters")
    if field != "fact" and any(ord(ch) < 32 for ch in value):
        raise ValueError(f"{field}: control character")
    return value


def prepare(space, values, key=None):
    record = {k: clean(k, values[k]) for k in FIELDS}
    body = json.dumps(record, ensure_ascii=False, separators=(",", ":"))
    return dict(
        id=str(uuid.uuid5(uuid.NAMESPACE_URL, name(space) + "/" + (key or body))),
        body=body,
        subject=record["subject"],
        target=record["target"],
        relation=record["relation"],
    )


def now():
    return datetime.now(UTC).isoformat()


def unpack(space, row):
    cid, rev, deleted, at, body = row
    return dict(
        space=space,
        id=cid,
        revision=rev,
        deleted=deleted,
        timestamp=at,
        **json.loads(body),
    )


def synchronized(fn):
    @wraps(fn)
    def run(self, space, *args, **kwargs):
        with self.locks[space]:
            return fn(self, space, *args, **kwargs)

    return run


def describe(d, present, asked, groups):
    """WO-09/WO-14: which asked words a result contains, and for a long record the passage where
    they gather."""
    d["matched"] = matched_words(asked, present, groups)
    d["unmatched"] = [w for w in asked if w not in d["matched"]]
    if len(d["fact"]) > PASSAGE:
        # Relaxing the long-record penalty by the same measure lost ranks (docs/WO-14).
        start, end, focus = passage(d["fact"], asked, groups)
        if end > PREVIEW and focus > 0:
            d["excerpt"] = dict(offset=start, text=d["fact"][start:end])


# One writer process. Each mutation is one Cypher statement. SQLite is a
# disposable, per-space search index, never an authority for graph contents.
class Knowledge:
    def __init__(self):
        self.db = FalkorDB(
            host="127.0.0.1",
            port=int(os.getenv("KG_DB_PORT", "16379")),
            socket_timeout=30,
        )
        self.locks = defaultdict(threading.RLock)
        self.indexes = {}
        self.pasts = {}

    def spaces(self):
        return sorted(
            k[len(PREFIX) :] for k in self.db.list_graphs() if k.startswith(PREFIX)
        )

    def graph(self, space):
        key = name(space)
        if space not in self.spaces():
            raise NotFound("Unknown space")
        return self.db.select_graph(key)

    @synchronized
    def create(self, space):
        g = self.db.select_graph(name(space))
        if space not in self.spaces():
            g.query("CREATE INDEX FOR (c:Claim) ON (c.id)")
            g.query("CREATE INDEX FOR (e:Entity) ON (e.name)")
        return {"space": space}

    @staticmethod
    def entry(cid, d):
        title = " ".join(d[k] for k in ("subject", "relation", "target"))
        return (
            cid,
            d["relation"],
            *(" ".join(tokens(t)) for t in (title, d["fact"], d["source"])),
        )

    @classmethod
    def insert(cls, idx, cid, d):
        idx.execute("INSERT INTO docs VALUES(?,?,?,?,?)", cls.entry(cid, d))
        seg = parse_segment(d["source"])
        if seg:
            idx.execute(
                "INSERT INTO segments VALUES(?,?,?,?)",
                (cid, seg["document"], seg["version"], seg["index"]),
            )
        file = source_file(d["source"])
        if file:
            idx.execute("INSERT INTO files VALUES(?,?)", (cid, file))

    def refresh(self, space, rows):
        # Any change can turn a current version into a past one; rebuild that index lazily.
        past = self.pasts.pop(space, None)
        if past:
            past[0].close()
        idx = self.indexes.get(space)
        if idx is None:
            return
        try:
            for cid, deleted, body in rows:
                idx.execute("DELETE FROM docs WHERE id=?", (cid,))
                idx.execute("DELETE FROM segments WHERE id=?", (cid,))
                idx.execute("DELETE FROM files WHERE id=?", (cid,))
                if not deleted:
                    self.insert(idx, cid, json.loads(body))
        except Exception:
            self.indexes.pop(space).close()
            raise

    def segment(self, space, row):
        """WO-03: position of a chunk record and its active neighbours in the same source version."""
        seg = parse_segment(row["source"])
        if not seg:
            return None
        with self.locks[space]:
            idx = self.index(space)

            def neighbour(i):
                found = idx.execute(
                    "SELECT id FROM segments WHERE document=? AND version=? AND idx=? ORDER BY id LIMIT 1",
                    (seg["document"], seg["version"], i),
                ).fetchone()
                return found[0] if found else None

            return dict(seg, previous=neighbour(seg["index"] - 1) if seg["index"] > 1 else None,
                        next=neighbour(seg["index"] + 1) if seg["index"] < seg["total"] else None)

    @synchronized
    def batch(self, space, items):
        g = self.graph(space)
        # Reimport never overwrites a user revision or resurrects a tombstone.
        rows = g.query(
            """UNWIND $items AS d
            MERGE (c:Claim {id:d.id}) ON CREATE SET c.rev=0
            WITH c,d WHERE c.rev=0 SET c.rev=1
            MERGE (a:Entity {name:d.subject}) MERGE (b:Entity {name:d.target})
            CREATE (c)-[:HAS]->(v:Version {rev:1, deleted:false, at:$at, body:d.body, relation:d.relation, actor:$actor, operation:'write',cid:d.id})
            CREATE (v)-[:SUBJECT]->(a) CREATE (v)-[:OBJECT]->(b)
            RETURN c.id""",
            {"items": items, "at": now(), "actor": json.dumps(actor.get())},
        ).result_set

        if space in self.indexes:
            added = {row[0] for row in rows}
            self.refresh(
                space, ((i["id"], False, i["body"]) for i in items if i["id"] in added)
            )
        return rows

    @synchronized
    def write(self, space, values):
        item = prepare(space, values)
        self.batch(space, [item])
        return self.read(space, item["id"])

    def read(self, space, cid, version=None):
        rows = (
            self.graph(space)
            .ro_query(
                """MATCH (c:Claim {id:$id})-[:HAS]->(v:Version)
            WHERE v.rev=CASE WHEN $version=0 THEN c.rev ELSE $version END
            RETURN c.id,v.rev,v.deleted,v.at,v.body""",
                {"id": cid, "version": version or 0},
            )
            .result_set
        )
        if not rows:
            raise NotFound("Record or revision not found")
        return unpack(space, rows[0])

    def history(self, space, cid):
        rows = (
            self.graph(space)
            .ro_query(
                """MATCH (c:Claim {id:$id})-[:HAS]->(v:Version)
            RETURN c.id,v.rev,v.deleted,v.at,v.body,v.actor,v.operation ORDER BY v.rev DESC""",
                {"id": cid},
            )
            .result_set
        )
        if not rows:
            raise NotFound("Record not found")
        return [dict(unpack(space, row[:5]), actor=json.loads(row[5] or "null"),
                     operation=row[6] or "legacy") for row in rows]

    @synchronized
    def audit(self, space, limit=50, offset=0):
        if not 1 <= limit <= 50 or not 0 <= offset <= 1000000:
            raise ValueError("Use limit 1..50 and offset 0..1000000")
        g = self.graph(space)
        rows = g.ro_query(
            """MATCH (e) WHERE e.operation IS NOT NULL
            RETURN e.cid,e.at,e.actor,e.operation,e.relation,e.rev,e.fromRev,e.target
            ORDER BY e.at DESC,e.cid,e.rev DESC,e.target,e.relation
            SKIP $offset LIMIT $limit""", dict(offset=offset, limit=limit)
        ).result_set
        events = []
        for cid, at, who, op, rel, rev, prior, target in rows:
            event = dict(id=cid, timestamp=at, actor=json.loads(who), operation=op, relation=rel)
            if rev:
                event["revision"] = rev
            if prior:
                event["from_revision"] = prior
            if target:
                event["target_id"] = target
            events.append(event)
        return events

    @synchronized
    def change(self, space, cid, revision, patch=None, *, delete=False, version=None):
        if version is not None and not 1 <= version <= revision:
            raise ValueError("Invalid version")
        data = self.read(space, cid, version)
        if data["deleted"]:
            raise Deleted("Deleted revision; restore a live version")
        if not (patch or delete or version):
            raise ValueError("No changes provided")
        item = prepare(space, {**data, **(patch or {})})
        rows = (
            self.graph(space)
            .query(
                """MATCH (c:Claim {id:$id}) WHERE c.rev=$expected
            MERGE (a:Entity {name:$subject}) MERGE (b:Entity {name:$target})
            SET c.rev=c.rev+1
            CREATE (c)-[:HAS]->(v:Version {rev:c.rev, deleted:$deleted, at:$at, body:$body, relation:$relation, actor:$actor, operation:$operation, fromRev:$fromRev, cid:$id})
            CREATE (v)-[:SUBJECT]->(a) CREATE (v)-[:OBJECT]->(b)
            RETURN c.id,v.rev,v.deleted,v.at,v.body""",
                dict(item, id=cid, expected=revision, deleted=delete, at=now(),
                     actor=json.dumps(actor.get()), fromRev=version or 0,
                     operation="delete" if delete else "restore" if version else "update"),
            )
            .result_set
        )
        if not rows:
            raise Conflict("Revision conflict; read current record first")
        self.refresh(space, [(cid, delete, item["body"])])
        return unpack(space, rows[0])

    @synchronized
    def link(self, space, cid, relation, target_id, remove=False):
        if cid == target_id:
            raise ValueError("Self link")
        args = dict(left=cid, right=target_id, rel=clean("relation", relation),
                    actor=json.dumps(actor.get()), op="unlink" if remove else "link", at=now())
        query = """MATCH (a:Claim {id:$left})-[:HAS]->(x:Version), (b:Claim {id:$right})-[:HAS]->(y:Version)
            WHERE a.rev=x.rev AND b.rev=y.rev AND NOT x.deleted AND NOT y.deleted """
        g = self.graph(space)
        edge = "MATCH (a)-[l:LINK {relation:$rel}]->(b) "
        # The space lock makes duplicate link requests idempotent, including the audit trail.
        created = remove or not g.ro_query(query + edge + "RETURN a.id", args).result_set
        if created:
            query += edge + "DELETE l " if remove else "CREATE (a)-[:LINK {relation:$rel}]->(b) "
            query += """CREATE (:Audit {cid:$left,target:$right,relation:$rel,actor:$actor,
                        at:$at,operation:$op}) RETURN a.id"""
            if not g.query(query, args).result_set:
                raise NotFound("Active records or link not found")
        return dict(
            space=space,
            id=cid,
            relation=relation,
            target_id=target_id,
            linked=not remove,
            created=bool(created and not remove),
        )

    @synchronized
    def neighbors(self, space, cid):
        if self.read(space, cid)["deleted"]:
            raise Deleted("Deleted record")
        g = self.graph(space)
        links = g.ro_query(
            """MATCH (a:Claim {id:$id})-[l:LINK]-(b:Claim)-[:HAS]->(y:Version)
            WHERE b.rev=y.rev AND NOT y.deleted
            RETURN startNode(l).id,l.relation,endNode(l).id ORDER BY l.relation,b.id""",
            {"id": cid},
        ).result_set
        shared = g.ro_query(
            """MATCH (a:Claim {id:$id})-[:HAS]->(x)-[:SUBJECT|OBJECT]->(e:Entity)<-[:SUBJECT|OBJECT]-(y)<-[:HAS]-(b:Claim)
            WHERE x.rev=a.rev AND b.rev=y.rev AND NOT y.deleted AND a.id<>b.id
            RETURN DISTINCT e.name,b.id,y.relation ORDER BY e.name,b.id LIMIT 100""",
            {"id": cid},
        ).result_set
        return {
            "links": [dict(id=a, relation=r, target_id=b) for a, r, b in links],
            "shared_entities": [dict(entity=e, id=b, relation=r) for e, b, r in shared],
        }

    def suggest_links(self, space, cid, limit=10):
        """WO-07: read-only relation candidates from sections of the same source document."""
        if not 1 <= limit <= 20:
            raise ValueError("Use limit 1..20")
        row = self.read(space, cid)
        if row["deleted"]:
            raise Deleted("Deleted record")
        file = source_file(row["source"])
        result = {k: row[k] for k in ("id", "revision", "source")} | dict(file=file, candidates=[])
        if not file:
            return result
        with self.locks[space]:
            ids = [r[0] for r in self.index(space).execute("SELECT id FROM files WHERE file=? AND id<>?", (file, cid))]
        if not ids:
            return result
        g = self.graph(space)
        siblings = [
            unpack(space, r)
            for r in g.ro_query(
                CURRENT + "AND c.id IN $ids RETURN c.id,v.rev,v.deleted,v.at,v.body", {"ids": ids}
            ).result_set
        ]
        linked = {
            (rel, target)
            for rel, target in g.ro_query(
                "MATCH (:Claim {id:$id})-[l:LINK]->(b:Claim) RETURN l.relation,b.id", {"id": cid}
            ).result_set
        }
        result["candidates"] = suggest(row, siblings, linked, limit)
        return result

    def past_index(self, space):
        """WO-09: search index of past (superseded, not deleted) versions of live records, built on
        first use and dropped on any change. Keys are "<id>@<revision>"."""
        if space not in self.pasts:
            idx = sqlite3.connect(":memory:", check_same_thread=False)
            idx.execute(FTS)
            rows = {}
            for cid, rev, at, body, current in self.graph(space).ro_query(
                """MATCH (c:Claim)-[:HAS]->(cur:Version), (c)-[:HAS]->(v:Version)
                WHERE cur.rev=c.rev AND NOT cur.deleted AND v.rev<c.rev AND NOT v.deleted
                RETURN c.id,v.rev,v.at,v.body,c.rev"""
            ).result_set:
                key = f"{cid}@{rev}"
                rows[key] = (cid, rev, at, body, current)
                idx.execute("INSERT INTO docs VALUES(?,?,?,?,?)", self.entry(key, json.loads(body)))
            self.pasts[space] = (idx, rows)
        return self.pasts[space]

    @staticmethod
    def _nearby(idx, seeds, reach=2):
        """Chunks of the same document version within `reach` of each seed chunk, mapped to the
        first (best-ranked) seed they neighbour."""
        found = {}
        for cid in seeds:
            row = idx.execute("SELECT document, version, idx FROM segments WHERE id=?", (cid,)).fetchone()
            if row:
                document, version, at = row
                for (other,) in idx.execute(
                    "SELECT id FROM segments WHERE document=? AND version=? AND idx BETWEEN ? AND ?",
                    (document, version, at - reach, at + reach),
                ):
                    if other not in seeds:
                        found.setdefault(other, cid)
        return found

    def index(self, space):
        if space not in self.indexes:
            idx = sqlite3.connect(":memory:", check_same_thread=False)
            idx.execute(FTS)
            idx.execute(
                "CREATE TABLE segments(id TEXT PRIMARY KEY, document TEXT, version TEXT, idx INTEGER)"
            )
            idx.execute("CREATE INDEX segment_order ON segments(document, version, idx)")
            idx.execute("CREATE TABLE files(id TEXT PRIMARY KEY, file TEXT)")
            idx.execute("CREATE INDEX file_members ON files(file)")
            for cid, raw in claim_rows(self.graph(space), CURRENT + "RETURN c.id,v.body"):
                self.insert(idx, cid, json.loads(raw))
            self.indexes[space] = idx
        return self.indexes[space]

    @staticmethod
    def _related(g, seeds, relation, *, shared=True):
        # Ignore high-degree archive folders and generic category hubs.
        rows = g.ro_query(
            """
            MATCH (a:Claim)-[:HAS]->(x:Version)-[:SUBJECT|OBJECT]->(e:Entity)
            WHERE $shared AND a.id IN $ids AND x.rev=a.rev AND NOT x.deleted AND indegree(e)<=24
            MATCH (e)<-[:SUBJECT|OBJECT]-(y:Version)<-[:HAS]-(b:Claim)
            WHERE b.id<>a.id AND y.rev=b.rev AND NOT y.deleted AND ($rel IS NULL OR y.relation=$rel)
            RETURN DISTINCT a.id,b.id,0.12 AS weight
            UNION ALL
            MATCH (a:Claim)-[:LINK]-(b:Claim)-[:HAS]->(y:Version)
            WHERE a.id IN $ids AND y.rev=b.rev AND NOT y.deleted AND ($rel IS NULL OR y.relation=$rel)
            RETURN DISTINCT a.id,b.id,0.35 AS weight
            """,
            {"ids": seeds, "rel": relation, "shared": shared},
        ).result_set
        scores = {}
        for src, dst, weight in rows:
            scores[dst] = scores.get(dst, 0) + weight / (1 + seeds.index(src))
        return dict(sorted(scores.items(), key=lambda pair: (-pair[1], pair[0]))[:24])

    @staticmethod
    def _asked(idx, query_list):
        """(asked words, index terms, rare identifiers) of a query for one space's index; the
        caller holds the space lock."""
        # FTS5's shadow table holds one row per record; count(*) on `docs` scans the index.
        total = idx.execute("SELECT count(*) FROM docs_docsize").fetchone()[0]

        def df(word):
            return idx.execute(
                "SELECT count(*) FROM docs WHERE docs MATCH ?", ('"' + word + '"',)
            ).fetchone()[0]

        # WO-12: whether "뼈가" is asked as "뼈" depends on the words this index knows.
        asked = list(dict.fromkeys(shorten(w, df) for w in query_list))
        terms = list(
            dict.fromkeys(t for w in asked for t in ([w] if short(w) else tokens(w, parts=False)))
        )
        return asked, terms, identifiers(asked, df, total)

    def annotate(self, query, docs):
        """WO-19: give rows found outside the local search (vector hits read by id) the evidence
        fields of local results, and return the (space, id) keys of rows lacking every rare
        identifier the query asks for in their space."""
        query_list = list(dict.fromkeys(query_words(query)))
        lacking = set()
        for space in dict.fromkeys(d["space"] for d in docs):
            _, groups = (
                expand(query)
                if space == "gamestudio" or space.startswith("project:")
                else (None, {})
            )
            with self.locks[space]:
                asked, _, codes = self._asked(self.index(space), query_list)
            for d in docs:
                if d["space"] != space:
                    continue
                present = set(tokens(" ".join(d[k] for k in FIELDS)))
                if "matched" not in d:
                    describe(d, present, asked, groups)
                if codes and not any(c in present for c in codes):
                    lacking.add((space, d["id"]))
        return lacking

    def search(self, spaces, query, limit=8, relation=None, revisions="current"):
        if len(query) > 400 or not 1 <= limit <= 50:
            raise ValueError("Expected searchable text (1..400 chars) and limit 1..50")
        if revisions not in ("current", "all"):
            raise ValueError("revisions must be current or all")
        query_list = list(dict.fromkeys(query_words(query)))
        if not any(True for w in query_list for _ in tokens(w)):
            raise ValueError("Expected searchable text (1..400 chars) and limit 1..50")
        cause = asks_cause(query)
        hits = []
        for space in dict.fromkeys(spaces):
            intent, groups = (
                expand(query)
                if space == "gamestudio" or space.startswith("project:")
                else (None, {})
            )
            # Serialize SQLite access with refresh, not ranking or network I/O.
            name(space)
            with self.locks[space]:
                idx = self.index(space)
                asked, terms, codes = self._asked(idx, query_list)
                priors, direct = candidates(idx, terms, groups, intent, relation, limit, codes)
                if revisions == "all":
                    pidx, past = self.past_index(space)
                    old, _ = candidates(pidx, terms, groups, intent, relation, limit, codes)
                    old = {key: (prior, past[key]) for key, prior in old.items()}
            if revisions == "all":
                for key, (prior, (cid, rev, at, body, current)) in old.items():
                    d = unpack(space, (cid, rev, False, at, body))
                    present = set(tokens(" ".join(d[k] for k in FIELDS)))
                    d["matched"] = matched_words(asked, present, groups)
                    d["unmatched"] = [w for w in asked if w not in d["matched"]]
                    d.update(superseded=True, current_revision=current)
                    # A current version that matches as well ranks ahead of its past text.
                    score = 0.9 * rank(d, present, terms, groups, intent, prior, cause, asked, codes)
                    d["score"] = round(score, 3)
                    hits.append((score, d))
            if not priors:
                continue
            g = self.graph(space)

            def fetch(ids):
                rows = g.ro_query(
                    CURRENT
                    + "AND c.id IN $ids RETURN c.id,v.rev,v.deleted,v.at,v.body",
                    {"ids": ids},
                ).result_set
                for row in rows:
                    d = unpack(space, row)
                    present = set(tokens(" ".join(d[k] for k in FIELDS)))
                    describe(d, present, asked, groups)
                    yield (
                        d["id"],
                        (
                            rank(
                                d,
                                present,
                                terms,
                                groups,
                                intent,
                                priors.get(d["id"], 0),
                                cause,
                                asked,
                                codes,
                            ),
                            d,
                        ),
                    )

            pool = dict(fetch(list(priors)))
            seeds = sorted(pool, key=lambda cid: (-pool[cid][0], cid))[:4]
            # Shared entities add recall for sparse results but displace stronger
            # matches on dense queries. Explicit links remain eligible in both.
            related = self._related(g, seeds, relation, shared=len(pool) < max(limit, 8))
            missing = [cid for cid in related if cid not in pool]
            if missing:
                pool.update(fetch(missing))
            nearby = {}
            if cause:
                # WO-12: a cause question meets the symptom first; the explanation often sits in
                # a neighbouring chunk of the same document without the symptom's words. A chunk
                # that states a cause next to a symptom seed ranks just below that seed.
                with self.locks[space]:
                    nearby = self._nearby(self.index(space), seeds)
                missing = [cid for cid in nearby if cid not in pool]
                if missing:
                    pool.update(fetch(missing))
                nearby = {
                    cid: 0.8 * pool[seed][0]
                    for cid, seed in nearby.items()
                    if cid in pool and CAUSE_TEXT.search(pool[cid][1]["fact"])
                }
            for cid, (score, d) in pool.items():
                # Keep direct evidence ahead of incidental one-hop matches.
                if cid not in direct and cid not in nearby and direct and not intent and len(terms) > 3:
                    score *= 0.45
                score = max(score, nearby.get(cid, 0))
                score += related.get(cid, 0)
                d["score"] = round(score, 3)
                hits.append((score, d))
        # WO-05: the same text in another form becomes an alternate of the better-ranked result.
        found = group([d for _, d in sorted(hits, key=lambda pair: (-pair[0], pair[1]["id"]))], limit)
        for d in found:
            seg = parse_segment(d["source"])
            if seg:
                d["segment"] = dict(index=seg["index"], total=seg["total"])
        return found
