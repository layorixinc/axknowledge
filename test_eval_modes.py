"""WO-15 mode comparison summary (pure): .venv/bin/python -m unittest test_eval_modes"""

import unittest

from eval_modes import summarize


def row(first=None, answerable=True, empty=False, mode="auto", reason=None, ms=10.0, cost=0.0):
    return dict(first=first, answerable=answerable, empty=empty, mode=mode, reason=reason, ms=ms, cost=cost)


class Summary(unittest.TestCase):
    def test_m1_m2_abstentions(self):
        s = summarize([
            row(answerable=False, empty=True),   # right to abstain
            row(answerable=True, empty=True),    # wrong abstention, a miss
            row(first=1), row(first=4),
        ])
        self.assertEqual((s["abstain_right"], s["abstain_wrong"], s["unanswerable"]), (1, 1, 1))
        self.assertEqual((s["top1"], s["top3"], s["top5"], s["answerable"]), (1, 1, 2, 3))
        self.assertEqual(s["mrr"], round((1 + 0.25) / 3, 3))

    def test_m3_policy_fallbacks_are_counted_apart(self):
        s = summarize([row(first=1, mode="local", reason="space_policy"), row(first=2, cost=0.004)])
        self.assertEqual(s["external"], 1)
        self.assertEqual(s["fallback"], {"space_policy": 1})
        self.assertEqual(s["cost"], 0.004)


if __name__ == "__main__":
    unittest.main()
