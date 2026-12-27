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


def page(offset, limit):
    if not 0 <= offset <= 1000000 or not 1 <= limit <= 50:
        raise ValueError("Invalid page")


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


def role_of(types):
    """KG-44: a claim's role toward an entity: subject, object (it refers to the entity) or both."""
    found = set(types)
    return "both" if len(found) > 1 else "subject" if "SUBJECT" in found else "object"


class Studio:
    def __init__(self, store, engine, tools):
        self.store, self.engine = store, engine
        self.feeds = defaultdict(Feed)
        self.listeners = Admission(128, 0)
        self.tools = {
            k: validate_call(config={"strict": True})(v)
            for k, v in {
                **tools,
                "neighbors": self.neighbors,
                "entity": self.entity,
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
        self,
        space: str,
        query: str,
        mode: Literal["local", "auto", "hybrid"] = "local",
        relation: str | None = None,
        limit: int = 50,
        revisions: Literal["current", "all"] = "current",
    ):
        data = await self.engine.search([space], query, limit, relation or None, mode, revisions)
        keys = ("id", "revision", "subject", "relation", "target", "score", "matched", "unmatched",
                "superseded", "current_revision")
        return dict(
            result=[{k: r[k] for k in keys if k in r} for r in data["result"]],
            mode=data["mode"],
            reason=data.get("reason"),
        )

    def summaries(self, g, ids):
        if not ids:
            return []
        rows = g.ro_query(
            CURRENT + " AND c.id IN $ids RETURN c.id,v.rev,v.body", {"ids": list(ids)}
        ).result_set
        return list(map(summary, rows))

    def neighborhood(self, space, cid, offset, limit, link_offset, direction="both"):
        with self.store.locks[space]:
            g = self.store.graph(space)
            if self.store.read(space, cid)["deleted"]:
                return dict(
                    center=None,
                    links=[],
                    links_more=False,
                    shared_entities=[],
                    nodes=[],
                    more=False,
                )
            # KG-44: `in` lists only links pointing at this claim, `out` only links leaving it.
            pattern = {"both": "-[l:LINK]-", "in": "<-[l:LINK]-", "out": "-[l:LINK]->"}[direction]
            links = g.ro_query(
                f"""MATCH (a:Claim {{id:$id}}){pattern}(b:Claim)-[:HAS]->(y:Version)
                WHERE b.rev=y.rev AND NOT y.deleted
                WITH startNode(l).id AS s, l.relation AS r, endNode(l).id AS t
                RETURN s,r,t ORDER BY r,s,t SKIP $offset LIMIT $n""",
                dict(id=cid, offset=link_offset, n=limit + 1),
            ).result_set
            shared = [] if direction != "both" else g.ro_query(
                """MATCH (a:Claim {id:$id})-[:HAS]->(x)-[:SUBJECT|OBJECT]->(e:Entity)<-[r:SUBJECT|OBJECT]-(y)<-[:HAS]-(b:Claim)
                WHERE x.rev=a.rev AND b.rev=y.rev AND NOT y.deleted AND a.id<>b.id
                WITH e.name AS e, b.id AS b, y.relation AS rel, collect(DISTINCT type(r)) AS roles
                RETURN e, b, rel, roles ORDER BY e, b SKIP $offset LIMIT $n""",
                dict(id=cid, offset=offset, n=limit + 1),
            ).result_set
            ids = {b for _, b, _, _ in shared[:limit]} | {
                b if a == cid else a for a, _, b in links[:limit]
            }
            nodes = self.summaries(g, ids | {cid})
            return dict(
                center=next((n for n in nodes if n["id"] == cid), None),
                links=[dict(id=a, relation=r, target_id=b) for a, r, b in links[:limit]],
                links_more=len(links) > limit,
                shared_entities=[
                    dict(entity=e, id=b, relation=r, role=role_of(roles)) for e, b, r, roles in shared[:limit]
                ],
                nodes=[n for n in nodes if n["id"] != cid],
                more=len(shared) > limit,
            )

    async def neighbors(
        self, space: str, id: str, offset: int = 0, limit: int = 20, link_offset: int = 0,
        direction: str = "both",
    ):
        page(offset, limit)
        page(link_offset, limit)
        if direction not in ("both", "in", "out"):
            raise ValueError("direction must be both, in or out")
        return await asyncio.to_thread(
            self.neighborhood, space, id, offset, limit, link_offset, direction
        )

    def members(self, space, name, offset, limit, role="any"):
        with self.store.locks[space]:
            g = self.store.graph(space)
            # KG-44: `object` keeps the claims that name this entity as their target (they refer
            # to it); every claim reports its own role.
            rows = g.ro_query(
                """MATCH (:Entity {name:$name})<-[r:SUBJECT|OBJECT]-(y:Version)<-[:HAS]-(b:Claim)
                WHERE b.rev=y.rev AND NOT y.deleted
                WITH b.id AS b, y.relation AS rel, collect(DISTINCT type(r)) AS roles
                WHERE $role = 'any' OR $role IN roles
                RETURN b, rel, roles ORDER BY b SKIP $offset LIMIT $n""",
                dict(name=name, offset=offset, n=limit + 1, role=role.upper() if role != "any" else "any"),
            ).result_set
            claims = [dict(id=b, relation=r, role=role_of(roles)) for b, r, roles in rows[:limit]]
            return dict(
                claims=claims,
                nodes=self.summaries(g, {c["id"] for c in claims}),
                more=len(rows) > limit,
            )

    async def entity(self, space: str, name: str, offset: int = 0, limit: int = 20, role: str = "any"):
        page(offset, limit)
        if not 1 <= len(name) <= 512:
            raise ValueError("Invalid entity name")
        if role not in ("any", "subject", "object"):
            raise ValueError("role must be any, subject or object")
        return await asyncio.to_thread(self.members, space, name, offset, limit, role)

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
                    dict(name=s, cursor=self.feeds[s].cursor)
                    for s in sorted(await asyncio.to_thread(self.store.spaces))
                ]
            else:
                space = args.get("space")
                if not isinstance(space, str):
                    return await reply("공간을 지정하세요.", 400)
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
