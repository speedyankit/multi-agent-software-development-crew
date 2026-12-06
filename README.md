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

## Build a project with live agents

The dashboard accepts a Git project with at least one commit and a verification command you choose. Each run starts from the project's current commit in its own detached worktree. After QA, the Verifier executes your command and records the exit code and output. The Reviewer receives this evidence only if the command passes. Download the patch from the dashboard to inspect or apply the proposed changes.

For the Codex provider, install and sign in to a recent [Codex CLI](https://developers.openai.com/codex/cli).

```sh
codex login status
python3 dashboard.py --repo ../your-project --verify "python3 -m unittest discover -v"
```

Open the dashboard, select **Live agents**, enter your task, and start the run. The live runner uses committed files from the selected project's `HEAD`. The original branch and uncommitted files remain untouched. Use the path shown under the completed run to try the generated code. Run verification in a trusted local environment because the configured command can execute generated project code.

The standalone CLI can still run directly against a working tree. It uses the four Codex reports.

```sh
python3 crew.py --repo ../your-project \
  "Add a --version flag that prints the package version and exits successfully. Add a regression test."
```

Each stage has a default limit of 300 seconds. Use `--model` to select the model and `--timeout` to change the stage limit. The CLI exits with `0` on success, `1` after a failed or blocked stage, `2` on a runner error or invalid input, and `130` when interrupted.

### Run live agents with a local model

Start an OpenAI-compatible chat-completions server on localhost that supports JSON Schema response formatting. For example, install [llama.cpp](https://github.com/ggml-org/llama.cpp) and run it with a coding model in GGUF format.

```sh
llama-server -m /path/to/coding-model.gguf --alias local-coder --host 127.0.0.1 --port 8800 -c 8192
```

In a second terminal, start the dashboard against the same worktree and verification command.

```sh
python3 dashboard.py --repo ../your-project --provider local --model local-coder \
  --verify "python3 -m unittest discover -v"
```

The local provider uses structured text edits on small repositories. It reads up to 18,000 characters of project files and supports targeted replacements that match exactly once as well as complete files. Its Developer can edit up to 12 text files per run. QA reviews coverage without editing files. The verifier executes the configured command separately. See the [expense tracker walkthrough](docs/expense-tracker.md) for a live example with independent acceptance checks.

## Design and verification

| Agent | Workspace access in live mode | Handoff |
| --- | --- | --- |
| Planner | Read-only | Implementation plan and acceptance criteria |
| Developer | Workspace write | Code changes and implementation notes |
| QA | Workspace write | Test coverage, test edits, and any checks the agent ran |
| Verifier (live dashboard) | Runs in the isolated worktree | Exit code and output from the operator’s verification command |
| Reviewer | Read-only | Findings and readiness for human review |

Both entry points use the same sequential pipeline. Each live session receives the task and earlier reports. A failure, blocked stage, or runtime error stops execution. The dashboard accepts one run at a time and displays the most recent 50 runs. Its default database is `.crew/runs.sqlite3`, and it saves live worktrees under `.crew/worktrees/`. Use separate `--data` paths for separate dashboard instances. Live mode binds to localhost.

```sh
python3 -m unittest discover -s tests -v
```

The suite exercises both demos, API validation, persistent history, model report parsing, safe edit paths, isolated Git worktrees, patch export, and real verifier commands. For architecture, a presentation walkthrough, and an evaluation protocol, see the [project guide](docs/project-guide.md).
