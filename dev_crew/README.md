# Multi-Agent Software Development Crew

A sequential CrewAI workflow that turns a feature request into Python code, verification evidence, and a review. Each run writes its artifacts to an operator-selected workspace.

## Setup

Use Linux, Python 3.11–3.13, and a local Docker daemon with Linux containers. CrewAI initialization needs a writable user data directory. Run these commands from the `dev_crew/` project directory.

```sh
uv sync --locked --extra dev
cp .env.example .env
docker build -f Dockerfile.qa -t dev-crew-pytest:3.12 .
```

For pip, create and activate a virtual environment, then run `python -m pip install -e '.[dev]'` in place of the `uv sync` command. Set `OPENAI_API_KEY` in the shell or in `.env`. The default model is `gpt-4o`. Live runs require access to OpenAI's API and send the feature prompt and agent-selected workspace content to the configured provider.

If your managed environment uses an HTTPS proxy with a private CA, pass its trusted CA bundle as a BuildKit secret. For example, in a managed Linux environment that provides the CA in its system trust bundle, use:

```sh
docker build --secret id=pip_ca,src=/etc/ssl/certs/ca-certificates.crt \
  -f Dockerfile.qa -t dev-crew-pytest:3.12 .
```

## Run the crew

```sh
uv run --locked python -m dev_crew.main "Build a CLI expense tracker with JSON persistence"
uv run --locked dev-crew --workspace workspace/next-run "Build a CLI that validates CSV row lengths"
```

You can also run `python -m dev_crew.main` from an activated environment. Omitting the feature uses the expense tracker sample. The default output directory is `./workspace/`. Use a fresh `--workspace` for each subsequent run to preserve earlier artifacts.

| Stage | Artifact or evidence |
| --- | --- |
| Architect | Writes the plan and acceptance criteria to `SPEC.md`. |
| Developer | Reads the spec and writes application code under `src/`. |
| QA Engineer | Writes unit tests under `tests/` and runs pytest. The runner records `TEST_RESULTS.md`. |
| Code Reviewer | Reads the workspace and writes the verdict, findings, and evidence to `REVIEW.md`. |

After a change request, the previous review is supplied to the Developer and the last three stages repeat. There are at most three implementation rounds, including the first. Approval requires a fresh review and a successful isolated pytest run with at least one passing test after the last test edit. The CLI prints the verdict and artifact paths. Exit codes are `0` for approval, `1` for unresolved changes, `2` for invalid input or an execution error, and `130` for interruption.

## Tool and test boundaries

Agents can list and read regular UTF-8 workspace files. Each role's write tool enforces the location in the table. The tools reject traversal, symlinks, hard-linked files, and special files. Keep credentials and other sensitive data outside the workspace. A workspace lock prevents simultaneous runs against the same directory.

Only QA can invoke the fixed pytest command. It runs as an unprivileged user in a network-disabled Docker container with a read-only snapshot of `src/` and `tests/`, a temporary writable directory, and limits on time, memory, processes, and output. Generated applications should use the Python standard library. Tests can use pytest and its standard fixtures. Customize the trusted QA image yourself if a project needs additional dependencies. Review generated code before running it in a different environment.

## Verification

```sh
uv run --locked --extra dev pytest
DEV_CREW_DOCKER_TEST=1 uv run --locked --extra dev pytest
```

The first command validates packaged YAML, CrewAI task and tool wiring, sandbox paths, and the feedback loop with scripted agent responses. The second also executes real passing and failing tests through the Docker runner. Neither command needs an API key.
