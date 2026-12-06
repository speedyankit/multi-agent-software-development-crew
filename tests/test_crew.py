import contextlib
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import crew


class CrewTests(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        scratch = stack.enter_context(tempfile.TemporaryDirectory())
        self.repo = Path(scratch)
        stack.enter_context(patch("crew.shutil.which", return_value="/fake/codex"))
        self.stdout = stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self.stderr = stack.enter_context(contextlib.redirect_stderr(io.StringIO()))
        self.run_codex = stack.enter_context(patch("crew.subprocess.run"))
        self.run_codex.side_effect = self.respond
        self.qa_status = "pass"

    def respond(self, command, *, input, **_):
        output = Path(command[command.index("--output-last-message") + 1])
        status = self.qa_status if output.stem == "qa" else "pass"
        output.write_text(
            json.dumps({"status": status, "summary": f"{output.stem} report"}),
            encoding="utf-8",
        )
        return subprocess.CompletedProcess(command, 0, "", "")

    def run_crew(self):
        return crew.main(["--repo", str(self.repo), "--model", "example", "Add a flag"])

    def test_runs_four_roles_and_passes_reports_forward(self):
        self.assertEqual(self.run_crew(), 0)
        expected = [
            ("Planner", "read-only"),
            ("Developer", "workspace-write"),
            ("QA", "workspace-write"),
            ("Reviewer", "read-only"),
        ]
        self.assertEqual(self.run_codex.call_count, len(expected))
        for index, (role, sandbox) in enumerate(expected):
            call = self.run_codex.call_args_list[index]
            command = call.args[0]
            prompt = call.kwargs["input"]
            with self.subTest(role=role):
                self.assertIn(f"the {role} in a software development crew", prompt)
                self.assertIn("Add a flag", prompt)
                self.assertEqual(command[command.index("--sandbox") + 1], sandbox)
                self.assertEqual(command[command.index("--cd") + 1], str(self.repo.resolve()))
                self.assertEqual(command[command.index("--model") + 1], "example")
                for previous, _ in expected[:index]:
                    self.assertIn(f"{previous.lower()} report", prompt)
                self.assertIn(f"{role} [pass]", self.stdout.getvalue())

    def test_failed_qa_halts_before_review(self):
        self.qa_status = "fail"
        self.assertEqual(self.run_crew(), 1)
        self.assertEqual(self.run_codex.call_count, 3)
        self.assertIn("QA [fail]", self.stdout.getvalue())

    def test_missing_report_is_a_runner_error(self):
        self.run_codex.side_effect = None
        self.run_codex.return_value = subprocess.CompletedProcess([], 0, "", "")
        self.assertEqual(self.run_crew(), 2)
        self.assertEqual(self.run_codex.call_count, 1)
        self.assertIn("Planner: Codex did not return a readable JSON report.", self.stderr.getvalue())

    def test_codex_error_is_reported(self):
        self.run_codex.side_effect = None
        self.run_codex.return_value = subprocess.CompletedProcess([], 7, "", "example failure")
        self.assertEqual(self.run_crew(), 2)
        self.assertEqual(self.run_codex.call_count, 1)
        self.assertIn("Codex exited with code 7.", self.stderr.getvalue())
        self.assertIn("example failure", self.stderr.getvalue())

    def test_timeout_stops_the_pipeline(self):
        self.run_codex.side_effect = subprocess.TimeoutExpired(["codex"], 300)
        self.assertEqual(self.run_crew(), 2)
        self.assertEqual(self.run_codex.call_count, 1)
        self.assertIn("Stage timed out after 300 seconds.", self.stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
