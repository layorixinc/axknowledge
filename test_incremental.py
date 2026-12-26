"""Isolated tests for incremental.py: in-memory server, synthetic records, temp state. No network, no DB."""

import asyncio
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path

import incremental as inc
import axk
from graph import FIELDS, prepare


def rec(path, text, chunk=1, chunks=1, sha="ab" * 8, extractor="import_studio/1"):
    return dict(
        subject="gamestudio:docs",
        relation="Documents",
        target=f"{path}#{chunk}/{chunks}",
        fact=text,
        source=f"gamestudio:{path} chunk={chunk}/{chunks} sha256={sha} bytes=1 extractor={extractor}",
    )


class FakeServer:
    """Mirrors graph.Knowledge semantics: content ids, idempotent write, revisions, soft delete."""

    def __init__(self):
        self.claims = {}  # id -> list of versions (dict fields + deleted)
        self.calls = []

    def row(self, cid, version=None):
        versions = self.claims[cid]
        v = versions[(version or len(versions)) - 1]
        return dict(space=inc.SPACE, id=cid, revision=version or len(versions), deleted=v["deleted"],
                    **{k: v[k] for k in FIELDS})

    def seed(self, record):
        cid = prepare(inc.SPACE, record)["id"]
        self.claims.setdefault(cid, [dict(record, deleted=False)])
        return cid

    def change(self, cid, revision, patch=None, delete=False, version=None):
        if len(self.claims[cid]) != revision:
            raise axk.CliError("Revision conflict; read current record first", axk.EXIT_TOOL)
        base = self.row(cid, version)
        if base["deleted"]:
            raise axk.CliError("Deleted revision; restore a live version", axk.EXIT_TOOL)
        self.claims[cid].append(dict({k: base[k] for k in FIELDS}, **(patch or {}), deleted=delete))
        return self.row(cid)

    # Remote interface
    async def read(self, cid):
        self.calls.append(("read", cid))
        return self.row(cid) if cid in self.claims else None

    async def write(self, record):
        self.calls.append(("write", record["target"]))
        return self.row(self.seed(record))

    async def update(self, cid, revision, patch):
        self.calls.append(("update", cid))
        return self.change(cid, revision, patch)

    async def delete(self, cid, revision):
        self.calls.append(("delete", cid))
        return self.change(cid, revision, delete=True)

    async def restore(self, cid, revision, version):
        self.calls.append(("restore", cid))
        return self.change(cid, revision, version=version)

    def mutations(self):
        return [c for c in self.calls if c[0] != "read"]


class IncrementalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "root"
        self.root.mkdir()
        self.state = Path(self.tmp.name) / "state" / "incremental-state.json"
        self.server = FakeServer()
        self.records = []

    def tearDown(self):
        self.tmp.cleanup()

    async def connect(self, action):
        return await action(self.server)

    def run_sync(self, apply=True, init=False, **kw):
        kw.setdefault("source", lambda root: iter(list(self.records)))
        return asyncio.run(inc.sync(self.root, self.state, apply=apply, init=init, connect=self.connect, **kw))

    def initialize(self, records):
        """Simulate migrate.py's import followed by --init --apply."""
        self.records = list(records)
        for r in self.records:
            self.server.seed(r)
        return self.run_sync(init=True)

    def entries(self):
        return json.loads(self.state.read_text())["entries"]

    def entry(self, path, chunk=1):
        return self.entries()[inc.logical_key(rec(path, "x", chunk))]

    # -------------------------------------------------------------- init

    def test_init_matches_imported_ids_without_writing(self):
        a, b, c = rec("a.md", "A"), rec("b.md", "B"), rec("c.md", "C")
        for r in (a, b):
            self.server.seed(r)
        cid = prepare(inc.SPACE, b)["id"]
        self.server.change(cid, 1, {"fact": "user edit"})
        self.records = [a, b, c]
        dry = self.run_sync(apply=False, init=True)
        self.assertFalse(self.state.exists())
        self.assertEqual(dry["init"], dict(matched=1, user_modified=1, user_deleted=0, absent=1))
        self.run_sync(init=True)
        self.assertEqual(self.server.mutations(), [])
        self.assertEqual(self.entry("a.md")["id"], prepare(inc.SPACE, a)["id"])
        self.assertEqual(self.entry("b.md")["status"], inc.USER)
        self.assertNotIn(inc.logical_key(c), self.entries())
        self.assertEqual(stat.S_IMODE(os.stat(self.state).st_mode), 0o600)
        with self.assertRaises(inc.SyncError):
            self.run_sync(init=True)

    def test_wrong_root_cannot_delete_prior_documents(self):
        self.initialize([rec("a.md", "A")])
        with self.assertRaisesRegex(inc.SyncError, "different root"):
            asyncio.run(inc.sync(self.root.parent, self.state, apply=True,
                                 source=lambda _: [rec("other.md", "B")], connect=self.connect))

    def test_requires_init(self):
        self.records = [rec("a.md", "A")]
        with self.assertRaisesRegex(inc.SyncError, "--init"):
            self.run_sync()

    # -------------------------------------------------------------- planning and dry run

    def test_dry_run_touches_nothing(self):
        self.initialize([rec("a.md", "A"), rec("b.md", "B")])
        before = self.state.read_bytes()
        self.server.calls.clear()
        self.records = [rec("a.md", "A2", sha="cd" * 8), rec("n.md", "N")]
        summary = self.run_sync(apply=False)
        self.assertEqual(self.server.calls, [])
        self.assertEqual(self.state.read_bytes(), before)
        self.assertEqual(summary["plan"], dict(add=1, update=1, delete=1, revive=0, unchanged=0, user_owned=0))
        self.assertEqual({k: v["paths"] for k, v in summary["files"].items()},
                         dict(added=["n.md"], removed=["b.md"], changed=["a.md"]))

    def test_growing_file_updates_in_place(self):
        self.initialize([rec("a.md", "A", 1, 1)])
        cid = self.entry("a.md")["id"]
        self.records = [rec("a.md", "A", 1, 2, sha="cd" * 8), rec("a.md", "A tail", 2, 2, sha="cd" * 8)]
        summary = self.run_sync()
        self.assertEqual(summary["applied"]["updated"], 1)
        self.assertEqual(summary["applied"]["added"], 1)
        self.assertEqual(summary["applied"]["deleted"], 0)
        self.assertEqual(self.entry("a.md")["id"], cid)
        self.assertEqual(self.server.row(cid)["target"], "a.md#1/2")

    def test_new_extractor_leaves_unchanged_files_alone(self):
        # WO-03: a new splitter re-cuts every multi-part file; same source bytes must not churn records.
        old = [rec("a.md", f"A{i}", i, 3) for i in (1, 2, 3)] + [rec("b.md", "B")]
        self.initialize(old)
        self.server.calls.clear()
        self.records = [rec("a.md", f"a{i}", i, 2, extractor="import_studio/2") for i in (1, 2)]
        self.records.append(rec("b.md", "B2", sha="cd" * 8, extractor="import_studio/2"))
        summary = self.run_sync()
        self.assertEqual(summary["plan"], dict(add=0, update=1, delete=0, revive=0, unchanged=2, user_owned=0))
        self.assertEqual(summary["files"]["changed"]["paths"], ["b.md"])
        self.assertEqual([c[0] for c in self.server.mutations()], ["update"])
        self.assertEqual(self.entry("a.md", 3)["status"], inc.LIVE)
        self.server.calls.clear()
        self.assertNotIn("applied", self.run_sync())
        self.assertEqual(self.server.calls, [])

    # -------------------------------------------------------------- apply

    def test_add_update_delete_then_idempotent(self):
        self.initialize([rec("a.md", "A"), rec("b.md", "B")])
        b_id = self.entry("b.md")["id"]
        self.records = [rec("a.md", "A2"), rec("n.md", "N")]
        summary = self.run_sync()
        self.assertEqual({k: summary["applied"][k] for k in ("added", "updated", "deleted")},
                         dict(added=1, updated=1, deleted=1))
        a = self.server.row(self.entry("a.md")["id"])
        self.assertEqual((a["revision"], a["fact"]), (2, "A2"))
        self.assertTrue(self.server.row(b_id)["deleted"])
        self.server.calls.clear()
        again = self.run_sync()
        self.assertNotIn("applied", again)
        self.assertEqual(self.server.calls, [])

    def test_user_edit_is_never_overwritten_or_deleted(self):
        self.initialize([rec("a.md", "A"), rec("b.md", "B")])
        a_id, b_id = self.entry("a.md")["id"], self.entry("b.md")["id"]
        self.server.change(a_id, 1, {"fact": "user A"})
        self.server.change(b_id, 1, {"fact": "user B"})
        self.records = [rec("a.md", "A2")]
        summary = self.run_sync()
        self.assertEqual(summary["applied"]["conflicts"], 2)
        self.assertEqual(self.server.mutations(), [])
        self.assertEqual(self.server.row(a_id)["fact"], "user A")
        self.assertFalse(self.server.row(b_id)["deleted"])
        self.assertEqual(self.entry("a.md")["status"], inc.USER)
        self.server.calls.clear()
        self.records = [rec("a.md", "A3")]
        self.run_sync()
        self.assertEqual(self.server.mutations(), [])

    def test_user_tombstone_is_not_resurrected(self):
        old = rec("a.md", "A")
        cid = self.server.seed(old)
        self.server.change(cid, 1, delete=True)
        self.records = [rec("b.md", "B")]
        self.run_sync(init=True)
        self.records = [old, rec("b.md", "B")]
        summary = self.run_sync()
        self.assertEqual(summary["applied"]["user_deleted"], 1)
        self.assertTrue(self.server.row(cid)["deleted"])
        self.assertEqual(self.entry("a.md")["status"], inc.USER)

    def test_returning_file_restores_same_claim(self):
        a = rec("a.md", "A")
        self.initialize([a, rec("b.md", "B")])
        cid = self.entry("a.md")["id"]
        self.records = [rec("b.md", "B")]
        self.run_sync()
        self.records = [rec("a.md", "A back"), rec("b.md", "B")]
        summary = self.run_sync()
        self.assertEqual(summary["applied"]["revived"], 1)
        row = self.server.row(cid)
        self.assertEqual((row["deleted"], row["fact"], row["revision"]), (False, "A back", 4))
        self.assertEqual(self.entry("a.md")["status"], inc.LIVE)

    def test_connection_loss_keeps_progress_and_resumes(self):
        self.initialize([rec("a.md", "A")])
        self.records = [rec("a.md", "A"), rec("n1.md", "1"), rec("n2.md", "2")]
        real = self.server.write
        calls = []

        async def flaky(record):
            calls.append(record)
            if len(calls) == 2:
                raise axk.CliError("cannot reach server", axk.EXIT_CONNECT)
            return await real(record)

        self.server.write = flaky
        with self.assertRaises(axk.CliError):
            self.run_sync()
        self.assertIn(inc.logical_key(rec("n1.md", "1")), self.entries())
        self.server.write = real
        summary = self.run_sync()
        self.assertEqual(summary["plan"]["add"], 1)
        self.assertEqual(summary["applied"]["added"], 1)

    def test_tool_error_is_counted_and_others_continue(self):
        self.initialize([rec("a.md", "A"), rec("b.md", "B")])

        async def refuse(cid, revision, patch):
            raise axk.CliError("Revision conflict; read current record first", axk.EXIT_TOOL)

        self.server.update = refuse
        self.records = [rec("a.md", "A2"), rec("b.md", "B2"), rec("n.md", "N")]
        summary = self.run_sync()
        self.assertEqual(summary["applied"]["errors"], 2)
        self.assertEqual(summary["applied"]["added"], 1)
        self.assertEqual(self.entry("a.md")["rev"], 1)

    # -------------------------------------------------------------- safety

    def test_missing_root_or_failed_extraction_mutates_nothing(self):
        self.initialize([rec("a.md", "A")])
        before = self.state.read_bytes()
        self.server.calls.clear()

        def broken(root):
            yield rec("a.md", "A")
            raise OSError("disk went away")

        cases = [
            dict(source=lambda root: iter([])),
            dict(source=broken),
        ]
        for kw in cases:
            with self.assertRaises((inc.SyncError, OSError)):
                self.run_sync(**kw)
        self.root.rmdir()
        with self.assertRaisesRegex(inc.SyncError, "not a directory"):
            self.run_sync()
        self.assertEqual(self.server.calls, [])
        self.assertEqual(self.state.read_bytes(), before)

    def test_mass_delete_guard(self):
        self.initialize([rec(f"f{i}.md", str(i)) for i in range(20)])
        self.server.calls.clear()
        self.records = self.records[:10]
        with self.assertRaisesRegex(inc.SyncError, "refusing 10 deletions"):
            self.run_sync()
        self.assertEqual(self.server.calls, [])
        summary = self.run_sync(allow_mass_delete=True)
        self.assertEqual(summary["applied"]["deleted"], 10)

    def test_delete_limits(self):
        self.initialize([rec(f"f{i}.md", str(i)) for i in range(40)])
        self.records = self.records[:-8]
        with self.assertRaisesRegex(inc.SyncError, "refusing 8 deletions"):
            self.run_sync(max_deletes=5)
        self.records = self.records + [rec(f"f{i}.md", str(i)) for i in range(32, 37)]
        self.assertEqual(self.run_sync()["applied"]["deleted"], 3)

    def test_rejects_secrets_and_duplicates(self):
        self.initialize([rec("a.md", "A")])
        self.server.calls.clear()
        secret = rec("a.md", "key sk-" + "a" * 30)
        with self.assertRaisesRegex(inc.SyncError, "sensitive content in record 0 \\(a.md\\)$"):
            self.run_sync(source=lambda r: iter([secret]))
        dup = [rec("a.md", "A", 1, 2), rec("a.md", "B", 1, 3)]
        with self.assertRaisesRegex(inc.SyncError, "duplicate"):
            self.run_sync(source=lambda r: iter(dup))
        self.assertEqual(self.server.calls, [])

    def test_summary_never_contains_record_text(self):
        self.initialize([rec("a.md", "private fact text")])
        self.records = [rec("a.md", "changed private text")]
        out = json.dumps(self.run_sync())
        self.assertNotIn("private", out)


if __name__ == "__main__":
    unittest.main()
