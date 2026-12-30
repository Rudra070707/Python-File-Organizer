"""Immutable domain models and error types for Safe Duplicate Quarantine (WP6-C3).

Quarantine destination layout (same volume as selected source folder):
    ``<source_root>/.file_organizer_quarantine/<operation_id>/<filename>``

Keeping quarantine inside ``<source_root>`` guarantees same-volume movement
(preserving file identity via Windows verified-handle rename), allows the
existing ``HistoryService`` root-pinning and boundary-chain validation to
protect every Undo and crash-recovery step without weakening ``safe_fs``, and
keeps quarantined files invisible to top-level non-recursive scans.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

if __package__ and "." in __package__:
    from ..brand import QUARANTINE_DIR_NAME
else:
    from brand import QUARANTINE_DIR_NAME

from .models import SourceIdentity

QUARANTINE_OPERATION_TYPE = "duplicate_quarantine"


class QuarantineStatus(StrEnum):
    """Execution outcome classification for a duplicate quarantine transaction."""

    COMPLETED = "completed"
    PARTIAL = "partial"
    CANCELLED = "cancelled"
    FAILED = "failed"


class QuarantineError(RuntimeError):
    """Raised when a duplicate quarantine request fails safety validation."""


class QuarantineValidationError(QuarantineError):
    """Raised when selection violates preservation, identity, or platform rules."""


class QuarantineExecutionError(OSError):
    """Raised when quarantine execution fails after moving one or more files."""

    def __init__(
        self,
        message: str,
        *,
        operation_id: str,
        status: QuarantineStatus,
        moved_paths: tuple[str, ...] = (),
        restored_paths: tuple[str, ...] = (),
        unrestored_paths: tuple[str, ...] = (),
        journal_retained: bool = False,
    ) -> None:
        super().__init__(message)
        self.operation_id = operation_id
        self.status = status
        self.moved_paths = moved_paths
        self.restored_paths = restored_paths
        self.unrestored_paths = unrestored_paths
        self.journal_retained = journal_retained


@dataclass(frozen=True)
class QuarantinePlanItem:
    """One validated file scheduled for same-volume quarantine movement."""

    group_id: str
    sha256: str
    source_path: str
    destination_path: str
    filename: str
    size_bytes: int
    expected_identity: SourceIdentity

    def __post_init__(self) -> None:
        if not self.group_id or not isinstance(self.group_id, str):
            raise ValueError("group_id must be a non-empty string.")
        if not isinstance(self.sha256, str) or len(self.sha256) != 64:
            raise ValueError("sha256 must be a 64-character hex digest.")
        if not self.source_path or not self.destination_path or not self.filename:
            raise ValueError("Paths and filename must be non-empty strings.")
        if isinstance(self.size_bytes, bool) or not isinstance(self.size_bytes, int):
            raise ValueError("size_bytes must be an integer.")
        if self.size_bytes < 0:
            raise ValueError("size_bytes must be non-negative.")
        if not isinstance(self.expected_identity, SourceIdentity):
            raise TypeError("expected_identity must be a SourceIdentity instance.")


@dataclass(frozen=True)
class QuarantinePlan:
    """Immutable preview of a validated quarantine operation before confirmation."""

    operation_id: str
    root_folder: str
    quarantine_root: str
    operation_dir: str
    items: tuple[QuarantinePlanItem, ...]
    affected_group_remaining: tuple[tuple[str, int], ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "items", tuple(self.items))
        object.__setattr__(self, "affected_group_remaining", tuple(self.affected_group_remaining))

    @property
    def file_count(self) -> int:
        return len(self.items)

    @property
    def group_count(self) -> int:
        return len(self.affected_group_remaining)

    @property
    def total_bytes(self) -> int:
        return sum(item.size_bytes for item in self.items)


@dataclass(frozen=True)
class QuarantineResult:
    """Outcome summary returned after executing or rolling back quarantine."""

    operation_id: str
    status: QuarantineStatus
    root_folder: str
    quarantine_dir: str
    quarantined_files: tuple[str, ...] = ()
    restored_files: tuple[str, ...] = ()
    unrestored_files: tuple[str, ...] = ()
    failed_items: tuple[tuple[str, str], ...] = ()
    total_bytes_quarantined: int = 0
    history_persisted: bool = False
    journal_retained: bool = False
    message: str = ""
    duration_seconds: float = 0.0


__all__ = [
    "QUARANTINE_DIR_NAME",
    "QUARANTINE_OPERATION_TYPE",
    "QuarantineError",
    "QuarantineExecutionError",
    "QuarantinePlan",
    "QuarantinePlanItem",
    "QuarantineResult",
    "QuarantineStatus",
    "QuarantineValidationError",
]
