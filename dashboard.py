"""Serve the development crew dashboard with a SQLite run history."""

import argparse
from contextlib import closing
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
from threading import Lock, Thread
from urllib.parse import urlsplit
from uuid import uuid4

from crew import ROLES, run_codex
from demo import SCENARIOS, TASK, run_demo

WEB = Path(__file__).with_name("web")
ASSETS = {
    "/": ("index.html", "text/html"),
    "/style.css": ("style.css", "text/css"),
    "/app.js": ("app.js", "text/javascript"),
}
RUN_ROUTE = re.compile(r"/api/runs/([0-9a-f]{32})(/report)?")


def now():
    return datetime.now(timezone.utc).isoformat()


class RunStore:
    def __init__(self, path):
        self.path = path
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS runs ("
                "id TEXT PRIMARY KEY, status TEXT NOT NULL, data TEXT NOT NULL)"
            )
            previous = db.execute("SELECT data FROM runs WHERE status = 'running'")
            for (data,) in previous.fetchall():
                run = json.loads(data)
                run.update(status="interrupted", finished_at=now())
                for stage in run["stages"]:
                    if stage["status"] == "running":
                        stage.update(status="interrupted", summary="The dashboard stopped during this stage.")
                db.execute(
                    "UPDATE runs SET status = ?, data = ? WHERE id = ?",
                    (run["status"], json.dumps(run), run["id"]),
                )

    def save(self, run):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                "INSERT INTO runs VALUES (?, ?, ?) ON CONFLICT(id) DO UPDATE SET "
                "status = excluded.status, data = excluded.data",
                (run["id"], run["status"], json.dumps(run)),
            )

    def get(self, run_id):
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute("SELECT data FROM runs WHERE id = ?", (run_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def history(self):
        with closing(sqlite3.connect(self.path)) as db:
            rows = db.execute("SELECT data FROM runs ORDER BY rowid DESC LIMIT 50").fetchall()
        return [
            {key: value for key, value in json.loads(row[0]).items() if key != "stages"}
            for row in rows
        ]


class Dashboard:
    def __init__(self, store, live_runner=None):
        self.store = store
        self.live_runner = live_runner
        self.lock = Lock()
        self.active = None

    def start(self, mode, scenario, task):
        with self.lock:
            if self.active:
                return None
            run = {
                "id": uuid4().hex,
                "mode": mode,
                "scenario": scenario if mode == "demo" else None,
                "title": SCENARIOS[scenario] if mode == "demo" else task.splitlines()[0][:90],
                "task": TASK if mode == "demo" else task,
                "status": "running",
                "started_at": now(),
                "finished_at": None,
                "stages": [
                    {"role": role.name, "status": "pending", "summary": "", "elapsed_ms": 0}
                    for role in ROLES
                ],
            }
            self.store.save(run)
            self.active = run["id"]
            Thread(target=self.execute, args=(run,), daemon=True).start()
            return run["id"]

    def execute(self, run):
        stages = {stage["role"]: stage for stage in run["stages"]}

        def on_stage(role, status, summary, elapsed):
            stages[role].update(status=status, summary=summary, elapsed_ms=elapsed)
            self.store.save(run)

        try:
            if run["mode"] == "demo":
                run["status"] = run_demo(run["scenario"], on_stage)
            else:
                run["status"] = self.live_runner(run["task"], on_stage)
        except Exception:
            run["status"] = "error"
            for stage in stages.values():
                if stage["status"] == "running":
                    stage.update(status="error", summary="The dashboard could not finish this stage.")
            raise
        finally:
            run["finished_at"] = now()
            with self.lock:
                try:
                    self.store.save(run)
                finally:
                    self.active = None


def report_markdown(run):
    lines = [
        "# Development crew run", "", run["task"], "",
        f"- Mode: {run['mode']}", f"- Outcome: {run['status']}",
        f"- Started (UTC): {run['started_at']}",
        f"- Finished (UTC): {run['finished_at'] or 'In progress'}", "",
    ]
    if run["mode"] == "demo":
        lines.extend(["This run used scripted roles and real fixture checks.", ""])
    for stage in run["stages"]:
        lines.extend([
            f"## {stage['role']}", "",
            f"Status: {stage['status']} · Duration: {stage['elapsed_ms']} ms", "",
            stage["summary"] or "No report.", "",
        ])
    return "\n".join(lines)


def make_handler(dashboard):
    class Handler(BaseHTTPRequestHandler):
        def send_data(self, status, data, content_type, filename=None):
            self.send_response(status)
            self.send_header("Content-Type", content_type + "; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'self'; base-uri 'none'")
            if filename:
                self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.end_headers()
            self.wfile.write(data)

        def send_json(self, status, data):
            self.send_data(status, json.dumps(data).encode(), "application/json")

        def allowed_host(self):
            if not dashboard.live_runner:
                return True
            port = self.server.server_port
            allowed = self.headers.get("Host") in {f"127.0.0.1:{port}", f"localhost:{port}"}
            if not allowed:
                self.send_json(403, {"error": "Live mode is available on localhost only."})
            return allowed

        def do_GET(self):
            if not self.allowed_host():
                return
            path = urlsplit(self.path).path
            if path in ASSETS:
                name, content_type = ASSETS[path]
                self.send_data(200, (WEB / name).read_bytes(), content_type)
                return
            if path == "/api/runs":
                self.send_json(200, {
                    "runs": dashboard.store.history(),
                    "live_enabled": dashboard.live_runner is not None,
                })
                return
            match = RUN_ROUTE.fullmatch(path)
            run = dashboard.store.get(match[1]) if match else None
            if run is None:
                self.send_json(404, {"error": "Run not found."})
            elif match[2]:
                self.send_data(
                    200, report_markdown(run).encode(), "text/markdown",
                    f"crew-run-{run['id'][:8]}.md",
                )
            else:
                self.send_json(200, run)

        def do_POST(self):
            if not self.allowed_host():
                return
            if self.path != "/api/runs":
                self.send_json(404, {"error": "Endpoint not found."})
                return
            if self.headers.get("X-Crew-Request") != "dashboard":
                self.send_json(403, {"error": "Use the dashboard to start a run."})
                return
            if self.headers.get_content_type() != "application/json":
                self.send_json(415, {"error": "Send application/json."})
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 16000:
                    raise ValueError
                data = json.loads(self.rfile.read(length))
                if not isinstance(data, dict):
                    raise ValueError
            except ValueError:
                self.send_json(400, {"error": "Expected a JSON object under 16 KB."})
                return
            mode, scenario, task = data.get("mode"), data.get("scenario"), data.get("task", "")
            if mode == "demo":
                if not isinstance(scenario, str) or scenario not in SCENARIOS:
                    self.send_json(400, {"error": "Select a valid demo scenario."})
                    return
            elif mode == "live" and dashboard.live_runner:
                if not isinstance(task, str) or not 0 < len(task.strip()) <= 2000:
                    self.send_json(400, {"error": "Enter a task between 1 and 2,000 characters."})
                    return
            else:
                self.send_json(400, {"error": "This run mode is unavailable."})
                return

            run_id = dashboard.start(mode, scenario, task.strip() if mode == "live" else "")
            if run_id is None:
                self.send_json(409, {"error": "A run is already in progress."})
            else:
                self.send_json(202, {"id": run_id})

    return Handler


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=3000)
    parser.add_argument("--host", default="127.0.0.1", help="Listen address for demo mode")
    parser.add_argument("--data", type=Path, default=Path(".crew/runs.sqlite3"))
    parser.add_argument("--repo", type=Path, help="Enable live mode for this Git worktree")
    parser.add_argument("--model", help="Override the Codex model in live mode")
    args = parser.parse_args()

    live_runner = None
    if args.repo:
        if args.host != "127.0.0.1":
            parser.error("live mode requires the default localhost binding")
        codex = shutil.which("codex")
        repo = args.repo.resolve()
        if not codex or not repo.is_dir():
            parser.error("live mode requires Codex CLI and an existing target directory")
        check = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "--show-toplevel"],
            capture_output=True, text=True, check=False,
        )
        if check.returncode:
            parser.error("--repo must point to a Git worktree")
        repo = Path(check.stdout.strip())

        def live_runner(task, on_stage):
            return run_codex(task, repo, codex, args.model, on_stage)

    args.data.parent.mkdir(parents=True, exist_ok=True)
    with ThreadingHTTPServer((args.host, args.port), make_handler(Dashboard(RunStore(args.data), live_runner))) as server:
        print(f"Development crew dashboard at http://{args.host}:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
