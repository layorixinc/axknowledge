"""WO-05: group search results that carry the same text in different forms (pure, no I/O).

Two results are the same content only when, in the same space and not two parts of one chunked
document, either (1) they come from the same file and the shorter normalized text is an exact
substring of the longer one (legacy section vs imported chunk), or (2) their normalized texts are
identical (a copy, e.g. inside an archive). A single different word keeps results apart, so
other versions and opposite conclusions are never hidden. Records themselves are never changed.
"""

import re

from segments import parse as parse_segment, source_file

HEADER = re.compile(r"\A[^\n]*\n(?:Part \d+/\d+ · [^\n]*\n)?")
LINK = re.compile(r"<url:[^>]*>|https?://[^\s)\]>]+")
MIN_CHARS = 100


def text(doc):
    """Body without the import header and links, lower-cased letters and digits only."""
    fact = doc["fact"]
    if doc["source"].startswith("gamestudio:"):
        fact = HEADER.sub("", fact, count=1)
    return re.sub(r"[\W_]+", "", LINK.sub("", fact).lower())


def same_content(a, b):
    return _same(a, text(a), b, text(b))


def _same(a, ta, b, tb):
    if a["space"] != b["space"]:
        return False
    sa, sb = parse_segment(a["source"]), parse_segment(b["source"])
    if sa and sb and (sa["document"], sa["version"]) == (sb["document"], sb["version"]):
        return False
    short, long_ = sorted((ta, tb), key=len)
    if len(short) < MIN_CHARS:
        return False
    if short == long_:
        return True
    file = source_file(a["source"])
    return file is not None and file == source_file(b["source"]) and short in long_


def alternate(doc):
    return {k: doc[k] for k in ("id", "revision", "relation", "source")}


def joins(doc, own, members):
    """Same content as the group's representative, or an exact copy of any member. Containment is
    not transitive: two sections inside one chunk are different evidence."""
    rep, rep_text = members[0]
    return _same(doc, own, rep, rep_text) or any(
        own == tx and _same(doc, own, x, tx) for x, tx in members[1:]
    )


def group(docs, limit):
    """Up to `limit` representatives in input order, each listing same-content results as
    `alternates`. Later results only add alternates once the representatives are full."""
    reps, members = [], []
    for doc in docs:
        own = text(doc)
        found = next((i for i, m in enumerate(members) if joins(doc, own, m)), None)
        if found is None:
            if len(reps) < limit:
                reps.append({k: v for k, v in doc.items() if k != "alternates"})
                members.append([(doc, own)])
            continue
        rep = reps[found]
        rep.setdefault("alternates", []).append(alternate(doc))
        rep["alternates"] += doc.get("alternates", [])
        members[found].append((doc, own))
    for rep, (doc, _) in zip(reps, (m[0] for m in members)):
        if doc.get("alternates"):
            rep["alternates"] = doc["alternates"] + rep.get("alternates", [])
    return reps
