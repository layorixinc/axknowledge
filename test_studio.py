"""Run with .venv/bin/python test_studio.py after npm run build in web/."""

import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import backup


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
        home = Path(tmp)
        for role in ["reader", "writer"]:
            (home / role).write_text(secrets.token_hex(32))
        (home / "access.json").write_text(
            json.dumps({"reader": {"gamestudio": "read"}, "writer": {"*": "write"}})
        )
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            addr = sock.getsockname()
        env = dict(
            os.environ,
            KG_HOME=tmp,
            KG_HOST=addr[0],
            KG_PORT=str(addr[1]),
            KG_DB_PORT=str(port),
            KG_LAN="127.0.0.0/8",
        )
        proc = subprocess.Popen([sys.executable, "server.py"], env=env)
        try:
            for _ in range(100):
                if proc.poll() is not None:
                    raise RuntimeError("server exited")
                try:
                    socket.create_connection(addr, timeout=1).close()
                    break
                except OSError:
                    time.sleep(0.1)
            subprocess.run(["npm", "test"], cwd="web", env=env, check=True, timeout=70)
        finally:
            proc.terminate()
            proc.wait(timeout=10)


if __name__ == "__main__":
    main()
