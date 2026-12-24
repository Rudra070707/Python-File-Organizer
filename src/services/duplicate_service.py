"""Read-only, identity-verified Exact Duplicate Finder service (WP6-C2 / WP6-C4 / WP6-C5).

Safety guarantees:
    - Non-recursive top-level ``os.scandir()`` enumeration by default.
    - Optional iterative (stack-based, recursion-limit-free) recursive traversal
      when explicitly requested (``recursive=True``).
    - Supports single-folder (``scan_folder``) and multi-folder (``scan_folders``)
      exact duplicate detection through one shared staged pipeline.
    - Rejects symlink, NTFS junction, and reparse-point roots, nested
      directories, and entries using no-follow checks.
    - Deduplicates identical physical directories by ``(st_dev, st_ino)`` across
      both repeated roots and overlapping recursive trees so no directory is
      scanned twice.
    - Keeps nested/overlapping distinct roots separate in non-recursive mode
      with an explicit warning; in recursive mode scans overlapping trees once
      (shallowest-first) and records ``SKIPPED_OVERLAP`` diagnostics.
    - Opens hash candidates using ``safe_fs._open_source_windows_no_follow()``
      on Windows (``FILE_FLAG_OPEN_REPARSE_POINT``, omitting
      ``FILE_SHARE_DELETE``, handle reparse-tag verification) and
      ``O_RDONLY | O_NOFOLLOW`` on POSIX (fails closed if unavailable).
    - Verifies ``(st_dev, st_ino, st_size, st_mtime_ns)`` before opening,
      on the opened descriptor before reading, on the descriptor after reading,
      and via post-read ``os.lstat()``. Unstable or replaced files are never
      placed in a duplicate group.
    - Streams file contents in bounded chunks (default 1 MiB).
    - Classifies hard-link aliases sharing ``(st_dev, st_ino)`` separately
      rather than reporting them as reclaimable duplicates.
    - Strictly read-only: never modifies, moves, renames, copies, or deletes
      any file and never writes history or Undo entries.
"""

from __future__ import annotations

import contextlib
import hashlib
import logging
import math
import os
import stat
import threading
import time
from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

if __package__ and "." in __package__:
    from ..core import planner as _planner
    from ..core import rules as _rules
    from ..core import safe_fs as _safe_fs
    from ..core.constants import PathLike
    from ..core.duplicates import (
        DEFAULT_HASH_CHUNK_BYTES,
        DuplicateDirectoryOutcome,
        DuplicateDirectoryStatus,
        DuplicateEntryStatus,
        DuplicateFileEntry,
        DuplicateGroup,
        DuplicateRootOutcome,
        DuplicateRootStatus,
        DuplicateScanResult,
        DuplicateScanStatus,
    )
    from ..core.models import (
        OperationCancelledError,
        OperationPhase,
        ProgressCallback,
        ProgressEvent,
        SourceIdentity,
        emit_progress,
    )
    from ..infrastructure.logging_setup import redact_path, safe_log
else:
    from core import planner as _planner
    from core import rules as _rules
    from core import safe_fs as _safe_fs
    from core.constants import PathLike
    from core.duplicates import (
        DEFAULT_HASH_CHUNK_BYTES,
        DuplicateDirectoryOutcome,
        DuplicateDirectoryStatus,
        DuplicateEntryStatus,
        DuplicateFileEntry,
        DuplicateGroup,
        DuplicateRootOutcome,
        DuplicateRootStatus,
        DuplicateScanResult,
        DuplicateScanStatus,
    )
    from core.models import (
        OperationCancelledError,
        OperationPhase,
        ProgressCallback,
        ProgressEvent,
        SourceIdentity,
        emit_progress,
    )
    from infrastructure.logging_setup import redact_path, safe_log

_NO_EXTENSION_LABEL = "(No extension)"
_PROGRESS_INTERVAL_ENTRIES = 200
_PROGRESS_INTERVAL_SECONDS = 0.1
_MAX_WARNING_SAMPLES = 100
_MAX_UNSTABLE_SAMPLES = 100
_MAX_DIRECTORY_OUTCOME_SAMPLES = 500


def _relative_dir_label(path: Path, root: Path) -> str:
    """Return a normalized relative path string for ``path`` under ``root``."""
    try:
        rel = os.path.relpath(str(path), str(root))
    except ValueError:
        return str(path)
    return "." if rel in ("", ".") else rel.replace("\\", "/")


def _is_cancelled(cancel_event: threading.Event | None) -> bool:
    return cancel_event is not None and cancel_event.is_set()


def _format_mtime(mtime: float | None) -> tuple[str | None, float | None]:
    if mtime is None or not math.isfinite(mtime) or mtime <= 0:
        return (None, None)
    try:
        dt = datetime.fromtimestamp(mtime, tz=UTC)
        return (dt.isoformat(timespec="seconds"), float(mtime))
    except (OSError, ValueError, OverflowError):
        return (None, None)


def _extension_label(filename: str) -> str:
    ext = _rules.get_extension_with_compound(filename, case_sensitive=False)
    return ext if ext else _NO_EXTENSION_LABEL


def _open_candidate_no_follow(path: Path) -> int:
    """
    Open ``path`` for binary read without following symlinks or junctions.

    Fails closed rather than falling back to unsafe path-based opens.
    """
    if os.name == "nt":
        return _safe_fs._open_source_windows_no_follow(path, for_rename=False)
    o_nofollow = getattr(os, "O_NOFOLLOW", None)
    if o_nofollow is None:
        raise OSError(f"Platform does not support O_NOFOLLOW safe opening for: {path}")
    flags = os.O_RDONLY | o_nofollow | getattr(os, "O_BINARY", 0)
    return os.open(path, flags)


def _normalize_root_no_follow(folder: PathLike) -> Path:
    """Return an absolute normalized Path without resolving symlinks or junctions."""
    raw = _safe_fs._normalize_path(folder)
    raw_str = str(raw).strip()
    if not raw_str:
        raise ValueError("Scan root folder path must not be empty.")
    abs_str = os.path.abspath(raw_str)
    return Path(abs_str)


def _validate_root_no_follow(folder: PathLike) -> tuple[Path, tuple[int, int]]:
    """
    Validate a scan root strictly without following symlinks, junctions, or
    other reparse points, and return ``(normalized_path, (dev, ino))``.
    """
    raw = _safe_fs._normalize_path(folder)
    raw_str = str(raw).strip()
    if not raw_str:
        raise ValueError("Scan root folder path must not be empty.")
    if _safe_fs._is_link_or_junction(raw):
        raise OSError(f"Refusing to follow symlink or junction scan root: {raw}")
    root = Path(os.path.abspath(raw_str))
    if _safe_fs._is_link_or_junction(root):
        raise OSError(f"Refusing to follow symlink or junction scan root: {root}")
    try:
        lstat_res = os.lstat(root)
    except FileNotFoundError as error:
        raise FileNotFoundError(f"The selected folder does not exist: {root}") from error
    except PermissionError as error:
        raise PermissionError("Permission denied while accessing the selected folder.") from error
    except OSError as error:
        raise OSError(f"Could not inspect the selected folder: {error}") from error

    if _planner._is_reparse_or_link_stat(lstat_res):
        raise OSError(f"Refusing to follow reparse-point or symlink scan root: {root}")
    if not stat.S_ISDIR(lstat_res.st_mode):
        raise NotADirectoryError(f"The selected path is not a folder: {root}")

    identity = _safe_fs._capture_directory_identity(root)
    if identity is None:
        raise OSError(f"Could not verify directory identity for scan root: {root}")
    return (root, identity)


def _is_nested_path(parent: Path, child: Path) -> bool:
    """Return True when ``child`` is strictly inside ``parent`` (case-insensitive on Windows)."""
    p_norm = Path(os.path.normcase(str(parent)))
    c_norm = Path(os.path.normcase(str(child)))
    if p_norm == c_norm:
        return False
    try:
        c_norm.relative_to(p_norm)
        return True
    except ValueError:
        return False


def _detect_overlapping_roots(roots: Sequence[Path]) -> list[tuple[Path, Path]]:
    """Return sorted ``(parent, child)`` pairs for nested distinct scan roots."""
    overlaps: list[tuple[Path, Path]] = []
    for i, a in enumerate(roots):
        for j, b in enumerate(roots):
            if i != j and _is_nested_path(a, b):
                overlaps.append((a, b))
    overlaps.sort(key=lambda pair: (str(pair[0]).casefold(), str(pair[1]).casefold()))
    return overlaps


def normalize_duplicate_roots(folders: Sequence[PathLike]) -> tuple[list[Path], list[str]]:
    """
    Lightweight UI helper to normalize and deduplicate folder selections by
    absolute path (case-insensitive on Windows) without traversing directories.

    Returns ``(unique_roots, duplicate_warnings)``.
    """
    unique: list[Path] = []
    seen_keys: set[str] = set()
    warnings: list[str] = []
    for folder in folders:
        try:
            root = _normalize_root_no_follow(folder)
        except ValueError:
            continue
        key = os.path.normcase(str(root))
        if key in seen_keys:
            warnings.append(f"Duplicate folder skipped: {root}")
            continue
        seen_keys.add(key)
        unique.append(root)
    return (unique, warnings)


class DuplicateService:
    """Staged, read-only exact duplicate detector backed by SHA-256 streaming."""

    def __init__(self, *, logger: logging.Logger | None = None) -> None:
        self._logger = logger

    def scan_folder(
        self,
        folder: PathLike,
        *,
        recursive: bool = False,
        chunk_size: int = DEFAULT_HASH_CHUNK_BYTES,
        cancel_event: threading.Event | None = None,
        progress_callback: ProgressCallback | None = None,
    ) -> DuplicateScanResult:
        """
        Scan regular files in ``folder`` for exact SHA-256 duplicates.

        Non-recursive (top-level only) by default. Pass ``recursive=True`` to
        traverse nested non-link subdirectories iteratively.

        Raises:
            OperationCancelledError:
                If ``cancel_event`` is triggered before or during scanning/hashing.
            FileNotFoundError, NotADirectoryError, PermissionError, OSError:
                If ``folder`` itself cannot be accessed or enumerated.
        """
        return self._scan_roots_impl(
            (folder,),
            single_folder_mode=True,
            recursive=bool(recursive),
            chunk_size=chunk_size,
            cancel_event=cancel_event,
            progress_callback=progress_callback,
        )

    def scan_folders(
        self,
        folders: Sequence[PathLike],
        *,
        recursive: bool = False,
        chunk_size: int = DEFAULT_HASH_CHUNK_BYTES,
        cancel_event: threading.Event | None = None,
        progress_callback: ProgressCallback | None = None,
    ) -> DuplicateScanResult:
        """
        Scan regular files across multiple selected folders for exact SHA-256
        duplicates, including duplicates spanning different roots/volumes.

        Non-recursive (top-level only) by default. Pass ``recursive=True`` to
        traverse nested non-link subdirectories iteratively without following
        symlinks, NTFS junctions, or reparse points, and without scanning any
        physical directory twice across overlapping roots.
        """
        if not folders or isinstance(folders, (str, bytes, os.PathLike)):
            raise ValueError("Provide a non-empty sequence of folder paths to scan.")
        return self._scan_roots_impl(
            tuple(folders),
            single_folder_mode=False,
            recursive=bool(recursive),
            chunk_size=chunk_size,
            cancel_event=cancel_event,
            progress_callback=progress_callback,
        )

    def _scan_roots_impl(
        self,
        folders: Sequence[PathLike],
        *,
        single_folder_mode: bool,
        recursive: bool = False,
        chunk_size: int = DEFAULT_HASH_CHUNK_BYTES,
        cancel_event: threading.Event | None = None,
        progress_callback: ProgressCallback | None = None,
    ) -> DuplicateScanResult:
        if isinstance(chunk_size, bool) or not isinstance(chunk_size, int) or chunk_size <= 0:
            raise ValueError("chunk_size must be a positive integer.")

        if _is_cancelled(cancel_event):
            emit_progress(
                progress_callback,
                ProgressEvent(
                    phase=OperationPhase.CANCELLED,
                    completed=0,
                    status="cancelled",
                    message="Duplicate scan cancelled before starting.",
                ),
            )
            raise OperationCancelledError(
                "Duplicate scan was cancelled.",
                phase=OperationPhase.SCANNING,
            )

        scan_timestamp_iso = datetime.now(UTC).isoformat(timespec="seconds")
        total_start = time.perf_counter()
        last_progress_perf = total_start

        warnings: list[str] = []
        suppressed_warnings = 0
        unstable_files: list[DuplicateFileEntry] = []
        dir_outcomes_priority: list[DuplicateDirectoryOutcome] = []
        dir_outcomes_normal: list[DuplicateDirectoryOutcome] = []
        dir_outcomes_truncated = 0

        def record_warning(message: str) -> None:
            nonlocal suppressed_warnings
            if len(warnings) < _MAX_WARNING_SAMPLES:
                warnings.append(message)
            else:
                suppressed_warnings += 1

        def record_unstable(entry: DuplicateFileEntry) -> None:
            if len(unstable_files) < _MAX_UNSTABLE_SAMPLES:
                unstable_files.append(entry)

        def record_dir_outcome(outcome: DuplicateDirectoryOutcome) -> None:
            nonlocal dir_outcomes_truncated
            if outcome.status is DuplicateDirectoryStatus.SCANNED:
                if (
                    len(dir_outcomes_priority) + len(dir_outcomes_normal)
                    < _MAX_DIRECTORY_OUTCOME_SAMPLES
                ):
                    dir_outcomes_normal.append(outcome)
                else:
                    dir_outcomes_truncated += 1
            elif len(dir_outcomes_priority) < _MAX_DIRECTORY_OUTCOME_SAMPLES:
                dir_outcomes_priority.append(outcome)
                while (
                    len(dir_outcomes_priority) + len(dir_outcomes_normal)
                    > _MAX_DIRECTORY_OUTCOME_SAMPLES
                    and dir_outcomes_normal
                ):
                    dir_outcomes_normal.pop()
                    dir_outcomes_truncated += 1
            else:
                dir_outcomes_truncated += 1

        # ------------------------------------------------------------------
        # Stage 0 — Validate, canonicalize (no-follow), and deduplicate roots
        # ------------------------------------------------------------------
        effective_roots: list[tuple[Path, tuple[int, int]]] = []
        effective_root_paths: list[str] = []
        root_outcomes: list[DuplicateRootOutcome] = []
        seen_path_keys: set[str] = set()
        seen_dir_ids: dict[tuple[int, int], Path] = {}
        first_root_error: BaseException | None = None
        roots_failed = 0

        for raw_folder in folders:
            if _is_cancelled(cancel_event):
                emit_progress(
                    progress_callback,
                    ProgressEvent(
                        phase=OperationPhase.CANCELLED,
                        completed=0,
                        status="cancelled",
                        message="Duplicate scan cancelled during root validation.",
                    ),
                )
                raise OperationCancelledError(
                    "Duplicate scan was cancelled.",
                    phase=OperationPhase.SCANNING,
                )

            try:
                root, root_id = _validate_root_no_follow(raw_folder)
            except (
                FileNotFoundError,
                NotADirectoryError,
                PermissionError,
                OSError,
                ValueError,
            ) as error:
                if single_folder_mode:
                    raise
                if first_root_error is None:
                    first_root_error = error
                failed_label = str(raw_folder)
                with contextlib.suppress(ValueError):
                    failed_label = str(_normalize_root_no_follow(raw_folder))
                effective_root_paths.append(failed_label)
                roots_failed += 1
                msg = f"Root unavailable ({failed_label}): {error}"
                record_warning(msg)
                root_outcomes.append(
                    DuplicateRootOutcome(
                        root_path=failed_label,
                        status=DuplicateRootStatus.FAILED,
                        detail=str(error),
                    )
                )
                record_dir_outcome(
                    DuplicateDirectoryOutcome(
                        directory_path=failed_label,
                        source_root=failed_label,
                        relative_path=".",
                        status=DuplicateDirectoryStatus.FAILED,
                        is_root=True,
                        detail=str(error),
                    )
                )
                continue

            path_key = os.path.normcase(str(root))
            if path_key in seen_path_keys:
                msg = f"Duplicate folder skipped (already selected): {root}"
                record_warning(msg)
                root_outcomes.append(
                    DuplicateRootOutcome(
                        root_path=str(root),
                        status=DuplicateRootStatus.SKIPPED_DUPLICATE,
                        detail="Duplicate path entry already selected.",
                    )
                )
                continue

            if root_id in seen_dir_ids:
                first_match = seen_dir_ids[root_id]
                msg = (
                    f"Duplicate physical directory skipped ({root}); "
                    f"same directory as {first_match}."
                )
                record_warning(msg)
                root_outcomes.append(
                    DuplicateRootOutcome(
                        root_path=str(root),
                        status=DuplicateRootStatus.SKIPPED_DUPLICATE,
                        detail=f"Same physical directory as {first_match}.",
                    )
                )
                continue

            seen_path_keys.add(path_key)
            seen_dir_ids[root_id] = root
            effective_roots.append((root, root_id))
            effective_root_paths.append(str(root))

        if not effective_roots:
            if first_root_error is not None:
                raise first_root_error
            raise ValueError("No valid scan folders were provided.")

        overlaps = _detect_overlapping_roots([r for r, _id in effective_roots])
        has_overlapping_roots = bool(overlaps)
        if has_overlapping_roots:
            for parent_r, child_r in overlaps[:5]:
                if recursive:
                    record_warning(
                        f"Overlapping nested roots detected ({parent_r} and {child_r}); "
                        "each physical directory will be scanned once."
                    )
                else:
                    record_warning(
                        f"Overlapping nested roots kept separate (top-level only, non-recursive): "
                        f"{parent_r} and {child_r}."
                    )
            if len(overlaps) > 5:
                record_warning(f"... and {len(overlaps) - 5} additional overlapping root pair(s).")

        # In recursive mode, traverse shallowest roots first so overlapping child trees
        # are attributed deterministically to their enclosing selected root (while still
        # falling back to the child root if the parent fails before reaching it).
        traversal_roots = (
            sorted(effective_roots, key=lambda pair: (len(pair[0].parts), str(pair[0]).casefold()))
            if recursive
            else list(effective_roots)
        )
        total_roots = len(traversal_roots)

        # ------------------------------------------------------------------
        # Stage A — Iterative safe enumeration & shared size bucketing
        # ------------------------------------------------------------------
        mode_label = "recursively" if recursive else "top-level"
        emit_progress(
            progress_callback,
            ProgressEvent(
                phase=OperationPhase.SCANNING,
                completed=0,
                total=total_roots if total_roots > 1 else None,
                status="in_progress",
                message=(
                    f"Enumerating {total_roots} selected folder(s) ({mode_label})..."
                    if total_roots > 1
                    else f"Enumerating files ({mode_label})..."
                ),
            ),
        )
        safe_log(
            self._logger,
            logging.INFO,
            "duplicate_scan_started",
            root_count=total_roots,
            recursive=recursive,
            folder=redact_path(str(traversal_roots[0][0])),
            chunk_bytes=chunk_size,
        )

        enum_start = time.perf_counter()
        # Tuple: (filename, path, size, mtime, source_root, rel_path, found_recursively)
        size_buckets: dict[int, list[tuple[str, Path, int, float | None, str, str, bool]]] = (
            defaultdict(list)
        )
        files_examined = 0
        files_skipped = 0
        files_inaccessible = 0
        directories_skipped = 0
        directories_scanned = 0
        directories_failed = 0
        directories_unstable = 0
        roots_completed = 0
        seen_entries = 0
        visited_dir_ids: dict[tuple[int, int], tuple[str, str]] = {}

        for root_idx, (root, expected_root_id) in enumerate(traversal_roots, start=1):
            if _is_cancelled(cancel_event):
                emit_progress(
                    progress_callback,
                    ProgressEvent(
                        phase=OperationPhase.CANCELLED,
                        completed=root_idx - 1,
                        total=total_roots if total_roots > 1 else None,
                        status="cancelled",
                        message=(
                            f"Duplicate scan cancelled after {root_idx - 1} of "
                            f"{total_roots} folder(s)."
                        ),
                    ),
                )
                raise OperationCancelledError(
                    "Duplicate scan was cancelled.",
                    phase=OperationPhase.SCANNING,
                )

            root_str = str(root)
            if total_roots > 1 or recursive:
                emit_progress(
                    progress_callback,
                    ProgressEvent(
                        phase=OperationPhase.SCANNING,
                        completed=root_idx - 1,
                        total=total_roots if total_roots > 1 else None,
                        current_file=root.name or root_str,
                        status="in_progress",
                        message=(
                            f"Scanning folder {root_idx} of {total_roots}: {root.name or root} "
                            f"({directories_scanned:,} dirs, {files_examined:,} files)..."
                        ),
                    ),
                )

            root_files = 0
            root_dirs_skipped = 0
            root_had_ok_scan = False
            root_had_overlap_skip = False
            root_failed_detail: str | None = None

            # Iterative DFS stack: (dir_path, expected_dir_id, is_root)
            stack: list[tuple[Path, tuple[int, int] | None, bool]] = [
                (root, expected_root_id, True)
            ]

            while stack:
                if _is_cancelled(cancel_event):
                    emit_progress(
                        progress_callback,
                        ProgressEvent(
                            phase=OperationPhase.CANCELLED,
                            completed=files_examined,
                            status="cancelled",
                            message=(
                                f"Duplicate scan cancelled after {directories_scanned:,} dir(s) "
                                f"and {files_examined:,} file(s)."
                            ),
                        ),
                    )
                    raise OperationCancelledError(
                        "Duplicate scan was cancelled.",
                        phase=OperationPhase.SCANNING,
                    )

                cur_dir, expected_dir_id, is_root = stack.pop()
                rel_dir = "." if is_root else _relative_dir_label(cur_dir, root)

                # Guard against link/junction replacement and root escape.
                if _safe_fs._is_link_or_junction(cur_dir):
                    directories_skipped += 1
                    root_dirs_skipped += 1
                    detail = "Skipped symlink or junction directory."
                    if is_root:
                        if single_folder_mode:
                            raise OSError(f"Refusing to follow symlink or junction root: {cur_dir}")
                        root_failed_detail = detail
                    record_warning(f"{detail} ({cur_dir})")
                    record_dir_outcome(
                        DuplicateDirectoryOutcome(
                            directory_path=str(cur_dir),
                            source_root=root_str,
                            relative_path=rel_dir,
                            status=DuplicateDirectoryStatus.SKIPPED_LINK,
                            is_root=is_root,
                            detail=detail,
                        )
                    )
                    continue

                if not is_root and not _safe_fs._is_within_root(cur_dir, root):
                    directories_skipped += 1
                    root_dirs_skipped += 1
                    detail = "Skipped directory outside selected root boundary."
                    record_warning(f"{detail} ({cur_dir})")
                    record_dir_outcome(
                        DuplicateDirectoryOutcome(
                            directory_path=str(cur_dir),
                            source_root=root_str,
                            relative_path=rel_dir,
                            status=DuplicateDirectoryStatus.SKIPPED_LINK,
                            is_root=False,
                            detail=detail,
                        )
                    )
                    continue

                try:
                    cur_lstat = os.lstat(cur_dir)
                except PermissionError as error:
                    if is_root and single_folder_mode:
                        raise PermissionError(
                            "Permission denied while accessing the selected folder."
                        ) from error
                    directories_failed += 1
                    detail = f"Permission denied: {error}"
                    if is_root:
                        root_failed_detail = detail
                    record_warning(f"Inaccessible directory skipped ({cur_dir}): {error}")
                    record_dir_outcome(
                        DuplicateDirectoryOutcome(
                            directory_path=str(cur_dir),
                            source_root=root_str,
                            relative_path=rel_dir,
                            status=DuplicateDirectoryStatus.FAILED,
                            is_root=is_root,
                            detail=detail,
                        )
                    )
                    continue
                except OSError as error:
                    if is_root and single_folder_mode:
                        raise OSError(f"Could not inspect the selected folder: {error}") from error
                    directories_failed += 1
                    detail = f"Could not inspect directory: {error}"
                    if is_root:
                        root_failed_detail = detail
                    record_warning(f"Directory unavailable ({cur_dir}): {error}")
                    record_dir_outcome(
                        DuplicateDirectoryOutcome(
                            directory_path=str(cur_dir),
                            source_root=root_str,
                            relative_path=rel_dir,
                            status=DuplicateDirectoryStatus.FAILED,
                            is_root=is_root,
                            detail=detail,
                        )
                    )
                    continue

                if _planner._is_reparse_or_link_stat(cur_lstat) or not stat.S_ISDIR(
                    cur_lstat.st_mode
                ):
                    directories_skipped += 1
                    root_dirs_skipped += 1
                    detail = "Skipped reparse point or non-directory entry."
                    if is_root:
                        if single_folder_mode:
                            raise OSError(f"{detail}: {cur_dir}")
                        root_failed_detail = detail
                    record_warning(f"{detail} ({cur_dir})")
                    record_dir_outcome(
                        DuplicateDirectoryOutcome(
                            directory_path=str(cur_dir),
                            source_root=root_str,
                            relative_path=rel_dir,
                            status=DuplicateDirectoryStatus.SKIPPED_LINK,
                            is_root=is_root,
                            detail=detail,
                        )
                    )
                    continue

                pre_dir_id = _safe_fs._capture_directory_identity(cur_dir)
                if pre_dir_id is None or (
                    expected_dir_id is not None and pre_dir_id != expected_dir_id
                ):
                    err_msg = f"Directory identity changed or became inaccessible: {cur_dir}"
                    if is_root and single_folder_mode:
                        raise OSError(err_msg)
                    directories_unstable += 1
                    if is_root:
                        root_failed_detail = "Directory identity changed before scanning."
                    record_warning(err_msg)
                    record_dir_outcome(
                        DuplicateDirectoryOutcome(
                            directory_path=str(cur_dir),
                            source_root=root_str,
                            relative_path=rel_dir,
                            status=DuplicateDirectoryStatus.UNSTABLE,
                            is_root=is_root,
                            detail="Directory identity changed or became inaccessible before scanning.",
                        )
                    )
                    continue

                if pre_dir_id in visited_dir_ids:
                    first_owner_root, first_owner_path = visited_dir_ids[pre_dir_id]
                    directories_skipped += 1
                    root_dirs_skipped += 1
                    if is_root:
                        root_had_overlap_skip = True
                    detail = f"Already covered via {first_owner_path} (root: {first_owner_root})."
                    record_warning(f"Overlapping directory skipped ({cur_dir}): {detail}")
                    record_dir_outcome(
                        DuplicateDirectoryOutcome(
                            directory_path=str(cur_dir),
                            source_root=root_str,
                            relative_path=rel_dir,
                            status=DuplicateDirectoryStatus.SKIPPED_OVERLAP,
                            is_root=is_root,
                            detail=detail,
                        )
                    )
                    continue

                try:
                    scandir_ctx = os.scandir(cur_dir)
                except PermissionError as error:
                    if is_root and single_folder_mode:
                        raise PermissionError(
                            "Permission denied while reading the selected folder."
                        ) from error
                    directories_failed += 1
                    detail = f"Permission denied while reading directory: {error}"
                    if is_root:
                        root_failed_detail = detail
                    record_warning(f"Directory read failed ({cur_dir}): {detail}")
                    record_dir_outcome(
                        DuplicateDirectoryOutcome(
                            directory_path=str(cur_dir),
                            source_root=root_str,
                            relative_path=rel_dir,
                            status=DuplicateDirectoryStatus.FAILED,
                            is_root=is_root,
                            detail=detail,
                        )
                    )
                    continue
                except OSError as error:
                    if is_root and single_folder_mode:
                        raise OSError(f"Could not read the selected folder: {error}") from error
                    directories_failed += 1
                    detail = f"Could not read directory: {error}"
                    if is_root:
                        root_failed_detail = detail
                    record_warning(f"Directory read failed ({cur_dir}): {detail}")
                    record_dir_outcome(
                        DuplicateDirectoryOutcome(
                            directory_path=str(cur_dir),
                            source_root=root_str,
                            relative_path=rel_dir,
                            status=DuplicateDirectoryStatus.FAILED,
                            is_root=is_root,
                            detail=detail,
                        )
                    )
                    continue

                # Register physical identity only once we successfully opened os.scandir().
                visited_dir_ids[pre_dir_id] = (root_str, str(cur_dir))

                dir_local_entries: list[tuple[str, Path, int, float | None, str, str, bool]] = []
                pending_subdirs: list[tuple[Path, tuple[int, int] | None, bool]] = []
                dir_files_count = 0

                with scandir_ctx as entries:
                    for entry in entries:
                        if _is_cancelled(cancel_event):
                            emit_progress(
                                progress_callback,
                                ProgressEvent(
                                    phase=OperationPhase.CANCELLED,
                                    completed=files_examined,
                                    status="cancelled",
                                    message="Duplicate scan cancelled during enumeration.",
                                ),
                            )
                            raise OperationCancelledError(
                                "Duplicate scan was cancelled.",
                                phase=OperationPhase.SCANNING,
                            )

                        seen_entries += 1
                        entry_name = entry.name
                        if entry_name == ".file_organizer_quarantine":
                            directories_skipped += 1
                            root_dirs_skipped += 1
                            record_dir_outcome(
                                DuplicateDirectoryOutcome(
                                    directory_path=entry.path,
                                    source_root=root_str,
                                    relative_path=_relative_dir_label(Path(entry.path), root),
                                    status=DuplicateDirectoryStatus.SKIPPED_QUARANTINE,
                                    is_root=False,
                                    detail="Reserved quarantine directory excluded from scan.",
                                )
                            )
                            continue

                        try:
                            is_junction = getattr(entry, "is_junction", None)
                            if entry.is_symlink() or (is_junction is not None and is_junction()):
                                if entry.is_dir(follow_symlinks=False):
                                    directories_skipped += 1
                                    root_dirs_skipped += 1
                                    record_dir_outcome(
                                        DuplicateDirectoryOutcome(
                                            directory_path=entry.path,
                                            source_root=root_str,
                                            relative_path=_relative_dir_label(
                                                Path(entry.path), root
                                            ),
                                            status=DuplicateDirectoryStatus.SKIPPED_LINK,
                                            is_root=False,
                                            detail="Symlink or NTFS junction directory not followed.",
                                        )
                                    )
                                else:
                                    files_skipped += 1
                                continue
                            if entry.is_dir(follow_symlinks=False):
                                if recursive:
                                    sub_path = Path(entry.path)
                                    # Verify Windows reparse-point bit explicitly before queueing.
                                    try:
                                        sub_stat = entry.stat(follow_symlinks=False)
                                        if os.name == "nt":
                                            sub_attrs = (
                                                getattr(sub_stat, "st_file_attributes", 0) or 0
                                            )
                                            if sub_attrs & _safe_fs._REPARSE_POINT_ATTR:
                                                sub_lstat = os.lstat(sub_path)
                                                if _planner._is_reparse_or_link_stat(sub_lstat):
                                                    directories_skipped += 1
                                                    root_dirs_skipped += 1
                                                    record_dir_outcome(
                                                        DuplicateDirectoryOutcome(
                                                            directory_path=str(sub_path),
                                                            source_root=root_str,
                                                            relative_path=_relative_dir_label(
                                                                sub_path, root
                                                            ),
                                                            status=DuplicateDirectoryStatus.SKIPPED_LINK,
                                                            is_root=False,
                                                            detail="Reparse-point directory not followed.",
                                                        )
                                                    )
                                                    continue
                                    except OSError as dir_err:
                                        directories_failed += 1
                                        record_warning(
                                            f"Could not inspect nested directory ({sub_path}): "
                                            f"{dir_err}"
                                        )
                                        record_dir_outcome(
                                            DuplicateDirectoryOutcome(
                                                directory_path=str(sub_path),
                                                source_root=root_str,
                                                relative_path=_relative_dir_label(sub_path, root),
                                                status=DuplicateDirectoryStatus.FAILED,
                                                is_root=False,
                                                detail=f"Could not inspect directory: {dir_err}",
                                            )
                                        )
                                        continue
                                    if _planner._is_reparse_or_link_stat(sub_stat):
                                        directories_skipped += 1
                                        root_dirs_skipped += 1
                                        record_dir_outcome(
                                            DuplicateDirectoryOutcome(
                                                directory_path=str(sub_path),
                                                source_root=root_str,
                                                relative_path=_relative_dir_label(sub_path, root),
                                                status=DuplicateDirectoryStatus.SKIPPED_LINK,
                                                is_root=False,
                                                detail="Linked directory not followed.",
                                            )
                                        )
                                        continue
                                    sub_id = _safe_fs._capture_directory_identity(sub_path)
                                    if sub_id is None:
                                        directories_unstable += 1
                                        record_warning(
                                            f"Could not verify nested directory identity: {sub_path}"
                                        )
                                        record_dir_outcome(
                                            DuplicateDirectoryOutcome(
                                                directory_path=str(sub_path),
                                                source_root=root_str,
                                                relative_path=_relative_dir_label(sub_path, root),
                                                status=DuplicateDirectoryStatus.UNSTABLE,
                                                is_root=False,
                                                detail="Could not capture nested directory identity.",
                                            )
                                        )
                                        continue
                                    if sub_id in visited_dir_ids:
                                        owner_root, owner_path = visited_dir_ids[sub_id]
                                        directories_skipped += 1
                                        root_dirs_skipped += 1
                                        record_dir_outcome(
                                            DuplicateDirectoryOutcome(
                                                directory_path=str(sub_path),
                                                source_root=root_str,
                                                relative_path=_relative_dir_label(sub_path, root),
                                                status=DuplicateDirectoryStatus.SKIPPED_OVERLAP,
                                                is_root=False,
                                                detail=(
                                                    f"Already covered via {owner_path} "
                                                    f"(root: {owner_root})."
                                                ),
                                            )
                                        )
                                        continue
                                    pending_subdirs.append((sub_path, sub_id, False))
                                else:
                                    directories_skipped += 1
                                    root_dirs_skipped += 1
                                continue
                            if not entry.is_file(follow_symlinks=False):
                                files_skipped += 1
                                continue
                            entry_stat = entry.stat(follow_symlinks=False)
                        except FileNotFoundError:
                            files_skipped += 1
                            continue
                        except PermissionError as error:
                            files_inaccessible += 1
                            files_skipped += 1
                            record_warning(f"Inaccessible entry skipped ({entry_name}): {error}")
                            continue
                        except OSError as error:
                            files_inaccessible += 1
                            files_skipped += 1
                            record_warning(f"Could not inspect entry ({entry_name}): {error}")
                            continue

                        if os.name == "nt":
                            attrs = getattr(entry_stat, "st_file_attributes", 0) or 0
                            if attrs & _safe_fs._REPARSE_POINT_ATTR:
                                try:
                                    lstat_res = os.lstat(entry.path)
                                except OSError as error:
                                    files_inaccessible += 1
                                    files_skipped += 1
                                    record_warning(
                                        f"Could not verify reparse entry ({entry_name}): {error}"
                                    )
                                    continue
                                if _planner._is_reparse_or_link_stat(lstat_res):
                                    files_skipped += 1
                                    continue
                                entry_stat = lstat_res

                        if _planner._is_reparse_or_link_stat(entry_stat) or not stat.S_ISREG(
                            entry_stat.st_mode
                        ):
                            files_skipped += 1
                            continue

                        size_val = entry_stat.st_size
                        if (
                            isinstance(size_val, bool)
                            or not isinstance(size_val, int)
                            or size_val < 0
                        ):
                            files_skipped += 1
                            record_warning(
                                f"Skipped entry with invalid size metadata: {entry_name}"
                            )
                            continue

                        mtime_raw = getattr(entry_stat, "st_mtime", None)
                        mtime_val: float | None = (
                            float(mtime_raw)
                            if isinstance(mtime_raw, (int, float))
                            and not isinstance(mtime_raw, bool)
                            else None
                        )
                        entry_path_obj = Path(entry.path)
                        rel_file = _relative_dir_label(entry_path_obj, root)
                        files_examined += 1
                        root_files += 1
                        dir_files_count += 1
                        dir_local_entries.append(
                            (
                                entry_name,
                                entry_path_obj,
                                size_val,
                                mtime_val,
                                root_str,
                                rel_file,
                                not is_root,
                            )
                        )

                        if seen_entries % _PROGRESS_INTERVAL_ENTRIES == 0:
                            now_perf = time.perf_counter()
                            if now_perf - last_progress_perf >= _PROGRESS_INTERVAL_SECONDS:
                                last_progress_perf = now_perf
                                scope_prefix = (
                                    f"Folder {root_idx}/{total_roots} ({root.name or root}) — "
                                    if total_roots > 1
                                    else ""
                                )
                                dir_note = f"{directories_scanned:,} dirs, " if recursive else ""
                                emit_progress(
                                    progress_callback,
                                    ProgressEvent(
                                        phase=OperationPhase.SCANNING,
                                        completed=files_examined,
                                        current_file=entry_name,
                                        status="in_progress",
                                        message=(
                                            f"{scope_prefix}Scanning {rel_dir}: "
                                            f"{dir_note}{files_examined:,} files examined..."
                                        ),
                                    ),
                                )

                # Post-enumeration directory identity verification detects mid-scan swaps.
                post_dir_id = _safe_fs._capture_directory_identity(cur_dir)
                if post_dir_id is None or post_dir_id != pre_dir_id:
                    err_msg = f"Directory changed or disappeared during scanning: {cur_dir}"
                    files_examined -= dir_files_count
                    root_files -= dir_files_count
                    directories_unstable += 1
                    if is_root:
                        if single_folder_mode:
                            raise OSError(err_msg)
                        root_failed_detail = (
                            "Directory identity changed or disappeared during scanning."
                        )
                    record_warning(err_msg)
                    record_dir_outcome(
                        DuplicateDirectoryOutcome(
                            directory_path=str(cur_dir),
                            source_root=root_str,
                            relative_path=rel_dir,
                            status=DuplicateDirectoryStatus.UNSTABLE,
                            is_root=is_root,
                            files_examined=dir_files_count,
                            detail="Directory identity changed or disappeared during scanning.",
                        )
                    )
                    continue

                # Commit verified entries and queue child directories in deterministic order.
                for item in dir_local_entries:
                    size_buckets[item[2]].append(item)
                directories_scanned += 1
                if is_root:
                    root_had_ok_scan = True
                record_dir_outcome(
                    DuplicateDirectoryOutcome(
                        directory_path=str(cur_dir),
                        source_root=root_str,
                        relative_path=rel_dir,
                        status=DuplicateDirectoryStatus.SCANNED,
                        is_root=is_root,
                        files_examined=dir_files_count,
                    )
                )
                if pending_subdirs:
                    pending_subdirs.sort(key=lambda t: (t[0].name.casefold(), str(t[0])))
                    # Reverse push onto LIFO stack so traversal visits in alphabetical order.
                    stack.extend(reversed(pending_subdirs))

            if root_had_ok_scan:
                roots_completed += 1
                root_outcomes.append(
                    DuplicateRootOutcome(
                        root_path=root_str,
                        status=DuplicateRootStatus.SCANNED,
                        files_examined=root_files,
                        directories_skipped=root_dirs_skipped,
                    )
                )
            elif root_had_overlap_skip and root_failed_detail is None:
                root_outcomes.append(
                    DuplicateRootOutcome(
                        root_path=root_str,
                        status=DuplicateRootStatus.SKIPPED_DUPLICATE,
                        files_examined=0,
                        directories_skipped=root_dirs_skipped,
                        detail="Entire root directory was already covered by another selected root.",
                    )
                )
            else:
                roots_failed += 1
                root_outcomes.append(
                    DuplicateRootOutcome(
                        root_path=root_str,
                        status=DuplicateRootStatus.FAILED,
                        files_examined=root_files,
                        directories_skipped=root_dirs_skipped,
                        detail=root_failed_detail or "Root failed during scanning.",
                    )
                )

        if roots_completed == 0:
            raise OSError("All selected folders failed validation or changed during scanning.")

        enum_duration = max(0.0, time.perf_counter() - enum_start)

        # ------------------------------------------------------------------
        # Stage B — Shared size-based candidate selection across all roots
        # ------------------------------------------------------------------
        emit_progress(
            progress_callback,
            ProgressEvent(
                phase=OperationPhase.PLANNING,
                completed=0,
                total=None,
                status="in_progress",
                message=(
                    f"Identifying size candidates across {roots_completed} folder(s)..."
                    if total_roots > 1
                    else "Identifying size candidates..."
                ),
            ),
        )

        candidates: list[tuple[str, Path, int, float | None, str, str, bool]] = []
        unique_size_skipped = 0
        for _size, items in sorted(size_buckets.items(), key=lambda kv: -kv[0]):
            if len(items) < 2:
                unique_size_skipped += len(items)
                continue
            items.sort(key=lambda it: (it[0].casefold(), it[0], str(it[1])))
            candidates.extend(items)

        candidate_files_count = len(candidates)
        candidate_bytes = sum(it[2] for it in candidates)

        # ------------------------------------------------------------------
        # Stage C — Streaming SHA-256 hashing with strict identity continuity
        # ------------------------------------------------------------------
        hash_start = time.perf_counter()
        hashed_by_key: dict[tuple[int, str], list[DuplicateFileEntry]] = defaultdict(list)
        files_hashed = 0

        for idx, (
            entry_name,
            entry_path,
            expected_size,
            _enum_mtime,
            source_root,
            rel_file,
            found_recursively,
        ) in enumerate(candidates):
            if _is_cancelled(cancel_event):
                emit_progress(
                    progress_callback,
                    ProgressEvent(
                        phase=OperationPhase.CANCELLED,
                        completed=idx,
                        total=candidate_files_count,
                        status="cancelled",
                        message=(
                            f"Duplicate scan cancelled after hashing {files_hashed:,} of "
                            f"{candidate_files_count:,} candidate(s)."
                        ),
                    ),
                )
                raise OperationCancelledError(
                    "Duplicate scan was cancelled.",
                    phase=OperationPhase.SCANNING,
                )

            now_perf = time.perf_counter()
            if idx == 0 or (now_perf - last_progress_perf >= _PROGRESS_INTERVAL_SECONDS):
                last_progress_perf = now_perf
                emit_progress(
                    progress_callback,
                    ProgressEvent(
                        phase=OperationPhase.SCANNING,
                        completed=idx,
                        total=candidate_files_count,
                        current_file=entry_name,
                        status="in_progress",
                        message=(
                            f"Hashing candidate {idx + 1:,} of {candidate_files_count:,}: "
                            f"{entry_name}"
                        ),
                    ),
                )

            entry_result, outcome_kind, warn_text = self._hash_one_candidate(
                entry_path,
                entry_name,
                expected_size,
                chunk_size=chunk_size,
                cancel_event=cancel_event,
                total_candidates=candidate_files_count,
                completed_candidates=idx,
                source_root=source_root,
                relative_path=rel_file,
                found_recursively=found_recursively,
            )
            if warn_text:
                record_warning(warn_text)
            if outcome_kind == "ok" and entry_result is not None and entry_result.sha256:
                files_hashed += 1
                hashed_by_key[(entry_result.size_bytes, entry_result.sha256)].append(entry_result)
            elif outcome_kind == "inaccessible":
                files_inaccessible += 1
                files_skipped += 1
                if entry_result is not None:
                    record_unstable(entry_result)
            elif outcome_kind == "unstable":
                files_skipped += 1
                if entry_result is not None:
                    record_unstable(entry_result)
            else:
                files_skipped += 1

        hash_duration = max(0.0, time.perf_counter() - hash_start)

        # ------------------------------------------------------------------
        # Stage D — Cross-folder grouping & hard-link alias classification
        # ------------------------------------------------------------------
        if _is_cancelled(cancel_event):
            emit_progress(
                progress_callback,
                ProgressEvent(
                    phase=OperationPhase.CANCELLED,
                    completed=candidate_files_count,
                    total=candidate_files_count,
                    status="cancelled",
                    message="Duplicate scan cancelled before grouping.",
                ),
            )
            raise OperationCancelledError(
                "Duplicate scan was cancelled.",
                phase=OperationPhase.SCANNING,
            )

        emit_progress(
            progress_callback,
            ProgressEvent(
                phase=OperationPhase.PLANNING,
                completed=candidate_files_count,
                total=candidate_files_count if candidate_files_count > 0 else None,
                status="in_progress",
                message="Grouping verified duplicates...",
            ),
        )

        raw_groups: list[
            tuple[int, str, tuple[DuplicateFileEntry, ...], tuple[DuplicateFileEntry, ...]]
        ] = []
        hard_link_alias_count = 0

        for (size_bytes, digest), entries in hashed_by_key.items():
            if _is_cancelled(cancel_event):
                raise OperationCancelledError(
                    "Duplicate scan was cancelled.",
                    phase=OperationPhase.SCANNING,
                )
            ordered = sorted(entries, key=lambda e: (e.filename.casefold(), e.filename, e.path))
            seen_phys: set[tuple[int, int]] = set()
            distinct: list[DuplicateFileEntry] = []
            aliases: list[DuplicateFileEntry] = []

            for item in ordered:
                if item.identity is not None and item.identity.ino > 0:
                    phys_key = (item.identity.dev, item.identity.ino)
                    if phys_key in seen_phys:
                        hard_link_alias_count += 1
                        aliases.append(
                            DuplicateFileEntry(
                                path=item.path,
                                filename=item.filename,
                                size_bytes=item.size_bytes,
                                sha256=item.sha256,
                                identity=item.identity,
                                modified_timestamp_iso=item.modified_timestamp_iso,
                                modified_epoch=item.modified_epoch,
                                extension=item.extension,
                                status=DuplicateEntryStatus.HARD_LINK_ALIAS,
                                status_detail=(
                                    "Hard-link alias sharing the same physical file identity "
                                    "(not counted as reclaimable space)."
                                ),
                                source_root=item.source_root,
                                relative_path=item.relative_path,
                                found_recursively=item.found_recursively,
                            )
                        )
                        continue
                    seen_phys.add(phys_key)
                distinct.append(item)

            if len(distinct) >= 2:
                raw_groups.append((size_bytes, digest, tuple(distinct), tuple(aliases)))
            elif aliases:
                record_warning(
                    f"Hard-link alias detected for '{distinct[0].filename}' "
                    f"({len(aliases)} alias(es)); shares one physical file and is not counted "
                    f"as reclaimable duplicate space."
                )

        # Deterministic sort: largest potentially reclaimable bytes first, then size, then digest.
        raw_groups.sort(key=lambda g: (-(len(g[2]) - 1) * g[0], -g[0], g[1]))
        groups = tuple(
            DuplicateGroup(
                group_id=f"DUP-{idx:03d}",
                sha256=digest,
                size_bytes=size_bytes,
                files=distinct,
                hard_link_aliases=aliases,
            )
            for idx, (size_bytes, digest, distinct, aliases) in enumerate(raw_groups, start=1)
        )

        if suppressed_warnings > 0:
            warnings.append(f"... and {suppressed_warnings} additional warning(s) omitted.")

        total_duration = max(0.0, time.perf_counter() - total_start)
        status = (
            DuplicateScanStatus.PARTIAL
            if (
                files_inaccessible > 0
                or unstable_files
                or roots_failed > 0
                or directories_failed > 0
                or directories_unstable > 0
            )
            else DuplicateScanStatus.COMPLETED
        )

        scope_text = (
            f" across {roots_completed} of {roots_completed + roots_failed} folder(s)"
            if len(effective_root_paths) > 1
            else ""
        )
        dir_text = f", {directories_scanned:,} dirs" if recursive else ""
        emit_progress(
            progress_callback,
            ProgressEvent(
                phase=OperationPhase.COMPLETED,
                completed=candidate_files_count,
                total=candidate_files_count if candidate_files_count > 0 else None,
                status=status.value,
                message=(
                    f"Found {len(groups):,} duplicate group(s){scope_text} "
                    f"({files_hashed:,} hashed{dir_text}) in {total_duration:.2f}s."
                ),
            ),
        )

        primary_root = effective_root_paths[0]
        combined_dir_outcomes = tuple(dir_outcomes_priority + dir_outcomes_normal)
        safe_log(
            self._logger,
            logging.INFO,
            "duplicate_scan_completed",
            folder=redact_path(primary_root),
            recursive=recursive,
            root_count=len(effective_root_paths),
            roots_completed=roots_completed,
            roots_failed=roots_failed,
            dirs_scanned=directories_scanned,
            dirs_failed=directories_failed,
            dirs_unstable=directories_unstable,
            examined=files_examined,
            hashed=files_hashed,
            groups=len(groups),
            hard_link_aliases=hard_link_alias_count,
            skipped=files_skipped,
            inaccessible=files_inaccessible,
            unstable=len(unstable_files),
            duration_s=round(total_duration, 4),
            status=status.value,
        )

        return DuplicateScanResult(
            status=status,
            root_folder=primary_root,
            files_examined=files_examined,
            unique_size_skipped_count=unique_size_skipped,
            candidate_files_count=candidate_files_count,
            candidate_bytes=candidate_bytes,
            files_hashed=files_hashed,
            files_skipped=files_skipped,
            files_inaccessible=files_inaccessible,
            directories_skipped=directories_skipped,
            hard_link_alias_count=hard_link_alias_count,
            groups=groups,
            unstable_files=tuple(unstable_files),
            enumeration_duration_seconds=enum_duration,
            hashing_duration_seconds=hash_duration,
            total_duration_seconds=total_duration,
            hash_chunk_bytes=chunk_size,
            warnings=tuple(warnings),
            scan_timestamp_iso=scan_timestamp_iso,
            root_folders=tuple(effective_root_paths),
            root_outcomes=tuple(root_outcomes),
            roots_completed=roots_completed,
            roots_failed=roots_failed,
            has_overlapping_roots=has_overlapping_roots,
            recursive=recursive,
            directories_scanned=directories_scanned,
            directories_failed=directories_failed,
            directories_unstable=directories_unstable,
            directory_outcomes=combined_dir_outcomes,
            directory_outcomes_truncated=dir_outcomes_truncated,
        )

    def _hash_one_candidate(
        self,
        path: Path,
        filename: str,
        expected_size: int,
        *,
        chunk_size: int,
        cancel_event: threading.Event | None,
        total_candidates: int,
        completed_candidates: int,
        source_root: str | None = None,
        relative_path: str | None = None,
        found_recursively: bool = False,
    ) -> tuple[DuplicateFileEntry | None, str, str | None]:
        """Hash one candidate strictly without following links, verifying identity continuity."""
        ext = _extension_label(filename)

        # 1. Pre-open no-follow identity capture.
        try:
            if _safe_fs._is_link_or_junction(path):
                return (
                    None,
                    "skipped",
                    f"Skipped symlink or junction during candidate verification: {filename}",
                )
            pre_stat = os.lstat(path)
        except FileNotFoundError:
            return (
                DuplicateFileEntry(
                    path=str(path),
                    filename=filename,
                    size_bytes=expected_size,
                    extension=ext,
                    status=DuplicateEntryStatus.UNSTABLE,
                    status_detail="File disappeared before hashing.",
                    source_root=source_root,
                    relative_path=relative_path,
                    found_recursively=found_recursively,
                ),
                "unstable",
                f"File disappeared before hashing: {filename}",
            )
        except PermissionError as error:
            return (
                DuplicateFileEntry(
                    path=str(path),
                    filename=filename,
                    size_bytes=expected_size,
                    extension=ext,
                    status=DuplicateEntryStatus.INACCESSIBLE,
                    status_detail=str(error),
                    source_root=source_root,
                    relative_path=relative_path,
                    found_recursively=found_recursively,
                ),
                "inaccessible",
                f"Inaccessible candidate skipped ({filename}): {error}",
            )
        except OSError as error:
            return (
                DuplicateFileEntry(
                    path=str(path),
                    filename=filename,
                    size_bytes=expected_size,
                    extension=ext,
                    status=DuplicateEntryStatus.INACCESSIBLE,
                    status_detail=str(error),
                    source_root=source_root,
                    relative_path=relative_path,
                    found_recursively=found_recursively,
                ),
                "inaccessible",
                f"Could not inspect candidate ({filename}): {error}",
            )

        if _planner._is_reparse_or_link_stat(pre_stat) or not stat.S_ISREG(pre_stat.st_mode):
            return (
                None,
                "skipped",
                f"Skipped non-regular or linked candidate: {filename}",
            )

        pre_identity = _safe_fs._stat_to_identity_tuple(pre_stat)
        if pre_identity is None:
            return (
                DuplicateFileEntry(
                    path=str(path),
                    filename=filename,
                    size_bytes=expected_size,
                    extension=ext,
                    status=DuplicateEntryStatus.UNSTABLE,
                    status_detail="Reliable file identity (inode) unavailable.",
                    source_root=source_root,
                    relative_path=relative_path,
                    found_recursively=found_recursively,
                ),
                "unstable",
                f"Skipped candidate with unavailable file identity: {filename}",
            )

        if pre_stat.st_size != expected_size:
            return (
                DuplicateFileEntry(
                    path=str(path),
                    filename=filename,
                    size_bytes=expected_size,
                    extension=ext,
                    status=DuplicateEntryStatus.UNSTABLE,
                    status_detail="File size changed between enumeration and hashing.",
                    source_root=source_root,
                    relative_path=relative_path,
                    found_recursively=found_recursively,
                ),
                "unstable",
                f"File changed before hashing ({filename}): size changed.",
            )

        # 2. Secure no-follow open + handle identity verification.
        fd = -1
        try:
            try:
                fd = _open_candidate_no_follow(path)
            except FileNotFoundError:
                return (
                    DuplicateFileEntry(
                        path=str(path),
                        filename=filename,
                        size_bytes=expected_size,
                        extension=ext,
                        status=DuplicateEntryStatus.UNSTABLE,
                        status_detail="File disappeared before opening.",
                        source_root=source_root,
                        relative_path=relative_path,
                        found_recursively=found_recursively,
                    ),
                    "unstable",
                    f"File disappeared before opening: {filename}",
                )
            except PermissionError as error:
                return (
                    DuplicateFileEntry(
                        path=str(path),
                        filename=filename,
                        size_bytes=expected_size,
                        extension=ext,
                        status=DuplicateEntryStatus.INACCESSIBLE,
                        status_detail=str(error),
                        source_root=source_root,
                        relative_path=relative_path,
                        found_recursively=found_recursively,
                    ),
                    "inaccessible",
                    f"Permission/sharing error opening candidate ({filename}): {error}",
                )
            except OSError as error:
                return (
                    DuplicateFileEntry(
                        path=str(path),
                        filename=filename,
                        size_bytes=expected_size,
                        extension=ext,
                        status=DuplicateEntryStatus.INACCESSIBLE,
                        status_detail=str(error),
                        source_root=source_root,
                        relative_path=relative_path,
                        found_recursively=found_recursively,
                    ),
                    "inaccessible",
                    f"Could not safely open candidate ({filename}): {error}",
                )

            open_stat = os.fstat(fd)
            if not stat.S_ISREG(open_stat.st_mode) or not _safe_fs._matches_expected_identity(
                open_stat, pre_identity
            ):
                return (
                    DuplicateFileEntry(
                        path=str(path),
                        filename=filename,
                        size_bytes=expected_size,
                        extension=ext,
                        status=DuplicateEntryStatus.UNSTABLE,
                        status_detail="File identity changed between inspection and open.",
                        source_root=source_root,
                        relative_path=relative_path,
                        found_recursively=found_recursively,
                    ),
                    "unstable",
                    f"File changed between inspection and open: {filename}",
                )

            # 3. Stream content in bounded chunks with cooperative cancellation.
            hasher = hashlib.sha256()
            bytes_read = 0
            while True:
                if _is_cancelled(cancel_event):
                    raise OperationCancelledError(
                        "Duplicate scan was cancelled during hashing.",
                        phase=OperationPhase.SCANNING,
                    )
                try:
                    chunk = os.read(fd, chunk_size)
                except OSError as error:
                    return (
                        DuplicateFileEntry(
                            path=str(path),
                            filename=filename,
                            size_bytes=expected_size,
                            extension=ext,
                            status=DuplicateEntryStatus.INACCESSIBLE,
                            status_detail=f"Read error: {error}",
                            source_root=source_root,
                            relative_path=relative_path,
                            found_recursively=found_recursively,
                        ),
                        "inaccessible",
                        f"I/O error while hashing ({filename}): {error}",
                    )
                if not chunk:
                    break
                hasher.update(chunk)
                bytes_read += len(chunk)

            # 4. Post-read handle identity verification.
            after_fd_stat = os.fstat(fd)
            if bytes_read != expected_size or not _safe_fs._matches_expected_identity(
                after_fd_stat, pre_identity
            ):
                return (
                    DuplicateFileEntry(
                        path=str(path),
                        filename=filename,
                        size_bytes=expected_size,
                        extension=ext,
                        status=DuplicateEntryStatus.UNSTABLE,
                        status_detail="File changed during hashing.",
                        source_root=source_root,
                        relative_path=relative_path,
                        found_recursively=found_recursively,
                    ),
                    "unstable",
                    f"File modified during hashing (excluded from groups): {filename}",
                )
        finally:
            if fd != -1:
                with contextlib.suppress(OSError):
                    os.close(fd)

        # 5. Post-close path identity verification.
        try:
            if _safe_fs._is_link_or_junction(path):
                return (
                    DuplicateFileEntry(
                        path=str(path),
                        filename=filename,
                        size_bytes=expected_size,
                        extension=ext,
                        status=DuplicateEntryStatus.UNSTABLE,
                        status_detail="Path became a symlink or junction during hashing.",
                        source_root=source_root,
                        relative_path=relative_path,
                        found_recursively=found_recursively,
                    ),
                    "unstable",
                    f"Path replaced by link/junction during hashing: {filename}",
                )
            post_stat = os.lstat(path)
        except OSError:
            return (
                DuplicateFileEntry(
                    path=str(path),
                    filename=filename,
                    size_bytes=expected_size,
                    extension=ext,
                    status=DuplicateEntryStatus.UNSTABLE,
                    status_detail="File disappeared or became inaccessible after hashing.",
                    source_root=source_root,
                    relative_path=relative_path,
                    found_recursively=found_recursively,
                ),
                "unstable",
                f"File disappeared after hashing (excluded from groups): {filename}",
            )

        if _planner._is_reparse_or_link_stat(post_stat) or not _safe_fs._matches_expected_identity(
            post_stat, pre_identity
        ):
            return (
                DuplicateFileEntry(
                    path=str(path),
                    filename=filename,
                    size_bytes=expected_size,
                    extension=ext,
                    status=DuplicateEntryStatus.UNSTABLE,
                    status_detail="File was replaced or modified during hashing.",
                    source_root=source_root,
                    relative_path=relative_path,
                    found_recursively=found_recursively,
                ),
                "unstable",
                f"File replaced or modified during hashing (excluded): {filename}",
            )

        iso_ts, epoch_val = _format_mtime(getattr(post_stat, "st_mtime", None))
        source_id = SourceIdentity(
            dev=pre_identity[0],
            ino=pre_identity[1],
            size_bytes=pre_identity[2],
            mtime_ns=pre_identity[3],
        )
        return (
            DuplicateFileEntry(
                path=str(path),
                filename=filename,
                size_bytes=expected_size,
                sha256=hasher.hexdigest(),
                identity=source_id,
                modified_timestamp_iso=iso_ts,
                modified_epoch=epoch_val,
                extension=ext,
                status=DuplicateEntryStatus.VERIFIED,
                source_root=source_root,
                relative_path=relative_path,
                found_recursively=found_recursively,
            ),
            "ok",
            None,
        )


__all__ = ["DuplicateService", "normalize_duplicate_roots"]
