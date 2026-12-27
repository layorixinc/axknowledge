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
        cls.studio = Studio(cls.store, None, {})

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

    # KG-44: who refers to an entity, and one direction of explicit links.
    def test_s1_entity_role_object_lists_the_referring_claims(self):
        chain = self.ids["steps"]
        found = self.entity("전설 보상", role="object")
        self.assertEqual([(c["id"], c["role"]) for c in found["claims"]], [(chain[-1], "object")])
        self.assertEqual(self.entity("전설 보상", role="subject")["claims"], [])
        middle = self.entity("고대 상자")
        self.assertEqual(sorted((c["id"], c["role"]) for c in middle["claims"]),
                         sorted([(chain[-2], "object"), (chain[-1], "subject")]))
        self.assertEqual([c["id"] for c in self.entity("고대 상자", role="subject")["claims"]], [chain[-1]])

    def test_s2_both_roles_are_one_claim(self):
        cid = self.write("자기 참조", "자기 참조")
        found = self.entity("자기 참조")
        self.assertEqual([(c["id"], c["role"]) for c in found["claims"]], [(cid, "both")])
        self.assertEqual([c["id"] for c in self.entity("자기 참조", role="object")["claims"]], [cid])

    def test_s3_neighbors_in_one_direction(self):
        chain = self.ids["steps"]
        incoming = self.neighbors(chain[2], direction="in")
        self.assertEqual([(l["id"], l["relation"], l["target_id"]) for l in incoming["links"]], [(chain[1], "다음", chain[2])])
        self.assertEqual((incoming["shared_entities"], incoming["more"]), ([], False))
        self.assertEqual({n["id"] for n in incoming["nodes"]}, {chain[1]})
        self.assertEqual(incoming["center"]["id"], chain[2])
        outgoing = self.neighbors(chain[2], direction="out")
        self.assertEqual([(l["id"], l["target_id"]) for l in outgoing["links"]], [(chain[2], chain[3])])
        both = self.neighbors(chain[2])
        self.assertEqual(len(both["links"]), 2)
        roles = {(s["entity"], s["id"]): s["role"] for s in both["shared_entities"]}
        self.assertEqual(roles[("버려진 사원", chain[1])], "object")
        self.assertEqual(roles[("봉인된 방", chain[3])], "subject")

    def test_s4_unknown_role_or_direction(self):
        with self.assertRaises(ValueError):
            self.entity("전투 시스템", role="parent")
        with self.assertRaises(ValueError):
            self.neighbors(self.ids["hub"], direction="up")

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
