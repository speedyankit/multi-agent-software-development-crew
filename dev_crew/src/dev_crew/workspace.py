"""Shared workspace validation and platform selection."""

from collections.abc import Iterable, Iterator
import os
from pathlib import Path
import re
import stat

MAX_FILE_BYTES = 128 * 1024
MAX_ENTRIES = 256
MAX_PATH_DEPTH = 24
LOCK_NAME = ".dev-crew.lock"
RESERVED_ARTIFACTS = {"spec.md", "src", "tests", "test_results.md", "review.md"}
INVALID_CHARACTER = re.compile(r'[<>:"\\|?*\x00-\x1f]')
DEVICE_NAME = re.compile(r"(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[0-9¹²³])", re.I)


def _parts(path: str) -> tuple[str, ...]:
    parts = tuple(path.split("/"))
    if len(parts) > MAX_PATH_DEPTH or any(
        not part
        or part.endswith((".", " "))
        or INVALID_CHARACTER.search(part)
        or DEVICE_NAME.fullmatch(part.partition(".")[0].rstrip(" "))
        or part.casefold() == LOCK_NAME
        for part in parts
    ):
        raise ValueError("Use a workspace-relative path with portable file names and no traversal.")
    return parts


def _regular_file(info: os.stat_result) -> bool:
    return stat.S_ISREG(info.st_mode) and info.st_nlink == 1


def _check_fresh(names: Iterable[str]) -> None:
    if any(name.casefold() in RESERVED_ARTIFACTS for name in names):
        raise ValueError("Workspace already has run artifacts. Select a fresh --workspace.")


class WorkspaceFiles:
    """Operations shared by the platform-specific workspace file stores."""

    def __init__(self, path: Path):
        self.path = path.absolute()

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
