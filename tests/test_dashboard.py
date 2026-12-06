import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic, sleep
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import unittest
from unittest.mock import patch

from dashboard import Dashboard, RunStore, ThreadingHTTPServer, make_handler
from demo import run_demo


class DashboardTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.path = Path(scratch.name) / "runs.sqlite3"
        self.store = RunStore(self.path)
        self.dashboard = Dashboard(self.store)
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.dashboard))
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        Thread(target=server.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{server.server_port}"

    def submit(self, data, marker=True):
        headers = {"Content-Type": "application/json"}
        if marker:
            headers["X-Crew-Request"] = "dashboard"
        return urlopen(Request(
            self.base + "/api/runs", json.dumps(data).encode(), headers,
        ), timeout=3)

    def result(self, run_id):
        deadline = monotonic() + 5
        while monotonic() < deadline:
            with urlopen(f"{self.base}/api/runs/{run_id}", timeout=2) as response:
                run = json.load(response)
            if run["finished_at"]:
                return run
            sleep(0.02)
        self.fail("Run did not finish")

    def start_demo(self, scenario):
        with self.submit({"mode": "demo", "scenario": scenario}) as response:
            self.assertEqual(response.status, 202)
            return json.load(response)["id"]

    def test_pass_and_regression_persist_with_evidence(self):
        with patch("dashboard.run_demo", side_effect=lambda scenario, on_stage:
                   run_demo(scenario, on_stage, pause=0)):
            passed_id = self.start_demo("fix")
            passed = self.result(passed_id)
            failed_id = self.start_demo("regression")
            failed = self.result(failed_id)

        self.assertEqual(passed["status"], "pass")
        self.assertEqual([stage["status"] for stage in passed["stages"]], ["pass"] * 4)
        self.assertIn("Ran 3 tests", passed["stages"][2]["summary"])
        self.assertEqual(failed["status"], "fail")
        self.assertEqual([stage["status"] for stage in failed["stages"]],
                         ["pass", "pass", "fail", "pending"])
        self.assertIn("test_below_threshold", failed["stages"][2]["summary"])

        reopened = RunStore(self.path)
        self.assertEqual([run["id"] for run in reopened.history()], [failed_id, passed_id])
        self.assertEqual({**reopened.get(passed_id), "has_patch": False}, passed)
        with urlopen(f"{self.base}/api/runs/{failed_id}/report", timeout=2) as response:
            self.assertIn("attachment", response.headers["Content-Disposition"])
            self.assertIn("Outcome: fail", response.read().decode())

    def test_rejects_unknown_scenario_live_mode_and_missing_marker(self):
        for data, marker, expected in (
            ({"mode": "demo", "scenario": ["fix"]}, True, 400),
            ({"mode": "live", "task": "Add tests"}, True, 400),
            ({"mode": "demo", "scenario": "fix"}, False, 403),
        ):
            with self.subTest(data=data, marker=marker):
                with self.assertRaises(HTTPError) as error:
                    self.submit(data, marker)
                self.assertEqual(error.exception.code, expected)
                error.exception.close()
        self.assertEqual(self.store.history(), [])

    def test_second_run_is_rejected_while_worker_is_busy(self):
        release = Event()

        def wait_for_release(scenario, on_stage):
            release.wait(5)
            return run_demo(scenario, on_stage, pause=0)

        with patch("dashboard.run_demo", side_effect=wait_for_release):
            run_id = self.start_demo("fix")
            try:
                with self.assertRaises(HTTPError) as error:
                    self.start_demo("regression")
                self.assertEqual(error.exception.code, 409)
                error.exception.close()
            finally:
                release.set()
                self.result(run_id)

    def test_incomplete_run_is_marked_interrupted_on_startup(self):
        self.store.save({
            "id": "old", "status": "running", "finished_at": None,
            "stages": [{"role": "Planner", "status": "running", "summary": "", "elapsed_ms": 0}],
        })
        recovered = RunStore(self.path).get("old")
        self.assertEqual(recovered["status"], "interrupted")
        self.assertIsNotNone(recovered["finished_at"])
        self.assertEqual(recovered["stages"][0]["status"], "interrupted")

    def test_live_mode_routes_tasks_to_the_configured_runner(self):
        received = []

        def stub(task, on_stage, artifact, run_id):
            received.append(task)
            on_stage("Planner", "blocked", "A prerequisite is missing.", 1)
            artifact(patch="diff --git a/task.py b/task.py\n")
            return "blocked"

        self.dashboard.live_runner = stub
        foreign_host = Request(self.base + "/api/runs", headers={"Host": "example.test"})
        with self.assertRaises(HTTPError) as error:
            urlopen(foreign_host, timeout=3)
        self.assertEqual(error.exception.code, 403)
        error.exception.close()
        with self.submit({"mode": "live", "task": " Add a flag "}) as response:
            run_id = json.load(response)["id"]
        run = self.result(run_id)
        self.assertEqual(received, ["Add a flag"])
        self.assertEqual(run["status"], "blocked")
        self.assertEqual(run["stages"][0]["summary"], "A prerequisite is missing.")
        self.assertTrue(run["has_patch"])
        self.assertNotIn("patch", run)
        with urlopen(f"{self.base}/api/runs/{run_id}/patch", timeout=2) as response:
            self.assertIn(".patch", response.headers["Content-Disposition"])
            self.assertIn("diff --git", response.read().decode())


if __name__ == "__main__":
    unittest.main()
