"""Run the expense tracker acceptance checks from a generated worktree."""

import re
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


class ExpenseAcceptanceTests(unittest.TestCase):
    def setUp(self):
        self.script = Path.cwd() / "expenses.py"
        scratch = TemporaryDirectory(prefix="expense-check-")
        self.addCleanup(scratch.cleanup)
        self.cwd = Path(scratch.name)

    def run_app(self, *args, expected_success=True):
        result = subprocess.run(
            [sys.executable, str(self.script), *args],
            cwd=self.cwd, capture_output=True, text=True, check=False, timeout=10,
        )
        if expected_success:
            self.assertEqual(result.returncode, 0, result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0)
        return result.stdout

    def test_records_persist_and_total(self):
        self.run_app("add", "120.50", "Lunch")
        self.run_app("add", "4.25", "Bus fare")
        listing = self.run_app("list")
        for text in ("Lunch", "Bus fare", "120.50", "4.25"):
            self.assertIn(text, listing)
        self.assertRegex(self.run_app("total"), r"\b124\.75\b")
        self.assertTrue((self.cwd / "expenses.json").is_file())

    def test_bad_amounts_do_not_modify_saved_records(self):
        self.run_app("add", "4.25", "Bus fare")
        data = self.cwd / "expenses.json"
        before = data.read_bytes()
        for invalid in ("0", "-1", "abc", "NaN", "Infinity"):
            with self.subTest(invalid=invalid):
                self.run_app("add", invalid, "Invalid", expected_success=False)
                self.assertEqual(data.read_bytes(), before)

    def test_initial_total(self):
        self.assertIsNotNone(re.search(r"\b0\.00\b", self.run_app("total")))


if __name__ == "__main__":
    unittest.main(verbosity=2)
