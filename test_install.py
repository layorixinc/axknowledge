"""WO-26 installer in a throwaway HOME against a local HTTP server: .venv/bin/python -m unittest test_install

Uses this repository's virtualenv python (--no-venv) so no package download is needed.
"""

import functools
import http.server
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

import release

ROOT = Path(__file__).resolve().parent
INSTALL = ROOT / "client/install.py"


def make_release(base, version, tamper=None):
    """A dist directory for `version` built from a copy of this tree; `tamper(tree)` edits the copy."""
    tree = base / f"tree-{version}"
    for rel in [*release.CLIENT_FILES, *release.SIDE_FILES.values()]:
        (tree / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / rel, tree / rel)
    axk = tree / "axk.py"
    axk.write_text(re.sub(r'^VERSION = "[^"]+"', f'VERSION = "{version}"', axk.read_text(), flags=re.M))
    if tamper:
        tamper(tree)
    m = release.manifest(tree, version, "v" + version)
    dist = base / f"dist-{version}"
    release.build(tree, dist, m)
    return dist


class Installer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = Path(tempfile.mkdtemp())
        cls.v1 = make_release(cls.base, "1.0.0")
        cls.v2 = make_release(cls.base, "2.0.0", lambda t: (t / "axk.py").write_text('VERSION = "2.0.0"\ndef broken(:\n'))
        cls.serving = cls.v1

        class Handler(http.server.SimpleHTTPRequestHandler):
            def translate_path(self, path):
                return str(cls.serving / path.removeprefix("/client/"))

            def log_message(self, *args):
                pass

        cls.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        cls.server = f"http://127.0.0.1:{cls.httpd.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        shutil.rmtree(cls.base)

    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        type(self).serving = self.v1

    def tearDown(self):
        shutil.rmtree(self.home)

    def run_installer(self, *args, dist=None, ok=True):
        dist = dist or self.v1
        command = [sys.executable, str(INSTALL), *args]
        if args[0] == "install":
            command += ["--manifest-url", (dist / "manifest.json").as_uri(), "--server", self.server,
                        "--no-venv", "--python", sys.executable, "--yes"]
        else:
            command += ["--yes"]
        env = dict(os.environ, HOME=str(self.home))
        env.pop("KG_URL", None)
        proc = subprocess.run(command, env=env, capture_output=True, text=True, timeout=120)
        self.assertEqual(proc.returncode == 0, ok, proc.stdout + proc.stderr)
        return proc

    @property
    def mcp(self):
        return json.loads((self.home / ".omp/agent/mcp.json").read_text())

    def snapshot(self):
        return sorted(str(p.relative_to(self.home)) for p in self.home.rglob("*"))

    def test_i1_i2_install_twice_keeps_other_settings(self):
        config = self.home / ".omp/agent/mcp.json"
        config.parent.mkdir(parents=True)
        config.write_text(json.dumps({"mcpServers": {"other": {"type": "http", "url": "http://x/mcp"}}}))
        self.run_installer("install", "--tag", "v1.0.0")
        servers = self.mcp["mcpServers"]
        self.assertEqual(servers["other"], {"type": "http", "url": "http://x/mcp"})
        self.assertEqual(servers["ax"], {"type": "http", "url": self.server + "/mcp"})
        self.assertTrue(list(config.parent.glob("mcp.json.axk-backup-*")))
        launcher = self.home / ".local/bin/axk"
        self.assertIn("axk-client launcher", launcher.read_text())
        self.assertTrue((self.home / ".omp/agent/skills/axknowledge/SKILL.md").is_file())
        self.assertTrue((self.home / ".omp/agent/extensions/axknowledge-policy.ts").is_file())
        out = subprocess.run([str(launcher), "--help"], capture_output=True, text=True, env=dict(os.environ, HOME=str(self.home)))
        self.assertEqual(out.returncode, 0, out.stderr)
        before = self.snapshot()
        again = self.run_installer("install", "--tag", "v1.0.0")
        self.assertIn("already installed", again.stdout)
        self.assertEqual(self.snapshot(), before)

    def test_i3_a_different_ax_entry_is_never_overwritten(self):
        config = self.home / ".omp/agent/mcp.json"
        config.parent.mkdir(parents=True)
        original = {"mcpServers": {"ax": {"type": "http", "url": "http://elsewhere/mcp"}}}
        config.write_text(json.dumps(original))
        proc = self.run_installer("install", "--tag", "v1.0.0", ok=False)
        self.assertIn("ax", proc.stderr)
        self.assertEqual(json.loads(config.read_text()), original)
        self.assertFalse((self.home / ".local/share/axk-client").exists())

    def test_i4_tampered_package_changes_nothing(self):
        bad = self.base / "dist-bad"
        shutil.copytree(self.v1, bad, dirs_exist_ok=True)
        with open(bad / "axk-client.zip", "ab") as f:
            f.write(b"x")
        type(self).serving = bad
        proc = self.run_installer("install", "--tag", "v1.0.0", dist=self.v1, ok=False)
        self.assertIn("SHA-256", proc.stderr)
        self.assertEqual(self.snapshot(), [])

    def test_i8_a_python_without_venv_is_refused_before_any_change(self):
        fake = self.home / "python-without-venv"
        fake.write_text("#!/bin/sh\nexit 1\n")
        fake.chmod(0o755)
        command = [sys.executable, str(INSTALL), "install", "--tag", "v1.0.0", "--manifest-url",
                   (self.v1 / "manifest.json").as_uri(), "--server", self.server, "--python", str(fake), "--yes"]
        proc = subprocess.run(command, env=dict(os.environ, HOME=str(self.home)), capture_output=True, text=True)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("python3-venv", proc.stderr)
        self.assertEqual(self.snapshot(), ["python-without-venv"])

    def test_i5_failed_update_keeps_the_working_version(self):
        self.run_installer("install", "--tag", "v1.0.0")
        type(self).serving = self.v2
        proc = self.run_installer("install", "--tag", "v2.0.0", dist=self.v2, ok=False)
        self.assertIn("check failed", proc.stderr)
        state = json.loads((self.home / ".local/share/axk-client/installed.json").read_text())
        self.assertEqual(state["version"], "1.0.0")
        self.assertEqual((self.home / ".local/share/axk-client/current").resolve().name, "1.0.0")
        self.assertFalse((self.home / ".local/share/axk-client/releases/2.0.0").exists())

    def test_i6_uninstall_removes_only_what_it_installed(self):
        rules = self.home / ".local/share/axknowledge/projects.json"
        rules.parent.mkdir(parents=True)
        rules.write_text("{}")
        token = self.home / "given-token"
        token.write_text("t" * 64)
        self.run_installer("install", "--tag", "v1.0.0", "--storage-token-file", str(token))
        mine = self.home / ".omp/agent/skills/mine"
        mine.mkdir(parents=True)
        self.run_installer("uninstall")
        self.assertEqual(self.mcp["mcpServers"], {})
        for gone in [".local/bin/axk", ".omp/agent/skills/axknowledge", ".omp/agent/extensions/axknowledge-policy.ts",
                     ".local/share/axk-client"]:
            self.assertFalse((self.home / gone).exists(), gone)
        self.assertTrue(rules.exists() and mine.exists())
        self.assertTrue((self.home / ".config/ax/storage-token").exists())

    def test_i7_mcp_only_with_storage_token(self):
        token = self.home / "given-token"
        token.write_text("t" * 64 + "\n")
        self.run_installer("install", "--tag", "v1.0.0", "--mode", "mcp", "--storage-token-file", str(token))
        stored = self.home / ".config/ax/storage-token"
        self.assertEqual(stored.stat().st_mode & 0o777, 0o600)
        self.assertEqual(stored.parent.stat().st_mode & 0o777, 0o700)
        header = self.mcp["mcpServers"]["ax"]["headers"]["Authorization"]
        self.assertTrue(header.startswith("!") and "storage-token" in header and "t" * 64 not in header)
        self.assertFalse((self.home / ".local/bin/axk").exists())
        self.assertFalse((self.home / ".local/share/axk-client/releases").exists())


if __name__ == "__main__":
    unittest.main()
