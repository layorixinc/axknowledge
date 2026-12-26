import json
import re
import unicodedata
from pathlib import Path


def normalize(text):
    text = unicodedata.normalize("NFKC", text).lower()
    # "nb 3" -> "nb3", but a version stays apart: "godot 4.8" -> "godot", "4.8".
    return re.sub(r"\b([a-z]+)[- ](\d+)\b(?!\.\d)", r"\1\2", text)


# WO-12: a version such as 4.8 or 4.7.2 is one word.
VERSION = re.compile(r"\d+(?:\.\d+)+")


def words(text):
    return re.findall(VERSION.pattern + r"|[가-힣]+|[a-z0-9]+|[^\W\d_a-z가-힣]+", normalize(text))


# WO-04: query-side Korean normalization. Documents are indexed unchanged (words + bigrams), so a
# stem such as "몸통" still meets "몸통이" in a document through its bigrams.
ENDINGS = sorted(
    "적으로 에서는 으로는 거리던 거리는 거렸던 에서 으로 이었 였지 였던 하던 이던 에게 까지 부터 처럼 보다 하고 이랑 "
    "거린 거렸 거려 던 이 가 은 는 을 를 의 에 로 와 과 도 만".split(),
    key=len,
    reverse=True,
)
def tokens(text, parts=True):
    """Index tokens: words, Hangul bigrams of longer words, and a version's numbers."""
    for word in words(text):
        yield word
        if VERSION.fullmatch(word):
            # Documents also index a version's numbers; a query asks for the whole version.
            if parts:
                yield from word.split(".")
        elif len(word) > 2 and "가" <= word[0] <= "힣":
            yield from (word[i : i + 2] for i in range(len(word) - 1))


# Request and question wording carries no topic; cause words become an intent instead.
QUESTION = set(
    "뭐 뭐였지 뭐야 뭔가 무엇 어떤 어떻게 왜 알려줘 있나 인가 대한 관련 이유 원인 때문 "
    "몇 개 개야 거야 건 거 것 수 있게 그랬어 그랬지 됐어 했어 맞지 맞아".split()
)
# WO-12: number words are asked as digits ("베스트 다섯 개" -> "5"), as records write them.
NUMBERS = dict(zip("하나 둘 셋 넷 다섯 여섯 일곱 여덟 아홉 열".split(), map(str, range(1, 11))))
# A particle that may follow a one-syllable noun ("뼈가", "본을").
SHORT_PARTICLES = ("가", "는", "를", "은", "을", "의")
CAUSE_ASK = re.compile(r"이유|원인|왜|때문")
CAUSE_TEXT = re.compile(r"원인|때문|탓|과정에서|(?:으)?로 인해")


def stem(word):
    if re.fullmatch(r"[가-힣]+", word):
        for ending in ENDINGS:
            if word.endswith(ending) and len(word) - len(ending) >= 2:
                return word[: -len(ending)]
    return word


def query_words(text):
    stems = [NUMBERS.get(w, stem(w)) for w in words(text)]
    return [w for w in stems if w not in QUESTION] or stems


class Prefix(str):
    """A one-syllable noun cut from "뼈가": matched as the start of a word ("뼈대", "뼈를").
    Other one-syllable query words ("네", "잘") still match only themselves."""


def short(word):
    return isinstance(word, Prefix)


def shorten(word, df):
    """A two-syllable word ending in a particle that the index never saw ("뼈가") is asked
    as its one-syllable noun. Known words ("평가", "마을") keep their spelling."""
    if len(word) == 2 and re.fullmatch(r"[가-힣]+", word) and word.endswith(SHORT_PARTICLES) and df(word) == 0:
        return Prefix(word[0])
    return word


def has(present, token):
    """`token` is among a document's index tokens (a one-syllable noun as a word prefix)."""
    if token in present:
        return True
    return short(token) and any(t.startswith(token) for t in present)


def asks_cause(text):
    return bool(CAUSE_ASK.search(normalize(text)))


IDENTIFIER_SHARE = 0.02  # a Latin word in at most 2% of a space's records is a code or a name
IDENTIFIER_FLOOR = 5


def identifiers(query, df, total):
    """Rare Latin/alphanumeric query words (experiment codes, product and character names)."""
    limit = max(IDENTIFIER_FLOOR, IDENTIFIER_SHARE * total)
    return [
        w for w in query
        if len(w) > 1 and re.fullmatch(r"[a-z0-9]+", w) and re.search(r"[a-z]", w) and 0 < df(w) <= limit
    ]


def needed(word):
    """Index tokens a document needs to contain `word` (long Hangul words match by their bigrams)."""
    if short(word):
        return [word]
    if len(word) > 2 and "가" <= word[0] <= "힣":
        return [word[i : i + 2] for i in range(len(word) - 1)]
    return [word]


def matched_words(query, present, groups):
    """Query words a document contains, literally or through an alias of their concept group."""

    def satisfied(word):
        if all(has(present, t) for t in needed(word)):
            return True
        return any(
            any(word in a for a in aliases) and any(p and all(t in present for t in p) for p in aliases)
            for aliases in groups.values()
        )

    return [w for w in query if satisfied(w)]


def word_coverage(query, present, groups):
    """Share of query words found literally or through an alias of their concept group."""
    return len(matched_words(query, present, groups)) / len(query)


# 400 characters keep first pages near their old record count at the default budget (600: -13%).
PASSAGE, PASSAGE_STEP, PREVIEW = 400, 150, 540  # PREVIEW matches paging.page's fact cap
BOUNDARY = re.compile(r"[.!?。]\s|\n")


def passage(fact, query, groups):
    """WO-14: (start, end, coverage) of the window of `fact` holding the largest share of the asked
    words (aliases included); the earliest wins a tie. The start moves back to a line or sentence
    boundary within 100 characters."""
    best = (0, min(len(fact), PASSAGE), -1.0)
    for start in range(0, max(1, len(fact) - PASSAGE // 2), PASSAGE_STEP):
        window = fact[start : start + PASSAGE]
        coverage = word_coverage(query, set(tokens(window)), groups) if query else 0.0
        if coverage > best[2]:
            best = (start, start + len(window), coverage)
            if coverage == 1.0:
                break
    start, end, coverage = best
    if start:
        cut = [m.end() for m in BOUNDARY.finditer(fact, max(0, start - 100), start)]
        if cut:
            start = cut[-1]
    return start, end, coverage


PUNCTUATION = re.compile(r"[·|,()\[\]{}<>:;'\"`*_#-]")  # "/" stays: path segments are not phrases


def phrase_hits(query, text, cap=3):
    """Consecutive query words that also stand next to each other in `text` (at most `cap`)."""
    flat = " ".join(PUNCTUATION.sub(" ", normalize(text)).split())
    pairs = {(a, b) for a, b in zip(query, query[1:])}
    return min(cap, sum(f"{a} {b}" in flat or f"{a}{b}" in flat for a, b in pairs))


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


# WO-12: "고도" is also the Korean word for altitude; it means Godot only next to a version or an
# engine word.
GODOT = (("godot",), ("고도",))
ENGINE = re.compile(r"엔진|빌드|웹|에디터|gdscript|godot|gdextension")


def expand(query):
    q = normalize(query)
    intent = next((rel for rel, pattern in INTENTS if re.search(pattern, q)), None)
    groups = {
        k: aliases
        for k, pattern, aliases in GROUPS
        if (not k.startswith("route:") or intent == "Guides") and pattern.search(q)
    }
    if "고도" in q and (VERSION.search(q) or ENGINE.search(q)):
        groups["tool:godot"] = GODOT
    return intent, groups


def candidates(idx, terms, groups, intent, relation, limit, codes=()):
    def best(keys, rel):
        # A one-syllable noun matches words that start with it.
        match = " OR ".join('"' + t + '"' + ("*" if short(t) else "") for t in sorted(keys) if t)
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
    # Records carrying a rare code always compete, as direct evidence.
    coded = {cid for code in codes for cid in best({code}, relation)}
    for cid in coded:
        ranks.setdefault(cid, 0)
    return ranks, set(direct) | coded


def rank(doc, present, terms, groups, intent, prior, cause=False, query=(), codes=()):
    # Word coverage rewards records that state every asked word. A cause record rarely repeats the
    # symptom wording, so cause questions keep the softer token coverage.
    if query and not cause:
        coverage = word_coverage(query, present, groups)
    else:
        coverage = sum(has(present, t) for t in terms) / len(terms)
    matched = sum(
        key == doc["subject"]
        or any(p and all(t in present for t in p) for p in aliases)
        for key, aliases in groups.items()
    )
    # Like word coverage, a cause record may omit the symptom's concept (WO-12).
    concept = min(1.0, matched / max(1, len(groups) - (1 if cause and len(groups) > 1 else 0)))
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
    if cause and CAUSE_TEXT.search(doc["fact"]):
        score += 0.45
    if doc["relation"] in ("digests_directory", "archives_outputs", "summarizes_area"):
        score *= 0.65
    # A cause question repeats the symptom; adjacency would favour records that only restate it.
    if query and not cause:
        score += 0.1 * phrase_hits(query, doc["subject"] + " " + doc["fact"])
    if codes and not any(c in present for c in codes):
        score *= 0.5
    return score
