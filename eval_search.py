"""WO-04: score local search against eval/wo04-questions.json. Read-only; prints ids and ranks only.

--db-port is required (no production default). The graph is only read with ro_query and the
search index lives in memory for the duration of the run.
"""

import argparse
import json
import os
import statistics
import sys
import time
from pathlib import Path

from dedupe import group
from paging import page, size


def evaluate(store, questions, limit=5, budget=12000):
    rows = []
    for item in questions:
        start = time.perf_counter()
        found = store.search(item["spaces"], item["q"], limit)
        ms = (time.perf_counter() - start) * 1000
        ids = [d["id"] for d in found]
        ranks = [i for i, cid in enumerate(ids, 1) if any(cid.startswith(g) for g in item["gold"])]
        sources = [d["source"] for d in found]
        rows.append(dict(
            q=item["q"], top=[cid[:8] for cid in ids], first=ranks[0] if ranks else None,
            top3=bool(ranks and ranks[0] <= 3), top5=bool(ranks), ms=round(ms, 1),
            bytes=size(page(found, 0, budget)) if found else 0,
            duplicates=len(sources) - len(set(sources)),
            # WO-05: same-content groups among the shown results, and the alternates they carry.
            distinct=len(group(found, limit)),
            alternates=sum(len(d.get("alternates", [])) for d in found),
        ))
    return rows


def totals(rows):
    ms = sorted(r["ms"] for r in rows)
    return dict(
        questions=len(rows), top5=sum(r["top5"] for r in rows), top3=sum(r["top3"] for r in rows),
        median_ms=round(statistics.median(ms), 1), p95_ms=ms[max(0, round(0.95 * len(ms)) - 1)],
        max_bytes=max(r["bytes"] for r in rows), duplicates=sum(r["duplicates"] for r in rows),
        distinct=sum(r["distinct"] for r in rows), alternates=sum(r["alternates"] for r in rows),
        external_calls=0,
    )


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db-port", type=int, required=True)
    p.add_argument("--questions", type=Path, default=Path(__file__).with_name("eval") / "wo04-questions.json")
    p.add_argument("--repeat", type=int, default=3, help="timing runs; ranks come from the first")
    a = p.parse_args(argv)
    os.environ["KG_DB_PORT"] = str(a.db_port)
    from graph import Knowledge

    store = Knowledge()
    sets = json.loads(a.questions.read_text())
    report = {}
    for name in ("public", "heldout"):
        runs = [evaluate(store, sets[name]) for _ in range(a.repeat)]
        rows = runs[0]
        for i, r in enumerate(rows):  # steady-state latency: median over repeats, index build excluded
            r["ms"] = statistics.median(run[i]["ms"] for run in runs[1:] or runs)
        report[name] = dict(totals=totals(rows), rows=rows)
    json.dump(report, sys.stdout, ensure_ascii=False, indent=1)
    print()


if __name__ == "__main__":
    main()
