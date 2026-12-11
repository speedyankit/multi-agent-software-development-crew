"""Workspace capabilities and the only command available to an agent."""

import csv
from dataclasses import dataclass
from io import StringIO
import os
from pathlib import Path
from queue import Empty, Queue
import re
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic
from uuid import uuid4

from crewai.tools import BaseTool, tool

from .workspace import _parts

if os.name == "nt":
    from ._workspace_windows import WindowsWorkspace as Workspace
else:
    from ._workspace_posix import PosixWorkspace as Workspace

QA_IMAGE = "dev-crew-pytest:3.12"
QA_TIMEOUT = 60
QA_OUTPUT_LIMIT = 48 * 1024


@dataclass(frozen=True)
class TestResult:
    __test__ = False
    exit_code: int | None
    output: str

    @property
    def passed(self) -> bool:
        return self.exit_code == 0 and bool(re.search(r"(?m)^[1-9][0-9]* passed\b", self.output))

    def report(self) -> str:
        status = "PASSED" if self.passed else "FAILED"
        note = ""
        if self.exit_code == 0 and not self.passed:
            note = "Pytest exited successfully without reporting any passing tests.\n\n"
        return f"# Pytest results\n\nStatus: {status}\nExit code: {self.exit_code}\n\n{note}{self.output}\n"


def _snapshot(workspace: Workspace, destination: Path) -> None:
    directories = {name for name, is_directory in workspace.entries() if is_directory}
    for name in ("src", "tests"):
        (destination / name).mkdir()
        if name in directories:
            for path in workspace.files(name):
                target = destination / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(workspace.read(path), encoding="utf-8")
                target.chmod(0o644)
    # Docker runs pytest under a dedicated, unprivileged container UID.
    for directory, _, _ in os.walk(destination):
        Path(directory).chmod(0o755)


def _docker_command(container: str, snapshot: Path) -> list[str]:
    mount = StringIO()
    csv.writer(mount, lineterminator="\n").writerow(
        ["type=bind", f"source={snapshot}", "target=/workspace", "readonly"],
    )
    command = [
        "docker", "run", "--rm", "--name", container, "--pull=never",
        "--network=none", "--ipc=none", "--read-only", "--cap-drop=ALL",
        "--security-opt=no-new-privileges", "--user=65534:65534",
        "--pids-limit=64", "--memory=256m", "--cpus=1",
        "--tmpfs=/tmp:rw,noexec,nosuid,nodev,size=32m,mode=1777",
        "--mount", mount.getvalue().rstrip("\n"),
        "--workdir=/workspace", "--env=PYTHONPATH=/workspace/src",
        "--env=PYTHONDONTWRITEBYTECODE=1", "--env=PYTEST_DISABLE_PLUGIN_AUTOLOAD=1",
    ]
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "FTP_PROXY", "ALL_PROXY", "NO_PROXY"):
        command.extend((f"--env={name}=", f"--env={name.lower()}="))
    command.extend((
        QA_IMAGE, "-q", "-c", "/dev/null", "--noconftest", "-p", "no:cacheprovider",
        "--import-mode=importlib", "--basetemp=/tmp/pytest", "/workspace/tests",
    ))
    return command


def require_qa_image() -> None:
    try:
        engine = subprocess.run(
            ["docker", "info", "--format", "{{.OSType}}"], capture_output=True, timeout=10,
            check=True, text=True,
        )
        if engine.stdout.strip() != "linux":
            raise RuntimeError("QA requires a Docker daemon running Linux containers.")
        result = subprocess.run(
            ["docker", "image", "inspect", QA_IMAGE], capture_output=True, timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise RuntimeError("Cannot contact the local Docker daemon for QA.") from error
    if result.returncode != 0:
        raise RuntimeError(
            f"QA image unavailable. With Docker running, build it with "
            f"'docker build -f Dockerfile.qa -t {QA_IMAGE} .'"
        )


def _bounded_output(process: subprocess.Popen, deadline: float) -> bytes:
    finished: Queue[bytes | Exception] = Queue(maxsize=1)

    def read_output():
        output = bytearray()
        try:
            while chunk := process.stdout.read1(4096):
                output.extend(chunk)
                if len(output) > QA_OUTPUT_LIMIT:
                    raise RuntimeError("Pytest exceeded the output limit.")
        except Exception as error:
            finished.put(error)
        else:
            finished.put(bytes(output))

    # Windows selectors cannot watch subprocess pipes.
    Thread(target=read_output, daemon=True).start()
    try:
        result = finished.get(timeout=max(0, deadline - monotonic()))
    except Empty as error:
        raise TimeoutError(f"Pytest exceeded its {QA_TIMEOUT}-second timeout.") from error
    if isinstance(result, Exception):
        raise result
    return result


def run_pytest(workspace: Workspace) -> TestResult:
    container = f"dev-crew-qa-{uuid4().hex}"
    with TemporaryDirectory(prefix="dev-crew-qa-") as directory:
        snapshot = Path(directory) / "snapshot"
        snapshot.mkdir()
        _snapshot(workspace, snapshot)
        try:
            deadline = monotonic() + QA_TIMEOUT
            with subprocess.Popen(
                _docker_command(container, snapshot), stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            ) as process:
                try:
                    captured = _bounded_output(process, deadline)
                    exit_code = process.wait(timeout=max(0, deadline - monotonic()))
                finally:
                    if process.poll() is None:
                        process.kill()
            output = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", captured.decode("utf-8", errors="replace"))
            if exit_code in (125, 126, 127):
                return TestResult(None, f"Docker could not start the pytest runner.\n{output}")
            return TestResult(exit_code, output or "(no output)")
        except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
            return TestResult(None, str(error))
        finally:
            try:
                subprocess.run(
                    ["docker", "rm", "-f", container], stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, timeout=5, check=False,
                )
            except (OSError, subprocess.TimeoutExpired):
                pass


WRITE_SCOPE = {
    "architect": ("SPEC.md", None),
    "developer": (None, "src"),
    "qa": (None, "tests"),
    "reviewer": ("REVIEW.md", None),
}


class AgentTools:
    """Track tool evidence for one run; reset test evidence before each QA stage."""

    def __init__(self, workspace: Workspace):
        self.workspace = workspace
        self.writes: dict[str, int] = {}
        self.test_result: TestResult | None = None

    def reset_tests(self) -> None:
        self.test_result = None
        self.workspace.write("TEST_RESULTS.md", "# Pytest results\n\nStatus: NOT_RUN\n")

    def for_role(self, role: str) -> list[BaseTool]:
        exact, directory = WRITE_SCOPE[role]

        @tool("list_workspace")
        def list_workspace(path: str = ".") -> str:
            """List files and directories immediately inside a workspace-relative directory."""
            return "\n".join(
                f"{name}/" if is_directory else name
                for name, is_directory in self.workspace.entries(path)
            ) or "(empty directory)"

        @tool("read_workspace_file")
        def read_workspace_file(path: str) -> str:
            """Read a UTF-8 file at a workspace-relative path."""
            return self.workspace.read(path)

        @tool("write_workspace_file")
        def write_workspace_file(path: str, content: str) -> str:
            """Create or replace a UTF-8 file in this role's allowed workspace location."""
            parts = _parts(path)
            if path != exact and not (directory and len(parts) > 1 and parts[0] == directory):
                raise ValueError(f"This role may write only to {exact or directory + '/'}.")
            self.workspace.write(path, content)
            self.writes[path] = self.writes.get(path, 0) + 1
            if role == "qa" and self.test_result is not None:
                self.reset_tests()
            return f"Saved {path}"

        tools = [list_workspace, read_workspace_file, write_workspace_file]
        if role == "qa":
            @tool("run_workspace_pytest")
            def run_workspace_pytest() -> str:
                """Run pytest on workspace tests in the isolated QA container. Takes no arguments."""
                self.test_result = run_pytest(self.workspace)
                report = self.test_result.report()
                self.workspace.write("TEST_RESULTS.md", report)
                return report

            tools.append(run_workspace_pytest)
        return tools
