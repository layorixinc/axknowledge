import json
import unittest
from paging import page, read_part
from hybrid import fuse
from retrieval import tokens
from retrieval import (
    asks_cause, expand, has, identifiers, matched_words, phrase_hits, query_words, shorten, word_coverage, words,
)


class SearchTests(unittest.TestCase):
    def test_utf8_and_cursor(self):
        fact = '한글\\"\n' * 1800
        rows = [
            dict(
                space="personal",
                id=str(i),
                revision=2,
                fact=fact,
                source="출처" * 900,
                subject="가" * 512,
                target="나" * 512,
                relation="연구",
            )
            for i in range(24)
        ]
        offset = 0
        ids = []
        while offset is not None:
            p = page(rows, offset, 4096)
            self.assertLessEqual(len(json.dumps(p, ensure_ascii=False).encode()), 4096)
            ids.extend(r["id"] for r in p["result"])
            self.assertTrue(p["truncated"])
            self.assertIn("knowledge_read", p["instruction"])
            offset = p["next_offset"]
        self.assertEqual(ids, [r["id"] for r in rows])
        offset = 0
        chunks = []
        while offset is not None:
            p = read_part(rows[0], offset, 401)
            chunks.append(p["fact"])
            offset = p["next_offset"]
        self.assertEqual("".join(chunks), fact)

    def test_query_words_strip_particles_and_endings(self):
        # WO-04 S1: query side only; at least two syllables always remain.
        self.assertEqual(query_words("스파인에서 몸통이 울렁거리던"), ["스파인", "몸통", "울렁"])
        self.assertEqual(query_words("시각적으로 가장 잘 나온 상위 5개"), ["시각", "가장", "잘", "나온", "상위", "5"])
        self.assertEqual(query_words("길이 높이 팔라딘을"), ["길이", "높이", "팔라딘"])
        self.assertEqual(query_words("NB3 OpenPose 팔"), ["nb3", "openpose", "팔"])

    def test_question_words_are_dropped_unless_nothing_remains(self):
        self.assertEqual(query_words("몸통이 울렁거리던 이유가 뭐였지?"), ["몸통", "울렁"])
        self.assertEqual(query_words("무엇을 알려줘"), ["무엇", "알려줘"])

    def test_cause_intent(self):
        # WO-04 S2
        self.assertTrue(asks_cause("울렁거리던 이유가 뭐였지?"))
        self.assertTrue(asks_cause("왜 실패했지"))
        self.assertFalse(asks_cause("Spine 몸통 울렁임"))

    def test_korean_spellings_reach_english_groups(self):
        # WO-04 S3: spelling aliases, not question-specific rules.
        self.assertIn("tool:spine", expand("스파인에서 몸통")[1])
        self.assertIn("guide", expand("FootSoldier 스켈레톤 가이드")[1])
        self.assertIn("guide", expand("pose guide image")[1])

    def test_rare_latin_codes_are_identifiers(self):
        df = {"footsoldier": 5, "spine": 8000, "nb3": 259, "openpose": 77, "rowan": 5300, "5": 3}.get
        words = ["footsoldier", "spine", "nb3", "openpose", "rowan", "5", "스켈레톤"]
        self.assertEqual(identifiers(words, df, 17522), ["footsoldier", "nb3", "openpose"])
        # Tiny spaces keep a floor so their few documents still count as rare.
        self.assertEqual(identifiers(["godot"], {"godot": 5}.get, 22), ["godot"])
        self.assertEqual(identifiers(["godot"], {"godot": 0}.get, 22), [])

    def test_word_coverage_accepts_aliases_in_another_language(self):
        words = query_words("FootSoldier 스켈레톤 가이드")
        groups = expand("FootSoldier 스켈레톤 가이드")[1]
        english = {"footsoldier", "guide", "openpose", "lines"}
        self.assertEqual(word_coverage(words, english, groups), 1.0)
        self.assertAlmostEqual(word_coverage(words, {"footsoldier"}, groups), 1 / 3)

    def test_matched_words_split_query_words(self):
        # WO-09: the consumer sees which asked words a result contains (literally or by alias).
        words = query_words("Rokoko 모션캡처 수트 가이드")
        groups = expand("Rokoko 모션캡처 수트 가이드")[1]
        self.assertEqual(matched_words(words, {"guide", "수트"}, groups), ["수트", "가이드"])
        self.assertEqual(word_coverage(words, {"guide", "수트"}, groups), 0.5)

    def test_phrase_hits_count_adjacent_query_words_but_not_paths(self):
        self.assertEqual(phrase_hits(["상위", "5", "개"], "시각 평가 상위 5개"), 2)
        self.assertEqual(phrase_hits(["검", "방패", "장비", "분리"], "검·방패를 분리했다. 장비 분리는 BB"), 2)
        self.assertEqual(phrase_hits(["spine", "rowan"], "production/spine/rowan/kling45"), 0)
        self.assertEqual(phrase_hits(["a", "b"], "a b a b a b a b"), 1)

    def test_n1_versions_stay_one_word(self):
        # WO-12 N1: a version is one query word; documents also index its parts.
        self.assertEqual(words("Godot 4.7.2와 4.8"), ["godot", "4.7.2", "와", "4.8"])
        self.assertEqual(words("NB 3 모델"), ["nb3", "모델"])
        self.assertTrue({"4.8", "4", "8"} <= set(tokens("Godot 4.8")))

    def test_n2_question_wording_and_short_nouns(self):
        # WO-12 N2: question wording leaves; a two-syllable word with a particle that the
        # index never saw shortens to its one-syllable noun, matched as a word prefix.
        self.assertEqual(query_words("로완은 뼈가 몇 개야?"), ["로완", "뼈가"])
        self.assertEqual(query_words("몸통이 출렁거린 건 왜 그랬어?"), ["몸통", "출렁"])
        self.assertEqual(shorten("뼈가", lambda w: 0), "뼈")
        self.assertEqual(shorten("평가", lambda w: 12), "평가")
        self.assertEqual(shorten("로완", lambda w: 0), "로완")
        self.assertTrue(has({"뼈대", "22"}, shorten("뼈가", lambda w: 0)))
        self.assertFalse(has({"평균"}, "평가"))
        # Only a noun cut from "뼈가" widens; an asked one-syllable word ("네") stays exact.
        self.assertFalse(has({"네트워크"}, "네"))

    def test_n3_godot_spelling_needs_engine_context(self):
        # WO-12 N3: "고도" (altitude) becomes Godot only next to a version or engine word.
        self.assertIn("tool:godot", expand("에너지블라스트는 최신 고도 4.8로 개발해?")[1])
        self.assertIn("tool:godot", expand("고도 엔진 웹 빌드")[1])
        self.assertNotIn("tool:godot", expand("비행 고도 측정")[1])

    def test_n4_number_words_and_best_of(self):
        # WO-12 N4: number words become digits; "베스트" shares a group with "상위".
        self.assertEqual(query_words("스파인 애니메이션 베스트 다섯 개 알려줘"), ["스파인", "애니메이션", "베스트", "5"])
        self.assertIn("rank:top", expand("베스트 다섯")[1])
        self.assertIn("motion:wobble", expand("몸통 출렁")[1])

    def test_redact_tolerates_placeholder_ports(self):
        # WO-16: "localhost:PORT" in a record stopped vector sync and judged searches.
        from import_studio import redact

        self.assertEqual(redact("see http://localhost:PORT/mcp now"), "see <url> now")
        self.assertEqual(redact("http://127.0.0.1:8742/"), "<url:127.0.0.1:8742>")

    def test_p1_passage_finds_the_paragraph_that_holds_the_question(self):
        # WO-14: the window where the asked words gather, starting at a sentence boundary.
        from retrieval import passage

        filler = "렌더 조건과 폴더 구조를 정리했다. " * 160
        section = "## 시각 평가 상위 5개\n완성 렌더를 비교해 T1이 1위다. "
        fact = filler + section + filler
        start, end, coverage = passage(fact, ["시각", "평가", "상위", "5"], {})
        self.assertEqual(coverage, 1.0)
        self.assertLessEqual(start, fact.index("## 시각"))
        self.assertGreaterEqual(end, fact.index("T1이"))
        self.assertIn(fact[start - 1], " .\n")
        # Words spread over distant sections never share one window.
        spread = "시각 자료. " + filler + "평가 메모. " + filler + "상위 폴더 5곳."
        self.assertLess(passage(spread, ["시각", "평가", "상위", "5"], {})[2], 1.0)

    def test_p2_page_keeps_the_excerpt_and_shortens_the_preview(self):
        row = dict(id="x", subject="s", relation="r", target="t", source="src", fact="가" * 3000,
                   excerpt=dict(offset=2400, text="근거 문장"))
        out = page([row], 0, 12000)["result"][0]
        self.assertEqual(out["excerpt"], dict(offset=2400, text="근거 문장"))
        self.assertEqual(len(out["fact"]), 201)
        self.assertEqual(out["fact_chars"], 3000)

    def test_fusion(self):
        self.assertEqual(fuse(["a", "b"], ["c", "b"])[:3], ["b", "a", "c"])
        self.assertEqual(fuse([], ["d"]), ["d"])
