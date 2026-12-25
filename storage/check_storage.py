"""Run only against the disposable instance created by storage.sandbox."""

import asyncio
import base64
import json
import secrets

import httpx2 as httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from .storage_mcp import ROOT, INDEX, MAX_BYTES


async def check(url, token, db):
    if not url.startswith("http://127.0.0.1:") or not __debug__:
        raise RuntimeError("Requires loopback and enabled assertions")
    async with httpx.AsyncClient(trust_env=False, timeout=30) as client:
        assert (await client.get(url)).status_code == 401
        client.headers["Authorization"] = "Bearer " + secrets.token_hex(32)
        assert (await client.get(url)).status_code == 401
        client.headers["Authorization"] = "Bearer " + token
        assert (
            await client.get(url, headers={"Origin": "http://example.org"})
        ).status_code == 403
        async with (
            streamable_http_client(url, http_client=client) as (r, w),
            ClientSession(r, w) as session,
        ):
            await session.initialize()
            assert {item.name for item in (await session.list_tools()).tools} == {
                "storage_" + name
                for name in (
                    "put",
                    "get",
                    "info",
                    "exists",
                    "copy",
                    "move",
                    "list",
                    "delete",
                )
            }

            async def call(name, fail=False, **args):
                result = await session.call_tool("storage_" + name, args)
                assert result.is_error == fail, name
                if not fail:
                    return json.loads(result.content[0].text)

            prefix = "projects/check/"
            a, b, c = [prefix + s for s in ("data/한글", "data/b", "artifact/c")]
            secret = "global/secret/OPENROUTER_API_KEY"
            obj = {"한글": [None, 0, False]}
            first = await call("put", path=a, kind="json", value=obj)
            assert (await call("get", path=a))["value"] == obj
            await call("put", True, path=a, value="clobber")
            await call("copy", source=a, destination=b)
            await call("move", True, source=b, destination=a)
            assert (await call("get", path=b))["value"] == obj
            await call("move", source=b, destination=c)
            assert not (await call("exists", path=b))["exists"]
            assert (await call("get", path=c))["value"] == obj
            await call("put", path=a, overwrite=True, value="텍스트")
            info = await call("info", path=a)
            assert info["created_at"] == first["created_at"] and info["size"] == 9
            assert (await call("get", path=a))["value"] == "텍스트"
            blob = base64.b64encode(bytes(range(256)) * (MAX_BYTES // 256)).decode()
            await call("put", path=b, kind="binary", value=blob)
            await call("put", True, path=b, kind="binary", value="***", overwrite=True)
            await call("put", True, path=b, value="x" * (MAX_BYTES + 1), overwrite=True)
            assert (await call("get", path=b))["value"] == blob
            await call("put", True, path=prefix + "../escape", value="blocked")
            value = secrets.token_hex(32)
            meta = await call("put", path=secret, value=value)
            assert value not in str(meta) and meta == await call("info", path=secret)
            await call("get", True, path=secret)
            assert (await call("get", path=secret, reveal_secret=True))[
                "value"
            ] == value
            await call("copy", True, source=secret, destination=b, overwrite=True)
            await call("move", True, source=a, destination=secret, overwrite=True)
            p = await call("list", prefix=prefix, limit=2)
            q = await call("list", prefix=prefix, after=p["next"])
            assert p["paths"] + q["paths"] == sorted([a, b, c]) and q["next"] is None
            await call("list", True, prefix=prefix, after=secret)
            for limit in (0, 201):
                await call("list", True, limit=limit)
            # DUMP/RESTORE drill, synthetic data only. Preserve both index and hashes.
            paths = [a, b, c, secret]
            keys = [INDEX] + [ROOT + path for path in paths]
            snapshot = {key: await db.dump(key) for key in keys}
            assert all(snapshot.values())
            for path in paths:
                assert (await call("delete", path=path))["deleted"]
            assert not (await call("delete", path=c))["deleted"]
            assert not (await call("list"))["paths"]
            for key, raw in snapshot.items():
                await db.restore(key, 0, raw)
            assert (await call("list"))["paths"] == sorted(paths)
            assert (await call("info", path=a)) == info
            assert (await call("get", path=b))["value"] == blob
            assert (await call("get", path=c))["value"] == obj
            assert (await call("get", path=secret, reveal_secret=True))[
                "value"
            ] == value
            races = await asyncio.gather(
                *(
                    session.call_tool(
                        "storage_put", {"path": prefix + "data/race", "value": str(i)}
                    )
                    for i in range(5)
                )
            )
            assert sum(not result.is_error for result in races) == 1
            print(
                "PASS Storage: authentication, origin, 8 MCP tools, JSON/text/binary, limits, secret boundary, paging, restore, concurrent creation"
            )
