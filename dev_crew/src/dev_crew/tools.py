"""Workspace capabilities and the only command available to an agent."""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
import fcntl
import os
from pathlib import Path
import re
import selectors
import stat
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic
from uuid import uuid4

from crewai.tools import BaseTool, tool

MAX_FILE_BYTES = 128 * 1024
MAX_ENTRIES = 256
MAX_PATH_DEPTH = 24
QA_IMAGE = "dev-crew-pytest:3.12"
QA_TIMEOUT = 60
QA_OUTPUT_LIMIT = 48 * 1024

# An open directory descriptor anchors every lookup even if its name is moved.
DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


def _parts(path: str) -> tuple[str, ...]:
    parts = tuple(path.split("/"))
    if (
        len(parts) > MAX_PATH_DEPTH
        or any(
            not part or part in (".", "..") or "\\" in part
            or any(ord(char) < 32 for char in part)
            for part in parts
        )
    ):
        raise ValueError("Use a workspace-relative path without traversal or control characters.")
    return parts


class Workspace:
    """Operate on UTF-8 files below a locked workspace root."""

    def __init__(self, path: Path):
        self.path = path.absolute()
        self._root: int

    def __enter__(self):
        self.path.mkdir(parents=True, exist_ok=True)
        self._root = os.open(self.path, DIRECTORY_FLAGS)
        try:
            fcntl.flock(self._root, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(self._root)
            raise
        return self

    def __exit__(self, *_):
        os.close(self._root)

    @contextmanager
    def _directory(self, parts: tuple[str, ...], *, create: bool = False) -> Iterator[int]:
        current = os.dup(self._root)
        try:
            for part in parts:
                if create:
                    try:
                        os.mkdir(part, 0o700, dir_fd=current)
                    except FileExistsError:
                        pass
                child = os.open(part, DIRECTORY_FLAGS, dir_fd=current)
                os.close(current)
                current = child
            yield current
        finally:
            os.close(current)

    def entries(self, path: str = ".") -> list[tuple[str, bool]]:
        """Return immediate directories and regular, single-link files."""
        parts = () if path == "." else _parts(path)
        result = []
        with self._directory(parts) as directory, os.scandir(directory) as entries:
            for index, entry in enumerate(entries):
                if index >= MAX_ENTRIES:
                    raise ValueError("Directory has too many entries.")
                info = entry.stat(follow_symlinks=False)
                is_directory = stat.S_ISDIR(info.st_mode)
                if is_directory or (stat.S_ISREG(info.st_mode) and info.st_nlink == 1):
                    _parts(entry.name)
                    result.append((entry.name, is_directory))
        return sorted(result)

    def files(self, path: str = ".") -> Iterator[str]:
        stack = [path]
        count = 0
        while stack:
            parent = stack.pop()
            for name, is_directory in self.entries(parent):
                entry = name if parent == "." else f"{parent}/{name}"
                _parts(entry)
                count += 1
                if count > MAX_ENTRIES:
                    raise ValueError("Workspace tree has too many entries.")
                if is_directory:
                    stack.append(entry)
                else:
                    yield entry

    def read(self, path: str) -> str:
        *parents, name = _parts(path)
        with self._directory(tuple(parents)) as directory:
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            with os.fdopen(os.open(name, flags, dir_fd=directory), "rb") as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    raise ValueError("Only regular files without hard links can be read.")
                data = stream.read(MAX_FILE_BYTES + 1)
        if len(data) > MAX_FILE_BYTES:
            raise ValueError("File exceeds the workspace size limit.")
        return data.decode("utf-8")

    def write(self, path: str, content: str) -> None:
        *parents, name = _parts(path)
        data = content.encode("utf-8")
        if len(data) > MAX_FILE_BYTES:
            raise ValueError("File exceeds the workspace size limit.")
        with self._directory(tuple(parents), create=True) as directory:
            try:
                current = os.stat(name, dir_fd=directory, follow_symlinks=False)
            except FileNotFoundError:
                pass
            else:
                if not stat.S_ISREG(current.st_mode) or current.st_nlink != 1:
                    raise ValueError("Only regular files without hard links can be replaced.")
            temporary = f".write-{uuid4().hex}"
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
            descriptor = os.open(temporary, flags, 0o600, dir_fd=directory)
            try:
                with os.fdopen(descriptor, "wb") as stream:
                    stream.write(data)
                os.replace(temporary, name, src_dir_fd=directory, dst_dir_fd=directory)
            except BaseException:
                os.unlink(temporary, dir_fd=directory)
                raise

    def assert_fresh(self) -> None:
        reserved = {"SPEC.md", "src", "tests", "TEST_RESULTS.md", "REVIEW.md"}
        with os.scandir(self._root) as entries:
            if any(entry.name in reserved for entry in entries):
                raise ValueError("Workspace already has run artifacts. Select a fresh --workspace.")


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
    command = [
        "docker", "run", "--rm", "--name", container, "--pull=never",
        "--network=none", "--ipc=none", "--read-only", "--cap-drop=ALL",
        "--security-opt=no-new-privileges", "--user=65534:65534",
        "--pids-limit=64", "--memory=256m", "--cpus=1",
        "--tmpfs=/tmp:rw,noexec,nosuid,nodev,size=32m,mode=1777",
        "--mount", f"type=bind,source={snapshot},target=/workspace,readonly",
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
        result = subprocess.run(
            ["docker", "image", "inspect", QA_IMAGE], capture_output=True, timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise RuntimeError("Cannot contact the local Docker daemon for QA.") from error
    if result.returncode != 0:
        raise RuntimeError(
            f"QA image unavailable. With Docker running, build it with "
            f"'docker build -f Dockerfile.qa -t {QA_IMAGE} .'"
        )


def _bounded_output(process: subprocess.Popen, deadline: float) -> bytes:
    output = bytearray()
    with selectors.DefaultSelector() as selector:
        selector.register(process.stdout, selectors.EVENT_READ)
        while monotonic() < deadline:
            if not selector.select(max(0, deadline - monotonic())):
                break
            chunk = os.read(process.stdout.fileno(), 4096)
            if not chunk:
                return bytes(output)
            if len(output) + len(chunk) > QA_OUTPUT_LIMIT:
                raise RuntimeError("Pytest exceeded the output limit.")
            output.extend(chunk)
    raise TimeoutError(f"Pytest exceeded its {QA_TIMEOUT}-second timeout.")


def run_pytest(workspace: Workspace) -> TestResult:
    container = f"dev-crew-qa-{uuid4().hex}"
    with TemporaryDirectory(prefix="dev-crew-qa-", dir="/tmp") as directory:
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
