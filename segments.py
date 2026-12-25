"""WO-03: identify ordered parts of one source document (pure functions, no I/O)."""

import re

# Imported chunk: "gamestudio:<path> chunk=i/n sha256=<hex> ..." (import_studio.emit).
IMPORTED = re.compile(r"^gamestudio:(?P<doc>.+?) chunk=(?P<i>[1-9]\d*)/(?P<n>[1-9]\d*) sha256=(?P<ver>[0-9a-f]{16,64})(?:\s|$)")
# Legacy section part after remap_legacy: "<path>:<line> part=i/n".
LEGACY = re.compile(r"^(?P<doc>\S+:\d+) part=(?P<i>[1-9]\d*)/(?P<n>[1-9]\d*)$")
# Legacy section record before remap: "<path>:<line>".
SECTION = re.compile(r"^(?P<path>[^\s:]+\.[A-Za-z0-9]+):(?P<line>[1-9]\d*)$")
HEADING = re.compile(r"^(#{1,6})\s+(.*\S)\s*$")
PROBE = 40


def parse(source: str) -> dict | None:
    """Return {document, version, index, total} for a segment source, else None."""
    for pattern, versioned in ((IMPORTED, True), (LEGACY, False)):
        m = pattern.match(source)
        if m:
            index, total = int(m["i"]), int(m["n"])
            if index > total:
                return None
            return dict(document=m["doc"], version=m["ver"] if versioned else "", index=index, total=total)
    return None


def source_file(source: str) -> str | None:
    """Document file of an imported chunk or a legacy section (WO-07 groups sibling sections)."""
    seg = parse(source)
    if seg:
        return re.sub(r":\d+$", "", seg["document"])
    m = SECTION.match(source)
    return m["path"] if m else None


def collapse(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def section(source_text: str, line: int) -> tuple[str, str] | None:
    """(title, flattened body) of the Markdown section whose heading is on 1-based `line`."""
    lines = source_text.splitlines()
    if not 1 <= line <= len(lines):
        return None
    head = HEADING.match(lines[line - 1])
    if not head:
        return None
    level, title = len(head[1]), head[2]
    body = []
    for text in lines[line:]:
        nxt = HEADING.match(text)
        if nxt and len(nxt[1]) <= level:
            break
        body.append(text)
    # Legacy facts dropped heading markers and newlines.
    flat = " ".join(HEADING.sub(r"\2", t) for t in body)
    return title, collapse(flat)


def order_parts(parts: list[dict], source_text: str, line: int) -> dict:
    """Order legacy parts ({id, fact}) by where their text starts inside the source section."""
    found = section(source_text, line)
    if not found:
        return dict(order=None, reason=f"no Markdown heading on line {line}")
    title, body = found
    starts = {}
    for part in parts:
        text = collapse(part["fact"])
        text = text.removeprefix(collapse(title)).strip()
        probe = text[:PROBE]
        at = body.find(probe) if probe else -1
        if at < 0:
            return dict(order=None, reason=f"part {part['id']} not found in section")
        if at in starts.values():
            return dict(order=None, reason=f"parts start at the same position {at}")
        starts[part["id"]] = at
    return dict(order=sorted(starts, key=starts.get), reason=None)
