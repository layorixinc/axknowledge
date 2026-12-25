"""Concurrency load test. Disposable server only: KG_TEST_URL on loopback, KG_DB_PORT explicit nonproduction."""

import asyncio
import os
import secrets
import statistics
import time
from pathlib import Path

import httpx2 as httpx

import backup

URL = os.environ["KG_TEST_URL"]
assert URL.startswith("http://127.0.0.1:")
PORT = int(os.environ["KG_DB_PORT"])
assert PORT != 16379 and PORT >= 1024, "KG_DB_PORT must be an explicit disposable port"
HOME = Path(os.getenv("KG_HOME", Path.home() / ".local/share/knowledge-service"))
TOKEN = (HOME / "token").read_text().strip()
SPACE = "project:load"
LEVELS = (1, 5, 10, 20, 50)
RUN = "r" + secrets.token_hex(4)
timings = {}


class Client:
    """One independent MCP client: own connection pool and identity headers."""

    def __init__(self, i):
        self.agent = f"{RUN}-c{i}"
        self.http = httpx.AsyncClient(
            base_url=URL,
            trust_env=False,
            timeout=60,
            headers={
                "Authorization": "Bearer " + TOKEN,
                "Accept": "application/json, text/event-stream",
                "Content-Type": "application/json",
                "X-KG-Client": "load",
                "X-KG-Agent": self.agent,
            },
        )
        self.n = 0

    async def call(self, phase, tool, **args):
        """Raw stateless tools/call. Returns (ok, value)."""
        self.n += 1
        body = {
            "jsonrpc": "2.0",
            "id": self.n,
            "method": "tools/call",
            "params": {"name": tool, "arguments": args},
        }
        start = time.perf_counter()
        r = await self.http.post(URL, json=body)
        timings.setdefault(phase, []).append(time.perf_counter() - start)
        assert r.status_code == 200, (tool, r.status_code, r.text[:300])
        msg = r.json()
        assert "error" not in msg, (tool, msg["error"])
        res = msg["result"]
        if res.get("isError"):
            return False, res["content"]
        sc = res.get("structuredContent") or {}
        return True, sc.get("result", sc)

    async def ok(self, phase, tool, **args):
        good, value = await self.call(phase, tool, **args)
        assert good, (tool, value)
        return value


def claim(tag, i, fact="load"):
    word = f"loadz{tag}x{i}"
    return dict(
        space=SPACE,
        subject=f"Load {word}",
        relation="Related",
        target=f"Target {word}",
        fact=f"{fact} {word}",
        source=f"load:{RUN}",
    )


def ids(found):
    return {d["id"] for d in found}


async def distinct(clients, n):
    tag = f"{RUN}d{n}"
    written = await asyncio.gather(
        *(c.ok(f"write@{n}", "knowledge_write", **claim(tag, i)) for i, c in enumerate(clients))
    )
    assert len(ids(written)) == n and all(w["revision"] == 1 for w in written)
    read = await asyncio.gather(
        *(c.ok(f"read@{n}", "knowledge_read", space=SPACE, id=w["id"]) for c, w in zip(clients, written))
    )
    assert [r["fact"] for r in read] == [w["fact"] for w in written]
    found = await asyncio.gather(
        *(
            c.ok(f"search@{n}", "knowledge_search", query=f"loadz{tag}x{i}", spaces=[SPACE], mode="local")
            for i, c in enumerate(clients)
        )
    )
    for w, f in zip(written, found):
        assert w["id"] in ids(f), (w["id"], f)
    return written


async def cas(clients, n):
    base = await clients[0].ok(f"write@{n}", "knowledge_write", **claim(f"{RUN}cas{n}", 0))
    key = dict(space=SPACE, id=base["id"])
    results = await asyncio.gather(
        *(
            c.call(f"cas@{n}", "knowledge_update", **key, revision=1, fact=f"winner {c.agent}")
            for c in clients
        )
    )
    winners = [c for c, (good, _) in zip(clients, results) if good]
    assert len(winners) == 1, f"{len(winners)} CAS winners at {n}"
    current = await clients[0].ok(f"read@{n}", "knowledge_read", **key)
    assert current["revision"] == 2 and current["fact"] == f"winner {winners[0].agent}"
    history = await clients[0].ok(f"read@{n}", "knowledge_history", **key)
    assert [h["revision"] for h in history] == [2, 1]
    actor = history[0]["actor"]
    assert actor["client"] == "load" and actor["agent"] == winners[0].agent, actor
    assert actor["principal"] and actor["ip"] == "127.0.0.1", actor
    operation = history[0].get("operation", actor.get("operation"))
    assert operation, history[0]


async def mixed(clients, n, existing):
    tag = f"{RUN}m{n}"

    async def one(i, c):
        if i % 2 == 0:
            w = await c.ok(f"mixed@{n}", "knowledge_write", **claim(tag, i))
            assert w["revision"] == 1
            return
        target = existing[i % len(existing)]
        r = await c.ok(f"mixed@{n}", "knowledge_read", space=SPACE, id=target["id"])
        assert r["id"] == target["id"]
        word = target["fact"].split()[-1]
        f = await c.ok(f"mixed@{n}", "knowledge_search", query=word, spaces=[SPACE], mode="local")
        assert target["id"] in ids(f)

    await asyncio.gather(*(one(i, c) for i, c in enumerate(clients)))


async def export_during_writes(clients, n):
    tag = f"{RUN}b{n}"
    db = backup.source()
    attempts = []

    def exporter():
        start = time.perf_counter()
        try:
            data = backup.export(db)
        except RuntimeError:  # writes kept changing every pass; checked again below
            data = None
        timings.setdefault(f"export@{n}", []).append(time.perf_counter() - start)
        attempts.append(data)

    task = asyncio.to_thread(exporter)
    written, _ = await asyncio.gather(
        asyncio.gather(*(c.ok(f"write@{n}", "knowledge_write", **claim(tag, i)) for i, c in enumerate(clients))),
        task,
    )
    for data in filter(None, attempts):
        for graph in data.values():
            backup.model(graph)
    final = await asyncio.to_thread(backup.export, db)
    assert SPACE in final
    view = backup.model(final[SPACE])
    assert ids(written) <= view["claims"].keys()
    return "consistent" if attempts[0] is not None else "retried"


async def level(n):
    clients = [Client(i) for i in range(n)]
    try:
        start = time.perf_counter()
        written = await distinct(clients, n)
        await cas(clients, n)
        await mixed(clients, n, written)
        during = await export_during_writes(clients, n)
        wall = time.perf_counter() - start
    finally:
        await asyncio.gather(*(c.http.aclose() for c in clients))
    print(f"N={n:>2} wall={wall:.2f}s export-during-writes={during}")


def report():
    print(f"{'phase':<12}{'calls':>7}{'p50 ms':>10}{'p95 ms':>10}")
    for phase, values in timings.items():
        ms = sorted(v * 1000 for v in values)
        p95 = ms[(95 * len(ms) - 1) // 100]
        print(f"{phase:<12}{len(ms):>7}{statistics.median(ms):>10.1f}{p95:>10.1f}")


async def main():
    admin = Client("admin")
    try:
        await admin.ok("setup", "space_create", space=SPACE)
        for n in LEVELS:
            await level(n)
        events = await admin.ok("audit", "knowledge_audit", space=SPACE, limit=50)
        assert isinstance(events, list) and events
    finally:
        await admin.http.aclose()
    report()
    print(f"run {RUN}: concurrency {LEVELS} distinct/read/search, CAS single winner+actor, mixed, export integrity OK")


if __name__ == "__main__":
    asyncio.run(main())
