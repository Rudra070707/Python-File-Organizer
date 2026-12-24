"""Persistent operation history, write-ahead Undo journal, and identity-validated Undo.

Persistent Undo strictly requires:
    1. Positive-inode ``FolderIdentity`` for a real (non-reparse) root directory,
       captured BEFORE execution and pinned via ``safe_fs._pin_directory()``
       for the duration of Undo.
    2. Positive-inode handle-verified ``SourceIdentity`` for every moved
       destination file.
    3. Write-ahead Undo intent journaling (``<history_name>.undo_journal.json``)
       so interrupted Undo operations or post-restore persistence failures can
       be reconciled deterministically from actual filesystem identities.
"""

from __future__ import annotations

import contextlib
import logging
import os
import stat
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path

if __package__ and "." in __package__:
    from ..core import safe_fs
    from ..core.models import DryRunResult, FolderIdentity, SourceIdentity
    from ..infrastructure.logging_setup import redact_path, safe_log
    from ..infrastructure.storage import (
        AtomicJsonStore,
        CorruptDataError,
        PathLike,
        StorageError,
        UnsupportedSchemaVersionError,
        get_app_data_paths,
    )
else:
    from core import safe_fs
    from core.models import DryRunResult, FolderIdentity, SourceIdentity
    from infrastructure.logging_setup import redact_path, safe_log
    from infrastructure.storage import (
        AtomicJsonStore,
        CorruptDataError,
        PathLike,
        StorageError,
        UnsupportedSchemaVersionError,
        get_app_data_paths,
    )

HISTORY_SCHEMA_VERSION = 1
UNDO_JOURNAL_SCHEMA_VERSION = 1
DEFAULT_MAX_HISTORY_RECORDS = 100
_UNSET = object()


class HistoryOperationStatus(StrEnum):
    """Outcome classification of a recorded organization operation."""

    COMPLETED = "completed"
    PARTIAL = "partial"
    CANCELLED = "cancelled"
    FAILED = "failed"


class UndoStatus(StrEnum):
    """Undo eligibility and completion status for a recorded operation."""

    NOT_UNDONE = "not_undone"
    UNDONE = "undone"
    PARTIALLY_UNDONE = "partially_undone"
    NOT_UNDOABLE = "not_undoable"


class UndoPersistenceError(StorageError):
    """
    Raised when filesystem Undo changes succeeded but persisting history failed.

    Carries exact restored/unrestored records, the underlying persistence error,
    whether the write-ahead journal was retained for automatic restart recovery,
    and whether manual recovery is required.
    """

    def __init__(
        self,
        message: str,
        *,
        operation_id: str,
        restored_files: tuple[MovedFileRecord, ...],
        unrestored_files: tuple[MovedFileRecord, ...],
        undo_status: UndoStatus,
        persistence_error: StorageError,
        journal_retained: bool,
        manual_recovery_required: bool,
    ) -> None:
        super().__init__(message)
        self.operation_id = operation_id
        self.restored_files = restored_files
        self.unrestored_files = unrestored_files
        self.undo_status = undo_status
        self.persistence_error = persistence_error
        self.journal_retained = journal_retained
        self.manual_recovery_required = manual_recovery_required


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _validate_text(value: object, field_name: str, *, allow_nul: bool = False) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must be a non-empty string.")
    if not allow_nul and "\x00" in value:
        raise ValueError(f"{field_name} must not contain NUL bytes.")
    return value


def _validate_non_negative_int(value: object, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{field_name} must be a non-negative integer.")
    return value


def _validate_int_tuple(raw: object, field_name: str) -> tuple[int, ...]:
    if not isinstance(raw, list) or any(
        isinstance(item, bool) or not isinstance(item, int) or item < 0 for item in raw
    ):
        raise ValueError(f"{field_name} must be a list of non-negative integers.")
    return tuple(raw)


def _identity_to_dict(identity: SourceIdentity | None) -> dict[str, int] | None:
    if identity is None:
        return None
    return {
        "dev": identity.dev,
        "ino": identity.ino,
        "size_bytes": identity.size_bytes,
        "mtime_ns": identity.mtime_ns,
    }


def _identity_from_dict(raw: object) -> SourceIdentity | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError("destination_identity must be a JSON object or null.")
    required = ("dev", "ino", "size_bytes", "mtime_ns")
    if any(key not in raw for key in required):
        raise ValueError("destination_identity is missing required fields.")
    return SourceIdentity(
        dev=raw["dev"],
        ino=raw["ino"],
        size_bytes=raw["size_bytes"],
        mtime_ns=raw["mtime_ns"],
    )


def _capture_folder_identity(folder: PathLike) -> FolderIdentity | None:
    """Capture ``FolderIdentity`` for a real non-link directory (None for reparse roots)."""
    raw = safe_fs._capture_directory_identity(Path(folder))
    if raw is None:
        return None
    return FolderIdentity(dev=raw[0], ino=raw[1])


@dataclass(frozen=True)
class MovedFileRecord:
    """Persisted record of one completed file move (organization or quarantine)."""

    source: str
    destination: str
    category: str
    destination_identity: SourceIdentity | None = None
    undone: bool = False
    undo_reason: str | None = None
    group_id: str | None = None
    sha256: str | None = None
    size_bytes: int | None = None
    source_identity: SourceIdentity | None = None

    def __post_init__(self) -> None:
        _validate_text(self.source, "source")
        _validate_text(self.destination, "destination")
        _validate_text(self.category, "category")
        if self.destination_identity is not None and not isinstance(
            self.destination_identity, SourceIdentity
        ):
            raise TypeError("destination_identity must be a SourceIdentity instance or None.")
        if self.source_identity is not None and not isinstance(
            self.source_identity, SourceIdentity
        ):
            raise TypeError("source_identity must be a SourceIdentity instance or None.")
        if not isinstance(self.undone, bool):
            raise TypeError("undone must be a bool.")
        if self.undo_reason is not None and not isinstance(self.undo_reason, str):
            raise TypeError("undo_reason must be a string or None.")
        if self.group_id is not None and not isinstance(self.group_id, str):
            raise TypeError("group_id must be a string or None.")
        if self.sha256 is not None and (not isinstance(self.sha256, str) or len(self.sha256) != 64):
            raise ValueError("sha256 must be a 64-character hex digest or None.")
        if self.size_bytes is not None:
            _validate_non_negative_int(self.size_bytes, "size_bytes")

    def to_dict(self) -> dict[str, object]:
        data: dict[str, object] = {
            "source": self.source,
            "destination": self.destination,
            "category": self.category,
            "destination_identity": _identity_to_dict(self.destination_identity),
            "undone": self.undone,
            "undo_reason": self.undo_reason,
        }
        if self.group_id is not None:
            data["group_id"] = self.group_id
        if self.sha256 is not None:
            data["sha256"] = self.sha256
        if self.size_bytes is not None:
            data["size_bytes"] = self.size_bytes
        if self.source_identity is not None:
            data["source_identity"] = _identity_to_dict(self.source_identity)
        return data

    @classmethod
    def from_dict(cls, raw: object) -> MovedFileRecord:
        if not isinstance(raw, dict):
            raise ValueError("Moved file record must be a JSON object.")
        raw_size = raw.get("size_bytes")
        return cls(
            source=_validate_text(raw.get("source"), "source"),
            destination=_validate_text(raw.get("destination"), "destination"),
            category=_validate_text(raw.get("category"), "category"),
            destination_identity=_identity_from_dict(raw.get("destination_identity")),
            undone=raw.get("undone", False),
            undo_reason=raw.get("undo_reason"),
            group_id=raw.get("group_id"),
            sha256=raw.get("sha256"),
            size_bytes=(
                _validate_non_negative_int(raw_size, "size_bytes") if raw_size is not None else None
            ),
            source_identity=_identity_from_dict(raw.get("source_identity")),
        )


@dataclass(frozen=True)
class OperationRecord:
    """Immutable persisted record of one executed organization or quarantine operation."""

    operation_id: str
    timestamp: str
    root_folder: str
    status: HistoryOperationStatus
    moves: tuple[MovedFileRecord, ...]
    root_identity: FolderIdentity | None = None
    skipped_files: tuple[str, ...] = ()
    rolled_back_count: int = 0
    failed_message: str | None = None
    undo_status: UndoStatus = UndoStatus.NOT_UNDONE
    undo_timestamp: str | None = None
    operation_type: str = "organize"
    quarantine_root: str | None = None

    def __post_init__(self) -> None:
        _validate_text(self.operation_id, "operation_id")
        _validate_text(self.timestamp, "timestamp")
        _validate_text(self.root_folder, "root_folder")
        _validate_text(self.operation_type, "operation_type")
        if not isinstance(self.status, HistoryOperationStatus):
            raise ValueError("status must be a HistoryOperationStatus value.")
        if not isinstance(self.undo_status, UndoStatus):
            raise ValueError("undo_status must be an UndoStatus value.")
        if not isinstance(self.moves, tuple):
            object.__setattr__(self, "moves", tuple(self.moves))
        if not isinstance(self.skipped_files, tuple):
            object.__setattr__(self, "skipped_files", tuple(self.skipped_files))
        if self.root_identity is not None and not isinstance(self.root_identity, FolderIdentity):
            raise TypeError("root_identity must be a FolderIdentity instance or None.")
        _validate_non_negative_int(self.rolled_back_count, "rolled_back_count")
        if self.failed_message is not None and not isinstance(self.failed_message, str):
            raise TypeError("failed_message must be a string or None.")
        if self.undo_timestamp is not None and not isinstance(self.undo_timestamp, str):
            raise TypeError("undo_timestamp must be a string or None.")
        if self.quarantine_root is not None and not isinstance(self.quarantine_root, str):
            raise TypeError("quarantine_root must be a string or None.")

    @property
    def can_undo(self) -> bool:
        """Return True only when sufficient identity exists to safely undo moves."""
        if self.undo_status not in (UndoStatus.NOT_UNDONE, UndoStatus.PARTIALLY_UNDONE):
            return False
        if self.root_identity is None:
            return False
        return any(not move.undone and move.destination_identity is not None for move in self.moves)

    def to_dict(self) -> dict[str, object]:
        data: dict[str, object] = {
            "operation_id": self.operation_id,
            "timestamp": self.timestamp,
            "root_folder": self.root_folder,
            "root_identity": (
                self.root_identity.to_dict() if self.root_identity is not None else None
            ),
            "status": self.status.value,
            "moves": [move.to_dict() for move in self.moves],
            "skipped_files": list(self.skipped_files),
            "rolled_back_count": self.rolled_back_count,
            "failed_message": self.failed_message,
            "undo_status": self.undo_status.value,
            "undo_timestamp": self.undo_timestamp,
        }
        if self.operation_type != "organize":
            data["operation_type"] = self.operation_type
        if self.quarantine_root is not None:
            data["quarantine_root"] = self.quarantine_root
        return data

    @classmethod
    def from_dict(cls, raw: object) -> OperationRecord:
        if not isinstance(raw, dict):
            raise ValueError("Operation record must be a JSON object.")

        raw_status = raw.get("status")
        if not isinstance(raw_status, str):
            raise ValueError("Operation status must be a string.")
        status = HistoryOperationStatus(raw_status)

        raw_undo_status = raw.get("undo_status", UndoStatus.NOT_UNDONE.value)
        if not isinstance(raw_undo_status, str):
            raise ValueError("undo_status must be a string.")
        undo_status = UndoStatus(raw_undo_status)

        raw_moves = raw.get("moves")
        if not isinstance(raw_moves, list):
            raise ValueError("moves must be a JSON list.")
        moves = tuple(MovedFileRecord.from_dict(item) for item in raw_moves)

        raw_skipped = raw.get("skipped_files", [])
        if not isinstance(raw_skipped, list) or not all(
            isinstance(item, str) for item in raw_skipped
        ):
            raise ValueError("skipped_files must be a list of strings.")

        raw_op_type = raw.get("operation_type", "organize")
        op_type = _validate_text(raw_op_type, "operation_type")

        return cls(
            operation_id=_validate_text(raw.get("operation_id"), "operation_id"),
            timestamp=_validate_text(raw.get("timestamp"), "timestamp"),
            root_folder=_validate_text(raw.get("root_folder"), "root_folder"),
            root_identity=FolderIdentity.from_dict(raw.get("root_identity")),
            status=status,
            moves=moves,
            skipped_files=tuple(raw_skipped),
            rolled_back_count=_validate_non_negative_int(
                raw.get("rolled_back_count", 0), "rolled_back_count"
            ),
            failed_message=raw.get("failed_message"),
            undo_status=undo_status,
            undo_timestamp=raw.get("undo_timestamp"),
            operation_type=op_type,
            quarantine_root=raw.get("quarantine_root"),
        )


@dataclass(frozen=True)
class UndoJournalEntry:
    """Write-ahead intent record tracking an in-progress Undo or Quarantine transaction."""

    operation_id: str
    started_at: str
    root_folder: str
    root_identity: FolderIdentity
    current_move_index: int | None = None
    attempted_indices: tuple[int, ...] = ()
    restored_indices: tuple[int, ...] = ()
    failed_indices: tuple[int, ...] = ()
    mode: str = "undo"
    quarantine_root: str | None = None
    planned_moves: tuple[MovedFileRecord, ...] = ()

    def to_dict(self) -> dict[str, object]:
        data: dict[str, object] = {
            "operation_id": self.operation_id,
            "started_at": self.started_at,
            "root_folder": self.root_folder,
            "root_identity": self.root_identity.to_dict(),
            "current_move_index": self.current_move_index,
            "attempted_indices": list(self.attempted_indices),
            "restored_indices": list(self.restored_indices),
            "failed_indices": list(self.failed_indices),
        }
        if self.mode != "undo":
            data["mode"] = self.mode
        if self.quarantine_root is not None:
            data["quarantine_root"] = self.quarantine_root
        if self.planned_moves:
            data["planned_moves"] = [m.to_dict() for m in self.planned_moves]
        return data

    @classmethod
    def from_dict(cls, raw: object) -> UndoJournalEntry:
        if not isinstance(raw, dict):
            raise ValueError("Undo journal entry must be a JSON object.")
        root_id = FolderIdentity.from_dict(raw.get("root_identity"))
        if root_id is None:
            raise ValueError("Undo journal requires a valid root_identity.")
        current_idx = raw.get("current_move_index")
        if current_idx is not None and (
            isinstance(current_idx, bool) or not isinstance(current_idx, int) or current_idx < 0
        ):
            raise ValueError("current_move_index must be a non-negative integer or null.")
        raw_mode = raw.get("mode", "undo")
        if raw_mode not in ("undo", "quarantine"):
            raise ValueError(f"Unsupported journal mode: {raw_mode!r}")
        raw_planned = raw.get("planned_moves", [])
        if not isinstance(raw_planned, list):
            raise ValueError("planned_moves must be a JSON list.")
        planned = tuple(MovedFileRecord.from_dict(item) for item in raw_planned)
        return cls(
            operation_id=_validate_text(raw.get("operation_id"), "operation_id"),
            started_at=_validate_text(raw.get("started_at"), "started_at"),
            root_folder=_validate_text(raw.get("root_folder"), "root_folder"),
            root_identity=root_id,
            current_move_index=current_idx,
            attempted_indices=_validate_int_tuple(
                raw.get("attempted_indices", []), "attempted_indices"
            ),
            restored_indices=_validate_int_tuple(
                raw.get("restored_indices", []), "restored_indices"
            ),
            failed_indices=_validate_int_tuple(raw.get("failed_indices", []), "failed_indices"),
            mode=raw_mode,
            quarantine_root=raw.get("quarantine_root"),
            planned_moves=planned,
        )


@dataclass(frozen=True)
class UndoResult:
    """Outcome of attempting identity-validated persistent Undo."""

    operation_id: str
    restored_files: tuple[MovedFileRecord, ...]
    failed_files: tuple[tuple[MovedFileRecord, str], ...]
    undo_status: UndoStatus
    history_persisted: bool


@dataclass(frozen=True)
class RecoveryReport:
    """Result of reconciling an interrupted write-ahead Undo journal."""

    recovered_operations: tuple[str, ...] = ()
    reconciled_moves: int = 0
    unresolved_operations: tuple[str, ...] = ()


class UnresolvedUndoJournalError(StorageError):
    """
    Raised when an unresolved, corrupt, or malformed Undo journal prevents
    safely exposing history or starting a new persistent Undo operation.
    """

    def __init__(self, message: str, *, report: RecoveryReport) -> None:
        super().__init__(message)
        self.report = report
        self.unresolved_operations = report.unresolved_operations


def _move_pair_key(record: Mapping[str, object]) -> tuple[str, str] | None:
    paths = safe_fs._record_paths(record)
    if paths is None:
        return None
    src, dst = paths
    return (os.path.normcase(str(src)), os.path.normcase(str(dst)))


def _build_moved_file_records(
    moved_files: Iterable[Mapping[str, object]],
    restored_files: Iterable[Mapping[str, object]] = (),
) -> tuple[MovedFileRecord, ...]:
    """Build ``MovedFileRecord`` tuple excluding any moves restored by rollback."""
    restored_keys = {key for item in restored_files if (key := _move_pair_key(item)) is not None}
    records: list[MovedFileRecord] = []
    for item in moved_files:
        key = _move_pair_key(item)
        if key is None or key in restored_keys:
            continue
        paths = safe_fs._record_paths(item)
        if paths is None:
            continue
        src, dst = paths
        category = str(item.get("category") or "Others")
        raw_identity = item.get("destination_identity")
        dest_identity = raw_identity if isinstance(raw_identity, SourceIdentity) else None
        records.append(
            MovedFileRecord(
                source=str(src),
                destination=str(dst),
                category=category,
                destination_identity=dest_identity,
            )
        )
    return tuple(records)


def _diagnose_restore_failure(
    root: Path,
    source: Path,
    destination: Path,
    move: MovedFileRecord,
) -> str:
    """Return a clear, safe reason explaining why a persistent Undo move was refused."""
    if move.destination_identity is None:
        return "Missing destination identity metadata."
    if not safe_fs._is_within_root(source, root) or not safe_fs._is_within_root(destination, root):
        return "Source or destination path is outside the recorded root folder."
    try:
        safe_fs._validate_directory_chain(
            destination.parent,
            stop_at=root,
            allow_missing=False,
            include_stop=False,
        )
    except OSError as error:
        return f"Destination directory boundary is unsafe or missing: {error}"
    if safe_fs._is_link_or_junction(destination):
        return "Destination is a symbolic link or junction."
    try:
        dst_stat = os.lstat(destination)
    except FileNotFoundError:
        return "Destination file is missing."
    except OSError as error:
        return f"Could not inspect destination file: {error}"
    if not stat.S_ISREG(dst_stat.st_mode):
        return "Destination is not a regular file."
    if not safe_fs._matches_expected_identity(dst_stat, move.destination_identity.as_tuple()):
        return "Destination file identity changed (replaced or modified)."
    try:
        safe_fs._validate_directory_chain(
            source.parent,
            stop_at=root,
            allow_missing=True,
            include_stop=False,
        )
    except OSError as error:
        return f"Source directory boundary is unsafe: {error}"
    try:
        if safe_fs._entry_exists_strict(source):
            return "Original source path already exists; refusing to overwrite."
    except OSError as error:
        return f"Could not inspect original source path: {error}"
    return "Safe restore failed due to filesystem error or concurrent change."


def _matches_regular_identity(path: Path, expected: SourceIdentity) -> bool:
    """Return True only when ``path`` is a regular non-link matching ``expected``."""
    try:
        if safe_fs._is_link_or_junction(path):
            return False
        file_stat = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISREG(file_stat.st_mode) and safe_fs._matches_expected_identity(
        file_stat, expected.as_tuple()
    )


class HistoryService:
    """
    Persists bounded operation history and executes identity-validated Undo
    with root-directory pinning and a write-ahead recovery journal.
    """

    def __init__(
        self,
        *,
        store: AtomicJsonStore | None = None,
        journal_store: AtomicJsonStore | None = None,
        base_dir: PathLike | None = None,
        max_records: int = DEFAULT_MAX_HISTORY_RECORDS,
        logger: logging.Logger | None = None,
    ) -> None:
        if isinstance(max_records, bool) or not isinstance(max_records, int) or max_records < 1:
            raise ValueError("max_records must be a positive integer.")
        if store is not None:
            self._store = store
        else:
            paths = get_app_data_paths(base_dir)
            self._store = AtomicJsonStore(
                paths.history_file,
                schema_version=HISTORY_SCHEMA_VERSION,
            )
        if journal_store is not None:
            self._journal_store = journal_store
        else:
            journal_path = self._store.path.parent / f"{self._store.path.stem}.undo_journal.json"
            self._journal_store = AtomicJsonStore(
                journal_path,
                schema_version=UNDO_JOURNAL_SCHEMA_VERSION,
            )
        self._max_records = max_records
        self._logger = logger
        self.last_load_warning: str | None = None
        self.last_backup_path: Path | None = None

    @property
    def path(self) -> Path:
        return self._store.path

    @property
    def journal_path(self) -> Path:
        return self._journal_store.path

    def _clear_journal(self) -> bool:
        """Remove the journal file if it exists as a regular non-link file."""
        jp = self._journal_store.path
        try:
            if not safe_fs._entry_exists_strict(jp):
                return True
            if safe_fs._is_link_or_junction(jp):
                return False
            os.unlink(jp)
            return True
        except OSError:
            safe_log(
                self._logger,
                logging.WARNING,
                "undo_journal_clear_failed",
                exc_info=True,
            )
            return False

    def _save_journal(self, entry: UndoJournalEntry) -> None:
        self._journal_store.save(entry.to_dict())

    def recover_pending_undo(self) -> RecoveryReport:
        """
        Reconcile any unfinished write-ahead Undo journal against real disk state.

        Never assumes a move succeeded merely because an intent exists:
            - A move is marked ``undone=True`` ONLY when ``destination`` no
              longer matches the recorded identity AND ``source`` exists as a
              regular non-link file matching ``move.destination_identity``.
            - If ``destination`` still matches ``move.destination_identity``,
              the move is left ``undone=False``.
            - Otherwise the move is marked unresolved and left ``undone=False``.
        """
        try:
            raw_journal = self._journal_store.load()
        except CorruptDataError:
            safe_log(
                self._logger,
                logging.WARNING,
                "undo_journal_corrupt_quarantined",
                exc_info=True,
            )
            return RecoveryReport(unresolved_operations=("corrupt_journal",))
        except StorageError:
            safe_log(
                self._logger,
                logging.ERROR,
                "undo_journal_load_failed",
                exc_info=True,
            )
            raise

        if raw_journal is None:
            return RecoveryReport()

        try:
            entry = UndoJournalEntry.from_dict(raw_journal)
        except (TypeError, ValueError):
            self._journal_store.quarantine_corrupt()
            safe_log(
                self._logger,
                logging.WARNING,
                "undo_journal_malformed_quarantined",
                exc_info=True,
            )
            return RecoveryReport(unresolved_operations=("malformed_journal",))

        if entry.mode == "quarantine":
            return self._recover_pending_quarantine(entry)

        operations = list(self._load_operations_raw())
        target_index = next(
            (i for i, op in enumerate(operations) if op.operation_id == entry.operation_id),
            None,
        )
        if target_index is None:
            self._clear_journal()
            return RecoveryReport(unresolved_operations=(entry.operation_id,))

        record = operations[target_index]
        root = Path(entry.root_folder)
        candidate_indices = set(entry.attempted_indices) | set(entry.restored_indices)
        if entry.current_move_index is not None:
            candidate_indices.add(entry.current_move_index)

        updated_moves = list(record.moves)
        reconciled_count = 0
        unresolved = False

        try:
            with safe_fs._pin_directory(root, entry.root_identity.as_tuple()):
                for idx in sorted(candidate_indices):
                    if idx < 0 or idx >= len(updated_moves):
                        unresolved = True
                        continue
                    move = updated_moves[idx]
                    if move.undone:
                        continue
                    if move.destination_identity is None:
                        unresolved = True
                        continue

                    source = Path(move.source)
                    destination = Path(move.destination)
                    if not safe_fs._is_within_root(source, root) or not safe_fs._is_within_root(
                        destination, root
                    ):
                        unresolved = True
                        continue

                    src_matches = _matches_regular_identity(source, move.destination_identity)
                    dst_matches = _matches_regular_identity(destination, move.destination_identity)

                    if src_matches and not dst_matches:
                        updated_moves[idx] = replace(move, undone=True, undo_reason=None)
                        reconciled_count += 1
                    elif dst_matches and not src_matches:
                        updated_moves[idx] = replace(
                            move,
                            undone=False,
                            undo_reason="Recovered after interrupted Undo: still at destination.",
                        )
                    else:
                        unresolved = True
                        updated_moves[idx] = replace(
                            move,
                            undone=False,
                            undo_reason=(
                                "Unresolved after interrupted Undo; "
                                "filesystem identity does not match."
                            ),
                        )
        except OSError:
            safe_log(
                self._logger,
                logging.WARNING,
                "undo_journal_recovery_root_pin_failed",
                op_id=entry.operation_id,
                exc_info=True,
            )
            return RecoveryReport(unresolved_operations=(entry.operation_id,))

        all_undone = all(move.undone for move in updated_moves)
        any_undone = any(move.undone for move in updated_moves)
        if all_undone:
            new_status = UndoStatus.UNDONE
        elif any_undone:
            new_status = UndoStatus.PARTIALLY_UNDONE
        else:
            new_status = record.undo_status

        operations[target_index] = replace(
            record,
            moves=tuple(updated_moves),
            undo_status=new_status,
            undo_timestamp=_utc_now_iso() if any_undone else record.undo_timestamp,
        )
        # Save reconciled history BEFORE clearing the journal.
        self._save_operations(operations)
        if not unresolved:
            self._clear_journal()

        safe_log(
            self._logger,
            logging.INFO,
            "undo_journal_recovered",
            op_id=entry.operation_id,
            reconciled=reconciled_count,
            unresolved=unresolved,
        )
        return RecoveryReport(
            recovered_operations=(entry.operation_id,),
            reconciled_moves=reconciled_count,
            unresolved_operations=(entry.operation_id,) if unresolved else (),
        )

    def _recover_pending_quarantine(self, entry: UndoJournalEntry) -> RecoveryReport:
        """
        Idempotently reconcile an interrupted forward duplicate-quarantine journal.

        Never moves, overwrites, or deletes any file during recovery:
            - A planned move is recorded as completed (eligible for Undo) ONLY
              when ``destination`` matches its expected identity and ``source``
              does NOT match.
            - If ``source`` still matches and ``destination`` does NOT match,
              the move did not occur and is omitted safely.
            - Any ambiguous state (both exist, neither matches, unsafe path,
              missing identity, or root mismatch) marks recovery unresolved and
              retains the journal untouched.
        """
        root = Path(entry.root_folder)
        confirmed_moves: list[MovedFileRecord] = []
        unresolved = False

        try:
            with safe_fs._pin_directory(root, entry.root_identity.as_tuple()):
                for planned in entry.planned_moves:
                    expected_id = planned.destination_identity or planned.source_identity
                    if expected_id is None:
                        unresolved = True
                        continue
                    src = Path(planned.source)
                    dst = Path(planned.destination)
                    if not safe_fs._is_within_root(src, root) or not safe_fs._is_within_root(
                        dst, root
                    ):
                        unresolved = True
                        continue
                    src_matches = _matches_regular_identity(src, expected_id)
                    dst_matches = _matches_regular_identity(dst, expected_id)
                    if dst_matches and not src_matches:
                        confirmed_moves.append(
                            replace(
                                planned,
                                destination_identity=expected_id,
                                undone=False,
                                undo_reason=None,
                            )
                        )
                    elif src_matches and not dst_matches:
                        # Move never completed (or was rolled back safely).
                        continue
                    else:
                        unresolved = True
        except OSError:
            safe_log(
                self._logger,
                logging.WARNING,
                "quarantine_journal_recovery_root_pin_failed",
                op_id=entry.operation_id,
                exc_info=True,
            )
            return RecoveryReport(unresolved_operations=(entry.operation_id,))

        operations = list(self._load_operations_raw())
        existing_idx = next(
            (i for i, op in enumerate(operations) if op.operation_id == entry.operation_id),
            None,
        )
        if confirmed_moves or unresolved:
            rec_status = (
                HistoryOperationStatus.PARTIAL
                if (unresolved or len(confirmed_moves) != len(entry.planned_moves))
                else HistoryOperationStatus.COMPLETED
            )
            undo_st = (
                UndoStatus.NOT_UNDONE
                if (safe_fs.is_persistent_undo_supported() and confirmed_moves)
                else UndoStatus.NOT_UNDOABLE
            )
            recovered_record = OperationRecord(
                operation_id=entry.operation_id,
                timestamp=entry.started_at,
                root_folder=entry.root_folder,
                root_identity=entry.root_identity,
                status=rec_status,
                moves=tuple(confirmed_moves),
                failed_message=(
                    "Recovered after interrupted quarantine; inspect unresolved state."
                    if unresolved
                    else "Recovered after interrupted quarantine."
                ),
                undo_status=undo_st,
                operation_type="duplicate_quarantine",
                quarantine_root=entry.quarantine_root,
            )
            if existing_idx is None:
                operations.append(recovered_record)
            else:
                operations[existing_idx] = recovered_record
            self._save_operations(operations)

        if not unresolved:
            self._clear_journal()

        safe_log(
            self._logger,
            logging.INFO,
            "quarantine_journal_recovered",
            op_id=entry.operation_id,
            confirmed=len(confirmed_moves),
            unresolved=unresolved,
        )
        return RecoveryReport(
            recovered_operations=(entry.operation_id,),
            reconciled_moves=len(confirmed_moves),
            unresolved_operations=(entry.operation_id,) if unresolved else (),
        )

    def _ensure_recovery_ready(self) -> RecoveryReport | None:
        """
        Reconcile any pending Undo journal before reading history or starting Undo.

        Raises ``UnresolvedUndoJournalError`` if an unfinished, unresolved, or
        corrupt journal remains so callers never overwrite the journal or
        expose stale Undo availability. Propagates ``StorageError`` and
        ``UnsupportedSchemaVersionError`` from recovery explicitly.
        """
        try:
            journal_exists = safe_fs._entry_exists_strict(self._journal_store.path)
        except OSError as error:
            raise StorageError(
                f"Could not inspect Undo journal {self._journal_store.path}: {error}"
            ) from error
        if not journal_exists:
            return None

        report = self.recover_pending_undo()
        if report.unresolved_operations:
            unresolved = ", ".join(report.unresolved_operations)
            raise UnresolvedUndoJournalError(
                f"Cannot proceed while unresolved Undo journal exists: {unresolved}.",
                report=report,
            )
        return report

    def _load_operations_raw(self) -> tuple[OperationRecord, ...]:
        """Load validated operation history without triggering journal recovery."""
        self.last_load_warning = None
        self.last_backup_path = None
        try:
            raw = self._store.load()
        except UnsupportedSchemaVersionError:
            safe_log(
                self._logger,
                logging.ERROR,
                "history_unsupported_schema",
                exc_info=True,
            )
            raise
        except CorruptDataError as error:
            self.last_load_warning = f"Recovered empty history after corruption: {error}"
            self.last_backup_path = error.backup_path
            safe_log(
                self._logger,
                logging.WARNING,
                "history_corrupt_recovered",
                backup_created=error.backup_path is not None,
            )
            return ()
        except StorageError:
            safe_log(
                self._logger,
                logging.ERROR,
                "history_load_failed",
                exc_info=True,
            )
            raise

        if raw is None:
            return ()

        raw_ops = raw.get("operations")
        if not isinstance(raw_ops, list):
            backup = self._store.quarantine_corrupt()
            self.last_load_warning = "History operations field is malformed; recovered empty list."
            self.last_backup_path = backup
            safe_log(
                self._logger,
                logging.WARNING,
                "history_malformed_envelope_recovered",
                backup_created=backup is not None,
            )
            return ()

        records: list[OperationRecord] = []
        seen_ids: set[str] = set()
        dropped_count = 0
        for item in raw_ops:
            try:
                record = OperationRecord.from_dict(item)
            except (TypeError, ValueError):
                dropped_count += 1
                continue
            if record.operation_id in seen_ids:
                dropped_count += 1
                continue
            seen_ids.add(record.operation_id)
            records.append(record)

        if dropped_count:
            backup = self._store.quarantine_corrupt()
            self.last_load_warning = (
                f"Skipped {dropped_count} malformed/duplicate history record(s)."
            )
            self.last_backup_path = backup
            safe_log(
                self._logger,
                logging.WARNING,
                "history_records_dropped",
                dropped=dropped_count,
                backup_created=backup is not None,
            )

        if len(records) > self._max_records:
            records = records[-self._max_records :]

        return tuple(records)

    def load_operations(self) -> tuple[OperationRecord, ...]:
        """
        Load validated operation history from disk in chronological order.

        Requires recovery readiness: reconciles any pending Undo journal first
        and raises ``UnresolvedUndoJournalError`` if unresolved state remains.
        """
        self._ensure_recovery_ready()
        return self._load_operations_raw()

    def _save_operations(self, records: list[OperationRecord]) -> None:
        bounded = records[-self._max_records :]
        payload = {"operations": [record.to_dict() for record in bounded]}
        try:
            self._store.save(payload)
        except StorageError:
            safe_log(
                self._logger,
                logging.ERROR,
                "history_save_failed",
                exc_info=True,
            )
            raise

    def record_operation(self, record: OperationRecord) -> OperationRecord:
        """
        Persist ``record`` atomically, deduplicating by ``operation_id``.

        If a record with the same ``operation_id`` already exists, returns the
        existing record without duplicating it or mutating the store.
        """
        if not isinstance(record, OperationRecord):
            raise TypeError("record must be an OperationRecord instance.")

        existing = list(self._load_operations_raw())
        for item in existing:
            if item.operation_id == record.operation_id:
                return item

        existing.append(record)
        self._save_operations(existing)
        return record

    def record_from_execution(
        self,
        *,
        root: PathLike,
        status: HistoryOperationStatus,
        moved_files: Iterable[Mapping[str, object]],
        restored_files: Iterable[Mapping[str, object]] = (),
        skipped_files: Iterable[str] = (),
        failed_message: str | None = None,
        operation_id: str | None = None,
        root_identity: FolderIdentity | None | object = _UNSET,
    ) -> OperationRecord:
        """
        Create and persist an ``OperationRecord`` from an execution outcome.

        Explicitly rejects ``DryRunResult`` so simulated operations are never
        recorded as completed filesystem changes. Callers executing plans should
        pass the pre-execution ``root_identity`` explicitly so a post-execution
        root replacement can never be recorded as the original root.
        """
        if isinstance(moved_files, DryRunResult):
            raise TypeError("DryRunResult must never be recorded as an executed operation.")

        root_path = Path(root)
        if root_identity is _UNSET:
            resolved_root_identity = _capture_folder_identity(root_path)
        else:
            if root_identity is not None and not isinstance(root_identity, FolderIdentity):
                raise TypeError("root_identity must be a FolderIdentity instance or None.")
            resolved_root_identity = root_identity

        moves = _build_moved_file_records(moved_files, restored_files=restored_files)
        rolled_back_count = sum(1 for _ in restored_files)

        all_have_identity = all(move.destination_identity is not None for move in moves)
        if (
            not safe_fs.is_persistent_undo_supported()
            or not moves
            or resolved_root_identity is None
            or not all_have_identity
        ):
            undo_status = UndoStatus.NOT_UNDOABLE
        else:
            undo_status = UndoStatus.NOT_UNDONE

        record = OperationRecord(
            operation_id=operation_id or str(uuid.uuid4()),
            timestamp=_utc_now_iso(),
            root_folder=str(root_path),
            root_identity=resolved_root_identity,
            status=status,
            moves=moves,
            skipped_files=tuple(skipped_files),
            rolled_back_count=rolled_back_count,
            failed_message=failed_message,
            undo_status=undo_status,
        )
        return self.record_operation(record)

    def get_operation(self, operation_id: str) -> OperationRecord | None:
        """Return the operation matching ``operation_id``, or ``None``."""
        for record in self.load_operations():
            if record.operation_id == operation_id:
                return record
        return None

    def get_latest_undoable(self) -> OperationRecord | None:
        """
        Return the most recent operation eligible for persistent Undo.

        Requires recovery readiness. Returns ``None`` on platforms where
        persistent Undo is disabled (``not safe_fs.is_persistent_undo_supported()``).
        """
        operations = self.load_operations()
        if not safe_fs.is_persistent_undo_supported():
            return None
        for record in reversed(operations):
            if record.can_undo:
                return record
        return None

    def undo_operation(self, operation_id: str) -> UndoResult:
        """
        Safely undo a previously persisted operation using a pinned root handle,
        verified file identities, no-clobber semantics, and a write-ahead journal.

        Fail-closed guards:
            - Refuses immediately on platforms without safe root-pathname pinning
              (currently POSIX) before touching any file or journal.
            - Reconciles any existing pending journal and raises
              ``UnresolvedUndoJournalError`` if unresolved/corrupt state remains,
              never overwriting the existing journal.
        """
        if not safe_fs.is_persistent_undo_supported():
            safe_log(
                self._logger,
                logging.WARNING,
                "persistent_undo_refused",
                op_id=operation_id,
                reason="platform_unsupported",
            )
            return UndoResult(
                operation_id=operation_id,
                restored_files=(),
                failed_files=(),
                undo_status=UndoStatus.NOT_UNDOABLE,
                history_persisted=False,
            )

        # Reconcile any prior unfinished journal and refuse to proceed if unresolved.
        self._ensure_recovery_ready()

        operations = list(self._load_operations_raw())
        target_index: int | None = None
        for idx, item in enumerate(operations):
            if item.operation_id == operation_id:
                target_index = idx
                break

        if target_index is None:
            raise KeyError(f"Operation ID not found in history: {operation_id}")

        record = operations[target_index]
        pending_indices = [idx for idx, move in enumerate(record.moves) if not move.undone]

        if not record.can_undo or record.root_identity is None:
            reason = "Operation is not eligible for Undo (already undone or missing identity)."
            failed = tuple((record.moves[idx], reason) for idx in pending_indices)
            safe_log(
                self._logger,
                logging.WARNING,
                "persistent_undo_refused",
                op_id=operation_id,
                reason="not_undoable",
            )
            return UndoResult(
                operation_id=operation_id,
                restored_files=(),
                failed_files=failed,
                undo_status=record.undo_status,
                history_persisted=False,
            )

        root = Path(record.root_folder)
        updated_moves = list(record.moves)
        restored: list[MovedFileRecord] = []
        failed_list: list[tuple[MovedFileRecord, str]] = []
        attempted_indices: list[int] = []
        restored_indices: list[int] = []
        failed_indices: list[int] = []

        try:
            root_pin = safe_fs._pin_directory(root, record.root_identity.as_tuple())
            with root_pin:
                # 1. Persist WAL begin record before any filesystem change.
                journal_entry = UndoJournalEntry(
                    operation_id=operation_id,
                    started_at=_utc_now_iso(),
                    root_folder=record.root_folder,
                    root_identity=record.root_identity,
                )
                self._save_journal(journal_entry)

                for idx in reversed(pending_indices):
                    move = record.moves[idx]
                    source = Path(move.source)
                    destination = Path(move.destination)

                    if move.destination_identity is None:
                        reason = "Missing destination identity metadata."
                        failed_list.append((move, reason))
                        failed_indices.append(idx)
                        updated_moves[idx] = replace(move, undo_reason=reason)
                        continue

                    if not safe_fs._is_within_root(source, root) or not safe_fs._is_within_root(
                        destination, root
                    ):
                        reason = "Source or destination path is outside the recorded root folder."
                        failed_list.append((move, reason))
                        failed_indices.append(idx)
                        updated_moves[idx] = replace(move, undo_reason=reason)
                        continue

                    # 2. Persist intent before attempting this individual restore.
                    attempted_indices.append(idx)
                    journal_entry = replace(
                        journal_entry,
                        current_move_index=idx,
                        attempted_indices=tuple(attempted_indices),
                        restored_indices=tuple(restored_indices),
                        failed_indices=tuple(failed_indices),
                    )
                    self._save_journal(journal_entry)

                    # 3. Restore using verified identity and no-clobber semantics.
                    ok = safe_fs._restore_single_move(
                        source,
                        destination,
                        root=root,
                        expected_identity=move.destination_identity.as_tuple(),
                    )
                    if ok:
                        restored_move = replace(move, undone=True, undo_reason=None)
                        updated_moves[idx] = restored_move
                        restored.append(restored_move)
                        restored_indices.append(idx)
                    else:
                        reason = _diagnose_restore_failure(root, source, destination, move)
                        failed_list.append((move, reason))
                        failed_indices.append(idx)
                        updated_moves[idx] = replace(move, undo_reason=reason)

                    # 4. Persist completed step state into journal.
                    journal_entry = replace(
                        journal_entry,
                        current_move_index=None,
                        attempted_indices=tuple(attempted_indices),
                        restored_indices=tuple(restored_indices),
                        failed_indices=tuple(failed_indices),
                    )
                    try:
                        self._save_journal(journal_entry)
                    except StorageError as err:
                        unrestored = tuple(m for m in updated_moves if not m.undone)
                        partial_status = (
                            UndoStatus.UNDONE if not unrestored else UndoStatus.PARTIALLY_UNDONE
                        )
                        raise UndoPersistenceError(
                            "Undo moved file(s) on disk, but updating the Undo journal failed.",
                            operation_id=operation_id,
                            restored_files=tuple(restored),
                            unrestored_files=unrestored,
                            undo_status=partial_status,
                            persistence_error=err,
                            journal_retained=True,
                            manual_recovery_required=False,
                        ) from err

        except OSError as error:
            if isinstance(error, UndoPersistenceError):
                raise
            # Root pin failed before mutating files (or pre-move journal write failed).
            if not restored and not attempted_indices:
                with contextlib.suppress(OSError):
                    self._clear_journal()
                reason = f"Recorded root folder is missing, inaccessible, or was replaced: {error}"
                failed = tuple((record.moves[idx], reason) for idx in pending_indices)
                safe_log(
                    self._logger,
                    logging.WARNING,
                    "persistent_undo_refused",
                    op_id=operation_id,
                    reason="root_identity_mismatch",
                )
                return UndoResult(
                    operation_id=operation_id,
                    restored_files=(),
                    failed_files=failed,
                    undo_status=record.undo_status,
                    history_persisted=False,
                )
            raise

        if not restored:
            self._clear_journal()
            safe_log(
                self._logger,
                logging.WARNING,
                "persistent_undo_failed",
                op_id=operation_id,
                restored=0,
                failed=len(failed_list),
            )
            return UndoResult(
                operation_id=operation_id,
                restored_files=(),
                failed_files=tuple(failed_list),
                undo_status=record.undo_status,
                history_persisted=False,
            )

        all_undone = all(move.undone for move in updated_moves)
        new_status = UndoStatus.UNDONE if all_undone else UndoStatus.PARTIALLY_UNDONE
        operations[target_index] = replace(
            record,
            moves=tuple(updated_moves),
            undo_status=new_status,
            undo_timestamp=_utc_now_iso(),
        )
        # 5. Commit updated history. If this fails, RETAIN journal for recovery!
        try:
            self._save_operations(operations)
        except StorageError as err:
            unrestored = tuple(m for m in updated_moves if not m.undone)
            journal_exists = safe_fs._entry_exists_strict(self._journal_store.path)
            raise UndoPersistenceError(
                "Undo restored file(s) on disk, but persisting operation history failed.",
                operation_id=operation_id,
                restored_files=tuple(restored),
                unrestored_files=unrestored,
                undo_status=new_status,
                persistence_error=err,
                journal_retained=journal_exists,
                manual_recovery_required=not journal_exists,
            ) from err

        # 6. Clear journal safely now that history.json reflects actual disk state.
        self._clear_journal()

        safe_log(
            self._logger,
            logging.INFO,
            "persistent_undo_completed",
            op_id=operation_id,
            restored=len(restored),
            failed=len(failed_list),
            status=new_status.value,
            root=redact_path(root),
        )
        return UndoResult(
            operation_id=operation_id,
            restored_files=tuple(restored),
            failed_files=tuple(failed_list),
            undo_status=new_status,
            history_persisted=True,
        )


__all__ = [
    "DEFAULT_MAX_HISTORY_RECORDS",
    "HISTORY_SCHEMA_VERSION",
    "UNDO_JOURNAL_SCHEMA_VERSION",
    "FolderIdentity",
    "HistoryOperationStatus",
    "HistoryService",
    "MovedFileRecord",
    "OperationRecord",
    "RecoveryReport",
    "UndoJournalEntry",
    "UndoPersistenceError",
    "UndoResult",
    "UndoStatus",
    "UnresolvedUndoJournalError",
]
