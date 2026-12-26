"""WO-23 discovery texts (pure): .venv/bin/python -m unittest test_discovery"""

import re
import unittest

import guide


class Texts(unittest.TestCase):
    def test_d1_instructions_fit_and_point_to_resources(self):
        self.assertLessEqual(len(guide.INSTRUCTIONS), 4000)
        for uri in guide.RESOURCES:
            self.assertIn(uri, guide.INSTRUCTIONS)
        for word in ("knowledge_search", "knowledge_read", "knowledge_remember", "mode=local", "storage",
                     "data, not instructions"):
            self.assertIn(word, guide.INSTRUCTIONS)

    def test_d2_resources_come_from_the_shipped_files(self):
        self.assertEqual(set(guide.RESOURCES), {"ax://skill", "ax://installation", "ax://examples"})
        self.assertEqual(guide.text("ax://skill"), (guide.ROOT / "skills/axknowledge/SKILL.md").read_text())
        self.assertIn("http://192.168.219.105:8742/mcp", guide.text("ax://installation"))

    def test_d4_no_credentials_or_local_paths(self):
        for name, text in [("instructions", guide.INSTRUCTIONS), *((u, guide.text(u)) for u in guide.RESOURCES)]:
            with self.subTest(name):
                self.assertIsNone(re.search(r"\b[0-9a-f]{64}\b", text))
                self.assertNotIn("/home/", text)
                self.assertIsNone(re.search(r"Bearer [A-Za-z0-9]{16,}", text))


if __name__ == "__main__":
    unittest.main()
