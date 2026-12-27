#!/usr/bin/env python3
"""axk client installer (WO-26). Linux, macOS and Windows. The installer runs on any Python 3; axk needs Python 3.11+.

  python3 install.py install --tag v0.2.0 [--mode full|mcp] [--storage-token-file FILE]
  python3 install.py uninstall [--remove-token]
  (Windows: py install.py ...)

Trust: the release manifest is read from the Git tag on GitHub over HTTPS; the package itself comes
from the LAN server and must match the manifest's SHA-256. Nothing changes before the plan is shown
and approved (or --yes). Existing settings are backed up and never overwritten; an update that fails
its check leaves the previous version active. Tokens are copied to a private file and only referenced.
"""

import argparse
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

REPO_RAW = "https://raw.githubusercontent.com/layorixinc/axknowledge/{tag}/client/manifest.json"
SERVER = "http://192.168.219.105:8742"
WINDOWS = os.name == "nt"
PLATFORM = "windows" if WINDOWS else "macos" if sys.platform == "darwin" else "linux"
MARKER = "axk-client launcher (installed by install.py)"
HOME = Path.home()
DATA = HOME / ".local/share/axk-client"
STATE = DATA / "installed.json"
BIN = HOME / ".local/bin"
LAUNCHER = BIN / ("axk.cmd" if WINDOWS else "axk")
OMP = HOME / ".omp/agent"
SKILL_DIR = OMP / "skills/axknowledge"
SKILL_MARK = ".axk-client"
EXTENSION = OMP / "extensions/axknowledge-policy.ts"
TOKEN = HOME / ".config/ax/storage-token"
# The 0.3.0 Windows header: the name of a user environment variable holding the bearer value (WO-30
# replaced it; install and uninstall remove the variable an earlier install set).
TOKEN_ENV = "AX_STORAGE_AUTHORIZATION"


class Stop(Exception):
    """Refuse to continue; nothing (more) is changed."""


def fetch(url, limit=8 * 1024 * 1024):
    if urllib.parse.urlparse(url).scheme not in ("https", "http", "file"):
        raise Stop(f"unsupported URL {url}")
    with urllib.request.urlopen(url, timeout=30) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise Stop(f"{url} is larger than expected")
    return data


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def load_state():
    return json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else None


def token_header(path, windows=WINDOWS):
    """WO-30: the Authorization header OMP runs through its built-in brush shell on every OS. The token
    stays in its private file; on Windows '\\' becomes '/' so brush does not read it as an escape."""
    path = str(path).replace("\\", "/") if windows else str(path)
    if "'" in path:
        raise Stop(f"the storage token path {path} contains a quote; use the MCP-only setup in /mcp.md")
    return f"!printf 'Bearer %s' \"$(cat '{path}')\""


def mcp_entry(url, token):
    entry = {"type": "http", "url": url}
    if token:
        entry["headers"] = {"Authorization": token_header(TOKEN)}
    return entry


def old_env(state):
    """Whether the user environment variable holds the bearer value an 0.3.0 install put there."""
    header = ((state or {}).get("mcp", {}).get("entry") or {}).get("headers", {}).get("Authorization")
    return header == TOKEN_ENV and (user_env(TOKEN_ENV) or "").startswith("Bearer ")


def read_config(path):
    if not path.exists():
        return {"mcpServers": {}}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data.get("mcpServers", {}), dict):
        raise Stop(f"{path}: mcpServers is not an object")
    data.setdefault("mcpServers", {})
    return data


def write_config(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        shutil.copy2(path, path.with_name(f"{path.name}.axk-backup-{time.strftime('%Y%m%dT%H%M%S')}"))
    tmp = path.with_name(path.name + ".axk-tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def owned(path, state):
    """Whether `path` is something this installer put there (so it may replace or remove it)."""
    if path.is_symlink():  # 0.1.x linked the skill and extension into its release folder
        return str(os.readlink(path)).startswith(str(DATA))
    if path == LAUNCHER:
        return path.is_file() and MARKER in path.read_text(encoding="utf-8", errors="replace")
    if path == SKILL_DIR:
        return (path / SKILL_MARK).is_file()
    if path == EXTENSION:
        recorded = ((state or {}).get("owned") or {}).get("extension_sha256")
        return path.is_file() and recorded == sha256(path.read_bytes())
    return False


def user_env(name, value=None, delete=False):
    """Read, set or delete a per-user environment variable (Windows registry, HKCU\\Environment)."""
    stand_in = os.environ.get("AXK_USER_ENV_FILE")  # tests: a JSON file instead of the registry
    if stand_in:
        path = Path(stand_in)
        values = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        if value is None and not delete:
            return values.get(name)
        values.pop(name, None) if delete else values.update({name: value})
        path.write_text(json.dumps(values), encoding="utf-8")
        return None
    import ctypes
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as key:
        if value is None and not delete:
            try:
                return winreg.QueryValueEx(key, name)[0]
            except FileNotFoundError:
                return None
        if delete:
            try:
                winreg.DeleteValue(key, name)
            except FileNotFoundError:
                pass
        else:
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)
    # Tell running programs (Explorer, new terminals) that the environment changed.
    ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x1A, 0, "Environment", 2, 5000, None)


def venv_python(folder):
    return folder / ("Scripts/python.exe" if WINDOWS else "bin/python")


def python_ok(python):
    """Check before changing anything that `python` is Python 3.11+ (the MCP client packages need it)."""
    try:
        out = subprocess.run([python, "-c", "import sys; print(sys.version_info >= (3, 11))"],
                             capture_output=True, text=True, timeout=60).stdout.strip()
    except OSError:
        out = ""
    if out == "False":
        raise Stop(f"{python} is older than Python 3.11; pass --python with Python 3.11 or newer")


def venv_works(python):
    """Check before changing anything that `python -m venv` can build an environment with pip."""
    with tempfile.TemporaryDirectory(prefix="axk-venv-check-") as tmp:
        try:
            ok = subprocess.run([python, "-m", "venv", str(Path(tmp, "v"))], capture_output=True,
                                timeout=180).returncode == 0
        except OSError:
            ok = False
    if not ok:
        raise Stop(f"{python} -m venv does not work here (Debian/Ubuntu: sudo apt install python3-venv), "
                   "or pass --python with another Python 3.11+")


def plan_items(a, manifest, state):
    """What install would change, or Stop when something it must not touch is in the way."""
    items = []
    config = read_config(a.omp_config)
    token = a.storage_token_file or (state or {}).get("token")
    entry = mcp_entry(a.mcp_url, token)
    current = config["mcpServers"].get("ax")
    if current is None:
        items.append(f"add MCP server 'ax' -> {a.mcp_url} in {a.omp_config} (backup first)")
    elif current != entry and current != (state or {}).get("mcp", {}).get("entry"):
        raise Stop(f"{a.omp_config} already has a different 'ax' server; remove or rename it first")
    elif current != entry:
        items.append(f"update MCP server 'ax' in {a.omp_config} (backup first)")
    if a.storage_token_file:
        items.append(f"copy storage token to {TOKEN} (private to this user)")
    if old_env(state):
        items.append(f"remove the per-user environment variable {TOKEN_ENV} (the MCP setting reads the token file now)")
    if a.mode == "full":
        python_ok(a.python)
        if not a.no_venv:
            venv_works(a.python)
        items.append(f"unpack axk {manifest['version']} into {DATA / 'releases' / manifest['version']}")
        items.append("create a virtualenv and install client/requirements-client.txt" if not a.no_venv
                     else f"use the existing interpreter {a.python}")
        for path in (LAUNCHER, SKILL_DIR, EXTENSION):
            if path.exists() or path.is_symlink():
                if not owned(path, state):
                    raise Stop(f"{path} exists and was not installed by this installer; move it away first")
                items.append(f"update {path}")
            else:
                items.append(f"create {path}")
        if str(BIN) not in os.environ.get("PATH", "").split(os.pathsep):
            items.append(f"note: {BIN} is not on PATH; add it to run 'axk' by name")
    return items


def confirm(items, yes):
    print("Planned changes:")
    for item in items:
        print("  -", item)
    if yes:
        return
    if not sys.stdin.isatty():
        raise Stop("no terminal to confirm; rerun with --yes after reviewing the plan")
    if input("Apply? [y/N] ").strip().lower() != "y":
        raise Stop("cancelled")


def unpack(zip_data, manifest, target):
    with zipfile.ZipFile(io.BytesIO(zip_data)) as z:
        names = sorted(z.namelist())
        if names != sorted(manifest["contents"]):
            raise Stop("package contents differ from the manifest")
        for name in names:
            data = z.read(name)
            if sha256(data) != manifest["contents"][name]:
                raise Stop(f"{name}: SHA-256 differs from the manifest")
            path = target / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            path.chmod(0o755 if name == "axk.py" else 0o644)


def prepare(a, manifest, zip_data):
    """Unpack into a new release folder, build its environment and check it; on any failure the
    folder is removed and the active version stays as it was."""
    version = manifest["version"]
    final = DATA / "releases" / version
    if final.exists():
        shutil.rmtree(final)  # an earlier incomplete attempt; the active release is never this folder
    staging = Path(tempfile.mkdtemp(prefix=f".{version}-", dir=DATA / "releases"))
    try:
        unpack(zip_data, manifest, staging)
        os.replace(staging, final)
        python = a.python
        if not a.no_venv:
            subprocess.run([a.python, "-m", "venv", str(final / "venv")], check=True)
            python = str(venv_python(final / "venv"))
            subprocess.run([python, "-m", "pip", "install", "--quiet", "--disable-pip-version-check",
                            "-r", str(final / "client/requirements-client.txt")], check=True)
        check = subprocess.run([python, str(final / "axk.py"), "--version"], capture_output=True, text=True)
        if check.returncode != 0 or check.stdout.strip() != f"axk {version}":
            raise Stop(f"check failed for axk {version}: {(check.stderr or check.stdout).strip()[-300:]}")
        return final, python
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        shutil.rmtree(final, ignore_errors=True)
        raise


def write_launcher(python, release):
    BIN.mkdir(parents=True, exist_ok=True)
    if WINDOWS:
        LAUNCHER.write_text(f'@echo off\r\nrem {MARKER}\r\n"{python}" "{release / "axk.py"}" %*\r\n', encoding="utf-8")
    else:
        LAUNCHER.write_text(f'#!/bin/sh\n# {MARKER}\nexec "{python}" "{release / "axk.py"}" "$@"\n', encoding="utf-8")
        LAUNCHER.chmod(0o755)


def remove(path):
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.is_dir():
        shutil.rmtree(path)


def place_skill_and_extension(release, version):
    # Copies, not links: Windows creates symlinks only with Developer Mode or as administrator.
    remove(SKILL_DIR)
    remove(EXTENSION)
    shutil.copytree(release / "skills/axknowledge", SKILL_DIR)
    (SKILL_DIR / SKILL_MARK).write_text(version + "\n", encoding="utf-8")
    EXTENSION.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(release / "axknowledge-policy.ts", EXTENSION)
    return sha256(EXTENSION.read_bytes())


def store_token(source):
    value = Path(source).read_text(encoding="utf-8").strip()
    if len(value) < 32:
        raise Stop("the token file does not hold a token")
    TOKEN.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(TOKEN.parent, 0o700)
    fd = os.open(TOKEN, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(value + "\n")
    os.chmod(TOKEN, 0o600)
    return str(TOKEN)


def install(a):
    state = load_state()
    manifest = json.loads(fetch(a.manifest_url or REPO_RAW.format(tag=a.tag)))
    if manifest.get("tag") != a.tag:
        raise Stop(f"manifest is for {manifest.get('tag')}, not {a.tag}")
    if PLATFORM not in manifest.get("os", []):
        raise Stop(f"release {a.tag} does not support {PLATFORM}; use the MCP-only setup in /mcp.md")
    full = a.mode == "full"
    same = bool(state) and state["version"] == manifest["version"] and state["mode"] == a.mode
    env_old = old_env(state)
    if same and not a.storage_token_file and not env_old:
        print(f"axk {manifest['version']} already installed ({a.mode}); nothing to change")
        return
    zip_data = None
    if full and not same:
        zip_data = fetch(a.server.rstrip("/") + "/client/axk-client.zip")
        expected = manifest["files"]["axk-client.zip"]
        if (len(zip_data), sha256(zip_data)) != (expected["size"], expected["sha256"]):
            raise Stop("downloaded package SHA-256 differs from the GitHub manifest; nothing installed")
    confirm(plan_items(a, manifest, state), a.yes)

    owned_items = dict((state or {}).get("owned") or {})
    release = Path(state["release"]) if same and state.get("release") else None
    if full and not same:
        (DATA / "releases").mkdir(parents=True, exist_ok=True)
        try:
            release, python = prepare(a, manifest, zip_data)
        except BaseException:
            if not state:
                shutil.rmtree(DATA, ignore_errors=True)  # a first install leaves nothing behind
            raise
        write_launcher(python, release)
        owned_items.update(launcher=str(LAUNCHER), skill=str(SKILL_DIR), extension=str(EXTENSION),
                           extension_sha256=place_skill_and_extension(release, manifest["version"]))
    token = (state or {}).get("token")
    if a.storage_token_file:
        token = store_token(a.storage_token_file)
    config = read_config(a.omp_config)
    entry = mcp_entry(a.mcp_url, token)
    if config["mcpServers"].get("ax") != entry:
        config["mcpServers"]["ax"] = entry
        write_config(a.omp_config, config)
    # Only after the header stopped naming it, so OMP never sees a header without a value.
    if env_old:
        user_env(TOKEN_ENV, delete=True)
    DATA.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(dict(version=manifest["version"], tag=a.tag, mode=a.mode, token=token,
                                     release=str(release) if release else None,
                                     mcp=dict(config=str(a.omp_config), entry=entry), owned=owned_items),
                                indent=1), encoding="utf-8")
    # Older releases stay until uninstall so a manual rollback needs no download.
    print(f"installed axk {manifest['version']} ({a.mode}). Reload MCP (OMP: /mcp reload), then call server_info" + (f" or run: {LAUNCHER} doctor" if full else ""))


def uninstall(a):
    state = load_state()
    if not state:
        print("nothing installed by this installer")
        return
    targets = [p for p in (LAUNCHER, SKILL_DIR, EXTENSION) if owned(p, state)]
    config_path = Path(state["mcp"]["config"])
    config = read_config(config_path)
    drop_entry = config["mcpServers"].get("ax") == state["mcp"]["entry"]
    plan = [f"remove {p}" for p in targets] + [f"remove {DATA}"]
    if drop_entry:
        plan.append(f"remove MCP server 'ax' from {config_path} (backup first)")
    env_ours = old_env(state)
    if env_ours:
        plan.append(f"remove the per-user environment variable {TOKEN_ENV}")
    if a.remove_token and state.get("token"):
        plan.append(f"remove {state['token']}")
    confirm(plan, a.yes)
    for path in targets:
        remove(path)
    if drop_entry:
        del config["mcpServers"]["ax"]
        write_config(config_path, config)
    if env_ours:
        user_env(TOKEN_ENV, delete=True)
    if a.remove_token and state.get("token"):
        Path(state["token"]).unlink(missing_ok=True)
    shutil.rmtree(DATA)
    print("uninstalled; project mappings, other settings and server data were kept")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="command", required=True)
    i = sub.add_parser("install")
    i.add_argument("--tag", required=True, help="release tag, e.g. v0.2.0")
    i.add_argument("--mode", choices=["full", "mcp"], default="full")
    i.add_argument("--server", default=SERVER, help="LAN server that hosts /client/* (default %(default)s)")
    i.add_argument("--mcp-url", help="MCP URL for the 'ax' entry (default SERVER/mcp)")
    i.add_argument("--manifest-url", help="trusted manifest URL (default: the tag on GitHub, HTTPS)")
    i.add_argument("--omp-config", type=Path, default=OMP / "mcp.json")
    i.add_argument("--storage-token-file", help="token file from the administrator (copied, never printed)")
    i.add_argument("--python", default=sys.executable, help="interpreter for the virtualenv")
    i.add_argument("--no-venv", action="store_true", help="use --python as is (it must have the requirements)")
    i.add_argument("--yes", action="store_true", help="apply the shown plan without asking")
    u = sub.add_parser("uninstall")
    u.add_argument("--remove-token", action="store_true")
    u.add_argument("--yes", action="store_true")
    a = p.parse_args(argv)
    if a.command == "install":
        a.mcp_url = a.mcp_url or a.server.rstrip("/") + "/mcp"
        if a.manifest_url and urllib.parse.urlparse(a.manifest_url).scheme not in ("https", "file"):
            p.error("--manifest-url must be https:// (or file:// for a local copy you verified)")
    try:
        install(a) if a.command == "install" else uninstall(a)
    except Stop as exc:
        print(f"axk install: {exc}", file=sys.stderr)
        return 1
    except (OSError, subprocess.CalledProcessError, json.JSONDecodeError, urllib.error.URLError) as exc:
        print(f"axk install: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
