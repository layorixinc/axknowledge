"""WO-09 B trial: read-only Knowledge MCP proxy for one isolated OMP session (stdio).

Forwards the four read tools to the Knowledge server at KB_URL, searches in KB_MODE (default local), keeps the
question's spaces (KB_SPACES, comma-separated), refuses calls beyond the per-question limits and
appends one JSON line per call to KB_LOG. No write tool exists here.

Run by eval/wo09b/run.py; not a service.
"""

import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import axk  # noqa: E402
from mcp.server.mcpserver import MCPServer  # noqa: E402

URL = os.environ["KB_URL"]
SPACES = [s for s in os.environ["KB_SPACES"].split(",") if s]
LOG = Path(os.environ["KB_LOG"])
# Per question, first search included (GameStudio review R4).
LIMITS = {"search": 3, "read": 8, "relation": 2}
KIND = {
    "knowledge_search": "search",
    "knowledge_read": "read",
    "knowledge_neighbors": "relation",
    "knowledge_suggest_links": "relation",
}
used = dict.fromkeys(LIMITS, 0)
server = MCPServer("kb")


def check_space(space):
    if space not in SPACES:
        raise ValueError(f"Space not available in this session; use one of {SPACES}")


async def forward(name, args):
    kind = KIND[name]
    if used[kind] >= LIMITS[kind]:
        record(name, args, error="limit")
        raise ValueError(f"Call limit reached: {LIMITS[kind]} {kind} calls per question. Answer with what you have.")
    used[kind] += 1
    start = time.perf_counter()
    try:
        result = await axk.run_session(URL, lambda client: axk.call(client, name, args))
    except axk.CliError as exc:
        record(name, args, error=str(exc), ms=(time.perf_counter() - start) * 1000)
        raise ValueError(str(exc)) from None
    text = json.dumps(result, ensure_ascii=False)
    record(name, args, ms=(time.perf_counter() - start) * 1000, bytes=len(text.encode()),
           ids=ids(result))
    return result


def ids(result):
    rows = result.get("result") if isinstance(result, dict) else None
    if isinstance(rows, list):
        return [[r.get("id"), r.get("revision")] for r in rows if isinstance(r, dict)]
    if isinstance(result, dict) and "id" in result:
        return [[result["id"], result.get("revision")]]
    return []


def record(name, args, **extra):
    with LOG.open("a") as f:
        f.write(json.dumps(dict(tool=name, args=args, at=time.time(), **extra), ensure_ascii=False) + "\n")


@server.tool()
async def knowledge_search(query: str, spaces: list[str], limit: int = 8, offset: int = 0,
                           relation: str | None = None) -> dict:
    """Search knowledge records. Results carry score (compare only within one search),
    matched/unmatched query words, space_role, excerpt, segment and alternates. Limit 3 searches per
    question."""
    for s in spaces:
        check_space(s)
    args = dict(query=query, spaces=spaces, limit=limit, offset=offset,
                mode=os.environ.get("KB_MODE", "local"))
    if relation:
        args["relation"] = relation
    return await forward("knowledge_search", args)


@server.tool()
async def knowledge_read(space: str, id: str, offset: int = 0, length: int = 3000,
                         version: int | None = None) -> dict:
    """Read one record by id (segment.previous/next continue a chunked document). Limit 8 reads."""
    check_space(space)
    args = dict(space=space, id=id, offset=offset, length=length)
    if version is not None:
        args["version"] = version
    return await forward("knowledge_read", args)


@server.tool()
async def knowledge_neighbors(space: str, id: str) -> dict:
    """Direct links of a record and records sharing an entity (sharing is not a relation).
    Counts toward 2 relation calls per question."""
    check_space(space)
    return await forward("knowledge_neighbors", dict(space=space, id=id))


@server.tool()
async def knowledge_suggest_links(space: str, id: str, limit: int = 10) -> dict:
    """Read-only relation candidates with evidence sentences. Counts toward 2 relation calls."""
    check_space(space)
    return await forward("knowledge_suggest_links", dict(space=space, id=id, limit=limit))


if __name__ == "__main__":
    server.run("stdio")
