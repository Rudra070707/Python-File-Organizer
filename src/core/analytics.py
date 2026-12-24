"""Immutable domain models for read-only Storage Analytics."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

NO_EXTENSION_LABEL = "(No extension)"
EXCLUDED_GROUP_NAME = "Excluded"
CONFLICT_GROUP_NAME = "Conflict"
UNCLASSIFIED_GROUP_NAME = "Unclassified"
DEFAULT_LARGEST_FILES_LIMIT = 20

AGE_BUCKET_LESS_THAN_7 = "Less than 7 days"
AGE_BUCKET_7_TO_30 = "7\u201330 days"
AGE_BUCKET_31_TO_90 = "31\u201390 days"
AGE_BUCKET_91_TO_180 = "91\u2013180 days"
AGE_BUCKET_181_TO_365 = "181\u2013365 days"
AGE_BUCKET_MORE_THAN_365 = "More than 365 days"
AGE_BUCKET_UNKNOWN = "Unknown date"

AGE_BUCKET_ORDER: tuple[str, ...] = (
    AGE_BUCKET_LESS_THAN_7,
    AGE_BUCKET_7_TO_30,
    AGE_BUCKET_31_TO_90,
    AGE_BUCKET_91_TO_180,
    AGE_BUCKET_181_TO_365,
    AGE_BUCKET_MORE_THAN_365,
    AGE_BUCKET_UNKNOWN,
)

VALID_GROUP_KINDS: frozenset[str] = frozenset({"category", "excluded", "conflict", "unclassified"})


def _check_non_negative_int(value: int, field_name: str) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{field_name} must be a non-negative integer.")


def _check_non_negative_float(value: float, field_name: str) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
        raise ValueError(f"{field_name} must be a non-negative number.")


class AnalyticsStatus(StrEnum):
    """Completion state of a read-only Storage Analytics scan."""

    COMPLETED = "completed"
    PARTIAL = "partial"
    CANCELLED = "cancelled"


@dataclass(frozen=True)
class StorageSummary:
    """High-level summary metrics for one top-level Storage Analytics scan.

    Sizes represent logical file sizes (``st_size``). Allocated disk size is
    intentionally omitted because standard-library Python cannot report it
    reliably across all filesystems and platforms.
    """

    root_folder: str
    total_files: int
    total_logical_bytes: int
    total_directories: int
    skipped_entries: int
    inaccessible_entries: int
    excluded_files: int
    conflict_files: int
    unclassified_files: int
    categories_count: int
    extensions_count: int
    largest_file_bytes: int
    average_file_bytes: float
    scan_duration_seconds: float
    status: AnalyticsStatus
    scan_timestamp_iso: str
    reference_time_epoch: float

    def __post_init__(self) -> None:
        _check_non_negative_int(self.total_files, "total_files")
        _check_non_negative_int(self.total_logical_bytes, "total_logical_bytes")
        _check_non_negative_int(self.total_directories, "total_directories")
        _check_non_negative_int(self.skipped_entries, "skipped_entries")
        _check_non_negative_int(self.inaccessible_entries, "inaccessible_entries")
        _check_non_negative_int(self.excluded_files, "excluded_files")
        _check_non_negative_int(self.conflict_files, "conflict_files")
        _check_non_negative_int(self.unclassified_files, "unclassified_files")
        _check_non_negative_int(self.categories_count, "categories_count")
        _check_non_negative_int(self.extensions_count, "extensions_count")
        _check_non_negative_int(self.largest_file_bytes, "largest_file_bytes")
        _check_non_negative_float(self.average_file_bytes, "average_file_bytes")
        _check_non_negative_float(self.scan_duration_seconds, "scan_duration_seconds")
        if not isinstance(self.status, AnalyticsStatus):
            raise TypeError("status must be an AnalyticsStatus value.")


@dataclass(frozen=True)
class CategoryBreakdown:
    """Aggregated file count and logical size for one category or grouping."""

    category: str
    file_count: int
    total_bytes: int
    size_percentage: float
    count_percentage: float
    group_kind: str = "category"

    def __post_init__(self) -> None:
        _check_non_negative_int(self.file_count, "file_count")
        _check_non_negative_int(self.total_bytes, "total_bytes")
        _check_non_negative_float(self.size_percentage, "size_percentage")
        _check_non_negative_float(self.count_percentage, "count_percentage")
        if self.group_kind not in VALID_GROUP_KINDS:
            raise ValueError(f"Invalid group_kind: {self.group_kind!r}")


@dataclass(frozen=True)
class ExtensionBreakdown:
    """Aggregated file count and logical size for one case-folded extension."""

    extension: str
    file_count: int
    total_bytes: int
    size_percentage: float
    count_percentage: float

    def __post_init__(self) -> None:
        _check_non_negative_int(self.file_count, "file_count")
        _check_non_negative_int(self.total_bytes, "total_bytes")
        _check_non_negative_float(self.size_percentage, "size_percentage")
        _check_non_negative_float(self.count_percentage, "count_percentage")


@dataclass(frozen=True)
class LargestFileEntry:
    """Immutable metadata record for one file in the bounded top-N largest list."""

    filename: str
    extension: str
    size_bytes: int
    category: str
    modified_timestamp_iso: str | None
    modified_epoch: float | None
    relative_path: str
    group_kind: str = "category"
    exclusion_reason: str | None = None

    def __post_init__(self) -> None:
        _check_non_negative_int(self.size_bytes, "size_bytes")
        if self.group_kind not in VALID_GROUP_KINDS:
            raise ValueError(f"Invalid group_kind: {self.group_kind!r}")


@dataclass(frozen=True)
class AgeBreakdown:
    """Aggregated file count and logical size for one modification-age bucket."""

    bucket: str
    file_count: int
    total_bytes: int
    size_percentage: float
    count_percentage: float

    def __post_init__(self) -> None:
        _check_non_negative_int(self.file_count, "file_count")
        _check_non_negative_int(self.total_bytes, "total_bytes")
        _check_non_negative_float(self.size_percentage, "size_percentage")
        _check_non_negative_float(self.count_percentage, "count_percentage")


@dataclass(frozen=True)
class AnalyticsResult:
    """Complete immutable snapshot produced by a single Storage Analytics scan."""

    summary: StorageSummary
    categories: tuple[CategoryBreakdown, ...]
    extensions: tuple[ExtensionBreakdown, ...]
    largest_files: tuple[LargestFileEntry, ...]
    age_distribution: tuple[AgeBreakdown, ...]
    warnings: tuple[str, ...] = ()
    rules_fingerprint: str | None = None
    largest_files_limit: int = DEFAULT_LARGEST_FILES_LIMIT

    def __post_init__(self) -> None:
        if not isinstance(self.summary, StorageSummary):
            raise TypeError("summary must be a StorageSummary instance.")
        object.__setattr__(self, "categories", tuple(self.categories))
        object.__setattr__(self, "extensions", tuple(self.extensions))
        object.__setattr__(self, "largest_files", tuple(self.largest_files))
        object.__setattr__(self, "age_distribution", tuple(self.age_distribution))
        object.__setattr__(self, "warnings", tuple(self.warnings))
        if self.largest_files_limit < 0:
            raise ValueError("largest_files_limit must be non-negative.")


__all__ = [
    "AGE_BUCKET_7_TO_30",
    "AGE_BUCKET_31_TO_90",
    "AGE_BUCKET_91_TO_180",
    "AGE_BUCKET_181_TO_365",
    "AGE_BUCKET_LESS_THAN_7",
    "AGE_BUCKET_MORE_THAN_365",
    "AGE_BUCKET_ORDER",
    "AGE_BUCKET_UNKNOWN",
    "AgeBreakdown",
    "AnalyticsResult",
    "AnalyticsStatus",
    "CONFLICT_GROUP_NAME",
    "CategoryBreakdown",
    "DEFAULT_LARGEST_FILES_LIMIT",
    "EXCLUDED_GROUP_NAME",
    "ExtensionBreakdown",
    "LargestFileEntry",
    "NO_EXTENSION_LABEL",
    "StorageSummary",
    "UNCLASSIFIED_GROUP_NAME",
]
