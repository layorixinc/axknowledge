import asyncio
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock
import numpy as np
import httpx2 as httpx
import provider as provider_module
from errors import Overloaded
from hybrid import Engine
from provider import Provider, Unavailable


def doc(space, query, i, relation="연구"):
    return dict(
        space=space,
        id=f"{query}-{i}",
        revision=1,
        deleted=False,
        relation=relation,
        subject=query,
        target="t",
        fact="f",
        source="s",
    )


class FakeStore:
    """Thread-safe stand-in whose search can be held open from the test."""

    def __init__(self):
        self.lock = threading.Lock()
        self.calls = []
        self.gate = threading.Event()
        self.gate.set()
        self.fail = None
        self.threads = set()

    def search(self, spaces, query, limit=8, relation=None, revisions="current"):
        self.threads.add(threading.get_ident())
        with self.lock:
            self.calls.append((spaces, query, limit, relation))
        self.gate.wait(5)
        if self.fail:
            raise self.fail
        return [
            doc(s, query, i, relation or "연구") for s in spaces for i in range(limit)
        ][:limit]

    def read(self, space, cid):
        raise AssertionError("dense index is empty in these tests")

    def annotate(self, query, docs):
        return set()


class FakeProvider:
    def __init__(self):
        self.embeds = 0
        self.judges = 0
        self.unavailable = False
        self.closed = False
        self.pick = 0

    async def embed(self, texts):
        self.embeds += 1
        await asyncio.sleep(0)
        if self.unavailable:
            raise Unavailable()
        return np.ones((len(texts), 4096), dtype=np.float32) / 64

    async def judge(self, query, docs):
        self.judges += 1
        return self.pick

    async def close(self):
        self.closed = True


class Allowlist(unittest.TestCase):
    def test_a1_policy_file(self):
        # WO-16: ["*"] allows every space, including spaces created later.
        from hybrid import allowlist

        self.assertEqual(allowlist(["*"]), (set(), True))
        self.assertEqual(allowlist(["gamestudio", "project:a"]), ({"gamestudio", "project:a"}, False))
        self.assertEqual(allowlist([]), (set(), False))
        for bad in (["*", "gamestudio"], "gamestudio", ["Bad Name"]):
            with self.assertRaises(ValueError):
                allowlist(bad)


def scored(space, cid, relation="documents", matched=1, unmatched=1):
    d = doc(space, "q", 0, relation)
    d.update(id=cid, matched=["w"] * matched, unmatched=["u"] * unmatched)
    return d


class Promote(unittest.TestCase):
    def test_r1_r2_relevant_primary_decision_moves_first(self):
        from hybrid import promote

        rows = [scored("gamestudio", "s1"), scored("gamestudio", "s2"), scored("project:x", "fact"),
                scored("project:x", "dec", "Decision")]
        self.assertTrue(promote(rows, "project:x", {("project:x", "dec")}))
        self.assertEqual([d["id"] for d in rows], ["dec", "s1", "s2", "fact"])
        for case in ([scored("gamestudio", "s1"), scored("project:x", "dec", "Decision")], ):
            self.assertFalse(promote(case, "project:x", set()))  # not relevant
            self.assertEqual(case[0]["id"], "s1")
        shared = [scored("gamestudio", "s1"), scored("gamestudio", "dec", "Decision")]
        self.assertFalse(promote(shared, "project:x", {("gamestudio", "dec")}))


class PastVersions(unittest.TestCase):
    """V4 (WO-19): past versions stay searchable but never lead or lend relevance."""

    def past(self, cid, matched, unmatched):
        d = scored("project:x", cid, "Decision", matched, unmatched)
        d.update(superseded=True, current_revision=2)
        return d

    def test_v4_past_decision_is_not_promoted(self):
        from hybrid import prioritize

        rows = [scored("gamestudio", "s1"), self.past("dec", 2, 0)]
        self.assertFalse(prioritize(rows, ("project:x", "gamestudio")))
        self.assertEqual(rows[0]["id"], "s1")

    def test_v4_past_match_does_not_lend_relevance_to_the_current_version(self):
        from hybrid import prioritize

        rows = [scored("gamestudio", "s1"), self.past("dec", 2, 0),
                scored("project:x", "dec", "Decision", 0, 2)]
        self.assertFalse(prioritize(rows, ("project:x", "gamestudio")))
        # A dense hit on the current version still counts; the past text stays where it was.
        self.assertTrue(prioritize(rows, ("project:x", "gamestudio"), [("project:x", "dec")]))
        self.assertEqual([d.get("superseded", False) for d in rows], [False, False, True])
        self.assertEqual(rows[0]["id"], "dec")


class DenseStore(FakeStore):
    """Local search finds shared records only; the dense index decides the rest."""

    def __init__(self, lacking=()):
        super().__init__()
        self.lacking = set(lacking)

    def search(self, spaces, query, limit=8, relation=None, revisions="current"):
        return [scored("gamestudio", f"s{i}") for i in range(limit)]

    def read(self, space, cid):
        return scored(space, cid, "Decision" if cid == "dec" else "documents", 0, 0)

    def annotate(self, query, docs):
        for d in docs:
            d.setdefault("matched", [])
            d.setdefault("unmatched", ["w"])
        return self.lacking


class DenseTests(unittest.IsolatedAsyncioTestCase):
    SHARED = [(0.50 - i / 1000, f"g{i}") for i in range(8)]

    async def make(self, project, lacking=()):
        self.tmp = tempfile.TemporaryDirectory()
        self.engine = Engine(DenseStore(lacking), Path(self.tmp.name), {"project:x", "gamestudio"},
                             provider=FakeProvider())
        scores = {"gamestudio": self.SHARED, "project:x": project}
        self.engine.sync.index.top = lambda space, v, rel, n: scores[space][:n]

    async def asyncTearDown(self):
        await self.engine.close()
        self.tmp.cleanup()

    async def test_v1_primary_dense_top_survives_and_leads(self):
        await self.make([(0.48, "dec"), (0.30, "p1")])
        r = await self.engine.search(["project:x", "gamestudio"], "q", 5, None, "hybrid")
        self.assertEqual(r["result"][0]["id"], "dec")
        self.assertEqual(r["priority"], "project_decision")

    async def test_v2_weak_primary_hit_is_kept_but_not_promoted(self):
        await self.make([(0.40, "dec")])
        r = await self.engine.search(["project:x", "gamestudio"], "q", 20, None, "hybrid")
        ids = [d["id"] for d in r["result"]]
        self.assertIn("dec", ids)
        self.assertNotEqual(ids[0], "dec")
        self.assertNotIn("priority", r)

    async def test_v3_rows_lacking_a_rare_name_follow_the_others(self):
        await self.make([], lacking={("gamestudio", "g0")})
        r = await self.engine.search(["gamestudio"], "q", 20, None, "hybrid")
        ids = [d["id"] for d in r["result"]]
        self.assertEqual(ids[-1], "g0")
        self.assertIn("matched", next(d for d in r["result"] if d["id"] == "g1"))


class PriorityStore(FakeStore):
    """Shared research ranks first; the project's decision answers the question."""

    def search(self, spaces, query, limit=8, relation=None, revisions="current"):
        rows = [scored("gamestudio", f"s{i}", matched=2, unmatched=0) for i in range(3)]
        if "project:x" in spaces:
            rows.append(scored("project:x", "dec", "Decision", matched=1, unmatched=1))
        return rows[:limit]


class PriorityTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.provider = FakeProvider()
        self.engine = Engine(PriorityStore(), Path(self.tmp.name), {"project:x", "gamestudio"},
                             provider=self.provider)

    async def asyncTearDown(self):
        await self.engine.close()
        self.tmp.cleanup()

    async def test_r3_project_decision_leads_and_judge_pick_follows(self):
        self.provider.pick = 1
        r = await self.engine.search(["project:x", "gamestudio"], "q", 5, None, "auto")
        self.assertEqual([d["id"] for d in r["result"]][:2], ["dec", "s1"])
        self.assertEqual(r["priority"], "project_decision")
        self.assertEqual({d["space"]: d["space_role"] for d in r["result"]},
                         {"project:x": "primary", "gamestudio": "shared"})
        local = await self.engine.search(["project:x", "gamestudio"], "q", 5, None, "local")
        self.assertEqual(local["result"][0]["id"], "dec")

    async def test_r4_single_space_keeps_order(self):
        r = await self.engine.search(["gamestudio"], "q", 5, None, "local")
        self.assertEqual([d["id"] for d in r["result"]], ["s0", "s1", "s2"])
        self.assertTrue(all(d["space_role"] == "primary" for d in r["result"]))
        self.assertNotIn("priority", r)


class EngineTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = FakeStore()
        self.provider = FakeProvider()
        self.engine = Engine(
            self.store, Path(self.tmp.name), {"a", "b"}, provider=self.provider
        )

    async def asyncTearDown(self):
        self.store.gate.set()
        await self.engine.close()
        self.tmp.cleanup()

    async def settle(self):
        while self.engine.flights:
            await asyncio.sleep(0.01)

    async def test_identical_concurrent_searches_share_work(self):
        self.store.gate.clear()
        calls = [
            asyncio.create_task(self.engine.search(["a"], "q", 3, None, "auto"))
            for _ in range(5)
        ]
        await asyncio.sleep(0.05)
        self.store.gate.set()
        results = await asyncio.gather(*calls)
        self.assertEqual(len(self.store.calls), 1)
        self.assertEqual((self.provider.embeds, self.provider.judges), (1, 1))
        self.assertTrue(all(r["result"] == results[0]["result"] for r in results))
        self.assertNotIn(threading.get_ident(), self.store.threads)
        m = self.engine.metrics
        self.assertEqual((m["flights"], m["coalesced"]), (1, 4))
        self.assertEqual((m["query_embeds"], m["judge_calls"]), (1, 1))
        again = await self.engine.search(["a"], "q", 3, None, "auto")
        self.assertTrue(again["cached"])
        self.assertEqual(self.engine.metrics["hits"], 1)
        self.assertEqual(len(self.store.calls), 1)

    async def test_independent_keys_do_not_share(self):
        variants = [
            (["a"], "q", 3, None, "auto"),
            (["a"], "q", 4, None, "auto"),
            (["a"], "q", 3, "연결", "auto"),
            (["a"], "q", 3, None, "local"),
            (["a"], "q", 3, None, "hybrid"),
            (["b"], "q", 3, None, "auto"),
            (["a", "b"], "q", 3, None, "auto"),
            (["a"], "r", 3, None, "auto"),
        ]
        results = await asyncio.gather(*(self.engine.search(*v) for v in variants))
        self.assertEqual(len(self.store.calls), len(variants))
        for (spaces, query, limit, relation, mode), r in zip(variants, results):
            self.assertEqual(len(r["result"]), limit)
            self.assertEqual(r["mode"], mode)
            self.assertTrue(all(d["subject"] == query for d in r["result"]))
            self.assertTrue(all(d["space"] in spaces for d in r["result"]))
            if relation:
                self.assertTrue(all(d["relation"] == relation for d in r["result"]))
        self.assertEqual(self.engine.metrics["coalesced"], 0)

    async def test_write_invalidates_cache_and_inflight_sharing(self):
        await self.engine.search(["a"], "q", 3, None, "local")
        self.engine.sync.generation += 1
        fresh = await self.engine.search(["a"], "q", 3, None, "local")
        self.assertFalse(fresh["cached"])
        self.assertEqual(len(self.store.calls), 2)

        self.store.gate.clear()
        old = asyncio.create_task(self.engine.search(["a"], "z", 3, None, "local"))
        await asyncio.sleep(0.05)
        self.engine.sync.generation += 1
        new = asyncio.create_task(self.engine.search(["a"], "z", 3, None, "local"))
        await asyncio.sleep(0.05)
        self.assertEqual(self.engine.metrics["coalesced"], 0)
        self.store.gate.set()
        old, new = await asyncio.gather(old, new)
        self.assertEqual(old["reason"], "index_changed")
        self.assertNotIn("reason", new)
        hit = await self.engine.search(["a"], "z", 3, None, "local")
        self.assertTrue(hit["cached"])

    async def test_cancelled_waiter_and_orphan_count_toward_bound(self):
        self.engine.max_flights = 2
        self.store.gate.clear()
        first = asyncio.create_task(self.engine.search(["a"], "q", 3, None, "local"))
        second = asyncio.create_task(self.engine.search(["a"], "q", 3, None, "local"))
        await asyncio.sleep(0.05)
        first.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await first
        orphan = asyncio.create_task(self.engine.search(["a"], "o", 3, None, "local"))
        await asyncio.sleep(0.05)
        orphan.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await orphan
        self.assertEqual(self.engine.metrics["outstanding"], 2)
        with self.assertRaises(Overloaded):
            await self.engine.search(["a"], "x", 3, None, "local")
        self.assertEqual(self.engine.metrics["busy"], 1)
        self.store.gate.set()
        self.assertEqual(len((await second)["result"]), 3)
        await self.settle()
        self.assertEqual(self.engine.metrics["outstanding"], 0)
        cached = await self.engine.search(["a"], "o", 3, None, "local")
        self.assertTrue(cached["cached"])

    async def test_failure_cleans_up_and_retries(self):
        self.store.gate.clear()
        self.store.fail = RuntimeError("db down")
        calls = [
            asyncio.create_task(self.engine.search(["a"], "q", 3, None, "local"))
            for _ in range(3)
        ]
        await asyncio.sleep(0.05)
        self.store.gate.set()
        for r in await asyncio.gather(*calls, return_exceptions=True):
            self.assertIsInstance(r, RuntimeError)
        self.assertEqual(self.engine.flights, {})
        self.assertEqual(self.engine.metrics["failures"], 1)
        self.store.fail = None
        result = await self.engine.search(["a"], "q", 3, None, "local")
        self.assertFalse(result["cached"])
        self.assertEqual(len(self.store.calls), 2)

    async def test_provider_unavailable_falls_back_uncached(self):
        self.provider.unavailable = True
        r = await self.engine.search(["a"], "q", 3, None, "auto")
        self.assertEqual((r["mode"], r["reason"]), ("local", "provider_unavailable"))
        self.assertEqual(len(r["result"]), 3)
        self.provider.unavailable = False
        r = await self.engine.search(["a"], "q", 3, None, "auto")
        self.assertEqual(r["mode"], "auto")
        self.assertFalse(r["cached"])
        self.assertEqual(self.provider.embeds, 2)
        self.assertEqual(self.engine.metrics["unavailable"], 1)

    async def test_insufficient_judgement_keeps_results(self):
        # WO-15 H1: "no direct evidence" is a signal, not an empty answer.
        hybrid = await self.engine.search(["a"], "q", 3, None, "hybrid")
        self.provider.pick = None
        r = await self.engine.search(["a"], "q", 3, None, "auto")
        self.assertEqual(r["evidence"], "insufficient")
        self.assertEqual([d["id"] for d in r["result"]], [d["id"] for d in hybrid["result"]])
        self.provider.pick = 2
        r = await self.engine.search(["a"], "z", 3, None, "auto")
        self.assertEqual(r["evidence"], "selected_first")
        self.assertEqual(r["result"][0]["id"], self.store.search(["a"], "z", 8)[2]["id"])

    async def test_close_cancels_flights_and_closes_provider(self):
        self.store.gate.clear()
        task = asyncio.create_task(self.engine.search(["a"], "q", 3, None, "local"))
        await asyncio.sleep(0.05)
        await self.engine.close()
        self.assertTrue(self.provider.closed)
        self.assertEqual(self.engine.flights, {})
        with self.assertRaises(asyncio.CancelledError):
            await task


class FakeClient:
    def __init__(self, script):
        self.script = script
        self.closed = False

    async def post(self, url, json):
        outcome = await self.script.pop(0)
        if self.closed or outcome is None:
            raise httpx.HTTPError("closed")
        return httpx.Response(200, json=outcome, request=httpx.Request("POST", url))

    async def aclose(self):
        self.closed = True


class ProviderTests(unittest.IsolatedAsyncioTestCase):
    async def test_failed_initialization_is_not_repeated_by_waiters(self):
        fetches = 0

        async def credential():
            nonlocal fetches
            fetches += 1
            await asyncio.sleep(0.01)
            raise RuntimeError("storage unavailable")

        p = Provider()
        with mock.patch.object(provider_module, "credential", credential):
            results = await asyncio.gather(
                *(p.request("embeddings", {}) for _ in range(3)),
                return_exceptions=True,
            )
        self.assertTrue(all(isinstance(r, Unavailable) for r in results))
        self.assertEqual(fetches, 1)

    async def test_stale_failure_keeps_newer_client(self):
        loop = asyncio.get_running_loop()
        a, b, d = (loop.create_future() for _ in range(3))
        clients = []

        def make(**kwargs):
            clients.append(FakeClient([a, b] if not clients else [d]))
            return clients[-1]

        async def credential():
            return "k"

        p = Provider()
        with (
            mock.patch.object(provider_module, "credential", credential),
            mock.patch.object(provider_module.httpx, "AsyncClient", make),
        ):
            ra = asyncio.create_task(p.request("x", {}))
            rb = asyncio.create_task(p.request("x", {}))
            await asyncio.sleep(0.01)
            a.set_result(None)
            with self.assertRaises(Unavailable):
                await ra
            p.pause_until = 0
            rd = asyncio.create_task(p.request("x", {}))
            await asyncio.sleep(0.01)
            b.set_result(None)
            with self.assertRaises(Unavailable):
                await rb
            d.set_result({"ok": 1})
            self.assertEqual(await rd, {"ok": 1})
        self.assertEqual(len(clients), 2)
        self.assertIs(p.client, clients[1])
        self.assertFalse(clients[1].closed)
        await p.close()
        self.assertTrue(clients[1].closed)
        self.assertIsNone(p.client)


if __name__ == "__main__":
    unittest.main()
