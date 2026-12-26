"""WO-06 pure tests: anticipated failures map to stable, actionable codes."""

import unittest

from errors import Conflict, Deleted, NotFound, Overloaded, describe


class Describe(unittest.TestCase):
    def test_codes(self):
        # E1
        cases = [
            (Conflict("Revision conflict; read current record first"), "REVISION_CONFLICT", False),
            (NotFound("Record not found"), "NOT_FOUND", False),
            (Deleted("Deleted record"), "DELETED", False),
            (ValueError("Provide both replaces and revision"), "INVALID_ARGUMENT", False),
            (Overloaded("Too many concurrent searches; retry shortly"), "OVERLOADED", True),
        ]
        for exc, code, retryable in cases:
            with self.subTest(code=code):
                body = describe(exc)
                self.assertEqual((body["code"], body["retryable"]), (code, retryable))
                self.assertEqual(body["message"], str(exc))
                self.assertTrue(body["next"])

    def test_subclasses_stay_value_errors(self):
        # Existing `except ValueError` callers (web API, CLI tools, tests) keep working.
        for cls in (Conflict, NotFound, Deleted):
            self.assertTrue(issubclass(cls, ValueError))

    def test_unexpected_errors_are_not_described(self):
        # Crashes keep the SDK's generic message; nothing internal leaks.
        self.assertIsNone(describe(KeyError("/home/secret/path")))
        self.assertIsNone(describe(RuntimeError("boom")))

    def test_conflict_guidance_forbids_guessing(self):
        self.assertIn("knowledge_read", describe(Conflict("x"))["next"])
        self.assertIn("knowledge_restore", describe(Deleted("x"))["next"])


if __name__ == "__main__":
    unittest.main()
