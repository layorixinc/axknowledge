"""Offline import: stop the writer first. Never writes the legacy graph."""

import argparse
import json
import re
from collections import Counter
from pathlib import Path

from graph import FIELDS, Knowledge, claim_rows, prepare
from import_studio import records


def legacy(db):
    g = db.select_graph("gamestudio")
    rows = g.ro_query("""MATCH (a)-[r:RELATES_TO]->(b),(e:Episodic) WHERE e.uuid=r.episodes[0]
                         RETURN a.name,r.name,b.name,r.fact,e.source_description ORDER BY r.uuid""").result_set
    assert (
        len(rows)
        == g.ro_query("MATCH ()-[r:RELATES_TO]->() RETURN count(r)").result_set[0][0]
        >= 182
    )
    for row in rows:
        yield dict(zip(FIELDS, row, strict=True))


def studies():
    for subject, target, fact in json.loads(
        Path(__file__).with_name("research.json").read_text()
    ):
        yield dict(
            subject=subject,
            relation="TestedWith" if subject != "범용 지식 서비스 선정" else "Decision",
            target=target,
            fact=fact,
            source="OMP:gamestudio:research-review:" + subject,
        )


def main(root, commit):
    store = Knowledge()
    groups = {"gamestudio": {}, "development": {}}
    counts = Counter()
    suspicious = re.compile(
        r"(?i)(?:sk-(?:or-)?[a-z0-9_-]{24,}|bearer\s+[a-z0-9_.-]{24,}|-----BEGIN [A-Z ]*PRIVATE KEY|[?&](?:token|x-amz-signature|access_token|api_key)=\S{8,}|AIza[\w-]{30,})"
    )
    for label, space, source in [
        ("legacy", "gamestudio", legacy(store.db)),
        ("studio", "gamestudio", records(root)),
        ("research", "development", studies()),
        *(
            (
                dataset,
                "research:benchmarks",
                json.loads(Path(__file__).with_name(dataset + ".json").read_text()),
            )
            for dataset in ("refs", "jev", "retrieval", "km")
        ),
    ]:
        for d in source:
            if suspicious.search(str(d)):
                raise ValueError(f"Sensitive content in {label} record {counts[label]}")
            item = prepare(space, d)
            groups.setdefault(space, {})[item["id"]] = item
            counts[label] += 1
    print("sources", dict(counts), flush=True)
    for space, items in groups.items():
        print(
            space,
            len(items),
            sum(len(i["body"].encode()) for i in items.values()),
            flush=True,
        )
        if not commit:
            continue
        store.create(space)
        g = store.graph(space)
        existing = {row[0] for row in claim_rows(g, "MATCH (c:Claim) RETURN c.id")}
        pending = [v for key, v in items.items() if key not in existing]
        for i in range(0, len(pending), 32):
            store.batch(space, pending[i : i + 32])
        actual = claim_rows(
            g,
            """MATCH (c:Claim)-[:HAS]->(v:Version {rev:1})-[:SUBJECT]->(a:Entity), (v)-[:OBJECT]->(b:Entity)
                             RETURN c.id,v.body,a.name,v.relation,b.name""",
        )
        verified = set()
        for cid, body, a, rel, b in actual:
            if cid not in items:
                continue
            item = items[cid]
            if cid in verified or [body, a, rel, b] != [
                item[k] for k in ("body", "subject", "relation", "target")
            ]:
                raise ValueError("Roundtrip mismatch: " + cid)
            verified.add(cid)
        if verified != items.keys():
            raise ValueError("Missing records: " + str(len(items) - len(verified)))
        print("added", len(pending), "verified", len(verified), flush=True)
    if commit:
        for space in ("personal", "common", "infrastructure", "ontology"):
            store.create(space)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("root", type=Path)
    p.add_argument("--commit", action="store_true")
    args = p.parse_args()
    main(args.root.resolve(), args.commit)
