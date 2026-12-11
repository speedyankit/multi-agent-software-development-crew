"""Build the CrewAI tasks and drive the bounded review loop."""

from dataclasses import dataclass
from importlib.resources import files
from typing import Literal

from crewai import Agent, BaseLLM, Crew, Process, Task
import yaml

from .tools import AgentTools, Workspace

MAX_ITERATIONS = 3
TASK_ROLES = {
    "plan_task": "architect",
    "implement_task": "developer",
    "test_task": "qa",
    "review_task": "reviewer",
}
ReviewStatus = Literal["APPROVED", "CHANGES_REQUESTED"]
REVIEW_HEADERS: dict[str, ReviewStatus] = {
    "Status: APPROVED": "APPROVED",
    "Status: CHANGES_REQUESTED": "CHANGES_REQUESTED",
}


@dataclass(frozen=True)
class RunResult:
    status: ReviewStatus
    iterations: int
    files: tuple[str, ...]


def load_config() -> tuple[dict, dict]:
    config = files("dev_crew").joinpath("config")
    agents = yaml.safe_load(config.joinpath("agents.yaml").read_text(encoding="utf-8"))
    tasks = yaml.safe_load(config.joinpath("tasks.yaml").read_text(encoding="utf-8"))
    if set(agents) != set(TASK_ROLES.values()) or set(tasks) != set(TASK_ROLES):
        raise ValueError("Agent and task configuration does not match the workflow.")
    for task, role in TASK_ROLES.items():
        if tasks[task]["agent"] != role:
            raise ValueError(f"{task} must be assigned to {role}.")
    return agents, tasks


def build_crew(capabilities: AgentTools, llm: BaseLLM, *, plan: bool) -> Crew:
    agents_config, tasks_config = load_config()
    roles = TASK_ROLES.items() if plan else list(TASK_ROLES.items())[1:]
    agents = []
    tasks = []

    def require_spec(_output):
        if "SPEC.md" not in capabilities.writes or not capabilities.workspace.read("SPEC.md").strip():
            raise RuntimeError("The Architect did not save a non-empty SPEC.md.")

    for name, role in roles:
        agent = Agent(
            **agents_config[role],
            llm=llm,
            tools=capabilities.for_role(role),
            allow_delegation=False,
            allow_code_execution=False,
            max_execution_time=240,
            max_retry_limit=0,
            cache=False,
            verbose=True,
        )
        tasks.append(Task(
            name=name,
            description=tasks_config[name]["description"],
            expected_output=tasks_config[name]["expected_output"],
            agent=agent,
            context=list(tasks),
            callback=require_spec if name == "plan_task" else None,
        ))
        agents.append(agent)

    return Crew(
        agents=agents, tasks=tasks, process=Process.sequential, memory=False,
        cache=False, tracing=False, verbose=True,
    )


def _read_review(capabilities: AgentTools, previous_writes: int) -> tuple[ReviewStatus, str]:
    if capabilities.writes.get("REVIEW.md", 0) <= previous_writes:
        raise RuntimeError("The Reviewer did not save a fresh REVIEW.md.")
    report = capabilities.workspace.read("REVIEW.md").lstrip()
    first_line, _, details = report.partition("\n")
    status = REVIEW_HEADERS.get(first_line.strip())
    if status is None or not details.strip():
        raise RuntimeError("REVIEW.md needs a valid first-line status and review details.")

    result = capabilities.test_result
    if result is not None and result.exit_code is None:
        raise RuntimeError("The isolated pytest runner failed. See TEST_RESULTS.md.")
    if status == "APPROVED" and (result is None or not result.passed):
        status = "CHANGES_REQUESTED"
        report = (
            "Status: CHANGES_REQUESTED\n\n"
            "## Verification gate\n"
            "Run pytest after the last test edit and resolve any failing tests. "
            "See TEST_RESULTS.md for recorded evidence.\n"
            f"{details}"
        )
        capabilities.workspace.write("REVIEW.md", report)
    return status, report


def run(workspace: Workspace, feature: str, llm: BaseLLM) -> RunResult:
    workspace.assert_fresh()
    capabilities = AgentTools(workspace)
    feedback = "No previous review."
    for iteration in range(1, MAX_ITERATIONS + 1):
        capabilities.reset_tests()
        previous_writes = capabilities.writes.get("REVIEW.md", 0)
        crew = build_crew(capabilities, llm, plan=iteration == 1)
        crew.kickoff(inputs={"feature": feature, "feedback": feedback})
        status, feedback = _read_review(capabilities, previous_writes)
        if status == "APPROVED":
            break
    artifacts = tuple(sorted({"TEST_RESULTS.md", *capabilities.writes}))
    return RunResult(status, iteration, artifacts)
