"""WO-24 client release (pure): .venv/bin/python -m unittest test_release"""

import json
import re
import shutil
import tempfile
import unittest
from pathlib import Path

import axk
import release

ROOT = Path(__file__).resolve().parent


class Release(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_r1_zip_is_reproducible_and_matches_its_manifest(self):
        a, b = release.zip_bytes(ROOT), release.zip_bytes(ROOT)
        self.assertEqual(a, b)
        m = release.manifest(ROOT, axk.VERSION, "v" + axk.VERSION)
        out = release.build(ROOT, self.tmp / "dist", m)
        self.assertEqual(set(out), {"manifest.json", *m["files"]})
        self.assertEqual(release.sha256(out["axk-client.zip"]), m["files"]["axk-client.zip"]["sha256"])
        self.assertEqual(release.verify(self.tmp / "dist")["manifest.json"], (self.tmp / "dist/manifest.json").read_bytes())
        self.assertEqual(set(m["contents"]), set(release.CLIENT_FILES))
        self.assertEqual((m["version"], m["tag"], m["os"]), (axk.VERSION, "v" + axk.VERSION, ["linux", "macos", "windows"]))

    def test_r3_one_release_number_for_both_clients(self):
        # WO-29: a tag releases the Python zip and the single-file axk together.
        cargo = re.search(r'^version = "([^"]+)"', (ROOT / "rust/Cargo.toml").read_text(), re.M)[1]
        self.assertEqual(cargo, axk.VERSION)
        tree = self.tmp / "tree"
        shutil.copytree(ROOT, tree, ignore=shutil.ignore_patterns(".git", ".venv", "node_modules", "target", "web", "eval", "evidence", "fixtures"))
        (tree / "rust/Cargo.toml").write_text((tree / "rust/Cargo.toml").read_text().replace(f'version = "{cargo}"', 'version = "9.9.9"', 1))
        with self.assertRaisesRegex(ValueError, "Cargo.toml"):
            release.manifest(tree, axk.VERSION)

    def test_r1_build_refuses_a_tree_that_differs_from_the_committed_manifest(self):
        m = release.manifest(ROOT, axk.VERSION, "v" + axk.VERSION)
        m["files"]["axk-client.zip"]["sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "axk-client.zip"):
            release.build(ROOT, self.tmp / "dist", m)

    def test_r2_tampered_or_linked_files_fail_verification(self):
        dist = self.tmp / "dist"
        release.build(ROOT, dist, release.manifest(ROOT, axk.VERSION, "v" + axk.VERSION))
        (dist / "SKILL.md").write_text("changed")
        with self.assertRaisesRegex(ValueError, "SKILL.md"):
            release.verify(dist)
        release.build(ROOT, dist, release.manifest(ROOT, axk.VERSION, "v" + axk.VERSION))
        (dist / "CHANGELOG.md").unlink()
        (dist / "CHANGELOG.md").symlink_to(ROOT / "client/CHANGELOG.md")
        with self.assertRaisesRegex(ValueError, "CHANGELOG.md"):
            release.verify(dist)


if __name__ == "__main__":
    unittest.main()
