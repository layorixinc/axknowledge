"""WO-03: give legacy multi-part section records (source "<path>:<line>") their order.

Plans by default; --commit applies `source="<path>:<line> part=i/n"` through the MCP server's
knowledge_update (revision check, history, audit, index and vector sync). Reading uses the graph
read-only. Nothing defaults to production: --db-port and --url are required.
"""

import argparse
import asyncio
import json
import os
import sys
from collections import defaultdict
from pathlib import Path

from segments import SECTION, order_parts


def candidates(store, space):
    """Active legacy section records sharing subject and source, in groups of two or more."""
    from graph import CURRENT, claim_rows

    groups = defaultdict(list)
    for cid, rev, body in claim_rows(store.graph(space), CURRENT + "RETURN c.id,v.rev,v.body"):
        d = json.loads(body)
        m = SECTION.match(d["source"])
        if m:
            groups[(d["subject"], d["source"])].append(dict(id=cid, revision=rev, fact=d["fact"]))
    return [
        dict(subject=subject, source=source, path=SECTION.match(source)["path"],
             line=int(SECTION.match(source)["line"]), parts=sorted(parts, key=lambda p: p["id"]))
        for (subject, source), parts in sorted(groups.items())
        if len(parts) > 1
    ]


def plan(groups, root):
    out = []
    for g in groups:
        path = Path(root) / g["path"]
        if not path.is_file():
            out.append(dict(g, order=None, reason=f"source file missing: {g['path']}"))
            continue
        out.append(dict(g, **order_parts(g["parts"], path.read_text(errors="replace"), g["line"])))
    return out


def updates(planned):
    """(id, revision, new source) for every part of every ordered group."""
    for g in planned:
        if g["order"]:
            revisions = {p["id"]: p["revision"] for p in g["parts"]}
            n = len(g["order"])
            for i, cid in enumerate(g["order"], 1):
                yield cid, revisions[cid], f"{g['source']} part={i}/{n}"


def apply(planned, update):
    """Call update(id, revision, source) for each planned part; returns the number of parts."""
    changes = list(updates(planned))
    for change in changes:
        update(*change)
    return len(changes)


def summary(planned):
    return dict(
        groups=len(planned),
        ordered=sum(bool(g["order"]) for g in planned),
        parts=sum(len(g["order"]) for g in planned if g["order"]),
        skipped=[dict(source=g["source"], reason=g["reason"]) for g in planned if not g["order"]],
    )


async def commit(url, space, planned):
    import axk

    async def run(client):
        tools = await axk.list_all_tools(client)
        done = 0
        for cid, revision, source in updates(planned):
            await axk.call(client, "knowledge_update",
                          dict(space=space, id=cid, revision=revision, source=source), tools)
            done += 1
        return done

    return await axk.run_session(url, run)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db-port", type=int, required=True, help="FalkorDB port to read (read-only)")
    p.add_argument("--url", required=True, help="Knowledge MCP URL used for --commit updates")
    p.add_argument("--root", type=Path, required=True, help="source root the <path> values are relative to")
    p.add_argument("--space", default="gamestudio")
    p.add_argument("--commit", action="store_true")
    a = p.parse_args(argv)
    os.environ["KG_DB_PORT"] = str(a.db_port)
    os.environ.setdefault("KG_AGENT", "remap-legacy")
    from graph import Knowledge

    planned = plan(candidates(Knowledge(), a.space), a.root)
    report = summary(planned)
    if a.commit:
        report["updated"] = asyncio.run(commit(a.url, a.space, planned))
    json.dump(report, sys.stdout, ensure_ascii=False, indent=1)
    print()


if __name__ == "__main__":
    main()
