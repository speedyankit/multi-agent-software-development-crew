import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from crew import CrewError
from local_model import request_report, validated_edits
from managed import git, run_managed


class ManagedRunTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.repo = self.root / "project"
        self.repo.mkdir()
        git(self.repo, "init", "-q")
        git(self.repo, "-c", "user.name=Test", "-c", "user.email=test@example.com",
            "commit", "--allow-empty", "-qm", "Initial commit")
        (self.repo / "uncommitted.txt").write_text("original working tree", encoding="utf-8")
        self.events = []
        self.artifacts = {}

    def execute(self, role, task, reports, repo):
        if role.name == "Developer":
            (repo / "new.py").write_text("VALUE = 42\n", encoding="utf-8")
        return {"role": role.name, "status": "pass", "summary": "Done"}

    def run_managed_test(self, check):
        def agent(url, model, role, repo, task, reports, timeout):
            return self.execute(role, task, reports, repo)

        with patch("managed.run_local_role", side_effect=agent):
            return run_managed(
                "Add a value", lambda *stage: self.events.append(stage),
                self.artifacts.update, "run", repo=self.repo, worktrees=self.root / "worktrees",
                command=[sys.executable, "-c", check], timeout=20, model="test",
                local_url="http://127.0.0.1:8800",
            )

    def test_isolated_changes_produce_an_applicable_patch(self):
        result = self.run_managed_test("from new import VALUE; assert VALUE == 42")
        self.assertEqual(result, "pass")
        self.assertEqual([role for role, status, *_ in self.events if status == "pass"],
                         ["Planner", "Developer", "QA", "Verifier", "Reviewer"])
        self.assertEqual(git(self.repo, "status", "--porcelain"), b"?? uncommitted.txt\n")
        self.assertTrue((Path(self.artifacts["worktree"]) / "new.py").is_file())
        patch_file = self.root / "generated.patch"
        patch_file.write_text(self.artifacts["patch"], encoding="utf-8")
        git(self.repo, "apply", "--check", str(patch_file))

    def test_failed_verification_preserves_patch_and_skips_reviewer(self):
        result = self.run_managed_test("raise SystemExit(3)")
        self.assertEqual(result, "fail")
        self.assertNotIn("Reviewer", [event[0] for event in self.events])
        self.assertIn("exited with 3", self.events[-1][2])
        self.assertIn("+VALUE = 42", self.artifacts["patch"])


class LocalModelTests(unittest.TestCase):
    def test_scope_and_paths(self):
        with TemporaryDirectory() as directory:
            repo = Path(directory)
            for name in ("../outside.py", ".git/config", "/tmp/absolute.py", "bad\\path.py"):
                with self.subTest(name=name), self.assertRaises(CrewError):
                    validated_edits(repo, [{"path": name, "content": "x"}], qa=False)
            with self.assertRaises(CrewError):
                validated_edits(repo, [{"path": "production.py", "content": "x"}], qa=True)
            self.assertEqual(
                validated_edits(repo, [{"path": "tests/test_app.py", "content": "x"}], qa=True),
                {repo / "tests" / "test_app.py": "x"},
            )
            if hasattr(os, "symlink") and os.name != "nt":
                (repo / "link").symlink_to(repo, target_is_directory=True)
                with self.assertRaises(CrewError):
                    validated_edits(repo, [{"path": "link/config", "content": "x"}], qa=False)

    def test_chat_completions_payload_and_result(self):
        expected = {"status": "pass", "summary": "Ready"}
        with patch("local_model.build_opener") as builder:
            opener = builder.return_value
            response = opener.open.return_value.__enter__.return_value
            response.read.return_value = json.dumps(
                {"choices": [{"message": {"content": json.dumps(expected)}}]}
            )
            schema = {"type": "object"}
            result = request_report("http://127.0.0.1:8800", "model", "task", schema, 10)
            self.assertEqual(result, expected)
            request = opener.open.call_args.args[0]
            self.assertEqual(request.full_url, "http://127.0.0.1:8800/v1/chat/completions")
            payload = json.loads(request.data)
            self.assertEqual(payload["response_format"]["json_schema"]["schema"], schema)


if __name__ == "__main__":
    unittest.main()
