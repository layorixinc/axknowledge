#!/usr/bin/env python3
"""Read-only extraction of the local GameStudio research corpus into knowledge records.

`records(root)` walks the GameStudio workspace deterministically and yields dicts with
exactly the fields subject, relation, target, fact and source. Nothing is written.

Covered: experiments/, production/, studio/evidence + studio/docs, docs/, root README and
CHANGELOG, verification/ workflow reports, infra/ reports, tools/ notes, root scratch
experiment folders and game-project notes. Experiment units without prose reports are
covered by directory digests (structured results rendered inline plus an index of real
output files), archive member indexes and per-unit summaries.

Excluded: vendor/dependency trees, vendored git clones, hidden folders, credential-like and
job-record files, licenses and lockfiles, template copies, model weights and other binaries
(binaries are referenced in indexes, never read). URLs, IPs, e-mails, tokens, base64 blobs and
Drive ids are redacted.

Run as a script for a dry-run coverage report with contract verification.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import html
import io
import json
import os
import re
import stat
import sys
import zipfile
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Iterator
from urllib.parse import urlsplit

VERSION = "import_studio/2"  # /2: lossless, heading/paragraph/sentence-aware chunk() (WO-03)
DEFAULT_ROOT = Path("/home/lordkeios/PROJECTS/gamestudio")
LIMITS = {"subject": 512, "relation": 100, "target": 512, "fact": 12000, "source": 2000}
FIELDS = tuple(LIMITS)

CHUNK_BODY = 6000  # characters of document body per record (header added on top)
SEPARATE_RENDER = 6000  # structured renders longer than this become their own document
PROSE_CAP = 512 * 1024
HTML_CAP = 32 * 1024 * 1024  # HTML is read whole (embedded media is stripped) before the prose cap
STRUCT_PARSE_CAP = 6 * 1024 * 1024
TABLE_CAP = 1024 * 1024
LOG_HEAD, LOG_TAIL = 64 * 1024, 128 * 1024
CODE_HEAD = 8 * 1024
RENDER_BUDGET = 20000
ZIP_MEMBER_CAP = 512 * 1024
ZIP_TEXT_BUDGET = 16 * 1024 * 1024
ZIP_TEXT_MEMBERS = 600

# --------------------------------------------------------------------------- classification

PROSE_EXT = {".md", ".markdown", ".txt", ".rst", ".adoc", ".org", ".html", ".htm", ".tex", ".ipynb"}
STRUCT_EXT = {".json", ".jsonl", ".ndjson", ".yaml", ".yml", ".toml", ".csv", ".tsv"}
LOG_EXT = {".log", ".out", ".err"}
CODE_EXT = {".py", ".ts", ".tsx", ".js", ".mjs", ".cjs", ".jsx", ".mts", ".cts", ".sh", ".bash",
            ".rs", ".lua", ".gd", ".cs", ".glsl", ".wgsl", ".frag", ".vert", ".go", ".rb"}
ARCHIVE_EXT = {".zip"}
CATEGORY = {
    "image": {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tga", ".exr", ".tif", ".tiff", ".svg", ".ico", ".avif"},
    "video": {".mp4", ".webm", ".mov", ".mkv", ".avi", ".gif", ".m4v"},
    "audio": {".wav", ".mp3", ".ogg", ".flac", ".m4a", ".aac", ".opus"},
    "model3d": {".glb", ".gltf", ".fbx", ".obj", ".blend", ".vrm", ".usdz", ".usd", ".stl", ".ply", ".dae", ".3mf", ".step"},
    "rig": {".spine", ".skel", ".atlas", ".moc3", ".motion3", ".cmo3", ".can3", ".sprite", ".tres", ".tscn"},
    "editable": {".aseprite", ".ase", ".pcraft", ".psd", ".psb", ".vectorcraft", ".drawcraft", ".kra",
                 ".ai", ".pdf", ".sculta", ".pdl", ".src", ".anicraft"},
    "weights": {".safetensors", ".ckpt", ".pt", ".pth", ".onnx", ".bin", ".gguf", ".npz", ".npy", ".h5",
                ".engine", ".pkl", ".pb", ".tflite", ".mlmodel", ".params"},
    "archive": {".zip", ".tar", ".gz", ".tgz", ".7z", ".rar", ".xz", ".bz2", ".zst"},
    "native": {".wasm", ".so", ".dll", ".exe", ".dylib", ".o", ".a", ".pyc", ".class", ".jar"},
}
EXT_CATEGORY = {ext: cat for cat, exts in CATEGORY.items() for ext in exts}
NOTABLE = ("video", "model3d", "rig", "editable", "audio", "weights", "archive")

PRUNE_DIRS = {"node_modules", ".git", "vendor", "__pycache__", ".venv", "venv", "site-packages",
              ".cache", "target", "dist", ".pytest_cache", ".mypy_cache", "bower_components",
              "_mcp_store", "engine-reference", "licenses", "third_party", "third-party",
              "official_source", ".ruff_cache", ".next", ".turbo", ".parcel-cache"}
ROOT_EXCLUDED = {"node_modules": "dependency tree", "upstream": "third-party upstream sources",
                 "graphify-out": "generated knowledge-graph output", "assets": "third-party asset library",
                 "src": "workspace source code", "tests": "workspace tests", "bin": "launchers",
                 "template": "game template (used only to drop template copies)"}
IGNORED_FILES = re.compile(
    r"^(package(-lock)?\.json|bun\.lockb?|yarn\.lock|pnpm-lock\.yaml|cargo\.lock|poetry\.lock|"
    r"tsconfig(\..*)?\.json|jsconfig\.json|\.?eslintrc.*|license.*|licence.*|copying.*|notice.*|"
    r".*[-_.]licen[cs]e(s)?\..*|third[-_]party.*|.*\.ofl\.txt|ofl.*\.txt|.*-ofl\.txt|"
    r".*\.map|.*\.min\.(js|css)|.*\.d\.[cm]?ts)$", re.I)
SENSITIVE_FILES = re.compile(
    r"^(job\.json|.*[-_.]job\.json|\.env.*|.*\.env|.*credential.*|.*secret.*|.*token.*|.*\.pem|"
    r".*\.key|.*\.p12|.*\.pfx|.*\.keystore|.*\.jks|id_(rsa|ed25519|ecdsa).*|.*cookie.*|auth\.json|"
    r"\.netrc|service[-_]account.*|.*\.kdbx)$", re.I)
COVERED = {"docs", "studio", "verification", "infra", "tools", "experiments", "production", "projects"}
CODE_PREFIX = re.compile(r"^([A-Z]{1,4}\d{1,3}[A-Z]?)(?=[-_.]|$)")
LOOSE_SUFFIX = re.compile(
    r"(-(result|delivery|review|manifest|validation|verification|vectorcraft|archive|export)\b.*)$", re.I)

# --------------------------------------------------------------------------- redaction

URL_RE = re.compile(r"\b(?:https?|wss?|s3|gs|ftp)://[^\s\"'<>`)\]}]+", re.I)
PUBLIC_HOSTS = {"github.com", "raw.githubusercontent.com", "huggingface.co", "arxiv.org", "pypi.org",
                "www.npmjs.com", "npmjs.com", "en.wikipedia.org", "ko.wikipedia.org", "freegameui.net",
                "esotericsoftware.com", "threejs.org", "docs.python.org", "developer.mozilla.org",
                "pytorch.org", "doi.org", "openreview.net", "paperswithcode.com", "kenney.nl",
                "itch.io", "opengameart.org", "phaser.io", "docs.phaser.io", "aseprite.org"}
SECRET_PATTERNS = [
    (re.compile(r"data:[\w/+.-]+;base64,[A-Za-z0-9+/=]+"), "<data-uri>"),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"), "<jwt>"),
    (re.compile(r"\b(sk|pk|rk)-[A-Za-z0-9_-]{20,}"), "<secret-key>"),
    (re.compile(r"\bhf_[A-Za-z0-9]{20,}"), "<hf-token>"),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"), "<github-token>"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "<aws-key>"),
    (re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"), "<slack-token>"),
    (re.compile(r"\bAIza[0-9A-Za-z_-]{30,}"), "<google-key>"),
    (re.compile(r"\buser_[A-Za-z0-9]{16,}"), "<user-id>"),
    (re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._~+/=-]{12,}"), r"\1 <redacted>"),
    (re.compile(r"(?i)\b(password|passwd|pwd|secret|api[_-]?key|access[_-]?key|auth[_-]?token|"
                r"access[_-]?token|refresh[_-]?token|client[_-]?secret|authorization)\b(\s*[:=]\s*[\"']?)"
                r"(?!<)([^\s\"',;]{6,})"), r"\1\2<redacted>"),
    (re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b"), "<email>"),
    (re.compile(r"[A-Za-z0-9+/]{200,}={0,2}"), "<base64-blob>"),
]
IPV4_RE = re.compile(r"\b(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)\b")
SECRET_KEY = re.compile(r"(?i)(pass(word|wd)?|secret|(^|[_-])token$|access[_-]?token|auth[_-]?token|api[_-]?key|"
                        r"apikey|authorization|cookie|private[_-]?key|credential|signature|bearer|"
                        r"session[_-]?id|^auth$)")
DRIVE_KEY = re.compile(r"(?i)^(id|ids|fileid|file_id|folder|folderid|folder_id|parents?|drive_?id|"
                       r"\w*folder|driveFileId|resourceKey)$")
DRIVE_ID = re.compile(r"^[A-Za-z0-9_-]{25,}$")
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def _url(match: re.Match) -> str:
    raw = match.group(0).rstrip(".,;:")
    tail = match.group(0)[len(raw):]
    try:
        parts = urlsplit(raw)
        host = (parts.hostname or "").lower()
        # A placeholder port ("http://localhost:PORT/") raises only when read.
        port = parts.port
    except ValueError:
        return "<url>" + tail
    if not host:
        return "<url>" + tail
    if host in {"localhost", "127.0.0.1", "0.0.0.0", "::1"}:
        return f"<url:{host}{f':{port}' if port else ''}>{tail}"
    if IPV4_RE.fullmatch(host):
        return "<url:ip-host>" + tail
    public = (host in PUBLIC_HOSTS or host.endswith((".wikipedia.org", ".readthedocs.io"))
              or (host.startswith("docs.") and host != "docs.google.com"))
    if public and not parts.query and not parts.username:
        return f"{parts.scheme}://{host}{parts.path[:200]}{tail}"
    return f"<url:{host}>{tail}"


def _ip(match: re.Match) -> str:
    return match.group(0) if match.group(0) in {"127.0.0.1", "0.0.0.0"} else "<ip>"


def redact(text: str) -> str:
    text = URL_RE.sub(_url, text)
    for pattern, repl in SECRET_PATTERNS:
        text = pattern.sub(repl, text)
    return IPV4_RE.sub(_ip, text)


def redact_value(key: str, value):
    if isinstance(value, str):
        if SECRET_KEY.search(key):
            return "<redacted>"
        if DRIVE_KEY.match(key) and DRIVE_ID.match(value):
            return "<drive-id>"
    elif isinstance(value, list) and DRIVE_KEY.match(key) and all(
            isinstance(x, str) and DRIVE_ID.match(x) for x in value) and value:
        return [f"<drive-id ×{len(value)}>"]
    return value

# --------------------------------------------------------------------------- coverage


@dataclass
class Omission:
    count: int = 0
    bytes: int = 0
    examples: list = field(default_factory=list)


@dataclass
class Coverage:
    files_seen: Counter = field(default_factory=Counter)
    bytes_seen: Counter = field(default_factory=Counter)
    docs: Counter = field(default_factory=Counter)
    records: Counter = field(default_factory=Counter)
    indexed: Counter = field(default_factory=Counter)
    indexed_bytes: Counter = field(default_factory=Counter)
    omitted: dict = field(default_factory=lambda: defaultdict(Omission))
    units: list = field(default_factory=list)
    zip_members_indexed: int = 0
    zip_members_read: int = 0

    def omit(self, reason: str, rel: str, size: int = 0) -> None:
        entry = self.omitted[reason]
        entry.count += 1
        entry.bytes += size
        if len(entry.examples) < 6:
            entry.examples.append(rel)

    def as_dict(self) -> dict:
        return {
            "files_seen": dict(self.files_seen), "bytes_seen": dict(self.bytes_seen),
            "documents": {f"{a}/{k}": n for (a, k), n in sorted(self.docs.items())},
            "records": dict(self.records),
            "indexed_only": {k: {"files": n, "bytes": self.indexed_bytes[k]} for k, n in sorted(self.indexed.items())},
            "zip_members_indexed": self.zip_members_indexed, "zip_members_read": self.zip_members_read,
            "omitted": {k: {"count": v.count, "bytes": v.bytes, "examples": v.examples}
                        for k, v in sorted(self.omitted.items())},
            "units": self.units,
        }

# --------------------------------------------------------------------------- rendering helpers


def human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


def ext_of(name: str) -> str:
    return os.path.splitext(name)[1].lower()


# Cut positions by preference: a Markdown heading line outside code fences, after a blank line,
# after a line break, after a sentence end, after any space. Each pattern matches *at* the cut.
CUTS = [
    re.compile(r"(?m)^(?=#{1,6}\s)"),
    re.compile(r"(?<=\n\n)(?=\S)"),
    re.compile(r"(?<=\n)"),
    re.compile(r"(?<=[.!?。！？]\s)(?=\S)"),
    re.compile(r"(?<=\s)(?=\S)"),
]
FENCE = re.compile(r"(?m)^(```|~~~).*?(?:^\1[^\S\n]*$|\Z)", re.S)


def chunk(text: str, size: int = CHUNK_BODY) -> list[str]:
    """Split `text` into pieces of at most `size` characters whose concatenation is `text`.

    The last preferred boundary in the window (start + size/3, start + size] wins; a line with
    no usable boundary is cut hard at `size`. Code fences are only split when longer than `size`.
    """
    fences = [(m.start(), m.end()) for m in FENCE.finditer(text)]

    def fenced(pos: int) -> bool:
        return any(a < pos < b for a, b in fences)

    def boundary(lo: int, hi: int) -> int:
        # Outside code fences first at every level; inside a fence (never at "#") only if it is too long.
        for inside in (False, True):
            for pattern in CUTS[inside:]:
                found = [m.start() for m in pattern.finditer(text, lo, hi + 1)
                         if lo < m.start() <= hi and fenced(m.start()) == inside]
                if found:
                    return found[-1]
        return hi

    parts: list[str] = []
    start = 0
    while len(text) - start > size:
        cut = boundary(start + size // 3, start + size)
        parts.append(text[start:cut])
        start = cut
    parts.append(text[start:])
    return [p for p in parts if p]


def scalar(v) -> str:
    if isinstance(v, str):
        s = redact(v.replace("\r", ""))
        if len(s) > 800:
            s = s[:800] + f"…(+{len(s) - 800} chars)"
        return json.dumps(s, ensure_ascii=False) if ("\n" in s or s.strip() != s or not s) else s
    if isinstance(v, float):
        return f"{v:.6g}"
    return json.dumps(v)


def leaf_stats(obj) -> tuple[int, int]:
    leaves = nums = 0
    stack = [obj]
    while stack:
        v = stack.pop()
        if isinstance(v, dict):
            stack.extend(v.values())
        elif isinstance(v, list):
            stack.extend(v)
        else:
            leaves += 1
            nums += isinstance(v, (int, float)) and not isinstance(v, bool)
    return leaves, nums


def flatten(obj, budget: int = RENDER_BUDGET) -> str:
    out: list[str] = []
    used = 0
    dropped = 0

    def emit(line: str):
        nonlocal used, dropped
        if used + len(line) > budget:
            dropped += 1
            return
        out.append(line)
        used += len(line) + 1

    def walk(v, path: str):
        if dropped and used >= budget:
            # Count remaining leaves cheaply without formatting them.
            nonlocal_dropped(v)
            return
        if isinstance(v, dict):
            if not v:
                emit(f"{path or '.'} = {{}}")
            for k, x in v.items():
                k = str(k)
                walk(redact_value(k, x), f"{path}.{k}" if path else k)
        elif isinstance(v, list):
            if not v:
                emit(f"{path} = []")
            elif all(not isinstance(x, (dict, list)) for x in v):
                if all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in v) and len(v) > 12:
                    emit(f"{path} = [{len(v)} numbers, min {min(v):.6g}, max {max(v):.6g}]")
                else:
                    items = [scalar(x) for x in v]
                    s = ", ".join(items)
                    if len(s) > 600:
                        keep, total = [], 0
                        for item in items:
                            if total + len(item) > 600:
                                break
                            keep.append(item)
                            total += len(item) + 2
                        s = ", ".join(keep) + f", … (+{len(items) - len(keep)} more)"
                    emit(f"{path} = [{s}]")
            else:
                for i, x in enumerate(v):
                    walk(x, f"{path}[{i}]")
        else:
            emit(f"{path or '.'} = {scalar(v)}")

    def nonlocal_dropped(v):
        nonlocal dropped
        dropped += leaf_stats(v)[0]

    walk(obj, "")
    if dropped:
        out.append(f"[render budget reached: {dropped} further values omitted]")
    return "\n".join(out)


def summarize_spine(obj: dict) -> str:
    sk = obj.get("skeleton", {}) if isinstance(obj.get("skeleton"), dict) else {}
    bones = [b.get("name", "?") for b in obj.get("bones", []) if isinstance(b, dict)]
    slots = [s.get("name", "?") for s in obj.get("slots", []) if isinstance(s, dict)]
    skins = obj.get("skins", [])
    skin_names = [s.get("name", "?") for s in skins if isinstance(s, dict)] if isinstance(skins, list) else list(skins)
    anims = obj.get("animations", {}) if isinstance(obj.get("animations"), dict) else {}
    lines = [f"Spine skeleton data (spine {sk.get('spine', '?')}, size {sk.get('width', '?')}×{sk.get('height', '?')})",
             f"bones ({len(bones)}): {', '.join(map(str, bones[:120]))}{' …' if len(bones) > 120 else ''}",
             f"slots ({len(slots)}): {', '.join(map(str, slots[:120]))}{' …' if len(slots) > 120 else ''}",
             f"skins: {', '.join(map(str, skin_names[:40]))}"]
    for key in ("ik", "transform", "path", "physics"):
        items = obj.get(key)
        if isinstance(items, list) and items:
            lines.append(f"{key} constraints: {', '.join(str(i.get('name', '?')) for i in items if isinstance(i, dict))}")
    if isinstance(obj.get("events"), dict) and obj["events"]:
        lines.append(f"events: {', '.join(obj['events'])}")
    lines.append(f"animations ({len(anims)}):")
    for name, anim in list(anims.items())[:80]:
        if isinstance(anim, dict):
            parts = [f"{k}:{len(v)}" for k, v in anim.items() if isinstance(v, (dict, list))]
            lines.append(f"  {name} — {' '.join(parts)}")
    return "\n".join(lines)


def summarize_data(obj, leaves: int, nums: int) -> str:
    lines = [f"Numeric data file: {leaves} values ({nums} numeric). Structure:"]
    def describe(v) -> str:
        if isinstance(v, dict):
            return f"object({len(v)} keys)"
        if isinstance(v, list):
            return f"array({len(v)})"
        return scalar(v)
    if isinstance(obj, dict):
        for k, v in list(obj.items())[:60]:
            inner = ""
            if isinstance(v, dict):
                inner = " keys: " + ", ".join(list(map(str, v))[:25]) + (" …" if len(v) > 25 else "")
            elif isinstance(v, list) and v and isinstance(v[0], dict):
                inner = " item keys: " + ", ".join(list(map(str, v[0]))[:25])
            lines.append(f"  {k}: {describe(redact_value(str(k), v))}{inner}")
        if len(obj) > 60:
            lines.append(f"  … {len(obj) - 60} more keys")
    elif isinstance(obj, list):
        lines.append(f"  top-level array({len(obj)})" + (
            " item keys: " + ", ".join(list(map(str, obj[0]))[:25]) if obj and isinstance(obj[0], dict) else ""))
    names: list[str] = []
    seen: set[str] = set()
    stack = [obj]
    while stack and len(names) < 100:
        v = stack.pop(0)
        if isinstance(v, dict):
            stack.extend(v.values())
        elif isinstance(v, list):
            stack.extend(v[:200])
        elif isinstance(v, str) and 0 < len(v) <= 80 and v not in seen:
            seen.add(v)
            names.append(redact(v))
    if names:
        lines.append("labels: " + ", ".join(names))
    return "\n".join(lines)


def compact_comfy(obj):
    """Collapse ComfyUI API graphs ({id: {class_type, inputs}}) into one line per node."""
    if isinstance(obj, dict):
        if len(obj) >= 2 and all(isinstance(v, dict) and "class_type" in v for v in obj.values()):
            lines = []
            for node_id, node in obj.items():
                args = []
                for key, val in (node.get("inputs") or {}).items():
                    if isinstance(val, list) and len(val) == 2 and isinstance(val[1], int):
                        args.append(f"{key}=@{val[0]}.{val[1]}")
                    else:
                        s = scalar(val) if not isinstance(val, (dict, list)) else json.dumps(val, ensure_ascii=False)
                        args.append(f"{key}={s[:1500]}")
                lines.append(f"node {node_id} {node['class_type']}({', '.join(args)})")
            return lines
        return {k: compact_comfy(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [compact_comfy(v) for v in obj]
    return obj


REPORT_NAME = re.compile(r"(?i)(research|report|review|summary|finding|conclusion|verdict|analysis|evaluation|"
                         r"compar|decision|result|notes|plan|evidence|assessment|observation|lesson|diagnos|"
                         r"audit|recommend|readme|acceptance|qa|status)")
REPORT_KEYS = {"conclusion", "conclusions", "findings", "verdict", "summary", "question", "scope",
               "recommendation", "recommendations", "decision", "lessons", "problem", "result", "results",
               "status", "outcome", "observations", "notes", "limitations", "next_steps", "routes"}


def is_report(name: str, obj) -> bool:
    if REPORT_NAME.search(name):
        return True
    return isinstance(obj, dict) and any(str(k).lower() in REPORT_KEYS for k in obj)


def render_json_obj(obj) -> tuple[str, str]:
    if isinstance(obj, dict) and "skeleton" in obj and "bones" in obj:
        return summarize_spine(obj), "spine skeleton summary"
    obj = compact_comfy(obj)
    leaves, nums = leaf_stats(obj)
    if leaves > 400 and nums > 0.7 * leaves:
        return summarize_data(obj, leaves, nums), "numeric data summary"
    return flatten(obj), "structured fields"


def strip_html(text: str) -> str:
    text = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", text)
    text = re.sub(r"(?i)<br\s*/?>|</(p|div|li|tr|h[1-6]|section|table)>", "\n", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n\n", text).strip()


def render_table(text: str, delim: str) -> str:
    rows = list(csv.reader(io.StringIO(text), delimiter=delim))
    if not rows:
        return ""
    out = [f"table: {len(rows) - 1} rows × {len(rows[0])} columns", "columns: " + " | ".join(rows[0])]
    for row in rows[1:16]:
        out.append(" | ".join(c[:120] for c in row))
    if len(rows) > 16:
        out.append(f"… {len(rows) - 16} more rows")
        out.append("last: " + " | ".join(c[:120] for c in rows[-1]))
    return redact("\n".join(out))


def render_jsonl(text: str) -> str:
    lines = [l for l in text.splitlines() if l.strip()]
    out = [f"JSON lines: {len(lines)} entries"]
    budget = RENDER_BUDGET
    for i, line in enumerate(lines[:60]):
        try:
            body = flatten(json.loads(line), budget=max(budget, 400))
        except ValueError:
            body = scalar(line)
        out.append(f"[{i}] " + body.replace("\n", "; "))
        budget -= len(out[-1])
        if budget <= 0:
            break
    if len(lines) > len(out) - 1:
        out.append(f"… {len(lines) - (len(out) - 1)} more entries")
    return "\n".join(out)


def render_notebook(text: str) -> str:
    nb = json.loads(text)
    out = []
    for cell in nb.get("cells", []):
        src = cell.get("source", "")
        src = "".join(src) if isinstance(src, list) else str(src)
        if src.strip():
            out.append(f"[{cell.get('cell_type', '?')}]\n{src.strip()}")
    return redact("\n\n".join(out))


def render_log(head: str, tail: str, size: int) -> str:
    def clean(t: str) -> list[str]:
        lines = []
        for raw in ANSI_RE.sub("", t).split("\n"):
            line = raw.split("\r")[-1].rstrip()
            if line and (not lines or lines[-1] != line):
                lines.append(line[:400])
        return lines
    h = clean(head)
    t = clean(tail) if tail else []
    keys = re.compile(r"(?i)(error|warn|fail|exception|traceback|loss|score|metric|psnr|ssim|lpips|fid|"
                      r"result|saved|wrote|done|finished|elapsed|seconds|it/s|vram|memory|oom|accuracy)")
    out = [f"log ({human(size)})", "--- head ---", *h[:60]]
    middle = [l for l in h[60:] + (t[:-120] if t else []) if keys.search(l)]
    if middle:
        out += ["--- notable lines ---", *middle[:80]]
    tail_lines = t[-120:] if t else h[60:][-120:]
    if tail_lines:
        out += ["--- tail ---", *tail_lines]
    text = "\n".join(out)
    return redact(text[:16000])


def code_header(text: str, ext: str) -> str:
    text = text.lstrip("\ufeff")
    lines = text.split("\n")
    i = 0
    while i < len(lines) and (lines[i].startswith("#!") or re.match(r"#.*coding[:=]", lines[i]) or not lines[i].strip()):
        i += 1
    body = "\n".join(lines[i:])
    if ext == ".py":
        m = re.match(r"\s*(?:[rRuU]?)(\"\"\"|''')(.*?)\1", body, re.S)
        if m:
            return m.group(2).strip()
    m = re.match(r"\s*/\*+(.*?)\*/", body, re.S)
    if m:
        return re.sub(r"(?m)^\s*\* ?", "", m.group(1)).strip()
    comment = "//" if ext not in {".py", ".sh", ".bash", ".rb"} else "#"
    if ext == ".lua":
        comment = "--"
    block = []
    for line in lines[i:]:
        s = line.strip()
        if s.startswith(comment) or (ext == ".rs" and s.startswith("//!")):
            block.append(s.lstrip("/#!- ").rstrip())
        else:
            break
    return "\n".join(block).strip()

# --------------------------------------------------------------------------- extraction


@dataclass
class Unit:
    area: str
    subject: str
    roots: list  # list[Path]: directories walked recursively or individual loose files
    mode: str = "full"  # "full" = everything; "prose" = prose documents only
    stats: dict = field(default_factory=lambda: {"files": 0, "bytes": 0, "ext": Counter(), "prose": [],
                                                 "structured": 0, "logs": 0, "archives": 0, "code": 0,
                                                 "dirs": 0, "notable": Counter(), "records": 0})


@dataclass
class FileItem:
    path: Path
    rel: str
    name: str
    size: int


class Extractor:
    def __init__(self, root: Path, coverage: Coverage):
        self.root = root.resolve()
        self.cov = coverage
        self.seen: dict[str, str] = {}
        self.template: set[str] = set()

    # ---------------------------------------------------------------- helpers
    def rel(self, path: Path) -> str:
        return path.relative_to(self.root).as_posix()

    def read(self, item: FileItem, cap: int) -> tuple[bytes, bool]:
        with open(item.path, "rb") as fh:
            data = fh.read(cap)
        return data, item.size > cap

    def decode(self, data: bytes) -> str | None:
        if b"\x00" in data[:8192]:
            return None
        return data.decode("utf-8", errors="replace").lstrip("\ufeff")

    def first_seen(self, digest: str, rel: str, size: int) -> str | None:
        """Return the earlier path holding identical content, registering this one otherwise."""
        prior = self.seen.get(digest)
        if prior is None:
            self.seen[digest] = rel
            return None
        self.cov.omit("duplicate_content", f"{rel} == {prior}", size)
        return prior

    def emit(self, unit: Unit, relation: str, target: str, title: str, text: str, sha: str, size: int,
             kind: str, extra: str = "") -> Iterator[dict]:
        text = text.strip()
        if not text:
            return
        pieces = chunk(text)
        n = len(pieces)
        subject = clip(f"gamestudio:{unit.subject}", LIMITS["subject"])
        self.cov.docs[(unit.area, kind)] += 1
        for i, body in enumerate(pieces, 1):
            fact = f"{title}\nPart {i}/{n} · {unit.subject}\n\n{body}"
            source = (f"gamestudio:{target} chunk={i}/{n} sha256={sha} bytes={size}{extra} extractor={VERSION}")
            self.cov.records[unit.area] += 1
            unit.stats["records"] += 1
            yield {"subject": subject, "relation": relation,
                   "target": clip(f"{target}#{i}/{n}", LIMITS["target"]),
                   "fact": fact[:LIMITS["fact"]], "source": clip(source, LIMITS["source"])}

    # ---------------------------------------------------------------- units
    def is_vendored_clone(self, path: Path) -> str | None:
        config = path / ".git" / "config"
        if not config.is_file():
            return None
        m = re.search(r"url\s*=\s*(\S+)", config.read_text(errors="replace"))
        return redact(m.group(1)) if m else "unknown origin"

    def games(self) -> list[Path]:
        found = []
        projects = self.root / "projects"
        if projects.is_dir():
            found += [p for p in sorted(projects.iterdir()) if p.is_dir() and not p.is_symlink()]
        for p in sorted(self.root.iterdir()):
            if p.is_dir() and not p.is_symlink() and p.name not in ROOT_EXCLUDED and p.name not in COVERED \
                    and not p.name.startswith(".") \
                    and ((p / "AGENTS.md").is_file() or (p / ".omp").exists()):
                found.append(p)
        return found

    def loose_units(self, area: str, parent: Path, subject_base: str, mode: str = "full") -> list[Unit]:
        """Units for each child directory of `parent`, plus loose files matched to them."""
        dirs, files = [], []
        for p in sorted(parent.iterdir()):
            if p.name.startswith("."):
                self.cov.omit("hidden", self.rel(p))
            elif p.is_symlink():
                self.cov.omit("symlink", self.rel(p))
            elif p.is_dir():
                if p.name in PRUNE_DIRS:
                    self.cov.omit("vendor_or_cache_dir", self.rel(p) + "/")
                else:
                    dirs.append(p)
            elif p.is_file():
                files.append(p)
        units = {d.name: Unit(area, f"{subject_base}/{d.name}", [d], mode) for d in dirs}
        names = sorted(units, key=len, reverse=True)
        for f in files:
            code = CODE_PREFIX.match(f.name)
            stem = f.name.split(".")[0]
            norm = code.group(1) if code else LOOSE_SUFFIX.sub("", stem)
            match = next((d for d in names if norm == d or norm.startswith(d + "-") or norm.startswith(d + "_")), None)
            key = match or norm or f.name
            units.setdefault(key, Unit(area, f"{subject_base}/{key}", [], mode)).roots.append(f)
        return [units[k] for k in sorted(units)]

    def units(self) -> list[tuple[str, list[Unit]]]:
        r = self.root
        areas: list[tuple[str, list[Unit]]] = []
        exists = lambda *ps: [r / p for p in ps if (r / p).exists()]
        areas.append(("docs", [Unit("docs", "docs", exists("README.md", "CHANGELOG.md", "docs"))]))
        studio = [Unit("studio", "studio/evidence", exists("studio/evidence")),
                  Unit("studio", "studio/docs", exists("studio/docs", "studio/ontology.yaml", "studio/asset-manifest.json"))]
        for name in ("agents", "skills", "hooks", "rules", "scripts", "extensions", "presets"):
            if (r / "studio" / name).exists():
                self.cov.omit("studio_framework_out_of_scope", f"studio/{name}/")
        areas.append(("studio", [u for u in studio if u.roots]))
        for area in ("verification", "infra"):
            if (r / area).is_dir():
                areas.append((area, self.loose_units(area, r / area, area)))
        if (r / "tools").is_dir():
            areas.append(("tools", self.loose_units("tools", r / "tools", "tools")))
        if (r / "experiments").is_dir():
            areas.append(("experiments", self.loose_units("experiments", r / "experiments", "experiments")))
        if (r / "production").is_dir():
            prod: list[Unit] = []
            for tool in sorted((r / "production").iterdir()):
                if tool.is_dir() and not tool.is_symlink() and not tool.name.startswith("."):
                    prod += self.loose_units("production", tool, f"production/{tool.name}")
                elif tool.is_file():
                    prod.append(Unit("production", "production/_root", [tool]))
            areas.append(("production", prod))
        games = self.games()
        game_names = {g.name for g in games if g.parent == r}
        scratch = []
        for p in sorted(r.iterdir()):
            if p.name.startswith("."):
                self.cov.omit("hidden", p.name + ("/" if p.is_dir() else ""))
            elif p.is_symlink():
                self.cov.omit("symlink", p.name)
            elif p.is_dir() and p.name in ROOT_EXCLUDED:
                self.cov.omit(f"root_excluded: {ROOT_EXCLUDED[p.name]}", p.name + "/")
            elif p.is_dir() and p.name not in COVERED and p.name not in game_names:
                scratch.append(Unit("scratch", f"scratch/{p.name}", [p]))
            elif p.is_file() and p.name not in {"README.md", "CHANGELOG.md"}:
                self.cov.omit("root_workspace_file", p.name)
        areas.append(("scratch", scratch))
        areas.append(("projects", [Unit("projects", f"projects/{g.name}", [g], "prose") for g in games]))
        return areas

    # ---------------------------------------------------------------- walking
    def walk(self, unit: Unit, top: Path) -> Iterator[tuple[str, list[FileItem], list[str]]]:
        """Yield (dir rel, files, subdir notes) in deterministic order, pruning excluded trees."""
        stack = [top]
        while stack:
            d = stack.pop()
            try:
                entries = sorted(os.scandir(d), key=lambda e: e.name)
            except OSError:
                self.cov.omit("unreadable_dir", self.rel(Path(d)))
                continue
            files: list[FileItem] = []
            subdirs: list[Path] = []
            notes: list[str] = []
            for e in entries:
                path = Path(e.path)
                rel = self.rel(path)
                if e.name.startswith("."):
                    if e.name != ".git":
                        self.cov.omit("hidden", rel)
                    continue
                if e.is_symlink():
                    self.cov.omit("symlink", rel)
                    notes.append(f"{e.name} (symlink, not followed)")
                    continue
                if e.is_dir(follow_symlinks=False):
                    if e.name in PRUNE_DIRS or (e.name == "sources" and "/models/" in f"/{rel}/"):
                        self.cov.omit("vendor_or_cache_dir", rel + "/")
                        notes.append(f"{e.name}/ (vendor/cache, skipped)")
                        continue
                    origin = self.is_vendored_clone(path)
                    if origin:
                        self.cov.omit("vendored_git_clone", f"{rel}/ ({origin})")
                        notes.append(f"{e.name}/ (third-party git clone of {origin}, not imported)")
                        continue
                    subdirs.append(path)
                    notes.append(f"{e.name}/")
                elif e.is_file(follow_symlinks=False):
                    files.append(FileItem(path, rel, e.name, e.stat(follow_symlinks=False).st_size))
            yield self.rel(Path(d)) if Path(d) != self.root else ".", files, notes
            stack.extend(reversed(subdirs))

    def unit_records(self, unit: Unit) -> Iterator[dict]:
        loose = [p for p in unit.roots if p.is_file()]
        if loose:
            groups: dict[Path, list[FileItem]] = defaultdict(list)
            for p in loose:
                groups[p.parent].append(FileItem(p, self.rel(p), p.name, p.stat().st_size))
            for parent in sorted(groups):
                prel = self.rel(parent) if parent != self.root else "."
                yield from self.process_dir(unit, prel, groups[parent], [], loose=True)
        for top in unit.roots:
            if top.is_dir():
                origin = self.is_vendored_clone(top)
                if origin:
                    self.cov.omit("vendored_git_clone", f"{self.rel(top)}/ ({origin})")
                    continue
                for dirrel, files, notes in self.walk(unit, top):
                    unit.stats["dirs"] += 1
                    yield from self.process_dir(unit, dirrel, files, notes)
        yield from self.unit_summary(unit)

    # ---------------------------------------------------------------- per directory
    def process_dir(self, unit: Unit, dirrel: str, files: list[FileItem], notes: list[str],
                    loose: bool = False) -> Iterator[dict]:
        area, st = unit.area, unit.stats
        sections: list[str] = []
        prose_refs: list[str] = []
        binaries: list[tuple[str, FileItem]] = []
        scripts: list[str] = []
        for item in files:
            self.cov.files_seen[area] += 1
            self.cov.bytes_seen[area] += item.size
            st["files"] += 1
            st["bytes"] += item.size
            ext = ext_of(item.name)
            st["ext"][ext or "(none)"] += 1
            lname = item.name.lower()
            if SENSITIVE_FILES.match(lname):
                self.cov.omit("sensitive_name_or_job_record", item.rel, item.size)
                sections.append(f"## {item.name}\n(excluded: credential-like or generation job record)")
                continue
            if IGNORED_FILES.match(lname):
                self.cov.omit("license_lock_or_build_artifact", item.rel, item.size)
                continue
            if unit.mode == "prose" and ext not in PROSE_EXT - {".html", ".htm", ".ipynb"}:
                self.cov.omit("project_non_prose_out_of_scope", item.rel, item.size)
                continue
            if ext in PROSE_EXT:
                produced = yield from self.prose(unit, item, ext)
                if produced:
                    prose_refs.append(item.name)
            elif ext in STRUCT_EXT:
                section = yield from self.structured(unit, item, ext)
                if section:
                    sections.append(section)
            elif ext in LOG_EXT:
                produced = yield from self.log(unit, item)
                if produced:
                    prose_refs.append(item.name)
            elif ext in CODE_EXT:
                st["code"] += 1
                scripts.append(item.name)
                if item.size > 300 * 1024:
                    continue
                data, _ = self.read(item, CODE_HEAD)
                text = self.decode(data)
                header = code_header(text, ext) if text else ""
                if len(header) >= 40:
                    sections.append(f"## {item.name} (script header)\n{redact(header[:3000])}")
            else:
                cat = EXT_CATEGORY.get(ext, "other")
                binaries.append((cat, item))
                self.cov.indexed[cat] += 1
                self.cov.indexed_bytes[cat] += item.size
                if cat in NOTABLE:
                    st["notable"][cat] += 1
                if cat == "weights":
                    self.cov.omit("model_weights_referenced_not_read", item.rel, item.size)
                if ext in ARCHIVE_EXT:
                    st["archives"] += 1
                    yield from self.archive(unit, item)
        if unit.mode != "full" or not (binaries or sections or scripts or notes):
            return
        lines = [f"{'Loose files' if loose else 'Directory'} {dirrel} in {unit.subject}: {len(files)} files, "
                 f"{human(sum(f.size for f in files))}."]
        if binaries:
            by = defaultdict(list)
            for cat, item in binaries:
                by[(cat, ext_of(item.name) or "(none)")].append(item)
            lines.append("Output files by type: " + ", ".join(
                f"{cat} {ext}×{len(items)} ({human(sum(i.size for i in items))})" for (cat, ext), items in sorted(by.items())))
            notable = [i for c, i in binaries if c != "image"]
            if notable:
                lines.append("Outputs: " + "; ".join(f"{i.name} ({human(i.size)})" for i in notable[:80])
                             + (f"; … {len(notable) - 80} more" if len(notable) > 80 else ""))
            images = [i for c, i in binaries if c == "image"]
            if images:
                lines.append(f"Images ({len(images)}): " + ", ".join(i.name for i in images[:24])
                             + (f", … {len(images) - 24} more (last: {images[-1].name})" if len(images) > 24 else ""))
        if prose_refs:
            lines.append("Text reports here (imported separately): " + ", ".join(prose_refs))
        if scripts:
            lines.append(f"Scripts ({len(scripts)}): " + ", ".join(scripts[:40]) + (" …" if len(scripts) > 40 else ""))
        if notes:
            lines.append(f"Subdirectories ({len(notes)}): " + ", ".join(notes[:60]) + (" …" if len(notes) > 60 else ""))
        text = "\n".join(lines) + ("\n\n" + "\n\n".join(sections) if sections else "")
        sha = hashlib.sha256(text.encode()).hexdigest()
        target = f"{dirrel}/" if not loose else f"{unit.subject} (loose files in {dirrel}/)"
        title = f"Directory digest: {target} — output index and small structured results"
        yield from self.emit(unit, "digests_directory", target, title, redact(text), sha,
                             sum(f.size for f in files), "directory_digest")

    # ---------------------------------------------------------------- file kinds
    def prose(self, unit: Unit, item: FileItem, ext: str, data: bytes | None = None, member: str = ""):
        rel = item.rel
        cap = HTML_CAP if ext in {".html", ".htm"} else PROSE_CAP
        if data is None:
            data, truncated = self.read(item, cap)
        else:
            truncated = len(data) > cap
            data = data[:cap]
        text = self.decode(data)
        if text is None:
            self.cov.omit("binary_content_with_text_extension", rel, item.size)
            return False
        digest = hashlib.sha256(data).hexdigest()
        if unit.mode == "prose" and digest in self.template:
            self.cov.omit("template_copy", rel, item.size)
            return False
        if self.first_seen(digest, rel, item.size):
            return False
        try:
            if ext in {".html", ".htm"}:
                text, kind = strip_html(text), "html page text"
            elif ext == ".ipynb":
                text, kind = render_notebook(text), "notebook cells"
            else:
                kind = "markdown document" if ext in {".md", ".markdown"} else "text document"
        except ValueError:
            self.cov.omit("unparseable", rel, item.size)
            return False
        if len(text) > PROSE_CAP:
            truncated = True
            text = text[:PROSE_CAP]
        if truncated:
            self.cov.omit("prose_truncated", rel, item.size)
            text += f"\n\n[truncated: file is {human(item.size)}, first {human(PROSE_CAP)} of text imported]"
        unit.stats["prose"].append(rel)
        yield from self.emit(unit, "documents", rel, f"{rel} ({kind})", redact(text), digest, item.size,
                             "prose", extra=member)
        return True

    def structured(self, unit: Unit, item: FileItem, ext: str, data: bytes | None = None, member: str = ""):
        rel = item.rel
        cap = STRUCT_PARSE_CAP if ext in {".json", ".yaml", ".yml", ".toml"} else TABLE_CAP
        if data is None:
            if item.size > cap and ext in {".json", ".yaml", ".yml", ".toml"}:
                self.cov.omit("large_structured_indexed_only", rel, item.size)
                unit.stats["structured"] += 1
                return f"## {item.name}\n(large structured file, {human(item.size)}, not parsed)"
            data, truncated = self.read(item, cap)
        else:
            truncated = False
        text = self.decode(data)
        if text is None:
            self.cov.omit("binary_content_with_text_extension", rel, item.size)
            return None
        digest = hashlib.sha256(data).hexdigest()
        prior = self.first_seen(digest, rel, item.size)
        if prior:
            return f"## {item.name}\n(identical to {prior})"
        report = REPORT_NAME.search(item.name) is not None
        try:
            if ext == ".json":
                obj = json.loads(text)
                report = is_report(item.name, obj)
                body, kind = render_json_obj(obj)
            elif ext in {".jsonl", ".ndjson"}:
                body, kind = render_jsonl(text), "json lines"
            elif ext in {".csv", ".tsv"}:
                body, kind = render_table(text, "\t" if ext == ".tsv" else ","), "table"
            else:
                body, kind = redact(text[:64 * 1024]), "configuration/notes"
                if len(text) > 64 * 1024:
                    body += f"\n[truncated at 64 KB of {human(item.size)}]"
        except (ValueError, RecursionError, csv.Error):
            self.cov.omit("unparseable", rel, item.size)
            return f"## {item.name}\n(unparseable {ext} file, {human(item.size)})"
        if truncated:
            body += f"\n[table read truncated at {human(cap)} of {human(item.size)}]"
        unit.stats["structured"] += 1
        if len(body) <= SEPARATE_RENDER and not member and not (report and len(body) >= 200):
            return f"## {item.name} ({kind})\n{body}"
        yield from self.emit(unit, "reports", rel, f"{rel} ({kind})", body, digest, item.size, "structured",
                             extra=member)
        return None if member else f"## {item.name}\n({kind}, imported as separate report)"

    def log(self, unit: Unit, item: FileItem):
        with open(item.path, "rb") as fh:
            head = fh.read(LOG_HEAD)
            tail = b""
            if item.size > LOG_HEAD:
                fh.seek(max(LOG_HEAD, item.size - LOG_TAIL))
                tail = fh.read()
        if b"\x00" in head[:8192]:
            self.cov.omit("binary_content_with_text_extension", item.rel, item.size)
            return False
        digest = hashlib.sha256(head + tail).hexdigest()
        if self.first_seen(digest, item.rel, item.size):
            return False
        text = render_log(head.decode("utf-8", "replace"), tail.decode("utf-8", "replace"), item.size)
        unit.stats["logs"] += 1
        yield from self.emit(unit, "logs", item.rel, f"{item.rel} (run log excerpt)", text, digest, item.size, "log")
        return True

    def archive(self, unit: Unit, item: FileItem):
        rel = item.rel
        try:
            zf = zipfile.ZipFile(item.path)
        except (zipfile.BadZipFile, OSError) as exc:
            self.cov.omit("archive_not_independently_readable", rel, item.size)
            text = (f"Archive {rel} ({human(item.size)}) could not be opened on its own ({type(exc).__name__}); "
                    "likely one part of a split delivery. See sibling manifest/delivery files.")
            yield from self.emit(unit, "archives_outputs", rel, f"{rel} (archive)", text,
                                 hashlib.sha256(text.encode()).hexdigest(), item.size, "archive_index")
            return
        with zf:
            infos = sorted((i for i in zf.infolist() if not i.is_dir()), key=lambda i: i.filename)
            self.cov.zip_members_indexed += len(infos)
            by = Counter()
            size_by = Counter()
            for info in infos:
                e = ext_of(info.filename) or "(none)"
                by[e] += 1
                size_by[e] += info.file_size
            lines = [f"Archive {rel}: {len(infos)} files, {human(item.size)} compressed, "
                     f"{human(sum(i.file_size for i in infos))} uncompressed.",
                     "By type: " + ", ".join(f"{e}×{n} ({human(size_by[e])})" for e, n in sorted(by.items()))]
            tops = Counter(i.filename.split("/")[0] for i in infos)
            lines.append("Top-level entries: " + ", ".join(f"{k} ({n})" for k, n in sorted(tops.items())[:60]))
            lines.append("Members:")
            lines += [f"  {redact(i.filename)} ({human(i.file_size)})" for i in infos[:150]]
            if len(infos) > 150:
                lines.append(f"  … {len(infos) - 150} more members")
            index = "\n".join(lines)
            yield from self.emit(unit, "archives_outputs", rel, f"{rel} (archive member index)", index,
                                 hashlib.sha256(index.encode()).hexdigest(), item.size, "archive_index")
            budget, read = ZIP_TEXT_BUDGET, 0
            for info in infos:
                parts = info.filename.split("/")
                name = parts[-1]
                e = ext_of(name)
                if e not in PROSE_EXT and e not in STRUCT_EXT and e not in LOG_EXT:
                    continue
                if any(p in PRUNE_DIRS or p.startswith(".") for p in parts) or SENSITIVE_FILES.match(name.lower()) \
                        or IGNORED_FILES.match(name.lower()):
                    self.cov.omit("archive_member_excluded", f"{rel}!{info.filename}", info.file_size)
                    continue
                if info.flag_bits & 0x1:
                    self.cov.omit("archive_member_encrypted", f"{rel}!{info.filename}", info.file_size)
                    continue
                if info.file_size > ZIP_MEMBER_CAP or info.file_size > budget or read >= ZIP_TEXT_MEMBERS:
                    self.cov.omit("archive_member_over_budget", f"{rel}!{info.filename}", info.file_size)
                    continue
                try:
                    data = zf.read(info)
                except (zipfile.BadZipFile, OSError, NotImplementedError, RuntimeError):
                    self.cov.omit("archive_member_unreadable", f"{rel}!{info.filename}", info.file_size)
                    continue
                budget -= len(data)
                read += 1
                self.cov.zip_members_read += 1
                member = FileItem(item.path, f"{rel}!{info.filename}", name, info.file_size)
                extra = f" member={info.filename}"
                if e in STRUCT_EXT:
                    yield from self.structured(unit, member, e, data=data, member=extra)
                elif e in PROSE_EXT:
                    yield from self.prose(unit, member, e, data=data, member=extra)
                else:
                    if self.first_seen(hashlib.sha256(data).hexdigest(), member.rel, len(data)):
                        continue
                    text = render_log(data[:LOG_HEAD].decode("utf-8", "replace"),
                                      data[LOG_HEAD:][-LOG_TAIL:].decode("utf-8", "replace"), len(data))
                    yield from self.emit(unit, "logs", member.rel, f"{member.rel} (run log excerpt)", text,
                                         hashlib.sha256(data).hexdigest(), len(data), "log", extra=extra)

    # ---------------------------------------------------------------- summaries
    def unit_summary(self, unit: Unit) -> Iterator[dict]:
        st = unit.stats
        if not st["files"]:
            return
        has_text = bool(st["prose"])
        info = {"subject": unit.subject, "area": unit.area, "files": st["files"], "bytes": st["bytes"],
                "prose_reports": len(st["prose"]), "structured": st["structured"], "logs": st["logs"],
                "archives": st["archives"], "records": st["records"], "has_text_report": has_text}
        self.cov.units.append(info)
        lines = [f"Unit {unit.subject} ({unit.area}): {st['files']} files, {human(st['bytes'])}, {st['dirs']} directories.",
                 "Roots: " + ", ".join(self.rel(p) + ("/" if p.is_dir() else "") for p in unit.roots)]
        lines.append("File types: " + ", ".join(f"{e}×{n}" for e, n in sorted(st["ext"].items(), key=lambda x: (-x[1], x[0]))[:40]))
        if st["notable"]:
            lines.append("Notable outputs: " + ", ".join(f"{c}×{n}" for c, n in sorted(st["notable"].items())))
        lines.append(f"Structured result files: {st['structured']}; run logs: {st['logs']}; archives: {st['archives']}; scripts: {st['code']}.")
        if has_text:
            lines.append(f"Text reports ({len(st['prose'])}): " + ", ".join(st["prose"][:120])
                         + (" …" if len(st["prose"]) > 120 else ""))
        else:
            lines.append("No prose report exists for this unit; its findings are carried by the directory digests "
                         "(structured results, script headers) and the indexes of real output files below it.")
        text = "\n".join(lines)
        yield from self.emit(unit, "summarizes_unit", f"{unit.subject} (unit summary)",
                             f"Unit summary: {unit.subject}", redact(text),
                             hashlib.sha256(text.encode()).hexdigest(), st["bytes"], "unit_summary")

    def area_summary(self, area: str, units: list[Unit]) -> Iterator[dict]:
        live = [u for u in units if u.stats["files"]]
        if not live:
            return
        lines = [f"Area {area}: {len(live)} units, {sum(u.stats['files'] for u in live)} files, "
                 f"{human(sum(u.stats['bytes'] for u in live))}."]
        no_text = [u.subject for u in live if not u.stats["prose"]]
        for u in live:
            st = u.stats
            lines.append(f"- {u.subject}: {st['files']} files, {len(st['prose'])} text reports, "
                         f"{st['structured']} structured, {st['archives']} archives"
                         + ("" if st["prose"] else " (index/structured only)"))
        if no_text:
            lines.append(f"Units without prose reports ({len(no_text)}): " + ", ".join(no_text))
        text = "\n".join(lines)
        unit = Unit(area, area, [])
        yield from self.emit(unit, "summarizes_area", f"{area} (area summary)", f"Area summary: {area}", text,
                             hashlib.sha256(text.encode()).hexdigest(), sum(u.stats["bytes"] for u in live),
                             "area_summary")

    # ---------------------------------------------------------------- entry
    def load_template(self) -> None:
        tpl = self.root / "template"
        if not tpl.is_dir():
            return
        for dirpath, dirnames, filenames in os.walk(tpl):
            dirnames[:] = sorted(d for d in dirnames if d not in PRUNE_DIRS - {"engine-reference"})
            for name in filenames:
                if ext_of(name) in PROSE_EXT:
                    try:
                        data = (Path(dirpath) / name).read_bytes()[:PROSE_CAP]
                    except OSError:
                        continue
                    self.template.add(hashlib.sha256(data).hexdigest())

    def run(self) -> Iterator[dict]:
        self.load_template()
        for area, units in self.units():
            for unit in units:
                yield from self.unit_records(unit)
            yield from self.area_summary(area, units)


def clip(value: str, limit: int) -> str:
    if len(value) <= limit:
        return value
    digest = hashlib.sha256(value.encode()).hexdigest()[:12]
    keep = limit - len(digest) - 3
    return f"…{digest}:{value[-keep:]}"


def records(root: Path, coverage: Coverage | None = None) -> Iterator[dict]:
    """Yield knowledge records {subject, relation, target, fact, source} for the GameStudio corpus."""
    yield from Extractor(Path(root), coverage if coverage is not None else Coverage()).run()

# --------------------------------------------------------------------------- dry run


def verify(record: dict) -> list[str]:
    problems = []
    if tuple(sorted(record)) != tuple(sorted(FIELDS)):
        problems.append(f"fields {sorted(record)}")
    for key, limit in LIMITS.items():
        value = record.get(key)
        if not isinstance(value, str) or not value.strip():
            problems.append(f"{key} empty or not a string")
        elif len(value) > limit:
            problems.append(f"{key} length {len(value)} > {limit}")
    return problems


def main(argv: Iterable[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Dry-run GameStudio corpus extraction with coverage and verification.")
    ap.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    ap.add_argument("--json", action="store_true", help="print full coverage as JSON")
    ap.add_argument("--samples", type=int, default=0, help="print N sample records per relation")
    args = ap.parse_args(list(argv) if argv is not None else None)

    cov = Coverage()
    stream = hashlib.sha256()
    keys: set[bytes] = set()
    violations: list[str] = []
    by_relation = Counter()
    samples: dict[str, list] = defaultdict(list)
    longest = Counter()
    total = 0
    for rec in records(args.root, cov):
        total += 1
        problems = verify(rec)
        key = hashlib.sha256(f"{rec['subject']}\0{rec['relation']}\0{rec['target']}".encode()).digest()
        if key in keys:
            problems.append("duplicate subject/relation/target")
        keys.add(key)
        if problems and len(violations) < 50:
            violations.append(f"{rec.get('target')}: {'; '.join(problems)}")
        stream.update(json.dumps(rec, ensure_ascii=False, sort_keys=True).encode() + b"\n")
        by_relation[rec["relation"]] += 1
        for k in FIELDS:
            longest[k] = max(longest[k], len(rec[k]))
        if len(samples[rec["relation"]]) < args.samples:
            samples[rec["relation"]].append(rec)

    data = cov.as_dict()
    data.update(records_total=total, records_by_relation=dict(by_relation), stream_sha256=stream.hexdigest(),
                max_lengths=dict(longest), violations=violations)
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=1))
    else:
        print(f"root: {args.root}  records: {total}  stream sha256: {stream.hexdigest()}")
        print("records by relation: " + ", ".join(f"{k}={v}" for k, v in sorted(by_relation.items())))
        print("max field lengths: " + ", ".join(f"{k}={longest[k]}/{LIMITS[k]}" for k in FIELDS))
        print("\narea         files      bytes   records")
        for area in sorted(cov.files_seen.keys() | cov.records.keys()):
            print(f"{area:<12} {cov.files_seen[area]:>6} {human(cov.bytes_seen[area]):>10} {cov.records[area]:>8}")
        print("\ndocuments: " + ", ".join(f"{a}/{k}={n}" for (a, k), n in sorted(cov.docs.items())))
        print("\nindexed by reference only (never read):")
        for cat, n in sorted(cov.indexed.items()):
            print(f"  {cat:<10} {n:>7} files {human(cov.indexed_bytes[cat]):>10}")
        print(f"archive members indexed: {cov.zip_members_indexed}, text members read: {cov.zip_members_read}")
        print("\nomissions:")
        for reason, o in sorted(cov.omitted.items()):
            print(f"  {reason}: {o.count} ({human(o.bytes)}) e.g. {', '.join(o.examples[:3])}")
        units = cov.units
        no_text = [u["subject"] for u in units if not u["has_text_report"]]
        print(f"\nunits: {len(units)}; with prose reports: {len(units) - len(no_text)}; index/structured only: {len(no_text)}")
        for area in ("experiments", "production"):
            names = [u["subject"] for u in units if u["area"] == area and not u["has_text_report"]]
            if names:
                print(f"  {area} without prose ({len(names)}): {', '.join(names[:80])}{' …' if len(names) > 80 else ''}")
        for rel, recs in sorted(samples.items()):
            for rec in recs:
                print(f"\n--- sample {rel}\n" + json.dumps({**rec, "fact": rec["fact"][:600]}, ensure_ascii=False, indent=1))
        print(f"\nverification: {'OK' if not violations else f'{len(violations)} violations'}")
        for v in violations:
            print("  " + v)
    return 1 if violations else 0


if __name__ == "__main__":
    sys.exit(main())
