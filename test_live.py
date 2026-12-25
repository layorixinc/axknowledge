"""Run against a disposable server only, with KG_TEST_URL on loopback."""

import asyncio
import os

import httpx2 as httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

URL = os.environ["KG_TEST_URL"]
assert URL.startswith("http://127.0.0.1:")


async def exercise(fn, **extra):
    """KG-42: no credentials; any Authorization header is ignored."""
    headers = {"X-KG-Client": "test-pc", "X-KG-Agent": "test-agent", **extra}
    async with httpx.AsyncClient(
        headers=headers, trust_env=False, base_url=URL
    ) as client:
        async with (
            streamable_http_client(URL, http_client=client) as (r, w),
            ClientSession(r, w) as session,
        ):
            await session.initialize()

            async def call(tool, fail=False, **args):
                res = await session.call_tool(tool, args)
                assert res.is_error == fail, (tool, res.content)
                if not fail:
                    d = res.structured_content
                    return d.get("result", d)

            await fn(call)


async def lifecycle(call):
    for s in ["gamestudio", "personal", "project:alpha"]:
        await call("space_create", space=s)
    await call("space_create", space="../other", fail=True)
    base = dict(
        subject="PX45",
        relation="PreferredOver",
        target="PX46",
        fact='발 미끄러짐 교정 "테스트"\n\\path\t한글',
        source="demo:1",
    )
    a = await call("knowledge_write", space="gamestudio", **base)
    assert a["fact"] == base["fact"] and a["revision"] == 1
    assert a == await call("knowledge_write", space="gamestudio", **base)
    b = await call(
        "knowledge_write",
        space="gamestudio",
        **dict(
            base, subject="PX47", relation="Reuses", target="PX45", fact="다리 유지"
        ),
    )
    private = await call("knowledge_write", space="personal", **base)
    assert private["id"] != a["id"]
    key = dict(space="gamestudio", id=a["id"])
    assert a == await call("knowledge_read", **key)
    merged = await call(
        "knowledge_search", query="미끄러짐", spaces=["gamestudio", "personal"]
    )
    assert {d["id"] for d in merged} == {a["id"], b["id"], private["id"]}
    assert not await call(
        "knowledge_search", query="미끄러짐", spaces=["project:alpha"]
    )
    assert [a] == await call(
        "knowledge_search",
        query="PX-45",
        spaces=["gamestudio"],
        relation="PreferredOver",
    )
    link = dict(**key, target_id=b["id"], relation="Related")
    await call("knowledge_link", **link)
    await call("knowledge_link", **link)
    neighbors = await call("knowledge_neighbors", **key)
    assert (
        neighbors["links"][0]["target_id"] == b["id"]
        and neighbors["shared_entities"][0]["entity"] == "PX45"
    )
    assert b in await call("knowledge_search", query="미끄러짐", spaces=["gamestudio"])
    assert [a] == await call(
        "knowledge_search",
        query="미끄러짐",
        spaces=["gamestudio"],
        relation="PreferredOver",
    )
    await call("knowledge_unlink", **link)
    assert not (await call("knowledge_neighbors", **key))["links"]
    await call("knowledge_update", **key, revision=1, fact="빙판 보정")
    await call("knowledge_update", **key, revision=1, fact="stale", fail=True)
    assert not await call("knowledge_search", query="미끄러짐", spaces=["gamestudio"])
    c = await call(
        "knowledge_write",
        space="gamestudio",
        **dict(base, subject="Paladin", target="shield", fact="방패"),
    )
    assert (
        c == (await call("knowledge_search", query="성기사", spaces=["gamestudio"]))[0]
    )
    assert (await call("knowledge_delete", **key, revision=2))["deleted"]
    assert not await call("knowledge_search", query="빙판", spaces=["gamestudio"])
    assert (await call("knowledge_restore", **key, revision=3, version=1))[
        "fact"
    ] == base["fact"]
    assert [v["revision"] for v in await call("knowledge_history", **key)] == [
        4,
        3,
        2,
        1,
    ]
    revisions = await call("knowledge_history", **key)
    assert [r["operation"] for r in revisions] == ["restore", "delete", "update", "write"]
    assert revisions[0]["actor"] == dict(client="test-pc", agent="test-agent", ip="127.0.0.1")
    audit = await call("knowledge_audit", space="gamestudio")
    own = [e for e in audit if e["id"] == a["id"]]
    assert [e["operation"] for e in own] == ["restore", "delete", "update", "unlink", "link", "write"]
    assert own[3]["target_id"] == b["id"] and all("fact" not in e for e in audit)
    assert await call("knowledge_audit", space="gamestudio", limit=2) == audit[:2]
    assert await call("knowledge_audit", space="gamestudio", limit=2, offset=2) == audit[2:4]
    assert (await call("knowledge_metrics"))["peak"] >= 1
    restored = await call("knowledge_search", query="미끄러짐", spaces=["gamestudio"])
    assert [d["id"] for d in restored] == [a["id"], b["id"]]
    assert restored[0]["revision"] == 4
    unrelated = dict(**key, target_id=c["id"], relation="Related")
    await call("knowledge_link", **unrelated)
    assert c in await call("knowledge_search", query="미끄러짐", spaces=["gamestudio"])
    await call("knowledge_unlink", **unrelated)
    assert c not in await call(
        "knowledge_search", query="미끄러짐", spaces=["gamestudio"]
    )


async def decisions(call):
    data = dict(space="project:alpha", subject="Render Mode", relation="Decision",
                target="A", fact="Use A", source="spec:1")
    async def record(**changes):
        return await call("knowledge_remember", **{**data, **changes})

    first = await record()
    assert first["status"] == "created"
    cid = first["id"]
    assert (await record(source="spec:2", fact=" Use   A "))["status"] == "duplicate"
    new = dict(target="B", fact="Use B", source="spec:3")
    conflict = await record(**new)
    assert conflict["status"] == "conflict" and conflict["id"] == cid
    approved = dict(**new, replaces=cid, revision=1)
    changed = await record(**approved)
    assert changed["revision"] == 2 and changed["id"] == cid
    await call("knowledge_remember", **{**data, **approved, "fact": "stale"}, fail=True)
    assert (await call("knowledge_read", space=data["space"], id=cid, version=1))["target"] == "A"
    assert (await call("knowledge_read", space=data["space"], id=cid))["target"] == "B"
    await call("knowledge_remember", **{**data, "fact": "API_KEY=example"}, fail=True)
    await call("knowledge_delete", space=data["space"], id=cid, revision=2)
    assert (await record())["status"] == "deleted"


async def open_access(call):
    assert {"gamestudio", "personal", "project:alpha"} <= set(await call("space_list"))
    await call("space_create", space="gamestudio")
    row = dict(subject="개방", relation="검증", target="LAN", fact="자격 없이 기록", source="test:kg42")
    for space in ["personal", "project:alpha", "gamestudio"]:
        assert (await call("knowledge_write", space=space, **row))["revision"] == 1
    assert await call("knowledge_search", query="PX45", spaces=["personal", "gamestudio"])
    assert (await call("knowledge_metrics"))["peak"] >= 1
    await call("knowledge_audit", space="gamestudio", limit=501, fail=True)
    # WO-03: chunk records expose their neighbours in knowledge_read and their position in search.
    src = "gamestudio:docs/seg.md chunk={}/2 sha256=" + "ef" * 8 + " bytes=1 extractor=import_studio/2"
    parts = [
        await call("knowledge_write", space="gamestudio", subject="세그먼트", relation="documents",
                   target=f"docs/seg.md#{i}/2", fact=f"이어 읽기 조각 {i}", source=src.format(i))
        for i in (2, 1)
    ]
    head = await call("knowledge_read", space="gamestudio", id=parts[1]["id"])
    assert head["segment"] == dict(document="docs/seg.md", version="ef" * 8, index=1, total=2,
                                   previous=None, next=parts[0]["id"]), head["segment"]
    found = await call("knowledge_search", query="이어 읽기 조각", spaces=["gamestudio"], mode="local")
    assert {r["segment"]["index"] for r in found if r["id"] in {p["id"] for p in parts}} == {1, 2}
    # WO-07: read-only relation candidates; approval stays with knowledge_link.
    n, q = [
        await call("knowledge_write", space="gamestudio", subject=s, relation="DocumentedIn",
                   target="docs/rel.md", fact=f, source=src)
        for s, f, src in [("R: N - 기준", "기준 동작.", "docs/rel.md:1"),
                          ("R: Q - 보정", "N의 재생 규칙을 유지한다.", "docs/rel.md:9")]
    ]
    found = await call("knowledge_suggest_links", space="gamestudio", id=q["id"])
    assert [(c["relation"], c["target"]["id"]) for c in found["candidates"]] == [("BuildsOn", n["id"])], found
    assert not (await call("knowledge_neighbors", space="gamestudio", id=q["id"]))["links"]
    await call("knowledge_suggest_links", space="gamestudio", id=q["id"], limit=21, fail=True)


async def main():
    async with httpx.AsyncClient(trust_env=False) as client:
        assert (
            await client.post(URL, headers={"Origin": "https://example.org"})
        ).status_code == 403
    await exercise(lifecycle)
    await exercise(decisions)
    await exercise(open_access, Authorization="Bearer ignored-by-kg42")
    print(
        "Decisions, revisions, audit, isolation, stale writes, links, Korean search and open LAN access OK"
    )


if __name__ == "__main__":
    asyncio.run(main())
