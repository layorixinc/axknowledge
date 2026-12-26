"""Local sandbox only. Do not import server modules before isolating the environment."""

import argparse
import ipaddress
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
    # The Rust toolchain stays where it is installed while HOME points at the sandbox.
    os.environ.setdefault("CARGO_HOME", str(Path.home() / ".cargo"))
    os.environ.setdefault("RUSTUP_HOME", str(Path.home() / ".rustup"))
    # The original test_live.py resolves Path.home(), unlike test_concurrency.py.
    os.environ.update(
        HOME=str(home),
        KG_HOME=str(home / ".local/share/axknowledge"),
        KG_HOST=bind,
        KG_LAN=str(lan.network) if lan else "127.0.0.0/8",
        KG_BACKUP_IMAGE=IMAGE,
        OPENBLAS_NUM_THREADS="1",
    )
    Path(os.environ["KG_HOME"]).mkdir(parents=True)
    with socket.socket() as sock:
        # A browser's connection to the previous dev server can linger in TIME_WAIT for a minute.
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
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
            from seed_demo import seed

            seed(knowledge(dbport))
        # WO-21: disposable storage tokens next to the server's data (paths printed, never values).
        data = Path(os.environ["KG_HOME"]) / f"db-{dbport}"
        data.mkdir(mode=0o700, exist_ok=True)
        tokens = {grade: data / f"storage-{grade}-token" for grade in ("admin", "general")}
        for path in tokens.values():
            path.touch(mode=0o600)
            path.write_text(secrets.token_hex(32))
        # WO-24: serve a client release built from this tree (untagged, for local checks).
        import release
        from axk import VERSION

        dist = Path(os.environ["KG_HOME"]) / "client-dist"
        release.build(ROOT, dist, release.manifest(ROOT, VERSION))
        os.environ["KG_CLIENT_DIST"] = str(dist)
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
                print(f"{url}/  |  dev sandbox ready (knowledge: no auth; storage tokens: "
                      f"{tokens['admin']} {tokens['general']})", flush=True)
                if proc.wait():
                    raise RuntimeError("Sandbox stopped unexpectedly")
            else:
                run("npm", "--prefix", "web", "run", "unit")
                # WO-29: the single-file axk; test_live compares it with Python axk on this server.
                cargo = ["cargo", "--quiet", "--locked", "--manifest-path", str(ROOT / "rust/Cargo.toml")]
                run(*cargo[:1], "test", *cargo[1:])
                run(*cargo[:1], "build", "--release", *cargo[1:])
                os.environ["AXK_RUST_BIN"] = str(ROOT / "rust/target/release" / ("axk.exe" if os.name == "nt" else "axk"))
                for script in ["test_live.py", "test_concurrency.py", "test_studio.py", "test_acceptance.py"]:
                    run(sys.executable, script)
                run(
                    sys.executable,
                    "-m",
                    "unittest",
                    "test_backup",
                    "test_graph_expand",
                    "test_segments",
                    "test_segments_db",
                    "test_search",
                "test_storage",
                "test_discovery",
                "test_release",
                "test_install",
                    "test_search_rank",
        "test_search_norm",
                    "test_relations",
                    "test_relations_db",
                    "test_errors",
                    "test_dedupe",
        "test_eval",
        "test_cli",
        "test_eval_modes",
        "test_wo09b",
                    "test_revisions",
                    "test_bulk",
                    "test_flight",
                    "test_capacity",
                    "test_incremental",
                    "test_enrollment",
                    "test_workflow",
                )
        finally:
            proc.terminate()
            # Open browser long-polls (`changes`, up to 15 s) delay a graceful exit; a supervisor
            # may SIGKILL this process meanwhile and skip removing the database container below.
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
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
