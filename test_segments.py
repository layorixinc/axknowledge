"""WO-03 pure tests (no DB): lossless chunking, segment parsing, legacy ordering, read/page budgets."""

import json
import re
import unittest
from pathlib import Path

from import_studio import CHUNK_BODY, chunk
from paging import page, read_part, size
from segments import order_parts, parse

FIX = Path(__file__).with_name("fixtures") / "wo03"


def cuts(parts):
    out, pos = [], 0
    for p in parts[:-1]:
        pos += len(p)
        out.append(pos)
    return out


def collapse(text):
    return re.sub(r"\s+", " ", text).strip()


class Chunking(unittest.TestCase):
    def setUp(self):
        self.text = (FIX / "long-report.md").read_text().strip()
        self.parts = chunk(self.text)
        self.cuts = cuts(self.parts)

    def test_lossless_and_bounded(self):
        self.assertEqual("".join(self.parts), self.text)
        self.assertGreaterEqual(len(self.parts), 5)
        self.assertTrue(all(1 <= len(p) <= CHUNK_BODY for p in self.parts))

    def test_prefers_headings_and_never_splits_the_code_block(self):
        start = self.text.index("```python")
        end = self.text.index("```", start + 3) + 3
        self.assertFalse([c for c in self.cuts if start < c < end])
        self.assertTrue(any(self.text.startswith("## ", c) for c in self.cuts))
        self.assertFalse([c for c in self.cuts if self.text.startswith("# 이 줄은", c)])

    def test_long_paragraph_splits_at_sentence_end(self):
        start = self.text.index("## 긴 문단")
        end = self.text.index("## 공백 없는 줄")
        inside = [c for c in self.cuts if start + 20 < c < end - 2]
        self.assertTrue(inside)
        for c in inside:
            self.assertEqual(self.text[c - 2 : c], ". ", self.text[c - 20 : c + 5])

    def test_unbroken_line_is_hard_cut_at_the_limit(self):
        run = [i for i, c in enumerate(self.cuts) if self.text[c - 1] == "가" and self.text[c] == "가"]
        self.assertEqual(len(run), 1)
        self.assertEqual(len(self.parts[run[0]]), CHUNK_BODY)

    def test_short_text_is_one_unchanged_part(self):
        self.assertEqual(chunk("첫 문단\n\n둘째 문단"), ["첫 문단\n\n둘째 문단"])


class Parsing(unittest.TestCase):
    def test_imported_chunk(self):
        src = "gamestudio:production/a.md chunk=2/5 sha256=abcdef0123456789 bytes=10 extractor=import_studio/2"
        self.assertEqual(parse(src), dict(document="production/a.md", version="abcdef0123456789", index=2, total=5))

    def test_remapped_legacy_part(self):
        self.assertEqual(
            parse("production/spine/a.md:217 part=1/2"),
            dict(document="production/spine/a.md:217", version="", index=1, total=2),
        )

    def test_other_sources_are_not_segments(self):
        for src in ["production/spine/a.md:217", "test", "spec:1", "gamestudio:x chunk=0/1 sha256=ab"]:
            self.assertIsNone(parse(src), src)


class LegacyOrder(unittest.TestCase):
    def setUp(self):
        self.source = (FIX / "legacy-report.md").read_text()
        records = json.loads((FIX / "legacy-records.json").read_text())
        self.parts = [dict(r, id=i) for i, r in zip("ba", records)]  # stored tail first

    def test_restores_original_order(self):
        result = order_parts(self.parts, self.source, 13)
        self.assertEqual(result, dict(order=["a", "b"], reason=None))
        title = "R — 형태 보존 합성 절"
        bodies = [p["fact"].removeprefix(title).lstrip() for p in sorted(self.parts, key=lambda p: p["id"])]
        section = self.source.split("\n# S")[0].split(f"# {title}")[1]
        joined = collapse("".join(bodies)).removesuffix(" ---").removesuffix("---")
        self.assertEqual(collapse(joined), collapse(section.replace("\n---", "")))

    def test_unmatched_part_is_reported_and_group_skipped(self):
        broken = [self.parts[0], dict(self.parts[1], fact="R — 형태 보존 합성 절 원문에 없는 문장으로 시작하는 조각입니다 그리고 더")]
        result = order_parts(broken, self.source, 13)
        self.assertIsNone(result["order"])
        self.assertIn("not found", result["reason"])

    def test_wrong_line_is_reported(self):
        self.assertIsNone(order_parts(self.parts, self.source, 2)["order"])


class Budgets(unittest.TestCase):
    def test_6000_korean_chars_read_in_two_parts(self):
        row = dict(id="x", revision=1, subject="s", relation="r", target="t", source="src", fact="가나다라" * 1500)
        first = read_part(row, 0, 3000)
        second = read_part(row, first["next_offset"], 3000)
        self.assertEqual(first["fact"] + second["fact"], row["fact"])
        self.assertIsNone(second["next_offset"])

    def test_search_page_respects_byte_budget(self):
        rows = [dict(id=str(i), revision=1, subject="한글 제목", relation="r", target="t", source="s",
                     fact="한글 본문" * 1200) for i in range(8)]
        out = page(rows, 0, 12000)
        self.assertLessEqual(size(out), 12000)
        self.assertTrue(out["result"] and all(r.get("shortened") == ["fact"] for r in out["result"]))


if __name__ == "__main__":
    unittest.main()
