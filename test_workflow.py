import tempfile
import unittest
from pathlib import Path

from workflow import resolve, safe_record


class Scope(unittest.TestCase):
    def test_nearest_registered_root_and_unregistered_repository(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            app = root / 'app'
            (app / 'src').mkdir(parents=True)
            (app / '.git').touch()
            rules = {str(root): ['development']}
            self.assertIsNone(resolve(app / 'src', rules))
            rules[str(app)] = ['project:app', 'development']
            self.assertEqual(resolve(app / 'src', rules), rules[str(app)])
            (app / 'link').symlink_to(root.parent)
            self.assertIsNone(resolve(app / 'link', rules))
            (app / 'nested/.omp').mkdir(parents=True)
            (app / 'nested/.omp/studio.json').touch()
            self.assertIsNone(resolve(app / 'nested', rules))

    def test_sensitive_evidence(self):
        for value in ['Authorization: Bearer abcdefghijklmnopqrstuvwxyz', 'OPENROUTER_API_KEY=example', '-----BEGIN PRIVATE KEY-----']:
            with self.assertRaises(ValueError):
                safe_record({'fact': value})
        safe_record({'fact': '발 고정 오차 0px'})
