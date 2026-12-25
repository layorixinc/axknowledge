"""Score local search against evaluation sets (WO-04, WO-09). Read-only; prints ids and ranks only.

--db-port is required (no production default). The graph is only read with ro_query and the
search index lives in memory for the duration of the run. This measures the FIRST search only;
answers an agent assembles with further searches and reads are scored elsewhere (WO-09 B).

A question file maps set names to lists of {q, spaces, gold?, evidence?, answerable?}. A result
is direct evidence when its id starts with a `gold` prefix or its own text contains every
`evidence` string (letters and digits only, case-insensitive). `answerable: false` questions
have no direct evidence; their rows only record what the first search returned.
"""

import argparse
import json
import os
import re
import statistics
import sys
import time
from pathlib import Path

from dedupe import group, text
from paging import page, size

EVAL = Path(__file__).with_name("eval")


def letters(value):
    return re.sub(r"[\W_]+", "", value.lower())


def direct(doc, item):
    gold = [g["id"] if isinstance(g, dict) else g for g in item.get("gold", [])]
    if any(doc["id"].startswith(g) for g in gold):
        return True
    needed = item.get("evidence")
    if not needed:
        return False
    body = text(doc)
    return all(letters(e) in body for e in needed)


def evaluate(store, questions, limit=5, budget=16000):
    rows = []
    for item in questions:
        start = time.perf_counter()
        found = store.search(item["spaces"], item["q"], limit)
        ms = (time.perf_counter() - start) * 1000
        ids = [d["id"] for d in found]
        ranks = [i for i, d in enumerate(found, 1) if direct(d, item)]
        sources = [d["source"] for d in found]
        rows.append(dict(
            q=item["q"], answerable=item.get("answerable", True), top=[cid[:8] for cid in ids],
            first=ranks[0] if ranks else None, top1=bool(ranks and ranks[0] == 1),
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
    scored = [r for r in rows if r["answerable"]]
    return dict(
        questions=len(rows), answerable=len(scored),
        top1=sum(r["top1"] for r in scored), top3=sum(r["top3"] for r in scored),
        top5=sum(r["top5"] for r in scored),
        median_ms=round(statistics.median(ms), 1), p95_ms=ms[max(0, round(0.95 * len(ms)) - 1)],
        max_bytes=max(r["bytes"] for r in rows), duplicates=sum(r["duplicates"] for r in rows),
        distinct=sum(r["distinct"] for r in rows), alternates=sum(r["alternates"] for r in rows),
        external_calls=0,
    )


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db-port", type=int, required=True)
    p.add_argument("--questions", type=Path, nargs="+",
                   default=[EVAL / "wo04-questions.json", EVAL / "wo09-public.json"])
    p.add_argument("--budget", type=int, default=16000, help="response byte budget (WO-09 baseline)")
    p.add_argument("--repeat", type=int, default=3, help="timing runs; ranks come from the first")
    a = p.parse_args(argv)
    os.environ["KG_DB_PORT"] = str(a.db_port)
    from graph import Knowledge

    store = Knowledge()
    report = {}
    for path in a.questions:
        for name, items in json.loads(path.read_text()).items():
            if not isinstance(items, list):
                continue
            runs = [evaluate(store, items, budget=a.budget) for _ in range(a.repeat)]
            rows = runs[0]
            for i, r in enumerate(rows):  # steady-state latency: median over repeats, index build excluded
                r["ms"] = statistics.median(run[i]["ms"] for run in runs[1:] or runs)
            report[name] = dict(totals=totals(rows), rows=rows)
    json.dump(report, sys.stdout, ensure_ascii=False, indent=1)
    print()


if __name__ == "__main__":
    main()
