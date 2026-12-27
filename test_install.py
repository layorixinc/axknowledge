"""WO-26 installer in a throwaway HOME against a local HTTP server: .venv/bin/python -m unittest test_install

Uses the running python (--no-venv) so no package download is needed. Runs on Linux, macOS and Windows
(CI: .github/workflows/client.yml); on Windows the per-user environment goes to a file, not the registry.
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
WINDOWS = os.name == "nt"
LAUNCHER = ".local/bin/axk.cmd" if WINDOWS else ".local/bin/axk"


def make_release(base, version, tamper=None):
    """A dist directory for `version` built from a copy of this tree; `tamper(tree)` edits the copy."""
    tree = base / f"tree-{version}"
    for rel in [*release.CLIENT_FILES, *release.SIDE_FILES.values()]:
        (tree / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / rel, tree / rel)
    axk = tree / "axk.py"
    axk.write_text(re.sub(r'^VERSION = "[^"]+"', f'VERSION = "{version}"', axk.read_text(), flags=re.M))
    (tree / "rust").mkdir(exist_ok=True)
    (tree / "rust/Cargo.toml").write_text(f'[package]\nname = "axk"\nversion = "{version}"\n')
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
        # USERPROFILE is Path.home() on Windows; the user environment file stands in for HKCU\Environment.
        self.env = dict(os.environ, HOME=str(self.home), USERPROFILE=str(self.home),
                        AXK_USER_ENV_FILE=str(self.home.parent / (self.home.name + "-user-env.json")))
        self.env.pop("KG_URL", None)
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
        proc = subprocess.run(command, env=self.env, capture_output=True, text=True, timeout=120)
        self.assertEqual(proc.returncode == 0, ok, proc.stdout + proc.stderr)
        return proc

    @property
    def user_env(self):
        path = Path(self.env["AXK_USER_ENV_FILE"])
        return json.loads(path.read_text()) if path.exists() else {}

    @property
    def mcp(self):
        return json.loads((self.home / ".omp/agent/mcp.json").read_text())

    def snapshot(self):
        return sorted(str(p.relative_to(self.home)) for p in self.home.rglob("*"))

    def old_windows_install(self, env_value):
        """The 0.3.0 Windows layout: the header names a user environment variable holding the value."""
        stored = self.home / ".config/ax/storage-token"
        stored.parent.mkdir(parents=True)
        stored.write_text("t" * 64 + "\n")
        entry = {"type": "http", "url": self.server + "/mcp", "headers": {"Authorization": "AX_STORAGE_AUTHORIZATION"}}
        config = self.home / ".omp/agent/mcp.json"
        config.parent.mkdir(parents=True)
        config.write_text(json.dumps({"mcpServers": {"ax": entry}}))
        state = self.home / ".local/share/axk-client/installed.json"
        state.parent.mkdir(parents=True)
        state.write_text(json.dumps(dict(version="0.3.0", tag="v0.3.0", mode="mcp", token=str(stored), release=None,
                                         mcp=dict(config=str(config), entry=entry), owned={})))
        Path(self.env["AXK_USER_ENV_FILE"]).write_text(json.dumps({"AX_STORAGE_AUTHORIZATION": env_value}))
        return stored

    def test_m1_update_from_the_windows_environment_variable(self):
        # WO-30: decided by the install record, so this runs on every OS.
        stored = self.old_windows_install("Bearer " + "t" * 64)
        out = self.run_installer("install", "--tag", "v1.0.0", "--mode", "mcp").stdout
        self.assertIn("remove the per-user environment variable AX_STORAGE_AUTHORIZATION", out)
        self.assertNotIn("restart OMP", out)
        header = self.mcp["mcpServers"]["ax"]["headers"]["Authorization"]
        self.assertEqual(header, "!printf 'Bearer %s' \"$(cat '" + str(stored).replace("\\", "/") + "')\"")
        self.assertEqual(self.user_env, {})

    def test_m2_a_foreign_environment_value_stays(self):
        self.old_windows_install("set by the user")
        self.run_installer("install", "--tag", "v1.0.0", "--mode", "mcp")
        self.assertEqual(self.user_env, {"AX_STORAGE_AUTHORIZATION": "set by the user"})

    def test_m3_uninstall_removes_the_old_environment_variable(self):
        self.old_windows_install("Bearer " + "t" * 64)
        self.run_installer("uninstall")
        self.assertEqual(self.user_env, {})
        self.assertEqual(self.mcp["mcpServers"], {})

    def test_h1_h2_header_and_client_agree(self):
        sys.path.insert(0, str(ROOT / "client"))
        try:
            import install
        finally:
            sys.path.pop(0)
        import axk
        windows = "C:\\Users\\Kim Lee\\.config\\ax\\storage-token"
        self.assertEqual(install.token_header(windows, windows=True),
                         "!printf 'Bearer %s' \"$(cat 'C:/Users/Kim Lee/.config/ax/storage-token')\"")
        for path, win in ((windows, True), ("/home/a b/.config/ax/storage-token", False)):
            self.assertEqual(install.token_header(path, windows=win), axk.token_header(path, windows=win))
        with self.assertRaises(install.Stop):
            install.token_header("/home/o'neil/.config/ax/storage-token", windows=False)

    def test_i1_i2_install_twice_keeps_other_settings(self):
        config = self.home / ".omp/agent/mcp.json"
        config.parent.mkdir(parents=True)
        config.write_text(json.dumps({"mcpServers": {"other": {"type": "http", "url": "http://x/mcp"}}}))
        self.run_installer("install", "--tag", "v1.0.0")
        servers = self.mcp["mcpServers"]
        self.assertEqual(servers["other"], {"type": "http", "url": "http://x/mcp"})
        self.assertEqual(servers["ax"], {"type": "http", "url": self.server + "/mcp"})
        self.assertTrue(list(config.parent.glob("mcp.json.axk-backup-*")))
        launcher = self.home / LAUNCHER
        self.assertIn("axk-client launcher", launcher.read_text())
        self.assertTrue((self.home / ".omp/agent/skills/axknowledge/SKILL.md").is_file())
        self.assertTrue((self.home / ".omp/agent/extensions/axknowledge-policy.ts").is_file())
        out = subprocess.run([str(launcher), "--version"], capture_output=True, text=True, env=self.env)
        self.assertEqual((out.returncode, out.stdout.strip()), (0, "axk 1.0.0"), out.stderr)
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
        fake.write_text("#!/bin/sh\nexit 1\n")  # on Windows not even runnable: refused the same way
        fake.chmod(0o755)
        command = [sys.executable, str(INSTALL), "install", "--tag", "v1.0.0", "--manifest-url",
                   (self.v1 / "manifest.json").as_uri(), "--server", self.server, "--python", str(fake), "--yes"]
        proc = subprocess.run(command, env=self.env, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("python3-venv", proc.stderr)
        self.assertEqual(self.snapshot(), ["python-without-venv"])

    def test_i11_an_old_python_is_refused_before_any_change(self):
        old = Path(tempfile.mkdtemp())
        try:
            subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(old / "v")], check=True)
            # A Python that reports itself older than 3.11.
            site = next((old / "v").rglob("site-packages"))
            (site / "sitecustomize.py").write_text("import sys\nsys.version_info = (3, 10, 0)\n")
            python = old / "v" / ("Scripts/python.exe" if WINDOWS else "bin/python")
            command = [sys.executable, str(INSTALL), "install", "--tag", "v1.0.0", "--manifest-url",
                       (self.v1 / "manifest.json").as_uri(), "--server", self.server, "--python", str(python), "--yes"]
            proc = subprocess.run(command, env=self.env, capture_output=True, text=True, timeout=120)
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            self.assertIn("3.11", proc.stderr)
            self.assertEqual(self.snapshot(), [])
        finally:
            shutil.rmtree(old)

    def test_i5_failed_update_keeps_the_working_version(self):
        self.run_installer("install", "--tag", "v1.0.0")
        type(self).serving = self.v2
        proc = self.run_installer("install", "--tag", "v2.0.0", dist=self.v2, ok=False)
        self.assertIn("check failed", proc.stderr)
        state = json.loads((self.home / ".local/share/axk-client/installed.json").read_text())
        self.assertEqual(state["version"], "1.0.0")
        out = subprocess.run([str(self.home / LAUNCHER), "--version"], capture_output=True, text=True, env=self.env)
        self.assertEqual(out.stdout.strip(), "axk 1.0.0", out.stderr)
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
        self.assertEqual(self.user_env, {})
        for gone in [LAUNCHER, ".omp/agent/skills/axknowledge", ".omp/agent/extensions/axknowledge-policy.ts",
                     ".local/share/axk-client"]:
            self.assertFalse((self.home / gone).exists(), gone)
        self.assertTrue(rules.exists() and mine.exists())
        self.assertTrue((self.home / ".config/ax/storage-token").exists())

    def test_i7_mcp_only_with_storage_token(self):
        token = self.home / "given-token"
        token.write_text("t" * 64 + "\n")
        self.run_installer("install", "--tag", "v1.0.0", "--mode", "mcp", "--storage-token-file", str(token))
        stored = self.home / ".config/ax/storage-token"
        self.assertEqual(stored.read_text().strip(), "t" * 64)
        header = self.mcp["mcpServers"]["ax"]["headers"]["Authorization"]
        self.assertNotIn("t" * 64, header)
        # WO-30: the same header command on every OS, reading the private file; no user environment variable.
        self.assertEqual(header, "!printf 'Bearer %s' \"$(cat '" + str(stored).replace("\\", "/") + "')\"")
        self.assertEqual(self.user_env, {})
        if not WINDOWS:
            self.assertEqual(stored.stat().st_mode & 0o777, 0o600)
            self.assertEqual(stored.parent.stat().st_mode & 0o777, 0o700)
            value = subprocess.run(["sh", "-c", header[1:]], capture_output=True, text=True, env=self.env).stdout
            self.assertEqual(value, "Bearer " + "t" * 64)
        self.assertFalse((self.home / LAUNCHER).exists())
        self.assertFalse((self.home / ".local/share/axk-client/releases").exists())

    @unittest.skipIf(WINDOWS, "0.1.x was Linux-only")
    def test_i9_update_from_the_linked_0_1_layout(self):
        # 0.1.x linked the skill and extension into its release folder; those links are the installer's own.
        self.run_installer("install", "--tag", "v1.0.0")
        data = self.home / ".local/share/axk-client"
        state = json.loads((data / "installed.json").read_text())
        old = data / "releases/0.1.1"
        shutil.copytree(data / "releases/1.0.0", old)
        for path, target in [(".omp/agent/skills/axknowledge", old / "skills/axknowledge"),
                             (".omp/agent/extensions/axknowledge-policy.ts", old / "axknowledge-policy.ts")]:
            p = self.home / path
            shutil.rmtree(p) if p.is_dir() else p.unlink()
            p.symlink_to(target)
        state.update(version="0.1.1", tag="v0.1.1", owned={"launcher": "x", "skill": "x", "extension": "x"})
        (data / "installed.json").write_text(json.dumps(state))
        self.run_installer("install", "--tag", "v1.0.0")
        skill = self.home / ".omp/agent/skills/axknowledge"
        self.assertFalse(skill.is_symlink())
        self.assertTrue((skill / "SKILL.md").is_file())
        self.run_installer("uninstall")
        self.assertFalse(skill.exists() or (self.home / ".omp/agent/extensions/axknowledge-policy.ts").exists())

    @unittest.skipUnless(os.environ.get("AXK_REAL_VENV"), "CI only: creates a virtualenv and downloads packages")
    def test_i10_real_virtualenv_install(self):
        command = [sys.executable, str(INSTALL), "install", "--tag", "v1.0.0", "--manifest-url",
                   (self.v1 / "manifest.json").as_uri(), "--server", self.server, "--yes"]
        proc = subprocess.run(command, env=self.env, capture_output=True, text=True, timeout=900)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        launcher = str(self.home / LAUNCHER)
        out = subprocess.run([launcher, "--version"], capture_output=True, text=True, env=self.env)
        self.assertEqual(out.stdout.strip(), "axk 1.0.0", out.stderr)
        # The MCP client stack imports and reports an unreachable server as a connection error (exit 3).
        out = subprocess.run([launcher, "space_list"], capture_output=True, text=True,
                             env=dict(self.env, KG_URL="http://127.0.0.1:9/mcp", KG_TIMEOUT="5"))
        self.assertEqual(out.returncode, 3, out.stdout + out.stderr)
        self.assertIn("error", json.loads(out.stderr))
        # Korean text survives the console on every OS.
        out = subprocess.run([launcher, "storage", "put", "global/n/t", "--kind", "text"], input="한글",
                             capture_output=True, text=True, encoding="utf-8", env=dict(self.env, KG_URL="http://127.0.0.1:9/mcp"))
        self.assertNotIn("UnicodeEncodeError", out.stderr)
        self.run_installer("uninstall")
        self.assertFalse((self.home / LAUNCHER).exists())


if __name__ == "__main__":
    unittest.main()
