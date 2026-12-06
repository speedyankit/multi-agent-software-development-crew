# Project guide

## Abstract

Software changes often require planning, implementation, testing, and review. This project implements a role-based workflow that gives each stage a distinct responsibility and records its decisions. The same orchestration engine supports scripted demonstrations and model-driven sessions. A browser dashboard tracks progress, saves stage evidence, and provides a downloadable trail for evaluation.

## Objectives

1. Convert a development request into explicit acceptance criteria.
2. Pass structured reports between independent agents.
3. Stop the workflow when a stage fails, blocks, or encounters an execution error.
4. Make both successful and failed runs reproducible and inspectable.
5. Provide a way to evaluate multi-agent performance against a single-agent baseline.

## Architecture

```mermaid
flowchart LR
    Browser -->|JSON API| Dashboard
    Dashboard --> History[(SQLite)]
    Dashboard --> Engine[Pipeline engine]
    CLI --> Engine
    Engine --> Plan[Planner]
    Plan --> Develop[Developer]
    Develop --> QA
    QA --> Verify[Verifier in managed live runs]
    Verify --> Review[Reviewer]
    Engine -->|Stage updates| Dashboard
    Engine --- Demo[Scripted fixture]
    Engine --- Live[Codex CLI or local model]
```

- `crew.py` defines roles, report validation, stage deadlines, handoffs, and the terminal CLI.
- `dashboard.py` serves the interface and JSON API, starts a single worker, and persists each stage transition.
- `managed.py` creates a detached worktree, runs the independent verification command, and exports the diff as a patch.
- `local_model.py` requests structured reports and text edits from a local coding model.
- `demo.py` exercises the pipeline using testable, deterministic changes to an isolated fixture.
- `web/` contains the browser UI. It polls the dashboard for progress and renders results as text.

A run begins with four pending agent stages. Managed live runs add an independent Verifier between QA and the Reviewer. The engine starts each stage and records its final status, summary, and duration. Only a passing result advances the pipeline. If the dashboard restarts during a run, it marks the unfinished run as interrupted. Existing reports remain available.

### API

| Method | Route | Response |
| --- | --- | --- |
| GET | `/api/runs` | Recent run summaries and live-mode availability |
| POST | `/api/runs` | Accepted run ID or validation/conflict response |
| GET | `/api/runs/{id}` | Run details and stage reports |
| GET | `/api/runs/{id}/report` | Downloadable Markdown report |
| GET | `/api/runs/{id}/patch` | Downloadable Git patch from a completed live run |

The dashboard is a single-user local application. In live mode, the operator selects the base repository and the verification command at startup. The web form only supplies the task. Each task runs in a fresh worktree and the finished run records its base commit. The run history contains task descriptions and model reports, so treat the SQLite file and exported reports as project data.

## Presentation walkthrough

1. Open the dashboard and run **Fix the shipping threshold**.
2. Open the QA stage and show the three tests for subtotals below, at, and above the threshold.
3. Run **Catch a shipping regression** and show the failing assertion at 4,999 cents. In this scenario, the reviewer remains pending because the QA gate stopped the run.
4. Reopen the first run from history and download its report.
5. Explain which responsibilities are enforced by code and which depend on judgment. Role order, deadlines, report validation, and the stop condition are enforced by the runner. The correctness of a live agent's conclusions depends on the evidence it produces.

## Evaluation protocol

Use the demo to establish the expected behavior of the software. Use a separate experiment to evaluate whether the crew improves the quality of model-generated changes.

1. Select several small, reproducible tasks from a project you can reset between runs. Include both bug fixes and features.
2. Write the acceptance criteria and prepare a fixed test suite before running either approach. Keep these evaluation tests separate from the files the agents edit.
3. For each task, run the crew and a baseline with one Codex session that receives the same original task. Use the same model and initial commit, record the allowed runtime, and use fresh working trees.
4. Run the fixed tests on both resulting changes. Record accepted tasks, test results, time, failure stage, and manual corrections. Repeat runs when your evaluation budget allows.
5. Summarize the trade-off between quality and runtime. Report how many tasks you tried and which findings were based on human review.

| Task | Model | Crew tests passed | Baseline tests passed | Crew time | Baseline time | Manual corrections |
| --- | --- | --- | --- | --- | --- | --- |
| Enter one row per trial | | | | | | |

The scripted demo validates application behavior. It supplies no measurements of live-agent effectiveness. The project saves wall-clock stage durations and evidence. Token usage and cost are outside the current reporting scope.
