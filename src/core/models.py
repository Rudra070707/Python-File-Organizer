"""Typed, immutable data models for File Organizer planning."""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from .constants import CATEGORY_ORDER


def _validate_non_negative_size(value: int | None, field_name: str) -> None:
    if value is None:
        return
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{field_name} must be a non-negative integer or None.")


def _validate_non_empty_text(value: str, field_name: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must be a non-empty string.")


def _validate_int_field(value: int, field_name: str) -> None:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{field_name} must be an integer.")


def _norm_key(path: Path) -> str:
    return os.path.normcase(str(path))


class PlanStatus(StrEnum):
    """Execution readiness status for a single planned file entry."""

    READY = "ready"
    RENAMED = "renamed"
    SKIPPED = "skipped"
    INVALID = "invalid"


class DuplicateStrategy(StrEnum):
    """Policy used when a planned destination filename already exists."""

    RENAME = "rename"
    SKIP = "skip"


class OperationPhase(StrEnum):
    """Lifecycle phases reported in structured progress events."""

    SCANNING = "scanning"
    PLANNING = "planning"
    EXECUTING = "executing"
    ROLLING_BACK = "rolling_back"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    FAILED = "failed"


@dataclass(frozen=True)
class ProgressEvent:
    """Immutable structured progress notification emitted during operations."""

    phase: OperationPhase
    completed: int
    total: int | None = None
    current_file: str | None = None
    status: str | None = None
    message: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.phase, OperationPhase):
            raise TypeError("phase must be an OperationPhase value.")
        _validate_non_negative_size(self.completed, "completed")
        if self.completed is None:
            raise ValueError("completed must be a non-negative integer.")
        _validate_non_negative_size(self.total, "total")
        if self.total is not None and self.completed > self.total:
            raise ValueError("completed cannot exceed total.")
        if self.current_file is not None and not isinstance(self.current_file, str):
            raise TypeError("current_file must be a string or None.")
        if self.status is not None and not isinstance(self.status, str):
            raise TypeError("status must be a string or None.")
        if self.message is not None and not isinstance(self.message, str):
            raise TypeError("message must be a string or None.")


ProgressCallback = Callable[[ProgressEvent], None]


def emit_progress(
    callback: ProgressCallback | None,
    event: ProgressEvent,
) -> bool:
    """
    Deliver a ``ProgressEvent`` to ``callback`` without disrupting execution.

    Callback failures raising ``Exception`` are suppressed so observational
    UI/logging callbacks can never abort a move or interrupt rollback.
    ``BaseException`` subclasses (e.g. ``KeyboardInterrupt``) still propagate.

    Returns True when the event was delivered (or no callback was supplied),
    False when the callback raised an ``Exception``.
    """
    if callback is None:
        return True
    try:
        callback(event)
        return True
    except Exception:
        return False


class OperationCancelledError(RuntimeError):
    """
    Raised when an operation is cooperatively cancelled at a safe boundary.

    Distinct from ``OSError`` and ``PlanExecutionError`` so callers can tell
    cancellation apart from filesystem failure. When cancellation occurs
    during execution, rollback runs to completion without consulting the
    cancellation flag and results are recorded on this exception.
    """

    def __init__(
        self,
        message: str,
        *,
        phase: OperationPhase,
        moved_files: tuple[Mapping[str, object], ...] | list[Mapping[str, object]] = (),
        restored_files: tuple[Mapping[str, object], ...] | list[Mapping[str, object]] = (),
        unrestored_files: tuple[Mapping[str, object], ...] | list[Mapping[str, object]] = (),
    ) -> None:
        super().__init__(message)
        if not isinstance(phase, OperationPhase):
            raise TypeError("phase must be an OperationPhase value.")
        self.phase = phase
        self.moved_files = tuple(moved_files)
        self.restored_files = tuple(restored_files)
        self.unrestored_files = tuple(unrestored_files)


@dataclass(frozen=True)
class SourceIdentity:
    """Filesystem identity snapshot captured during planning."""

    dev: int
    ino: int
    size_bytes: int
    mtime_ns: int

    def __post_init__(self) -> None:
        _validate_int_field(self.dev, "dev")
        _validate_int_field(self.ino, "ino")
        _validate_non_negative_size(self.size_bytes, "size_bytes")
        _validate_int_field(self.mtime_ns, "mtime_ns")
        if self.ino <= 0:
            raise ValueError("ino must be a positive integer.")

    def as_tuple(self) -> tuple[int, int, int, int]:
        """Return identity fields as ``(st_dev, st_ino, st_size, st_mtime_ns)``."""
        return (self.dev, self.ino, self.size_bytes, self.mtime_ns)


@dataclass(frozen=True)
class FolderIdentity:
    """Device/inode identity snapshot for a real (non-reparse) directory."""

    dev: int
    ino: int

    def __post_init__(self) -> None:
        _validate_int_field(self.dev, "dev")
        _validate_int_field(self.ino, "ino")
        if self.ino <= 0:
            raise ValueError("ino must be a positive integer.")

    def as_tuple(self) -> tuple[int, int]:
        """Return identity fields as ``(st_dev, st_ino)``."""
        return (self.dev, self.ino)

    def to_dict(self) -> dict[str, int]:
        return {"dev": self.dev, "ino": self.ino}

    @classmethod
    def from_dict(cls, raw: object) -> FolderIdentity | None:
        if raw is None:
            return None
        if not isinstance(raw, dict):
            raise ValueError("root_identity must be a JSON object or null.")
        if "dev" not in raw or "ino" not in raw:
            raise ValueError("root_identity is missing required fields.")
        return cls(dev=raw["dev"], ino=raw["ino"])


@dataclass(frozen=True)
class FileItem:
    """Metadata snapshot for a file discovered during a folder scan."""

    path: Path
    name: str
    category: str
    size_bytes: int | None = None
    source_identity: SourceIdentity | None = None
    is_hidden: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.path, Path):
            raise TypeError("path must be a pathlib.Path instance.")
        _validate_non_empty_text(self.name, "name")
        _validate_non_empty_text(self.category, "category")
        _validate_non_negative_size(self.size_bytes, "size_bytes")
        if self.source_identity is not None and not isinstance(
            self.source_identity, SourceIdentity
        ):
            raise TypeError("source_identity must be a SourceIdentity instance or None.")


@dataclass(frozen=True)
class PlanEntry:
    """A single planned action (or refusal/skip) inside an OrganizationPlan."""

    source: Path
    destination: Path | None
    category: str
    status: PlanStatus
    size_bytes: int | None = None
    original_destination: Path | None = None
    collision: bool = False
    reason: str | None = None
    source_identity: SourceIdentity | None = None
    matched_rule_id: str | None = None
    matched_rule_name: str | None = None
    match_reason: str | None = None
    matched_rule_type: str | None = None
    matched_rule_priority: int | None = None
    match_outcome: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.source, Path):
            raise TypeError("source must be a pathlib.Path instance.")
        if self.destination is not None and not isinstance(self.destination, Path):
            raise TypeError("destination must be a pathlib.Path instance or None.")
        if self.original_destination is not None and not isinstance(
            self.original_destination, Path
        ):
            raise TypeError("original_destination must be a pathlib.Path instance or None.")
        if not isinstance(self.status, PlanStatus):
            raise TypeError("status must be a PlanStatus value.")
        _validate_non_empty_text(self.category, "category")
        _validate_non_negative_size(self.size_bytes, "size_bytes")
        if self.source_identity is not None and not isinstance(
            self.source_identity, SourceIdentity
        ):
            raise TypeError("source_identity must be a SourceIdentity instance or None.")

        if self.status is PlanStatus.READY:
            if self.destination is None:
                raise ValueError("destination is required when status is 'ready'.")
            if self.collision:
                raise ValueError("collision must be False when status is 'ready'.")

        elif self.status is PlanStatus.RENAMED:
            if self.destination is None:
                raise ValueError("destination is required when status is 'renamed'.")
            if self.original_destination is None:
                raise ValueError("original_destination is required when status is 'renamed'.")
            if not self.collision:
                raise ValueError("collision must be True when status is 'renamed'.")
            if _norm_key(self.destination) == _norm_key(self.original_destination):
                raise ValueError(
                    "destination must differ from original_destination when status is 'renamed'."
                )

        else:
            # SKIPPED and INVALID entries must never carry an actionable destination.
            if self.destination is not None:
                raise ValueError(f"destination must be None when status is {self.status.value!r}.")
            if self.collision:
                raise ValueError(f"collision must be False when status is {self.status.value!r}.")

    @property
    def is_actionable(self) -> bool:
        """Return True when this entry represents a file scheduled to move."""
        return self.status in (PlanStatus.READY, PlanStatus.RENAMED)


@dataclass(frozen=True)
class OrganizationPlan:
    """Immutable, deterministic preview/execution plan for one folder."""

    root: Path
    scanned_files: tuple[FileItem, ...]
    entries: tuple[PlanEntry, ...]
    warnings: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()
    duplicate_strategy: DuplicateStrategy = DuplicateStrategy.RENAME
    root_identity: FolderIdentity | None = None
    allowed_categories: tuple[str, ...] = ()
    rules_fingerprint: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.root, Path):
            raise TypeError("root must be a pathlib.Path instance.")
        if not isinstance(self.duplicate_strategy, DuplicateStrategy):
            raise TypeError("duplicate_strategy must be a DuplicateStrategy value.")
        if self.root_identity is not None and not isinstance(self.root_identity, FolderIdentity):
            raise TypeError("root_identity must be a FolderIdentity instance or None.")
        if not isinstance(self.scanned_files, tuple):
            object.__setattr__(self, "scanned_files", tuple(self.scanned_files))
        if not isinstance(self.entries, tuple):
            object.__setattr__(self, "entries", tuple(self.entries))
        if not isinstance(self.warnings, tuple):
            object.__setattr__(self, "warnings", tuple(self.warnings))
        if not isinstance(self.errors, tuple):
            object.__setattr__(self, "errors", tuple(self.errors))

        seen_destinations: set[str] = set()
        for entry in self.entries:
            if not entry.is_actionable or entry.destination is None:
                continue
            key = _norm_key(entry.destination)
            if key in seen_destinations:
                raise ValueError(f"Duplicate planned destination: {entry.destination}")
            seen_destinations.add(key)

    @property
    def total_scanned(self) -> int:
        """Total number of regular files scanned."""
        return len(self.scanned_files)

    @property
    def actionable_entries(self) -> tuple[PlanEntry, ...]:
        """Entries with READY or RENAMED status eligible for execution."""
        return tuple(entry for entry in self.entries if entry.is_actionable)

    @property
    def ready_count(self) -> int:
        return sum(1 for entry in self.entries if entry.status is PlanStatus.READY)

    @property
    def renamed_count(self) -> int:
        return sum(1 for entry in self.entries if entry.status is PlanStatus.RENAMED)

    @property
    def skipped_count(self) -> int:
        return sum(1 for entry in self.entries if entry.status is PlanStatus.SKIPPED)

    @property
    def invalid_count(self) -> int:
        return sum(1 for entry in self.entries if entry.status is PlanStatus.INVALID)

    @property
    def has_errors(self) -> bool:
        """Return True when planning recorded any error or invalid entry."""
        return bool(self.errors or self.invalid_count)

    @property
    def total_bytes(self) -> int:
        """Sum of known sizes across actionable entries."""
        return sum(
            entry.size_bytes for entry in self.actionable_entries if entry.size_bytes is not None
        )

    @property
    def category_counts(self) -> dict[str, int]:
        """Actionable entry counts keyed by category in CATEGORY_ORDER."""
        raw_counts: dict[str, int] = {}
        for entry in self.actionable_entries:
            raw_counts[entry.category] = raw_counts.get(entry.category, 0) + 1

        ordered: dict[str, int] = {}
        for category in CATEGORY_ORDER:
            if category in raw_counts:
                ordered[category] = raw_counts.pop(category)
        for category in sorted(raw_counts):
            ordered[category] = raw_counts[category]
        return ordered

    def summary(self) -> dict[str, object]:
        """Return a structured summary dictionary of the plan."""
        return {
            "root": self.root,
            "duplicate_strategy": self.duplicate_strategy.value,
            "total_scanned": self.total_scanned,
            "actionable": len(self.actionable_entries),
            "ready": self.ready_count,
            "renamed": self.renamed_count,
            "skipped": self.skipped_count,
            "invalid": self.invalid_count,
            "total_bytes": self.total_bytes,
            "category_counts": self.category_counts,
            "warnings": len(self.warnings),
            "errors": len(self.errors),
        }


@dataclass(frozen=True)
class DryRunResult:
    """Immutable result of simulating an organization plan without disk mutation."""

    plan: OrganizationPlan
    executed: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.plan, OrganizationPlan):
            raise TypeError("plan must be an OrganizationPlan instance.")
        if self.executed is not False:
            raise ValueError("DryRunResult.executed must always be False.")

    @property
    def would_move_count(self) -> int:
        """Number of files that would be moved if executed."""
        return len(self.plan.actionable_entries)

    @property
    def would_rename_count(self) -> int:
        """Number of files that would be renamed due to destination collisions."""
        return self.plan.renamed_count

    @property
    def skipped_count(self) -> int:
        """Number of files skipped during planning."""
        return self.plan.skipped_count

    @property
    def invalid_count(self) -> int:
        """Number of entries rejected as invalid during planning."""
        return self.plan.invalid_count

    def summary(self) -> dict[str, object]:
        """Return a summary explicitly marked as a non-executed dry run."""
        data = self.plan.summary()
        data["dry_run"] = True
        data["executed"] = False
        data["would_move"] = self.would_move_count
        data["would_rename"] = self.would_rename_count
        return data
