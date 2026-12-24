"""Immutable domain models for Exact Duplicate Finder (WP6-C2 / WP6-C4 / WP6-C5)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from .models import SourceIdentity

DEFAULT_HASH_CHUNK_BYTES = 1024 * 1024  # 1 MiB bounded streaming reads


def _validate_non_negative_int(value: int, field_name: str) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{field_name} must be a non-negative integer.")


def _validate_non_negative_float(value: float, field_name: str) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
        raise ValueError(f"{field_name} must be a non-negative number.")


class DuplicateScanStatus(StrEnum):
    """Completion state of a read-only Exact Duplicate Finder scan."""

    COMPLETED = "completed"
    PARTIAL = "partial"
    CANCELLED = "cancelled"
    FAILED = "failed"


class DuplicateRootStatus(StrEnum):
    """Processing outcome for one user-requested scan root directory."""

    SCANNED = "scanned"
    SKIPPED_DUPLICATE = "skipped_duplicate"
    FAILED = "failed"


@dataclass(frozen=True)
class DuplicateRootOutcome:
    """Immutable scan outcome for one user-requested root directory."""

    root_path: str
    status: DuplicateRootStatus
    files_examined: int = 0
    directories_skipped: int = 0
    detail: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.root_path, str) or not self.root_path.strip():
            raise ValueError("root_path must be a non-empty string.")
        if not isinstance(self.status, DuplicateRootStatus):
            raise TypeError("status must be a DuplicateRootStatus value.")
        _validate_non_negative_int(self.files_examined, "files_examined")
        _validate_non_negative_int(self.directories_skipped, "directories_skipped")


class DuplicateEntryStatus(StrEnum):
    """Verification outcome for a single candidate file."""

    VERIFIED = "verified"
    HARD_LINK_ALIAS = "hard_link_alias"
    UNSTABLE = "unstable"
    INACCESSIBLE = "inaccessible"
    SKIPPED = "skipped"


class DuplicateDirectoryStatus(StrEnum):
    """Traversal outcome for one directory evaluated during duplicate scanning."""

    SCANNED = "scanned"
    SKIPPED_OVERLAP = "skipped_overlap"
    SKIPPED_LINK = "skipped_link"
    SKIPPED_QUARANTINE = "skipped_quarantine"
    FAILED = "failed"
    UNSTABLE = "unstable"


@dataclass(frozen=True)
class DuplicateDirectoryOutcome:
    """Immutable traversal diagnostic record for a single directory."""

    directory_path: str
    source_root: str
    relative_path: str
    status: DuplicateDirectoryStatus
    is_root: bool = False
    files_examined: int = 0
    detail: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.directory_path, str) or not self.directory_path.strip():
            raise ValueError("directory_path must be a non-empty string.")
        if not isinstance(self.source_root, str) or not self.source_root.strip():
            raise ValueError("source_root must be a non-empty string.")
        if not isinstance(self.relative_path, str) or not self.relative_path.strip():
            raise ValueError("relative_path must be a non-empty string.")
        if not isinstance(self.status, DuplicateDirectoryStatus):
            raise TypeError("status must be a DuplicateDirectoryStatus value.")
        _validate_non_negative_int(self.files_examined, "files_examined")


@dataclass(frozen=True)
class DuplicateFileEntry:
    """Immutable metadata record for one file evaluated during duplicate scanning."""

    path: str
    filename: str
    size_bytes: int
    sha256: str | None = None
    identity: SourceIdentity | None = None
    modified_timestamp_iso: str | None = None
    modified_epoch: float | None = None
    extension: str = "(No extension)"
    status: DuplicateEntryStatus = DuplicateEntryStatus.VERIFIED
    status_detail: str | None = None
    source_root: str | None = None
    relative_path: str | None = None
    found_recursively: bool = False

    def __post_init__(self) -> None:
        _validate_non_negative_int(self.size_bytes, "size_bytes")
        if not isinstance(self.status, DuplicateEntryStatus):
            raise TypeError("status must be a DuplicateEntryStatus value.")
        if self.identity is not None and not isinstance(self.identity, SourceIdentity):
            raise TypeError("identity must be a SourceIdentity instance or None.")
        if self.sha256 is not None and (not isinstance(self.sha256, str) or len(self.sha256) != 64):
            raise ValueError("sha256 must be a 64-character lowercase hex digest or None.")

    @property
    def containing_directory(self) -> str:
        """Return the parent directory path containing this file."""
        return str(Path(self.path).parent)


@dataclass(frozen=True)
class DuplicateGroup:
    """A verified group of two or more physically distinct identical-content files.

    ``potentially_reclaimable_bytes`` is the theoretical redundant logical size
    ``(len(files) - 1) * size_bytes``. It is NOT a guarantee of actual
    disk-space recovery. Hard-link aliases sharing ``(dev, ino)`` with an entry
    in ``files`` are stored separately in ``hard_link_aliases`` and excluded
    from reclaimable byte calculations.
    """

    group_id: str
    sha256: str
    size_bytes: int
    files: tuple[DuplicateFileEntry, ...]
    hard_link_aliases: tuple[DuplicateFileEntry, ...] = ()

    def __post_init__(self) -> None:
        _validate_non_negative_int(self.size_bytes, "size_bytes")
        object.__setattr__(self, "files", tuple(self.files))
        object.__setattr__(self, "hard_link_aliases", tuple(self.hard_link_aliases))
        if not self.group_id or not isinstance(self.group_id, str):
            raise ValueError("group_id must be a non-empty string.")
        if not isinstance(self.sha256, str) or len(self.sha256) != 64:
            raise ValueError("sha256 must be a 64-character hex digest.")
        if len(self.files) < 2:
            raise ValueError("A DuplicateGroup must contain at least 2 distinct files.")
        for entry in self.files:
            if entry.size_bytes != self.size_bytes:
                raise ValueError("All files in a DuplicateGroup must share size_bytes.")

    @property
    def file_count(self) -> int:
        return len(self.files)

    @property
    def total_bytes(self) -> int:
        return len(self.files) * self.size_bytes

    @property
    def potentially_reclaimable_bytes(self) -> int:
        return max(0, len(self.files) - 1) * self.size_bytes


@dataclass(frozen=True)
class DuplicateScanResult:
    """Complete immutable snapshot produced by one Exact Duplicate Finder scan."""

    status: DuplicateScanStatus
    root_folder: str
    files_examined: int
    unique_size_skipped_count: int
    candidate_files_count: int
    candidate_bytes: int
    files_hashed: int
    files_skipped: int
    files_inaccessible: int
    directories_skipped: int
    hard_link_alias_count: int
    groups: tuple[DuplicateGroup, ...]
    unstable_files: tuple[DuplicateFileEntry, ...] = ()
    enumeration_duration_seconds: float = 0.0
    hashing_duration_seconds: float = 0.0
    total_duration_seconds: float = 0.0
    hash_chunk_bytes: int = DEFAULT_HASH_CHUNK_BYTES
    warnings: tuple[str, ...] = ()
    scan_timestamp_iso: str = ""
    root_folders: tuple[str, ...] = ()
    root_outcomes: tuple[DuplicateRootOutcome, ...] = ()
    roots_completed: int = 0
    roots_failed: int = 0
    has_overlapping_roots: bool = False
    recursive: bool = False
    directories_scanned: int = 0
    directories_failed: int = 0
    directories_unstable: int = 0
    directory_outcomes: tuple[DuplicateDirectoryOutcome, ...] = ()
    directory_outcomes_truncated: int = 0

    def __post_init__(self) -> None:
        if not isinstance(self.status, DuplicateScanStatus):
            raise TypeError("status must be a DuplicateScanStatus value.")
        _validate_non_negative_int(self.files_examined, "files_examined")
        _validate_non_negative_int(self.unique_size_skipped_count, "unique_size_skipped_count")
        _validate_non_negative_int(self.candidate_files_count, "candidate_files_count")
        _validate_non_negative_int(self.candidate_bytes, "candidate_bytes")
        _validate_non_negative_int(self.files_hashed, "files_hashed")
        _validate_non_negative_int(self.files_skipped, "files_skipped")
        _validate_non_negative_int(self.files_inaccessible, "files_inaccessible")
        _validate_non_negative_int(self.directories_skipped, "directories_skipped")
        _validate_non_negative_int(self.hard_link_alias_count, "hard_link_alias_count")
        _validate_non_negative_int(self.roots_completed, "roots_completed")
        _validate_non_negative_int(self.roots_failed, "roots_failed")
        _validate_non_negative_int(self.directories_scanned, "directories_scanned")
        _validate_non_negative_int(self.directories_failed, "directories_failed")
        _validate_non_negative_int(self.directories_unstable, "directories_unstable")
        _validate_non_negative_int(
            self.directory_outcomes_truncated, "directory_outcomes_truncated"
        )
        _validate_non_negative_float(
            self.enumeration_duration_seconds, "enumeration_duration_seconds"
        )
        _validate_non_negative_float(self.hashing_duration_seconds, "hashing_duration_seconds")
        _validate_non_negative_float(self.total_duration_seconds, "total_duration_seconds")
        _validate_non_negative_int(self.hash_chunk_bytes, "hash_chunk_bytes")
        if self.hash_chunk_bytes <= 0:
            raise ValueError("hash_chunk_bytes must be positive.")
        object.__setattr__(self, "groups", tuple(self.groups))
        object.__setattr__(self, "unstable_files", tuple(self.unstable_files))
        object.__setattr__(self, "warnings", tuple(self.warnings))
        effective_roots = tuple(self.root_folders) if self.root_folders else (self.root_folder,)
        object.__setattr__(self, "root_folders", effective_roots)
        object.__setattr__(self, "root_outcomes", tuple(self.root_outcomes))
        object.__setattr__(self, "directory_outcomes", tuple(self.directory_outcomes))
        if (
            not self.root_outcomes
            and self.roots_completed == 0
            and self.roots_failed == 0
            and self.status in (DuplicateScanStatus.COMPLETED, DuplicateScanStatus.PARTIAL)
        ):
            object.__setattr__(self, "roots_completed", len(effective_roots))

    @property
    def is_multi_folder(self) -> bool:
        """Return True when the scan covers more than one effective root folder."""
        return len(self.root_folders) > 1

    @property
    def group_count(self) -> int:
        return len(self.groups)

    @property
    def duplicate_file_count(self) -> int:
        return sum(group.file_count for group in self.groups)

    @property
    def potentially_reclaimable_bytes(self) -> int:
        return sum(group.potentially_reclaimable_bytes for group in self.groups)


__all__ = [
    "DEFAULT_HASH_CHUNK_BYTES",
    "DuplicateDirectoryOutcome",
    "DuplicateDirectoryStatus",
    "DuplicateEntryStatus",
    "DuplicateFileEntry",
    "DuplicateGroup",
    "DuplicateRootOutcome",
    "DuplicateRootStatus",
    "DuplicateScanResult",
    "DuplicateScanStatus",
]
