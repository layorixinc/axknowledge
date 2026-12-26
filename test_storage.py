"""WO-20/21 Storage service on a disposable FalkorDB (Redis): .venv/bin/python -m unittest test_storage"""

import asyncio
import base64
import json
import unittest
from contextlib import ExitStack

from redis.asyncio import Redis

import backup
from errors import AuthRequired, Forbidden
from storage.storage_mcp import INDEX, ROOT, Storage, authorize


class Service(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.stack = ExitStack()
        _, cls.port = cls.stack.enter_context(backup.ephemeral())

    @classmethod
    def tearDownClass(cls):
        cls.stack.close()

    async def asyncSetUp(self):
        self.db = Redis(host="127.0.0.1", port=self.port, socket_timeout=5)
        await self.db.flushdb()
        self.s = Storage(self.db)

    async def asyncTearDown(self):
        await self.db.aclose()

    async def test_s1_reads_objects_in_the_existing_layout_and_writes_the_same_layout(self):
        # An object as the 8741 service stores it: HASH meta/data plus the path in the ZSET index.
        meta = dict(path="global/notes/old", kind="text", size=6, created_at="2026-01-01T00:00:00+00:00",
                    updated_at="2026-01-01T00:00:00+00:00")
        await self.db.hset(ROOT + "global/notes/old", mapping={"meta": json.dumps(meta), "data": "한글".encode()})
        await self.db.zadd(INDEX, {"global/notes/old": 0})
        self.assertEqual((await self.s.get("global/notes/old"))["value"], "한글")
        self.assertEqual((await self.s.list("global/"))["paths"], ["global/notes/old"])
        written = await self.s.put("projects/demo/metrics/run-01", {"fps": 60}, "json")
        raw = await self.db.hgetall(ROOT + "projects/demo/metrics/run-01")
        self.assertEqual(set(raw), {b"meta", b"data"})
        self.assertEqual(json.loads(raw[b"meta"]), written)
        self.assertEqual(raw[b"data"], b'{"fps":60}')
        self.assertEqual(await self.db.zscore(INDEX, "projects/demo/metrics/run-01"), 0)
        # Overwrite keeps created_at.
        again = await self.s.put("global/notes/old", "새 값", overwrite=True)
        self.assertEqual(again["created_at"], meta["created_at"])

    async def test_s2_existing_rules_hold(self):
        await self.s.put("global/notes/a", "a")
        with self.assertRaisesRegex(ValueError, "Destination exists"):
            await self.s.put("global/notes/a", "b")
        with self.assertRaisesRegex(ValueError, "secret boundary"):
            await self.s.copy("global/notes/a", "global/secret/a")
        moved = await self.s.move("global/notes/a", "global/notes/b")
        self.assertEqual(moved["path"], "global/notes/b")
        self.assertFalse((await self.s.exists("global/notes/a"))["exists"])
        self.assertEqual((await self.s.list("global/"))["paths"], ["global/notes/b"])
        exact = base64.b64encode(b"x" * (1024 * 1024)).decode()
        await self.s.put("global/blob/max", exact, "binary")
        with self.assertRaisesRegex(ValueError, "1 MiB"):
            await self.s.put("global/blob/over", base64.b64encode(b"x" * (1024 * 1024 + 1)).decode(), "binary")
        await self.s.put("global/secret/k", "v")
        with self.assertRaisesRegex(ValueError, "reveal_secret"):
            await self.s.get("global/secret/k")
        self.assertEqual((await self.s.get("global/secret/k", reveal_secret=True))["value"], "v")
        # Concurrent creation of one path: exactly one wins.
        results = await asyncio.gather(*(self.s.put("global/race/x", str(i)) for i in range(8)),
                                       return_exceptions=True)
        self.assertEqual(sum(not isinstance(r, Exception) for r in results), 1)

    async def test_s3_internal_secret_read(self):
        await self.s.put("global/secret/OPENROUTER_API_KEY", "synthetic-key")
        self.assertEqual(await self.s.secret("global/secret/OPENROUTER_API_KEY"), "synthetic-key")
        with self.assertRaises(ValueError):
            await self.s.secret("global/secret/MISSING")
        with self.assertRaises(ValueError):
            await self.s.secret("global/notes/not-secret")

    async def test_s4_listing_without_secrets(self):
        for p in ("global/notes/a", "global/secret/k", "projects/x/secret/k", "projects/x/notes/b"):
            await self.s.put(p, "v")
        everything = (await self.s.list(""))["paths"]
        self.assertEqual(len(everything), 4)
        visible = (await self.s.list("", include_secret=False))["paths"]
        self.assertEqual(visible, ["global/notes/a", "projects/x/notes/b"])


class Authorize(unittest.TestCase):
    def test_s4_grades(self):
        for paths in ((), ("global/notes/a",), ("global/secret/k",)):
            with self.assertRaises(AuthRequired):
                authorize(None, *paths)
        authorize("general", "global/notes/a", "projects/x/notes/b")
        authorize("general")  # listing everything general may see
        for bad in (("global/secret/k",), ("global/notes/a", "projects/x/secret/k")):
            with self.assertRaises(Forbidden):
                authorize("general", *bad)
        authorize("admin", "global/secret/k")
        # An invalid path is reported as such once the caller is authenticated.
        with self.assertRaisesRegex(ValueError, "global/ or projects"):
            authorize("general", "elsewhere/x")


if __name__ == "__main__":
    unittest.main()
