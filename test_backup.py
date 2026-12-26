"""Backup edge cases against throwaway FalkorDB containers only (never port 16379)."""

import contextlib
import gzip
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import backup

SECRETS = ("LEGACY-SECRET-7f3a", "PLAIN-SECRET-91bd")


def docker_ok():
    try:
        backup.docker("inspect", "-f", "{{.Image}}", backup.CONTAINER)
        return True
    except Exception:
        return False


def claim(subject, target, fact="fact", relation="Uses"):
    return dict(subject=subject, relation=relation, target=target, fact=fact, source="test")


def vectors_db(path, rows=(("alpha", "a", 1), ("alpha", "b", 2))):
    db = sqlite3.connect(path)
    db.execute(
        "CREATE TABLE vectors(space TEXT,id TEXT,rev INTEGER,rel TEXT,model TEXT,vec BLOB,PRIMARY KEY(space,id))"
    )
    db.executemany("INSERT INTO vectors VALUES(?,?,?,'r','m',zeroblob(16))", rows)
    db.commit()
    return db


@unittest.skipUnless(docker_ok(), "docker or the FalkorDB image is unavailable")
class BackupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stack = contextlib.ExitStack()
        cls.db, cls.port = cls.stack.enter_context(backup.ephemeral())
        cls.addClassCleanup(cls.stack.close)
        k = cls.store = backup.knowledge(cls.port)
        for space in ("alpha", "empty", "bulk"):
            k.create(space)
        a = k.write("alpha", claim("엔진", "렌더러", 'line1\n"quoted" \\ 한글\ttab'))
        a = k.change("alpha", a["id"], 1, {"fact": "second"})
        a = k.change("alpha", a["id"], 2, {"target": "새 대상"})
        b = k.write("alpha", claim("B", "X"))
        k.change("alpha", b["id"], 1, delete=True)
        c = k.write("alpha", claim("C", "엔진"))
        c = k.change("alpha", c["id"], 1, {"fact": "edited"})
        k.change("alpha", c["id"], 2, version=1)
        k.link("alpha", a["id"], "supports", c["id"])
        cls.ids = dict(a=a["id"], b=b["id"], c=c["id"])
        for i in range(30):
            k.write("bulk", claim(f"s{i}", f"t{i % 4}"))
        cls.db.select_graph("gamestudio").query("CREATE (:Secret {value:$v})", {"v": SECRETS[0]})
        cls.db.connection.set("token", SECRETS[1])

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        vectors_db(self.tmp / "vectors.sqlite").close()

    def snapshot(self, page=7):
        return backup.create(self.db, self.tmp / "vectors.sqlite", self.tmp / "backups", page)

    def test_roundtrip_restores_revisions_links_and_empty_spaces(self):
        before = backup.export(self.db)
        path = self.snapshot()
        manifest, data = backup.verify(path)
        self.assertEqual(sorted(data), ["alpha", "bulk", "empty"])
        self.assertEqual(manifest["spaces"]["empty"]["nodes"], 0)
        self.assertEqual(manifest["spaces"]["alpha"]["versions"], 8)
        self.assertEqual(manifest["spaces"]["alpha"]["links"], 1)
        self.assertEqual(manifest["spaces"]["bulk"]["claims"], 30)
        self.assertEqual(manifest["vectors"], {"alpha": 2})
        with backup.ephemeral() as (target, port):
            self.assertEqual(backup.restore(target, data), ["alpha", "bulk", "empty"])
            backup.exercise(port, data)
            restored = backup.export(target)
            self.assertEqual(
                {s: backup.canonical(g) for s, g in restored.items()},
                {s: backup.canonical(g) for s, g in before.items()},
            )
            self.assertNotIn("gamestudio", target.list_graphs())
            k = backup.knowledge(port)
            self.assertEqual(k.history("alpha", self.ids["a"]), self.store.history("alpha", self.ids["a"]))
            self.assertEqual(k.audit("alpha"), self.store.audit("alpha"))
            self.assertIn("link", {e["operation"] for e in k.audit("alpha")})
            self.assertTrue(k.read("alpha", self.ids["b"])["deleted"])
            self.assertEqual(k.read("alpha", self.ids["c"])["fact"], "fact")
            self.assertEqual(k.neighbors("alpha", self.ids["a"])["links"][0]["target_id"], self.ids["c"])
            self.assertEqual(k.search(["alpha"], "엔진")[0]["space"], "alpha")
            # A second restore must refuse and leave the target untouched.
            with self.assertRaisesRegex(ValueError, "refusing"):
                backup.restore(target, data, ["empty"])
            with self.assertRaisesRegex(ValueError, "not in snapshot"):
                backup.restore(target, data, ["missing"])
            self.assertEqual(backup.export(target), restored)
        leftover = subprocess.run(
            ["docker", "ps", "-aq", "--filter", "label=axknowledge-backup=verify", "--filter", f"publish={port}"],
            capture_output=True, text=True,
        ).stdout.strip()
        self.assertEqual(leftover, "")
        self.assertEqual(backup.export(self.db), before)

    def test_snapshot_is_private_and_excludes_other_data(self):
        path = self.snapshot()
        self.assertEqual(sorted(p.name for p in path.iterdir()), ["graphs.json.gz", "manifest.json", "vectors.sqlite"])
        self.assertEqual(path.stat().st_mode & 0o777, 0o700)
        for f in path.iterdir():
            self.assertEqual(f.stat().st_mode & 0o777, 0o600)
        raw = gzip.decompress((path / "graphs.json.gz").read_bytes()) + (path / "manifest.json").read_bytes()
        for secret in SECRETS:
            self.assertNotIn(secret.encode(), raw)
        self.assertEqual(list((self.tmp / "backups").glob(".tmp-*")), [])
        self.assertEqual(backup.verify_restore(path)["spaces"], 3)
        self.assertEqual((path / "verified.json").stat().st_mode & 0o777, 0o600)
        backup.verify(path)

    def test_tampering_and_structural_damage_are_detected(self):
        path = self.snapshot()
        broken = self.tmp / "broken"
        shutil.copytree(path, broken)
        data = bytearray((broken / "graphs.json.gz").read_bytes())
        data[-12] ^= 1
        (broken / "graphs.json.gz").write_bytes(bytes(data))
        with self.assertRaisesRegex(backup.IntegrityError, "Checksum"):
            backup.verify(broken)
        (broken / "graphs.json.gz").unlink()
        with self.assertRaises(backup.IntegrityError):
            backup.verify(broken)
        graph = backup.verify(path)[1]["alpha"]
        has = next(e for e in graph["edges"] if e[2] == "HAS")
        gap = dict(graph, edges=[e for e in graph["edges"] if e is not has])
        with self.assertRaises(backup.IntegrityError):
            backup.model(gap)
        dangling = dict(graph, edges=[*graph["edges"], [10**9, has[1], "LINK", {}, 10**9]])
        with self.assertRaisesRegex(backup.IntegrityError, "Dangling"):
            backup.model(dangling)

    def test_export_retries_until_a_consistent_cut(self):
        self.store.create("churn")
        real = backup.read_graph
        calls = []

        def changing(g, page):
            calls.append(g.name)
            result = real(g, page)
            if g.name == backup.PREFIX + "churn" and len(calls) < 6:
                self.store.write("churn", claim("w", str(len(calls))))
            return result

        try:
            with mock.patch.object(backup, "read_graph", changing):
                data = backup.export(self.db)
            self.assertEqual(data, backup.export(self.db))
            self.assertEqual(len(calls), 3 * len(data))
            with mock.patch.object(backup, "read_graph", lambda g, page: calls.append(0) or {"n": len(calls)}):
                with self.assertRaisesRegex(RuntimeError, "kept changing"):
                    backup.export(self.db, attempts=3)
        finally:
            self.db.select_graph(backup.PREFIX + "churn").delete()

    def test_vector_copy_is_online_safe_and_checked(self):
        src = self.tmp / "live.sqlite"
        writer = vectors_db(src, [("alpha", "x", 1)])
        writer.execute("PRAGMA journal_mode=WAL")
        writer.execute("BEGIN IMMEDIATE")
        writer.execute("INSERT INTO vectors VALUES('alpha','pending',1,'r','m',zeroblob(4))")
        original = src.read_bytes()
        backup.copy_sqlite(src, self.tmp / "copy.sqlite")
        self.assertEqual(backup.sqlite_check(self.tmp / "copy.sqlite"), {"alpha": 1})
        self.assertEqual(src.read_bytes(), original)
        writer.rollback()
        writer.close()
        (self.tmp / "junk.sqlite").write_bytes(b"not a database" * 100)
        with self.assertRaises(backup.IntegrityError):
            backup.sqlite_check(self.tmp / "junk.sqlite")
        with self.assertRaises(FileNotFoundError):
            backup.create(self.db, self.tmp / "absent.sqlite", self.tmp / "backups")
        self.assertEqual(list((self.tmp / "backups").glob(".tmp-*")), [])


class PruneTests(unittest.TestCase):
    def test_keeps_newest_and_last_verified(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            names = [f"knowledge-2026120{i}T000000000000Z" for i in range(1, 6)]
            for n in names:
                (root / n).mkdir()
            (root / names[1] / "verified.json").write_text("{}")
            (root / ".tmp-x").mkdir()
            (root / "notes").mkdir()
            removed = backup.prune(root, keep=2)
            self.assertEqual([p.name for p in removed], [names[0], names[2]])
            self.assertEqual(
                sorted(p.name for p in root.iterdir()), sorted([names[1], names[3], names[4], "notes"])
            )
            with self.assertRaises(ValueError):
                backup.prune(root, keep=0)

    def test_lock_prevents_overlap(self):
        with tempfile.TemporaryDirectory() as tmp, backup.locked(Path(tmp)):
            with self.assertRaises(SystemExit):
                with backup.locked(Path(tmp)):
                    pass


if __name__ == "__main__":
    unittest.main()
