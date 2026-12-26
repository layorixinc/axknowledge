"""WO-17 CLI options and version digests (pure): .venv/bin/python -m unittest test_cli"""

import tempfile
import unittest
from pathlib import Path

import axk
from version import digest, file_digest, schema_digest


class Options(unittest.TestCase):
    def parse(self, *argv):
        return axk.build_parser().parse_args(argv)

    def test_c1_recall_takes_the_common_search_options(self):
        ns = self.parse("recall", "타일 크기", "--limit", "3", "--mode", "local", "--revisions", "all",
                        "--relation", "Decision")
        self.assertEqual(
            axk._search_args(ns, ["project:x", "gamestudio"]),
            dict(query="타일 크기", spaces=["project:x", "gamestudio"], limit=3, mode="local",
                 revisions="all", relation="Decision", offset=0, budget=4096),
        )
        defaults = axk._search_args(self.parse("recall", "q"), ["a"])
        self.assertEqual((defaults["limit"], defaults["mode"], defaults["revisions"]), (8, "auto", "current"))
        self.assertNotIn("relation", defaults)

    def test_c2_remember_space_must_be_the_primary(self):
        fields = ["--subject", "s", "--relation", "Decision", "--target", "t", "--fact", "f", "--source", "x"]
        ns = self.parse("remember", "-s", "project:x", *fields)
        self.assertEqual(axk._remember_space(ns, ["project:x", "gamestudio"]), "project:x")
        self.assertEqual(axk._remember_space(self.parse("remember", *fields), ["project:x"]), "project:x")
        with self.assertRaises(axk.CliError) as err:
            axk._remember_space(ns, ["project:y", "project:x"])
        self.assertEqual(err.exception.exit_code, axk.EXIT_USAGE)
        self.assertIn("project:y", str(err.exception))

    def test_c3_search_passes_revisions(self):
        ns = self.parse("search", "q", "--spaces", "gamestudio", "--revisions", "all")
        self.assertEqual(axk._args_search(ns)["revisions"], "all")
        self.assertEqual(axk._args_search(self.parse("search", "q", "--spaces", "a"))["revisions"], "current")


class Digests(unittest.TestCase):
    def test_d1_digest_follows_content_not_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, b = Path(tmp, "a.py"), Path(tmp, "b.py")
            a.write_text("x = 1\n")
            b.write_text("y = 2\n")
            first = digest([a, b])
            self.assertEqual(first, digest([b, a]))
            self.assertEqual(len(first), 12)
            b.write_text("y = 3\n")
            self.assertNotEqual(first, digest([a, b]))

    def test_d1_schema_digest(self):
        tools = [dict(name="b", inputSchema={"x": 1}), dict(name="a", inputSchema={})]
        self.assertEqual(schema_digest(tools), schema_digest(list(reversed(tools))))
        self.assertNotEqual(schema_digest(tools), schema_digest(tools[:1]))


class Doctor(unittest.TestCase):
    def test_d3_doctor_compares_cli_and_skill(self):
        from enrollment import versions

        with tempfile.TemporaryDirectory() as tmp:
            cli, skill = Path(tmp, "axk.py"), Path(tmp, "SKILL.md")
            cli.write_text("cli")
            skill.write_text("skill")
            info = dict(cli=file_digest(cli), skill=file_digest(skill), tools=dict(count=19, schema="abc"))
            out = versions(info, cli, skill)
            # The global CLI runs through a symlink named `axk`: same content, same digest.
            link = Path(tmp, "axk")
            link.symlink_to(cli)
            self.assertTrue(versions(info, link, skill)["cli_current"])
            self.assertEqual((out["cli_current"], out["skill_current"], len(out["advice"])), (True, True, 1))
            skill.write_text("old skill")
            out = versions(info, cli, skill)
            self.assertIs(out["skill_current"], False)
            self.assertTrue(any("skill" in a for a in out["advice"]))
            self.assertIsNone(versions(info, cli, Path(tmp, "missing"))["skill_current"])
            self.assertIsNone(versions(None, cli, skill)["server"])


if __name__ == "__main__":
    unittest.main()
