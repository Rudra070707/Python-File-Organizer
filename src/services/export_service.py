"""Offline CSV and JSON export service for Organization Preview and Operation History.

This module intentionally contains no Tkinter or GUI imports and performs only
read-only snapshot serialization plus atomic file writing.

CSV formula-injection mitigation:
    Untrusted textual fields starting with ``=``, ``+``, ``-``, or ``@``
    (ignoring leading ASCII whitespace) are prefixed with a single apostrophe
    (``'``) so common spreadsheet applications treat them as literal text.
    Ordinary filenames (such as ``invoice-2026.pdf`` or ``report.txt``) and
    numeric fields (``size_bytes``, ``rule_priority``, ``moved_count``,
    ``skipped_count``, ``rolled_back_count``) are not modified.

    Sanitized preview text fields:
        ``filename``, ``extension``, ``source_path``, ``destination_path``,
        ``category``, ``rule_name``, ``rule_type``, ``status``, ``outcome``,
        ``explanation``.
    Sanitized history text fields:
        ``operation_id``, ``root_folder``, ``status``, ``undo_status``,
        ``error_message``.
    Note: spreadsheet applications differ in how they interpret prefixed
    apostrophes; this mitigation is defense-in-depth and does not claim
    universal safety across every spreadsheet viewer.
"""

from __future__ import annotations

import contextlib
import csv
import io
import json
import logging
import os
import secrets
import stat
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

if __package__ and "." in __package__:
    from ..brand import EXPORT_FORMAT
    from ..core import safe_fs
    from ..core.analytics import AnalyticsResult
    from ..core.duplicates import DuplicateScanResult
    from ..core.models import PlanEntry
    from ..core.rules import get_extension_with_compound
    from ..infrastructure.storage import PathLike, StorageError, _validate_storage_file_path
    from .history_service import OperationRecord
else:
    from brand import EXPORT_FORMAT
    from core import safe_fs
    from core.analytics import AnalyticsResult
    from core.duplicates import DuplicateScanResult
    from core.models import PlanEntry
    from core.rules import get_extension_with_compound
    from infrastructure.storage import PathLike, StorageError, _validate_storage_file_path
    from services.history_service import OperationRecord

EXPORT_SCHEMA_VERSION = 1
_FORMULA_PREFIXES = ("=", "+", "-", "@")
_MAX_BACKUP_NAME_ATTEMPTS = 8
_LOGGER = logging.getLogger(__name__)

DestinationIdentity = tuple[int, int, int, int]


class ExportDestinationChangedError(StorageError):
    """Raised when an authorized overwrite target changed or disappeared before commit."""


class ExportOverwriteError(StorageError):
    """Raised when an authorized overwrite fails validation, commit, or rollback."""

    def __init__(
        self,
        message: str,
        *,
        backup_path: Path | None = None,
        original_restored: bool = False,
    ) -> None:
        super().__init__(message)
        self.backup_path = backup_path
        self.original_restored = original_restored


PREVIEW_CSV_HEADERS: tuple[str, ...] = (
    "filename",
    "extension",
    "source_path",
    "destination_path",
    "category",
    "size_bytes",
    "rule_name",
    "rule_type",
    "rule_priority",
    "status",
    "outcome",
    "explanation",
)

HISTORY_CSV_HEADERS: tuple[str, ...] = (
    "operation_id",
    "timestamp",
    "root_folder",
    "status",
    "moved_count",
    "skipped_count",
    "rolled_back_count",
    "undo_status",
    "undo_timestamp",
    "can_undo",
    "error_message",
)


@dataclass(frozen=True)
class PreviewExportRecord:
    """Immutable plain-data snapshot of one preview ``PlanEntry``."""

    filename: str
    extension: str
    source_path: str
    destination_path: str | None
    category: str
    size_bytes: int | None
    rule_name: str | None
    rule_type: str | None
    rule_priority: int | None
    status: str
    outcome: str | None
    explanation: str

    def to_dict(self) -> dict[str, object]:
        return {
            "filename": self.filename,
            "extension": self.extension,
            "source_path": self.source_path,
            "destination_path": self.destination_path,
            "category": self.category,
            "size_bytes": self.size_bytes,
            "rule_name": self.rule_name,
            "rule_type": self.rule_type,
            "rule_priority": self.rule_priority,
            "status": self.status,
            "outcome": self.outcome,
            "explanation": self.explanation,
        }


@dataclass(frozen=True)
class HistoryExportRecord:
    """Immutable plain-data snapshot of one persisted ``OperationRecord``."""

    operation_id: str
    timestamp: str
    root_folder: str
    status: str
    moved_count: int
    skipped_count: int
    rolled_back_count: int
    undo_status: str
    undo_timestamp: str | None
    can_undo: bool
    error_message: str | None

    def to_dict(self) -> dict[str, object]:
        return {
            "operation_id": self.operation_id,
            "timestamp": self.timestamp,
            "root_folder": self.root_folder,
            "status": self.status,
            "moved_count": self.moved_count,
            "skipped_count": self.skipped_count,
            "rolled_back_count": self.rolled_back_count,
            "undo_status": self.undo_status,
            "undo_timestamp": self.undo_timestamp,
            "can_undo": self.can_undo,
            "error_message": self.error_message,
        }


@dataclass(frozen=True)
class ExportResult:
    """Summary returned after writing an export file atomically."""

    path: Path
    record_count: int
    format_name: str


def sanitize_csv_cell(value: str | None) -> str:
    """Prefix spreadsheet formula trigger characters in untrusted text cells."""
    if value is None:
        return ""
    stripped = value.lstrip(" \t\r\n")
    if stripped.startswith(_FORMULA_PREFIXES):
        return f"'{value}"
    return value


def _utc_timestamp_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def build_preview_export_snapshot(
    entries: Iterable[PlanEntry],
) -> tuple[PreviewExportRecord, ...]:
    """Create an immutable JSON/CSV-safe snapshot of visible preview entries."""
    snapshot: list[PreviewExportRecord] = []
    for entry in entries:
        explanation = entry.reason or entry.match_reason or ""
        if entry.reason and entry.match_reason and entry.match_reason not in entry.reason:
            explanation = f"{entry.match_reason} {entry.reason}"
        snapshot.append(
            PreviewExportRecord(
                filename=entry.source.name,
                extension=get_extension_with_compound(entry.source.name),
                source_path=str(entry.source),
                destination_path=(
                    str(entry.destination) if entry.destination is not None else None
                ),
                category=entry.category,
                size_bytes=entry.size_bytes,
                rule_name=entry.matched_rule_name,
                rule_type=entry.matched_rule_type,
                rule_priority=entry.matched_rule_priority,
                status=entry.status.value,
                outcome=entry.match_outcome,
                explanation=explanation,
            )
        )
    return tuple(snapshot)


def build_history_export_snapshot(
    records: Iterable[OperationRecord],
    *,
    platform_undo_supported: bool,
) -> tuple[HistoryExportRecord, ...]:
    """Create an immutable JSON/CSV-safe snapshot of visible history records."""
    snapshot: list[HistoryExportRecord] = []
    for rec in records:
        snapshot.append(
            HistoryExportRecord(
                operation_id=rec.operation_id,
                timestamp=rec.timestamp,
                root_folder=rec.root_folder,
                status=rec.status.value,
                moved_count=len(rec.moves),
                skipped_count=len(rec.skipped_files),
                rolled_back_count=rec.rolled_back_count,
                undo_status=rec.undo_status.value,
                undo_timestamp=rec.undo_timestamp,
                can_undo=bool(platform_undo_supported and rec.can_undo),
                error_message=rec.failed_message,
            )
        )
    return tuple(snapshot)


def render_preview_csv(snapshot: tuple[PreviewExportRecord, ...]) -> str:
    """Serialize a preview snapshot as spreadsheet-safe CSV text."""
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow(PREVIEW_CSV_HEADERS)
    for rec in snapshot:
        writer.writerow(
            (
                sanitize_csv_cell(rec.filename),
                sanitize_csv_cell(rec.extension),
                sanitize_csv_cell(rec.source_path),
                sanitize_csv_cell(rec.destination_path),
                sanitize_csv_cell(rec.category),
                "" if rec.size_bytes is None else str(rec.size_bytes),
                sanitize_csv_cell(rec.rule_name),
                sanitize_csv_cell(rec.rule_type),
                "" if rec.rule_priority is None else str(rec.rule_priority),
                sanitize_csv_cell(rec.status),
                sanitize_csv_cell(rec.outcome),
                sanitize_csv_cell(rec.explanation),
            )
        )
    return buf.getvalue()


def render_history_csv(snapshot: tuple[HistoryExportRecord, ...]) -> str:
    """Serialize a history snapshot as spreadsheet-safe CSV text."""
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow(HISTORY_CSV_HEADERS)
    for rec in snapshot:
        writer.writerow(
            (
                sanitize_csv_cell(rec.operation_id),
                rec.timestamp,
                sanitize_csv_cell(rec.root_folder),
                sanitize_csv_cell(rec.status),
                str(rec.moved_count),
                str(rec.skipped_count),
                str(rec.rolled_back_count),
                sanitize_csv_cell(rec.undo_status),
                rec.undo_timestamp or "",
                "true" if rec.can_undo else "false",
                sanitize_csv_cell(rec.error_message),
            )
        )
    return buf.getvalue()


def build_json_export_envelope(
    export_type: str,
    records: Iterable[PreviewExportRecord | HistoryExportRecord],
    *,
    exported_at: str | None = None,
) -> dict[str, object]:
    """Build the versioned portable JSON export envelope."""
    items = [item.to_dict() for item in records]
    return {
        "format": EXPORT_FORMAT,
        "schema_version": EXPORT_SCHEMA_VERSION,
        "export_type": export_type,
        "exported_at": exported_at or _utc_timestamp_iso(),
        "record_count": len(items),
        "records": items,
    }


def render_json_export(
    export_type: str,
    records: Iterable[PreviewExportRecord | HistoryExportRecord],
    *,
    exported_at: str | None = None,
) -> str:
    """Serialize export records to human-readable UTF-8 JSON."""
    envelope = build_json_export_envelope(export_type, records, exported_at=exported_at)
    return json.dumps(envelope, indent=2, ensure_ascii=False) + "\n"


def _is_valid_destination_identity(identity: object) -> bool:
    """Return True when ``identity`` is a valid ``(dev, ino, size, mtime_ns)`` tuple."""
    return (
        isinstance(identity, tuple)
        and len(identity) == 4
        and all(isinstance(part, int) and not isinstance(part, bool) for part in identity)
        and identity[1] > 0
    )


def capture_export_target_identity(target_path: PathLike) -> DestinationIdentity:
    """
    Capture ``(st_dev, st_ino, st_size, st_mtime_ns)`` for an existing regular
    non-link export target from an opened no-follow handle.

    - Windows: opens via ``safe_fs._open_source_windows_no_follow()``
      (``CreateFileW(..., FILE_FLAG_OPEN_REPARSE_POINT)`` + handle-level
      reparse-tag verification) and reads ``os.fstat(fd)``.
    - POSIX: opens with ``O_RDONLY | O_NOFOLLOW`` and reads ``os.fstat(fd)``.

    Fails closed for symlinks, junctions, directories, missing targets,
    inaccessible paths, or zero/unavailable inodes.
    """
    safe_target = _validate_storage_file_path(target_path)
    parent = safe_target.parent
    if safe_fs._is_link_or_junction(parent):
        raise StorageError(f"Refusing to export into symlink or junction directory: {parent}")
    if safe_fs._is_link_or_junction(safe_target):
        raise StorageError(f"Refusing to overwrite symlink or junction: {safe_target}")

    fd = -1
    try:
        if os.name == "nt":
            fd = safe_fs._open_source_windows_no_follow(safe_target, for_rename=False)
        else:
            open_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
            fd = os.open(safe_target, open_flags)
        file_stat = os.fstat(fd)
        if not stat.S_ISREG(file_stat.st_mode):
            raise StorageError(f"Export destination is not a regular file: {safe_target}")
        identity = safe_fs._stat_to_identity_tuple(file_stat)
        if identity is None:
            raise StorageError(
                f"Could not capture reliable file identity for overwrite authorization: "
                f"{safe_target}"
            )
        return identity
    except FileNotFoundError as error:
        raise ExportDestinationChangedError(
            f"Export destination no longer exists: {safe_target}"
        ) from error
    except StorageError:
        raise
    except OSError as error:
        raise StorageError(f"Could not inspect export destination {safe_target}: {error}") from (
            error
        )
    finally:
        if fd != -1:
            with contextlib.suppress(OSError):
                os.close(fd)


def _validate_and_capture_parent(parent: Path) -> tuple[int, int]:
    """Validate that ``parent`` is a real non-link directory and return its identity."""
    if safe_fs._is_link_or_junction(parent):
        raise StorageError(f"Refusing to export into symlink or junction directory: {parent}")
    if not parent.exists() or not parent.is_dir():
        raise StorageError(f"Export destination directory does not exist: {parent}")
    parent_identity = safe_fs._capture_directory_identity(parent)
    if parent_identity is None:
        raise StorageError(f"Could not verify export destination directory identity: {parent}")
    return parent_identity


def _assert_parent_unchanged(parent: Path, expected_identity: tuple[int, int]) -> None:
    """Fail closed if ``parent`` changed identity or became a link/junction."""
    current = safe_fs._capture_directory_identity(parent)
    if current is None or current != expected_identity:
        raise StorageError(f"Export destination directory changed during export: {parent}")


def _move_authorized_target_to_backup(
    safe_target: Path,
    parent: Path,
    expected_identity: DestinationIdentity,
) -> tuple[Path, DestinationIdentity]:
    """
    Move the authorized destination file to a unique same-directory backup name
    using ``safe_fs._no_clobber_move(..., expected_identity=...)``.

    On Windows this renames the exact opened and identity-verified handle with
    ``ReplaceIfExists = False``. If a different file replaced the destination,
    ``_SourceIdentityChangedError`` is raised and the replacement file is left
    untouched.
    """
    for _ in range(_MAX_BACKUP_NAME_ATTEMPTS):
        backup_path = parent / f".{safe_target.name}.{secrets.token_hex(8)}.bak"
        try:
            moved_identity = safe_fs._no_clobber_move(
                safe_target,
                backup_path,
                expected_identity=expected_identity,
            )
            return (backup_path, moved_identity or expected_identity)
        except FileExistsError:
            continue
        except safe_fs._SourceIdentityChangedError as error:
            raise ExportDestinationChangedError(
                f"Export destination changed after overwrite authorization: {safe_target}"
            ) from error
        except FileNotFoundError as error:
            raise ExportDestinationChangedError(
                f"Authorized export destination disappeared before commit: {safe_target}"
            ) from error
        except OSError as error:
            raise StorageError(
                f"Could not prepare authorized overwrite for {safe_target}: {error}"
            ) from error
    raise ExportOverwriteError(
        f"Could not allocate a unique backup filename for overwrite in: {parent}"
    )


def atomic_write_export(
    target_path: PathLike,
    content: str,
    *,
    encoding: str,
    allow_overwrite: bool = False,
    expected_destination_identity: DestinationIdentity | None = None,
) -> Path:
    """
    Atomically write an export file inside ``target_path``'s pinned parent directory.

    Safety guarantees:
        - Refuses symlink/junction targets or parent directories and pins the
          immediate parent directory via ``safe_fs._pin_directory()`` across
          temporary-file creation and commit. On Windows, omitting
          ``FILE_SHARE_DELETE`` blocks renaming or deleting the pinned parent
          directory while held (ancestors above the immediate parent are not
          pinned). On POSIX, ``O_DIRECTORY | O_NOFOLLOW`` keeps the directory
          inode referenced but does not block pathname rename; parent identity
          is re-checked before commit to detect swaps.
        - When ``allow_overwrite=False`` (destination initially absent): writes
          to a same-directory temporary file, flushes/fsyncs, captures the
          temp file's verified identity from ``os.fstat()``, and commits via
          ``safe_fs._no_clobber_move()``. Competing files created before commit
          fail with ``FileExistsError`` and are never overwritten.
        - When ``allow_overwrite=True`` (explicit overwrite authorization):
          requires a valid ``expected_destination_identity`` captured before
          authorization (fails closed if missing or invalid). Moves the
          authorized destination to a unique backup path using verified-handle
          ``safe_fs._no_clobber_move(..., expected_identity=...)``, then
          commits the new file with ``safe_fs._no_clobber_move()``. If the
          original was replaced or disappeared, raises
          ``ExportDestinationChangedError`` without touching the competing file.
          If commit fails after moving the original to backup, attempts a
          verified no-clobber restore; if restore also fails, preserves the
          backup file and reports its path via ``ExportOverwriteError``.
        - Residual limitations:
          1. Two-step backup-and-commit leaves a narrow window after moving the
             original to backup in which a competing process can create a new
             entry at ``target_path``; commit then fails closed without
             overwriting the competing entry, and the original stays safe at
             ``backup_path``.
          2. ``(st_dev, st_ino, st_size, st_mtime_ns)`` detects replacement,
             size change, and mtime change, but cannot detect same-inode
             in-place edits preserving both byte length and nanosecond mtime.
          3. Backup cleanup after successful commit uses identity-checked
             unlink (``lstat`` + ``unlink``), which is best-effort and not a
             kernel atomic conditional unlink syscall.
    """
    safe_target = _validate_storage_file_path(target_path)
    parent = safe_target.parent
    parent_identity = _validate_and_capture_parent(parent)

    tmp_path: Path | None = None
    tmp_identity: DestinationIdentity | None = None
    backup_path: Path | None = None
    backup_identity: DestinationIdentity | None = None
    moved_to_backup = False
    committed = False

    try:
        with safe_fs._pin_directory(parent, parent_identity):
            if safe_fs._is_link_or_junction(safe_target):
                raise StorageError(f"Refusing to overwrite symlink or junction: {safe_target}")

            if allow_overwrite:
                if not _is_valid_destination_identity(expected_destination_identity):
                    raise ExportOverwriteError(
                        "Authorized overwrite requires a valid destination identity."
                    )
                exists = safe_fs._entry_exists_strict(safe_target)
                if not exists:
                    raise ExportDestinationChangedError(
                        f"Authorized export destination no longer exists: {safe_target}"
                    )
                if safe_target.is_dir():
                    raise StorageError(f"Export destination is a directory: {safe_target}")
            else:
                exists = safe_fs._entry_exists_strict(safe_target)
                if exists:
                    if safe_target.is_dir():
                        raise StorageError(f"Export destination is a directory: {safe_target}")
                    raise FileExistsError(f"Destination already exists: {safe_target}")

            encoded = content.encode(encoding)
            fd, raw_tmp = tempfile.mkstemp(
                prefix=f".{safe_target.name}.",
                suffix=".tmp",
                dir=str(parent),
            )
            tmp_path = Path(raw_tmp)
            try:
                with os.fdopen(fd, "wb") as handle:
                    fd = -1
                    handle.write(encoded)
                    handle.flush()
                    os.fsync(handle.fileno())
                    st = os.fstat(handle.fileno())
                    tmp_identity = safe_fs._stat_to_identity_tuple(st)
            finally:
                if fd != -1:
                    with contextlib.suppress(OSError):
                        os.close(fd)

            if tmp_identity is None:
                raise StorageError(f"Could not verify temporary export file identity: {tmp_path}")

            _assert_parent_unchanged(parent, parent_identity)

            if not allow_overwrite:
                # Atomic no-clobber commit closes the check-then-replace race window.
                safe_fs._no_clobber_move(
                    tmp_path,
                    safe_target,
                    expected_identity=tmp_identity,
                )
                tmp_path = None
                committed = True
                return safe_target

            if expected_destination_identity is None:
                raise StorageError(
                    f"Missing destination file identity for authorized overwrite: {safe_target}"
                )
            if safe_fs._is_link_or_junction(safe_target):
                raise StorageError(f"Refusing to overwrite symlink or junction: {safe_target}")
            if safe_fs._entry_exists_strict(safe_target) and safe_target.is_dir():
                raise StorageError(f"Export destination is a directory: {safe_target}")

            # Stage 1: Move authorized destination out of the way using verified-handle rename.
            backup_path, backup_identity = _move_authorized_target_to_backup(
                safe_target,
                parent,
                expected_destination_identity,
            )
            moved_to_backup = True

            # Stage 2: Commit temporary export without clobbering any competing entry.
            try:
                _assert_parent_unchanged(parent, parent_identity)
                safe_fs._no_clobber_move(
                    tmp_path,
                    safe_target,
                    expected_identity=tmp_identity,
                )
                tmp_path = None
                committed = True
            except BaseException as commit_error:
                # Stage 2b: Restore original backup without overwriting any competing entry.
                try:
                    safe_fs._no_clobber_move(
                        backup_path,
                        safe_target,
                        expected_identity=backup_identity,
                    )
                    moved_to_backup = False
                except BaseException as restore_error:
                    # Never discard or overwrite the preserved backup file.
                    raise ExportOverwriteError(
                        f"Could not commit export to {safe_target} or restore the original file; "
                        f"original file is preserved at {backup_path}: {restore_error}",
                        backup_path=backup_path,
                        original_restored=False,
                    ) from commit_error

                if not isinstance(commit_error, Exception):
                    raise
                if isinstance(commit_error, FileExistsError):
                    raise ExportDestinationChangedError(
                        f"Export destination changed during commit; original file restored: "
                        f"{safe_target}"
                    ) from commit_error
                raise ExportOverwriteError(
                    f"Could not commit export to {safe_target}; original file was restored: "
                    f"{commit_error}",
                    backup_path=None,
                    original_restored=True,
                ) from commit_error

            # Stage 3: Best-effort identity-checked cleanup of backup after commit.
            if moved_to_backup and backup_path is not None and backup_identity is not None:
                removed = safe_fs._unlink_if_same_file(
                    backup_path,
                    backup_identity[0],
                    backup_identity[1],
                )
                if not removed:
                    _LOGGER.warning(
                        "Export committed to %s, but backup file was retained: %s",
                        safe_target,
                        backup_path,
                    )
            return safe_target
    except (
        ExportDestinationChangedError,
        ExportOverwriteError,
        StorageError,
        FileExistsError,
    ):
        raise
    except OSError as error:
        raise StorageError(f"Could not write export file {safe_target}: {error}") from error
    finally:
        if tmp_path is not None and not committed:
            if tmp_identity is not None:
                safe_fs._unlink_if_same_file(tmp_path, tmp_identity[0], tmp_identity[1])
            else:
                with contextlib.suppress(OSError):
                    tmp_path.unlink()


def export_preview_csv(
    snapshot: tuple[PreviewExportRecord, ...],
    target_path: PathLike,
    *,
    allow_overwrite: bool = False,
    expected_destination_identity: DestinationIdentity | None = None,
) -> ExportResult:
    """Write a preview snapshot as UTF-8 BOM CSV."""
    path = atomic_write_export(
        target_path,
        render_preview_csv(snapshot),
        encoding="utf-8-sig",
        allow_overwrite=allow_overwrite,
        expected_destination_identity=expected_destination_identity,
    )
    return ExportResult(path=path, record_count=len(snapshot), format_name="csv")


def export_preview_json(
    snapshot: tuple[PreviewExportRecord, ...],
    target_path: PathLike,
    *,
    allow_overwrite: bool = False,
    expected_destination_identity: DestinationIdentity | None = None,
) -> ExportResult:
    """Write a preview snapshot as versioned UTF-8 JSON."""
    path = atomic_write_export(
        target_path,
        render_json_export("preview", snapshot),
        encoding="utf-8",
        allow_overwrite=allow_overwrite,
        expected_destination_identity=expected_destination_identity,
    )
    return ExportResult(path=path, record_count=len(snapshot), format_name="json")


def export_history_csv(
    snapshot: tuple[HistoryExportRecord, ...],
    target_path: PathLike,
    *,
    allow_overwrite: bool = False,
    expected_destination_identity: DestinationIdentity | None = None,
) -> ExportResult:
    """Write a history snapshot as UTF-8 BOM CSV."""
    path = atomic_write_export(
        target_path,
        render_history_csv(snapshot),
        encoding="utf-8-sig",
        allow_overwrite=allow_overwrite,
        expected_destination_identity=expected_destination_identity,
    )
    return ExportResult(path=path, record_count=len(snapshot), format_name="csv")


def export_history_json(
    snapshot: tuple[HistoryExportRecord, ...],
    target_path: PathLike,
    *,
    allow_overwrite: bool = False,
    expected_destination_identity: DestinationIdentity | None = None,
) -> ExportResult:
    """Write a history snapshot as versioned UTF-8 JSON."""
    path = atomic_write_export(
        target_path,
        render_json_export("history", snapshot),
        encoding="utf-8",
        allow_overwrite=allow_overwrite,
        expected_destination_identity=expected_destination_identity,
    )
    return ExportResult(path=path, record_count=len(snapshot), format_name="json")


ANALYTICS_CSV_HEADERS: tuple[str, ...] = (
    "section",
    "name",
    "file_count",
    "total_bytes",
    "size_percentage",
    "count_percentage",
    "extension",
    "category",
    "modified_timestamp",
    "relative_path",
    "detail",
)


def render_analytics_csv(result: AnalyticsResult) -> str:
    """
    Serialize an immutable ``AnalyticsResult`` as sectioned, spreadsheet-safe CSV.

    Sections written in order: ``summary``, ``category``, ``extension``,
    ``largest_file``, ``age``, and ``warning``. Every untrusted text cell passes
    through ``sanitize_csv_cell()`` for formula-injection mitigation.
    """
    s = result.summary
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow(ANALYTICS_CSV_HEADERS)

    summary_rows: tuple[tuple[str, str], ...] = (
        ("root_folder", sanitize_csv_cell(s.root_folder)),
        ("status", sanitize_csv_cell(s.status.value)),
        ("scan_timestamp", s.scan_timestamp_iso),
        ("total_files", str(s.total_files)),
        ("total_logical_bytes", str(s.total_logical_bytes)),
        ("largest_file_bytes", str(s.largest_file_bytes)),
        ("average_file_bytes", f"{s.average_file_bytes:.2f}"),
        ("total_directories", str(s.total_directories)),
        ("skipped_entries", str(s.skipped_entries)),
        ("inaccessible_entries", str(s.inaccessible_entries)),
        ("excluded_files", str(s.excluded_files)),
        ("conflict_files", str(s.conflict_files)),
        ("unclassified_files", str(s.unclassified_files)),
        ("categories_count", str(s.categories_count)),
        ("extensions_count", str(s.extensions_count)),
        ("scan_duration_seconds", f"{s.scan_duration_seconds:.6f}"),
        ("size_basis", "logical_st_size"),
    )
    for key, val in summary_rows:
        writer.writerow(("summary", key, "", "", "", "", "", "", "", "", val))

    for cat in result.categories:
        writer.writerow(
            (
                "category",
                sanitize_csv_cell(cat.category),
                str(cat.file_count),
                str(cat.total_bytes),
                f"{cat.size_percentage:.2f}",
                f"{cat.count_percentage:.2f}",
                "",
                "",
                "",
                "",
                sanitize_csv_cell(cat.group_kind),
            )
        )

    for ext in result.extensions:
        writer.writerow(
            (
                "extension",
                sanitize_csv_cell(ext.extension),
                str(ext.file_count),
                str(ext.total_bytes),
                f"{ext.size_percentage:.2f}",
                f"{ext.count_percentage:.2f}",
                "",
                "",
                "",
                "",
                "",
            )
        )

    for item in result.largest_files:
        writer.writerow(
            (
                "largest_file",
                sanitize_csv_cell(item.filename),
                "1",
                str(item.size_bytes),
                "",
                "",
                sanitize_csv_cell(item.extension),
                sanitize_csv_cell(item.category),
                item.modified_timestamp_iso or "",
                sanitize_csv_cell(item.relative_path),
                sanitize_csv_cell(item.exclusion_reason or item.group_kind),
            )
        )

    for bucket in result.age_distribution:
        writer.writerow(
            (
                "age",
                sanitize_csv_cell(bucket.bucket),
                str(bucket.file_count),
                str(bucket.total_bytes),
                f"{bucket.size_percentage:.2f}",
                f"{bucket.count_percentage:.2f}",
                "",
                "",
                "",
                "",
                "",
            )
        )

    for warning in result.warnings:
        writer.writerow(("warning", "", "", "", "", "", "", "", "", "", sanitize_csv_cell(warning)))

    return buf.getvalue()


def build_analytics_json_envelope(
    result: AnalyticsResult,
    *,
    exported_at: str | None = None,
) -> dict[str, object]:
    """Build the versioned portable JSON envelope for Storage Analytics exports."""
    s = result.summary
    return {
        "format": EXPORT_FORMAT,
        "schema_version": EXPORT_SCHEMA_VERSION,
        "export_type": "analytics",
        "exported_at": exported_at or _utc_timestamp_iso(),
        "scan_metadata": {
            "root_folder": s.root_folder,
            "scan_timestamp": s.scan_timestamp_iso,
            "reference_time_epoch": s.reference_time_epoch,
            "scan_duration_seconds": s.scan_duration_seconds,
            "status": s.status.value,
            "size_basis": "logical_st_size",
            "allocated_size_included": False,
            "scope": "top_level_files_only",
            "rules_fingerprint": result.rules_fingerprint,
            "largest_files_limit": result.largest_files_limit,
        },
        "summary": {
            "total_files": s.total_files,
            "total_logical_bytes": s.total_logical_bytes,
            "total_directories": s.total_directories,
            "skipped_entries": s.skipped_entries,
            "inaccessible_entries": s.inaccessible_entries,
            "excluded_files": s.excluded_files,
            "conflict_files": s.conflict_files,
            "unclassified_files": s.unclassified_files,
            "categories_count": s.categories_count,
            "extensions_count": s.extensions_count,
            "largest_file_bytes": s.largest_file_bytes,
            "average_file_bytes": s.average_file_bytes,
        },
        "categories": [
            {
                "category": cat.category,
                "file_count": cat.file_count,
                "total_bytes": cat.total_bytes,
                "size_percentage": cat.size_percentage,
                "count_percentage": cat.count_percentage,
                "group_kind": cat.group_kind,
            }
            for cat in result.categories
        ],
        "extensions": [
            {
                "extension": ext.extension,
                "file_count": ext.file_count,
                "total_bytes": ext.total_bytes,
                "size_percentage": ext.size_percentage,
                "count_percentage": ext.count_percentage,
            }
            for ext in result.extensions
        ],
        "largest_files": [
            {
                "filename": item.filename,
                "extension": item.extension,
                "size_bytes": item.size_bytes,
                "category": item.category,
                "modified_timestamp": item.modified_timestamp_iso,
                "relative_path": item.relative_path,
                "group_kind": item.group_kind,
                "exclusion_reason": item.exclusion_reason,
            }
            for item in result.largest_files
        ],
        "age_distribution": [
            {
                "bucket": bucket.bucket,
                "file_count": bucket.file_count,
                "total_bytes": bucket.total_bytes,
                "size_percentage": bucket.size_percentage,
                "count_percentage": bucket.count_percentage,
            }
            for bucket in result.age_distribution
        ],
        "warnings": list(result.warnings),
    }


def render_analytics_json(
    result: AnalyticsResult,
    *,
    exported_at: str | None = None,
) -> str:
    """Serialize an ``AnalyticsResult`` to human-readable UTF-8 JSON."""
    envelope = build_analytics_json_envelope(result, exported_at=exported_at)
    return json.dumps(envelope, indent=2, ensure_ascii=False) + "\n"


def export_analytics_csv(
    result: AnalyticsResult,
    target_path: PathLike,
    *,
    allow_overwrite: bool = False,
    expected_destination_identity: DestinationIdentity | None = None,
) -> ExportResult:
    """Write a Storage Analytics result as UTF-8 BOM CSV using atomic safe export."""
    path = atomic_write_export(
        target_path,
        render_analytics_csv(result),
        encoding="utf-8-sig",
        allow_overwrite=allow_overwrite,
        expected_destination_identity=expected_destination_identity,
    )
    return ExportResult(path=path, record_count=result.summary.total_files, format_name="csv")


def export_analytics_json(
    result: AnalyticsResult,
    target_path: PathLike,
    *,
    allow_overwrite: bool = False,
    expected_destination_identity: DestinationIdentity | None = None,
) -> ExportResult:
    """Write a Storage Analytics result as versioned UTF-8 JSON using atomic safe export."""
    path = atomic_write_export(
        target_path,
        render_analytics_json(result),
        encoding="utf-8",
        allow_overwrite=allow_overwrite,
        expected_destination_identity=expected_destination_identity,
    )
    return ExportResult(path=path, record_count=result.summary.total_files, format_name="json")


DUPLICATES_CSV_HEADERS: tuple[str, ...] = (
    "group_id",
    "sha256",
    "filename",
    "path",
    "size_bytes",
    "modified_timestamp",
    "group_file_count",
    "potentially_reclaimable_bytes",
    "status",
    "detail",
    "source_root",
    "relative_path",
    "found_recursively",
)


def render_duplicates_csv(result: DuplicateScanResult) -> str:
    """
    Serialize a ``DuplicateScanResult`` as spreadsheet-safe CSV text.

    Writes verified duplicate group members, any associated hard-link aliases
    (clearly tagged ``hard_link_alias`` with 0 reclaimable bytes), and any
    unstable/inaccessible candidates (tagged with their validation status).
    Every untrusted text cell passes through ``sanitize_csv_cell()``.
    """
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow(DUPLICATES_CSV_HEADERS)

    for group in result.groups:
        for entry in group.files:
            writer.writerow(
                (
                    sanitize_csv_cell(group.group_id),
                    group.sha256,
                    sanitize_csv_cell(entry.filename),
                    sanitize_csv_cell(entry.path),
                    str(entry.size_bytes),
                    entry.modified_timestamp_iso or "",
                    str(group.file_count),
                    str(group.potentially_reclaimable_bytes),
                    sanitize_csv_cell(entry.status.value),
                    sanitize_csv_cell(entry.status_detail or ""),
                    sanitize_csv_cell(entry.source_root or result.root_folder),
                    sanitize_csv_cell(entry.relative_path or entry.filename),
                    "true" if entry.found_recursively else "false",
                )
            )
        for alias in group.hard_link_aliases:
            writer.writerow(
                (
                    sanitize_csv_cell(group.group_id),
                    group.sha256,
                    sanitize_csv_cell(alias.filename),
                    sanitize_csv_cell(alias.path),
                    str(alias.size_bytes),
                    alias.modified_timestamp_iso or "",
                    str(group.file_count),
                    "0",
                    sanitize_csv_cell(alias.status.value),
                    sanitize_csv_cell(alias.status_detail or "Hard-link alias"),
                    sanitize_csv_cell(alias.source_root or result.root_folder),
                    sanitize_csv_cell(alias.relative_path or alias.filename),
                    "true" if alias.found_recursively else "false",
                )
            )

    for unstable in result.unstable_files:
        writer.writerow(
            (
                "",
                unstable.sha256 or "",
                sanitize_csv_cell(unstable.filename),
                sanitize_csv_cell(unstable.path),
                str(unstable.size_bytes),
                unstable.modified_timestamp_iso or "",
                "0",
                "0",
                sanitize_csv_cell(unstable.status.value),
                sanitize_csv_cell(unstable.status_detail or ""),
                sanitize_csv_cell(unstable.source_root or result.root_folder),
                sanitize_csv_cell(unstable.relative_path or unstable.filename),
                "true" if unstable.found_recursively else "false",
            )
        )

    return buf.getvalue()


def build_duplicates_json_envelope(
    result: DuplicateScanResult,
    *,
    exported_at: str | None = None,
) -> dict[str, object]:
    """Build the versioned portable JSON envelope for Exact Duplicate Finder exports."""
    groups_data: list[dict[str, object]] = []
    flat_files: list[dict[str, object]] = []

    for group in result.groups:
        member_dicts: list[dict[str, object]] = []
        for entry in group.files:
            rec: dict[str, object] = {
                "group_id": group.group_id,
                "sha256": group.sha256,
                "filename": entry.filename,
                "path": entry.path,
                "containing_directory": entry.containing_directory,
                "source_root": entry.source_root or result.root_folder,
                "relative_path": entry.relative_path or entry.filename,
                "found_recursively": entry.found_recursively,
                "extension": entry.extension,
                "size_bytes": entry.size_bytes,
                "modified_timestamp": entry.modified_timestamp_iso,
                "status": entry.status.value,
                "status_detail": entry.status_detail,
                "identity": (
                    {"dev": entry.identity.dev, "ino": entry.identity.ino}
                    if entry.identity is not None
                    else None
                ),
            }
            member_dicts.append(rec)
            flat_files.append(rec)

        alias_dicts: list[dict[str, object]] = []
        for alias in group.hard_link_aliases:
            rec = {
                "group_id": group.group_id,
                "sha256": group.sha256,
                "filename": alias.filename,
                "path": alias.path,
                "containing_directory": alias.containing_directory,
                "source_root": alias.source_root or result.root_folder,
                "relative_path": alias.relative_path or alias.filename,
                "found_recursively": alias.found_recursively,
                "extension": alias.extension,
                "size_bytes": alias.size_bytes,
                "modified_timestamp": alias.modified_timestamp_iso,
                "status": alias.status.value,
                "status_detail": alias.status_detail,
                "identity": (
                    {"dev": alias.identity.dev, "ino": alias.identity.ino}
                    if alias.identity is not None
                    else None
                ),
            }
            alias_dicts.append(rec)
            flat_files.append(rec)

        groups_data.append(
            {
                "group_id": group.group_id,
                "sha256": group.sha256,
                "size_bytes": group.size_bytes,
                "file_count": group.file_count,
                "total_bytes": group.total_bytes,
                "potentially_reclaimable_bytes": group.potentially_reclaimable_bytes,
                "files": member_dicts,
                "hard_link_aliases": alias_dicts,
            }
        )

    unstable_data = [
        {
            "filename": u.filename,
            "path": u.path,
            "containing_directory": u.containing_directory,
            "source_root": u.source_root or result.root_folder,
            "relative_path": u.relative_path or u.filename,
            "found_recursively": u.found_recursively,
            "size_bytes": u.size_bytes,
            "status": u.status.value,
            "status_detail": u.status_detail,
        }
        for u in result.unstable_files
    ]

    root_outcomes_data = [
        {
            "root_path": outcome.root_path,
            "status": outcome.status.value,
            "files_examined": outcome.files_examined,
            "directories_skipped": outcome.directories_skipped,
            "detail": outcome.detail,
        }
        for outcome in result.root_outcomes
    ]

    directory_outcomes_data = [
        {
            "directory_path": d.directory_path,
            "source_root": d.source_root,
            "relative_path": d.relative_path,
            "status": d.status.value,
            "is_root": d.is_root,
            "files_examined": d.files_examined,
            "detail": d.detail,
        }
        for d in result.directory_outcomes
    ]

    return {
        "format": EXPORT_FORMAT,
        "schema_version": EXPORT_SCHEMA_VERSION,
        "export_type": "duplicates",
        "exported_at": exported_at or _utc_timestamp_iso(),
        "definitions": {
            "logical_size": "File byte length reported by st_size; not guaranteed allocated disk size.",
            "potentially_reclaimable_logical_size": (
                "Theoretical redundant logical size (N - 1) * S for N physically distinct "
                "identical files of size S. Hard-link aliases are excluded. Removing files is "
                "not performed by this report and may affect user workflows."
            ),
            "hash_algorithm": (
                "SHA-256 over streamed file bytes. Cryptographic collision risk is theoretically "
                "non-zero though negligible in practice."
            ),
        },
        "scan_metadata": {
            "root_folder": result.root_folder,
            "root_folders": list(result.root_folders),
            "scan_mode": "multi_folder" if result.is_multi_folder else "single_folder",
            "is_multi_folder": result.is_multi_folder,
            "recursive": result.recursive,
            "roots_completed": result.roots_completed,
            "roots_failed": result.roots_failed,
            "directories_scanned": result.directories_scanned,
            "directories_failed": result.directories_failed,
            "directories_unstable": result.directories_unstable,
            "directory_outcomes_truncated": result.directory_outcomes_truncated,
            "has_overlapping_roots": result.has_overlapping_roots,
            "root_outcomes": root_outcomes_data,
            "directory_outcomes": directory_outcomes_data,
            "scan_timestamp": result.scan_timestamp_iso,
            "status": result.status.value,
            "scope": "recursive_files" if result.recursive else "top_level_files_only",
            "hash_algorithm": "sha256",
            "hash_chunk_bytes": result.hash_chunk_bytes,
            "enumeration_duration_seconds": result.enumeration_duration_seconds,
            "hashing_duration_seconds": result.hashing_duration_seconds,
            "total_duration_seconds": result.total_duration_seconds,
        },
        "summary": {
            "files_examined": result.files_examined,
            "unique_size_skipped_count": result.unique_size_skipped_count,
            "candidate_files_count": result.candidate_files_count,
            "candidate_bytes": result.candidate_bytes,
            "files_hashed": result.files_hashed,
            "files_skipped": result.files_skipped,
            "files_inaccessible": result.files_inaccessible,
            "directories_skipped": result.directories_skipped,
            "hard_link_alias_count": result.hard_link_alias_count,
            "duplicate_group_count": result.group_count,
            "duplicate_file_count": result.duplicate_file_count,
            "potentially_reclaimable_bytes": result.potentially_reclaimable_bytes,
        },
        "groups": groups_data,
        "files": flat_files,
        "unstable_files": unstable_data,
        "warnings": list(result.warnings),
    }


def render_duplicates_json(
    result: DuplicateScanResult,
    *,
    exported_at: str | None = None,
) -> str:
    """Serialize a ``DuplicateScanResult`` to human-readable UTF-8 JSON."""
    envelope = build_duplicates_json_envelope(result, exported_at=exported_at)
    return json.dumps(envelope, indent=2, ensure_ascii=False) + "\n"


def export_duplicates_csv(
    result: DuplicateScanResult,
    target_path: PathLike,
    *,
    allow_overwrite: bool = False,
    expected_destination_identity: DestinationIdentity | None = None,
) -> ExportResult:
    """Write a duplicate report as UTF-8 BOM CSV using atomic safe export."""
    path = atomic_write_export(
        target_path,
        render_duplicates_csv(result),
        encoding="utf-8-sig",
        allow_overwrite=allow_overwrite,
        expected_destination_identity=expected_destination_identity,
    )
    return ExportResult(path=path, record_count=result.duplicate_file_count, format_name="csv")


def export_duplicates_json(
    result: DuplicateScanResult,
    target_path: PathLike,
    *,
    allow_overwrite: bool = False,
    expected_destination_identity: DestinationIdentity | None = None,
) -> ExportResult:
    """Write a duplicate report as versioned UTF-8 JSON using atomic safe export."""
    path = atomic_write_export(
        target_path,
        render_duplicates_json(result),
        encoding="utf-8",
        allow_overwrite=allow_overwrite,
        expected_destination_identity=expected_destination_identity,
    )
    return ExportResult(path=path, record_count=result.duplicate_file_count, format_name="json")


__all__ = [
    "ANALYTICS_CSV_HEADERS",
    "DUPLICATES_CSV_HEADERS",
    "DestinationIdentity",
    "EXPORT_FORMAT",
    "EXPORT_SCHEMA_VERSION",
    "ExportDestinationChangedError",
    "ExportOverwriteError",
    "ExportResult",
    "HISTORY_CSV_HEADERS",
    "HistoryExportRecord",
    "PREVIEW_CSV_HEADERS",
    "PreviewExportRecord",
    "atomic_write_export",
    "build_analytics_json_envelope",
    "build_duplicates_json_envelope",
    "build_history_export_snapshot",
    "build_json_export_envelope",
    "build_preview_export_snapshot",
    "capture_export_target_identity",
    "export_analytics_csv",
    "export_analytics_json",
    "export_duplicates_csv",
    "export_duplicates_json",
    "export_history_csv",
    "export_history_json",
    "export_preview_csv",
    "export_preview_json",
    "render_analytics_csv",
    "render_analytics_json",
    "render_duplicates_csv",
    "render_duplicates_json",
    "render_history_csv",
    "render_json_export",
    "render_preview_csv",
    "sanitize_csv_cell",
]
