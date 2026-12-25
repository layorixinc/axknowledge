"""Run with .venv/bin/python test_studio.py after npm run build in web/."""

import os
import socket
import subprocess
import sys
import tempfile
import time

import httpx2 as httpx

import backup


def start(env):
    """Start server.py on a free loopback port; returns (process, port)."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    proc = subprocess.Popen(
        [sys.executable, "server.py"],
        env=dict(env, KG_HOST="127.0.0.1", KG_PORT=str(port)),
    )
    for _ in range(100):
        if proc.poll() is not None:
            raise RuntimeError("server exited")
        try:
            socket.create_connection(("127.0.0.1", port), timeout=1).close()
            return proc, port
        except OSError:
            time.sleep(0.1)
    raise RuntimeError("server did not start")


def stop(proc):
    proc.terminate()
    proc.wait(timeout=10)


def outside_lan(env):
    """A5: a client outside KG_LAN is refused everywhere, with or without credentials."""
    proc, port = start(dict(env, KG_LAN="10.0.0.0/8"))
    base = f"http://127.0.0.1:{port}"
    json_headers = {"Origin": base, "Content-Type": "application/json"}
    try:
        with httpx.Client(trust_env=False) as client:
            assert client.get(base + "/").status_code == 403
            assert client.post(base + "/mcp", json={}).status_code == 403
            assert client.post(base + "/api/spaces", json={}, headers=json_headers).status_code == 403
    finally:
        stop(proc)


def main():
    with backup.ephemeral() as (_, port), tempfile.TemporaryDirectory() as tmp:
        store = backup.knowledge(port)
        store.create("gamestudio")
        store.create("personal")
        for i in range(24):
            store.write(
                "gamestudio",
                dict(
                    subject="PX45",
                    relation="참고",
                    target=f"접지{i}",
                    fact="한글 자료",
                    source="test",
                ),
            )
        env = dict(os.environ, KG_HOME=tmp, KG_DB_PORT=str(port), KG_LAN="127.0.0.0/8")
        proc, web = start(env)
        try:
            subprocess.run(
                ["npm", "test"],
                cwd="web",
                env=dict(env, KG_HOST="127.0.0.1", KG_PORT=str(web)),
                check=True,
                timeout=70,
            )
        finally:
            stop(proc)
        outside_lan(env)
        print("PASS outside-LAN clients refused (/, /mcp, /api)")


if __name__ == "__main__":
    main()
