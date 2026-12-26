"""WO-08: UI-less two-session acceptance on a disposable FalkorDB and a disposable Storage.

Run inside the environment `dev.py verify` prepares (or directly: it creates its own databases and
servers on loopback and never touches production).
"""

import asyncio
import ipaddress
import json
import os
import secrets
import socket
import tempfile
from contextlib import asynccontextmanager

import httpx2 as httpx
import uvicorn
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from redis.asyncio import Redis

import backup
from test_studio import start, stop

SPACE = "gamestudio"
FACT = "실루엣 수치보다 몸통 형태 보존을 우선한다. 옷깃과 벨트가 찌그러진 원인은 외곽 오차 최소화였다."
NEW_FACT = FACT + " 고정 파츠는 꼭짓점 RMS로 검사한다."


@asynccontextmanager
async def session(url, agent, headers=None):
    """One MCP session with its own connection and self-reported agent label."""
    async with httpx.AsyncClient(
        headers={"X-KG-Client": "wo08", "X-KG-Agent": agent, **(headers or {})}, trust_env=False
    ) as client:
        async with streamable_http_client(url, http_client=client) as (r, w), ClientSession(r, w) as s:
            await s.initialize()

            async def call(tool, fail=False, raw=False, **args):
                res = await s.call_tool(tool, args)
                assert res.is_error == fail, (tool, res.content)
                if fail:
                    text = res.content[0].text
                    return json.loads(text[text.index("{"):]) if "{" in text else text
                d = res.structured_content
                if d is None:  # Storage tools answer with JSON text.
                    return json.loads(res.content[0].text)
                return d if raw else d.get("result", d)

            yield call


async def knowledge(url):
    """Steps 1-3; returns the record id."""
    async with session(url, "session-a") as a:
        await a("space_create", space=SPACE)
        rec = dict(space=SPACE, subject="몸통 형태 보존 기준", relation="Decision", target="형태 우선",
                   fact=FACT, source="docs/spine.md:217")
        # 1. A registers a sourced conclusion; the same input again is not a second record.
        first = await a("knowledge_remember", **rec)
        assert first["status"] == "created" and first["revision"] == 1, first
        again = await a("knowledge_remember", **rec)
        assert again["status"] == "duplicate" and again["id"] == first["id"], again
        cid = first["id"]

    # 2. A new session B without the id finds it with a Korean question and reads it all.
    async with session(url, "session-b") as b:
        found = await b("knowledge_search", query="몸통이 찌그러진 이유가 뭐였지?", spaces=[SPACE], mode="local",
                        raw=True)
        assert [d["id"] for d in found["result"]][:1] == [cid], found
        full = await b("knowledge_read", space=SPACE, id=cid)
        assert (full["fact"], full["source"], full["revision"]) == (FACT, "docs/spine.md:217", 1)

    # 3. A supersedes with the latest revision; B sees it; a stale writer conflicts and changes nothing.
    async with session(url, "session-a") as a:
        changed = await a("knowledge_remember", **rec | dict(fact=NEW_FACT), replaces=cid, revision=1)
        assert changed["status"] == "replaced" and changed["revision"] == 2, changed
    async with session(url, "session-b") as b:
        found = await b("knowledge_search", query="몸통 형태 보존 기준", spaces=[SPACE], mode="local", raw=True)
        top = found["result"][0]
        assert (top["id"], top["revision"]) == (cid, 2), top
        assert (await b("knowledge_read", space=SPACE, id=cid))["fact"] == NEW_FACT
    async with session(url, "session-c") as c:
        e = await c("knowledge_update", space=SPACE, id=cid, revision=1, fact="오래된 수정", fail=True)
        assert e["code"] == "REVISION_CONFLICT", e
        now = await c("knowledge_read", space=SPACE, id=cid)
        assert (now["revision"], now["fact"]) == (2, NEW_FACT), now
        assert (await c("knowledge_history", space=SPACE, id=cid))[0]["actor"]["agent"] == "session-a"
    return cid


async def after_restart(url, cid):
    """Step 4 on the same database after only the MCP server restarted."""
    async with session(url, "session-b") as b:
        found = await b("knowledge_search", query="몸통이 찌그러진 이유가 뭐였지?", spaces=[SPACE], mode="local",
                        raw=True)
        assert found["result"][0]["id"] == cid and found["result"][0]["revision"] == 2, found
        history = await b("knowledge_history", space=SPACE, id=cid)
        assert [(h["revision"], h["operation"]) for h in history] == [(2, "update"), (1, "write")], history
    async with session(url, "session-a") as a:
        restored = await a("knowledge_restore", space=SPACE, id=cid, revision=2, version=1)
        assert (restored["revision"], restored["fact"]) == (3, FACT), restored
    # Access control left after KG-42: browser-borne requests (Origin) stay refused.
    async with httpx.AsyncClient(trust_env=False) as client:
        r = await client.post(url, json={}, headers={"Origin": "http://evil.example"})
        assert r.status_code == 403, r.status_code


async def storage_then_stop(knowledge_url):
    """Step 5: Storage in its own disposable instance with synthetic values; once it stops,
    local knowledge search still answers."""
    from dev import HOST, IMAGE
    from storage.sandbox import application

    token = secrets.token_hex(32)
    with socket.socket() as sock, backup.ephemeral(image=IMAGE) as (_, port):
        assert port != 16379
        sock.bind((HOST, 0))
        url = f"http://{HOST}:{sock.getsockname()[1]}/storage"
        async with Redis(host=HOST, port=port, socket_timeout=5) as db:
            server = uvicorn.Server(uvicorn.Config(
                application(db, token, HOST, ipaddress.ip_network(HOST)), host=HOST,
                port=sock.getsockname()[1], access_log=False, log_level="warning",
            ))
            task = asyncio.create_task(server.serve(sockets=[sock]))
            try:
                async with asyncio.timeout(10):
                    while not server.started:
                        assert not task.done(), "Storage startup failed"
                        await asyncio.sleep(0.02)
                fake = secrets.token_hex(16)
                async with session(url, "session-a", {"Authorization": "Bearer " + token}) as s:
                    await s("storage_put", path="projects/wo08/notes/plan", value="합성 메모")
                    meta = await s("storage_put", path="global/secret/WO08_FAKE_KEY", value=fake)
                    assert fake not in json.dumps(meta)
                    assert (await s("storage_exists", path="global/secret/WO08_FAKE_KEY"))["exists"] is True
                    await s("storage_get", True, path="global/secret/WO08_FAKE_KEY")
                    assert (await s("storage_get", path="global/secret/WO08_FAKE_KEY", reveal_secret=True))["value"] == fake
                async with httpx.AsyncClient(trust_env=False) as client:
                    assert (await client.post(url, json={})).status_code == 401
            finally:
                server.should_exit = True
                await task
    # Storage is gone now; local search does not depend on it.
    async with session(knowledge_url, "session-b") as b:
        found = await b("knowledge_search", query="몸통 형태 보존 기준", spaces=[SPACE], mode="local", raw=True)
        assert found["result"] and found["mode"] == "local", found


def main():
    with backup.ephemeral() as (_, port), tempfile.TemporaryDirectory() as tmp:
        env = dict(os.environ, KG_HOME=tmp, KG_DB_PORT=str(port), KG_LAN="127.0.0.0/8")
        proc, web = start(env)
        url = f"http://127.0.0.1:{web}/mcp"
        try:
            cid = asyncio.run(knowledge(url))
        finally:
            stop(proc)
        # Restart only the MCP server; the disposable database stays.
        proc, web = start(env)
        url = f"http://127.0.0.1:{web}/mcp"
        try:
            asyncio.run(after_restart(url, cid))
            asyncio.run(storage_then_stop(url))
        finally:
            stop(proc)
    print("PASS WO-08: two sessions (idempotent write, Korean search, supersede, stale conflict),"
          " MCP restart on the same DB (search, history, restore, Origin), Storage synthetic values and"
          " local search without Storage")


if __name__ == "__main__":
    main()
