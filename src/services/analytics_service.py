"""Read-only, single-pass Storage Analytics scanning and aggregation service.

This module intentionally contains no Tkinter or GUI imports and never opens,
reads, hashes, moves, renames, copies, or deletes any file in the target folder.
"""

from __future__ import annotations

import functools
import heapq
import logging
import math
import os
import stat
import threading
import time
from datetime import UTC, datetime

if __package__ and "." in __package__:
    from ..core import planner as _planner
    from ..core import rules as _rules
    from ..core import safe_fs as _safe_fs
    from ..core.analytics import (
        AGE_BUCKET_7_TO_30,
        AGE_BUCKET_31_TO_90,
        AGE_BUCKET_91_TO_180,
        AGE_BUCKET_181_TO_365,
        AGE_BUCKET_LESS_THAN_7,
        AGE_BUCKET_MORE_THAN_365,
        AGE_BUCKET_ORDER,
        AGE_BUCKET_UNKNOWN,
        CONFLICT_GROUP_NAME,
        DEFAULT_LARGEST_FILES_LIMIT,
        EXCLUDED_GROUP_NAME,
        NO_EXTENSION_LABEL,
        UNCLASSIFIED_GROUP_NAME,
        AgeBreakdown,
        AnalyticsResult,
        AnalyticsStatus,
        CategoryBreakdown,
        ExtensionBreakdown,
        LargestFileEntry,
        StorageSummary,
    )
    from ..core.constants import PathLike
    from ..core.models import (
        OperationCancelledError,
        OperationPhase,
        ProgressCallback,
        ProgressEvent,
        emit_progress,
    )
    from ..infrastructure.logging_setup import redact_path, safe_log
    from .rules_service import RulesService
else:
    from core import planner as _planner
    from core import rules as _rules
    from core import safe_fs as _safe_fs
    from core.analytics import (
        AGE_BUCKET_7_TO_30,
        AGE_BUCKET_31_TO_90,
        AGE_BUCKET_91_TO_180,
        AGE_BUCKET_181_TO_365,
        AGE_BUCKET_LESS_THAN_7,
        AGE_BUCKET_MORE_THAN_365,
        AGE_BUCKET_ORDER,
        AGE_BUCKET_UNKNOWN,
        CONFLICT_GROUP_NAME,
        DEFAULT_LARGEST_FILES_LIMIT,
        EXCLUDED_GROUP_NAME,
        NO_EXTENSION_LABEL,
        UNCLASSIFIED_GROUP_NAME,
        AgeBreakdown,
        AnalyticsResult,
        AnalyticsStatus,
        CategoryBreakdown,
        ExtensionBreakdown,
        LargestFileEntry,
        StorageSummary,
    )
    from core.constants import PathLike
    from core.models import (
        OperationCancelledError,
        OperationPhase,
        ProgressCallback,
        ProgressEvent,
        emit_progress,
    )
    from infrastructure.logging_setup import redact_path, safe_log
    from services.rules_service import RulesService

_SECONDS_PER_DAY = 86400.0
_PROGRESS_INTERVAL_ENTRIES = 250
_PROGRESS_INTERVAL_SECONDS = 0.1
_MAX_WARNING_SAMPLES = 50


@functools.total_ordering
class _LargestHeapKey:
    """Min-heap key ordering so ``heap[0]`` is always the weakest top-N entry."""

    __slots__ = ("folded_name", "name", "size_bytes")

    def __init__(self, size_bytes: int, folded_name: str, name: str) -> None:
        self.size_bytes = size_bytes
        self.folded_name = folded_name
        self.name = name

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, _LargestHeapKey):
            return NotImplemented
        return (
            self.size_bytes == other.size_bytes
            and self.folded_name == other.folded_name
            and self.name == other.name
        )

    def __lt__(self, other: object) -> bool:
        if not isinstance(other, _LargestHeapKey):
            return NotImplemented
        if self.size_bytes != other.size_bytes:
            return self.size_bytes < other.size_bytes
        if self.folded_name != other.folded_name:
            return self.folded_name > other.folded_name
        return self.name > other.name


def _percentage(part: int, total: int) -> float:
    if total <= 0:
        return 0.0
    return (part / total) * 100.0


def _classify_age_bucket(mtime: float | None, reference_epoch: float) -> str:
    """Assign a modification timestamp to one of the seven fixed age buckets."""
    if mtime is None or not math.isfinite(mtime) or mtime <= 0:
        return AGE_BUCKET_UNKNOWN
    try:
        # Validate timestamp can be represented as UTC datetime.
        datetime.fromtimestamp(mtime, tz=UTC)
    except (OSError, ValueError, OverflowError):
        return AGE_BUCKET_UNKNOWN

    age_seconds = max(0.0, reference_epoch - mtime)
    age_days = age_seconds / _SECONDS_PER_DAY
    if age_days < 7.0:
        return AGE_BUCKET_LESS_THAN_7
    if age_days < 31.0:
        return AGE_BUCKET_7_TO_30
    if age_days < 91.0:
        return AGE_BUCKET_31_TO_90
    if age_days < 181.0:
        return AGE_BUCKET_91_TO_180
    if age_days < 366.0:
        return AGE_BUCKET_181_TO_365
    return AGE_BUCKET_MORE_THAN_365


def _format_mtime_iso(mtime: float | None) -> tuple[str | None, float | None]:
    """Convert a modification epoch to ISO 8601 UTC string when valid."""
    if mtime is None or not math.isfinite(mtime) or mtime <= 0:
        return (None, None)
    try:
        dt = datetime.fromtimestamp(mtime, tz=UTC)
        return (dt.isoformat(timespec="seconds"), mtime)
    except (OSError, ValueError, OverflowError):
        return (None, None)


def _is_cancelled(cancel_event: threading.Event | None) -> bool:
    return cancel_event is not None and cancel_event.is_set()


def _resolve_category_group(
    match: _rules.RuleMatchResult,
) -> tuple[str, str, str | None]:
    """Map a ``CompiledRuleSet.evaluate()`` outcome into an analytics grouping."""
    if match.outcome == "excluded" or match.is_excluded:
        return (EXCLUDED_GROUP_NAME, "excluded", match.reason)
    if match.outcome == "conflict" or match.is_conflict:
        return (CONFLICT_GROUP_NAME, "conflict", match.reason)
    if match.outcome == "default_category" and match.category == "Others":
        return (UNCLASSIFIED_GROUP_NAME, "unclassified", None)
    return (match.category, "category", None)


class AnalyticsService:
    """
    Executes single-pass, top-level, read-only Storage Analytics scans.

    Uses the same ``RulesService`` atomic snapshot model as ``OrganizerService``
    and keeps only bounded aggregation dictionaries plus a top-N min-heap for
    largest files.
    """

    def __init__(
        self,
        *,
        rules_service: RulesService | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        self._rules_service = rules_service
        self._logger = logger

    def _snapshot_rules(
        self,
        rule_set: _rules.CompiledRuleSet | None,
    ) -> tuple[_rules.CompiledRuleSet, str | None]:
        if rule_set is not None:
            return (rule_set, _rules.compute_rules_fingerprint(rule_set.config))
        if self._rules_service is not None:
            # Capture compiled rules and fingerprint from one locked snapshot.
            with self._rules_service.lock:
                compiled = self._rules_service.compile_rules()
                fp = self._rules_service.fingerprint()
            return (compiled, fp)
        return (_rules.compile_rules(_rules.RulesConfig()), None)

    def analyze_folder(
        self,
        folder: PathLike,
        *,
        rule_set: _rules.CompiledRuleSet | None = None,
        largest_files_limit: int = DEFAULT_LARGEST_FILES_LIMIT,
        cancel_event: threading.Event | None = None,
        progress_callback: ProgressCallback | None = None,
        reference_time_epoch: float | None = None,
    ) -> AnalyticsResult:
        """
        Analyze top-level regular files in ``folder`` without modifying disk.

        Raises:
            OperationCancelledError:
                If ``cancel_event`` is set before or during the scan.
            FileNotFoundError, NotADirectoryError, PermissionError, OSError:
                If ``folder`` itself does not exist, is not a directory, or
                cannot be read.
        """
        if (
            isinstance(largest_files_limit, bool)
            or not isinstance(largest_files_limit, int)
            or largest_files_limit < 0
        ):
            raise ValueError("largest_files_limit must be a non-negative integer.")

        if _is_cancelled(cancel_event):
            emit_progress(
                progress_callback,
                ProgressEvent(
                    phase=OperationPhase.CANCELLED,
                    completed=0,
                    status="cancelled",
                    message="Analytics scan cancelled before starting.",
                ),
            )
            raise OperationCancelledError(
                "Analytics scan was cancelled.",
                phase=OperationPhase.SCANNING,
            )

        root = _safe_fs._validate_folder_access(folder)
        compiled_rules, rules_fingerprint = self._snapshot_rules(rule_set)
        ref_epoch = time.time() if reference_time_epoch is None else float(reference_time_epoch)
        scan_timestamp_iso = datetime.now(UTC).isoformat(timespec="seconds")
        start_perf = time.perf_counter()
        last_progress_perf = start_perf

        try:
            scandir_ctx = os.scandir(root)
        except PermissionError as error:
            raise PermissionError("Permission denied while reading the selected folder.") from error
        except OSError as error:
            raise OSError(f"Could not read the selected folder: {error}") from error

        # Incremental bounded aggregators
        category_stats: dict[tuple[str, str], list[int]] = {}
        ext_stats: dict[str, list[int]] = {}
        age_stats: dict[str, list[int]] = {bucket: [0, 0] for bucket in AGE_BUCKET_ORDER}
        largest_heap: list[
            tuple[_LargestHeapKey, tuple[str, str, int, str, float | None, str, str | None]]
        ] = []
        warnings: list[str] = []
        suppressed_warnings = 0

        scanned_entries = 0
        accepted_files = 0
        total_logical_bytes = 0
        total_directories = 0
        skipped_entries = 0
        inaccessible_entries = 0
        excluded_files = 0
        conflict_files = 0
        unclassified_files = 0
        largest_file_bytes = 0

        def record_warning(text: str) -> None:
            nonlocal suppressed_warnings
            if len(warnings) < _MAX_WARNING_SAMPLES:
                warnings.append(text)
            else:
                suppressed_warnings += 1

        emit_progress(
            progress_callback,
            ProgressEvent(
                phase=OperationPhase.SCANNING,
                completed=0,
                status="in_progress",
                message="Starting storage analytics scan...",
            ),
        )

        safe_log(
            self._logger,
            logging.INFO,
            "analytics_scan_started",
            folder=redact_path(str(root)),
        )

        with scandir_ctx as entries:
            for entry in entries:
                if _is_cancelled(cancel_event):
                    elapsed = time.perf_counter() - start_perf
                    emit_progress(
                        progress_callback,
                        ProgressEvent(
                            phase=OperationPhase.CANCELLED,
                            completed=accepted_files,
                            status="cancelled",
                            message=(
                                f"Scan cancelled ({scanned_entries} scanned, "
                                f"{accepted_files} files, {skipped_entries} skipped, {elapsed:.2f}s)."
                            ),
                        ),
                    )
                    raise OperationCancelledError(
                        "Analytics scan was cancelled.",
                        phase=OperationPhase.SCANNING,
                    )

                scanned_entries += 1
                entry_name = entry.name

                try:
                    is_junction = getattr(entry, "is_junction", None)
                    if entry.is_symlink() or (is_junction is not None and is_junction()):
                        skipped_entries += 1
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        total_directories += 1
                        continue
                    if not entry.is_file(follow_symlinks=False):
                        skipped_entries += 1
                        continue
                    entry_stat = entry.stat(follow_symlinks=False)
                except FileNotFoundError:
                    skipped_entries += 1
                    continue
                except PermissionError as error:
                    inaccessible_entries += 1
                    skipped_entries += 1
                    record_warning(f"Inaccessible entry skipped ({entry_name}): {error}")
                    continue
                except OSError as error:
                    inaccessible_entries += 1
                    skipped_entries += 1
                    record_warning(f"Could not inspect entry ({entry_name}): {error}")
                    continue

                if os.name == "nt":
                    attrs = getattr(entry_stat, "st_file_attributes", 0) or 0
                    if attrs & _safe_fs._REPARSE_POINT_ATTR:
                        try:
                            lstat_res = os.lstat(entry.path)
                        except OSError as error:
                            inaccessible_entries += 1
                            skipped_entries += 1
                            record_warning(
                                f"Could not verify reparse entry ({entry_name}): {error}"
                            )
                            continue
                        if _planner._is_reparse_or_link_stat(lstat_res):
                            skipped_entries += 1
                            continue
                        entry_stat = lstat_res

                if _planner._is_reparse_or_link_stat(entry_stat) or not stat.S_ISREG(
                    entry_stat.st_mode
                ):
                    skipped_entries += 1
                    continue

                size_bytes = entry_stat.st_size
                if (
                    isinstance(size_bytes, bool)
                    or not isinstance(size_bytes, int)
                    or size_bytes < 0
                ):
                    skipped_entries += 1
                    record_warning(f"Skipped entry with invalid size metadata: {entry_name}")
                    continue

                mtime_raw = getattr(entry_stat, "st_mtime", None)
                mtime_val: float | None = (
                    float(mtime_raw)
                    if isinstance(mtime_raw, (int, float)) and not isinstance(mtime_raw, bool)
                    else None
                )
                is_hidden = _rules.is_hidden_entry(entry_name, entry_stat)

                match = compiled_rules.evaluate(
                    entry_name,
                    size_bytes=size_bytes,
                    is_hidden=is_hidden,
                )
                group_name, group_kind, excl_reason = _resolve_category_group(match)
                ext_raw = _rules.get_extension_with_compound(entry_name, case_sensitive=False)
                ext_label = ext_raw if ext_raw else NO_EXTENSION_LABEL
                age_bucket = _classify_age_bucket(mtime_val, ref_epoch)

                accepted_files += 1
                total_logical_bytes += size_bytes
                if size_bytes > largest_file_bytes:
                    largest_file_bytes = size_bytes

                if group_kind == "excluded":
                    excluded_files += 1
                elif group_kind == "conflict":
                    conflict_files += 1
                elif group_kind == "unclassified":
                    unclassified_files += 1

                cat_key = (group_name, group_kind)
                cat_acc = category_stats.get(cat_key)
                if cat_acc is None:
                    category_stats[cat_key] = [1, size_bytes]
                else:
                    cat_acc[0] += 1
                    cat_acc[1] += size_bytes

                ext_acc = ext_stats.get(ext_label)
                if ext_acc is None:
                    ext_stats[ext_label] = [1, size_bytes]
                else:
                    ext_acc[0] += 1
                    ext_acc[1] += size_bytes

                age_acc = age_stats[age_bucket]
                age_acc[0] += 1
                age_acc[1] += size_bytes

                if largest_files_limit > 0:
                    heap_key = _LargestHeapKey(size_bytes, entry_name.casefold(), entry_name)
                    if len(largest_heap) < largest_files_limit:
                        payload = (
                            entry_name,
                            ext_label,
                            size_bytes,
                            group_name,
                            mtime_val,
                            group_kind,
                            excl_reason,
                        )
                        heapq.heappush(largest_heap, (heap_key, payload))
                    elif heap_key > largest_heap[0][0]:
                        payload = (
                            entry_name,
                            ext_label,
                            size_bytes,
                            group_name,
                            mtime_val,
                            group_kind,
                            excl_reason,
                        )
                        heapq.heapreplace(largest_heap, (heap_key, payload))

                if scanned_entries % _PROGRESS_INTERVAL_ENTRIES == 0:
                    now_perf = time.perf_counter()
                    if now_perf - last_progress_perf >= _PROGRESS_INTERVAL_SECONDS:
                        last_progress_perf = now_perf
                        elapsed = now_perf - start_perf
                        emit_progress(
                            progress_callback,
                            ProgressEvent(
                                phase=OperationPhase.SCANNING,
                                completed=accepted_files,
                                current_file=entry_name,
                                status="in_progress",
                                message=(
                                    f"Scanning: {scanned_entries:,} entries, "
                                    f"{accepted_files:,} files, "
                                    f"{skipped_entries:,} skipped ({elapsed:.1f}s)"
                                ),
                            ),
                        )

        elapsed_seconds = max(0.0, time.perf_counter() - start_perf)
        if suppressed_warnings > 0:
            warnings.append(f"... and {suppressed_warnings} additional warning(s) omitted.")

        categories = tuple(
            sorted(
                (
                    CategoryBreakdown(
                        category=name,
                        file_count=counts[0],
                        total_bytes=counts[1],
                        size_percentage=_percentage(counts[1], total_logical_bytes),
                        count_percentage=_percentage(counts[0], accepted_files),
                        group_kind=kind,
                    )
                    for (name, kind), counts in category_stats.items()
                ),
                key=lambda item: (-item.total_bytes, -item.file_count, item.category.casefold()),
            )
        )

        extensions = tuple(
            sorted(
                (
                    ExtensionBreakdown(
                        extension=ext,
                        file_count=counts[0],
                        total_bytes=counts[1],
                        size_percentage=_percentage(counts[1], total_logical_bytes),
                        count_percentage=_percentage(counts[0], accepted_files),
                    )
                    for ext, counts in ext_stats.items()
                ),
                key=lambda item: (
                    -item.total_bytes,
                    -item.file_count,
                    item.extension.casefold(),
                ),
            )
        )

        largest_sorted = sorted(
            largest_heap,
            key=lambda pair: (-pair[0].size_bytes, pair[0].folded_name, pair[0].name),
        )
        largest_files_list: list[LargestFileEntry] = []
        for _key, (
            filename,
            ext_label,
            size_bytes,
            group_name,
            mtime_val,
            group_kind,
            excl_reason,
        ) in largest_sorted:
            iso_ts, epoch_val = _format_mtime_iso(mtime_val)
            largest_files_list.append(
                LargestFileEntry(
                    filename=filename,
                    extension=ext_label,
                    size_bytes=size_bytes,
                    category=group_name,
                    modified_timestamp_iso=iso_ts,
                    modified_epoch=epoch_val,
                    relative_path=filename,
                    group_kind=group_kind,
                    exclusion_reason=excl_reason,
                )
            )

        age_distribution = tuple(
            AgeBreakdown(
                bucket=bucket,
                file_count=age_stats[bucket][0],
                total_bytes=age_stats[bucket][1],
                size_percentage=_percentage(age_stats[bucket][1], total_logical_bytes),
                count_percentage=_percentage(age_stats[bucket][0], accepted_files),
            )
            for bucket in AGE_BUCKET_ORDER
        )

        status = AnalyticsStatus.PARTIAL if inaccessible_entries > 0 else AnalyticsStatus.COMPLETED
        avg_bytes = (total_logical_bytes / accepted_files) if accepted_files > 0 else 0.0

        summary = StorageSummary(
            root_folder=str(root),
            total_files=accepted_files,
            total_logical_bytes=total_logical_bytes,
            total_directories=total_directories,
            skipped_entries=skipped_entries,
            inaccessible_entries=inaccessible_entries,
            excluded_files=excluded_files,
            conflict_files=conflict_files,
            unclassified_files=unclassified_files,
            categories_count=len(categories),
            extensions_count=len(extensions),
            largest_file_bytes=largest_file_bytes,
            average_file_bytes=avg_bytes,
            scan_duration_seconds=elapsed_seconds,
            status=status,
            scan_timestamp_iso=scan_timestamp_iso,
            reference_time_epoch=ref_epoch,
        )

        emit_progress(
            progress_callback,
            ProgressEvent(
                phase=OperationPhase.COMPLETED,
                completed=accepted_files,
                total=accepted_files,
                status=status.value,
                message=(
                    f"Analyzed {accepted_files:,} file(s) "
                    f"({skipped_entries:,} skipped) in {elapsed_seconds:.2f}s."
                ),
            ),
        )

        safe_log(
            self._logger,
            logging.INFO,
            "analytics_scan_completed",
            folder=redact_path(str(root)),
            total_files=accepted_files,
            skipped=skipped_entries,
            inaccessible=inaccessible_entries,
            duration_s=round(elapsed_seconds, 4),
            status=status.value,
        )

        return AnalyticsResult(
            summary=summary,
            categories=categories,
            extensions=extensions,
            largest_files=tuple(largest_files_list),
            age_distribution=age_distribution,
            warnings=tuple(warnings),
            rules_fingerprint=rules_fingerprint,
            largest_files_limit=largest_files_limit,
        )


__all__ = ["AnalyticsService"]
