"""WO-03 against a disposable FalkorDB: .venv/bin/python -m unittest test_segments_db"""

import json
import unittest
from contextlib import ExitStack
from pathlib import Path

import backup
import remap_legacy

FIX = Path(__file__).with_name("fixtures") / "wo03"
SHA = "ab" * 8


def piece(i, n=3, sha=SHA, doc="docs/r.md"):
    return dict(
        subject="gamestudio:docs",
        relation="documents",
        target=f"{doc}#{i}/{n}",
        fact=f"조각 {i} 본문",
        source=f"gamestudio:{doc} chunk={i}/{n} sha256={sha} bytes=9 extractor=import_studio/2",
    )


class Segments(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stack = ExitStack()
        _, port = cls.stack.enter_context(backup.ephemeral())
        cls.store = backup.knowledge(port)
        for space in ("gamestudio", "personal"):
            cls.store.create(space)

    @classmethod
    def tearDownClass(cls):
        cls.stack.close()

    def write(self, record, space="gamestudio"):
        return self.store.write(space, record)["id"]

    def segment(self, cid, space="gamestudio"):
        return self.store.segment(space, self.store.read(space, cid))

    def test_order_is_restored_from_shuffled_writes(self):
        ids = {i: self.write(piece(i)) for i in (2, 3, 1)}
        first, middle, last = (self.segment(ids[i]) for i in (1, 2, 3))
        self.assertEqual(
            first,
            dict(document="docs/r.md", version=SHA, index=1, total=3, previous=None, next=ids[2]),
        )
        self.assertEqual((middle["previous"], middle["next"]), (ids[1], ids[3]))
        self.assertEqual((last["previous"], last["next"]), (ids[2], None))

    def test_other_versions_and_spaces_are_not_joined(self):
        a = self.write(piece(1, 2, doc="docs/v.md"))
        self.write(piece(2, 2, sha="cd" * 8, doc="docs/v.md"))
        self.write(piece(2, 2, doc="docs/v.md"), space="personal")
        self.assertIsNone(self.segment(a)["next"])

    def test_deleted_neighbour_breaks_the_chain_until_restored(self):
        ids = [self.write(piece(i, doc="docs/d.md")) for i in (1, 2, 3)]
        self.store.change("gamestudio", ids[1], 1, delete=True)
        self.assertIsNone(self.segment(ids[0])["next"])
        self.assertIsNone(self.segment(ids[2])["previous"])
        self.store.change("gamestudio", ids[1], 2, version=1)
        self.assertEqual(self.segment(ids[0])["next"], ids[1])

    def test_plain_record_has_no_segment(self):
        cid = self.write(dict(subject="s", relation="r", target="t", fact="f", source="spec:1"))
        self.assertIsNone(self.segment(cid))

    def test_legacy_remap_plan_commit_and_rerun(self):
        records = json.loads((FIX / "legacy-records.json").read_text())
        ids = [self.write(r) for r in records]  # tail first, as stored by the legacy import
        groups = remap_legacy.candidates(self.store, "gamestudio")
        self.assertEqual([sorted(p["id"] for p in g["parts"]) for g in groups], [sorted(ids)])
        plan = remap_legacy.plan(groups, FIX)
        self.assertEqual([p["order"] for p in plan], [[ids[1], ids[0]]])

        def update(cid, revision, source):
            self.store.change("gamestudio", cid, revision, {"source": source})

        self.assertEqual(remap_legacy.apply(plan, update), 2)
        head = self.segment(ids[1])
        self.assertEqual((head["index"], head["total"], head["next"]), (1, 2, ids[0]))
        self.assertEqual(self.segment(ids[0])["previous"], ids[1])
        self.assertEqual(
            [h["operation"] for h in self.store.history("gamestudio", ids[0])], ["update", "write"]
        )
        self.assertEqual(remap_legacy.candidates(self.store, "gamestudio"), [])


if __name__ == "__main__":
    unittest.main()
