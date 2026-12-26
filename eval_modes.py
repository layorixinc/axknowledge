"""WO-15 (WO-09 F): compare local, hybrid and auto search on the evaluation sets.

Runs the production `Engine` in this process against the FalkorDB at --db-port, reading only.
The vector index is a temporary copy of --vectors, so the live file is never opened for
writing. hybrid/auto call OpenRouter (paid) for questions in external spaces; every request's
`usage.cost` is recorded.

    KG_DB_PORT=16379 .venv/bin/python eval_modes.py --db-port 16379 \
        --vectors ~/.local/share/knowledge-service/vectors.sqlite > /tmp/modes.json
"""

import argparse
import asyncio
import json
import os
import shutil
import statistics
import sys
import tempfile
import time
from pathlib import Path

from eval_search import EVAL, gold_hit

SETS = [EVAL / "wo04-questions.json", EVAL / "wo09-public.json", EVAL / "wo09-independent.json"]


def summarize(rows):
    """Ranks over answerable questions; an empty result there is a wrong abstention (and a miss).
    On unanswerable questions an empty result is the right abstention."""
    scored = [r for r in rows if r["answerable"]]
    none = [r for r in rows if not r["answerable"]]
    ms = sorted(r["ms"] for r in rows)
    fallback = {}
    for r in rows:
        if r["reason"]:
            fallback[r["reason"]] = fallback.get(r["reason"], 0) + 1
    return dict(
        answerable=len(scored), unanswerable=len(none),
        top1=sum(r["first"] == 1 for r in scored),
        top3=sum(bool(r["first"]) and r["first"] <= 3 for r in scored),
        top5=sum(bool(r["first"]) for r in scored),
        mrr=round(sum(1 / r["first"] for r in scored if r["first"]) / len(scored), 3) if scored else None,
        abstain_right=sum(r["empty"] for r in none),
        abstain_wrong=sum(r["empty"] for r in scored),
        external=sum(r["mode"] != "local" for r in rows),
        fallback=fallback,
        median_ms=round(statistics.median(ms), 1) if ms else None,
        p95_ms=ms[max(0, round(0.95 * len(ms)) - 1)] if ms else None,
        cost=round(sum(r["cost"] for r in rows), 6),
    )


async def run(a):
    from graph import Knowledge
    from hybrid import Engine
    from provider import Provider

    class Metered(Provider):
        cost = 0.0
        calls = 0

        async def request(self, endpoint, payload):
            data = await super().request(endpoint, payload)
            Metered.calls += 1
            Metered.cost += float((data.get("usage") or {}).get("cost") or 0)
            return data

    with tempfile.TemporaryDirectory(prefix="wo15-") as home:
        shutil.copy(a.vectors.expanduser(), Path(home) / "vectors.sqlite")
        store = Knowledge()
        engine = Engine(store, Path(home), set(a.external), Metered())
        report = {}
        try:
            for path in a.questions:
                for name, items in json.loads(path.read_text()).items():
                    if not isinstance(items, list):
                        continue
                    for mode in a.modes:
                        rows = []
                        for item in items:
                            before = Metered.cost
                            start = time.perf_counter()
                            out = await engine.search(item["spaces"], item["q"], 5, None, mode)
                            ms = (time.perf_counter() - start) * 1000
                            found = out["result"]
                            ranks = [i for i, d in enumerate(found, 1) if gold_hit(d, item)]
                            rows.append(dict(
                                q=item["q"], answerable=item.get("answerable", True),
                                first=ranks[0] if ranks else None, empty=not found,
                                mode=out["mode"], reason=out.get("reason"), evidence=out.get("evidence"),
                                top=[d["id"][:8] for d in found], ms=round(ms, 1),
                                cost=round(Metered.cost - before, 6),
                            ))
                        engine.cache.clear()
                        report.setdefault(name, {})[mode] = dict(totals=summarize(rows), rows=rows)
                        print(name, mode, json.dumps(report[name][mode]["totals"], ensure_ascii=False),
                              file=sys.stderr, flush=True)
        finally:
            await engine.provider.close()
            engine.sync.index.db.close()
    report["_calls"] = dict(requests=Metered.calls, cost=round(Metered.cost, 6))
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db-port", type=int, required=True)
    p.add_argument("--vectors", type=Path, required=True)
    p.add_argument("--external", nargs="+", default=["gamestudio"])
    p.add_argument("--modes", nargs="+", default=["local", "hybrid", "auto"])
    p.add_argument("--questions", type=Path, nargs="+", default=SETS)
    a = p.parse_args()
    os.environ["KG_DB_PORT"] = str(a.db_port)
    json.dump(asyncio.run(run(a)), sys.stdout, ensure_ascii=False, indent=1)
    print()


if __name__ == "__main__":
    main()
