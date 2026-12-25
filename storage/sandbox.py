"""Run `python -m storage.sandbox serve|verify` from the Knowledge Studio root."""

import argparse
import asyncio
import hmac
import secrets
import socket
import tempfile
from pathlib import Path

import uvicorn
from redis.asyncio import Redis
from starlette.responses import Response

from backup import ephemeral
from dev import HOST, IMAGE
from .storage_mcp import register


def application(db, token):
    auth = b"Bearer " + token.encode()
    server = register(db)
    app = server.streamable_http_app(
        streamable_http_path="/storage",
        stateless_http=True,
        json_response=True,
        host=HOST,
        max_request_body_size=2 * 1024 * 1024,
    )

    async def guarded(scope, receive, send):
        if scope["type"] == "lifespan":
            return await app(scope, receive, send)
        headers = dict(scope["headers"])
        if (
            scope["path"] != "/storage"
            or scope["client"][0] != HOST
            or b"origin" in headers
        ):
            return await Response(status_code=403)(scope, receive, send)
        if not hmac.compare_digest(headers.get(b"authorization", b""), auth):
            return await Response(status_code=401)(scope, receive, send)
        return await app(scope, receive, send)

    return guarded


async def main(verify):
    with (
        socket.socket() as sock,
        tempfile.TemporaryDirectory(prefix="storage-local-") as tmp,
    ):
        sock.bind((HOST, 0 if verify else 18741))
        url = f"http://{HOST}:{sock.getsockname()[1]}/storage"
        token = secrets.token_hex(32)
        path = Path(tmp) / "storage-token"
        path.touch(mode=0o600)
        path.write_text(token)
        with ephemeral(image=IMAGE) as (_, port):
            if port == 16379:
                raise RuntimeError("Refusing production port")
            async with Redis(host=HOST, port=port, socket_timeout=5) as db:
                config = uvicorn.Config(
                    application(db, token),
                    host=HOST,
                    port=sock.getsockname()[1],
                    proxy_headers=False,
                    access_log=False,
                    log_level="warning",
                )
                server = uvicorn.Server(config)
                if not verify:
                    print(f"{url}  |  temporary token file: {path}", flush=True)
                    await server.serve(sockets=[sock])
                    return
                from .check_storage import check

                task = asyncio.create_task(server.serve(sockets=[sock]))
                try:
                    async with asyncio.timeout(10):
                        while not server.started:
                            if task.done():
                                raise RuntimeError("Storage startup failed")
                            await asyncio.sleep(0.02)
                    await check(url, token, db)
                finally:
                    server.should_exit = True
                    await task


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["verify", "serve"])
    try:
        asyncio.run(main(parser.parse_args().command == "verify"))
    except KeyboardInterrupt:
        pass
