"""WO-05: grouping duplicate search results. Pure tests plus a disposable FalkorDB search test:
.venv/bin/python -m unittest test_dedupe"""

import unittest
from contextlib import ExitStack

import backup
from dedupe import group, same_content
from paging import page

SHA = "ab" * 8
SECTION = (
    "BB 결과는 팔라딘 50개 파츠와 독립 장비 gear/shield를 쓴다. 방패를 벗기면 팔 아래 그림이 드러난다. "
    "검과 방패는 각각 따로 교체할 수 있었고 최종 렌더는 원화와 픽셀 단위로 일치했다. "
    "착지와 피격 동작에서도 장비 위치가 손잡이를 따라갔다. 결론: 성공."
)
OTHER = "BC 결과는 같은 공격의 캐릭터 스킨을 교체한다. 기존 뼈대를 유지하고 그림만 바꿨다. " * 3


def doc(cid, fact, source, space="gamestudio", relation="documents"):
    return dict(space=space, id=cid, revision=1, subject="s", relation=relation, target="t", source=source, fact=fact)


def chunk(cid, fact, path="docs/report.md", i=1, n=1, sha=SHA, **kw):
    header = f"{path} (markdown document)\nPart {i}/{n} · docs\n\n"
    return doc(cid, header + fact, f"gamestudio:{path} chunk={i}/{n} sha256={sha} bytes=9", **kw)


def legacy(cid, fact, path="docs/report.md", line=40, **kw):
    return doc(cid, fact, f"{path}:{line}", relation=kw.pop("relation", "DocumentedIn"), **kw)


class SameContent(unittest.TestCase):
    def test_section_and_chunk_of_one_file(self):
        # D1: the legacy form keeps the full link, the chunk stores the redacted form.
        sec = legacy("sec", "[BB 결과](https://drive.google.com/drive/folders/abc) " + SECTION)
        whole = chunk("chk", "# BB\n\n[BB 결과](<url:drive.google.com>) " + SECTION + "\n\n# BC\n\n" + OTHER)
        self.assertTrue(same_content(sec, whole))
        self.assertTrue(same_content(whole, sec))

    def test_different_wording_versions_spaces_parts_and_short_text_stay_apart(self):
        # D2
        sec = legacy("sec", SECTION)
        flipped = chunk("chk", SECTION.replace("성공", "실패") + OTHER)
        self.assertFalse(same_content(sec, flipped))
        newer = chunk("new", SECTION + OTHER, path="docs/PLAN.md")
        older = chunk("old", SECTION, path="docs/BB.zip!PLAN.md")
        self.assertFalse(same_content(newer, older))
        self.assertFalse(same_content(legacy("a", SECTION), chunk("b", SECTION, space="personal")))
        first, second = chunk("p1", SECTION, i=1, n=2), chunk("p2", SECTION, i=2, n=2)
        self.assertFalse(same_content(first, second))
        self.assertFalse(same_content(legacy("s", "짧은 본문"), chunk("c", "짧은 본문")))

    def test_identical_copy_in_an_archive(self):
        # D3
        self.assertTrue(
            same_content(chunk("live", SECTION, path="docs/PLAN.md"), chunk("zip", SECTION, path="docs/BB.zip!PLAN.md"))
        )
        # Different files only match on the whole text, not on containment.
        self.assertFalse(
            same_content(chunk("live", SECTION + OTHER, path="docs/PLAN.md"), legacy("s", SECTION, path="docs/other.md"))
        )


class Group(unittest.TestCase):
    def test_fills_limit_with_distinct_evidence(self):
        # D4
        docs = [
            legacy("sec", SECTION),
            chunk("other", OTHER, path="docs/other.md"),
            chunk("chk", SECTION + OTHER),
            chunk("zip", OTHER, path="docs/a.zip!other.md"),
            chunk("third", "세 번째 근거는 별도 실험의 결과를 기록한다. " * 4, path="docs/third.md"),
        ]
        out = group(docs, 3)
        self.assertEqual([d["id"] for d in out], ["sec", "other", "third"])
        self.assertEqual([a["id"] for a in out[0]["alternates"]], ["chk"])
        self.assertEqual(out[0]["alternates"][0], dict(id="chk", revision=1, relation="documents", source=docs[2]["source"]))
        self.assertEqual([a["id"] for a in out[1]["alternates"]], ["zip"])
        self.assertNotIn("alternates", out[2])
        # Inputs are not mutated; regrouping merges alternates the result already had.
        self.assertNotIn("alternates", docs[0])
        again = group([chunk("zip2", OTHER, path="docs/b.zip!other.md"), *out], 3)
        self.assertEqual([a["id"] for a in again[0]["alternates"]], ["other", "zip"])

    def test_two_sections_of_one_chunk_stay_apart(self):
        # Containment is not transitive: BB ⊂ chunk ⊃ BC must not merge BB and BC.
        bb = legacy("bb", SECTION, line=10)
        bc = legacy("bc", OTHER, line=20)
        whole = chunk("chk", "# BB\n\n" + SECTION + "\n\n# BC\n\n" + OTHER)
        out = group([bb, whole, bc], 5)
        self.assertEqual([d["id"] for d in out], ["bb", "bc"])
        self.assertEqual([a["id"] for a in out[0]["alternates"]], ["chk"])
        self.assertNotIn("alternates", out[1])

    def test_pages_cover_every_group_once(self):
        docs = [chunk(f"d{i}", f"{i}번 실험 결과 본문. " * 14, path=f"docs/{i}.md") for i in range(12)]
        docs += [chunk(f"z{i}", f"{i}번 실험 결과 본문. " * 14, path=f"docs/{i}.zip!x.md") for i in range(12)]
        grouped = group(docs, 50)
        seen, offset = [], 0
        while offset is not None:
            p = page(grouped, offset, 4096)
            seen += [r["id"] for r in p["result"]]
            offset = p["next_offset"]
        self.assertEqual(seen, [f"d{i}" for i in range(12)])


class Search(unittest.TestCase):
    """D5 on a disposable FalkorDB."""

    @classmethod
    def setUpClass(cls):
        cls.stack = ExitStack()
        _, port = cls.stack.enter_context(backup.ephemeral())
        cls.store = backup.knowledge(port)
        cls.store.create("gamestudio")
        rows = [
            dict(subject="Spine: BB - 독립 장비", relation="DocumentedIn", target="docs/report.md",
                 fact=SECTION, source="docs/report.md:40"),
            dict(subject="gamestudio:docs", relation="documents", target="docs/report.md#1/1",
                 fact="docs/report.md (markdown document)\nPart 1/1 · docs\n\n# BB\n\n" + SECTION,
                 source=f"gamestudio:docs/report.md chunk=1/1 sha256={SHA} bytes=9"),
            dict(subject="gamestudio:docs", relation="documents", target="docs/BB.zip!report.md#1/1",
                 fact="docs/BB.zip!report.md (markdown document)\nPart 1/1 · docs\n\n# BB\n\n" + SECTION,
                 source=f"gamestudio:docs/BB.zip!report.md chunk=1/1 sha256={SHA} bytes=9"),
            dict(subject="Spine: BD - 독립 장비 실패", relation="DocumentedIn", target="docs/bd.md",
                 fact=SECTION.replace("성공", "실패").replace("BB", "BD"), source="docs/bd.md:3"),
            dict(subject="Spine: BC - 스킨 교체", relation="DocumentedIn", target="docs/bc.md",
                 fact="팔라딘 방패 장비를 유지한 채 스킨만 교체했다. " * 3, source="docs/bc.md:1"),
        ]
        cls.ids = [cls.store.write("gamestudio", r)["id"] for r in rows]

    @classmethod
    def tearDownClass(cls):
        cls.stack.close()

    def test_duplicates_collapse_and_opposite_conclusion_stays(self):
        found = self.store.search(["gamestudio"], "팔라딘 독립 장비 방패", 5)
        ids = [d["id"] for d in found]
        self.assertEqual(len(ids), len(set(ids)))
        sec, chk, zip_, bd, bc = self.ids
        self.assertEqual(sum(cid in ids for cid in (sec, chk, zip_)), 1)
        self.assertIn(bd, ids)
        self.assertIn(bc, ids)
        rep = next(d for d in found if d["id"] in (sec, chk, zip_))
        self.assertEqual({a["id"] for a in rep["alternates"]} | {rep["id"]}, {sec, chk, zip_})

    def test_relation_filter_applies_before_grouping(self):
        found = self.store.search(["gamestudio"], "팔라딘 독립 장비 방패", 5, relation="documents")
        self.assertTrue(all(d["relation"] == "documents" for d in found))
        self.assertTrue(all(a["relation"] == "documents" for d in found for a in d.get("alternates", [])))


if __name__ == "__main__":
    unittest.main()
