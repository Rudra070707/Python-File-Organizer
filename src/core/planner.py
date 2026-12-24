"""Read-only, deterministic organization planner built on safe filesystem helpers."""

from __future__ import annotations

import errno
import os
import stat
import threading
from collections.abc import Iterable
from collections.abc import Set as AbstractSet
from pathlib import Path

from . import rules, safe_fs
from .constants import PathLike
from .models import (
    DuplicateStrategy,
    FileItem,
    FolderIdentity,
    OperationCancelledError,
    OperationPhase,
    OrganizationPlan,
    PlanEntry,
    PlanStatus,
    ProgressCallback,
    ProgressEvent,
    SourceIdentity,
    emit_progress,
)
from .rules import is_single_name_component, validate_category_name

_SCAN_PROGRESS_INTERVAL = 100


def _reserve_key(path: Path) -> str:
    """Return a platform-normalized key for in-plan collision tracking."""
    return os.path.normcase(str(path))


def _sort_key_for_name(name: str) -> tuple[str, str]:
    """Deterministic case-insensitive sort key matching get_files()."""
    return (name.casefold(), name)


def _progress_stride(total: int) -> int:
    """Return an event-throttling stride keeping progress frequency bounded."""
    return max(1, total // 50)


def _is_reparse_or_link_stat(file_stat: os.stat_result) -> bool:
    """Return True when an ``os.lstat()`` result is a symlink or NTFS link/junction."""
    if stat.S_ISLNK(file_stat.st_mode):
        return True
    if os.name == "nt":
        attributes = getattr(file_stat, "st_file_attributes", 0)
        reparse_tag = getattr(file_stat, "st_reparse_tag", 0)
        return bool(
            (attributes & safe_fs._REPARSE_POINT_ATTR)
            and reparse_tag in (safe_fs._SYMLINK_TAG, safe_fs._MOUNT_POINT_TAG)
        )
    return False


def _identity_from_stat(file_stat: os.stat_result) -> SourceIdentity | None:
    """Build a SourceIdentity from ``os.lstat()`` when a usable inode exists."""
    if not file_stat.st_ino or file_stat.st_ino <= 0:
        return None
    return SourceIdentity(
        dev=file_stat.st_dev,
        ino=file_stat.st_ino,
        size_bytes=file_stat.st_size,
        mtime_ns=file_stat.st_mtime_ns,
    )


def _is_cancelled(cancel_event: threading.Event | None) -> bool:
    return cancel_event is not None and cancel_event.is_set()


def get_files(folder: PathLike) -> list[Path]:
    """
    Return regular files directly inside the selected folder.

    Behavior:
        - Non-recursive.
        - Subdirectories are ignored.
        - Symbolic links are ignored.
        - Broken links are ignored.
        - Inaccessible/disappearing entries are skipped.
        - Results are sorted case-insensitively by filename.

    Raises:
        FileNotFoundError:
            Folder does not exist.

        NotADirectoryError:
            Supplied path is not a directory.

        PermissionError:
            Folder cannot be read.

        OSError:
            Other filesystem failure while reading the folder.
    """
    folder = safe_fs._validate_folder_access(folder)

    files: list[Path] = []

    try:
        entries = list(folder.iterdir())

    except PermissionError as error:
        raise PermissionError("Permission denied while reading the selected folder.") from error

    except OSError as error:
        raise OSError(f"Could not read the selected folder: {error}") from error

    for item in entries:
        # Never follow symbolic links and only process regular files.
        if not safe_fs._is_safe_regular_file(item):
            continue

        files.append(item)

    # Stable ordering makes GUI previews, tests, and operation history
    # deterministic.
    files.sort(
        key=lambda path: (
            path.name.casefold(),
            path.name,
        )
    )

    return files


def build_unique_destination(
    folder: PathLike,
    filename: str,
    reserved: set[str] | None = None,
    *,
    existing_names: AbstractSet[str] | None = None,
) -> Path:
    """
    Return a collision-free destination path preserving compound extensions.

    Example:
        backup.tar.gz -> backup_1.tar.gz
        photo.jpg     -> photo_1.jpg
        README        -> README_1

    Does not mutate ``reserved``; callers generating multiple destinations in
    one plan should record the returned path in ``reserved``.

    When ``existing_names`` is supplied (normalized ``os.path.normcase`` entry
    names from a single directory scan), collision checks run in O(1) memory
    without issuing redundant per-candidate stat calls.

    Note: Legacy ``organizer.get_unique_path()`` retains ``Path.stem`` /
    ``Path.suffix`` behavior (``backup.tar_1.gz``) for backward compatibility.
    """
    destination_folder = safe_fs._normalize_path(folder)
    stem, suffix = rules._split_filename(filename)
    used = reserved if reserved is not None else set()

    counter = 1
    while True:
        candidate_name = f"{stem}_{counter}{suffix}"
        candidate = destination_folder / candidate_name
        if _reserve_key(candidate) in used:
            counter += 1
            continue

        if existing_names is not None:
            if os.path.normcase(candidate_name) not in existing_names:
                return candidate
            counter += 1
            continue

        try:
            exists = safe_fs._entry_exists_strict(candidate)
        except OSError as error:
            raise OSError(f"Could not check destination path: {candidate}") from error

        if not exists:
            return candidate

        counter += 1


def scan_folder_items(
    folder: PathLike,
    *,
    cancel_event: threading.Event | None = None,
    progress_callback: ProgressCallback | None = None,
) -> tuple[FileItem, ...]:
    """
    Perform a single-pass, non-recursive ``os.scandir()`` scan returning sorted
    FileItem objects.

    Rejects symlinks, junctions, directories, and inaccessible entries without
    modifying the filesystem. Always calls ``os.lstat()`` once per regular file
    to obtain reliable file identity (Windows ``DirEntry.stat().st_ino`` is 0).
    """
    if _is_cancelled(cancel_event):
        emit_progress(
            progress_callback,
            ProgressEvent(
                phase=OperationPhase.CANCELLED,
                completed=0,
                total=None,
                status="cancelled",
                message="Folder scan cancelled before starting.",
            ),
        )
        raise OperationCancelledError(
            "Folder scan was cancelled.",
            phase=OperationPhase.SCANNING,
        )

    root = safe_fs._validate_folder_access(folder)

    items: list[FileItem] = []
    seen_entries = 0

    try:
        scandir_ctx = os.scandir(root)
    except PermissionError as error:
        raise PermissionError("Permission denied while reading the selected folder.") from error
    except OSError as error:
        raise OSError(f"Could not read the selected folder: {error}") from error

    with scandir_ctx as entries:
        for entry in entries:
            if _is_cancelled(cancel_event):
                emit_progress(
                    progress_callback,
                    ProgressEvent(
                        phase=OperationPhase.CANCELLED,
                        completed=len(items),
                        total=None,
                        status="cancelled",
                        message="Folder scan cancelled.",
                    ),
                )
                raise OperationCancelledError(
                    "Folder scan was cancelled.",
                    phase=OperationPhase.SCANNING,
                )

            seen_entries += 1
            try:
                is_junction = getattr(entry, "is_junction", None)
                if entry.is_symlink() or (is_junction is not None and is_junction()):
                    continue
                if not entry.is_file(follow_symlinks=False):
                    continue
                entry_stat = os.lstat(entry.path)
            except OSError:
                # File may have disappeared or become temporarily unreadable.
                continue

            if _is_reparse_or_link_stat(entry_stat) or not stat.S_ISREG(entry_stat.st_mode):
                continue

            entry_name = entry.name
            items.append(
                FileItem(
                    path=Path(entry.path),
                    name=entry_name,
                    category=rules.get_category(entry_name),
                    size_bytes=entry_stat.st_size,
                    source_identity=_identity_from_stat(entry_stat),
                    is_hidden=rules.is_hidden_entry(entry_name, entry_stat),
                )
            )

            if seen_entries % _SCAN_PROGRESS_INTERVAL == 0:
                emit_progress(
                    progress_callback,
                    ProgressEvent(
                        phase=OperationPhase.SCANNING,
                        completed=len(items),
                        total=None,
                        current_file=entry_name,
                        status="in_progress",
                    ),
                )

    items.sort(key=lambda item: _sort_key_for_name(item.name))
    emit_progress(
        progress_callback,
        ProgressEvent(
            phase=OperationPhase.SCANNING,
            completed=len(items),
            total=len(items),
            status="completed",
            message=f"Scanned {len(items)} file(s).",
        ),
    )
    return tuple(items)


def _inspect_category_directory_readonly(
    root: Path,
    category: str,
) -> tuple[Path, str | None, frozenset[str] | None]:
    """
    Inspect ``root / category`` without creating it.

    Returns ``(category_dir, error_message, existing_names)``:
        - ``error_message`` is ``None`` when the directory is safe or absent.
        - ``existing_names`` is a ``frozenset`` of normalized entry names
          when the directory exists and was scanned once via ``os.scandir()``,
          or ``None`` when the directory does not yet exist (or failed inspection).
    """
    category_dir = root / category
    try:
        if safe_fs._is_link_or_junction(category_dir):
            return (
                category_dir,
                f"Refusing to use symbolic-link or junction category directory: {category_dir}",
                None,
            )

        try:
            dir_stat = os.lstat(category_dir)
        except OSError as error:
            if error.errno in (errno.ENOENT, errno.ENOTDIR):
                return (category_dir, None, frozenset())
            return (
                category_dir,
                f"Could not inspect category directory {category_dir}: {error}",
                None,
            )

        if _is_reparse_or_link_stat(dir_stat):
            return (
                category_dir,
                f"Refusing to use symbolic-link or junction category directory: {category_dir}",
                None,
            )

        if not stat.S_ISDIR(dir_stat.st_mode):
            return (category_dir, f"Category path is not a directory: {category_dir}", None)

        with os.scandir(category_dir) as entries:
            existing_names = frozenset(os.path.normcase(entry.name) for entry in entries)
    except OSError as error:
        return (category_dir, f"Could not inspect category directory {category_dir}: {error}", None)

    return (category_dir, None, existing_names)


def create_organization_plan(
    root: PathLike,
    *,
    scanned_files: Iterable[FileItem] | None = None,
    duplicate_strategy: DuplicateStrategy = DuplicateStrategy.RENAME,
    rule_set: rules.CompiledRuleSet | None = None,
    cancel_event: threading.Event | None = None,
    progress_callback: ProgressCallback | None = None,
) -> OrganizationPlan:
    """
    Build an immutable, deterministic OrganizationPlan without modifying disk.

    Enforces the non-recursive contract: every planned source must be an
    immediate top-level child of ``root`` and target a valid category in
    ``rule_set.allowed_categories`` (or ``CATEGORY_ORDER`` when no custom
    ``rule_set`` is supplied). If ``scanned_files`` is provided, no directory
    scan is performed and every caller-supplied source is revalidated on disk.
    """
    if not isinstance(duplicate_strategy, DuplicateStrategy):
        raise TypeError("duplicate_strategy must be a DuplicateStrategy value.")

    if _is_cancelled(cancel_event):
        emit_progress(
            progress_callback,
            ProgressEvent(
                phase=OperationPhase.CANCELLED,
                completed=0,
                total=0,
                status="cancelled",
                message="Organization planning cancelled before starting.",
            ),
        )
        raise OperationCancelledError(
            "Organization planning was cancelled.",
            phase=OperationPhase.PLANNING,
        )

    normalized_root = safe_fs._validate_folder_access(root)
    raw_root_identity = safe_fs._capture_directory_identity(normalized_root)
    root_identity = (
        FolderIdentity(dev=raw_root_identity[0], ino=raw_root_identity[1])
        if raw_root_identity is not None
        else None
    )

    warnings: list[str] = []
    errors: list[str] = []
    entries: list[PlanEntry] = []

    caller_supplied_files = scanned_files is not None
    if scanned_files is None:
        files = scan_folder_items(
            normalized_root,
            cancel_event=cancel_event,
            progress_callback=progress_callback,
        )
    else:
        files = tuple(sorted(scanned_files, key=lambda item: _sort_key_for_name(item.name)))

    total_files = len(files)
    stride = _progress_stride(total_files)
    reserved: set[str] = set()
    category_cache: dict[str, tuple[Path, str | None, frozenset[str] | None]] = {}
    allowed_categories = rule_set.allowed_categories if rule_set is not None else None
    plan_allowed_categories = (
        tuple(sorted(rule_set.allowed_categories)) if rule_set is not None else ()
    )
    plan_rules_fingerprint = (
        rules.compute_rules_fingerprint(rule_set.config) if rule_set is not None else None
    )

    emit_progress(
        progress_callback,
        ProgressEvent(
            phase=OperationPhase.PLANNING,
            completed=0,
            total=total_files,
            status="in_progress",
            message=f"Planning {total_files} file(s).",
        ),
    )

    for index, item in enumerate(files, start=1):
        if _is_cancelled(cancel_event):
            emit_progress(
                progress_callback,
                ProgressEvent(
                    phase=OperationPhase.CANCELLED,
                    completed=index - 1,
                    total=total_files,
                    current_file=item.name,
                    status="cancelled",
                    message="Organization planning cancelled.",
                ),
            )
            raise OperationCancelledError(
                "Organization planning was cancelled.",
                phase=OperationPhase.PLANNING,
            )

        if not safe_fs._is_within_root(item.path, normalized_root):
            reason = f"Source file is outside selected root: {item.path}"
            errors.append(reason)
            entries.append(
                PlanEntry(
                    source=item.path,
                    destination=None,
                    category=item.category,
                    status=PlanStatus.INVALID,
                    size_bytes=item.size_bytes,
                    reason=reason,
                    source_identity=item.source_identity,
                )
            )
            continue

        if not safe_fs._is_same_path(item.path.parent, normalized_root):
            reason = f"Nested source files are not supported: {item.path}"
            errors.append(reason)
            entries.append(
                PlanEntry(
                    source=item.path,
                    destination=None,
                    category=item.category,
                    status=PlanStatus.INVALID,
                    size_bytes=item.size_bytes,
                    reason=reason,
                    source_identity=item.source_identity,
                )
            )
            continue

        matched_rule_id: str | None = None
        matched_rule_name: str | None = None
        match_reason: str | None = None
        matched_rule_type: str | None = None
        matched_rule_priority: int | None = None
        match_outcome: str | None = None
        effective_category = item.category

        if rule_set is not None:
            match = rule_set.evaluate(
                item.name,
                size_bytes=item.size_bytes,
                is_hidden=item.is_hidden,
            )
            matched_rule_id = match.matched_rule_id
            matched_rule_name = match.matched_rule_name
            match_reason = match.reason
            matched_rule_type = match.matched_rule_type
            matched_rule_priority = match.matched_rule_priority
            match_outcome = match.outcome
            effective_category = match.category
            if match.is_excluded or match.is_conflict:
                if match.is_conflict:
                    warnings.append(match.reason)
                entries.append(
                    PlanEntry(
                        source=item.path,
                        destination=None,
                        category=effective_category,
                        status=PlanStatus.SKIPPED,
                        size_bytes=item.size_bytes,
                        reason=match.reason,
                        source_identity=item.source_identity,
                        matched_rule_id=matched_rule_id,
                        matched_rule_name=matched_rule_name,
                        match_reason=match_reason,
                        matched_rule_type=matched_rule_type,
                        matched_rule_priority=matched_rule_priority,
                        match_outcome=match_outcome,
                    )
                )
                if index % stride == 0 or index == total_files:
                    emit_progress(
                        progress_callback,
                        ProgressEvent(
                            phase=OperationPhase.PLANNING,
                            completed=index,
                            total=total_files,
                            current_file=item.name,
                            status="skipped",
                            message=match.reason,
                        ),
                    )
                continue
        else:
            file_ext = rules.get_extension_with_compound(item.name)
            match_outcome = "default_category"
            if effective_category == "Others":
                match_reason = (
                    f"Default fallback (unrecognized extension {file_ext})."
                    if file_ext
                    else "Default fallback (no extension)."
                )
            else:
                match_reason = f"Default extension rule ({file_ext})."

        category_name_error = validate_category_name(
            effective_category,
            allowed_categories=allowed_categories,
        )
        if category_name_error is not None:
            errors.append(category_name_error)
            entries.append(
                PlanEntry(
                    source=item.path,
                    destination=None,
                    category=effective_category,
                    status=PlanStatus.INVALID,
                    size_bytes=item.size_bytes,
                    reason=category_name_error,
                    source_identity=item.source_identity,
                    matched_rule_id=matched_rule_id,
                    matched_rule_name=matched_rule_name,
                    match_reason=match_reason,
                    matched_rule_type=matched_rule_type,
                    matched_rule_priority=matched_rule_priority,
                    match_outcome=match_outcome,
                )
            )
            continue

        if not is_single_name_component(item.name):
            reason = f"Invalid source filename: {item.name!r}"
            errors.append(reason)
            entries.append(
                PlanEntry(
                    source=item.path,
                    destination=None,
                    category=item.category,
                    status=PlanStatus.INVALID,
                    size_bytes=item.size_bytes,
                    reason=reason,
                    source_identity=item.source_identity,
                )
            )
            continue

        # Freshly scanned items were already validated via os.lstat() in this
        # call; caller-supplied FileItem collections are always revalidated.
        if caller_supplied_files:
            try:
                is_link = safe_fs._is_link_or_junction(item.path)
                is_regular = False if is_link else item.path.is_file()
            except OSError as error:
                reason = f"Could not inspect source file {item.path}: {error}"
                warnings.append(reason)
                entries.append(
                    PlanEntry(
                        source=item.path,
                        destination=None,
                        category=item.category,
                        status=PlanStatus.SKIPPED,
                        size_bytes=item.size_bytes,
                        reason=reason,
                        source_identity=item.source_identity,
                    )
                )
                continue

            if is_link or not is_regular:
                reason = f"Source entry is not a safe regular file: {item.path}"
                warnings.append(reason)
                entries.append(
                    PlanEntry(
                        source=item.path,
                        destination=None,
                        category=item.category,
                        status=PlanStatus.SKIPPED,
                        size_bytes=item.size_bytes,
                        reason=reason,
                        source_identity=item.source_identity,
                    )
                )
                continue

        if item.source_identity is None:
            reason = f"Source identity metadata is unavailable: {item.path}"
            warnings.append(reason)
            entries.append(
                PlanEntry(
                    source=item.path,
                    destination=None,
                    category=item.category,
                    status=PlanStatus.SKIPPED,
                    size_bytes=item.size_bytes,
                    reason=reason,
                    source_identity=None,
                )
            )
            continue

        if effective_category not in category_cache:
            category_cache[effective_category] = _inspect_category_directory_readonly(
                normalized_root,
                effective_category,
            )

        category_dir, category_error, existing_names = category_cache[effective_category]
        if category_error is not None:
            errors.append(category_error)
            entries.append(
                PlanEntry(
                    source=item.path,
                    destination=None,
                    category=effective_category,
                    status=PlanStatus.INVALID,
                    size_bytes=item.size_bytes,
                    reason=category_error,
                    source_identity=item.source_identity,
                    matched_rule_id=matched_rule_id,
                    matched_rule_name=matched_rule_name,
                    match_reason=match_reason,
                    matched_rule_type=matched_rule_type,
                    matched_rule_priority=matched_rule_priority,
                    match_outcome=match_outcome,
                )
            )
            continue

        preferred = category_dir / item.name
        preferred_key = _reserve_key(preferred)
        try:
            if existing_names is not None:
                preferred_exists = (
                    preferred_key in reserved or os.path.normcase(item.name) in existing_names
                )
            else:
                preferred_exists = preferred_key in reserved or safe_fs._entry_exists_strict(
                    preferred
                )

            if preferred_exists:
                if duplicate_strategy is DuplicateStrategy.SKIP:
                    reason = f"Destination exists; skipped by duplicate policy: {preferred.name}."
                    entries.append(
                        PlanEntry(
                            source=item.path,
                            destination=None,
                            category=effective_category,
                            status=PlanStatus.SKIPPED,
                            size_bytes=item.size_bytes,
                            original_destination=preferred,
                            collision=False,
                            reason=reason,
                            source_identity=item.source_identity,
                            matched_rule_id=matched_rule_id,
                            matched_rule_name=matched_rule_name,
                            match_reason=match_reason,
                            matched_rule_type=matched_rule_type,
                            matched_rule_priority=matched_rule_priority,
                            match_outcome=match_outcome,
                        )
                    )
                    if index % stride == 0 or index == total_files:
                        emit_progress(
                            progress_callback,
                            ProgressEvent(
                                phase=OperationPhase.PLANNING,
                                completed=index,
                                total=total_files,
                                current_file=item.name,
                                status="skipped",
                                message=reason,
                            ),
                        )
                    continue

                target = build_unique_destination(
                    category_dir,
                    item.name,
                    reserved,
                    existing_names=existing_names,
                )
                collision = True
                status = PlanStatus.RENAMED
                reason = f"Destination exists; planned safe rename to {target.name}."
            else:
                target = preferred
                collision = False
                status = PlanStatus.READY
                reason = None
        except OSError as error:
            err_msg = f"Could not plan destination for {item.path}: {error}"
            errors.append(err_msg)
            entries.append(
                PlanEntry(
                    source=item.path,
                    destination=None,
                    category=effective_category,
                    status=PlanStatus.INVALID,
                    size_bytes=item.size_bytes,
                    reason=err_msg,
                    source_identity=item.source_identity,
                    matched_rule_id=matched_rule_id,
                    matched_rule_name=matched_rule_name,
                    match_reason=match_reason,
                    matched_rule_type=matched_rule_type,
                    matched_rule_priority=matched_rule_priority,
                    match_outcome=match_outcome,
                )
            )
            continue

        reserved.add(_reserve_key(target))
        entries.append(
            PlanEntry(
                source=item.path,
                destination=target,
                category=effective_category,
                status=status,
                size_bytes=item.size_bytes,
                original_destination=preferred,
                collision=collision,
                reason=reason,
                source_identity=item.source_identity,
                matched_rule_id=matched_rule_id,
                matched_rule_name=matched_rule_name,
                match_reason=match_reason,
                matched_rule_type=matched_rule_type,
                matched_rule_priority=matched_rule_priority,
                match_outcome=match_outcome,
            )
        )

        if index % stride == 0 or index == total_files:
            emit_progress(
                progress_callback,
                ProgressEvent(
                    phase=OperationPhase.PLANNING,
                    completed=index,
                    total=total_files,
                    current_file=item.name,
                    status=status.value,
                ),
            )

    plan = OrganizationPlan(
        root=normalized_root,
        scanned_files=files,
        entries=tuple(entries),
        warnings=tuple(warnings),
        errors=tuple(errors),
        duplicate_strategy=duplicate_strategy,
        root_identity=root_identity,
        allowed_categories=plan_allowed_categories,
        rules_fingerprint=plan_rules_fingerprint,
    )
    emit_progress(
        progress_callback,
        ProgressEvent(
            phase=OperationPhase.COMPLETED,
            completed=total_files,
            total=total_files,
            status="completed",
            message=f"Planned {len(plan.actionable_entries)} file move(s).",
        ),
    )
    return plan


__all__ = [
    "build_unique_destination",
    "create_organization_plan",
    "get_files",
    "is_single_name_component",
    "scan_folder_items",
    "validate_category_name",
]
