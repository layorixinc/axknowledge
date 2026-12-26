"""Run `python -m storage.sandbox serve|verify` from the axknowledge root."""

import argparse
import asyncio
import hmac
import ipaddress
import secrets
import signal
import socket
import sys
import tempfile
from pathlib import Path

import uvicorn
from redis.asyncio import Redis
from starlette.responses import Response

from backup import ephemeral
from dev import HOST, IMAGE
from mcp.server.mcpserver import MCPServer

from .storage_mcp import Storage, register


def application(db, token, host=HOST, network=ipaddress.ip_network(HOST)):
    auth = b"Bearer " + token.encode()
    server = MCPServer('ax-storage-sandbox')
    register(server.tool(), Storage(db))
    app = server.streamable_http_app(
        streamable_http_path="/storage",
        stateless_http=True,
        json_response=True,
        host=host,
        max_request_body_size=2 * 1024 * 1024,
    )

    async def guarded(scope, receive, send):
        if scope["type"] == "lifespan":
            return await app(scope, receive, send)
        headers = dict(scope["headers"])
        if (
            scope["path"] != "/storage"
            or ipaddress.ip_address(scope["client"][0]) not in network
            or b"origin" in headers
        ):
            return await Response(status_code=403)(scope, receive, send)
        if not hmac.compare_digest(headers.get(b"authorization", b""), auth):
            return await Response(status_code=401)(scope, receive, send)
        return await app(scope, receive, send)

    return guarded


async def main(verify, lan=None):
    host = str(lan.ip) if lan else HOST
    network = lan.network if lan else ipaddress.ip_network(HOST)
    with (
        socket.socket() as sock,
        tempfile.TemporaryDirectory(prefix="storage-local-") as tmp,
    ):
        sock.bind((host, 0 if verify else 18741))
        url = f"http://{host}:{sock.getsockname()[1]}/storage"
        token = secrets.token_hex(32)
        path = Path(tmp) / "storage-token"
        path.touch(mode=0o600)
        path.write_text(token)
        with ephemeral(image=IMAGE) as (_, port):
            if port == 16379:
                raise RuntimeError("Refusing production port")
            async with Redis(host=HOST, port=port, socket_timeout=5) as db:
                config = uvicorn.Config(
                    application(db, token, host, network),
                    host=host,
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
    parser.add_argument(
        "--lan",
        type=ipaddress.ip_interface,
        metavar="ADDRESS/PREFIX",
        help="serve only: bind to this LAN address and admit its network, e.g. 192.168.219.105/24",
    )
    args = parser.parse_args()
    if args.lan and args.command != "serve":
        parser.error("--lan is only for serve")
    # Exit through finally blocks so the disposable database container is removed.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        asyncio.run(main(args.command == "verify", args.lan))
    except KeyboardInterrupt:
        pass
