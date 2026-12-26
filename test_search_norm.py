"""WO-12 query normalization on a synthetic corpus in a disposable FalkorDB:
.venv/bin/python -m unittest test_search_norm"""

import unittest
from contextlib import ExitStack

import backup

SPACE = "gamestudio"
SHA = "ab" * 8


def chunk(i, n=3):
    return f"gamestudio:docs/r.md chunk={i}/{n} sha256={SHA}"


FILLER = "렌더 조건과 폴더 구조를 정리했다. " * 150
DOCS = [
    # P3 (WO-14): the answer is a section deep inside a long report.
    ("report", "Spine 실험 보고서", FILLER + "## 시각 평가 상위 5개\n완성 렌더를 비교해 T1이 1위다. " + FILLER,
     "synthetic:report"),
    ("partial", "렌더 모음", "상위 폴더 5곳에서 렌더를 모았다. 평가 메모를 붙였다.", "synthetic:partial"),
    # S1: the old tokenizer split "4.8" into 4 and 8, which this record also contains.
    ("v48", "엔진 결정: 웹 내보내기", "Godot 4.8 웹 내보내기를 검증했다.", "synthetic:v48"),
    ("v472", "엔진 결정: 데스크톱", "Godot 4.7.2로 4개 플랫폼에서 8회 빌드했다. 4 IK와 8방향.", "synthetic:v472"),
    # S2: question wording ("몇", "개야") and an unseen "뼈가" used to favour this noise.
    ("bones", "Rowan 리그", "로완 리그는 뼈대 22개와 4 IK로 구성한다.", "synthetic:bones"),
    ("noise", "로완 장비 기록", "로완 무기를 몇 가지 교체했다. 로완 장비 개수와 몇 가지 메모.", "synthetic:noise"),
    # S3: one document in three chunks; the cause chunk never repeats the symptom words.
    ("intro", "보고서 개요", "실험 순서와 렌더 조건을 정리한다.", chunk(1)),
    ("symptom", "보고서 관찰", "몸통 출렁임이 크게 보였다. 몸통 출렁임 수치를 비교했다.", chunk(2)),
    ("cause", "보고서 분석", "앞선 실험의 외곽 오차 최소화 과정에서 옷깃이 찌그러졌기 때문이다.", chunk(3)),
    ("noise2", "몸통 교체 실험", "몸통 파츠를 교체했다. 몸통 비율과 몸통 위치를 기록한다.", "synthetic:noise2"),
    ("noise3", "몸통 리그", "몸통 회전 범위를 측정했다.", "synthetic:noise3"),
    # S4: "평가" is a word the index knows, so it must not widen to "평*".
    ("eval", "평가 기준", "렌더 평가 기준을 정리했다.", "synthetic:eval"),
    ("mean", "평균 속도", "평균 속도를 측정했다.", "synthetic:mean"),
    # V5 (WO-19): a rare name, and a guide that lacks it.
    ("fs", "FootSoldier 자세", "FootSoldier 자세를 COCO-18 순서로 표시했다.", "synthetic:fs"),
    ("nofs", "스켈레톤 가이드", "스켈레톤 가이드 작성 규칙을 정리했다.", "synthetic:nofs"),
]


class Normalization(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stack = ExitStack()
        _, port = cls.stack.enter_context(backup.ephemeral())
        cls.store = backup.knowledge(port)
        cls.store.create(SPACE)
        cls.ids = {}
        for key, subject, fact, source in DOCS:
            row = dict(subject=subject, relation="DocumentedIn", target="docs", fact=fact, source=source)
            cls.ids[key] = cls.store.write(SPACE, row)["id"]

    @classmethod
    def tearDownClass(cls):
        cls.stack.close()

    def search(self, query, limit=5):
        return self.store.search([SPACE], query, limit)

    def rank(self, query, key):
        ids = [d["id"] for d in self.search(query)]
        return ids.index(self.ids[key]) + 1 if self.ids[key] in ids else None

    def test_s1_version_number_is_one_unit(self):
        self.assertEqual(self.rank("고도 4.8 웹", "v48"), 1)
        top = self.search("고도 4.8 웹")[0]
        self.assertIn("4.8", top["matched"])

    def test_s2_short_noun_and_question_wording(self):
        self.assertEqual(self.rank("로완은 뼈가 몇 개야?", "bones"), 1)
        found = next(d for d in self.search("로완은 뼈가 몇 개야?") if d["id"] == self.ids["bones"])
        self.assertEqual(found["matched"], ["로완", "뼈"])

    def test_s3_cause_question_reaches_the_cause_chunk(self):
        self.assertLessEqual(self.rank("몸통이 출렁거린 건 왜 그랬어?", "cause") or 99, 3)

    def test_p3_long_report_section_is_excerpted(self):
        found = self.search("시각 평가 상위 5")
        report = next(d for d in found if d["id"] == self.ids["report"])
        excerpt = report["excerpt"]
        self.assertIn("시각 평가 상위 5개", excerpt["text"])
        fact = next(d for _, s, d, _ in DOCS if s == "Spine 실험 보고서")
        self.assertEqual(fact[excerpt["offset"]:excerpt["offset"] + len(excerpt["text"])], excerpt["text"])
        # A record whose words sit in its visible start needs no excerpt.
        self.assertNotIn("excerpt", next(d for d in found if d["id"] == self.ids["partial"]))

    def test_v5_annotate_rows_found_outside_local_search(self):
        # WO-19: rows read by id (vector-only hits) get the same evidence fields as local results,
        # and the rows lacking an asked rare name are reported.
        docs = [self.store.read(SPACE, self.ids[k]) for k in ("fs", "nofs", "report")]
        lacking = self.store.annotate("FootSoldier 스켈레톤 가이드", docs)
        self.assertEqual(lacking, {(SPACE, self.ids["nofs"]), (SPACE, self.ids["report"])})
        self.assertIn("footsoldier", docs[0]["matched"])
        self.assertEqual(docs[1]["unmatched"], ["footsoldier"])
        report = self.store.read(SPACE, self.ids["report"])
        self.assertEqual(self.store.annotate("시각 평가 상위 5", [report]), set())
        excerpt = report["excerpt"]
        self.assertIn("시각 평가 상위 5개", excerpt["text"])
        self.assertEqual(report["fact"][excerpt["offset"]:excerpt["offset"] + len(excerpt["text"])],
                         excerpt["text"])
        # Fields already computed by the local search stay as they are.
        kept = dict(self.store.read(SPACE, self.ids["fs"]), matched=["x"], unmatched=[])
        self.store.annotate("FootSoldier", [kept])
        self.assertEqual(kept["matched"], ["x"])

    def test_s4_known_word_keeps_its_spelling(self):
        found = self.search("평가 기준")
        self.assertEqual(found[0]["id"], self.ids["eval"])
        self.assertNotIn(self.ids["mean"], [d["id"] for d in found])


if __name__ == "__main__":
    unittest.main()
