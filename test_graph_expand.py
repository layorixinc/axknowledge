"""KG-41 Studio graph API against a disposable FalkorDB: .venv/bin/python -m unittest test_graph_expand"""

import asyncio
import unittest
from contextlib import ExitStack

import backup
from seed_demo import HUB_LINKS, HUB_MEMBERS, seed
from studio import Studio

SPACE = "gamestudio"


class GraphExpand(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stack = ExitStack()
        _, port = cls.stack.enter_context(backup.ephemeral())
        cls.store = backup.knowledge(port)
        cls.ids = seed(cls.store)
        cls.studio = Studio(cls.store, None, lambda space, write=False: True, {})

    @classmethod
    def tearDownClass(cls):
        cls.stack.close()

    def neighbors(self, id, **page):
        return asyncio.run(self.studio.neighbors(SPACE, id, **page))

    def entity(self, name, **page):
        return asyncio.run(self.studio.entity(SPACE, name, **page))

    def write(self, subject, target):
        row = dict(subject=subject, relation="시험", target=target, fact="KG-41", source="test")
        return self.store.write(SPACE, row)["id"]

    def delete(self, id):
        self.store.change(SPACE, id, self.store.read(SPACE, id)["revision"], delete=True)

    def test_direct_links_are_paged(self):
        hub = self.ids["hub"]
        pages = [self.neighbors(hub, link_offset=offset) for offset in (0, 20, 40)]
        self.assertEqual([len(p["links"]) for p in pages], [20, 20, HUB_LINKS - 40])
        self.assertEqual([p["links_more"] for p in pages], [True, True, False])
        links = [(l["id"], l["relation"], l["target_id"]) for p in pages for l in p["links"]]
        self.assertEqual(len(set(links)), HUB_LINKS)
        self.assertEqual(len(links), HUB_LINKS)
        for p in pages:
            ends = {l["target_id"] for l in p["links"]} | {l["id"] for l in p["links"]}
            self.assertLessEqual(ends - {hub}, {n["id"] for n in p["nodes"]})

    def test_shared_paging_is_unchanged(self):
        first = self.neighbors(self.ids["hub"])
        self.assertEqual(len(first["shared_entities"]), 20)
        self.assertTrue(first["more"])

    def test_center_summary_and_deleted_center(self):
        hub = self.neighbors(self.ids["hub"])["center"]
        self.assertEqual(
            (hub["id"], hub["subject"], hub["target"]),
            (self.ids["hub"], "전투 시스템", "턴제"),
        )
        gone = self.write("삭제 중심", "대상")
        self.store.link(SPACE, gone, "근거", self.ids["hub"])
        self.delete(gone)
        self.assertEqual(
            self.neighbors(gone),
            dict(center=None, links=[], links_more=False, shared_entities=[], nodes=[], more=False),
        )

    def test_entity_claims_are_paged(self):
        first = self.entity("전투 시스템")
        second = self.entity("전투 시스템", offset=20)
        self.assertEqual((len(first["claims"]), first["more"]), (20, True))
        self.assertEqual((len(second["claims"]), second["more"]), (HUB_MEMBERS + 1 - 20, False))
        ids = [c["id"] for c in first["claims"] + second["claims"]]
        self.assertEqual(ids, sorted(set(ids)))
        self.assertIn(self.ids["hub"], ids)
        self.assertEqual({n["id"] for n in first["nodes"]}, {c["id"] for c in first["claims"]})

    def test_entity_excludes_deleted_and_unknown(self):
        keep = [self.write("임시 엔티티", f"값 {i}") for i in range(3)]
        self.delete(keep.pop())
        found = self.entity("임시 엔티티")
        self.assertEqual(sorted(c["id"] for c in found["claims"]), sorted(keep))
        self.assertEqual(self.entity("없는 엔티티"), dict(claims=[], nodes=[], more=False))

    def test_page_bounds(self):
        hub = self.ids["hub"]
        for page in (dict(limit=0), dict(limit=51), dict(offset=-1), dict(link_offset=-1)):
            with self.subTest(page=page), self.assertRaises(ValueError):
                self.neighbors(hub, **page)
        for name, page in (("", {}), ("가" * 513, {}), ("전투 시스템", dict(limit=51))):
            with self.subTest(name=len(name), page=page), self.assertRaises(ValueError):
                self.entity(name, **page)


if __name__ == "__main__":
    unittest.main()
