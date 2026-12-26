"""WO-09 B trial proxy (no network): .venv/bin/python -m unittest test_wo09b"""

import asyncio
import importlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path


class Proxy(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.log = Path(self.tmp.name) / "calls.jsonl"
        os.environ.update(KB_URL="http://127.0.0.1:9/mcp", KB_SPACES="gamestudio", KB_LOG=str(self.log))
        sys.path.insert(0, str(Path(__file__).parent / "eval" / "wo09b"))
        self.proxy = importlib.reload(importlib.import_module("proxy"))
        self.sent = []

        async def fake(url, action):
            self.sent.append(url)
            return {"result": [{"id": "a", "revision": 2}]}

        self.proxy.axk.run_session = fake

    def tearDown(self):
        sys.path.pop(0)
        self.tmp.cleanup()

    def run_tool(self, fn, **kw):
        return asyncio.run(fn(**kw))

    def test_p1_limits_local_mode_and_spaces(self):
        p = self.proxy
        calls = []
        real = p.forward

        async def spy(name, args):
            calls.append((name, args))
            return await real(name, args)

        p.forward = spy
        for _ in range(3):
            self.run_tool(p.knowledge_search, query="q", spaces=["gamestudio"])
        with self.assertRaisesRegex(ValueError, "Call limit reached"):
            self.run_tool(p.knowledge_search, query="q", spaces=["gamestudio"])
        self.assertTrue(all(a["mode"] == "local" for _, a in calls))
        with self.assertRaisesRegex(ValueError, "Space not available"):
            self.run_tool(p.knowledge_read, space="personal", id="x")
        self.run_tool(p.knowledge_neighbors, space="gamestudio", id="x")
        self.run_tool(p.knowledge_suggest_links, space="gamestudio", id="x")
        with self.assertRaisesRegex(ValueError, "Call limit reached"):
            self.run_tool(p.knowledge_neighbors, space="gamestudio", id="x")
        lines = [json.loads(x) for x in self.log.read_text().splitlines()]
        self.assertEqual([x.get("error") for x in lines].count("limit"), 2)
        self.assertEqual(lines[0]["ids"], [["a", 2]])

    def test_p1_no_write_tools(self):
        names = {t.name for t in asyncio.run(self.proxy.server.list_tools())}
        self.assertEqual(
            names, {"knowledge_search", "knowledge_read", "knowledge_neighbors", "knowledge_suggest_links"}
        )


class Runner(unittest.TestCase):
    def test_r1_read_before_reword(self):
        sys.path.insert(0, str(Path(__file__).parent / "eval" / "wo09b"))
        try:
            run = importlib.import_module("run")
        finally:
            sys.path.pop(0)
        s, r = {"tool": "knowledge_search"}, {"tool": "knowledge_read"}
        refused = {"tool": "knowledge_read", "error": "limit"}
        self.assertIsNone(run.read_before_reword([s, r]))
        self.assertFalse(run.read_before_reword([s, refused, s]))
        self.assertTrue(run.read_before_reword([s, r, s, s]))
        self.assertEqual(run.skill_name(Path(__file__).parent / "skills" / "axknowledge" / "SKILL.md"), "axknowledge")


if __name__ == "__main__":
    unittest.main()
