# Multi-Agent Software Development Crew

A Python and CrewAI project that turns a feature request into a specification, source code, tests, and a review. The CLI runs on Linux and Windows. Both versions use an isolated Linux Docker container to test generated code.

## Prerequisites

- Git and Python 3.12 are recommended for the walkthrough. The package supports Python 3.11–3.13.
- Install [uv](https://docs.astral.sh/uv/getting-started/installation/) or use the pip commands below.
- For a live run, start [Docker Engine](https://docs.docker.com/engine/install/) on Linux or [Docker Desktop](https://docs.docker.com/desktop/setup/install/windows-install/) on Windows. On Windows, use the WSL 2 backend with **Linux containers** and keep the project on a local NTFS drive. Run the Python commands from PowerShell.
- Live runs require an OpenAI API key with access to the selected model. The offline verification suite needs no API key.

Clone the repository and enter the project folder:

```text
git clone https://github.com/speedyankit/multi-agent-software-development-crew.git
cd multi-agent-software-development-crew/dev_crew
```

All commands below run from the `dev_crew/` project folder.

## Linux setup and run

```bash
uv sync --locked --python 3.12 --extra dev
cp -n .env.example .env
docker info --format '{{.OSType}}'
docker build -f Dockerfile.qa -t dev-crew-pytest:3.12 .
```

The Docker command should print `linux`. Open `.env` and set `OPENAI_API_KEY` privately. Leave `OPENAI_MODEL_NAME=gpt-4o` or set a model your key can access. Then run:

```bash
uv run --locked python -m dev_crew.main --workspace workspace/expense-demo "Build a CLI expense tracker with JSON persistence. Add add, list, and total commands. Reject zero or negative amounts, store money as integer cents, and cover persistence with tests."
```

## Windows setup and run

In PowerShell:

```powershell
uv sync --locked --python 3.12 --extra dev
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
docker info --format '{{.OSType}}'
docker build -f Dockerfile.qa -t dev-crew-pytest:3.12 .
notepad .env
```

The Docker command should print `linux`. Set `OPENAI_API_KEY` privately in `.env`, save it, then run:

```powershell
uv run --locked python -m dev_crew.main --workspace workspace/expense-demo "Build a CLI expense tracker with JSON persistence. Add add, list, and total commands. Reject zero or negative amounts, store money as integer cents, and cover persistence with tests."
```

You can omit the feature argument to run the built-in expense tracker sample. If you also omit `--workspace`, the CLI writes to `./workspace/`. Pick a fresh output path for each run, such as `workspace/expense-demo-2`.

### Run with pip

Use these commands in place of the uv install and launch steps. Set up Docker and `.env` as shown for your platform.

**Linux**

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -e '.[dev]'
.venv/bin/python -m dev_crew.main --workspace workspace/expense-demo
```

**Windows PowerShell**

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m dev_crew.main --workspace workspace/expense-demo
```

## Architecture and output

```mermaid
flowchart LR
    Request[Feature request] --> Architect
    Architect -->|SPEC.md| Developer
    Developer -->|src/| QA
    QA -->|tests/ and TEST_RESULTS.md| Reviewer
    Reviewer -->|Changes requested, up to three implementation rounds| Developer
    Reviewer -->|REVIEW.md| Verdict[Final verdict]
```

| Stage | Artifact and permissions |
| --- | --- |
| Architect | Can read workspace files and write only `SPEC.md`, which contains the design, file plan, and acceptance criteria. |
| Developer | Can read workspace files and write implementation files only under `src/`. |
| QA Engineer | Can read workspace files, write tests only under `tests/`, and run the fixed pytest command. The runner records `TEST_RESULTS.md`. |
| Code Reviewer | Can read workspace files and write only `REVIEW.md`, which records the verdict, findings, and evidence. |

A change request sends the prior review to the Developer, then repeats implementation, testing, and review. The workflow allows three implementation rounds total. Approval requires a fresh review and at least one passing test in a successful isolated pytest run after the last test edit. The CLI lists the generated files and final verdict. Exit codes are `0` for approval, `1` for unresolved changes, `2` for invalid input or an execution error, and `130` for interruption.

### Tool boundaries

Tools reject traversal, symlinks, hard-linked files, and special files. Windows tools also reject junctions, other reparse points, device names, and alternate data streams. A workspace lock prevents two crew runs from writing to the same directory. Keep credentials and other sensitive data outside the workspace. Live runs send the feature and agent-selected workspace content to the configured model provider.

The QA container runs as an unprivileged user with network access disabled, a read-only snapshot of `src/` and `tests/`, a temporary writable directory, and limits on time, memory, processes, and output. Generated applications should use the Python standard library. Tests can use pytest and its standard fixtures. Additional dependencies require an operator-built QA image. Review generated code before running it outside the QA container.

## College demo and verification

Run the offline suite on either platform:

```text
uv run --locked --extra dev pytest -q
```

The suite verifies task order, revision feedback, the iteration cap, role permissions, filesystem restrictions, and the CLI summary with scripted agent responses. GitHub Actions runs these checks on Linux and Windows.

To also run the isolated QA integration test, build the Docker image first. No API key is needed.

**Linux**

```bash
DEV_CREW_DOCKER_TEST=1 uv run --locked --extra dev pytest -q
```

**Windows PowerShell**

```powershell
$env:DEV_CREW_DOCKER_TEST = "1"
uv run --locked --extra dev pytest -q
Remove-Item Env:DEV_CREW_DOCKER_TEST
```

For a live presentation, run the expense tracker prompt, then open the artifacts in this order:

1. **`SPEC.md`** to show the requirements and how the Architect made them testable.
2. **`src/` and `tests/`** to show the implementation and tests for persistence, input validation, and totals.
3. **`TEST_RESULTS.md`** to show the actual pytest output and exit code.
4. **`REVIEW.md`** to show the final decision and evidence. Use the reported verdict, even if it is `CHANGES_REQUESTED`.

If you are presenting without an API key, show the offline results first and use the optional Docker test to demonstrate how the system handles a passing test, a failing test, and a run with only skipped tests.

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| Docker is unavailable or reports a non-Linux engine | Start Docker. On Windows, switch Docker Desktop to Linux containers. |
| The QA image is unavailable | Run `docker build -f Dockerfile.qa -t dev-crew-pytest:3.12 .` from `dev_crew/` with the same local Docker context used by the CLI. |
| Docker cannot mount the QA snapshot on Windows | Confirm Docker Desktop can access your Windows temporary directory and that the selected Docker context is local. |
| Workspace already has run artifacts | Pick a new `--workspace` path to retain the previous run. |
| OpenAI returns an authentication, model, or quota error | Verify the key, model access, project quota, and access to `api.openai.com`. |
| The Docker build reports a certificate trust error behind a managed proxy | Supply your trusted PEM CA bundle with `--secret "id=pip_ca,src=PATH_TO_CA_BUNDLE"` on the Docker build command. |
