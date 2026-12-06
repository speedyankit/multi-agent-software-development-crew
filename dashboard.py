"""Serve the development crew dashboard with a SQLite run history."""

import argparse
from contextlib import closing
from datetime import datetime, timezone
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import shlex
import shutil
import sqlite3
import subprocess
from threading import Lock, Thread
from urllib.parse import urlsplit
from uuid import uuid4

from crew import CrewError, ROLES
from demo import SCENARIOS, TASK, run_demo
from managed import LIVE_ROLES, git, run_managed

WEB = Path(__file__).with_name("web")
ASSETS = {
    "/": ("index.html", "text/html"),
    "/style.css": ("style.css", "text/css"),
    "/app.js": ("app.js", "text/javascript"),
}
RUN_ROUTE = re.compile(r"/api/runs/([0-9a-f]{32})(/report|/patch)?")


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
            {key: value for key, value in json.loads(row[0]).items() if key not in {"stages", "patch"}}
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
                    for role in (LIVE_ROLES if mode == "live" else ROLES)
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

        def artifact(**fields):
            run.update(fields)
            self.store.save(run)

        try:
            if run["mode"] == "demo":
                run["status"] = run_demo(run["scenario"], on_stage)
            else:
                run["status"] = self.live_runner(run["task"], on_stage, artifact, run["id"])
        except (CrewError, OSError, subprocess.SubprocessError) as error:
            run["status"] = "error"
            run["error"] = str(error)
            for stage in stages.values():
                if stage["status"] == "running":
                    stage.update(status="error", summary=str(error))
        except Exception:
            run["status"] = "error"
            run["error"] = "The dashboard could not complete this run."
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
    else:
        if run.get("base"):
            lines.extend([f"- Base commit: `{run['base']}`",
                          f"- Saved worktree: `{run['worktree']}`", ""])
        if run.get("error"):
            lines.extend([run["error"], ""])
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
            elif match[2] == "/report":
                self.send_data(
                    200, report_markdown(run).encode(), "text/markdown",
                    f"crew-run-{run['id'][:8]}.md",
                )
            elif match[2] == "/patch":
                if not run.get("patch") or not run.get("finished_at"):
                    self.send_json(404, {"error": "A downloadable patch is unavailable."})
                    return
                self.send_data(
                    200, run["patch"].encode("utf-8", errors="surrogateescape"), "text/plain",
                    f"crew-run-{run['id'][:8]}.patch",
                )
            else:
                self.send_json(200, {
                    **{key: value for key, value in run.items() if key != "patch"},
                    "has_patch": bool(run.get("patch")),
                })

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
    parser.add_argument("--model", help="Select a Codex or local model")
    parser.add_argument("--provider", choices=("codex", "local"), default="codex")
    parser.add_argument("--local-url", default="http://127.0.0.1:8800")
    parser.add_argument("--verify", help="Trusted command to run after QA, for example 'python3 -m unittest discover -v'")
    parser.add_argument("--worktrees", type=Path, help="Directory for saved live worktrees")
    parser.add_argument("--timeout", type=int, default=300, help="Seconds allowed per agent or verifier")
    args = parser.parse_args()

    live_runner = None
    if args.repo:
        if args.host != "127.0.0.1":
            parser.error("live mode requires the default localhost binding")
        try:
            command = shlex.split(args.verify or "", posix=True)
        except ValueError as error:
            parser.error(f"invalid verification command: {error}")
        if not command or args.timeout < 1:
            parser.error("live mode requires --verify and a positive --timeout")
        try:
            repo = Path(git(args.repo.resolve(), "rev-parse", "--show-toplevel").decode().strip())
            git(repo, "rev-parse", "--verify", "HEAD^{commit}")
        except (CrewError, OSError, subprocess.SubprocessError):
            parser.error("--repo must point to a Git worktree with at least one commit")
        codex = local_url = None
        if args.provider == "codex":
            codex = shutil.which("codex")
            if not codex:
                parser.error("Codex CLI was not found on PATH")
        else:
            try:
                local = urlsplit(args.local_url)
                suitable = (
                    local.scheme == "http" and local.hostname in {"127.0.0.1", "localhost", "::1"}
                    and local.username is None and not local.query and not local.fragment
                    and local.path in {"", "/"} and local.port is not None
                )
            except ValueError:
                suitable = False
            if not suitable or not args.model:
                parser.error("the local provider requires --model and an HTTP loopback --local-url with a port")
            local_url = args.local_url
        worktrees = (args.worktrees or args.data.parent / "worktrees").resolve()
        live_runner = partial(
            run_managed, repo=repo, worktrees=worktrees, command=command, timeout=args.timeout,
            model=args.model, codex=codex, local_url=local_url,
        )

    args.data.parent.mkdir(parents=True, exist_ok=True)
    with ThreadingHTTPServer((args.host, args.port), make_handler(Dashboard(RunStore(args.data), live_runner))) as server:
        print(f"Development crew dashboard at http://{args.host}:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
