"""WO-24: build the axk client release from this tree.

  release.py manifest --version X.Y.Z [--min-version A.B.C]   write client/manifest.json (commit it, tag vX.Y.Z)
  release.py build [--out client/dist]                          build the served files and check them
                                                                against the committed manifest

The zip is deterministic (sorted names, fixed time and mode), so the same tree always gives the same
SHA-256 and anyone can rebuild it from the Git tag. The installer trusts the manifest fetched from the
tag on GitHub and only uses the LAN server to download the bytes.
"""

import argparse
import hashlib
import io
import json
import re
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CLIENT_FILES = [
    "axk.py", "enrollment.py", "workflow.py", "version.py", "errors.py",
    "skills/axknowledge/SKILL.md", "axknowledge-policy.ts", "client/requirements-client.txt",
]
# Served next to the zip: the installer itself, the skill for MCP-only readers, the changelog.
SIDE_FILES = {"install.py": "client/install.py", "SKILL.md": "skills/axknowledge/SKILL.md",
              "CHANGELOG.md": "client/CHANGELOG.md"}
ZIP = "axk-client.zip"


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def zip_bytes(root):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z:
        for rel in sorted(CLIENT_FILES):
            info = zipfile.ZipInfo(rel, date_time=(1980, 1, 1, 0, 0, 0))
            info.external_attr = (0o755 if rel == "axk.py" else 0o644) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, (root / rel).read_bytes())
    return buffer.getvalue()


def manifest(root, version, tag=None, min_version=None):
    found = re.search(r'^VERSION = "([^"]+)"', (root / "axk.py").read_text(), re.M)
    if not found or found[1] != version:
        raise ValueError(f"axk.py VERSION is {found and found[1]}, not {version}; update it first")
    cargo = re.search(r'^version = "([^"]+)"', (root / "rust/Cargo.toml").read_text(), re.M)
    if not cargo or cargo[1] != version:
        raise ValueError(f"rust/Cargo.toml version is {cargo and cargo[1]}, not {version}; update it first (WO-29)")
    files = {ZIP: zip_bytes(root), **{name: (root / rel).read_bytes() for name, rel in SIDE_FILES.items()}}
    return dict(
        name="axk-client",
        version=version,
        min_version=min_version or version,
        tag=tag or "v" + version,
        repository="https://github.com/layorixinc/axknowledge",
        os=["linux", "macos", "windows"],
        python=">=3.11",
        files={name: dict(size=len(data), sha256=sha256(data)) for name, data in sorted(files.items())},
        contents={rel: sha256((root / rel).read_bytes()) for rel in sorted(CLIENT_FILES)},
    )


def build(root, out, expected):
    """Write the served files into `out`; refuse when they differ from the `expected` manifest."""
    fresh = manifest(root, expected["version"], expected["tag"], expected["min_version"])
    for name, meta in expected["files"].items():
        if fresh["files"].get(name) != meta:
            raise ValueError(f"{name} differs from the manifest; rebuild the manifest for this tree")
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    data = {ZIP: zip_bytes(root), **{name: (root / rel).read_bytes() for name, rel in SIDE_FILES.items()},
            "manifest.json": (json.dumps(expected, indent=1, sort_keys=True) + "\n").encode()}
    for name, content in data.items():
        target = out / name
        if target.is_symlink():
            target.unlink()
        target.write_bytes(content)
    return data


def verify(dist):
    """Read a dist folder: every listed file must be a regular file matching the manifest."""
    dist = Path(dist)
    raw = (dist / "manifest.json").read_bytes()
    listed = json.loads(raw)["files"]
    out = {"manifest.json": raw}
    for name, meta in listed.items():
        path = dist / name
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"{name} is not a regular file")
        data = path.read_bytes()
        if (len(data), sha256(data)) != (meta["size"], meta["sha256"]):
            raise ValueError(f"{name} does not match the manifest")
        out[name] = data
    return out


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="command", required=True)
    m = sub.add_parser("manifest")
    m.add_argument("--version", required=True)
    m.add_argument("--min-version")
    b = sub.add_parser("build")
    b.add_argument("--out", type=Path, default=ROOT / "client/dist")
    a = p.parse_args(argv)
    path = ROOT / "client/manifest.json"
    if a.command == "manifest":
        data = manifest(ROOT, a.version, None, a.min_version)
        path.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n")
        print(json.dumps(dict(version=data["version"], tag=data["tag"], zip=data["files"][ZIP]["sha256"])))
    else:
        build(ROOT, a.out, json.loads(path.read_text()))
        verify(a.out)
        print(json.dumps(dict(built=str(a.out))))


if __name__ == "__main__":
    sys.exit(main())
