# Multi-Agent Software Development Crew

A final-year software engineering project that takes a development task through planning, implementation, testing, and review. The web dashboard shows each handoff, saves run history in SQLite, and exports reports for project evaluation.

![Development crew dashboard showing a passing QA run and a regression in the run history](docs/dashboard.png)

## Quick start

Requirements are Python 3.10+ and a modern web browser. The demo uses the Python standard library and runs offline.

```sh
git clone https://github.com/speedyankit/multi-agent-software-development-crew.git
cd multi-agent-software-development-crew
python3 dashboard.py
```

Open [http://127.0.0.1:3000](http://127.0.0.1:3000). Choose one of the two scenarios and select **Run demo**.

| Scenario | Expected result |
| --- | --- |
| Fix the shipping threshold | Three boundary tests pass, and the reviewer completes the workflow. |
| Catch a shipping regression | A test fails for orders just below the threshold, and the workflow stops at QA. |

Select any stage to inspect its report. Open a previous run from **Run history**, or select **Download report** after the run ends. Both scenarios use scripted roles and real tests on a temporary Python project. They require no Codex account and do not modify your repositories.

## Live agents

Install and sign in to a recent [Codex CLI](https://developers.openai.com/codex/cli). Use a Git worktree intended for the experiment.

```sh
codex login status
python3 dashboard.py --repo ../your-project
```

Open the dashboard and select **Live Codex agents**. The Developer and QA write changes directly to the configured working tree. Inspect `git status --short` and `git diff` before committing.

The CLI also works independently of the dashboard.

```sh
python3 crew.py --repo ../your-project \
  "Add a --version flag that prints the package version and exits successfully. Add a regression test."
```

Each stage has a default limit of 300 seconds. Use `--model` on either entry point to select a Codex model, and `--timeout` on the CLI to change the stage limit. The CLI exits with `0` on success, `1` after a failed or blocked stage, `2` on a runner error or invalid input, and `130` when interrupted.

## Design and verification

| Agent | Workspace access in live mode | Handoff |
| --- | --- | --- |
| Planner | Read-only | Implementation plan and acceptance criteria |
| Developer | Workspace write | Code changes and implementation notes |
| QA | Workspace write | Test commands, outcomes, and coverage gaps |
| Reviewer | Read-only | Findings and readiness for human review |

Both entry points use the same sequential pipeline. Each live session receives the task and earlier reports. A failure, blocked stage, or runtime error stops execution. The dashboard accepts one run at a time and displays the most recent 50 runs. Its default database is `.crew/runs.sqlite3`. Use a separate `--data` file for each running dashboard instance. Live mode binds to localhost.

```sh
python3 -m unittest discover -s tests -v
```

The suite exercises the demo checks, API, persistent history, failure handling, and live runner command construction using a simulated Codex process. For architecture, a presentation walkthrough, and an evaluation protocol, see the [project guide](docs/project-guide.md).
