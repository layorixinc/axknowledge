"""Run against a disposable server only, with KG_TEST_URL on loopback."""

import asyncio
import base64
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import httpx2 as httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

URL = os.environ["KG_TEST_URL"]
SEARCH_META = {"score", "matched", "unmatched", "space_role", "excerpt"}
assert URL.startswith("http://127.0.0.1:")


DATA = Path(os.environ["KG_HOME"]) / ("db-" + os.environ["KG_DB_PORT"])


def token(grade):
    return (DATA / f"storage-{grade}-token").read_text().strip()


async def exercise(fn, **extra):
    """KG-42: knowledge needs no credentials. WO-21: a valid storage token in Authorization opens the
    storage tools; any other Authorization value is refused with HTTP 401."""
    headers = {"X-KG-Client": "test-pc", "X-KG-Agent": "test-agent", **extra}
    async with httpx.AsyncClient(
        headers=headers, trust_env=False, base_url=URL
    ) as client:
        async with (
            streamable_http_client(URL, http_client=client) as (r, w),
            ClientSession(r, w) as session,
        ):
            await session.initialize()

            async def call(tool, fail=False, meta=False, raw=False, **args):
                res = await session.call_tool(tool, args)
                assert res.is_error == fail, (tool, res.content)
                if fail:
                    # WO-06: "Error executing tool <name>: {code, message, retryable, next}".
                    text = res.content[0].text
                    assert text.startswith(f"Error executing tool {tool}: {{"), text
                    return json.loads(text[text.index("{"):])
                d = res.structured_content
                if raw:
                    return d
                d = d.get("result", d)
                if tool == "knowledge_search" and not meta:
                    # WO-09: ranking metadata is checked separately; compare the records themselves.
                    d = [{k: v for k, v in r.items() if k not in SEARCH_META} for r in d]
                return d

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
    # WO-09: every result says how strongly and on which asked words it matched.
    ranked = await call("knowledge_search", query="미끄러짐 빙하", spaces=["gamestudio"], meta=True)
    assert all(isinstance(r["score"], float) for r in ranked), ranked
    assert (ranked[0]["id"], ranked[0]["matched"], ranked[0]["unmatched"]) == (a["id"], ["미끄러짐"], ["빙하"]), ranked
    # A neighbour through a shared entity shows it matched none of the asked words.
    assert all(sorted(r["matched"] + r["unmatched"]) == ["미끄러짐", "빙하"] for r in ranked), ranked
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


async def errors(call):
    """WO-06: actionable error codes; failures never change the record."""
    await call("space_create", space="gamestudio")
    row = await call("knowledge_write", space="gamestudio", subject="오류 코드", relation="검증",
                     target="WO-06", fact="원래 본문", source="test:wo06")
    key = dict(space="gamestudio", id=row["id"])
    await call("knowledge_update", **key, revision=1, fact="갱신 본문")
    # E2
    e = await call("knowledge_update", **key, revision=1, fact="stale", fail=True)
    assert e["code"] == "REVISION_CONFLICT" and e["retryable"] is False and "knowledge_read" in e["next"], e
    now = await call("knowledge_read", **key)
    assert (now["revision"], now["fact"]) == (2, "갱신 본문")
    # E3
    missing = "00000000-0000-5000-8000-000000000000"
    assert (await call("knowledge_read", space="gamestudio", id=missing, fail=True))["code"] == "NOT_FOUND"
    assert (await call("knowledge_read", space="nospace", id=row["id"], fail=True))["code"] == "NOT_FOUND"
    # E4
    other = await call("knowledge_write", space="gamestudio", subject="오류 코드", relation="검증",
                       target="삭제 대상", fact="지울 본문", source="test:wo06")
    await call("knowledge_delete", space="gamestudio", id=other["id"], revision=1)
    e = await call("knowledge_update", space="gamestudio", id=other["id"], revision=2, fact="x", fail=True)
    assert e["code"] == "DELETED" and "knowledge_restore" in e["next"], e
    e = await call("knowledge_link", **key, relation="Related", target_id=other["id"], fail=True)
    assert e["code"] in ("NOT_FOUND", "DELETED"), e
    # E5
    e = await call("knowledge_remember", space="gamestudio", subject="오류 코드 결정", relation="Decision",
                   target="A", fact="A로 한다", source="test:wo06", replaces=row["id"], fail=True)
    assert e["code"] == "INVALID_ARGUMENT" and "replaces" in e["message"], e
    assert not await call("knowledge_search", query="오류 코드 결정", spaces=["gamestudio"], relation="Decision")
    assert (await call("knowledge_audit", space="gamestudio", limit=501, fail=True))["code"] == "INVALID_ARGUMENT"
    # E6: the CLI prints the same contract on stderr and exits 1.
    cli = subprocess.run(
        [sys.executable, str(Path(__file__).with_name("axk.py")), "knowledge_update", "--space", "gamestudio",
         "--id", row["id"], "--revision", "1", "--fact", "stale"],
        env={**os.environ, "KG_URL": URL, "KG_AGENT": "wo06-cli"}, capture_output=True, text=True, timeout=60,
    )
    out = json.loads(cli.stderr)
    assert cli.returncode == 1 and out["code"] == "REVISION_CONFLICT" and out["retryable"] is False, cli.stderr
    assert out["tool"] == "knowledge_update" and out["next"], out
    assert (await call("knowledge_read", **key))["revision"] == 2


async def bulk(call):
    """WO-10: per-item registration and linking through MCP."""
    await call("space_create", space="gamestudio")
    items = [dict(subject="일괄 주체", relation="ValidatedBy", target=f"검증 {i}", fact=f"검증 {i} 결과",
                  source="test:wo10") for i in range(3)]
    items.append(dict(items[0], relation="Decision", target="A", fact="A로 한다"))
    items.append(dict(items[0], relation="Decision", target="B", fact="B로 한다"))
    items.append(dict(items[0], target="키", fact="API_KEY=example"))
    out = await call("knowledge_remember_many", space="gamestudio", items=items)
    assert [r["status"] for r in out["results"]] == ["created"] * 4 + ["conflict", "error"], out
    assert out["counts"] == {"created": 4, "conflict": 1, "error": 1}, out
    again = await call("knowledge_remember_many", space="gamestudio", items=items[:3])
    assert [r["status"] for r in again["results"]] == ["duplicate"] * 3, again
    ids = [r["id"] for r in out["results"][:3]]
    found = await call("knowledge_search", query="일괄 주체 검증", spaces=["gamestudio"], mode="local")
    assert set(ids) <= {r["id"] for r in found}, found
    history = await call("knowledge_history", space="gamestudio", id=ids[0])
    assert history[0]["actor"]["agent"] == "test-agent"
    links = [dict(relation="Supports", target_id=t) for t in ids[1:]] + [dict(relation="Supports", target_id=ids[0])]
    linked = await call("knowledge_link_many", space="gamestudio", id=ids[0], links=links)
    assert [r["status"] for r in linked["results"]] == ["linked", "linked", "error"], linked
    again = await call("knowledge_link_many", space="gamestudio", id=ids[0], links=links)
    assert [r["status"] for r in again["results"]] == ["exists", "exists", "error"], again
    assert len((await call("knowledge_neighbors", space="gamestudio", id=ids[0]))["links"]) == 2
    e = await call("knowledge_remember_many", space="gamestudio", items=[], fail=True)
    assert e["code"] == "INVALID_ARGUMENT", e


async def open_access(call):
    assert {"gamestudio", "personal", "project:alpha"} <= set(await call("space_list"))
    await call("space_create", space="gamestudio")
    row = dict(subject="개방", relation="검증", target="LAN", fact="자격 없이 기록", source="test:kg42")
    for space in ["personal", "project:alpha", "gamestudio"]:
        assert (await call("knowledge_write", space=space, **row))["revision"] == 1
    assert await call("knowledge_search", query="PX45", spaces=["personal", "gamestudio"])
    # WO-15 H2 / WO-16: the default mode is auto; spaces outside the external allowlist answer locally
    # and say why.
    found = await call("knowledge_search", raw=True, query="PX45", spaces=["gamestudio"])
    assert (found["mode"], found.get("reason")) == ("local", "space_policy"), found
    assert (await call("knowledge_metrics"))["peak"] >= 1
    # WO-17 D2: build and tool-list digests are stable and describe this server.
    info = await call("server_info", raw=True)
    assert info == await call("server_info", raw=True), info
    assert info["tools"]["count"] >= 19 and info["search"]["default_mode"] == "auto", info
    assert all(len(info[k]) == 12 for k in ("code", "cli", "skill")), info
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


async def storage_anonymous(call):
    # L1: without a token the storage tools refuse before looking at the path; knowledge works.
    for tool, args in [("storage_put", dict(path="global/notes/a", value="v")),
                       ("storage_get", dict(path="global/notes/a")), ("storage_info", dict(path="x")),
                       ("storage_exists", dict(path="global/notes/a")), ("storage_list", {}),
                       ("storage_copy", dict(source="global/notes/a", destination="global/notes/b")),
                       ("storage_move", dict(source="global/notes/a", destination="global/notes/b")),
                       ("storage_delete", dict(path="global/notes/a"))]:
        e = await call(tool, fail=True, **args)
        assert (e["code"], e["retryable"]) == ("AUTH_REQUIRED", False), e
    assert "gamestudio" in await call("space_list")
    # L6: one server, 27 tools; the storage configuration is reported without values.
    info = await call("server_info", raw=True)
    assert info["tools"]["count"] == 27 and info["storage"] == dict(admin=True, general=True), info


async def storage_general(call):
    # L3: ordinary objects round-trip; every secret path is refused and hidden from listings.
    put = await call("storage_put", path="projects/demo/metrics/run-01", value={"평균": 1.5}, kind="json", raw=True)
    assert put["kind"] == "json"
    got = await call("storage_get", path="projects/demo/metrics/run-01", raw=True)
    assert got["value"] == {"평균": 1.5}
    blob = base64.b64encode(bytes(range(256))).decode()
    await call("storage_put", path="global/blob/b", value=blob, kind="binary", raw=True)
    assert (await call("storage_get", path="global/blob/b", raw=True))["value"] == blob
    for tool, args in [("storage_put", dict(path="global/secret/G", value="v")),
                       ("storage_get", dict(path="global/secret/A", reveal_secret=True)),
                       ("storage_info", dict(path="global/secret/A")),
                       ("storage_exists", dict(path="global/secret/A")),
                       ("storage_delete", dict(path="global/secret/A")),
                       ("storage_list", dict(prefix="global/secret")),
                       ("storage_copy", dict(source="global/secret/A", destination="global/secret/B"))]:
        e = await call(tool, fail=True, **args)
        assert e["code"] == "FORBIDDEN", e
    paths = (await call("storage_list", raw=True))["paths"]
    assert "global/blob/b" in paths and not any("/secret/" in p for p in paths), paths


async def storage_admin(call):
    # L4: secrets need the administrator token and an explicit reveal.
    await call("storage_put", path="global/secret/A", value="synthetic-secret", raw=True)
    e = await call("storage_get", path="global/secret/A", fail=True)
    assert e["code"] == "INVALID_ARGUMENT" and "reveal_secret" in e["message"], e
    assert (await call("storage_get", path="global/secret/A", reveal_secret=True, raw=True))["value"] == "synthetic-secret"
    assert "global/secret/A" in (await call("storage_list", raw=True))["paths"]
    # L5: one object of exactly 1 MiB passes the 2 MiB request cap; one byte more is refused.
    exact = base64.b64encode(b"x" * (1024 * 1024)).decode()
    await call("storage_put", path="global/blob/max", value=exact, kind="binary", raw=True)
    over = base64.b64encode(b"x" * (1024 * 1024 + 1)).decode()
    e = await call("storage_put", path="global/blob/over", value=over, kind="binary", fail=True)
    assert "1 MiB" in e["message"], e


async def storage_http():
    # L2 and L5 at the HTTP level: bad credentials never fall back to anonymous access.
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    head = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
    async with httpx.AsyncClient(trust_env=False) as client:
        for auth in ["Bearer wrong", "Basic " + token("admin"), token("admin"), "Bearer x"]:
            r = await client.post(URL, json=body, headers={**head, "Authorization": auth})
            assert r.status_code == 401, (auth[:8], r.status_code)
        twice = [*head.items(), ("Authorization", "Bearer " + token("admin")),
                 ("Authorization", "Bearer " + token("admin"))]
        assert (await client.post(URL, json=body, headers=httpx.Headers(twice))).status_code == 401
        big = dict(body, params={"pad": "x" * 140_000})
        assert (await client.post(URL, json=big, headers=head)).status_code == 413
        ok = await client.post(URL, json=body, headers={**head, "Authorization": "Bearer " + token("general")})
        assert ok.status_code == 200 and len(ok.json()["result"]["tools"]) == 27


async def discovery():
    # WO-23 D1-D3: an MCP-only client finds instructions, resources and the HTTP guide.
    async with httpx.AsyncClient(trust_env=False) as client:
        async with (
            streamable_http_client(URL, http_client=client) as (r, w),
            ClientSession(r, w) as session,
        ):
            init = await session.initialize()
            assert init.server_info.name == "ax" and len(init.instructions) <= 4000, init.server_info
            listed = {str(res.uri) for res in (await session.list_resources()).resources}
            assert listed == {"ax://skill", "ax://installation", "ax://examples"}, listed
            for uri in listed:
                assert uri in init.instructions, uri
            skill = (await session.read_resource("ax://skill")).contents[0].text
            assert skill == (Path(__file__).parent / "skills/axknowledge/SKILL.md").read_text()
        web = URL.removesuffix("/mcp")
        authority = web.removeprefix("http://")
        guide = await client.get(web + "/mcp.md", headers={"Host": authority})
        assert guide.status_code == 200 and guide.headers["content-type"].startswith("text/markdown"), guide
        assert "/mcp" in guide.text and "knowledge_search" in guide.text
        assert (await client.get(web + "/mcp.md", headers={"Host": "evil.example"})).status_code == 403
        assert (await client.post(web + "/mcp.md", headers={"Host": authority})).status_code == 403


def rust_parity():
    # WO-29 L1: Python axk and the single-file axk give the same output and exit code on this server.
    import tempfile

    rust = os.environ.get("AXK_RUST_BIN")
    assert rust and Path(rust).is_file(), "dev.py verify builds the Rust axk before this test"
    py = [sys.executable, str(Path(__file__).parent / "axk.py")]
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        tf = tmp / "token"
        tf.write_text(token("general"))
        tf.chmod(0o600)
        env = dict(os.environ, KG_URL=URL, HOME=str(tmp), USERPROFILE=str(tmp), KG_STORAGE_TOKEN_FILE=str(tf),
                   KG_CLIENT="parity", KG_AGENT="parity")

        def both(*args, stdin=None, code=0):
            out = []
            for cli in (py, [rust]):
                p = subprocess.run([*cli, *args], input=stdin, env=env, capture_output=True, cwd=tmp, timeout=60)
                value = json.loads(p.stdout or p.stderr)
                if isinstance(value, dict):
                    value.pop("cached", None)  # the second identical search is served from the search cache
                out.append((p.returncode, value))
            assert out[0] == out[1], (args, out)
            assert out[0][0] == code, (args, out[0])
            return out[0][1]

        fields = ["--subject", "패리티 기록", "--relation", "검증", "--target", "WO-29", "--fact", "Python과 Rust 출력 비교", "--source", "test:wo29"]
        rid = both("write", "-s", "gamestudio", *fields)["id"]
        both("space-list")
        both("read", "-s", "gamestudio", "--id", rid)
        both("knowledge_read", "--space", "gamestudio", "--id", rid, "--length", "5")
        both("call", "knowledge_history", "--json", json.dumps({"space": "gamestudio", "id": rid}))
        both("neighbors", "-s", "gamestudio", "--id", rid)
        both("search", "패리티 기록", "--spaces", "gamestudio", "--mode", "local", "-n", "3")
        both("search", "Rust 출력", "--spaces", "gamestudio,personal", "--mode", "local", "--revisions", "all")
        both("tools", "--names")
        assert both("update", "-s", "gamestudio", "--id", rid, "--revision", "0", "--fact", "x", code=1)["code"] == "REVISION_CONFLICT"
        both("no_such_tool", code=2)
        both("read", "-s", "gamestudio", "--id", "00000000-0000-5000-8000-000000000000", code=1)
        subprocess.run([*py, "storage", "put", "projects/parity/n/a"], input="한글".encode(), env=env, check=True, capture_output=True)
        for args in (["get", "projects/parity/n/a"], ["info", "projects/parity/n/a"], ["exists", "projects/parity/n/b"],
                     ["list", "--prefix", "projects/parity/"]):
            both("storage", *args)
        both("storage", "get", "global/secret/X", code=2)
        both("storage", "get", "global/secret/X", "--reveal-secret", "--output", str(tmp / "s"), code=1)


def cli_storage_and_doctor():
    # WO-25 L1: the standalone CLI with a private token file; secrets go to a new private file.
    import tempfile

    axk = [sys.executable, str(Path(__file__).parent / "axk.py")]
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        env = dict(os.environ, KG_URL=URL, HOME=str(tmp), KG_STORAGE_TOKEN_FILE=str(tmp / "token"))

        def run(*args, stdin=None, ok=True):
            p = subprocess.run([*axk, *args], input=stdin, env=env, capture_output=True, cwd=tmp, timeout=60)
            assert (p.returncode == 0) == ok, (args, p.stdout, p.stderr)
            return json.loads(p.stdout or p.stderr)

        doctor = run("doctor")  # no token file yet, no project mapping
        assert doctor["status"] == "unmapped" and doctor["storage"]["configured"] is False, doctor
        assert doctor["update"] is None and doctor["server"]["release"]["version"] == doctor["client"], doctor
        (tmp / "token").write_text(token("general"))
        (tmp / "token").chmod(0o600)
        assert run("doctor")["storage"]["access"] == "ok"
        run("storage", "put", "projects/cli/metrics/r1", "--kind", "json", stdin='{"점수": 3}'.encode())
        assert run("storage", "get", "projects/cli/metrics/r1")["value"] == {"점수": 3}
        refused = run("storage", "get", "global/secret/A", "--reveal-secret", "--output", str(tmp / "k"), ok=False)
        assert refused["code"] == "FORBIDDEN" and not (tmp / "k").exists(), refused
        (tmp / "token").write_text(token("admin"))
        got = run("storage", "get", "global/secret/A", "--reveal-secret", "--output", str(tmp / "k"))
        assert "value" not in got and (tmp / "k").read_text() == "synthetic-secret"
        assert (tmp / "k").stat().st_mode & 0o777 == 0o600
        (tmp / "token").write_text("x" * 64)
        assert run("storage", "exists", "global/notes/a", ok=False)["error"].startswith("HTTP 401")


async def client_release():
    # WO-24 L3 (dev): the server serves exactly the release files and announces the version.
    web = URL.removesuffix("/mcp")
    host = {"Host": web.removeprefix("http://")}
    async with httpx.AsyncClient(trust_env=False) as client:
        manifest = (await client.get(web + "/client/manifest.json", headers=host)).json()
        for name, meta in manifest["files"].items():
            r = await client.get(web + "/client/" + name, headers=host)
            assert r.status_code == 200 and hashlib.sha256(r.content).hexdigest() == meta["sha256"], name
        for bad in ("../server.py", "dist", "manifest.json/x", "%2e%2e/server.py"):
            assert (await client.get(web + "/client/" + bad, headers=host)).status_code in (403, 404), bad


async def main():
    async with httpx.AsyncClient(trust_env=False) as client:
        assert (
            await client.post(URL, headers={"Origin": "https://example.org"})
        ).status_code == 403
    await exercise(lifecycle)
    await exercise(decisions)
    await exercise(open_access)
    await exercise(storage_anonymous)
    await exercise(storage_admin, Authorization="Bearer " + token("admin"))
    await exercise(storage_general, Authorization="Bearer " + token("general"))
    await storage_http()
    await discovery()
    cli_storage_and_doctor()
    rust_parity()
    await client_release()
    await exercise(errors)
    await exercise(bulk)
    print(
        "Decisions, revisions, audit, isolation, stale writes, links, Korean search, open LAN access"
        " and actionable errors OK; storage: anonymous refused, general without secrets, admin with"
        " reveal, bad credentials 401, body caps"
    )


if __name__ == "__main__":
    asyncio.run(main())
