import json
import unittest
from paging import page, read_part
from hybrid import fuse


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

    def test_fusion(self):
        self.assertEqual(fuse(["a", "b"], ["c", "b"])[:3], ["b", "a", "c"])
        self.assertEqual(fuse([], ["d"]), ["d"])
