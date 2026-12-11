"""Descriptor-relative workspace operations on POSIX."""

from collections.abc import Iterator
from contextlib import contextmanager
import fcntl
import os
import stat
from uuid import uuid4

from .workspace import MAX_ENTRIES, MAX_FILE_BYTES, WorkspaceFiles, _check_fresh, _parts, _regular_file

# An open directory descriptor anchors every lookup even if its name is moved.
DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


class PosixWorkspace(WorkspaceFiles):
    """Operate on UTF-8 files below a locked workspace root."""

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
                if is_directory or _regular_file(info):
                    _parts(entry.name)
                    result.append((entry.name, is_directory))
        return sorted(result)

    def read(self, path: str) -> str:
        *parents, name = _parts(path)
        with self._directory(tuple(parents)) as directory:
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            with os.fdopen(os.open(name, flags, dir_fd=directory), "rb") as stream:
                info = os.fstat(stream.fileno())
                if not _regular_file(info):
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
                if not _regular_file(current):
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
        with os.scandir(self._root) as entries:
            _check_fresh(entry.name for entry in entries)
