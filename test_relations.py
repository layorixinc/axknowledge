"""WO-07 pure tests (no DB): section codes, mentions, relation cues and candidate building."""

import unittest

from relations import basis, kind, label, mentions, sentences, suggest
from segments import source_file

# Synthetic report (not production text). Each row: key, subject, fact, source.
REPORT = [
    ("A", "Spine: A - 초기 기준", "첫 기준 자세를 기록한다.", "docs/report.md:5"),
    ("N", "Spine: N - 기존 리그 동작", "기준 리그로 점프와 착지를 만든다. 평균 IoU 78.5%.", "docs/report.md:10"),
    ("O", "Spine: O - 렌더 기반 추정", "N의 시간 대응과 카메라를 유지한다. 외곽 오차를 최소화해 실루엣을 맞춘다.", "docs/report.md:20"),
    ("P", "Spine: P - 연속 보간", "O의 키를 평활화한다. 재생 규칙은 N과 같다.", "docs/report.md:30"),
    (
        "Q",
        "Spine: Q - 몸통 형태 보존",
        "[P 원인 대조](https://example.invalid/p) · [Q 결과](https://example.invalid/q). 전신과 몸통 확대는 모두 N·P·Q 순이다.\n"
        "O·P의 외곽 오차 최소화 과정에서 옷깃과 벨트가 찌그러졌다. N의 재생 규칙을 유지한다. "
        "사용자는 P보다 Q의 형태를 선호했다. 평균 IoU는 P 90.2%→Q 86.6%. A-BF 보고서와 IK 설정은 그대로다.",
        "docs/report.md:40",
    ),
    ("R", "Spine: R - 선택적 교체", "자세 일부를 교체하고 결과를 기록한다. 다음 절에서 다시 본다.", "docs/report.md:50"),
    ("other-N", "Other: N - 다른 문서", "다른 보고서의 N 절.", "docs/other.md:5"),
]


def record(key, revision=1):
    _, subject, fact, source = next(r for r in REPORT if r[0] == key)
    return dict(id=key, revision=revision, subject=subject, fact=fact, source=source)


def siblings_of(key):
    me = record(key)
    return [
        record(k)
        for k, *_ in REPORT
        if k != key and source_file(record(k)["source"]) == source_file(me["source"])
    ]


def pairs(found):
    return [(c["target"]["id"], c["relation"], len(c["evidence"])) for c in found]


class Labels(unittest.TestCase):
    def test_section_codes(self):
        # T1
        self.assertEqual(label("Spine: Q - 몸통 형태 보존"), "Q")
        self.assertEqual(label("Spine: I-02 판정 — 83→84 타격 전환"), "I-02")
        self.assertEqual(label("Spine: K0 — 50시점 교체 기준본"), "K0")
        self.assertEqual(label("BA — 팔라딘 원화"), "BA")
        self.assertIsNone(label("Spine: Spine 실험 보고서 · A–BF"))
        self.assertIsNone(label("Render Mode"))
        self.assertIsNone(label("Spine: Q"))

    def test_source_files(self):
        self.assertEqual(source_file("docs/report.md:40"), "docs/report.md")
        self.assertEqual(source_file("docs/report.md:40 part=2/3"), "docs/report.md")
        self.assertEqual(
            source_file("gamestudio:docs/long.md chunk=2/4 sha256=" + "ab" * 8 + " bytes=1"), "docs/long.md"
        )
        self.assertIsNone(source_file("spec:1"))
        self.assertIsNone(source_file("test"))


class Mentions(unittest.TestCase):
    def test_boundaries(self):
        # T2
        self.assertTrue(mentions("N의 재생 규칙을 유지한다.", "N"))
        self.assertTrue(mentions("모두 N·P·Q 순이다.", "P"))
        self.assertTrue(mentions("I-02와 비교", "I-02"))
        self.assertFalse(mentions("A-BF 보고서", "A"))
        self.assertFalse(mentions("A-BF 보고서", "BF"))
        self.assertFalse(mentions("I-021 판정", "I-02"))
        self.assertFalse(mentions("NB3 결과", "N"))

    def test_sentences_split_on_ends_lines_and_middots(self):
        self.assertEqual(sentences("가. 나\n다 · 라? 마"), ["가.", "나", "다", "라?", "마"])
        self.assertEqual(sentences("- 첫 항목.\n* 둘째\n-\nA-BF 유지"), ["첫 항목.", "둘째", "-", "A-BF 유지"])

    def test_kind_and_basis(self):
        self.assertEqual(kind("O·P의 최소화 과정에서 벨트가 찌그러졌다."), "Explains")
        self.assertEqual(kind("모두 N·P·Q 순이다."), "ComparedWith")
        self.assertEqual(kind("사용자는 P보다 Q를 선호했다."), "ComparedWith")
        self.assertEqual(kind("N의 재생 규칙을 유지한다."), "BuildsOn")
        self.assertEqual(kind("N 절 참고."), "References")
        self.assertEqual(basis("사용자는 P보다 Q를 선호했다."), "judgment")
        self.assertEqual(basis("평균 IoU는 P 90.2%→Q 86.6%."), "measurement")
        self.assertEqual(basis("N의 재생 규칙을 유지한다."), "text")


class Suggest(unittest.TestCase):
    def test_q_cause_and_comparison(self):
        # T3: direction is always "record that states the evidence -> mentioned section".
        found = suggest(record("Q"), siblings_of("Q"), set(), 10)
        self.assertEqual(
            pairs(found),
            [
                ("P", "ComparedWith", 3),
                ("P", "Explains", 2),
                ("O", "Explains", 1),
                ("N", "ComparedWith", 1),
                ("N", "BuildsOn", 1),
            ],
        )
        compared = found[0]
        self.assertEqual(
            [e["basis"] for e in compared["evidence"]], ["text", "judgment", "measurement"]
        )
        self.assertEqual(compared["target"], dict(id="P", revision=1, subject="Spine: P - 연속 보간", source="docs/report.md:30"))
        self.assertIn("찌그러졌다", found[2]["evidence"][0]["sentence"])

    def test_no_mention_no_candidate(self):
        # T4: section order alone never proposes a relation.
        self.assertEqual(suggest(record("R"), siblings_of("R"), set(), 10), [])
        self.assertEqual(suggest(record("A"), siblings_of("A"), set(), 10), [])

    def test_linked_pairs_and_limit(self):
        found = suggest(record("Q"), siblings_of("Q"), {("ComparedWith", "P"), ("Explains", "O")}, 2)
        self.assertEqual(pairs(found), [("P", "Explains", 2), ("N", "ComparedWith", 1)])

    def test_unlabelled_record_has_no_candidates(self):
        me = dict(record("Q"), subject="Spine 보고서 요약")
        self.assertEqual(suggest(me, siblings_of("Q"), set(), 10), [])

    def test_parts_pick_first_part_and_skip_own_parts(self):
        parts = [
            dict(record("N"), id="N2", source="docs/report.md:10 part=2/2"),
            dict(record("N"), id="N1", source="docs/report.md:10 part=1/2"),
            dict(record("Q"), id="Q2", source="docs/report.md:40 part=2/2"),
        ]
        me = dict(record("Q"), fact="N의 재생 규칙을 유지한다. Q 절의 두 번째 조각.")
        self.assertEqual(pairs(suggest(me, parts, set(), 10)), [("N1", "BuildsOn", 1)])

    def test_evidence_is_capped(self):
        me = dict(record("Q"), fact=" ".join(f"N과 비교 {i}회." for i in range(6)) + " N" * 400 + " 비교.")
        found = suggest(me, siblings_of("Q"), set(), 10)
        self.assertEqual(len(found[0]["evidence"]), 3)
        self.assertTrue(all(len(e["sentence"]) <= 300 for e in found[0]["evidence"]))


if __name__ == "__main__":
    unittest.main()
