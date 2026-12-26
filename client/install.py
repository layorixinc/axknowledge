#!/usr/bin/env python3
"""axk client installer (WO-26). Linux, Python 3.10+, standard library only.

  python3 install.py install --tag v0.1.0 [--mode full|mcp] [--storage-token-file FILE]
  python3 install.py uninstall [--remove-token]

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
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

REPO_RAW = "https://raw.githubusercontent.com/layorixinc/axknowledge/{tag}/client/manifest.json"
SERVER = "http://192.168.219.105:8742"
MARKER = "# axk-client launcher (installed by install.py)"
HOME = Path.home()
DATA = HOME / ".local/share/axk-client"
STATE = DATA / "installed.json"
LAUNCHER = HOME / ".local/bin/axk"
OMP = HOME / ".omp/agent"
SKILL_LINK = OMP / "skills/axknowledge"
EXTENSION_LINK = OMP / "extensions/axknowledge-policy.ts"
TOKEN = HOME / ".config/ax/storage-token"
TOKEN_HEADER = "!printf 'Bearer %s' \"$(cat \"$HOME/.config/ax/storage-token\")\""


class Stop(Exception):
    """Refuse to continue; nothing (more) is changed."""


def fetch(url, limit=8 * 1024 * 1024):
    scheme = urllib.parse.urlparse(url).scheme
    if scheme not in ("https", "http", "file"):
        raise Stop(f"unsupported URL {url}")
    with urllib.request.urlopen(url, timeout=30) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise Stop(f"{url} is larger than expected")
    return data


def load_state():
    return json.loads(STATE.read_text()) if STATE.exists() else None


def mcp_entry(url, token):
    entry = {"type": "http", "url": url}
    if token:
        entry["headers"] = {"Authorization": TOKEN_HEADER}
    return entry


def read_config(path):
    if not path.exists():
        return {"mcpServers": {}}
    data = json.loads(path.read_text())
    if not isinstance(data.get("mcpServers", {}), dict):
        raise Stop(f"{path}: mcpServers is not an object")
    data.setdefault("mcpServers", {})
    return data


def write_config(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        shutil.copy2(path, path.with_name(f"{path.name}.axk-backup-{time.strftime('%Y%m%dT%H%M%S')}"))
    tmp = path.with_name(path.name + ".axk-tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    os.replace(tmp, path)


def ours(path, target_prefix):
    """A link or launcher this installer made (it may change or remove it)."""
    if path.is_symlink():
        return str(os.readlink(path)).startswith(str(target_prefix))
    if path.is_file() and path == LAUNCHER:
        return MARKER in path.read_text(errors="replace")
    return False


def plan_items(a, manifest, state):
    """What install would change, or Stop when something it must not touch is in the way."""
    items = []
    config = read_config(a.omp_config)
    entry = mcp_entry(a.mcp_url, a.storage_token_file or (state or {}).get("token"))
    current = config["mcpServers"].get("ax")
    if current is None:
        items.append(f"add MCP server 'ax' -> {a.mcp_url} in {a.omp_config} (backup first)")
    elif current != entry and current != (state or {}).get("mcp", {}).get("entry"):
        raise Stop(f"{a.omp_config} already has a different 'ax' server; remove or rename it first")
    elif current != entry:
        items.append(f"update MCP server 'ax' in {a.omp_config} (backup first)")
    if a.storage_token_file:
        items.append(f"copy storage token to {TOKEN} (mode 600)")
    if a.mode == "full":
        if not a.no_venv:
            venv_works(a.python)
        items.append(f"unpack axk {manifest['version']} into {DATA / 'releases' / manifest['version']}")
        items.append("create a virtualenv and install client/requirements-client.txt" if not a.no_venv
                     else f"use the existing interpreter {a.python}")
        for path, target in [(LAUNCHER, None), (SKILL_LINK, DATA), (EXTENSION_LINK, DATA)]:
            if path.exists() or path.is_symlink():
                if not ours(path, DATA):
                    raise Stop(f"{path} exists and was not installed by this installer; move it away first")
            else:
                items.append(f"create {path}")
    return items


def venv_works(python):
    """Check before changing anything that `python -m venv` can build an environment with pip."""
    with tempfile.TemporaryDirectory(prefix="axk-venv-check-") as tmp:
        try:
            ok = subprocess.run([python, "-m", "venv", tmp + "/v"], capture_output=True, timeout=120).returncode == 0
        except OSError:
            ok = False
    if not ok:
        raise Stop(f"{python} -m venv does not work here (Debian/Ubuntu: sudo apt install python3-venv), "
                   "or pass --python with another Python 3.10+")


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
            if hashlib.sha256(data).hexdigest() != manifest["contents"][name]:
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
            python = str(final / "venv/bin/python")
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


def link(path, target):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        path.unlink()
    path.symlink_to(target)


def install(a):
    state = load_state()
    manifest_raw = fetch(a.manifest_url or REPO_RAW.format(tag=a.tag))
    manifest = json.loads(manifest_raw)
    if manifest.get("tag") != a.tag:
        raise Stop(f"manifest is for {manifest.get('tag')}, not {a.tag}")
    if "linux" not in manifest.get("os", []) or not sys.platform.startswith("linux"):
        raise Stop("this release supports Linux only; use the MCP-only setup in /mcp.md")
    full = a.mode == "full"
    if state and state["version"] == manifest["version"] and state["mode"] == a.mode and not a.storage_token_file:
        print(f"axk {manifest['version']} already installed ({a.mode}); nothing to change")
        return
    zip_data = None
    if full and not (state and state["version"] == manifest["version"] and state["mode"] == "full"):
        zip_data = fetch(a.server.rstrip("/") + "/client/axk-client.zip")
        expected = manifest["files"]["axk-client.zip"]
        if (len(zip_data), hashlib.sha256(zip_data).hexdigest()) != (expected["size"], expected["sha256"]):
            raise Stop("downloaded package SHA-256 differs from the GitHub manifest; nothing installed")
    confirm(plan_items(a, manifest, state), a.yes)

    owned = dict((state or {}).get("owned", {}))
    same = bool(state) and state["version"] == manifest["version"] and state["mode"] == "full"
    if full and not same:
        (DATA / "releases").mkdir(parents=True, exist_ok=True)
        try:
            final, python = prepare(a, manifest, zip_data)
        except BaseException:
            if not state:
                shutil.rmtree(DATA, ignore_errors=True)  # a first install leaves nothing behind
            raise
        LAUNCHER.parent.mkdir(parents=True, exist_ok=True)
        LAUNCHER.write_text(f'#!/bin/sh\n{MARKER}\nexec "{python}" "{DATA}/current/axk.py" "$@"\n')
        LAUNCHER.chmod(0o755)
        link(DATA / "current", final)
        link(SKILL_LINK, DATA / "current/skills/axknowledge")
        link(EXTENSION_LINK, DATA / "current/axknowledge-policy.ts")
        owned.update(launcher=str(LAUNCHER), skill=str(SKILL_LINK), extension=str(EXTENSION_LINK))
    token = (state or {}).get("token")
    if a.storage_token_file:
        value = Path(a.storage_token_file).read_text().strip()
        if len(value) < 32:
            raise Stop("the token file does not hold a token")
        TOKEN.parent.mkdir(parents=True, exist_ok=True)
        TOKEN.parent.chmod(0o700)
        fd = os.open(TOKEN, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(value + "\n")
        TOKEN.chmod(0o600)
        token = str(TOKEN)
    config = read_config(a.omp_config)
    entry = mcp_entry(a.mcp_url, token)
    if config["mcpServers"].get("ax") != entry:
        config["mcpServers"]["ax"] = entry
        write_config(a.omp_config, config)
    DATA.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(dict(version=manifest["version"], tag=a.tag, mode=a.mode, token=token,
                                     mcp=dict(config=str(a.omp_config), entry=entry), owned=owned), indent=1))
    print(f"installed axk {manifest['version']} ({a.mode}). Reload MCP (OMP: /mcp reload), then call server_info"
          + (" or run: axk doctor" if full else ""))


def uninstall(a):
    state = load_state()
    if not state:
        print("nothing installed by this installer")
        return
    items = []
    for key in ("launcher", "skill", "extension"):
        path = Path(state["owned"][key]) if key in state.get("owned", {}) else None
        if path and ours(path, DATA):
            items.append(path)
    config_path = Path(state["mcp"]["config"])
    config = read_config(config_path)
    drop_entry = config["mcpServers"].get("ax") == state["mcp"]["entry"]
    plan = [f"remove {p}" for p in items] + [f"remove {DATA}"]
    if drop_entry:
        plan.append(f"remove MCP server 'ax' from {config_path} (backup first)")
    if a.remove_token and state.get("token"):
        plan.append(f"remove {state['token']}")
    confirm(plan, a.yes)
    for path in items:
        path.unlink()
    if drop_entry:
        del config["mcpServers"]["ax"]
        write_config(config_path, config)
    if a.remove_token and state.get("token"):
        Path(state["token"]).unlink(missing_ok=True)
    shutil.rmtree(DATA)
    print("uninstalled; project mappings, other settings and server data were kept")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="command", required=True)
    i = sub.add_parser("install")
    i.add_argument("--tag", required=True, help="release tag, e.g. v0.1.0")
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
