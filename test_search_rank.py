"""WO-04 ranking on a synthetic corpus in a disposable FalkorDB: .venv/bin/python -m unittest test_search_rank"""

import unittest
from contextlib import ExitStack

import backup

SPACE = "gamestudio"
DOCS = [
    # The cause is described without the user's word for the symptom.
    ("cause", "Spine: R — 몸통 형태 보존", "R 절은 몸통 형태를 고정한다. 앞선 두 실험의 외곽 오차 최소화 과정에서 옷깃과 벨트가 찌그러졌다. 형태와 연결을 함께 검증한다."),
    ("symptom", "Spine: 제작 기준", "몸통 울렁임을 먼저 막는다. 울렁임이 적은 안을 기준으로 삼는다. 울렁임은 사용자가 지적했다."),
    ("noise1", "Spine: 몸통 교체 실험", "몸통 파츠를 교체해 비교했다. 몸통 비율과 몸통 위치를 기록한다."),
    ("noise2", "Hero: 몸통 리그", "몸통과 골반을 연결한 리그 구성. 몸통 회전 범위를 측정했다."),
    ("guide", "ID-03 pose target", "The observed pose of the soldier template is drawn as a COCO-18 skeleton guide. Remove all guide lines in the output."),
    ("other", "ID-05 palette", "The palette reference keeps colours of the soldier template and the armour trim."),
    # A rare code in an otherwise English record vs Korean records full of the common words.
    ("code", "ID-07 Results", "QX7 template pose was used as the guide image; the output keeps the hero palette."),
    ("common1", "가이드 정리", "스켈레톤 가이드 작성 규칙과 스켈레톤 가이드 예시. 가이드 선 두께를 맞춘다."),
    ("common2", "스켈레톤 가이드 비교", "스켈레톤 가이드와 색상 가이드를 비교했다. 가이드 위치를 기록한다."),
    # Adjacent words: the ranking record says "상위 5개", the other only scatters the words.
    ("ranked", "보고서 첫 장", "완성 렌더를 시각 평가 상위 5개로 정리했다. 1위는 점프 완급이 뚜렷하다."),
    ("scattered", "보고서 부록", "상위 폴더 5곳에서 개별 렌더를 모았다. 시각 자료와 평가 메모를 붙였다. 개수는 다르다."),
]


class Ranking(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stack = ExitStack()
        _, port = cls.stack.enter_context(backup.ephemeral())
        cls.store = backup.knowledge(port)
        cls.store.create(SPACE)
        cls.ids = {}
        for key, subject, fact in DOCS:
            row = dict(subject=subject, relation="DocumentedIn", target="Spine", fact=fact, source=f"synthetic:{key}")
            cls.ids[key] = cls.store.write(SPACE, row)["id"]

    @classmethod
    def tearDownClass(cls):
        cls.stack.close()

    def rank(self, query, key):
        ids = [d["id"] for d in self.store.search([SPACE], query, 5)]
        return ids.index(self.ids[key]) + 1 if self.ids[key] in ids else None

    def test_cause_question_prefers_the_record_that_explains_the_cause(self):
        # WO-04 S4
        self.assertEqual(self.rank("스파인에서 몸통이 울렁거리던 이유가 뭐였지?", "cause"), 1)

    def test_symptom_query_still_finds_the_symptom_record_first(self):
        self.assertEqual(self.rank("Spine 몸통 울렁임", "symptom"), 1)

    def test_korean_spelling_finds_english_guide(self):
        # WO-04 S5
        self.assertEqual(self.rank("soldier 스켈레톤 가이드", "guide"), 1)

    def test_results_carry_score_and_matched_words(self):
        # WO-09: scores are visible, non-increasing, and say which query words matched.
        found = self.store.search([SPACE], "QX7 스켈레톤 가이드", 5)
        scores = [d["score"] for d in found]
        self.assertEqual(scores, sorted(scores, reverse=True))
        top = found[0]
        self.assertEqual(top["id"], self.ids["code"])
        self.assertEqual(top["matched"], ["qx7", "스켈레톤", "가이드"])
        self.assertEqual(top["unmatched"], [])
        other = next(d for d in found if d["id"] == self.ids["common1"])
        self.assertEqual(other["unmatched"], ["qx7"])

    def test_rare_code_is_preserved(self):
        # WO-04 S6: experiment codes and names outrank common wording that lacks them.
        self.assertEqual(self.rank("QX7 스켈레톤 가이드", "code"), 1)

    def test_adjacent_words_beat_scattered_words(self):
        # WO-04 S7
        self.assertEqual(self.rank("시각적으로 가장 잘 나온 상위 5개", "ranked"), 1)


if __name__ == "__main__":
    unittest.main()
