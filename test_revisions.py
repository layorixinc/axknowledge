"""WO-09: searching past revisions on a disposable FalkorDB: .venv/bin/python -m unittest test_revisions"""

import unittest
from contextlib import ExitStack

import backup

SPACE = "gamestudio"


class PastRevisions(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        _, port = self.stack.enter_context(backup.ephemeral())
        self.store = backup.knowledge(port)
        self.store.create(SPACE)
        base = dict(subject="렌더 백엔드 결정", relation="Decision", target="렌더러", source="spec:1")
        self.a = self.store.write(SPACE, dict(base, fact="벌컨 렌더러로 개발한다. 모바일은 나중에 본다."))["id"]
        self.store.change(SPACE, self.a, 1, dict(fact="OpenGL 렌더러로 개발한다. 벌컨은 드라이버 문제로 보류했다."))
        self.store.change(SPACE, self.a, 2, dict(fact="OpenGL 렌더러로 개발한다. 모바일 지원을 먼저 확인한다."))
        gone = self.store.write(SPACE, dict(base, subject="삭제된 결정", fact="벌컨 컴퓨트 셰이더를 쓴다."))["id"]
        self.store.change(SPACE, gone, 1, dict(fact="컴퓨트 셰이더를 쓰지 않는다."))
        self.store.change(SPACE, gone, 2, delete=True)
        self.gone = gone

    def tearDown(self):
        self.stack.close()

    def search(self, query, **kw):
        return self.store.search([SPACE], query, 10, **kw)

    def test_current_only_by_default(self):
        found = self.search("벌컨 렌더러")
        self.assertTrue(all(not d.get("superseded") for d in found))
        self.assertEqual({(d["id"], d["revision"]) for d in found}, {(self.a, 3)})

    def test_all_finds_text_that_only_past_revisions_had(self):
        found = self.search("벌컨 렌더러", revisions="all")
        past = [d for d in found if d.get("superseded")]
        self.assertEqual(sorted(d["revision"] for d in past), [1, 2])
        self.assertTrue(all(d["id"] == self.a and d["current_revision"] == 3 for d in past))
        self.assertIn("벌컨", past[0]["matched"])
        # The past version that says what was asked outranks the current one that does not.
        self.assertTrue(found[0].get("superseded"))
        self.assertEqual(self.store.read(SPACE, self.a, past[0]["revision"])["fact"], past[0]["fact"])

    def test_deleted_records_stay_out(self):
        found = self.search("벌컨 컴퓨트 셰이더", revisions="all")
        self.assertNotIn(self.gone, {d["id"] for d in found})

    def test_new_changes_are_searchable_as_past_revisions(self):
        self.search("모바일", revisions="all")  # build the past-version index first
        self.store.change(SPACE, self.a, 3, dict(fact="Metal 렌더러로 개발한다."))
        found = self.search("모바일 지원", revisions="all")
        self.assertIn((self.a, 3), {(d["id"], d["revision"]) for d in found if d.get("superseded")})
        self.assertNotIn((self.a, 3), {(d["id"], d["revision"]) for d in self.search("모바일 지원")})

    def test_relation_filter_applies_to_past_versions(self):
        self.assertFalse(self.search("벌컨 렌더러", revisions="all", relation="Preference"))
        self.assertTrue(self.search("벌컨 렌더러", revisions="all", relation="Decision"))

    def test_invalid_option(self):
        with self.assertRaises(ValueError):
            self.search("벌컨", revisions="old")


if __name__ == "__main__":
    unittest.main()
