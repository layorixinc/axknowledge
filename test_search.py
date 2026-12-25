import json
import unittest
from paging import page, read_part
from hybrid import fuse
from retrieval import asks_cause, expand, identifiers, matched_words, phrase_hits, query_words, word_coverage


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
        self.assertEqual(query_words("시각적으로 가장 잘 나온 상위 5개"), ["시각", "가장", "잘", "나온", "상위", "5", "개"])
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

    def test_fusion(self):
        self.assertEqual(fuse(["a", "b"], ["c", "b"])[:3], ["b", "a", "c"])
        self.assertEqual(fuse([], ["d"]), ["d"])
