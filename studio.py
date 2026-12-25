import asyncio
import json
import secrets
from collections import defaultdict
from pathlib import Path
from typing import Literal

from pydantic import ValidationError, validate_call
from starlette.requests import Request
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse, Response
from starlette.staticfiles import StaticFiles
from capacity import Admission
from graph import CURRENT


class Feed:
    def __init__(self):
        self.cursor = secrets.token_hex(12)
        self.event = asyncio.Event()

    def publish(self):
        self.cursor = secrets.token_hex(12)
        self.event.set()
        self.event = asyncio.Event()

    async def listen(self, cursor, request):
        if cursor == self.cursor:
            tasks = [
                asyncio.create_task(self.event.wait()),
                asyncio.create_task(request.receive()),
            ]
            try:
                await asyncio.wait(
                    tasks, timeout=15, return_when=asyncio.FIRST_COMPLETED
                )
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
        return {"cursor": self.cursor}


def summary(row):
    cid, rev, body = row
    data = json.loads(body)
    return dict(
        id=cid,
        revision=rev,
        subject=data["subject"],
        relation=data["relation"],
        target=data["target"],
    )


class Studio:
    def __init__(self, store, engine, allowed, tools):
        self.store, self.engine, self.allowed = store, engine, allowed
        self.feeds = defaultdict(Feed)
        self.listeners = Admission(128, 0)
        self.tools = {
            k: validate_call(config={"strict": True})(v)
            for k, v in {
                **tools,
                "neighbors": self.neighbors,
                "browse": self.browse,
                "search": self.search,
            }.items()
        }

    def listing(self, space, deleted, offset):
        g = self.store.graph(space)
        rows = g.ro_query(
            """MATCH (c:Claim)-[:HAS]->(v:Version) WHERE c.rev=v.rev AND v.deleted=$deleted
            RETURN c.id,v.rev,v.body ORDER BY v.at DESC,c.id SKIP $offset LIMIT 26""",
            dict(deleted=deleted, offset=offset),
        ).result_set
        return dict(result=[summary(row) for row in rows[:25]], more=len(rows) > 25)

    async def browse(self, space: str, deleted: bool = False, offset: int = 0):
        if not 0 <= offset <= 1000000:
            raise ValueError("Invalid offset")
        return await asyncio.to_thread(self.listing, space, deleted, offset)

    async def search(
        self, space: str, query: str, mode: Literal["local", "auto", "hybrid"] = "local"
    ):
        data = await self.engine.search([space], query, 50, None, mode)
        return dict(
            result=[
                {k: r[k] for k in ("id", "revision", "subject", "relation", "target")}
                for r in data["result"]
            ],
            mode=data["mode"],
            reason=data.get("reason"),
        )

    def neighborhood(self, space, cid, offset, limit):
        with self.store.locks[space]:
            g = self.store.graph(space)
            if self.store.read(space, cid)["deleted"]:
                return dict(links=[], shared_entities=[], nodes=[], more=False)
            links = g.ro_query(
                """MATCH (a:Claim {id:$id})-[l:LINK]-(b:Claim)-[:HAS]->(y:Version)
                WHERE b.rev=y.rev AND NOT y.deleted RETURN startNode(l).id,l.relation,endNode(l).id ORDER BY l.relation,b.id""",
                {"id": cid},
            ).result_set
            shared = g.ro_query(
                """MATCH (a:Claim {id:$id})-[:HAS]->(x)-[:SUBJECT|OBJECT]->(e:Entity)<-[:SUBJECT|OBJECT]-(y)<-[:HAS]-(b:Claim)
                WHERE x.rev=a.rev AND b.rev=y.rev AND NOT y.deleted AND a.id<>b.id
                RETURN DISTINCT e.name,b.id,y.relation ORDER BY e.name,b.id SKIP $offset LIMIT $n""",
                dict(id=cid, offset=offset, n=limit + 1),
            ).result_set
            ids = {b for _, b, _ in shared[:limit]} | {
                b if a == cid else a for a, _, b in links
            }
            rows = (
                g.ro_query(
                    CURRENT + " AND c.id IN $ids RETURN c.id,v.rev,v.body",
                    {"ids": list(ids)},
                ).result_set
                if ids
                else []
            )
            return dict(
                links=[dict(id=a, relation=r, target_id=b) for a, r, b in links],
                shared_entities=[
                    dict(entity=e, id=b, relation=r) for e, b, r in shared[:limit]
                ],
                nodes=list(map(summary, rows)),
                more=len(shared) > limit,
            )

    async def neighbors(self, space: str, id: str, offset: int = 0, limit: int = 20):
        if not 0 <= offset <= 1000000 or not 1 <= limit <= 50:
            raise ValueError("Invalid page")
        return await asyncio.to_thread(self.neighborhood, space, id, offset, limit)

    async def api(self, scope, receive, send):
        req = Request(scope, receive)
        method = req.url.path.removeprefix("/api/")

        async def reply(data, status=200):
            await JSONResponse(
                data, status_code=status, headers={"Cache-Control": "no-store"}
            )(scope, receive, send)

        buf = bytearray()
        async for block in req.stream():
            if len(buf) + len(block) > 131072:
                return await reply("요청이 너무 큽니다.", 413)
            buf.extend(block)
        try:
            args = json.loads(buf)
            if not isinstance(args, dict):
                return await reply("Invalid request", 400)
            if method == "spaces":
                result = [
                    dict(
                        name=s,
                        writable=self.allowed(s, True),
                        cursor=self.feeds[s].cursor,
                    )
                    for s in sorted(await asyncio.to_thread(self.store.spaces))
                    if self.allowed(s)
                ]
            else:
                space = args.get("space")
                write = method in {
                    "write",
                    "update",
                    "delete",
                    "restore",
                    "link",
                    "unlink",
                }
                if not isinstance(space, str) or not self.allowed(space, write):
                    return await reply("접근 권한이 없습니다.", 403)
                if method == "changes":
                    if space not in self.feeds:
                        return await reply("공간 목록을 갱신하세요.", 409)
                    result = await self.feeds[space].listen(args.get("cursor"), req)
                elif method in self.tools:
                    if method == "read":
                        args.update(length=12000, offset=0)
                    result = await self.tools[method](**args)
                else:
                    return await reply("Unknown operation", 404)
        except (ValidationError, json.JSONDecodeError, UnicodeError, RecursionError):
            return await reply("입력 항목을 확인하세요.", 400)
        except ValueError as exc:
            return await reply(
                str(exc),
                409
                if str(exc).startswith(("Revision conflict", "Deleted revision"))
                else 400,
            )
        return await reply(result)


async def static(scope, receive, send):
    async def secure(message):
        if message["type"] == "http.response.start":
            message["headers"].extend(
                [
                    (
                        b"content-security-policy",
                        b"default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; style-src 'self' 'unsafe-inline'; form-action 'self'",
                    ),
                    (b"x-content-type-options", b"nosniff"),
                    (b"cache-control", b"no-cache"),
                ]
            )
        await send(message)

    try:
        await files(scope, receive, secure)
    except HTTPException as exc:
        await Response(status_code=exc.status_code)(scope, receive, send)


files = StaticFiles(
    directory=Path(__file__).parent / "web" / "dist", html=True, check_dir=False
)
