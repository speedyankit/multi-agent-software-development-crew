# Multi Agent Software Development Crew

Run a feature or bug fix through four independent Codex agents in a Git worktree. Each agent receives the original task and the preceding agents’ reports.

| Agent | Workspace access | Handoff |
| --- | --- | --- |
| Planner | Read-only | Implementation plan and acceptance criteria |
| Developer | Read and write | Code changes and implementation notes |
| QA | Read and write | Regression tests as needed, commands run, and results |
| Reviewer | Read-only | Findings and a decision on readiness for human review |

## Requirements

- Python 3.10 or later
- A recent [Codex CLI](https://developers.openai.com/codex/cli) on your `PATH` and signed in. Check with `codex login status`.
- A local Git worktree for the project you want the crew to modify

The runner uses the Python standard library.

## Run the crew

```sh
git clone https://github.com/speedyankit/multi-agent-software-development-crew.git
cd multi-agent-software-development-crew
python3 crew.py --repo ../your-project \
  "Add a --version flag. It should print the package version, exit successfully, and have a regression test."
```

`--repo` defaults to your current directory. Use `--model` to override the model selected by your Codex configuration.

Run on a dedicated branch or worktree when possible. The developer and QA agents edit the selected working tree directly. The runner halts at the first failed or blocked stage and leaves edits in place so you can inspect and correct them. Review the outputs with `git status --short` and `git diff` before committing. The QA and review decisions are model reports. Check their evidence before merging.

Exit codes are `0` when all stages pass, `1` when a stage fails or is blocked, `2` for invalid input or a runner error, and `130` when interrupted.

## Test the runner

```sh
python3 -m unittest discover -s tests -v
```

The tests simulate Codex responses and verify role order, handoffs, workspace modes, and failure handling. They run offline.
