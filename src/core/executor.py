"""Execution, dry-run, rollback, and undo engine built on ``core.safe_fs``."""

from __future__ import annotations

import os
import shutil
import threading
from collections.abc import Iterable, Mapping
from pathlib import Path

from . import planner, rules, safe_fs
from .constants import MoveRecord, PathLike
from .models import (
    DryRunResult,
    OperationCancelledError,
    OperationPhase,
    OrganizationPlan,
    ProgressCallback,
    ProgressEvent,
    SourceIdentity,
    emit_progress,
)


def _identity_from_moved_tuple(
    raw: tuple[int, int, int, int] | None,
) -> SourceIdentity | None:
    """Build a ``SourceIdentity`` strictly from a handle-verified move tuple."""
    if (
        not isinstance(raw, tuple)
        or len(raw) != 4
        or any(isinstance(v, bool) or not isinstance(v, int) for v in raw)
    ):
        return None
    dev, ino, size_bytes, mtime_ns = raw
    if ino <= 0 or size_bytes < 0:
        return None
    return SourceIdentity(
        dev=dev,
        ino=ino,
        size_bytes=size_bytes,
        mtime_ns=mtime_ns,
    )


def _extract_identity_tuple(item: Mapping[str, object]) -> tuple[int, int, int, int] | None:
    """Extract an optional ``(dev, ino, size, mtime_ns)`` identity from a record."""
    raw = item.get("destination_identity")
    if isinstance(raw, SourceIdentity):
        return raw.as_tuple()
    return None


def _progress_stride(total: int) -> int:
    return max(1, total // 50)


def _is_cancelled(cancel_event: threading.Event | None) -> bool:
    return cancel_event is not None and cancel_event.is_set()


class PlanExecutionError(OSError):
    """
    Raised when plan execution fails and rollback could not restore all files.

    The original execution exception is chained via ``__cause__``.
    """

    def __init__(
        self,
        message: str,
        *,
        moved_files: list[MoveRecord],
        restored_files: list[MoveRecord],
        unrestored_files: list[MoveRecord],
    ) -> None:
        super().__init__(message)
        self.moved_files = tuple(moved_files)
        self.restored_files = tuple(restored_files)
        self.unrestored_files = tuple(unrestored_files)


def get_unique_path(folder: PathLike, filename: PathLike) -> Path:
    """
    Return a collision-free path inside ``folder``.

    The original filename is never returned.

    Filename suffix handling intentionally follows ``pathlib.Path``:

        photo.jpg
            -> photo_1.jpg

        README
            -> README_1

        backup.tar.gz
            -> backup.tar_1.gz

    This keeps filename generation compatible with normal ``Path.stem``
    and ``Path.suffix`` semantics.
    """
    folder = safe_fs._normalize_path(folder)
    original = safe_fs._normalize_path(filename)

    counter = 1

    while True:
        new_name = f"{original.stem}_{counter}{original.suffix}"

        candidate = folder / new_name

        try:
            if not safe_fs._entry_exists_strict(candidate):
                return candidate

        except OSError as error:
            raise OSError(f"Could not check destination path: {candidate}") from error

        counter += 1


def _get_destination_path(
    destination: PathLike,
    filename: PathLike,
) -> Path:
    """
    Return the safest available destination path for a filename.

    The original filename is preserved whenever possible.

    If a collision exists, a unique filename is generated.

    No filesystem entry is overwritten by this function.
    """
    destination = safe_fs._normalize_path(destination)
    filename = safe_fs._normalize_path(filename)

    target = destination / filename.name

    try:
        exists = safe_fs._entry_exists_strict(target)
    except OSError as error:
        raise OSError(f"Could not check destination path: {target}") from error

    if not exists:
        return target

    return get_unique_path(
        destination,
        filename.name,
    )


def _emit_rollback_event(
    progress_callback: ProgressCallback | None,
    event: ProgressEvent,
    deferred_interruption: BaseException | None,
) -> BaseException | None:
    """Emit a rollback event while deferring any callback ``BaseException``."""
    if progress_callback is None or deferred_interruption is not None:
        return deferred_interruption
    try:
        emit_progress(progress_callback, event)
    except BaseException as interruption:
        return interruption
    return None


def _rollback_with_tracking_ex(
    moved_files: list[MoveRecord],
    root: Path,
    *,
    progress_callback: ProgressCallback | None = None,
) -> tuple[list[MoveRecord], list[MoveRecord], BaseException | None]:
    """
    Attempt reverse-order rollback of ``moved_files`` within ``root``.

    Rollback is deliberately non-cancellable and cannot be interrupted by a
    progress callback raising ``Exception`` or ``BaseException``. Any
    ``BaseException`` raised by ``progress_callback`` is deferred until all
    restorable files have been processed and returned as the third element.
    """
    restored: list[MoveRecord] = []
    unrestored: list[MoveRecord] = []
    deferred_interruption: BaseException | None = None
    total = len(moved_files)
    stride = _progress_stride(total)

    if total:
        deferred_interruption = _emit_rollback_event(
            progress_callback,
            ProgressEvent(
                phase=OperationPhase.ROLLING_BACK,
                completed=0,
                total=total,
                status="in_progress",
                message=f"Rolling back {total} moved file(s).",
            ),
            deferred_interruption,
        )

    for index, item in enumerate(reversed(moved_files), start=1):
        paths = safe_fs._record_paths(item)
        if paths is None:
            unrestored.append(item)
            current_name = None
            status = "unrestored"
        else:
            source, destination = paths
            current_name = source.name
            expected_identity = _extract_identity_tuple(item)
            if safe_fs._restore_single_move(
                source,
                destination,
                root=root,
                expected_identity=expected_identity,
            ):
                restored.append(item)
                status = "restored"
            else:
                unrestored.append(item)
                status = "unrestored"

        if index % stride == 0 or index == total:
            deferred_interruption = _emit_rollback_event(
                progress_callback,
                ProgressEvent(
                    phase=OperationPhase.ROLLING_BACK,
                    completed=index,
                    total=total,
                    current_file=current_name,
                    status=status,
                ),
                deferred_interruption,
            )

    return (restored, unrestored, deferred_interruption)


def _rollback_with_tracking(
    moved_files: list[MoveRecord],
    root: Path,
    *,
    progress_callback: ProgressCallback | None = None,
) -> tuple[list[MoveRecord], list[MoveRecord]]:
    """
    Attempt reverse-order rollback of ``moved_files`` within ``root``.

    Rollback is deliberately non-cancellable: callers must never abort recovery
    mid-way due to an ordinary cooperative cancellation request.

    Returns ``(restored_files, unrestored_files)`` so callers can distinguish
    a complete rollback from a partial rollback accurately.
    """
    restored, unrestored, deferred = _rollback_with_tracking_ex(
        moved_files,
        root,
        progress_callback=progress_callback,
    )
    if deferred is not None:
        raise deferred
    return (restored, unrestored)


def _rollback_moves(
    moved_files: Iterable[Mapping[str, object]],
    *,
    root: PathLike | None = None,
) -> None:
    """
    Best-effort rollback for a partially completed organization.

    A file is restored only when:
        - its destination still exists as a safe regular file,
        - no descendant directory below the trusted root is a symlink or
          Windows junction,
        - its original source does not exist and is not a symlink or junction.

    Existing source files are never overwritten.

    Rollback failures are deliberately ignored so the original organization
    failure can be re-raised unchanged.
    """
    normalized_root = safe_fs._normalize_path(root) if root is not None else None
    operations = list(moved_files)

    for item in reversed(operations):
        if not isinstance(item, Mapping):
            continue

        paths = safe_fs._record_paths(item)

        if paths is None:
            continue

        source, destination = paths
        safe_fs._restore_single_move(source, destination, root=normalized_root)


def dry_run(
    plan: OrganizationPlan,
    *,
    progress_callback: ProgressCallback | None = None,
) -> DryRunResult:
    """
    Simulate executing ``plan`` without making any filesystem changes.

    Does not create directories, move/copy/rename/delete files, create temp
    files, or mutate Undo history. Returns an immutable ``DryRunResult`` with
    ``executed=False``.
    """
    actionable_count = len(plan.actionable_entries)
    emit_progress(
        progress_callback,
        ProgressEvent(
            phase=OperationPhase.COMPLETED,
            completed=actionable_count,
            total=actionable_count,
            status="dry_run",
            message=f"Dry run complete: {actionable_count} file(s) would be moved.",
        ),
    )
    return DryRunResult(plan=plan, executed=False)


def execute_plan(
    plan: OrganizationPlan,
    *,
    cancel_event: threading.Event | None = None,
    progress_callback: ProgressCallback | None = None,
) -> list[MoveRecord]:
    """
    Execute actionable entries from ``plan`` using safe no-clobber moves.

    Never trusts a caller-supplied ``OrganizationPlan`` without checking:
        - ``source`` is an immediate child of ``plan.root`` and safe.
        - ``category`` is a valid single-segment name in ``CATEGORY_ORDER``.
        - ``destination`` is a single filename directly inside ``root / category``.
        - ``source_identity`` is present and still matches the file moved
          (verified on the opened Win32 handle on Windows).
        - ``destination`` does not already exist.

    Cooperative cancellation:
        - Checks ``cancel_event`` only between file operations (never mid-move).
        - Rolls back all completed moves without consulting ``cancel_event``.
        - Raises ``OperationCancelledError`` with ``moved_files``,
          ``restored_files``, and ``unrestored_files``.

    On execution failure:
        - Attempts reverse-order rollback within ``plan.root``.
        - If all moved files are restored, re-raises the original exception.
        - If rollback is incomplete, raises ``PlanExecutionError`` with the
          original exception as ``__cause__`` and accurate
          ``moved_files`` / ``restored_files`` / ``unrestored_files``.
    """
    root = plan.root
    actionable = plan.actionable_entries
    total = len(actionable)
    stride = _progress_stride(total)
    moved_files: list[MoveRecord] = []

    if _is_cancelled(cancel_event):
        emit_progress(
            progress_callback,
            ProgressEvent(
                phase=OperationPhase.CANCELLED,
                completed=0,
                total=total,
                status="cancelled",
                message="Execution cancelled before starting.",
            ),
        )
        raise OperationCancelledError(
            "Organization execution was cancelled before starting.",
            phase=OperationPhase.EXECUTING,
        )

    emit_progress(
        progress_callback,
        ProgressEvent(
            phase=OperationPhase.EXECUTING,
            completed=0,
            total=total,
            status="in_progress",
            message=f"Executing {total} planned file move(s).",
        ),
    )

    cancelled_entry_name: str | None = None
    try:
        if plan.root_identity is not None and actionable:
            current_root_id = safe_fs._capture_directory_identity(root)
            if current_root_id != plan.root_identity.as_tuple():
                raise OSError(
                    f"Selected root folder changed or was replaced since planning: {root}"
                )

        for index, entry in enumerate(actionable, start=1):
            if _is_cancelled(cancel_event):
                cancelled_entry_name = entry.source.name
                break

            destination = entry.destination
            if destination is None:
                raise OSError(f"Planned entry has no destination: {entry.source}")

            if not safe_fs._is_within_root(entry.source, root):
                raise OSError(f"Source path is outside selected root: {entry.source}")

            if not safe_fs._is_same_path(entry.source.parent, root):
                raise OSError(f"Nested source files are not supported: {entry.source}")

            allowed = frozenset(plan.allowed_categories) if plan.allowed_categories else None
            category_error = rules.validate_category_name(
                entry.category,
                allowed_categories=allowed,
            )
            if category_error is not None:
                raise OSError(category_error)

            if not rules.is_single_name_component(destination.name):
                raise OSError(f"Invalid destination filename: {destination.name!r}")

            if not safe_fs._is_within_root(destination, root):
                raise OSError(f"Destination path is outside selected root: {destination}")

            if entry.source_identity is None:
                raise OSError(f"Source identity metadata is missing: {entry.source}")

            # File may have disappeared or become a link/junction after planning.
            if not safe_fs._is_safe_regular_file(entry.source):
                if index % stride == 0 or index == total:
                    emit_progress(
                        progress_callback,
                        ProgressEvent(
                            phase=OperationPhase.EXECUTING,
                            completed=index,
                            total=total,
                            current_file=entry.source.name,
                            status="skipped",
                        ),
                    )
                continue

            expected_identity = entry.source_identity.as_tuple()
            try:
                current_stat = os.lstat(entry.source)
            except OSError:
                continue

            if not safe_fs._matches_expected_identity(current_stat, expected_identity):
                # Source was replaced or modified after planning; skip safely.
                if index % stride == 0 or index == total:
                    emit_progress(
                        progress_callback,
                        ProgressEvent(
                            phase=OperationPhase.EXECUTING,
                            completed=index,
                            total=total,
                            current_file=entry.source.name,
                            status="skipped",
                        ),
                    )
                continue

            category_dir = safe_fs._safe_category_directory(root, entry.category)
            if not safe_fs._is_same_path(destination.parent, category_dir):
                raise OSError(
                    f"Planned destination parent does not match category directory: {destination}"
                )

            # Fail closed if the destination became occupied after planning.
            if safe_fs._entry_exists_strict(destination):
                raise FileExistsError(f"Destination already exists: {destination}")

            try:
                moved_identity_tuple = safe_fs._move_file(
                    entry.source,
                    destination,
                    expected_identity=expected_identity,
                )
            except safe_fs._SourceIdentityChangedError:
                # Handle-level check caught a race right before rename/copy;
                # skip safely without rolling back unrelated valid moves.
                continue

            record: MoveRecord = {
                "source": entry.source,
                "destination": destination,
                "category": entry.category,
            }
            destination_identity = _identity_from_moved_tuple(moved_identity_tuple)
            if destination_identity is not None:
                record["destination_identity"] = destination_identity
            moved_files.append(record)
            if index % stride == 0 or index == total:
                emit_progress(
                    progress_callback,
                    ProgressEvent(
                        phase=OperationPhase.EXECUTING,
                        completed=index,
                        total=total,
                        current_file=entry.source.name,
                        status="moved",
                    ),
                )
    except Exception as error:
        restored, unrestored, deferred = _rollback_with_tracking_ex(
            moved_files,
            root=root,
            progress_callback=progress_callback,
        )
        outcome: Exception = error
        if unrestored:
            outcome = PlanExecutionError(
                f"Execution failed ({error}); rollback was incomplete "
                f"({len(unrestored)} file(s) could not be restored).",
                moved_files=moved_files,
                restored_files=restored,
                unrestored_files=unrestored,
            )
            outcome.__cause__ = error
        if deferred is not None:
            raise deferred from outcome
        try:
            emit_progress(
                progress_callback,
                ProgressEvent(
                    phase=OperationPhase.FAILED,
                    completed=len(moved_files),
                    total=total,
                    status="failed",
                    message=str(error),
                ),
            )
        except BaseException as callback_interruption:
            raise callback_interruption from outcome
        if unrestored:
            raise outcome from error
        raise
    except BaseException as interruption:
        restored, unrestored, deferred = _rollback_with_tracking_ex(
            moved_files,
            root=root,
            progress_callback=progress_callback,
        )
        if unrestored:
            interruption.add_note(
                "Rollback after interruption was incomplete: "
                f"moved={len(moved_files)}, restored={len(restored)}, "
                f"unrestored={len(unrestored)}."
            )
        if deferred is not None:
            interruption.add_note(
                f"Deferred rollback callback interruption ({type(deferred).__name__}): {deferred}"
            )
        raise

    if cancelled_entry_name is not None:
        restored, unrestored, deferred = _rollback_with_tracking_ex(
            moved_files,
            root=root,
            progress_callback=progress_callback,
        )
        message = "Organization execution was cancelled."
        if unrestored:
            message = (
                f"Organization execution was cancelled; rollback was incomplete "
                f"({len(unrestored)} file(s) could not be restored)."
            )
        cancelled_error = OperationCancelledError(
            message,
            phase=OperationPhase.EXECUTING,
            moved_files=moved_files,
            restored_files=restored,
            unrestored_files=unrestored,
        )
        if deferred is not None:
            raise deferred from cancelled_error
        try:
            emit_progress(
                progress_callback,
                ProgressEvent(
                    phase=OperationPhase.CANCELLED,
                    completed=len(moved_files),
                    total=total,
                    current_file=cancelled_entry_name,
                    status="cancelled",
                    message=message,
                ),
            )
        except BaseException as callback_interruption:
            raise callback_interruption from cancelled_error
        raise cancelled_error

    emit_progress(
        progress_callback,
        ProgressEvent(
            phase=OperationPhase.COMPLETED,
            completed=total,
            total=total,
            status="completed",
            message=f"Moved {len(moved_files)} file(s).",
        ),
    )
    return moved_files


def organize_folder(folder: PathLike) -> list[MoveRecord]:
    """
    Organize files in a folder into category subdirectories.

    Only files directly inside ``folder`` are processed.

    Returns:
        list[MoveRecord]:
            Information about every successfully moved file.

    Each successful record contains:

        source
            Original file path.

        destination
            Final destination path.

        category
            Category assigned to the file.

    Behavior:
        - Original filenames are preserved whenever possible.
        - Collisions receive ``_1``, ``_2``, etc.
        - Existing files are never intentionally overwritten.
        - Symbolic links are ignored.
        - Subdirectories are not recursively processed.
        - Files disappearing during processing are skipped when possible.
        - A failure after successful moves triggers best-effort rollback.

    If rollback itself encounters an error, the original organization error
    is still re-raised.
    """
    folder = safe_fs._normalize_path(folder)
    files = planner.get_files(folder)

    if not files:
        return []

    moved_files: list[MoveRecord] = []

    try:
        for file_path in files:
            # The file may have disappeared or changed since the initial scan.
            if not safe_fs._is_safe_regular_file(file_path):
                continue

            category = rules.get_category(file_path)

            destination = safe_fs._safe_category_directory(
                folder,
                category,
            )

            target = _get_destination_path(
                destination,
                file_path.name,
            )

            safe_fs._move_file(
                file_path,
                target,
            )

            # Only record a move after the filesystem operation succeeds.
            moved_files.append(
                {
                    "source": file_path,
                    "destination": target,
                    "category": category,
                }
            )

    except (OSError, shutil.Error):
        # Restore every move completed before the failure, treating the
        # explicitly selected folder as the trusted boundary.
        _rollback_moves(moved_files, root=folder)

        # Preserve the original failure for the caller/GUI.
        raise

    return moved_files


def undo_organization(
    moved_files: Iterable[Mapping[str, object]] | None,
    *,
    root: PathLike | None = None,
) -> list[MoveRecord]:
    """
    Restore files from a completed organization operation.

    Files are processed in reverse order.

    Safety rules:
        - Existing original locations are never overwritten.
        - Missing destination files are skipped.
        - The explicitly selected ``root`` (or inferred non-anchor boundary)
          may itself be a symlink or junction; descendant symlinks/junctions
          below it are rejected.
        - Invalid history records are skipped.
        - Failure to restore one file does not stop remaining files.

    Returns:
        list[MoveRecord]:
            Information about every successfully restored file.

    Each restored record contains:

        source
            Previous organized location.

        destination
            Original location.
    """
    if not moved_files:
        return []

    normalized_root = safe_fs._normalize_path(root) if root is not None else None
    restored_files: list[MoveRecord] = []

    # Convert generators/iterators to a stable list before reversing.
    operations = list(moved_files)

    for item in reversed(operations):
        if not isinstance(item, Mapping):
            continue

        paths = safe_fs._record_paths(item)

        if paths is None:
            continue

        source, destination = paths

        expected_identity = _extract_identity_tuple(item)
        if safe_fs._restore_single_move(
            source,
            destination,
            root=normalized_root,
            expected_identity=expected_identity,
        ):
            restored_files.append(
                {
                    "source": destination,
                    "destination": source,
                }
            )

    return restored_files


__all__ = [
    "PlanExecutionError",
    "dry_run",
    "execute_plan",
    "get_unique_path",
    "organize_folder",
    "undo_organization",
]
