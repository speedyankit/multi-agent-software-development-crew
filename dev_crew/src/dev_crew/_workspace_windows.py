"""Workspace operations on Windows with Win32 handles that reject reparse points."""

from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
import ctypes
from ctypes import wintypes
import msvcrt
import os
from pathlib import Path
import stat
from tempfile import NamedTemporaryFile
from time import sleep

from .workspace import (
    LOCK_NAME, MAX_ENTRIES, MAX_FILE_BYTES, WorkspaceFiles, _check_fresh, _parts, _regular_file,
)

_LIST_DIRECTORY = 0x01
_READ_ATTRIBUTES = 0x80
_GENERIC_READ = 0x80000000
_GENERIC_WRITE = 0x40000000
_SHARE_READ = 1
_OPEN_EXISTING = 3
_OPEN_ALWAYS = 4
_BACKUP_SEMANTICS = 0x02000000
_OPEN_REPARSE_POINT = 0x00200000
_INVALID_HANDLE = ctypes.c_void_p(-1).value


class _FileInformation(ctypes.Structure):
    _fields_ = [
        ("attributes", wintypes.DWORD),
        ("created", wintypes.FILETIME),
        ("accessed", wintypes.FILETIME),
        ("modified", wintypes.FILETIME),
        ("volume", wintypes.DWORD),
        ("size_high", wintypes.DWORD),
        ("size_low", wintypes.DWORD),
        ("links", wintypes.DWORD),
        ("index_high", wintypes.DWORD),
        ("index_low", wintypes.DWORD),
    ]


_kernel = ctypes.WinDLL("kernel32", use_last_error=True)
_open_file = _kernel.CreateFileW
_open_file.argtypes = [
    wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
    wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
]
_open_file.restype = wintypes.HANDLE
_file_info = _kernel.GetFileInformationByHandle
_file_info.argtypes = [wintypes.HANDLE, ctypes.POINTER(_FileInformation)]
_file_info.restype = wintypes.BOOL
_close_handle = _kernel.CloseHandle
_close_handle.argtypes = [wintypes.HANDLE]
_close_handle.restype = wintypes.BOOL


def _open_checked(
    path: Path, *, access: int = _READ_ATTRIBUTES, directory: bool = False, lock: bool = False,
) -> int:
    # Attribute-only handles do not enforce sharing rules on Windows.
    # Request directory read access to keep the directory from being replaced.
    if directory:
        access |= _LIST_DIRECTORY
    handle = _open_file(
        str(path), access, 0 if lock else _SHARE_READ, None, _OPEN_ALWAYS if lock else _OPEN_EXISTING,
        _BACKUP_SEMANTICS | _OPEN_REPARSE_POINT, None,
    )
    if handle == _INVALID_HANDLE:
        error = ctypes.get_last_error()
        if lock and error in (32, 33):
            raise BlockingIOError("This workspace is already in use by another crew run.")
        if error in (2, 3):
            raise FileNotFoundError(str(path))
        raise ctypes.WinError(error)
    try:
        info = _FileInformation()
        if not _file_info(handle, ctypes.byref(info)):
            raise ctypes.WinError(ctypes.get_last_error())
        if info.attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError("Workspace reparse points are blocked.")
        is_directory = bool(info.attributes & stat.FILE_ATTRIBUTE_DIRECTORY)
        if directory != is_directory or (not directory and info.links != 1):
            raise ValueError("Expected a directory or a regular file without hard links.")
        return handle
    except BaseException:
        _close_handle(handle)
        raise


def _replace_file(temporary: Path, target: Path) -> None:
    # Indexers and security scanners may momentarily hold a file without
    # delete-sharing. Retry just those conflicts and keep the rename atomic.
    for delay in (0.025, 0.05, 0.1, 0.2, 0.4):
        try:
            os.replace(temporary, target)
        except PermissionError as error:
            if error.winerror not in (32, 33):
                raise
            sleep(delay)
        else:
            return
    os.replace(temporary, target)


class WindowsWorkspace(WorkspaceFiles):
    def __enter__(self):
        self.path.mkdir(parents=True, exist_ok=True)
        self._root_path = self.path.parent.resolve() / self.path.name
        with ExitStack() as holds:
            holds.callback(_close_handle, _open_checked(self._root_path, directory=True))
            holds.callback(
                _close_handle,
                _open_checked(self._root_path / LOCK_NAME, access=_GENERIC_READ | _GENERIC_WRITE, lock=True),
            )
            self._holds = holds.pop_all()
        return self

    def __exit__(self, *_):
        self._holds.close()

    @contextmanager
    def _directory(self, parts: tuple[str, ...], *, create: bool = False) -> Iterator[Path]:
        current = self._root_path
        with ExitStack() as holds:
            for part in parts:
                current = current / part
                if create:
                    current.mkdir(exist_ok=True)
                holds.callback(_close_handle, _open_checked(current, directory=True))
            yield current

    def entries(self, path: str = ".") -> list[tuple[str, bool]]:
        parts = () if path == "." else _parts(path)
        result = []
        with self._directory(parts) as directory, os.scandir(directory) as entries:
            for index, entry in enumerate(entries):
                if index >= MAX_ENTRIES:
                    raise ValueError("Directory has too many entries.")
                if entry.name.casefold() == LOCK_NAME:
                    continue
                # Windows DirEntry.stat omits the real hard-link count.
                info = os.stat(entry.path, follow_symlinks=False)
                if info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                    continue
                is_directory = stat.S_ISDIR(info.st_mode)
                if is_directory or _regular_file(info):
                    _parts(entry.name)
                    result.append((entry.name, is_directory))
        return sorted(result)

    def read(self, path: str) -> str:
        *parents, name = _parts(path)
        with self._directory(tuple(parents)) as directory:
            handle = _open_checked(directory / name, access=_GENERIC_READ)
            try:
                descriptor = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
            except BaseException:
                _close_handle(handle)
                raise
            with os.fdopen(descriptor, "rb") as stream:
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
            target = directory / name
            try:
                handle = _open_checked(target)
            except FileNotFoundError:
                pass
            else:
                _close_handle(handle)
            with NamedTemporaryFile(dir=directory, prefix=".write-", delete=False) as stream:
                temporary = Path(stream.name)
                try:
                    stream.write(data)
                    stream.close()
                    _replace_file(temporary, target)
                finally:
                    temporary.unlink(missing_ok=True)

    def assert_fresh(self) -> None:
        with os.scandir(self._root_path) as entries:
            _check_fresh(entry.name for entry in entries)
