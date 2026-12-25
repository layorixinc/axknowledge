import json
import re
import unicodedata
from pathlib import Path


def normalize(text):
    text = unicodedata.normalize("NFKC", text).lower()
    return re.sub(r"\b([a-z]+)[- ](\d+)", r"\1\2", text)


def words(text):
    return re.findall(r"[가-힣]+|[a-z0-9]+|[^\W\d_a-z가-힣]+", normalize(text))


# Route cues describe related tasks; only expand those when looking for procedures.
VOCAB = json.loads(Path(__file__).with_name("vocabulary.json").read_text())
VOCAB["contact"] += ["발이 밀리", "미끄러짐", "발 미끄러짐", "foot slide"]
VOCAB["walk"] = ["보행", "걸음", "걷기", "walk", "walking"]
VOCAB["run"] = ["질주", "달리기", "달릴", "달리는", "sprint", "running"]
VOCAB["banana"] = ["나노바나나", "nb3", "nano banana"]
VOCAB["kling"] = ["클링", "kling"]
VOCAB["sliding"] = ["바닥에서 미끄러", "foot sliding", "접지 보정", "root motion"]


def compile_group(key, values):
    aliases = [v for v in values if len(v) > 1]
    pattern = "|".join(
        r"(?<![a-z0-9])" + re.escape(v) + r"(?![a-z0-9])"
        if v.isascii()
        else re.escape(v)
        for v in map(normalize, aliases)
    )
    return key, re.compile(pattern), tuple(tuple(words(v)) for v in aliases)


GROUPS = [
    compile_group(k, v)
    for k, v in VOCAB.items()
    if len(v) > 1 and any(len(x) > 1 for x in v)
]
INTENTS = [
    ("implemented_by", r"구현|서버|코드 위치"),
    ("part_of", r"소속|속하"),
    ("PreferredOver", r"선호|좋아한"),
    ("Guides", r"경로|절차|워크플로|방법|입력 자료"),
    ("ValidatedBy", r"오차|측정값|어떻게 해결"),
]


def expand(query):
    q = normalize(query)
    intent = next((rel for rel, pattern in INTENTS if re.search(pattern, q)), None)
    groups = {
        k: aliases
        for k, pattern, aliases in GROUPS
        if (not k.startswith("route:") or intent == "Guides") and pattern.search(q)
    }
    return intent, groups


def candidates(idx, terms, groups, intent, relation, limit):
    def best(keys, rel):
        match = " OR ".join('"' + t + '"' for t in sorted(keys) if t)
        if not match:
            return []
        sql = "SELECT id FROM docs WHERE docs MATCH ?"
        args = [match]
        if rel:
            sql += " AND rel=?"
            args.append(rel)
        return [
            row[0]
            for row in idx.execute(
                sql + " ORDER BY bm25(docs,0,0,6,1,2),id LIMIT ?",
                (*args, max(8, limit)),
            )
        ]

    if len(groups) == 1 and len(terms) <= 3:
        # For an exact synonym lookup, search every spelling on equal footing.
        aliases = next(iter(groups.values()))
        if (terms[0],) in aliases and all(t in terms[0] for t in terms):
            ids = best({w for p in aliases if len(p) == 1 for w in p}, relation)
            return {cid: 1 / (i + 1) for i, cid in enumerate(ids)}, set(ids)
    direct = best(terms, relation)
    extra = {
        w
        for aliases in groups.values()
        for phrase in aliases
        for w in phrase
        if len(w) > 1
    } - set(terms)
    expanded = best(extra, relation)
    focused = (
        best(set(terms) | extra, relation or intent) if intent and not relation else []
    )
    ranks = {}
    for ids, weight in [(direct, 1), (expanded, 0.72), (focused, 1)]:
        for i, cid in enumerate(ids):
            ranks[cid] = ranks.get(cid, 0) + weight / (i + 2)
    return ranks, set(direct)


def rank(doc, present, terms, groups, intent, prior):
    coverage = sum(t in present for t in terms) / len(terms)
    matched = sum(
        key == doc["subject"]
        or any(p and all(t in present for t in p) for p in aliases)
        for key, aliases in groups.items()
    )
    concept = matched / max(1, len(groups))
    if len(groups) == 1 and len(terms) <= 3:
        aliases = next(iter(groups.values()))
        if (terms[0],) in aliases and all(t in terms[0] for t in terms):
            title = set(words(doc["subject"]))
            coverage = float(bool(matched)) + float(
                any(len(p) == 1 and p[0] in title for p in aliases)
            )
    # Long reports often mention every broad concept in unrelated sections.
    density = min(1.0, (1200 / max(1, len(doc["fact"]))) ** 0.5)
    score = (coverage + 0.38 * concept) * density + 0.45 * prior
    if doc["relation"] == intent:
        score += 0.55
    if doc["subject"] in groups:
        score += 0.55
    if doc["relation"] in ("digests_directory", "archives_outputs", "summarizes_area"):
        score *= 0.65
    return score
