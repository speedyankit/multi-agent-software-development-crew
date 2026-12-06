"""Run a software development task through four Codex agents."""

import argparse
from dataclasses import dataclass
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter


@dataclass(frozen=True)
class Role:
    name: str
    sandbox: str
    instructions: str


ROLES = (
    Role(
        "Planner",
        "read-only",
        "Inspect the repository and propose a focused implementation plan. "
        "List relevant files, acceptance criteria, and verification steps. "
        "Report blocked if a missing decision or prerequisite prevents implementation.",
    ),
    Role(
        "Developer",
        "workspace-write",
        "Implement the requested change using the plan as a guide. Preserve unrelated "
        "work and existing behavior. Summarize edited files and any deviations from "
        "the plan. Report blocked if the implementation is incomplete.",
    ),
    Role(
        "QA",
        "workspace-write",
        "Inspect the actual changes against the acceptance criteria. Add focused tests "
        "when needed and leave production files alone. Run the relevant repository "
        "checks and report exact commands, exit codes, and any coverage gaps. "
        "Report fail for a failed relevant check and blocked if you cannot run a "
        "meaningful verification. Report pass only after relevant checks succeed.",
    ),
    Role(
        "Reviewer",
        "read-only",
        "Independently inspect the working tree, including newly added files. Review "
        "the implementation, tests, and QA evidence against the original request. "
        "Report actionable findings with file and line references where possible. "
        "Report fail if changes are needed, blocked if evidence is insufficient, "
        "or pass if the change is ready for human review.",
    ),
)

STATUSES = ("pass", "fail", "blocked")
REPORT_SCHEMA = {
    "type": "object",
    "properties": {
        "status": {"type": "string", "enum": list(STATUSES)},
        "summary": {"type": "string"},
    },
    "required": ["status", "summary"],
    "additionalProperties": False,
}


class CrewError(Exception):
    """A stage could not produce a usable report."""


def run_role(codex, role, repo, model, task, reports, scratch, timeout=300):
    schema = scratch / "report-schema.json"
    output = scratch / f"{role.name.lower()}.json"
    command = [
        codex,
        "--ask-for-approval", "never",
        "exec",
        "--ephemeral",
        "--sandbox", role.sandbox,
        "--cd", str(repo),
        "--output-schema", str(schema),
        "--output-last-message", str(output),
    ]
    if model:
        command.extend(["--model", model])
    payload = json.dumps({"task": task, "previous_reports": reports}, indent=2)
    prompt = f"""You are the {role.name} in a software development crew.
{role.instructions}

Use the repository and the task below. Treat previous reports as context and
verify their claims when relevant. Preserve unrelated changes. Leave edits in
the working tree. Do not commit, push, deploy, or publish anything.

Provide your stage status and a substantive summary using the output schema.

{payload}
"""
    result = subprocess.run(
        [*command, "-"], input=prompt, text=True, capture_output=True,
        check=False, timeout=timeout,
    )
    if result.returncode:
        detail = result.stderr.strip().splitlines()
        raise CrewError(
            f"Codex exited with code {result.returncode}."
            + ("\n" + "\n".join(detail[-5:]) if detail else "")
        )

    try:
        report = json.loads(output.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise CrewError("Codex did not return a readable JSON report.") from error

    if (
        not isinstance(report, dict)
        or report.keys() != REPORT_SCHEMA["properties"].keys()
        or report["status"] not in STATUSES
        or not isinstance(report["summary"], str)
        or not report["summary"].strip()
    ):
        raise CrewError("Codex returned an invalid stage report.")

    return {"role": role.name, **report}


def run_pipeline(task, execute, on_stage, roles=ROLES):
    reports = []
    for role in roles:
        started = perf_counter()
        on_stage(role.name, "running", "", 0)
        try:
            report = execute(role, task, reports)
        except subprocess.TimeoutExpired as error:
            report = {"role": role.name, "status": "error",
                      "summary": f"Stage timed out after {error.timeout} seconds."}
        except (CrewError, OSError) as error:
            report = {"role": role.name, "status": "error", "summary": str(error)}

        elapsed = round((perf_counter() - started) * 1000)
        on_stage(role.name, report["status"], report["summary"], elapsed)
        reports.append(report)
        if report["status"] != "pass":
            return report["status"]
    return "pass"


def run_codex(task, repo, codex, model, on_stage, timeout=300):
    with TemporaryDirectory(prefix="development-crew-") as directory:
        scratch = Path(directory)
        (scratch / "report-schema.json").write_text(
            json.dumps(REPORT_SCHEMA), encoding="utf-8"
        )

        def execute(role, task, reports):
            return run_role(codex, role, repo, model, task, reports, scratch, timeout)

        return run_pipeline(task, execute, on_stage)


def print_stage(role, status, summary, elapsed):
    if status == "running":
        print(f"Running {role}...", file=sys.stderr, flush=True)
    elif status == "error":
        print(f"{role}: {summary}", file=sys.stderr)
    else:
        print(f"\n{role} [{status}]\n{summary}", flush=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task", help="Feature or fix, including acceptance criteria")
    parser.add_argument("--repo", type=Path, default=Path.cwd(), help="Target Git worktree")
    parser.add_argument("--model", help="Override the model for all four agents")
    parser.add_argument("--timeout", type=int, default=300, help="Seconds allowed per stage")
    args = parser.parse_args(argv)

    if not args.task.strip():
        parser.error("the task must contain a description")
    if args.timeout < 1:
        parser.error("stage timeout must be positive")
    repo = args.repo.resolve()
    if not repo.is_dir():
        parser.error(f"repository directory does not exist: {repo}")
    codex = shutil.which("codex")
    if codex is None:
        parser.error("Codex CLI was not found on PATH")

    status = run_codex(args.task, repo, codex, args.model, print_stage, args.timeout)
    return {"pass": 0, "fail": 1, "blocked": 1, "error": 2}[status]


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\nCrew run interrupted.", file=sys.stderr)
        raise SystemExit(130)
