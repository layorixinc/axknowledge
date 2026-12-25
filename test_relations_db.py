"""WO-07 against a disposable FalkorDB: .venv/bin/python -m unittest test_relations_db"""

import unittest
from contextlib import ExitStack

import backup
from test_relations import REPORT

SPACE = "gamestudio"


class Relations(unittest.TestCase):
    def setUp(self):
        # Fresh database per test: links and audit events must not leak between scenarios.
        self.stack = ExitStack()
        _, port = self.stack.enter_context(backup.ephemeral())
        self.store = backup.knowledge(port)
        self.store.create(SPACE)
        self.ids = {}
        for key, subject, fact, source in REPORT:
            row = dict(subject=subject, relation="DocumentedIn", target=source.split(":")[0], fact=fact, source=source)
            self.ids[key] = self.store.write(SPACE, row)["id"]

    def tearDown(self):
        self.stack.close()

    def suggest(self, key, limit=10):
        return self.store.suggest_links(SPACE, self.ids[key], limit)

    def keyed(self, found):
        back = {v: k for k, v in self.ids.items()}
        return [(back[c["target"]["id"]], c["relation"]) for c in found["candidates"]]

    def test_candidates_carry_both_records_and_evidence(self):
        # T5
        found = self.suggest("Q")
        self.assertEqual((found["id"], found["revision"], found["file"]), (self.ids["Q"], 1, "docs/report.md"))
        self.assertEqual(found["source"], "docs/report.md:40")
        self.assertEqual(
            self.keyed(found),
            [("P", "ComparedWith"), ("P", "Explains"), ("O", "Explains"), ("N", "ComparedWith"), ("N", "BuildsOn")],
        )
        target = found["candidates"][0]["target"]
        self.assertEqual(
            target, dict(id=self.ids["P"], revision=1, subject="Spine: P - 연속 보간", source="docs/report.md:30")
        )
        # The other document's "N" section never appears.
        self.assertNotIn(self.ids["other-N"], {c["target"]["id"] for c in found["candidates"]})
        self.assertEqual(self.suggest("R")["candidates"], [])

    def test_approval_is_idempotent_and_navigable(self):
        # T6: approval and cancellation use the existing link tools.
        q = self.ids["Q"]
        for _ in range(2):
            self.store.link(SPACE, q, "Explains", self.ids["O"])
        self.store.link(SPACE, q, "ComparedWith", self.ids["N"])
        links = self.store.neighbors(SPACE, q)["links"]
        self.assertEqual(
            sorted((l["relation"], l["target_id"]) for l in links),
            sorted([("Explains", self.ids["O"]), ("ComparedWith", self.ids["N"])]),
        )
        self.assertTrue(all(l["id"] == q for l in links))
        events = [e for e in self.store.audit(SPACE) if e["operation"] in ("link", "unlink")]
        self.assertEqual(len(events), 2)
        self.assertNotIn(("O", "Explains"), self.keyed(self.suggest("Q")))
        self.assertNotIn(("N", "ComparedWith"), self.keyed(self.suggest("Q")))
        self.assertIn(("N", "BuildsOn"), self.keyed(self.suggest("Q")))

    def test_cancel_and_deleted_records(self):
        # T7
        q, o = self.ids["Q"], self.ids["O"]
        self.store.link(SPACE, q, "Explains", o)
        self.store.link(SPACE, q, "Explains", o, remove=True)
        events = [
            (e["operation"], e["id"], e["target_id"], e["relation"])
            for e in self.store.audit(SPACE)
            if e["operation"] in ("link", "unlink")
        ]
        self.assertEqual(sorted(events), sorted([("link", q, o, "Explains"), ("unlink", q, o, "Explains")]))
        self.assertIn(("O", "Explains"), self.keyed(self.suggest("Q")))

        self.store.change(SPACE, o, 1, delete=True)
        self.assertNotIn("O", [k for k, _ in self.keyed(self.suggest("Q"))])
        with self.assertRaises(ValueError):
            self.store.suggest_links(SPACE, o, 10)

    def test_limits(self):
        self.assertEqual(len(self.suggest("Q", 2)["candidates"]), 2)
        for bad in (0, 21):
            with self.assertRaises(ValueError):
                self.suggest("Q", bad)


if __name__ == "__main__":
    unittest.main()
