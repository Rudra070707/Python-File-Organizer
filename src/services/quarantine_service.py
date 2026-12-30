"""Safe, reversible, same-volume Duplicate Quarantine service (WP6-C3).

Reuses the existing ``safe_fs`` verified-handle primitives and the existing
``HistoryService`` persistent Undo engine and write-ahead journal.

Design guarantees:
    - Windows-only (``safe_fs.is_persistent_undo_supported()``); fails closed
      on POSIX before creating directories or moving files.
    - Same-volume layout: ``<root>/.file_organizer_quarantine/<op_id>/<name>``.
    - Enforces at least one verified physically distinct file remains in every
      affected duplicate group (revalidated immediately before execution).
    - Rejects hard-link aliases, unstable entries, symlinks, junctions,
      reparse points, directories, and cross-volume destinations.
    - Never overwrites existing quarantine files and never permanently deletes
      any file.
    - Persists write-ahead intent in ``history.undo_journal.json``
      (``mode="quarantine"``) before the first move and commits final
      ``OperationRecord`` to ``history.json`` before clearing the journal.
    - Uses handle-verified ``destination_identity`` directly from
      ``safe_fs._no_clobber_move()`` (never a blind post-close ``lstat()``).
"""

from __future__ import annotations

import contextlib
import logging
import os
import stat
import threading
import time
import uuid
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path

if __package__ and "." in __package__:
    from ..core import planner as _planner
    from ..core import safe_fs
    from ..core.duplicates import (
        DuplicateEntryStatus,
        DuplicateFileEntry,
        DuplicateGroup,
        DuplicateScanResult,
    )
    from ..core.models import (
        FolderIdentity,
        OperationCancelledError,
        OperationPhase,
        ProgressCallback,
        ProgressEvent,
        SourceIdentity,
        emit_progress,
    )
    from ..core.quarantine import (
        QUARANTINE_DIR_NAME,
        QUARANTINE_OPERATION_TYPE,
        QuarantineExecutionError,
        QuarantinePlan,
        QuarantinePlanItem,
        QuarantineResult,
        QuarantineStatus,
        QuarantineValidationError,
    )
    from ..infrastructure.logging_setup import redact_path, safe_log
    from ..infrastructure.storage import StorageError
    from .history_service import (
        HistoryOperationStatus,
        HistoryService,
        MovedFileRecord,
        OperationRecord,
        UndoJournalEntry,
        UndoStatus,
    )
else:
    from core import planner as _planner
    from core import safe_fs
    from core.duplicates import (
        DuplicateEntryStatus,
        DuplicateFileEntry,
        DuplicateGroup,
        DuplicateScanResult,
    )
    from core.models import (
        FolderIdentity,
        OperationCancelledError,
        OperationPhase,
        ProgressCallback,
        ProgressEvent,
        SourceIdentity,
        emit_progress,
    )
    from core.quarantine import (
        QUARANTINE_DIR_NAME,
        QUARANTINE_OPERATION_TYPE,
        QuarantineExecutionError,
        QuarantinePlan,
        QuarantinePlanItem,
        QuarantineResult,
        QuarantineStatus,
        QuarantineValidationError,
    )
    from infrastructure.logging_setup import redact_path, safe_log
    from infrastructure.storage import StorageError
    from services.history_service import (
        HistoryOperationStatus,
        HistoryService,
        MovedFileRecord,
        OperationRecord,
        UndoJournalEntry,
        UndoStatus,
    )


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _is_cancelled(cancel_event: threading.Event | None) -> bool:
    return cancel_event is not None and cancel_event.is_set()


def _norm(path: str | Path) -> str:
    return os.path.normcase(str(path))


def _unique_quarantine_name(filename: str, used_keys: set[str]) -> str:
    """Preserve original filename where possible; suffix _1, _2... on collisions."""
    candidate = filename
    key = os.path.normcase(candidate)
    if key not in used_keys:
        used_keys.add(key)
        return candidate
    p = Path(filename)
    stem, suffix = p.stem, p.suffix
    counter = 1
    while True:
        candidate = f"{stem}_{counter}{suffix}"
        key = os.path.normcase(candidate)
        if key not in used_keys:
            used_keys.add(key)
            return candidate
        counter += 1


def _verify_regular_file_identity(
    path: Path,
    expected: SourceIdentity,
    *,
    expected_dev: int | None = None,
) -> tuple[bool, str]:
    """Revalidate ``path`` strictly without following links or junctions."""
    try:
        if safe_fs._is_link_or_junction(path):
            return (False, "Path is a symbolic link or junction.")
        st = os.lstat(path)
    except FileNotFoundError:
        return (False, "File is no longer present.")
    except OSError as error:
        return (False, f"Could not inspect file: {error}")
    if _planner._is_reparse_or_link_stat(st) or not stat.S_ISREG(st.st_mode):
        return (False, "Path is not a regular file.")
    if expected_dev is not None and st.st_dev != expected_dev:
        return (False, "File is not on the same volume as the quarantine directory.")
    if not safe_fs._matches_expected_identity(st, expected.as_tuple()):
        return (False, "File identity changed since duplicate scanning.")
    return (True, "")


def _ensure_safe_dir_same_volume(path: Path, expected_dev: int) -> tuple[int, int]:
    """Create (if absent) and validate a real non-link directory on ``expected_dev``."""
    try:
        if safe_fs._is_link_or_junction(path):
            raise QuarantineValidationError(
                f"Refusing to use symlink or junction as quarantine directory: {path}"
            )
        exists = safe_fs._entry_exists_strict(path)
    except QuarantineValidationError:
        raise
    except OSError as error:
        raise QuarantineValidationError(
            f"Could not inspect quarantine directory {path}: {error}"
        ) from error

    if not exists:
        try:
            path.mkdir(parents=False, exist_ok=False)
        except FileExistsError:
            pass
        except OSError as error:
            raise QuarantineValidationError(
                f"Could not create quarantine directory {path}: {error}"
            ) from error

    if safe_fs._is_link_or_junction(path):
        raise QuarantineValidationError(
            f"Refusing to use symlink or junction as quarantine directory: {path}"
        )
    identity = safe_fs._capture_directory_identity(path)
    if identity is None:
        raise QuarantineValidationError(f"Could not verify quarantine directory identity: {path}")
    if identity[0] != expected_dev:
        raise QuarantineValidationError(
            f"Quarantine directory is not on the same volume as source files: {path}"
        )
    return identity


class QuarantineService:
    """Executes safe, reversible, journaled duplicate quarantine on Windows."""

    def __init__(
        self,
        *,
        history_service: HistoryService,
        logger: logging.Logger | None = None,
    ) -> None:
        self._history_service = history_service
        self._logger = logger

    def build_plan(
        self,
        scan_result: DuplicateScanResult,
        selected_paths: set[str] | frozenset[str] | list[str] | tuple[str, ...],
        *,
        operation_id: str | None = None,
    ) -> QuarantinePlan:
        """
        Validate explicit user selection and construct an immutable ``QuarantinePlan``.

        Enforces:
            - Persistent Undo platform capability (Windows only).
            - Non-empty explicit selection.
            - Every selected path belongs to a verified duplicate group.
            - Hard-link aliases and unstable entries are rejected.
            - At least one distinct physical file remains in every affected group.
            - Same-volume quarantine root ``<root>/.file_organizer_quarantine/<op_id>``.
        """
        if not safe_fs.is_persistent_undo_supported():
            raise QuarantineValidationError(
                "Persistent duplicate quarantine and Undo are currently supported only on Windows."
            )

        if scan_result.is_multi_folder:
            raise QuarantineValidationError(
                "Duplicate quarantine is disabled for multi-folder scan results to preserve "
                "same-volume Undo and rollback safety. Scan a single folder to quarantine copies."
            )

        if scan_result.recursive:
            raise QuarantineValidationError(
                "Duplicate quarantine is disabled for recursive scan results. "
                "Turn off 'Include subfolders' and scan a single folder to quarantine copies."
            )

        selected_norm = {_norm(p) for p in selected_paths if isinstance(p, str) and p.strip()}
        if not selected_norm:
            raise QuarantineValidationError("No duplicate files were selected for quarantine.")

        root = Path(scan_result.root_folder)
        if not root.is_dir():
            raise QuarantineValidationError(f"Source folder is unavailable: {root}")

        # Index strictly verified physical entries from duplicate groups only.
        path_to_group_entry: dict[str, tuple[DuplicateGroup, DuplicateFileEntry]] = {}
        alias_paths: set[str] = set()
        for group in scan_result.groups:
            for alias in group.hard_link_aliases:
                alias_paths.add(_norm(alias.path))
            for entry in group.files:
                path_to_group_entry[_norm(entry.path)] = (group, entry)

        selected_by_group: dict[str, list[DuplicateFileEntry]] = defaultdict(list)
        selected_phys_keys: set[tuple[int, int]] = set()
        plan_items_raw: list[tuple[DuplicateGroup, DuplicateFileEntry]] = []

        for key in sorted(selected_norm):
            if key in alias_paths:
                raise QuarantineValidationError(
                    "Hard-link aliases cannot be quarantined as independent duplicate copies."
                )
            pair = path_to_group_entry.get(key)
            if pair is None:
                raise QuarantineValidationError(
                    "One or more selected files do not belong to a verified duplicate group."
                )
            group, entry = pair
            if entry.status is not DuplicateEntryStatus.VERIFIED:
                raise QuarantineValidationError(
                    f"Selected file is not eligible for quarantine: {entry.filename}"
                )
            if entry.identity is None or entry.identity.ino <= 0:
                raise QuarantineValidationError(
                    f"Selected file lacks reliable identity metadata: {entry.filename}"
                )
            if entry.found_recursively:
                raise QuarantineValidationError(
                    "Duplicate quarantine does not accept files discovered recursively: "
                    f"{entry.filename}"
                )
            if entry.source_root and _norm(entry.source_root) != _norm(root):
                raise QuarantineValidationError(
                    f"Selected file belongs to a different scan root: {entry.filename}"
                )
            src_path = Path(entry.path)
            if not safe_fs._is_within_root(src_path, root):
                raise QuarantineValidationError(
                    f"Selected file is outside the scanned root folder: {entry.filename}"
                )
            phys_key = (entry.identity.dev, entry.identity.ino)
            if phys_key in selected_phys_keys:
                raise QuarantineValidationError(
                    f"Selected entries share the same physical file identity: {entry.filename}"
                )
            selected_phys_keys.add(phys_key)
            selected_by_group[group.group_id].append(entry)
            plan_items_raw.append((group, entry))

        # Preserve at least one distinct physical copy in every affected group.
        affected_remaining: list[tuple[str, int]] = []
        group_map = {g.group_id: g for g in scan_result.groups}
        for group_id in sorted(selected_by_group):
            group = group_map[group_id]
            all_phys = {
                (e.identity.dev, e.identity.ino)
                for e in group.files
                if e.identity is not None and e.identity.ino > 0
            }
            chosen_phys = {
                (e.identity.dev, e.identity.ino)
                for e in selected_by_group[group_id]
                if e.identity is not None and e.identity.ino > 0
            }
            remaining = len(all_phys - chosen_phys)
            if remaining < 1:
                raise QuarantineValidationError(
                    f"Group {group_id} must keep at least one copy outside quarantine."
                )
            affected_remaining.append((group_id, remaining))

        op_id = f"quarantine-{uuid.uuid4()}"
        quarantine_root = root / QUARANTINE_DIR_NAME
        op_dir = quarantine_root / op_id
        used_names: set[str] = set()

        plan_items_raw.sort(
            key=lambda pair: (pair[0].group_id, pair[1].filename.casefold(), pair[1].path)
        )
        items: list[QuarantinePlanItem] = []
        for group, entry in plan_items_raw:
            if entry.identity is None:
                raise QuarantineValidationError(
                    f"Selected entry is missing verified file identity: {entry.filename}"
                )
            dest_name = _unique_quarantine_name(entry.filename, used_names)
            dest_path = op_dir / dest_name
            items.append(
                QuarantinePlanItem(
                    group_id=group.group_id,
                    sha256=group.sha256,
                    source_path=entry.path,
                    destination_path=str(dest_path),
                    filename=entry.filename,
                    size_bytes=entry.size_bytes,
                    expected_identity=entry.identity,
                )
            )

        return QuarantinePlan(
            operation_id=op_id,
            root_folder=str(root),
            quarantine_root=str(quarantine_root),
            operation_dir=str(op_dir),
            items=tuple(items),
            affected_group_remaining=tuple(affected_remaining),
        )

    def execute_quarantine(
        self,
        plan: QuarantinePlan,
        *,
        scan_result: DuplicateScanResult,
        cancel_event: threading.Event | None = None,
        progress_callback: ProgressCallback | None = None,
    ) -> QuarantineResult:
        """
        Execute ``plan`` safely with root pinning, WAL journaling, handle-verified
        no-clobber moves, non-cancellable rollback, and History integration.
        """
        if not safe_fs.is_persistent_undo_supported():
            raise QuarantineValidationError(
                "Persistent duplicate quarantine and Undo are currently supported only on Windows."
            )

        # Refuse to proceed if any unresolved Undo or quarantine journal exists.
        self._history_service._ensure_recovery_ready()

        # Revalidate duplicate-group preservation rules in the service layer.
        self.build_plan(
            scan_result,
            [item.source_path for item in plan.items],
            operation_id=plan.operation_id,
        )

        root = Path(plan.root_folder)
        quarantine_root = Path(plan.quarantine_root)
        op_dir = Path(plan.operation_dir)
        expected_q_root = root / QUARANTINE_DIR_NAME
        if _norm(quarantine_root) != _norm(expected_q_root):
            raise QuarantineValidationError("Invalid quarantine root location.")
        if not safe_fs._is_within_root(op_dir, quarantine_root):
            raise QuarantineValidationError("Invalid quarantine operation directory.")

        raw_root_id = safe_fs._capture_directory_identity(root)
        if raw_root_id is None:
            raise QuarantineValidationError(
                f"Source root is missing, inaccessible, or a symlink/junction: {root}"
            )
        root_identity = FolderIdentity(dev=raw_root_id[0], ino=raw_root_id[1])
        expected_dev = root_identity.dev

        if _is_cancelled(cancel_event):
            emit_progress(
                progress_callback,
                ProgressEvent(
                    phase=OperationPhase.CANCELLED,
                    completed=0,
                    total=plan.file_count,
                    status="cancelled",
                    message="Quarantine cancelled before starting.",
                ),
            )
            raise OperationCancelledError(
                "Quarantine cancelled before moving any files.",
                phase=OperationPhase.EXECUTING,
            )

        start_perf = time.perf_counter()
        started_iso = _utc_now_iso()
        moved_records: list[MovedFileRecord] = []
        attempted_indices: list[int] = []
        planned_move_records: list[MovedFileRecord] = [
            MovedFileRecord(
                source=item.source_path,
                destination=item.destination_path,
                category="Quarantine",
                destination_identity=None,
                group_id=item.group_id,
                sha256=item.sha256,
                size_bytes=item.size_bytes,
                source_identity=item.expected_identity,
            )
            for item in plan.items
        ]

        safe_log(
            self._logger,
            logging.INFO,
            "duplicate_quarantine_started",
            op_id=plan.operation_id,
            files=plan.file_count,
            folder=redact_path(str(root)),
        )

        # Build retained-copy map to verify at least one copy per group is still valid right now.
        selected_norm = {_norm(it.source_path) for it in plan.items}
        group_map = {g.group_id: g for g in scan_result.groups}
        affected_groups = sorted({it.group_id for it in plan.items})
        selected_phys_set = {
            (it.expected_identity.dev, it.expected_identity.ino) for it in plan.items
        }

        journal_entry = UndoJournalEntry(
            operation_id=plan.operation_id,
            started_at=started_iso,
            root_folder=str(root),
            root_identity=root_identity,
            mode="quarantine",
            quarantine_root=str(quarantine_root),
            planned_moves=tuple(planned_move_records),
        )
        journal_written = False
        execution_error: BaseException | None = None
        cancelled_mid_flight = False
        failed_items: list[tuple[str, str]] = []

        with safe_fs._pin_directory(root, root_identity.as_tuple()):
            # Verify all sources AND verify retained copies are still intact BEFORE any mutation.
            for gid in affected_groups:
                grp = group_map[gid]
                valid_retained = 0
                for member in grp.files:
                    if _norm(member.path) in selected_norm or member.identity is None:
                        continue
                    ok, _why = _verify_regular_file_identity(
                        Path(member.path), member.identity, expected_dev=expected_dev
                    )
                    if ok and (member.identity.dev, member.identity.ino) not in selected_phys_set:
                        valid_retained += 1
                if valid_retained < 1:
                    raise QuarantineValidationError(
                        f"Group {gid} no longer has an intact retained copy outside quarantine."
                    )

            for item in plan.items:
                ok, why = _verify_regular_file_identity(
                    Path(item.source_path),
                    item.expected_identity,
                    expected_dev=expected_dev,
                )
                if not ok:
                    raise QuarantineValidationError(
                        f"Selected file failed pre-quarantine verification ({item.filename}): {why}"
                    )
                if safe_fs._entry_exists_strict(Path(item.destination_path)):
                    raise QuarantineValidationError(
                        f"Quarantine destination already exists: {item.destination_path}"
                    )

            if _is_cancelled(cancel_event):
                raise OperationCancelledError(
                    "Quarantine cancelled before moving any files.",
                    phase=OperationPhase.EXECUTING,
                )

            # Create and verify same-volume quarantine root + operation directory.
            q_root_id = _ensure_safe_dir_same_volume(quarantine_root, expected_dev)
            op_dir_id = _ensure_safe_dir_same_volume(op_dir, expected_dev)

            # Write-ahead journal BEFORE first filesystem mutation.
            self._history_service._save_journal(journal_entry)
            journal_written = True

            total = len(plan.items)
            for idx, item in enumerate(plan.items):
                if _is_cancelled(cancel_event):
                    cancelled_mid_flight = True
                    break

                src = Path(item.source_path)
                dst = Path(item.destination_path)

                emit_progress(
                    progress_callback,
                    ProgressEvent(
                        phase=OperationPhase.EXECUTING,
                        completed=idx,
                        total=total,
                        current_file=item.filename,
                        status="in_progress",
                        message=f"Quarantining {idx + 1} of {total}: {item.filename}",
                    ),
                )

                try:
                    # Re-verify quarantine directory identities & destination absence.
                    if (
                        safe_fs._capture_directory_identity(quarantine_root) != q_root_id
                        or safe_fs._capture_directory_identity(op_dir) != op_dir_id
                    ):
                        raise OSError("Quarantine directory identity changed during execution.")
                    if safe_fs._entry_exists_strict(dst):
                        raise FileExistsError(f"Quarantine destination already exists: {dst}")

                    ok, why = _verify_regular_file_identity(
                        src, item.expected_identity, expected_dev=expected_dev
                    )
                    if not ok:
                        raise OSError(f"Source verification failed: {why}")

                    # Persist per-move WAL intent before moving.
                    attempted_indices.append(idx)
                    journal_entry = UndoJournalEntry(
                        operation_id=plan.operation_id,
                        started_at=started_iso,
                        root_folder=str(root),
                        root_identity=root_identity,
                        current_move_index=idx,
                        attempted_indices=tuple(attempted_indices),
                        mode="quarantine",
                        quarantine_root=str(quarantine_root),
                        planned_moves=tuple(planned_move_records),
                    )
                    self._history_service._save_journal(journal_entry)

                    # Verified-handle no-clobber same-volume move.
                    moved_tuple = safe_fs._no_clobber_move(
                        src,
                        dst,
                        expected_identity=item.expected_identity.as_tuple(),
                    )
                    if (
                        not isinstance(moved_tuple, tuple)
                        or len(moved_tuple) != 4
                        or moved_tuple[1] <= 0
                    ):
                        raise OSError(
                            f"Could not capture verified destination identity for {item.filename}"
                        )
                    dest_identity = SourceIdentity(
                        dev=moved_tuple[0],
                        ino=moved_tuple[1],
                        size_bytes=moved_tuple[2],
                        mtime_ns=moved_tuple[3],
                    )
                    rec = MovedFileRecord(
                        source=item.source_path,
                        destination=item.destination_path,
                        category="Quarantine",
                        destination_identity=dest_identity,
                        group_id=item.group_id,
                        sha256=item.sha256,
                        size_bytes=item.size_bytes,
                        source_identity=item.expected_identity,
                    )
                    moved_records.append(rec)
                    planned_move_records[idx] = rec

                    # Update WAL with handle-verified destination identity.
                    journal_entry = UndoJournalEntry(
                        operation_id=plan.operation_id,
                        started_at=started_iso,
                        root_folder=str(root),
                        root_identity=root_identity,
                        current_move_index=None,
                        attempted_indices=tuple(attempted_indices),
                        mode="quarantine",
                        quarantine_root=str(quarantine_root),
                        planned_moves=tuple(planned_move_records),
                    )
                    self._history_service._save_journal(journal_entry)
                except BaseException as error:
                    failed_items.append((item.source_path, str(error)))
                    execution_error = error
                    break

            # ----------------------------------------------------------------
            # Rollback path on cancellation or failure after >= 1 move
            # ----------------------------------------------------------------
            if cancelled_mid_flight or execution_error is not None:
                if not moved_records:
                    if journal_written:
                        self._history_service._clear_journal()
                    if cancelled_mid_flight:
                        raise OperationCancelledError(
                            "Quarantine cancelled before moving any files.",
                            phase=OperationPhase.EXECUTING,
                        )
                    if execution_error is None:
                        raise QuarantineExecutionError(
                            "Quarantine failed before moving any files due to an unknown error.",
                            operation_id=plan.operation_id,
                            status=QuarantineStatus.FAILED,
                            journal_retained=False,
                        )
                    if not isinstance(execution_error, Exception):
                        raise execution_error
                    raise QuarantineExecutionError(
                        f"Quarantine failed before moving any files: {execution_error}",
                        operation_id=plan.operation_id,
                        status=QuarantineStatus.FAILED,
                        journal_retained=False,
                    ) from execution_error

                # Reverse-order non-cancellable rollback using verified destination identities.
                emit_progress(
                    progress_callback,
                    ProgressEvent(
                        phase=OperationPhase.ROLLING_BACK,
                        completed=0,
                        total=len(moved_records),
                        status="in_progress",
                        message=f"Rolling back {len(moved_records)} quarantined file(s)...",
                    ),
                )
                restored_recs: list[MovedFileRecord] = []
                unrestored_recs: list[MovedFileRecord] = []
                for rec in reversed(moved_records):
                    exp_id = (
                        rec.destination_identity.as_tuple()
                        if rec.destination_identity is not None
                        else None
                    )
                    ok = safe_fs._restore_single_move(
                        Path(rec.source),
                        Path(rec.destination),
                        root=root,
                        expected_identity=exp_id,
                    )
                    if ok:
                        restored_recs.append(rec)
                    else:
                        unrestored_recs.append(rec)

                # Clean up empty operation dir best-effort only (never delete non-empty dirs!).
                if not unrestored_recs:
                    with contextlib.suppress(OSError):
                        op_dir.rmdir()

                op_status = (
                    HistoryOperationStatus.CANCELLED
                    if cancelled_mid_flight
                    else (
                        HistoryOperationStatus.PARTIAL
                        if unrestored_recs
                        else HistoryOperationStatus.FAILED
                    )
                )
                undo_st = UndoStatus.NOT_UNDONE if unrestored_recs else UndoStatus.NOT_UNDOABLE
                msg_text = (
                    "Quarantine cancelled; all moved files were rolled back."
                    if (cancelled_mid_flight and not unrestored_recs)
                    else (
                        f"Quarantine interrupted; {len(restored_recs)} restored, "
                        f"{len(unrestored_recs)} remain in quarantine."
                        if unrestored_recs
                        else f"Quarantine failed and rolled back {len(restored_recs)} file(s): "
                        f"{execution_error}"
                    )
                )

                journal_retained = False
                try:
                    ops = list(self._history_service._load_operations_raw())
                    ops.append(
                        OperationRecord(
                            operation_id=plan.operation_id,
                            timestamp=started_iso,
                            root_folder=str(root),
                            root_identity=root_identity,
                            status=op_status,
                            moves=tuple(reversed(unrestored_recs)),
                            rolled_back_count=len(restored_recs),
                            failed_message=msg_text,
                            undo_status=undo_st,
                            operation_type=QUARANTINE_OPERATION_TYPE,
                            quarantine_root=str(quarantine_root),
                        )
                    )
                    self._history_service._save_operations(ops)
                    if not unrestored_recs:
                        self._history_service._clear_journal()
                    else:
                        # All remaining files are durably recorded in history.json for Undo.
                        self._history_service._clear_journal()
                except StorageError:
                    journal_retained = True

                if cancelled_mid_flight:
                    raise OperationCancelledError(
                        msg_text,
                        phase=OperationPhase.EXECUTING,
                        moved_files=tuple(
                            {"source": r.source, "destination": r.destination}
                            for r in moved_records
                        ),
                        restored_files=tuple(
                            {"source": r.source, "destination": r.destination}
                            for r in restored_recs
                        ),
                        unrestored_files=tuple(
                            {"source": r.source, "destination": r.destination}
                            for r in unrestored_recs
                        ),
                    )
                if execution_error is not None and not isinstance(execution_error, Exception):
                    raise execution_error
                raise QuarantineExecutionError(
                    msg_text,
                    operation_id=plan.operation_id,
                    status=(
                        QuarantineStatus.PARTIAL if unrestored_recs else QuarantineStatus.FAILED
                    ),
                    moved_paths=tuple(r.source for r in moved_records),
                    restored_paths=tuple(r.source for r in restored_recs),
                    unrestored_paths=tuple(r.destination for r in unrestored_recs),
                    journal_retained=journal_retained,
                ) from execution_error

            # ----------------------------------------------------------------
            # Commit final OperationRecord BEFORE clearing WAL journal.
            # ----------------------------------------------------------------
            final_record = OperationRecord(
                operation_id=plan.operation_id,
                timestamp=started_iso,
                root_folder=str(root),
                root_identity=root_identity,
                status=HistoryOperationStatus.COMPLETED,
                moves=tuple(moved_records),
                undo_status=UndoStatus.NOT_UNDONE,
                operation_type=QUARANTINE_OPERATION_TYPE,
                quarantine_root=str(quarantine_root),
            )
            try:
                self._history_service.record_operation(final_record)
            except StorageError as err:
                raise QuarantineExecutionError(
                    "Files were moved to quarantine, but persisting operation history failed; "
                    "the recovery journal has been retained.",
                    operation_id=plan.operation_id,
                    status=QuarantineStatus.PARTIAL,
                    moved_paths=tuple(r.source for r in moved_records),
                    unrestored_paths=tuple(r.destination for r in moved_records),
                    journal_retained=True,
                ) from err

            self._history_service._clear_journal()

        elapsed = max(0.0, time.perf_counter() - start_perf)
        total_bytes = sum(r.size_bytes or 0 for r in moved_records)
        emit_progress(
            progress_callback,
            ProgressEvent(
                phase=OperationPhase.COMPLETED,
                completed=len(moved_records),
                total=len(moved_records),
                status="completed",
                message=(
                    f"Quarantined {len(moved_records)} duplicate file(s) (reversible in History)."
                ),
            ),
        )
        safe_log(
            self._logger,
            logging.INFO,
            "duplicate_quarantine_completed",
            op_id=plan.operation_id,
            moved=len(moved_records),
            bytes=total_bytes,
            duration_s=round(elapsed, 4),
            root=redact_path(str(root)),
        )
        return QuarantineResult(
            operation_id=plan.operation_id,
            status=QuarantineStatus.COMPLETED,
            root_folder=str(root),
            quarantine_dir=str(op_dir),
            quarantined_files=tuple(r.destination for r in moved_records),
            total_bytes_quarantined=total_bytes,
            history_persisted=True,
            journal_retained=False,
            message=(
                f"Quarantined {len(moved_records)} file(s) to {op_dir}. "
                "You can restore them anytime from History → Undo."
            ),
            duration_seconds=elapsed,
        )


__all__ = ["QuarantineService"]
