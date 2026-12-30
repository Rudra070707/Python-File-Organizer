"""Low-level filesystem safety primitives for Python File Organizer.

Security-sensitive primitives preserved from the legacy engine:
    - Windows verified-handle open (``CreateFileW`` with
      ``FILE_FLAG_OPEN_REPARSE_POINT``, omitting ``FILE_SHARE_DELETE``) and
      handle-level reparse-tag inspection (``GetFileInformationByHandleEx``).
    - Windows verified-handle rename via ``SetFileInformationByHandle``
      (``FileRenameInfo``, ``ReplaceIfExists=False``) using UTF-16-LE byte
      sizing and ``ctypes.memmove`` for full non-BMP Unicode support.
    - POSIX ``O_NOFOLLOW`` + ``os.link()`` + identity-verified ``os.unlink()``.
    - Cross-volume ``O_CREAT | O_EXCL`` copy with ``os.fsync()``, size
      verification, and identity-checked cleanup.
    - Selected-root trusted boundary and descendant symlink/junction checks.
    - Python < 3.12 ``os.lstat()`` reparse-tag fallback for ``_is_junction``.
"""

from __future__ import annotations

import contextlib
import errno
import os
import stat
from collections.abc import Mapping
from pathlib import Path

from .constants import PathLike

# ============================================================================
# FILESYSTEM CONSTANTS
# ============================================================================

_COPY_BUFFER_SIZE = 1024 * 1024
_WINDOWS_ERROR_NOT_SAME_DEVICE = 17
_WINDOWS_ERROR_FILE_EXISTS = 80
_WINDOWS_ERROR_ALREADY_EXISTS = 183
_CROSS_DEVICE_ERRNOS: frozenset[int] = frozenset(
    value for value in (getattr(errno, "EXDEV", None),) if value is not None
)
_HARDLINK_UNSUPPORTED_ERRNOS: frozenset[int] = frozenset(
    value
    for value in (
        getattr(errno, "ENOTSUP", None),
        getattr(errno, "EOPNOTSUPP", None),
        getattr(errno, "EMLINK", None),
    )
    if value is not None
)
_IGNORED_STAT_ERRNOS: frozenset[int] = frozenset(
    value
    for value in (
        getattr(errno, "ENOENT", None),
        getattr(errno, "ENOTDIR", None),
        getattr(errno, "EBADF", None),
        getattr(errno, "ELOOP", None),
    )
    if value is not None
)
_MOUNT_POINT_TAG = getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003)
_SYMLINK_TAG = getattr(stat, "IO_REPARSE_TAG_SYMLINK", 0xA000000C)
_REPARSE_POINT_ATTR = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
_FILE_ATTRIBUTE_DIRECTORY = 0x10
_WIN_GENERIC_READ = 0x80000000
_WIN_DELETE = 0x00010000
_WIN_FILE_SHARE_READ = 0x00000001
_WIN_FILE_SHARE_WRITE = 0x00000002
_WIN_OPEN_EXISTING = 3
_WIN_FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000
_WIN_FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
_WIN_FILE_RENAME_INFO_CLASS = 3
_WIN_FILE_ATTRIBUTE_TAG_INFO_CLASS = 9


# ============================================================================
# INTERNAL EXCEPTIONS
# ============================================================================


class _UnsafeCategoryPathError(OSError):
    """Internal error raised to preserve unsafe category-path messages."""


class _SourceIdentityChangedError(OSError):
    """Internal error raised when a source file no longer matches expected identity."""


# ============================================================================
# PATH & BOUNDARY HELPERS
# ============================================================================


def _normalize_path(path: PathLike) -> Path:
    """
    Convert a path-like value into a Path object.

    The path is deliberately not resolved.

    Resolving a path can:
        - access the filesystem,
        - follow symbolic links,
        - alter the representation expected by callers/tests.

    Returns:
        Path: Normalized Path object.
    """
    if isinstance(path, Path):
        return path

    return Path(path)


def _is_junction(path: Path) -> bool:
    """
    Return True when ``path`` is a Windows NTFS directory junction.

    Uses ``Path.is_junction()`` on Python 3.12+ and falls back to checking
    ``FILE_ATTRIBUTE_REPARSE_POINT`` / ``IO_REPARSE_TAG_MOUNT_POINT`` via
    ``os.lstat()`` on older Windows Python versions.
    """
    if not isinstance(path, Path):
        return False

    is_junction_method = getattr(path, "is_junction", None)
    if is_junction_method is not None:
        return bool(is_junction_method())

    if os.name != "nt":
        return False

    try:
        file_stat = os.lstat(path)
    except OSError as error:
        if error.errno in _IGNORED_STAT_ERRNOS:
            return False
        raise
    except ValueError:
        return False

    attributes = getattr(file_stat, "st_file_attributes", 0)
    reparse_tag = getattr(file_stat, "st_reparse_tag", 0)
    return bool((attributes & _REPARSE_POINT_ATTR) and reparse_tag == _MOUNT_POINT_TAG)


def _is_link_or_junction(path: Path) -> bool:
    """
    Return True when ``path`` is a symbolic link or a Windows directory junction.

    On Windows, ``Path.is_symlink()`` returns False for NTFS junctions, so
    checking ``_is_junction()`` prevents junction-based redirection outside
    the selected directory.
    """
    if path.is_symlink():
        return True

    return _is_junction(path)


def _entry_exists_strict(path: Path) -> bool:
    """
    Return True when a filesystem entry exists or is a link/junction.

    Links and junctions are checked before ``exists()`` so symbolic links
    are not followed during existence checks. Unlike ``_path_exists()``,
    this helper does NOT swallow ``OSError`` so safety-critical callers
    can fail closed when a path cannot be inspected.
    """
    return _is_link_or_junction(path) or path.exists()


def _is_anchor_path(path: Path) -> bool:
    """Return True when ``path`` is a filesystem root/anchor (e.g. ``/`` or ``C:\\``)."""
    return path == path.parent


def _is_within_root(path: Path, root: Path) -> bool:
    """
    Return True when ``path`` is lexically located strictly below ``root``.

    Does not resolve symlinks or junctions on disk, rejects mixed
    relative/absolute paths, handles Windows case-insensitivity, and rejects
    ``..`` traversal segments in the relative suffix.
    """
    if path.is_absolute() != root.is_absolute():
        return False

    norm_root = Path(os.path.normcase(str(root)))
    norm_path = Path(os.path.normcase(str(path)))
    try:
        relative = norm_path.relative_to(norm_root)
    except ValueError:
        return False

    return bool(relative.parts) and ".." not in relative.parts


def _is_same_path(first: Path, second: Path) -> bool:
    """Compare two paths lexically using platform case semantics."""
    if first.is_absolute() != second.is_absolute():
        return False
    return os.path.normcase(str(first)) == os.path.normcase(str(second))


def _common_ancestor(first: Path, second: Path) -> Path | None:
    """
    Return the deepest shared ancestor path when both paths share a root.

    Returns ``None`` when the paths are on different drives/anchors, mix
    relative and absolute paths, or cannot be compared.
    """
    if first.is_absolute() != second.is_absolute():
        return None
    try:
        return Path(os.path.commonpath([first, second]))
    except (TypeError, ValueError):
        return None


def _directory_chain(
    directory: Path,
    stop_at: Path | None = None,
    *,
    include_stop: bool = False,
) -> list[Path]:
    """
    Return directories to inspect from ``directory`` up to ``stop_at``.

    When ``stop_at`` is provided and ``include_stop`` is False (the default
    for a trusted selected root), ``stop_at`` itself is excluded so a linked
    selected root is permitted while every descendant below it is validated.
    """
    if stop_at is None:
        return [directory]

    if _is_same_path(directory, stop_at):
        return [directory] if include_stop else []

    chain: list[Path] = []
    current = directory
    while True:
        if _is_same_path(current, stop_at):
            if include_stop:
                chain.append(current)
            break
        chain.append(current)
        if _is_anchor_path(current):
            break
        current = current.parent
    return chain


def _validate_directory_chain(
    directory: Path,
    *,
    stop_at: Path | None = None,
    allow_missing: bool = False,
    include_stop: bool = False,
) -> None:
    """
    Ensure ``directory`` and its bounded ancestors are not symlinks or junctions.

    When ``allow_missing`` is True, missing directories are skipped so a
    subsequent ``mkdir(parents=True, exist_ok=True)`` can recreate them only
    after verifying every existing ancestor is safe.
    """
    for candidate in reversed(
        _directory_chain(directory, stop_at=stop_at, include_stop=include_stop)
    ):
        if _is_link_or_junction(candidate):
            raise _UnsafeCategoryPathError(
                f"Refusing to traverse symbolic-link or junction directory: {candidate}"
            )

        if not candidate.exists():
            if allow_missing:
                continue
            raise FileNotFoundError(f"Directory does not exist: {candidate}")

        if not candidate.is_dir():
            raise NotADirectoryError(f"Path is not a directory: {candidate}")


def _resolve_restore_boundary(
    source: Path,
    destination: Path,
    root: Path | None = None,
) -> tuple[Path | None, bool]:
    """
    Determine the trusted boundary root for validating a restore operation.

    Returns ``(boundary, is_explicit_root)``:
        - When ``root`` is explicitly provided, returns ``(root, True)`` only
          if both ``source`` and ``destination`` lie strictly inside ``root``;
          otherwise raises ``_UnsafeCategoryPathError``.
        - When ``root`` is ``None`` (legacy API calls), infers a boundary
          only when one parent contains the other or when their common
          ancestor is neither a filesystem anchor (``/``, ``C:\\``) nor an
          unrelated ``.``. Returns ``(None, False)`` when no safe root can be
          inferred so callers validate only the immediate parent directories.
    """
    if root is not None:
        if not _is_within_root(source, root) or not _is_within_root(destination, root):
            raise _UnsafeCategoryPathError(
                f"Refusing to restore path outside selected root: {root}"
            )
        return (root, True)

    if _is_within_root(destination, source.parent):
        return (source.parent, False)

    if _is_within_root(source, destination.parent):
        return (destination.parent, False)

    common = _common_ancestor(source.parent, destination.parent)
    if common is None or _is_anchor_path(common):
        return (None, False)

    if str(common) == "." and str(source.parent) != "." and str(destination.parent) != ".":
        return (None, False)

    return (common, False)


def _is_safe_regular_file(path: Path) -> bool:
    """
    Return True only for an accessible regular file that is not a symlink
    or junction.

    Symbolic links and junctions are intentionally rejected because following
    them could cause the organizer to operate on a file outside the selected
    directory.
    """
    try:
        if _is_link_or_junction(path):
            return False

        return path.is_file()

    except OSError:
        return False


def _path_exists(path: Path) -> bool:
    """
    Safely determine whether a filesystem entry exists.

    Broken symbolic links are treated as existing entries because
    ``Path.exists()`` alone returns False for broken links.

    This distinction is important when deciding whether it is safe to use
    a destination filename.
    """
    try:
        return path.exists() or path.is_symlink()

    except OSError:
        return False


def _is_safe_destination_file(path: Path) -> bool:
    """
    Return True when ``path`` is a regular, non-symbolic-link file.

    Used when undoing operations so that a symbolic link is never treated
    as an organizer-created file.
    """
    return _is_safe_regular_file(path)


def _safe_category_directory(folder: Path, category: str) -> Path:
    """
    Return a safe category directory, creating it when necessary.

    Category names originate from the internal CATEGORY_ORDER /
    FILE_CATEGORIES definitions rather than arbitrary user input.

    A symbolic-link or Windows junction category directory is always rejected.

    Raises:
        PermissionError:
            If the directory cannot be accessed or created.

        NotADirectoryError:
            If the category path exists but is not a directory.

        OSError:
            For other filesystem failures.
    """
    destination = folder / category

    try:
        # --------------------------------------------------------------------
        # Check the path before creation/access.
        # --------------------------------------------------------------------

        if _is_link_or_junction(destination):
            raise _UnsafeCategoryPathError(
                f"Refusing to use symbolic-link or junction category directory: {destination}"
            )

        if destination.exists() and not destination.is_dir():
            raise NotADirectoryError(f"Category path is not a directory: {destination}")

        # --------------------------------------------------------------------
        # Create the directory if necessary.
        # --------------------------------------------------------------------

        destination.mkdir(
            parents=True,
            exist_ok=True,
        )

        # --------------------------------------------------------------------
        # Re-check after mkdir to guard against filesystem races.
        # --------------------------------------------------------------------

        if _is_link_or_junction(destination):
            raise _UnsafeCategoryPathError(
                f"Refusing to use symbolic-link or junction category directory: {destination}"
            )

        if not destination.is_dir():
            raise NotADirectoryError(f"Category path is not a directory: {destination}")

    except PermissionError as error:
        # Keep the historical/public error message expected by the
        # project test suite.
        raise PermissionError(
            f"Permission denied while accessing category directory: {destination}"
        ) from error

    except NotADirectoryError:
        # Preserve the specific filesystem error type and message.
        raise

    except _UnsafeCategoryPathError as error:
        # Preserve the explicit refusal message as a plain OSError.
        raise OSError(str(error)) from None

    except OSError as error:
        # Normalize other filesystem failures into the public error
        # message expected by the project.
        raise OSError(f"Could not create category directory: {destination}") from error

    return destination


def _record_paths(
    item: Mapping[str, object],
) -> tuple[Path, Path] | None:
    """
    Safely extract source and destination paths from an operation record.

    Returns:
        tuple[Path, Path] | None:
            ``(source, destination)`` when the record is valid.
            ``None`` when required fields are missing or invalid.
    """
    try:
        source_value = item["source"]
        destination_value = item["destination"]

        if not isinstance(source_value, (str, Path)):
            return None

        if not isinstance(destination_value, (str, Path)):
            return None

        if isinstance(source_value, str) and not source_value.strip():
            return None

        if isinstance(destination_value, str) and not destination_value.strip():
            return None

        return (
            _normalize_path(source_value),
            _normalize_path(destination_value),
        )

    except (KeyError, TypeError, ValueError):
        return None


# ============================================================================
# FOLDER VALIDATION
# ============================================================================


def _validate_folder_access(folder: PathLike) -> Path:
    """
    Validate that a folder path exists and is a directory without resolving it.

    Raises:
        FileNotFoundError:
            The folder does not exist.

        NotADirectoryError:
            The supplied path is not a directory.

        PermissionError:
            The directory cannot be accessed.

        OSError:
            The filesystem cannot inspect the directory.
    """
    folder = _normalize_path(folder)

    # ------------------------------------------------------------------------
    # Existence check
    # ------------------------------------------------------------------------

    try:
        exists = folder.exists()

    except PermissionError as error:
        raise PermissionError("Permission denied while accessing the selected folder.") from error

    except OSError as error:
        raise OSError(f"Could not inspect the selected folder: {error}") from error

    if not exists:
        raise FileNotFoundError(f"The selected folder does not exist: {folder}")

    # ------------------------------------------------------------------------
    # Directory check
    # ------------------------------------------------------------------------

    try:
        is_directory = folder.is_dir()

    except PermissionError as error:
        raise PermissionError("Permission denied while accessing the selected folder.") from error

    except OSError as error:
        raise OSError(f"Could not inspect the selected folder: {error}") from error

    if not is_directory:
        raise NotADirectoryError(f"The selected path is not a folder: {folder}")

    return folder


def _validate_folder(folder: PathLike) -> Path:
    """
    Validate a folder path without resolving it.

    Validation includes:
        - existence,
        - directory type,
        - ability to inspect directory contents.

    Raises:
        FileNotFoundError:
            The folder does not exist.

        NotADirectoryError:
            The supplied path is not a directory.

        PermissionError:
            The directory cannot be accessed.

        OSError:
            The filesystem cannot inspect the directory.
    """
    folder = _validate_folder_access(folder)

    # ------------------------------------------------------------------------
    # Verify that the directory can actually be read.
    # ------------------------------------------------------------------------

    try:
        iterator = folder.iterdir()
        next(iterator, None)

    except PermissionError as error:
        raise PermissionError("Permission denied while reading the selected folder.") from error

    except OSError as error:
        raise OSError(f"Could not read the selected folder: {error}") from error

    return folder


# ============================================================================
# LOW-LEVEL MOVE, IDENTITY, AND NO-CLOBBER PRIMITIVES
# ============================================================================


def _is_cross_device_error(error: OSError) -> bool:
    """Return True when an OSError indicates a cross-volume/cross-device move."""
    if error.errno in _CROSS_DEVICE_ERRNOS:
        return True

    return os.name == "nt" and getattr(error, "winerror", None) == _WINDOWS_ERROR_NOT_SAME_DEVICE


def _entry_exists_no_follow(path: Path) -> bool:
    """
    Return True when any entry exists at ``path`` without following symlinks.
    """
    try:
        os.lstat(path)
        return True
    except OSError as error:
        if error.errno in _IGNORED_STAT_ERRNOS:
            return False
        raise


def is_persistent_undo_supported() -> bool:
    """
    Return True only on platforms where root-directory pinning prevents
    pathname replacement while persistent Undo runs.

    Currently Windows (``os.name == "nt"``) only, where ``CreateFileW`` with
    ``FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT`` and omitted
    ``FILE_SHARE_DELETE`` blocks renaming/deleting the root directory while
    file restores use verified-handle rename. POSIX ``O_DIRECTORY`` pinning
    keeps the inode referenced but does not prevent renaming/replacing the
    pathname while subsequent restores remain path-based.
    """
    return os.name == "nt"


def _capture_directory_identity(directory: Path) -> tuple[int, int] | None:
    """
    Capture ``(st_dev, st_ino)`` for a real non-link directory.

    Fail-closed policy for persistent Undo: returns ``None`` for symbolic
    links, NTFS junctions, non-directories, inaccessible paths, or zero inodes
    so a reparse-point entry is never recorded as proof of its target identity.
    """
    try:
        if _is_link_or_junction(directory):
            return None
        dir_stat = os.lstat(directory)
    except OSError:
        return None
    if stat.S_ISLNK(dir_stat.st_mode) or not stat.S_ISDIR(dir_stat.st_mode):
        return None
    if os.name == "nt":
        attrs = getattr(dir_stat, "st_file_attributes", 0)
        tag = getattr(dir_stat, "st_reparse_tag", 0)
        if (attrs & _REPARSE_POINT_ATTR) and tag in (_SYMLINK_TAG, _MOUNT_POINT_TAG):
            return None
    if not dir_stat.st_ino or dir_stat.st_ino <= 0:
        return None
    return (dir_stat.st_dev, dir_stat.st_ino)


@contextlib.contextmanager
def _pin_directory(
    directory: Path,
    expected_identity: tuple[int, int],
):
    """
    Open and pin a real non-link directory handle for the duration of Undo.

    - Windows: opens with ``FILE_FLAG_BACKUP_SEMANTICS |
      FILE_FLAG_OPEN_REPARSE_POINT`` and omits ``FILE_SHARE_DELETE`` so the
      root directory cannot be renamed or deleted while held, verifies handle
      reparse tags via ``GetFileInformationByHandleEx``, and checks
      ``os.fstat()`` matches ``expected_identity``.
    - POSIX: opens with ``O_RDONLY | O_DIRECTORY | O_NOFOLLOW`` and checks
      ``os.fstat()`` matches ``expected_identity``. (Note: POSIX keeps the
      inode referenced but does not block renaming the pathname itself.)
    """
    expected_dev, expected_ino = expected_identity
    if expected_ino <= 0:
        raise OSError(f"Invalid expected directory identity for: {directory}")

    if os.name == "nt":
        import ctypes
        import ctypes.wintypes as wt
        import msvcrt

        class _FileAttributeTagInfo(ctypes.Structure):
            _fields_ = [
                ("FileAttributes", wt.DWORD),
                ("ReparseTag", wt.DWORD),
            ]

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateFileW.argtypes = [
            wt.LPCWSTR,
            wt.DWORD,
            wt.DWORD,
            wt.LPVOID,
            wt.DWORD,
            wt.DWORD,
            wt.HANDLE,
        ]
        kernel32.CreateFileW.restype = wt.HANDLE
        kernel32.GetFileInformationByHandleEx.argtypes = [
            wt.HANDLE,
            ctypes.c_int,
            wt.LPVOID,
            wt.DWORD,
        ]
        kernel32.GetFileInformationByHandleEx.restype = wt.BOOL
        kernel32.CloseHandle.argtypes = [wt.HANDLE]
        kernel32.CloseHandle.restype = wt.BOOL

        invalid_handle = ctypes.c_void_p(-1).value
        handle = kernel32.CreateFileW(
            str(directory),
            _WIN_GENERIC_READ,
            _WIN_FILE_SHARE_READ | _WIN_FILE_SHARE_WRITE,
            None,
            _WIN_OPEN_EXISTING,
            _WIN_FILE_FLAG_BACKUP_SEMANTICS | _WIN_FILE_FLAG_OPEN_REPARSE_POINT,
            None,
        )
        if handle in (None, 0, invalid_handle):
            win_error = ctypes.get_last_error()
            raise ctypes.WinError(win_error)

        fd = -1
        try:
            tag_info = _FileAttributeTagInfo()
            ok = kernel32.GetFileInformationByHandleEx(
                handle,
                _WIN_FILE_ATTRIBUTE_TAG_INFO_CLASS,
                ctypes.byref(tag_info),
                ctypes.sizeof(tag_info),
            )
            if not ok:
                win_error = ctypes.get_last_error()
                raise ctypes.WinError(win_error)

            attrs = int(tag_info.FileAttributes)
            tag = int(tag_info.ReparseTag)
            if not (attrs & _FILE_ATTRIBUTE_DIRECTORY):
                raise NotADirectoryError(f"Root path is not a directory: {directory}")
            if (attrs & _REPARSE_POINT_ATTR) and tag in (_SYMLINK_TAG, _MOUNT_POINT_TAG):
                raise OSError(
                    f"Refusing to pin symbolic-link or junction root directory: {directory}"
                )

            fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
            handle = None
            dir_stat = os.fstat(fd)
            if (
                not dir_stat.st_ino
                or dir_stat.st_dev != expected_dev
                or dir_stat.st_ino != expected_ino
            ):
                raise OSError(f"Root directory identity changed: {directory}")
            yield fd
        finally:
            if fd != -1:
                with contextlib.suppress(OSError):
                    os.close(fd)
            elif handle not in (None, 0, invalid_handle):
                kernel32.CloseHandle(handle)
        return

    open_flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(directory, open_flags)
    try:
        dir_stat = os.fstat(fd)
        if (
            not stat.S_ISDIR(dir_stat.st_mode)
            or not dir_stat.st_ino
            or dir_stat.st_dev != expected_dev
            or dir_stat.st_ino != expected_ino
        ):
            raise OSError(f"Root directory identity changed: {directory}")
        yield fd
    finally:
        with contextlib.suppress(OSError):
            os.close(fd)


def _stat_to_identity_tuple(file_stat: os.stat_result) -> tuple[int, int, int, int] | None:
    """Return ``(st_dev, st_ino, st_size, st_mtime_ns)`` when inode is positive."""
    if not file_stat.st_ino or file_stat.st_ino <= 0:
        return None
    if not stat.S_ISREG(file_stat.st_mode):
        return None
    return (
        file_stat.st_dev,
        file_stat.st_ino,
        file_stat.st_size,
        file_stat.st_mtime_ns,
    )


def _preserve_metadata_best_effort(
    destination: Path,
    src_stat: os.stat_result,
    *,
    dst_fd: int | None = None,
    expected_dev_ino: tuple[int, int] | None = None,
) -> None:
    """Apply best-effort timestamps and mode bits without touching replaced paths."""
    if dst_fd is not None and os.utime in os.supports_fd:
        with contextlib.suppress(OSError, NotImplementedError):
            os.utime(
                dst_fd,
                ns=(src_stat.st_atime_ns, src_stat.st_mtime_ns),
            )
    elif expected_dev_ino is not None:
        try:
            current = os.lstat(destination)
            if (
                not _is_link_or_junction(destination)
                and stat.S_ISREG(current.st_mode)
                and (current.st_dev, current.st_ino) == expected_dev_ino
            ):
                with contextlib.suppress(OSError, NotImplementedError):
                    os.utime(
                        destination,
                        ns=(src_stat.st_atime_ns, src_stat.st_mtime_ns),
                    )
        except OSError:
            pass
    else:
        with contextlib.suppress(OSError, NotImplementedError):
            os.utime(
                destination,
                ns=(src_stat.st_atime_ns, src_stat.st_mtime_ns),
            )

    if os.name != "nt":
        if dst_fd is not None and hasattr(os, "fchmod"):
            with contextlib.suppress(OSError, NotImplementedError):
                os.fchmod(dst_fd, stat.S_IMODE(src_stat.st_mode))
        else:
            with contextlib.suppress(OSError, NotImplementedError):
                os.chmod(destination, stat.S_IMODE(src_stat.st_mode))


def _unlink_if_same_file(
    path: Path,
    expected_dev: int,
    expected_ino: int,
) -> bool:
    """
    Remove ``path`` only if ``os.lstat(path)`` still matches the expected
    regular non-link ``(st_dev, st_ino)`` identity.

    Returns True when unlinked, False when skipped because the entry is
    missing, replaced, linked, lacks a usable inode, or cannot be inspected.

    Note: ``lstat()`` followed by ``unlink()`` is NOT an atomic conditional
    unlink syscall; it prevents deleting an already-replaced file while
    leaving an unavoidable residual user-space race window.
    """
    if not expected_ino:
        return False

    try:
        current = os.lstat(path)
    except OSError:
        return False

    if (
        _is_link_or_junction(path)
        or not stat.S_ISREG(current.st_mode)
        or current.st_dev != expected_dev
        or current.st_ino != expected_ino
    ):
        return False

    try:
        os.unlink(path)
        return True
    except OSError:
        return False


def _matches_expected_identity(
    file_stat: os.stat_result,
    expected_identity: tuple[int, int, int, int],
) -> bool:
    """
    Return True when ``file_stat`` matches ``(st_dev, st_ino, st_size, st_mtime_ns)``.

    Fails closed (returns False) when the expected inode is 0 or unavailable.
    """
    expected_dev, expected_ino, expected_size, expected_mtime_ns = expected_identity
    if not expected_ino:
        return False

    return (
        file_stat.st_dev == expected_dev
        and file_stat.st_ino == expected_ino
        and file_stat.st_size == expected_size
        and file_stat.st_mtime_ns == expected_mtime_ns
    )


def _open_source_windows_no_follow(
    source: Path,
    *,
    for_rename: bool = False,
) -> int:
    """
    Open ``source`` on Windows without following symlinks or junctions using
    ``CreateFileW(..., FILE_FLAG_OPEN_REPARSE_POINT)``.

    Omits ``FILE_SHARE_DELETE`` so the opened file cannot be renamed or
    deleted while the handle is held, and verifies the opened handle via
    ``GetFileInformationByHandleEx`` before returning a CRT file descriptor.
    When ``for_rename`` is True, requests ``DELETE`` access so the caller can
    atomically rename the verified handle via ``SetFileInformationByHandle``.
    """
    import ctypes
    import ctypes.wintypes as wt
    import msvcrt

    class _FileAttributeTagInfo(ctypes.Structure):
        _fields_ = [
            ("FileAttributes", wt.DWORD),
            ("ReparseTag", wt.DWORD),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.argtypes = [
        wt.LPCWSTR,
        wt.DWORD,
        wt.DWORD,
        wt.LPVOID,
        wt.DWORD,
        wt.DWORD,
        wt.HANDLE,
    ]
    kernel32.CreateFileW.restype = wt.HANDLE
    kernel32.GetFileInformationByHandleEx.argtypes = [
        wt.HANDLE,
        ctypes.c_int,
        wt.LPVOID,
        wt.DWORD,
    ]
    kernel32.GetFileInformationByHandleEx.restype = wt.BOOL
    kernel32.CloseHandle.argtypes = [wt.HANDLE]
    kernel32.CloseHandle.restype = wt.BOOL

    desired_access = _WIN_GENERIC_READ | (_WIN_DELETE if for_rename else 0)
    invalid_handle = ctypes.c_void_p(-1).value
    handle = kernel32.CreateFileW(
        str(source),
        desired_access,
        _WIN_FILE_SHARE_READ | _WIN_FILE_SHARE_WRITE,
        None,
        _WIN_OPEN_EXISTING,
        _WIN_FILE_FLAG_OPEN_REPARSE_POINT,
        None,
    )
    if handle in (None, 0, invalid_handle):
        win_error = ctypes.get_last_error()
        raise ctypes.WinError(win_error)

    try:
        tag_info = _FileAttributeTagInfo()
        ok = kernel32.GetFileInformationByHandleEx(
            handle,
            _WIN_FILE_ATTRIBUTE_TAG_INFO_CLASS,
            ctypes.byref(tag_info),
            ctypes.sizeof(tag_info),
        )
        if not ok:
            win_error = ctypes.get_last_error()
            raise ctypes.WinError(win_error)

        attrs = int(tag_info.FileAttributes)
        tag = int(tag_info.ReparseTag)

        if attrs & _FILE_ATTRIBUTE_DIRECTORY:
            raise OSError(f"Source path is not a regular file: {source}")

        if (attrs & _REPARSE_POINT_ATTR) and tag in (_SYMLINK_TAG, _MOUNT_POINT_TAG):
            raise OSError(f"Refusing to move symbolic link or junction: {source}")

        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
        handle = None
        return fd
    finally:
        if handle not in (None, 0, invalid_handle):
            kernel32.CloseHandle(handle)


def _rename_windows_verified_handle(
    source: Path,
    destination: Path,
    expected_identity: tuple[int, int, int, int],
) -> tuple[int, int, int, int] | None:
    """
    Open ``source`` without following symlinks/junctions, verify its handle
    identity via ``os.fstat()``, atomically rename the verified handle with
    ``ReplaceIfExists = False`` (no-clobber), and return the post-rename
    ``(st_dev, st_ino, st_size, st_mtime_ns)`` captured from that SAME handle
    before closing it.
    """
    import ctypes
    import ctypes.wintypes as wt
    import msvcrt

    src_fd = _open_source_windows_no_follow(source, for_rename=True)
    try:
        src_stat = os.fstat(src_fd)
        if not stat.S_ISREG(src_stat.st_mode):
            raise OSError(f"Source path is not a regular file: {source}")

        if not _matches_expected_identity(src_stat, expected_identity):
            raise _SourceIdentityChangedError(
                f"Source file identity changed since planning: {source}"
            )

        dst_str = str(destination)
        dst_bytes = dst_str.encode("utf-16-le")
        if len(dst_bytes) > 0xFFFFFFFF:
            raise OSError(f"Destination path exceeds Win32 FileNameLength limit: {destination}")

        # Size FileName by UTF-16-LE code units (not Python code points) and copy
        # raw bytes with memmove so non-BMP characters (e.g., emoji surrogate
        # pairs) never truncate or raise ValueError.
        wchar_count = (len(dst_bytes) // 2) + 1

        class _FileRenameInfo(ctypes.Structure):
            _fields_ = [
                ("ReplaceIfExists", wt.BOOLEAN),
                ("RootDirectory", wt.HANDLE),
                ("FileNameLength", wt.DWORD),
                ("FileName", ctypes.c_uint16 * wchar_count),
            ]

        rename_info = _FileRenameInfo()
        rename_info.ReplaceIfExists = False
        rename_info.RootDirectory = None
        rename_info.FileNameLength = len(dst_bytes)
        ctypes.memmove(ctypes.addressof(rename_info.FileName), dst_bytes, len(dst_bytes))

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.SetFileInformationByHandle.argtypes = [
            wt.HANDLE,
            ctypes.c_int,
            wt.LPVOID,
            wt.DWORD,
        ]
        kernel32.SetFileInformationByHandle.restype = wt.BOOL

        handle = msvcrt.get_osfhandle(src_fd)
        ok = kernel32.SetFileInformationByHandle(
            handle,
            _WIN_FILE_RENAME_INFO_CLASS,
            ctypes.byref(rename_info),
            ctypes.sizeof(rename_info),
        )
        if not ok:
            win_error = ctypes.get_last_error()
            if win_error in (_WINDOWS_ERROR_ALREADY_EXISTS, _WINDOWS_ERROR_FILE_EXISTS):
                raise FileExistsError(f"Destination already exists: {destination}")
            raise ctypes.WinError(win_error)

        # Capture post-rename identity directly from the still-open verified
        # handle so a concurrent replacement at ``destination`` can never
        # contaminate persistent Undo history.
        post_stat = os.fstat(src_fd)
        return _stat_to_identity_tuple(post_stat)
    finally:
        os.close(src_fd)


def _cross_volume_move_no_clobber(
    source: Path,
    destination: Path,
    *,
    expected_identity: tuple[int, int, int, int] | None = None,
) -> tuple[int, int, int, int] | None:
    """
    Move one regular file across volumes using exclusive destination creation.

    Safety guarantees:
        - Opens ``source`` without following symlinks/junctions (``O_NOFOLLOW``
          on POSIX; Win32 ``CreateFileW`` with ``FILE_FLAG_OPEN_REPARSE_POINT``
          and handle-level reparse-tag verification on Windows).
        - When ``expected_identity`` is provided, verifies ``os.fstat(src_fd)``
          on the opened handle before creating or writing ``destination``.
        - Opens ``destination`` with ``O_CREAT | O_EXCL`` so an existing file,
          directory, symlink, or junction is never overwritten.
        - Keeps the created destination handle open through source unlink and
          reads the final returned identity from ``os.fstat(dst_file.fileno())``
          so a concurrent path replacement can never become the recorded identity.
        - Closes the destination handle before cleanup unlink so Windows never
          fails cleanup due to an open handle.
        - Verifies ``source`` identity and metadata before unlinking it; keeps
          both files if identity changed or cannot be verified.
    """
    if _is_link_or_junction(source):
        raise OSError(f"Refusing to move symbolic link or junction: {source}")

    open_read_flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    open_write_flags = (
        os.O_WRONLY
        | os.O_CREAT
        | os.O_EXCL
        | getattr(os, "O_BINARY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
    )

    if os.name == "nt":
        src_fd = _open_source_windows_no_follow(source)
    else:
        src_fd = os.open(source, open_read_flags)

    dst_fd = -1
    dst_file = None
    created_destination = False
    src_stat: os.stat_result | None = None
    created_dst_stat: os.stat_result | None = None
    final_identity: tuple[int, int, int, int] | None = None
    copied_bytes = 0

    try:
        src_stat = os.fstat(src_fd)
        if not stat.S_ISREG(src_stat.st_mode):
            raise OSError(f"Source path is not a regular file: {source}")

        if expected_identity is not None and not _matches_expected_identity(
            src_stat, expected_identity
        ):
            raise _SourceIdentityChangedError(
                f"Source file identity changed since planning: {source}"
            )

        try:
            dst_fd = os.open(destination, open_write_flags, 0o600)
        except FileExistsError:
            raise FileExistsError(f"Destination already exists: {destination}") from None
        except PermissionError:
            # Windows CRT raises PermissionError for O_CREAT | O_EXCL against
            # an existing directory. Translate when the destination already exists.
            if _entry_exists_no_follow(destination):
                raise FileExistsError(f"Destination already exists: {destination}") from None
            raise

        created_destination = True
        with contextlib.suppress(OSError):
            created_dst_stat = os.fstat(dst_fd)

        src_file = os.fdopen(src_fd, "rb")
        src_fd = -1
        dst_file = os.fdopen(dst_fd, "wb")
        dst_fd = -1

        with src_file:
            while True:
                chunk = src_file.read(_COPY_BUFFER_SIZE)
                if not chunk:
                    break
                dst_file.write(chunk)
                copied_bytes += len(chunk)

        dst_file.flush()
        os.fsync(dst_file.fileno())
        dst_stat = os.fstat(dst_file.fileno())

        if copied_bytes != src_stat.st_size or dst_stat.st_size != copied_bytes:
            raise OSError(f"Copied file size verification failed: {source} -> {destination}")

        # Verify source identity and contents were not altered during the copy.
        try:
            current_src_stat = os.lstat(source)
        except OSError as error:
            # Keep both files untouched on verification failure (do not unlink copy).
            created_destination = False
            raise OSError(f"Could not verify source file before removal: {source}") from error

        if (
            _is_link_or_junction(source)
            or not stat.S_ISREG(current_src_stat.st_mode)
            or current_src_stat.st_dev != src_stat.st_dev
            or current_src_stat.st_ino != src_stat.st_ino
            or current_src_stat.st_size != src_stat.st_size
            or current_src_stat.st_mtime_ns != src_stat.st_mtime_ns
        ):
            # Preserve both files so neither the original snapshot nor the replacement is lost.
            created_destination = False
            raise OSError(f"Source file changed during cross-volume move: {source}")

        os.unlink(source)

        expected_dev_ino = (
            (created_dst_stat.st_dev, created_dst_stat.st_ino)
            if created_dst_stat is not None and created_dst_stat.st_ino > 0
            else None
        )
        _preserve_metadata_best_effort(
            destination,
            src_stat,
            dst_fd=dst_file.fileno(),
            expected_dev_ino=expected_dev_ino,
        )

        # Read final identity directly from the still-open created destination
        # handle — NEVER from a post-close pathname lookup.
        final_stat = os.fstat(dst_file.fileno())
        final_identity = _stat_to_identity_tuple(final_stat)
        created_destination = False
        return final_identity

    except BaseException:
        if src_fd != -1:
            with contextlib.suppress(OSError):
                os.close(src_fd)
        if dst_file is not None:
            with contextlib.suppress(OSError):
                dst_file.close()
            dst_file = None
        if dst_fd != -1:
            with contextlib.suppress(OSError):
                os.close(dst_fd)
        if created_destination and created_dst_stat is not None:
            _unlink_if_same_file(
                destination,
                created_dst_stat.st_dev,
                created_dst_stat.st_ino,
            )
        raise
    finally:
        if dst_file is not None:
            with contextlib.suppress(OSError):
                dst_file.close()


def _no_clobber_move(
    source: Path,
    destination: Path,
    *,
    expected_identity: tuple[int, int, int, int] | None = None,
) -> tuple[int, int, int, int] | None:
    """
    Move ``source`` to ``destination`` without overwriting an existing entry.

    Returns the verified post-move ``(st_dev, st_ino, st_size, st_mtime_ns)``
    identity obtained from the actual moved/created file handle whenever
    supported, or ``None`` when unavailable (never a blind post-close lstat).
    """
    if os.name == "nt":
        if expected_identity is not None:
            try:
                return _rename_windows_verified_handle(source, destination, expected_identity)
            except FileExistsError:
                raise FileExistsError(f"Destination already exists: {destination}") from None
            except OSError as error:
                if _is_cross_device_error(error):
                    return _cross_volume_move_no_clobber(
                        source,
                        destination,
                        expected_identity=expected_identity,
                    )
                raise

        try:
            os.rename(source, destination)
            return None
        except FileExistsError:
            raise FileExistsError(f"Destination already exists: {destination}") from None
        except OSError as error:
            if _is_cross_device_error(error):
                return _cross_volume_move_no_clobber(source, destination)
            raise

    src_stat_before = os.lstat(source)
    if _is_link_or_junction(source) or not stat.S_ISREG(src_stat_before.st_mode):
        raise OSError(f"Refusing to move non-regular or linked source: {source}")

    if expected_identity is not None and not _matches_expected_identity(
        src_stat_before, expected_identity
    ):
        raise _SourceIdentityChangedError(f"Source file identity changed since planning: {source}")

    try:
        if os.link in os.supports_follow_symlinks:
            os.link(source, destination, follow_symlinks=False)
        else:
            os.link(source, destination)
    except FileExistsError:
        raise FileExistsError(f"Destination already exists: {destination}") from None
    except OSError as error:
        if _is_cross_device_error(error) or error.errno in _HARDLINK_UNSUPPORTED_ERRNOS:
            return _cross_volume_move_no_clobber(
                source,
                destination,
                expected_identity=expected_identity,
            )
        raise

    try:
        dst_stat = os.lstat(destination)
        src_stat_after = os.lstat(source)
    except OSError as error:
        raise OSError(f"Could not verify linked files before removal: {source}") from error
    else:
        if (
            _is_link_or_junction(source)
            or _is_link_or_junction(destination)
            or src_stat_after.st_dev != src_stat_before.st_dev
            or src_stat_after.st_ino != src_stat_before.st_ino
            or dst_stat.st_dev != src_stat_after.st_dev
            or dst_stat.st_ino != src_stat_after.st_ino
            or (
                expected_identity is not None
                and not _matches_expected_identity(src_stat_after, expected_identity)
            )
        ):
            # Preserve both entries if identity cannot be confirmed.
            raise OSError(f"Source or destination changed during move: {source}")

        try:
            os.unlink(source)
        except OSError:
            _unlink_if_same_file(destination, dst_stat.st_dev, dst_stat.st_ino)
            raise

        return _stat_to_identity_tuple(dst_stat)


def _move_file(
    source: Path,
    destination: Path,
    *,
    expected_identity: tuple[int, int, int, int] | None = None,
) -> tuple[int, int, int, int] | None:
    """
    Move one safe regular file to a destination without overwriting it.

    Returns the verified post-move ``(st_dev, st_ino, st_size, st_mtime_ns)``
    identity obtained from the moved/created handle when available, or ``None``.
    """
    if not _is_safe_regular_file(source):
        raise FileNotFoundError(f"Source file is no longer available: {source}")

    _validate_directory_chain(
        destination.parent,
        stop_at=destination.parent,
        allow_missing=False,
        include_stop=True,
    )

    try:
        destination_exists = _entry_exists_strict(destination)
    except OSError as error:
        raise OSError(f"Could not check destination path: {destination}") from error

    if destination_exists:
        raise FileExistsError(f"Destination already exists: {destination}")

    if expected_identity is not None:
        moved_identity = _no_clobber_move(source, destination, expected_identity=expected_identity)
    else:
        moved_identity = _no_clobber_move(source, destination)

    # Never silently accept a move that leaves the source in place or cannot
    # confirm source removal.
    try:
        source_still_exists = _entry_exists_strict(source)
    except OSError as error:
        raise OSError(f"Could not verify file move completed safely: {source}") from error

    if source_still_exists:
        raise OSError(f"File move did not complete safely: {source} -> {destination}")

    return moved_identity


def _restore_single_move(
    source: Path,
    destination: Path,
    *,
    root: Path | None = None,
    expected_identity: tuple[int, int, int, int] | None = None,
) -> bool:
    """
    Safely restore one moved file from ``destination`` back to ``source``.

    Selected-root policy:
        - When ``root`` is explicitly provided (or inferred as a non-anchor
          boundary containing both paths), that root itself is trusted even if
          it is a symlink or junction, while every descendant directory below
          it is rejected if linked.
        - Paths outside an explicit ``root`` are always rejected.
        - Existing source entries are never overwritten; uses
          ``_no_clobber_move()`` to prevent overwrites during races.
        - When ``expected_identity`` is provided, fails closed unless
          ``destination`` matches ``(st_dev, st_ino, st_size, st_mtime_ns)``
          with a positive inode, and forwards the identity into
          ``_no_clobber_move()`` (verified-handle rename on Windows).

    Returns True only when the file was restored.
    """
    if expected_identity is not None and expected_identity[1] <= 0:
        return False

    try:
        boundary, _is_explicit = _resolve_restore_boundary(source, destination, root=root)
        if boundary is not None and (not boundary.exists() or not boundary.is_dir()):
            return False

        # --------------------------------------------------------------------
        # Destination and its descendant parent directories must be safe.
        # --------------------------------------------------------------------
        _validate_directory_chain(
            destination.parent,
            stop_at=boundary,
            allow_missing=False,
            include_stop=False,
        )
    except OSError:
        return False

    if not _is_safe_destination_file(destination):
        return False

    if expected_identity is not None:
        try:
            dst_stat = os.lstat(destination)
        except OSError:
            return False
        if not _matches_expected_identity(dst_stat, expected_identity):
            return False

    # --------------------------------------------------------------------
    # Never overwrite an existing source entry or restore through a
    # symbolic link/junction below the boundary. Fail closed on OSError.
    # --------------------------------------------------------------------

    try:
        if _entry_exists_strict(source):
            return False

        _validate_directory_chain(
            source.parent,
            stop_at=boundary,
            allow_missing=True,
            include_stop=False,
        )
    except OSError:
        return False

    # --------------------------------------------------------------------
    # Attempt restoration without clobbering.
    # --------------------------------------------------------------------

    try:
        source.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        # Re-validate directory chains and endpoints immediately before move.
        _validate_directory_chain(
            source.parent,
            stop_at=boundary,
            allow_missing=False,
            include_stop=False,
        )
        _validate_directory_chain(
            destination.parent,
            stop_at=boundary,
            allow_missing=False,
            include_stop=False,
        )

        if not _is_safe_destination_file(destination):
            return False

        if _entry_exists_strict(source):
            return False

        if expected_identity is not None:
            dst_stat = os.lstat(destination)
            if not _matches_expected_identity(dst_stat, expected_identity):
                return False
            _no_clobber_move(destination, source, expected_identity=expected_identity)
        else:
            _no_clobber_move(destination, source)
        return True

    except OSError:
        return False
