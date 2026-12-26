"""WO-17: content digests that tell clients whether code, CLI, skill or tool schemas changed."""

import hashlib
import json
from pathlib import Path


def digest(paths):
    """SHA-256 over the files' names and contents, independent of the order given (12 hex)."""
    h = hashlib.sha256()
    for path in sorted(Path(p) for p in paths):
        h.update(path.name.encode() + b"\0" + path.read_bytes() + b"\0")
    return h.hexdigest()[:12]


def file_digest(path):
    """Content-only digest of one file: a CLI launched through a symlink named `axk` still matches."""
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()[:12]


def schema_digest(tools):
    """Digest of tool names and input schemas ({name, inputSchema} dicts), order independent."""
    rows = sorted((t["name"], json.dumps(t.get("inputSchema"), sort_keys=True)) for t in tools)
    return hashlib.sha256(json.dumps(rows).encode()).hexdigest()[:12]
