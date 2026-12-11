"""Verify configuration and workflow without live model calls."""

import csv
import os
import subprocess
import sys
from time import monotonic

import pytest

# Disable CrewAI's first-run tracing prompt while importing its event listeners.
os.environ.setdefault("CREWAI_TESTING", "true")

from dev_crew import crew, main, tools


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.setenv("CREWAI_STORAGE_DIR", str(tmp_path / "crewai-state"))
    with tools.Workspace(tmp_path / "workspace") as area:
        yield area


@pytest.fixture
def offline_model(monkeypatch):
    from crewai import LLM

    model = LLM(model="openai/gpt-4o", api_key="offline-placeholder", timeout=1)
    monkeypatch.setattr(type(model), "call", lambda *_a, **_kw: pytest.fail("Unexpected LLM call"))
    return model


def invoke(agent_tools, name, **kwargs):
    tool = next(tool for tool in agent_tools if tool.name == name)
    return tool._run(**kwargs)


def test_yaml_and_wiring(workspace, offline_model):
    agents, tasks = crew.load_config()
    assert set(agents) == {"architect", "developer", "qa", "reviewer"}
    assert set(tasks) == set(crew.TASK_ROLES)
    capabilities = tools.AgentTools(workspace)
    kickoff = crew.build_crew(capabilities, offline_model, plan=True)
    assert kickoff.process == crew.Process.sequential
    assert [task.name for task in kickoff.tasks] == list(crew.TASK_ROLES)
    for index, task in enumerate(kickoff.tasks):
        agent = task.agent
        names = {"list_workspace", "read_workspace_file", "write_workspace_file"}
        if task.name == "test_task":
            names.add("run_workspace_pytest")
        assert {tool.name for tool in agent.tools} == names
        assert task.context == kickoff.tasks[:index]
        assert agent.role == agents[tasks[task.name]["agent"]]["role"]
        assert agent.verbose and agent.max_iter > 0 and agent.max_execution_time > 0
        assert not agent.allow_delegation and not agent.allow_code_execution

    revision = crew.build_crew(capabilities, offline_model, plan=False)
    assert [task.name for task in revision.tasks] == list(crew.TASK_ROLES)[1:]


@pytest.mark.parametrize(
    "path",
    [
        "../private.txt", "/private.txt", "src/../../private.txt",
        "src//main.py", "src/./main.py", r"src\..\private.txt",
        "C:/private.txt", r"\\server\share\file.py", "src/main.py:secret",
        "src/main.py ", "src/main.py.", "src/CON.py", "src/COM¹.txt",
        "src/LPT1", ".dev-crew.lock",
    ],
)
def test_traversal_rejected(workspace, path):
    for operation in (workspace.read, workspace.entries):
        with pytest.raises(ValueError):
            operation(path)
    with pytest.raises(ValueError):
        workspace.write(path, "overwritten")


def assert_links_blocked(workspace, outside, paths):
    for path in paths:
        with pytest.raises((OSError, ValueError)):
            workspace.read(path)
        with pytest.raises((OSError, ValueError)):
            workspace.write(path, "overwritten")
    assert workspace.entries() == []
    assert outside.read_text() == "private"


def test_hardlinks_are_blocked(workspace, tmp_path):
    outside = tmp_path / "private.txt"
    outside.write_text("private")
    os.link(outside, workspace.path / "hard-link")
    assert_links_blocked(workspace, outside, ["hard-link"])


@pytest.mark.skipif(os.name == "nt", reason="POSIX symlink and FIFO checks")
def test_symlinks_and_nonregular_files_are_blocked(workspace, tmp_path):
    outside = tmp_path / "private.txt"
    outside.write_text("private")
    (workspace.path / "linked-dir").symlink_to(tmp_path, target_is_directory=True)
    (workspace.path / "linked-file").symlink_to(outside)
    os.mkfifo(workspace.path / "fifo")
    assert_links_blocked(workspace, outside, ["linked-dir/private.txt", "linked-file", "fifo"])


@pytest.mark.skipif(os.name != "nt", reason="Windows NTFS junction check")
def test_junction_is_blocked(workspace, tmp_path):
    outside = tmp_path / "private.txt"
    outside.write_text("private")
    link = workspace.path / "linked-dir"
    subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", str(link), str(tmp_path)], check=True)
    try:
        assert_links_blocked(workspace, outside, ["linked-dir/private.txt"])
        with pytest.raises((OSError, ValueError)):
            workspace.entries("linked-dir")
        with pytest.raises((OSError, ValueError)), tools.Workspace(link):
            pytest.fail("Workspace unexpectedly followed a junction")
    finally:
        link.rmdir()


@pytest.mark.skipif(os.name != "nt", reason="Windows directory handle sharing check")
def test_windows_holds_parent_directory_in_place(workspace):
    workspace.write("src/nested/example.py", "value = 1")
    parent = workspace.path / "src" / "nested"
    with workspace._directory(("src", "nested")):
        with pytest.raises(PermissionError):
            parent.rename(parent.with_name("moved"))
    assert workspace.read("src/nested/example.py") == "value = 1"


def test_portable_names_write_and_replace(workspace):
    name = "src/my package/expenses.py"
    workspace.write(name, "old")
    workspace.write(name, "new")
    assert workspace.read(name) == "new"
    workspace.write("TEST_RESULTS.md", "first")
    workspace.write("TEST_RESULTS.md", "updated")
    assert workspace.read("TEST_RESULTS.md") == "updated"
    assert set(workspace.files()) == {"TEST_RESULTS.md", name}


def test_subprocess_output_and_mount_argument(tmp_path):
    with subprocess.Popen(
        [sys.executable, "-c", "print('hello')"], stdout=subprocess.PIPE,
    ) as process:
        assert tools._bounded_output(process, monotonic() + 10).strip() == b"hello"
    snapshot = tmp_path / "path with spaces, and comma"
    command = tools._docker_command("test-container", snapshot)
    parts, = csv.reader([command[command.index("--mount") + 1]])
    assert parts == ["type=bind", f"source={snapshot}", "target=/workspace", "readonly"]


def test_subprocess_output_limit(monkeypatch):
    monkeypatch.setattr(tools, "QA_OUTPUT_LIMIT", 8)
    with subprocess.Popen(
        [sys.executable, "-c", "print('too much output')"], stdout=subprocess.PIPE,
    ) as process:
        with pytest.raises(RuntimeError, match="output limit"):
            tools._bounded_output(process, monotonic() + 10)


def test_subprocess_output_timeout():
    with subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"], stdout=subprocess.PIPE,
    ) as process:
        try:
            with pytest.raises(TimeoutError):
                tools._bounded_output(process, monotonic() + 0.1)
        finally:
            process.kill()


def test_workspace_lock_and_existing_artifacts(workspace):
    with pytest.raises(BlockingIOError), tools.Workspace(workspace.path):
        pytest.fail("The second workspace lock unexpectedly succeeded")
    workspace.assert_fresh()
    workspace.write("spec.md", "Keep this spec.")
    with pytest.raises(ValueError, match="already has run artifacts"):
        workspace.assert_fresh()
    assert workspace.read("spec.md") == "Keep this spec."


@pytest.mark.parametrize(
    ("role", "allowed", "blocked"),
    [
        ("architect", "SPEC.md", ["REVIEW.md", "src/main.py", "SPEC.md/extra"]),
        ("developer", "src/main.py", ["SPEC.md", "tests/test_main.py", "src-copy/main.py"]),
        ("qa", "tests/test_main.py", ["src/main.py", "TEST_RESULTS.md", "REVIEW.md"]),
        ("reviewer", "REVIEW.md", ["SPEC.md", "src/main.py", "tests/test_main.py"]),
    ],
)
def test_role_write_boundaries(workspace, role, allowed, blocked):
    toolkit = tools.AgentTools(workspace).for_role(role)
    invoke(toolkit, "write_workspace_file", path=allowed, content="evidence")
    assert invoke(toolkit, "read_workspace_file", path=allowed) == "evidence"
    for path in blocked:
        with pytest.raises(ValueError):
            invoke(toolkit, "write_workspace_file", path=path, content="blocked")


def dry_run(monkeypatch, reviews, *, pytest_exit=0, modify_after_test=False):
    calls = []
    queue = iter(reviews)
    monkeypatch.setattr(tools, "run_pytest", lambda _: tools.TestResult(pytest_exit, "1 passed in 0.02s"))

    def perform(agent, task, *args, **kwargs):
        calls.append((task.name, task.description))
        write = "write_workspace_file"
        if task.name == "plan_task":
            invoke(agent.tools, write, path="SPEC.md", content="# Plan\nReturn 42.")
        elif task.name == "implement_task":
            invoke(agent.tools, write, path="src/example.py", content="value = 42\n")
        elif task.name == "test_task":
            invoke(agent.tools, write, path="tests/test_example.py", content="def test_value(): pass")
            invoke(agent.tools, "run_workspace_pytest")
            if modify_after_test:
                invoke(agent.tools, write, path="tests/test_example.py", content="# modified")
        elif (review := next(queue)) is not None:
            invoke(agent.tools, write, path="REVIEW.md", content=review)
        return "Dry-run agent task completed."

    monkeypatch.setattr(crew.Agent, "execute_task", perform)
    return calls


APPROVAL = "Status: APPROVED\n\n## Evidence\nAll criteria verified."
REQUEST = "Status: CHANGES_REQUESTED\n\n## Findings\nAdd an input boundary check."


def test_dry_run_retries_with_feedback(workspace, offline_model, monkeypatch):
    calls = dry_run(monkeypatch, [REQUEST, APPROVAL])
    result = crew.run(workspace, "Build an example.", offline_model)
    assert result.status == "APPROVED" and result.iterations == 2
    names = list(crew.TASK_ROLES)
    assert [name for name, _ in calls] == names + names[1:]
    assert "Add an input boundary check." in calls[4][1]
    assert result.files == (
        "REVIEW.md", "SPEC.md", "TEST_RESULTS.md", "src/example.py", "tests/test_example.py",
    )


@pytest.mark.parametrize(("exit_code", "edit_after"), [(1, False), (5, False), (0, True)])
def test_gate_rejects_failure_empty_collection_or_stale_pass(
    workspace, offline_model, monkeypatch, exit_code, edit_after,
):
    calls = dry_run(
        monkeypatch, [APPROVAL] * 3, pytest_exit=exit_code, modify_after_test=edit_after,
    )
    result = crew.run(workspace, "Build an example.", offline_model)
    assert result.status == "CHANGES_REQUESTED"
    assert result.iterations == crew.MAX_ITERATIONS == 3
    assert sum(name == "review_task" for name, _ in calls) == 3
    assert workspace.read("REVIEW.md").startswith("Status: CHANGES_REQUESTED")
    assert "Verification gate" in calls[-3][1]


@pytest.mark.parametrize(
    ("reviews", "error"),
    [([REQUEST, None], "fresh REVIEW"), (["APPROVED"], "valid first-line")],
)
def test_requires_a_fresh_structured_review(workspace, offline_model, monkeypatch, reviews, error):
    dry_run(monkeypatch, reviews)
    with pytest.raises(RuntimeError, match=error):
        crew.run(workspace, "Build an example.", offline_model)


def test_cli_uses_sample_and_prints_artifacts(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OPENAI_API_KEY", "offline-placeholder")
    monkeypatch.setattr(tools, "require_qa_image", lambda: None)

    def run_stub(workspace, feature, llm):
        assert feature == main.SAMPLE_FEATURE
        assert workspace.path == tmp_path / "workspace"
        return crew.RunResult("APPROVED", 1, ("SPEC.md", "REVIEW.md"))

    monkeypatch.setattr(crew, "run", run_stub)
    assert main.main([]) == 0
    output = capsys.readouterr().out
    assert "Final review: APPROVED" in output
    assert "SPEC.md" in output and "REVIEW.md" in output


@pytest.mark.skipif(os.getenv("DEV_CREW_DOCKER_TEST") != "1", reason="requires the QA image and Docker")
def test_real_pytest_container(workspace, monkeypatch):
    tools.require_qa_image()
    monkeypatch.setenv("OPENAI_API_KEY", "host-only-placeholder")
    workspace.write("SPEC.md", "This file should not be included in the QA snapshot.")
    workspace.write("src/example.py", "value = 42\n")
    workspace.write("tests/test_example.py", """
import os
from pathlib import Path
import pytest
from example import value

def test_application(tmp_path):
    assert value == 42
    (tmp_path / "result").write_text("ok")

def test_boundary():
    assert os.environ.get("OPENAI_API_KEY") is None
    assert not Path("/workspace/SPEC.md").exists()
    assert os.getuid() == 65534
    assert set(name for _, name in __import__("socket").if_nameindex()) <= {"lo"}
    with pytest.raises(OSError):
        Path("/workspace/src/new.py").write_text("blocked")
""")
    result = tools.run_pytest(workspace)
    assert result.passed, result.output
    assert "2 passed" in result.output
    workspace.write("tests/test_example.py", "def test_fails():\n    assert False\n")
    failure = tools.run_pytest(workspace)
    assert failure.exit_code == 1, failure.output
    assert "1 failed" in failure.output

    workspace.write(
        "tests/test_example.py",
        "import pytest\ndef test_skips():\n    pytest.skip('no evidence')\n",
    )
    skipped = tools.run_pytest(workspace)
    assert skipped.exit_code == 0 and not skipped.passed, skipped.output
    assert "1 skipped" in skipped.output
