"""WO-11 evaluation runner metrics (pure, no DB): python -m unittest test_eval"""

import unittest

from eval_search import auc_per_question, delivered_evidence, gold_hit, recheck

ID = "db381cd6-a89e-58bd-9968-0f47e97c58d9"


def doc(cid=ID, revision=1, fact="본문"):
    return dict(space="s", id=cid, revision=revision, subject="주제", relation="r", target="t",
                fact=fact, source="src")


class Store:
    def __init__(self, rows):
        self.rows = rows

    def read(self, space, cid):
        if cid not in self.rows:
            raise ValueError("Record or revision not found")
        return self.rows[cid]


class Metrics(unittest.TestCase):
    def test_e1_revision_must_match(self):
        item = {"gold": [{"id": ID, "revision": 2}]}
        self.assertFalse(gold_hit(doc(revision=1), item))
        self.assertTrue(gold_hit(doc(revision=2), item))

    def test_e2_prefix_gold_still_counts(self):
        self.assertTrue(gold_hit(doc(), {"gold": [ID[:8]]}))
        self.assertTrue(gold_hit(doc(fact="Godot 4.7.2 결정"), {"gold": [], "evidence": ["godot 4.7.2"]}))

    def test_e3_changed_or_deleted_gold_needs_recheck(self):
        item = {"spaces": ["s"], "gold": [{"id": ID, "revision": 1}]}
        self.assertFalse(recheck(Store({ID: doc(revision=1)}), item))
        self.assertTrue(recheck(Store({ID: doc(revision=2)}), item))
        gone = dict(doc(revision=1), deleted=True)
        self.assertTrue(recheck(Store({ID: gone}), item))
        self.assertTrue(recheck(Store({}), item))
        # A deliberately judged past revision is fine while the current one is judged too.
        both = {"spaces": ["s"], "gold": [{"id": ID, "revision": 2}, {"id": ID, "revision": 1}]}
        self.assertFalse(recheck(Store({ID: doc(revision=2)}), both))
        # String golds were judged before revisions were recorded.
        self.assertFalse(recheck(Store({}), {"spaces": ["s"], "gold": ["d33f43ca"]}))

    def test_e4_auc_is_averaged_per_question(self):
        rows = [
            dict(answerable=True, scores=[3.0, 2.9], relevant=[True, False]),
            dict(answerable=True, scores=[0.5, 0.4], relevant=[True, False]),
            dict(answerable=True, scores=[1.0], relevant=[True]),  # one class only
        ]
        self.assertEqual(auc_per_question(rows), dict(mean=1.0, n=2, skipped=1))

    def test_e5_evidence_must_survive_the_first_page(self):
        evidence = "M0 done: Godot 4.7.2 project"
        item = {"gold": [{"id": ID, "revision": 1, "evidence": evidence}]}
        full = doc(fact="머리말 " + evidence)
        self.assertTrue(delivered_evidence([full], item))
        clipped = dict(full, fact="머리말 M0 do…", shortened=["fact"])
        self.assertFalse(delivered_evidence([clipped], item))
        self.assertFalse(delivered_evidence([doc(cid="other", fact=evidence)], item))
        excerpted = dict(clipped, excerpt=dict(offset=900, text="… " + evidence + " …"))
        self.assertTrue(delivered_evidence([excerpted], item))


if __name__ == "__main__":
    unittest.main()
