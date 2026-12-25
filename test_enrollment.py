import json
import tempfile
import unittest
from pathlib import Path
from enrollment import descriptor, read_descriptor, register, detach
from workflow import resolve


class Enrollment(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.app = self.root / 'Game'
        self.app.mkdir()
        self.rules = {str(self.root): ['development']}

    def test_pending_is_not_parent_and_detach_is_local(self):
        spec = descriptor('game', 'gamestudio')
        register(self.app, self.rules, spec, 'init')
        self.assertIsNone(resolve(self.app, self.rules))
        self.assertEqual(read_descriptor(self.app), spec)
        self.rules[str(self.app)] = spec['searchSpaces']
        self.assertEqual(resolve(self.app, self.rules)[0], 'project:game')
        detach(self.app, self.rules)
        self.assertIsNone(resolve(self.app, self.rules))
        self.assertEqual(read_descriptor(self.app), spec)

    def test_untrusted_policy_and_id_collision(self):
        spec = descriptor('game', 'development')
        register(self.app, self.rules, spec, 'init')
        other = self.root / 'other'
        other.mkdir()
        with self.assertRaises(ValueError):
            register(other, self.rules, spec, 'init')
        spec['searchSpaces'].append('personal')
        (self.app / '.omp/knowledge.json').write_text(json.dumps(spec))
        with self.assertRaises(ValueError):
            read_descriptor(self.app)

    def test_profiles(self):
        for name in ('personal','infrastructure'):
            self.assertEqual(descriptor('notes', name)['searchSpaces'], [name,'common'])
        self.assertEqual(descriptor('private','isolated')['searchSpaces'], ['project:private'])
        with self.assertRaises(ValueError):
            descriptor('../x', 'development')
