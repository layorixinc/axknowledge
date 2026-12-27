"""WO-17 CLI options and version digests (pure): .venv/bin/python -m unittest test_cli"""

import os
import tempfile
import unittest
from pathlib import Path

import axk
from version import digest, file_digest, schema_digest


class StorageCli(unittest.TestCase):
    """WO-25 C1/C2: values come from a file or stdin, secrets need an explicit reveal into a file."""

    def call(self, *argv, stdin=None):
        return axk._storage_call(axk.build_parser().parse_args(["storage", *argv]), stdin)

    def test_c1_values_from_file_or_stdin(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp, "v.bin")
            f.write_bytes(b"\x00\xff")
            tool, args, _ = self.call("put", "global/blob/b", "--file", str(f), "--kind", "binary")
            self.assertEqual((tool, args), ("storage_put", dict(path="global/blob/b", value="AP8=", kind="binary",
                                                               overwrite=False)))
        tool, args, _ = self.call("put", "projects/x/m/r1", "--kind", "json", "--overwrite", stdin=b'{"fps": 60}')
        self.assertEqual(args["value"], {"fps": 60})
        self.assertEqual(self.call("put", "global/n/t", stdin="한글".encode())[1]["value"], "한글")
        with self.assertRaises(axk.CliError):
            self.call("put", "global/n/t", stdin=None)  # no value given at all
        self.assertEqual(self.call("list", "--prefix", "projects/x", "--limit", "5")[1],
                         dict(prefix="projects/x", after="", limit=5))
        self.assertEqual(self.call("move", "global/a/b", "global/a/c")[1],
                         dict(source="global/a/b", destination="global/a/c", overwrite=False))

    def test_c1_secret_values_need_reveal_and_an_output_file(self):
        with self.assertRaisesRegex(axk.CliError, "reveal-secret"):
            self.call("get", "global/secret/K")
        with self.assertRaisesRegex(axk.CliError, "--output"):
            self.call("get", "projects/x/secret/K", "--reveal-secret")
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp, "k")
            tool, args, output = self.call("get", "global/secret/K", "--reveal-secret", "--output", str(out))
            self.assertEqual((tool, args, output), ("storage_get", dict(path="global/secret/K", reveal_secret=True), out))
            out.write_text("x")
            with self.assertRaisesRegex(axk.CliError, "exists"):
                self.call("get", "global/secret/K", "--reveal-secret", "--output", str(out))
        self.assertEqual(self.call("get", "global/n/t")[1], dict(path="global/n/t", reveal_secret=False))

    def test_c2_token_file_must_be_private(self):
        with tempfile.TemporaryDirectory() as tmp:
            token = Path(tmp, "storage-token")
            token.write_text("a" * 64 + "\n")
            if os.name != "nt":  # Windows has no mode bits; the profile ACL protects the file
                token.chmod(0o644)
                with self.assertRaisesRegex(axk.CliError, "chmod 600"):
                    axk.load_storage_token(token)
                token.chmod(0o600)
            self.assertEqual(axk.load_storage_token(token), "a" * 64)
            with self.assertRaisesRegex(axk.CliError, "token file"):
                axk.load_storage_token(Path(tmp, "missing"))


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

    def test_d5_doctor_reports_the_release(self):
        from enrollment import versions

        with tempfile.TemporaryDirectory() as tmp:
            cli, skill = Path(tmp, "axk.py"), Path(tmp, "SKILL.md")
            cli.write_text("cli")
            info = dict(cli=file_digest(cli), skill=None, tools=dict(count=27, schema="abc"),
                        release=dict(version="99.0.0", min_version="98.0.0", tag="v99.0.0"))
            out = versions(info, cli, skill)
            self.assertEqual((out["client"], out["update"]), (axk.VERSION, "required"))
            self.assertTrue(any("install.py install --tag v99.0.0" in a for a in out["advice"]))
            info["release"] = dict(version="99.0.0", min_version=axk.VERSION, tag="v99.0.0")
            self.assertEqual(versions(info, cli, skill)["update"], "available")
            info["release"] = dict(version=axk.VERSION, min_version=axk.VERSION, tag="v" + axk.VERSION)
            self.assertIsNone(versions(info, cli, skill)["update"])


class Header(unittest.TestCase):
    def test_d1_header_kinds_never_show_values(self):
        from enrollment import header_kind

        token = "/h/.config/ax/storage-token"
        entry = lambda auth: {"type": "http", "url": "u", "headers": {"Authorization": auth}}
        self.assertEqual(header_kind(entry(axk.token_header(token, windows=False)), token), "command")
        self.assertEqual(header_kind(entry("AX_STORAGE_AUTHORIZATION"), token), "environment")
        self.assertEqual(header_kind({"type": "http", "url": "u"}, token), "none")
        self.assertEqual(header_kind(None, token), "none")
        self.assertEqual(header_kind(entry("Bearer secret-value"), token), "other")
        self.assertEqual(header_kind(entry(axk.token_header("/elsewhere/token", windows=False)), token), "other")


class Registry(unittest.TestCase):
    def test_e1_concurrent_registrations_are_all_kept(self):
        # The project registry lock (flock on Linux/macOS, msvcrt on Windows) serializes writers.
        import threading
        from unittest import mock

        import enrollment

        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(enrollment, "RULES", Path(tmp, "projects.json")):
            def add(i):
                with enrollment.registry() as rules:
                    rules[f"/p/{i}"] = ["project:x"]

            threads = [threading.Thread(target=add, args=(i,)) for i in range(16)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            with enrollment.registry() as rules:
                self.assertEqual(sorted(rules), sorted(f"/p/{i}" for i in range(16)))


if __name__ == "__main__":
    unittest.main()
