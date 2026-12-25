"""Score local search against evaluation sets (WO-04, WO-09). Read-only; prints ids and ranks only.

--db-port is required (no production default). The graph is only read with ro_query and the
search index lives in memory for the duration of the run. This measures the FIRST search only;
answers an agent assembles with further searches and reads are scored elsewhere (WO-09 B).

Relevance is binary: search should rank relevant records high and score them apart from the rest;
judging completeness or version is left to the consumer. A question file maps set names to lists
of {q, spaces, gold?, evidence?, answerable?}. A result is relevant when its id starts with a
`gold` prefix or its own text contains every `evidence` string (letters and digits only,
case-insensitive). Unlabelled results count as not relevant, so separation figures are a lower
bound. `answerable: false` questions have no relevant record; their top score and word coverage
show whether a consumer could tell "nothing relevant" apart.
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


def coverage(doc):
    asked = len(doc["matched"]) + len(doc["unmatched"])
    return len(doc["matched"]) / asked if asked else 0.0


def auc(pairs):
    """P(relevant score > other score) over (value, relevant) pairs; ties count half."""
    pos = [v for v, r in pairs if r]
    neg = [v for v, r in pairs if not r]
    if not pos or not neg:
        return None
    wins = sum((p > n) + 0.5 * (p == n) for p in pos for n in neg)
    return round(wins / (len(pos) * len(neg)), 3)


def evaluate(store, questions, limit=5, depth=10, budget=16000):
    """Ranks come from a `limit` search (the WO-04 baseline condition); recall@depth and score
    separation from a separate `depth` search, because the candidate pool grows with the limit."""
    rows = []
    for item in questions:
        start = time.perf_counter()
        found = store.search(item["spaces"], item["q"], limit)
        ms = (time.perf_counter() - start) * 1000
        deep = store.search(item["spaces"], item["q"], depth)
        ranks = [i for i, d in enumerate(found, 1) if direct(d, item)]
        first = ranks[0] if ranks else None
        relevant = [direct(d, item) for d in deep]
        shown = page(found, 0, budget - 256)["result"] if found else []
        sources = [d["source"] for d in found]
        rows.append(dict(
            q=item["q"], answerable=item.get("answerable", True), top=[d["id"][:8] for d in found],
            first=first, top1=first == 1, top3=bool(first and first <= 3), top5=bool(first),
            topdeep=any(relevant), rr=round(1 / first, 3) if first else 0.0,
            # A consumer can only judge what the first MCP page shows.
            delivered=any(direct(d, item) for d in shown), shown=len(shown),
            scores=[d["score"] for d in deep], coverages=[round(coverage(d), 3) for d in deep],
            relevant=relevant, ms=round(ms, 1), bytes=size(page(found, 0, budget)) if found else 0,
            duplicates=len(sources) - len(set(sources)),
            # WO-05: same-content groups among the shown results, and the alternates they carry.
            distinct=len(group(found, limit)),
            alternates=sum(len(d.get("alternates", [])) for d in found),
        ))
    return rows


def totals(rows):
    ms = sorted(r["ms"] for r in rows)
    scored = [r for r in rows if r["answerable"]]
    none = [r for r in rows if not r["answerable"]]
    labelled = [(v, ok) for r in scored for v, ok in zip(r["scores"], r["relevant"])]
    covered = [(v, ok) for r in scored for v, ok in zip(r["coverages"], r["relevant"])]
    return dict(
        questions=len(rows), answerable=len(scored),
        top1=sum(r["top1"] for r in scored), top3=sum(r["top3"] for r in scored),
        top5=sum(r["top5"] for r in scored), top10=sum(r["topdeep"] for r in scored),
        mrr=round(sum(r["rr"] for r in scored) / len(scored), 3) if scored else None,
        delivered=sum(r["delivered"] for r in scored),
        # Separation of relevant vs other results in the deep search, by score and by word coverage.
        auc_score=auc(labelled), auc_coverage=auc(covered),
        # "Nothing relevant" signal: best result of unanswerable vs answerable questions.
        top_score_answerable=sorted(r["scores"][0] for r in scored if r["scores"]),
        top_score_unanswerable=[r["scores"][0] if r["scores"] else None for r in none],
        top_coverage_unanswerable=[r["coverages"][0] if r["coverages"] else None for r in none],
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
