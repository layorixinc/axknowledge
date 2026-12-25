"""Local sandbox only. Do not import server modules before isolating the environment."""

import argparse
import ipaddress
import json
import os
import secrets
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

IMAGE = "falkordb/falkordb@sha256:581f33b16b77e4eaf07ad5c862c470d02bd53113b06aad9b8030620e730d8977"
ROOT = Path(__file__).resolve().parent
HOST = "127.0.0.1"


def run(*args):
    subprocess.run(args, check=True)


def sandbox(home, command, lan=None):
    from backup import docker, knowledge
    from falkordb import FalkorDB

    # The database container always stays on loopback; only the web/MCP server may face the LAN.
    bind = str(lan.ip) if lan else HOST
    # The original test_live.py resolves Path.home(), unlike test_concurrency.py.
    os.environ.update(
        HOME=str(home),
        KG_HOME=str(home / ".local/share/knowledge-service"),
        KG_HOST=bind,
        KG_LAN=str(lan.network) if lan else "127.0.0.0/8",
        KG_BACKUP_IMAGE=IMAGE,
        OPENBLAS_NUM_THREADS="1",
    )
    data = Path(os.environ["KG_HOME"])
    data.mkdir(parents=True)
    grants = {"token": {"*": "write"}, "studio-reader": {"gamestudio": "read"}}
    (data / "access.json").write_text(json.dumps(grants))
    for filename in grants:
        (data / filename).write_text(secrets.token_hex(32))
    with socket.socket() as sock:
        sock.bind((bind, 0 if command == "verify" else 18743))
        port = sock.getsockname()[1]
    url = f"http://{bind}:{port}"
    db = docker("run", "-d", "--rm", "--memory", "2g", "-p", HOST + "::6379", IMAGE)
    try:
        dbport = int(docker("port", db, "6379/tcp").splitlines()[0].split(":")[-1])
        if dbport == 16379:
            raise RuntimeError("Reserved database port")
        os.environ.update(
            KG_DB_PORT=str(dbport),
            KG_DB_CONTAINER=db,
            KG_PORT=str(port),
            KG_URL=url + "/mcp",
            KG_TEST_URL=url + "/mcp",
            KG_TOKEN_FILE=str(data / "token"),
        )
        from redis.exceptions import ConnectionError, BusyLoadingError

        for _ in range(100):
            try:
                client = FalkorDB(host=HOST, port=dbport, socket_timeout=2)
                if client.connection.ping():
                    break
            except (ConnectionError, BusyLoadingError):
                time.sleep(0.1)
        else:
            raise RuntimeError("Sandbox database startup timed out")
        if command == "serve":
            store = knowledge(dbport)
            store.create("gamestudio")
            store.create("project:demo")
            rows = [
                store.write(
                    "gamestudio",
                    dict(subject=s, relation=r, target=t, fact=f, source="local:demo"),
                )
                for s, r, t, f in [
                    ("보행", "검증", "접지", "발이 지면에서 미끄러지는지 확인한다."),
                    ("보행", "사용", "루프", "첫 자세와 마지막 자세를 비교한다."),
                    ("접지", "측정", "오차", "테스트용 측정 기준이다."),
                ]
            ]
            store.link("gamestudio", rows[0]["id"], "참조", rows[1]["id"])
        proc = subprocess.Popen([sys.executable, "-B", "server.py"])
        try:
            for _ in range(150):
                if proc.poll() is not None:
                    raise RuntimeError("Sandbox server exited")
                try:
                    socket.create_connection((bind, port), timeout=1).close()
                    break
                except OSError:
                    time.sleep(0.1)
            else:
                raise RuntimeError("Sandbox server startup timed out")
            if command == "serve":
                print(f"{url}/  |  temporary token file: {data / 'token'}", flush=True)
                if proc.wait():
                    raise RuntimeError("Sandbox stopped unexpectedly")
            else:
                for script in ["test_live.py", "test_concurrency.py", "test_studio.py"]:
                    run(sys.executable, script)
                run(
                    sys.executable,
                    "-m",
                    "unittest",
                    "test_backup",
                    "test_search",
                    "test_flight",
                    "test_capacity",
                    "test_incremental",
                    "test_enrollment",
                    "test_workflow",
                )
        finally:
            proc.terminate()
            proc.wait(timeout=25)
    finally:
        subprocess.run(
            ["docker", "rm", "-f", db], check=True, stdout=subprocess.DEVNULL
        )


def main():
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
    os.chdir(ROOT)
    os.umask(0o077)
    for key in list(os.environ):
        if key.startswith("KG_"):
            del os.environ[key]
    run("npm", "--prefix", "web", "run", "build")
    os.environ.setdefault("DOCKER_CONFIG", str(Path.home() / ".docker"))
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    with tempfile.TemporaryDirectory(prefix="ks-local-") as path:
        sandbox(Path(path), args.command, args.lan)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
