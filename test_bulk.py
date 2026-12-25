"""WO-10 bulk registration and linking on a disposable FalkorDB: .venv/bin/python -m unittest test_bulk"""

import unittest
from contextlib import ExitStack

import backup
from workflow import link_many, remember_many

SPACE = "gamestudio"


def item(subject="몸통 형태 보존", relation="ValidatedBy", target="t1", fact="근거 문장", source="spec:1"):
    return dict(subject=subject, relation=relation, target=target, fact=fact, source=source)


class Bulk(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        _, port = self.stack.enter_context(backup.ephemeral())
        self.store = backup.knowledge(port)
        self.store.create(SPACE)

    def tearDown(self):
        self.stack.close()

    def statuses(self, out):
        return [r["status"] for r in out["results"]]

    def test_one_subject_many_targets_is_idempotent(self):
        # B1
        items = [item(target=f"검증 {i}", fact=f"검증 {i} 결과") for i in range(3)]
        first = remember_many(self.store, SPACE, items)
        self.assertEqual(self.statuses(first), ["created"] * 3)
        self.assertEqual(first["counts"], {"created": 3})
        self.assertEqual(len(first["changed"]), 3)
        again = remember_many(self.store, SPACE, items)
        self.assertEqual(self.statuses(again), ["duplicate"] * 3)
        self.assertEqual([r["id"] for r in again["results"]], [r["id"] for r in first["results"]])
        self.assertEqual(again["changed"], [])

    def test_decisions_are_checked_and_conflicts_reported(self):
        # B2: one decision per subject, also within one request; nothing is replaced.
        old = remember_many(self.store, SPACE, [item("렌더러", "Decision", "OpenGL", "OpenGL로 한다")])
        cid = old["results"][0]["id"]
        out = remember_many(self.store, SPACE, [
            item("렌더러", "Decision", "Vulkan", "Vulkan으로 바꾼다"),
            item("입력", "Decision", "새 입력 시스템", "새 입력 시스템을 쓴다"),
            item("입력", "Decision", "옛 입력", "옛 입력을 쓴다"),
        ])
        self.assertEqual(self.statuses(out), ["conflict", "created", "conflict"])
        self.assertEqual((out["results"][0]["id"], out["results"][0]["revision"]), (cid, 1))
        self.assertEqual(out["results"][2]["id"], out["results"][1]["id"])
        self.assertEqual(self.store.read(SPACE, cid)["target"], "OpenGL")

    def test_bad_items_fail_alone(self):
        # B3
        gone = remember_many(self.store, SPACE, [item(target="지울 것", fact="지울 사실")])["results"][0]
        self.store.change(SPACE, gone["id"], 1, delete=True)
        out = remember_many(self.store, SPACE, [
            item(target="키", fact="API_KEY=example"),
            item(target="x" * 513),
            item(target="지울 것", fact="지울 사실"),
            item(target="정상", fact="정상 사실"),
        ])
        self.assertEqual(self.statuses(out), ["error", "error", "deleted", "created"])
        self.assertEqual({out["results"][0]["code"], out["results"][1]["code"]}, {"INVALID_ARGUMENT"})
        self.assertEqual([r["index"] for r in out["results"]], [0, 1, 2, 3])

    def test_link_many(self):
        # B4
        a, b, c = (remember_many(self.store, SPACE, [item(target=t, fact=t)])["results"][0]["id"] for t in "abc")
        self.store.link(SPACE, a, "Supports", c)
        gone = remember_many(self.store, SPACE, [item(target="d", fact="d")])["results"][0]["id"]
        self.store.change(SPACE, gone, 1, delete=True)
        links = [
            dict(relation="Supports", target_id=b),
            dict(relation="Explains", target_id=b),
            dict(relation="Supports", target_id=c),
            dict(relation="Supports", target_id=gone),
            dict(relation="Supports", target_id=a),
        ]
        out = link_many(self.store, SPACE, a, links)
        self.assertEqual(self.statuses(out), ["linked", "linked", "exists", "error", "error"])
        self.assertEqual([r.get("code") for r in out["results"]][3:], ["NOT_FOUND", "INVALID_ARGUMENT"])
        audit = len(self.store.audit(SPACE))
        again = link_many(self.store, SPACE, a, links)
        self.assertEqual(self.statuses(again), ["exists", "exists", "exists", "error", "error"])
        self.assertEqual(len(self.store.audit(SPACE)), audit)
        self.assertEqual(len(self.store.neighbors(SPACE, a)["links"]), 3)

    def test_request_limits(self):
        # B5
        for bad in ([], [item(target=str(i)) for i in range(51)]):
            with self.assertRaises(ValueError):
                remember_many(self.store, SPACE, bad)
        with self.assertRaises(ValueError):
            link_many(self.store, SPACE, "x", [])


if __name__ == "__main__":
    unittest.main()
