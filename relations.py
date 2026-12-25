"""WO-07: relation candidates between sections of one source document (pure functions, no I/O).

A candidate exists only where a record's own text mentions another section's code. Section order
alone never implies a relation. Direction: the record stating the evidence -> the mentioned section.
"""

import re

from segments import parse as parse_segment

CODE = r"[A-Z][A-Z0-9]{0,3}(?:-[A-Z0-9]{1,4})?"
LABEL = re.compile(r"^(?:[^:]{1,40}:\s*)?(" + CODE + r")\s+\S")
SPLIT = re.compile(r"(?<=[.!?])\s+|\n+|\s+·\s+")
LINE = re.compile(r":(\d+)(?: part=\d+/\d+)?$")
KINDS = [
    ("Explains", re.compile(r"원인|때문|탓|과정에서|문제|찌그러|변형|실패")),
    ("ComparedWith", re.compile(r"비교|대조|대비|순이다|보다|→")),
    ("BuildsOn", re.compile(r"유지|기준|바탕|같다|재사용|고정")),
]
ORDER = {name: i for i, name in enumerate([k for k, _ in KINDS] + ["References"])}
JUDGMENT = re.compile(r"사용자|선호|승인|판단|채택")
MEASUREMENT = re.compile(r"\d(?:[\d.,]*)\s*(?:%|px|ms|시점|개)")
EVIDENCE = 3
SENTENCE = 300


def label(subject):
    m = LABEL.match(subject)
    return m[1] if m else None


def sentences(text):
    # Markdown list markers carry no meaning in evidence.
    return [s for s in (re.sub(r"^[-*•]\s+", "", s.strip()) for s in SPLIT.split(text)) if s]


def mentions(sentence, code):
    return re.search(r"(?<![A-Za-z0-9-])" + re.escape(code) + r"(?![A-Za-z0-9-])", sentence) is not None


def kind(sentence):
    return next((name for name, cue in KINDS if cue.search(sentence)), "References")


def basis(sentence):
    if JUDGMENT.search(sentence):
        return "judgment"
    return "measurement" if MEASUREMENT.search(sentence) else "text"


def position(row):
    seg = parse_segment(row["source"])
    line = LINE.search(row["source"])
    return (seg["index"] if seg else 1, int(line[1]) if line else 0, row["id"])


def summary(row):
    return {k: row[k] for k in ("id", "revision", "subject", "source")}


def suggest(record, siblings, linked, limit):
    """Candidates for `record` among active `siblings` of its document, excluding `linked`
    (relation, target id) pairs that already exist in this direction."""
    own = label(record["subject"])
    if not own:
        return []
    sections = {}
    for row in sorted(siblings, key=position):
        code = label(row["subject"])
        if code and code != own:
            sections.setdefault(code, row)
    found = {}
    for sentence in sentences(record["fact"]):
        for code, row in sections.items():
            if not mentions(sentence, code):
                continue
            key = (kind(sentence), row["id"])
            if key in linked:
                continue
            entry = found.setdefault(key, dict(relation=key[0], target=summary(row), evidence=[]))
            if len(entry["evidence"]) < EVIDENCE:
                entry["evidence"].append(dict(sentence=sentence[:SENTENCE], basis=basis(sentence)))
    order = sorted(
        found.values(),
        key=lambda c: (-len(c["evidence"]), ORDER[c["relation"]], position(c["target"])),
    )
    return order[:limit]
