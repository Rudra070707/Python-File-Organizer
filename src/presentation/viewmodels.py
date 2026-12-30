"""Pure, Tkinter-free view models and formatters for the v2.0 presentation layer."""

from __future__ import annotations

import errno
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

if __package__ and "." in __package__:
    from ..core.analytics import (
        AnalyticsResult,
        CategoryBreakdown,
        ExtensionBreakdown,
        LargestFileEntry,
    )
    from ..core.constants import CATEGORY_ORDER, COMPOUND_EXTENSIONS, FILE_CATEGORIES
    from ..core.duplicates import (
        DuplicateGroup,
        DuplicateScanResult,
    )
    from ..core.models import (
        OperationPhase,
        OrganizationPlan,
        PlanEntry,
        PlanStatus,
        ProgressEvent,
    )
    from ..core.profiles import (
        ActiveProfileState,
        ActiveProfileStatus,
        OrganizationProfile,
    )
    from ..core.rules import (
        RuleAction,
        RuleConfig,
        RuleEvaluationTrace,
        RuleType,
        get_extension_with_compound,
    )
    from ..services.history_service import (
        HistoryOperationStatus,
        OperationRecord,
        RecoveryReport,
        UndoResult,
        UndoStatus,
    )
else:
    from core.analytics import (
        AnalyticsResult,
        CategoryBreakdown,
        ExtensionBreakdown,
        LargestFileEntry,
    )
    from core.constants import CATEGORY_ORDER, COMPOUND_EXTENSIONS, FILE_CATEGORIES
    from core.duplicates import (
        DuplicateGroup,
        DuplicateScanResult,
    )
    from core.models import (
        OperationPhase,
        OrganizationPlan,
        PlanEntry,
        PlanStatus,
        ProgressEvent,
    )
    from core.profiles import (
        ActiveProfileState,
        ActiveProfileStatus,
        OrganizationProfile,
    )
    from core.rules import (
        RuleAction,
        RuleConfig,
        RuleEvaluationTrace,
        RuleType,
        get_extension_with_compound,
    )
    from services.history_service import (
        HistoryOperationStatus,
        OperationRecord,
        RecoveryReport,
        UndoResult,
        UndoStatus,
    )


@dataclass(frozen=True)
class StartupRecoveryState:
    """Explicit startup recovery outcome held by the application shell."""

    status: str  # "ok", "recovered", "unresolved", "error"
    message: str
    report: RecoveryReport | None = None
    error: Exception | None = None

    @property
    def is_blocked(self) -> bool:
        """Return True when history/Undo must stay blocked for safety."""
        return self.status in ("unresolved", "error")


@dataclass(frozen=True)
class PlanRowView:
    """Formatted row for the Organize preview Treeview."""

    source_name: str
    category: str
    destination_display: str
    status_label: str
    status_key: str
    size_display: str
    detail: str
    extension_display: str = "—"
    rule_display: str = "Built-in"
    rule_type_display: str = "—"
    priority_display: str = "—"
    outcome_key: str = "default_category"


@dataclass(frozen=True)
class HistoryRowView:
    """Formatted row for the History Treeview."""

    operation_id: str
    timestamp_display: str
    folder_display: str
    moved_display: str
    status_label: str
    undo_label: str
    can_undo: bool


@dataclass(frozen=True)
class RuleRowView:
    """Formatted read-only row describing one core categorization rule."""

    category: str
    extension_count: int
    extensions_display: str
    notes: str


@dataclass(frozen=True)
class ProfileRowView:
    """Formatted row for the Organization Profiles Treeview."""

    profile_id: str
    active_display: str
    name: str
    rules_count_display: str
    categories_count_display: str
    modified_display: str
    origin_display: str
    is_active: bool
    is_starter: bool
    is_modified: bool = False


@dataclass(frozen=True)
class CustomRuleRowView:
    """Formatted row for a user-defined custom rule in RulesView."""

    rule_id: str
    priority_display: str
    enabled_display: str
    action_display: str
    name: str
    type_display: str
    condition_display: str
    target_display: str
    enabled: bool
    order_display: str = ""
    can_move_up: bool = False
    can_move_down: bool = False
    case_sensitive: bool = False
    description: str = ""


def format_bytes(size: int | None) -> str:
    """Format byte counts concisely for display."""
    if size is None or size < 0:
        return "—"
    if size < 1024:
        return f"{size} B"
    value = float(size)
    for unit in ("KB", "MB", "GB", "TB"):
        value /= 1024.0
        if value < 1024.0:
            return f"{value:.1f} {unit}"
    return f"{value:.1f} PB"


def format_timestamp(iso_str: str | None) -> str:
    """Format an ISO-8601 timestamp into readable local date/time."""
    if not iso_str:
        return "—"
    try:
        dt = datetime.fromisoformat(iso_str)
        if dt.tzinfo is not None:
            dt = dt.astimezone()
        return dt.strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:
        return iso_str


def _entry_outcome_key(entry: PlanEntry) -> str:
    if entry.status is PlanStatus.INVALID:
        return "invalid"
    if entry.match_outcome == "excluded":
        return "excluded"
    if entry.match_outcome == "conflict":
        return "conflict"
    if entry.status is PlanStatus.RENAMED:
        return "duplicate_rename"
    if entry.status is PlanStatus.SKIPPED and entry.original_destination is not None:
        return "duplicate_skip"
    if entry.match_outcome == "custom_include":
        return "custom_include"
    return "default_category"


def _entry_status_label(entry: PlanEntry) -> str:
    if entry.status is PlanStatus.READY:
        return "Ready"
    if entry.status is PlanStatus.RENAMED:
        return "Rename"
    if entry.status is PlanStatus.SKIPPED:
        if entry.match_outcome == "excluded":
            return "Excluded"
        if entry.match_outcome == "conflict":
            return "Conflict"
        return "Skipped"
    return "Invalid"


def _entry_rule_display(entry: PlanEntry) -> str:
    if entry.match_outcome == "excluded":
        return f"Exclude: {entry.matched_rule_name or 'Rule'}"
    if entry.match_outcome == "conflict":
        return "Conflict"
    if entry.match_outcome == "custom_include":
        return f"Include: {entry.matched_rule_name or 'Rule'}"
    return "Built-in fallback"


def format_plan_rows(plan: OrganizationPlan) -> tuple[PlanRowView, ...]:
    """Convert an ``OrganizationPlan`` into formatted preview rows."""
    rows: list[PlanRowView] = []
    for entry in plan.entries:
        if entry.destination is not None:
            try:
                rel = entry.destination.relative_to(plan.root)
                dest_display = str(rel)
            except ValueError:
                dest_display = str(entry.destination)
        else:
            dest_display = "—"

        detail = entry.reason or entry.match_reason or ""
        if entry.reason and entry.match_reason and entry.match_reason not in entry.reason:
            detail = f"{entry.match_reason} {entry.reason}"
        rule_type_label = (
            _RULE_TYPE_LABELS_BY_VALUE.get(entry.matched_rule_type, entry.matched_rule_type)
            if entry.matched_rule_type
            else "—"
        )
        priority_label = (
            str(entry.matched_rule_priority) if entry.matched_rule_priority is not None else "—"
        )
        rows.append(
            PlanRowView(
                source_name=entry.source.name,
                category=entry.category,
                destination_display=dest_display,
                status_label=_entry_status_label(entry),
                status_key=entry.status.value,
                size_display=format_bytes(entry.size_bytes),
                detail=detail,
                extension_display=get_extension_with_compound(entry.source.name) or "—",
                rule_display=_entry_rule_display(entry),
                rule_type_display=rule_type_label,
                priority_display=priority_label,
                outcome_key=_entry_outcome_key(entry),
            )
        )
    return tuple(rows)


def format_plan_entry_details(entry: PlanEntry, *, root: Path) -> str:
    """Format a complete human-readable explanation for one preview entry."""
    outcome_labels = {
        "custom_include": "Custom include rule matched",
        "excluded": "Excluded by custom rule",
        "conflict": "Conflicting custom rules (file skipped)",
        "default_category": "Built-in extension categorization (fallback)",
        "duplicate_rename": "Duplicate detected — safe rename planned",
        "duplicate_skip": "Duplicate detected — skipped by policy",
        "invalid": "Invalid entry (cannot be organized safely)",
    }
    outcome_key = _entry_outcome_key(entry)
    lines = [
        f"File name:     {entry.source.name}",
        f"Source path:   {entry.source}",
        f"File size:     {format_bytes(entry.size_bytes)}",
        f"Status:        {_entry_status_label(entry)}",
        f"Outcome:       {outcome_labels.get(outcome_key, outcome_key)}",
        f"Category:      {entry.category}",
    ]
    if entry.destination is not None:
        try:
            rel_dest = str(entry.destination.relative_to(root))
        except ValueError:
            rel_dest = str(entry.destination)
        lines.append(f"Destination:   {rel_dest}")
    if entry.original_destination is not None and entry.collision:
        lines.append(f"Original name: {entry.original_destination.name} (already exists)")
    elif entry.original_destination is not None and entry.status is PlanStatus.SKIPPED:
        lines.append(f"Existing path: {entry.original_destination.name} (already exists)")

    lines.append("")
    lines.append("Rule Evaluation:")
    if entry.matched_rule_name or entry.matched_rule_id:
        lines.append(f"  Matched rule: {entry.matched_rule_name or '—'}")
        if entry.matched_rule_type:
            type_label = _RULE_TYPE_LABELS_BY_VALUE.get(
                entry.matched_rule_type, entry.matched_rule_type
            )
            lines.append(f"  Rule type:    {type_label}")
        if entry.matched_rule_priority is not None:
            lines.append(f"  Priority:     {entry.matched_rule_priority} (lower runs first)")
        if entry.matched_rule_id:
            lines.append(f"  Rule ID:      {entry.matched_rule_id}")
    else:
        lines.append("  No custom rule matched; built-in default categorization was used.")

    if entry.match_reason:
        lines.append("")
        lines.append("Match Explanation:")
        lines.append(f"  {entry.match_reason}")
    if entry.reason and entry.reason != entry.match_reason:
        lines.append("")
        lines.append("Action / Duplicate Decision:")
        lines.append(f"  {entry.reason}")
    return "\n".join(lines)


def format_plan_summary(plan: OrganizationPlan, *, dry_run: bool = False) -> str:
    """Summarize planned operations clearly, distinguishing Dry Run."""
    prefix = "Dry Run (no files modified): " if dry_run else ""
    parts = [
        f"{len(plan.actionable_entries)} ready to move",
    ]
    if plan.renamed_count:
        parts.append(f"{plan.renamed_count} renamed")
    if plan.skipped_count:
        parts.append(f"{plan.skipped_count} skipped")
    if plan.invalid_count:
        parts.append(f"{plan.invalid_count} invalid")
    parts.append(format_bytes(plan.total_bytes))
    return prefix + "  •  ".join(parts)


def _parse_sort_timestamp(iso_str: str | None) -> float | None:
    if not iso_str:
        return None
    try:
        dt = datetime.fromisoformat(iso_str)
        return dt.timestamp()
    except ValueError:
        return None


def _stable_sort_with_missing_last(
    items: list,
    key_fn,
    *,
    descending: bool,
) -> list:
    """Sort stably placing items whose key is ``None`` strictly last in both directions."""
    present = []
    missing = []
    for item in items:
        key = key_fn(item)
        if key is None:
            missing.append(item)
        else:
            present.append((key, item))
    present.sort(key=lambda pair: pair[0], reverse=descending)
    return [item for _key, item in present] + missing


def preview_entry_matches_filter(
    row: PlanRowView,
    entry: PlanEntry,
    *,
    search_query: str = "",
    status_filter: str = "all",
    category_filter: str = "all",
) -> bool:
    """Return True when a preview entry satisfies search, status, and category filters."""
    if status_filter != "all":
        if status_filter == "included":
            if row.status_key not in ("ready", "renamed"):
                return False
        elif status_filter == "ready":
            if entry.status is not PlanStatus.READY:
                return False
        elif status_filter == "renamed":
            if entry.status is not PlanStatus.RENAMED:
                return False
        elif status_filter == "skipped":
            if entry.status is not PlanStatus.SKIPPED:
                return False
        elif status_filter == "duplicates":
            if row.outcome_key not in ("duplicate_rename", "duplicate_skip"):
                return False
        elif status_filter == "conflict_invalid":
            if row.outcome_key not in ("conflict", "invalid"):
                return False
        elif row.outcome_key != status_filter:
            return False

    if category_filter != "all" and entry.category.casefold() != category_filter.casefold():
        return False

    q = search_query.strip().casefold()
    if not q:
        return True

    ext = get_extension_with_compound(entry.source.name).casefold()
    haystack = (
        entry.source.name.casefold(),
        ext,
        entry.category.casefold(),
        row.destination_display.casefold(),
        (entry.matched_rule_name or "").casefold(),
        row.rule_display.casefold(),
        (entry.match_reason or "").casefold(),
        (entry.reason or "").casefold(),
        row.status_label.casefold(),
    )
    return any(q in field for field in haystack)


def filter_and_sort_preview_items(
    items: tuple[tuple[str, PlanRowView, PlanEntry], ...],
    *,
    search_query: str = "",
    status_filter: str = "all",
    category_filter: str = "all",
    sort_column: str | None = None,
    sort_descending: bool = False,
) -> tuple[tuple[str, PlanRowView, PlanEntry], ...]:
    """
    Pure, non-mutating filter & stable sort for preview rows.

    Preserves original plan ordering when ``sort_column is None``.
    """
    filtered = [
        item
        for item in items
        if preview_entry_matches_filter(
            item[1],
            item[2],
            search_query=search_query,
            status_filter=status_filter,
            category_filter=category_filter,
        )
    ]
    if sort_column is None:
        return tuple(filtered)

    def _key(item: tuple[str, PlanRowView, PlanEntry]):
        _iid, row, entry = item
        if sort_column == "file":
            return entry.source.name.casefold()
        if sort_column == "ext":
            ext = get_extension_with_compound(entry.source.name)
            return ext.casefold() if ext else None
        if sort_column == "category":
            return entry.category.casefold() if entry.category else None
        if sort_column == "destination":
            return row.destination_display.casefold() if entry.destination is not None else None
        if sort_column == "rule":
            return (entry.matched_rule_name or row.rule_display).casefold()
        if sort_column == "status":
            return row.status_label.casefold()
        if sort_column == "size":
            return entry.size_bytes
        return None

    return tuple(_stable_sort_with_missing_last(filtered, _key, descending=sort_descending))


def format_history_row(
    record: OperationRecord,
    *,
    platform_undo_supported: bool,
) -> HistoryRowView:
    """Format one persisted ``OperationRecord`` into a ``HistoryRowView``."""
    undo_labels = {
        UndoStatus.NOT_UNDONE: "Available",
        UndoStatus.PARTIALLY_UNDONE: "Partial",
        UndoStatus.UNDONE: "Undone",
        UndoStatus.NOT_UNDOABLE: "Not undoable",
    }
    can_undo = platform_undo_supported and record.can_undo
    if not platform_undo_supported and record.undo_status in (
        UndoStatus.NOT_UNDONE,
        UndoStatus.PARTIALLY_UNDONE,
    ):
        undo_label = "Unsupported (POSIX)"
    else:
        undo_label = undo_labels.get(record.undo_status, record.undo_status.value)

    folder_name = Path(record.root_folder).name or record.root_folder
    status_label = record.status.value.capitalize()
    if record.operation_type == "duplicate_quarantine":
        status_label = "Quarantine" if record.status.value == "completed" else f"Q: {status_label}"
    return HistoryRowView(
        operation_id=record.operation_id,
        timestamp_display=format_timestamp(record.timestamp),
        folder_display=folder_name,
        moved_display=str(len(record.moves)),
        status_label=status_label,
        undo_label=undo_label,
        can_undo=can_undo,
    )


def format_history_rows(
    records: tuple[OperationRecord, ...],
    *,
    platform_undo_supported: bool,
) -> tuple[HistoryRowView, ...]:
    """Format persisted ``OperationRecord`` entries newest-first."""
    return tuple(
        format_history_row(record, platform_undo_supported=platform_undo_supported)
        for record in reversed(records)
    )


def history_record_matches_filter(
    row: HistoryRowView,
    record: OperationRecord,
    *,
    platform_undo_supported: bool,
    search_query: str = "",
    status_filter: str = "all",
) -> bool:
    """Return True when a history record matches search and filter criteria."""
    if status_filter != "all":
        if status_filter == "completed":
            if record.status is not HistoryOperationStatus.COMPLETED:
                return False
        elif status_filter == "partial":
            if record.status is not HistoryOperationStatus.PARTIAL:
                return False
        elif status_filter == "cancelled":
            if record.status is not HistoryOperationStatus.CANCELLED:
                return False
        elif status_filter == "failed":
            if record.status is not HistoryOperationStatus.FAILED:
                return False
        elif status_filter == "undoable":
            if not (platform_undo_supported and record.can_undo):
                return False
        elif status_filter == "undone":
            if record.undo_status is not UndoStatus.UNDONE:
                return False
        elif status_filter == "partially_undone":
            if record.undo_status is not UndoStatus.PARTIALLY_UNDONE:
                return False
        elif status_filter == "not_undoable" and record.undo_status is not UndoStatus.NOT_UNDOABLE:
            return False

    q = search_query.strip().casefold()
    if not q:
        return True

    haystack = (
        record.operation_id.casefold(),
        record.root_folder.casefold(),
        row.folder_display.casefold(),
        record.status.value.casefold(),
        record.timestamp.casefold(),
        row.timestamp_display.casefold(),
        str(len(record.moves)),
        record.undo_status.value.casefold(),
        row.undo_label.casefold(),
        (record.failed_message or "").casefold(),
    )
    return any(q in field for field in haystack)


def filter_and_sort_history_items(
    records: tuple[OperationRecord, ...],
    *,
    platform_undo_supported: bool,
    search_query: str = "",
    status_filter: str = "all",
    sort_column: str | None = None,
    sort_descending: bool = False,
) -> tuple[tuple[HistoryRowView, OperationRecord], ...]:
    """
    Pure, non-mutating search, filter & stable sort for history records.

    Preserves newest-first display when ``sort_column is None``.
    Always keeps each row paired with its original ``OperationRecord`` and
    stable ``operation_id``.
    """
    pairs = [
        (format_history_row(rec, platform_undo_supported=platform_undo_supported), rec)
        for rec in reversed(records)
    ]
    filtered = [
        (row, rec)
        for row, rec in pairs
        if history_record_matches_filter(
            row,
            rec,
            platform_undo_supported=platform_undo_supported,
            search_query=search_query,
            status_filter=status_filter,
        )
    ]
    if sort_column is None:
        return tuple(filtered)

    def _key(item: tuple[HistoryRowView, OperationRecord]):
        row, rec = item
        if sort_column == "timestamp":
            return _parse_sort_timestamp(rec.timestamp)
        if sort_column == "operation_id":
            return rec.operation_id.casefold()
        if sort_column == "folder":
            return row.folder_display.casefold()
        if sort_column == "moved":
            return len(rec.moves)
        if sort_column == "status":
            return rec.status.value.casefold()
        if sort_column == "undo":
            return row.undo_label.casefold()
        return None

    return tuple(_stable_sort_with_missing_last(filtered, _key, descending=sort_descending))


def format_operation_details(record: OperationRecord) -> str:
    """Format detailed text for an operation details dialog."""
    op_type_label = (
        "Duplicate Quarantine"
        if record.operation_type == "duplicate_quarantine"
        else "Folder Organization"
    )
    lines = [
        f"Operation type: {op_type_label}",
        f"Operation ID:   {record.operation_id}",
        f"Timestamp:      {format_timestamp(record.timestamp)}",
        f"Source folder:  {record.root_folder}",
        f"Status:         {record.status.value.capitalize()}",
        f"Undo status:    {record.undo_status.value.replace('_', ' ').capitalize()}",
        f"Moved files:    {len(record.moves)}",
        f"Skipped files:  {len(record.skipped_files)}",
        f"Rolled back:    {record.rolled_back_count}",
    ]
    if record.quarantine_root:
        lines.append(f"Quarantine dir: {record.quarantine_root}")
    if record.undo_timestamp:
        lines.append(f"Last Undo:      {format_timestamp(record.undo_timestamp)}")
    if record.failed_message:
        lines.append(f"Message:        {record.failed_message}")

    if record.operation_type == "duplicate_quarantine" and record.moves:
        groups = sorted({m.group_id for m in record.moves if m.group_id})
        total_bytes = sum(m.size_bytes or 0 for m in record.moves)
        lines.append(f"Groups moved:   {len(groups)} ({', '.join(groups)})")
        lines.append(f"Logical bytes:  {format_bytes(total_bytes)} ({total_bytes:,} bytes)")

    if record.moves:
        lines.append("")
        lines.append("Completed Moves:")
        for move in record.moves:
            state = (
                "undone"
                if move.undone
                else (
                    "quarantined"
                    if record.operation_type == "duplicate_quarantine"
                    else "organized"
                )
            )
            if record.operation_type == "duplicate_quarantine":
                lines.append(f"  - [{state}] {Path(move.source).name}")
                if move.group_id:
                    lines.append(f"      Group:  {move.group_id}")
                if move.sha256:
                    lines.append(f"      SHA256: {move.sha256}")
                if move.size_bytes is not None:
                    lines.append(f"      Size:   {move.size_bytes:,} bytes")
                lines.append(f"      From:   {move.source}")
                lines.append(f"      To:     {move.destination}")
            else:
                lines.append(
                    f"  - [{state}] {Path(move.source).name} -> "
                    f"{move.category}/{Path(move.destination).name}"
                )
            if move.undo_reason:
                lines.append(f"      Note:   {move.undo_reason}")

    if record.skipped_files:
        lines.append("")
        lines.append("Skipped Files:")
        for skipped in record.skipped_files:
            lines.append(f"  - {Path(skipped).name}")

    return "\n".join(lines)


def format_rules_rows() -> tuple[RuleRowView, ...]:
    """Read-only view of the core categorization rules (zero duplication)."""
    rows: list[RuleRowView] = []
    compound_sorted = sorted(COMPOUND_EXTENSIONS)
    for category in CATEGORY_ORDER:
        if category == "Others":
            rows.append(
                RuleRowView(
                    category=category,
                    extension_count=0,
                    extensions_display="All other file extensions and extensionless files",
                    notes="Fallback category",
                )
            )
            continue

        exts = sorted(FILE_CATEGORIES.get(category, set()))
        notes = ""
        if category == "Archives":
            notes = f"Compound extensions prioritized: {', '.join(compound_sorted)}"
        rows.append(
            RuleRowView(
                category=category,
                extension_count=len(exts),
                extensions_display=", ".join(exts),
                notes=notes,
            )
        )
    return tuple(rows)


_RULE_TYPE_LABELS: dict[RuleType, str] = {
    RuleType.EXTENSION: "Extension",
    RuleType.FILENAME_EXACT: "Exact Name",
    RuleType.FILENAME_CONTAINS: "Contains",
    RuleType.FILENAME_GLOB: "Glob Pattern",
    RuleType.HIDDEN_FILE: "Hidden File",
    RuleType.SIZE_RANGE: "Size Range",
}
_RULE_TYPE_LABELS_BY_VALUE: dict[str, str] = {k.value: v for k, v in _RULE_TYPE_LABELS.items()}


def format_custom_rules_rows(rules: tuple[RuleConfig, ...]) -> tuple[CustomRuleRowView, ...]:
    """Format custom rules in deterministic evaluation order."""
    ordered = sorted(
        rules,
        key=lambda r: (0 if r.action is RuleAction.EXCLUDE else 1, r.priority, r.rule_id),
    )
    excludes = [r for r in ordered if r.action is RuleAction.EXCLUDE]
    includes = [r for r in ordered if r.action is RuleAction.INCLUDE]
    group_pos: dict[str, tuple[str, bool, bool]] = {}
    for prefix, grp in (("E", excludes), ("I", includes)):
        total = len(grp)
        for idx, r in enumerate(grp):
            group_pos[r.rule_id] = (f"{prefix}{idx + 1}", idx > 0, idx < total - 1)

    rows: list[CustomRuleRowView] = []
    for rule in ordered:
        action_label = "Exclude" if rule.action is RuleAction.EXCLUDE else "Include"
        target_label = (
            "Skip file" if rule.action is RuleAction.EXCLUDE else (rule.target_category or "")
        )
        order_label, can_up, can_down = group_pos[rule.rule_id]
        rows.append(
            CustomRuleRowView(
                rule_id=rule.rule_id,
                priority_display=str(rule.priority),
                enabled_display="Yes" if rule.enabled else "No",
                action_display=action_label,
                name=rule.name,
                type_display=_RULE_TYPE_LABELS.get(rule.rule_type, rule.rule_type.value),
                condition_display=rule.condition_summary(),
                target_display=target_label,
                enabled=rule.enabled,
                order_display=order_label,
                can_move_up=can_up,
                can_move_down=can_down,
                case_sensitive=rule.case_sensitive,
                description=rule.description,
            )
        )
    return tuple(rows)


def _format_size_bounds_text(rule: RuleConfig) -> str:
    if rule.min_size_bytes is None and rule.max_size_bytes is None:
        return "None"
    parts: list[str] = []
    if rule.min_size_bytes is not None:
        parts.append(f">= {format_bytes(rule.min_size_bytes)} ({rule.min_size_bytes} B)")
    if rule.max_size_bytes is not None:
        parts.append(f"<= {format_bytes(rule.max_size_bytes)} ({rule.max_size_bytes} B)")
    return " and ".join(parts)


def format_rule_details(
    rule: RuleConfig,
    *,
    all_rules: tuple[RuleConfig, ...] = (),
) -> str:
    """Format complete unwrapped configuration and explanation for one rule."""
    action_label = "Exclude (skip file)" if rule.action is RuleAction.EXCLUDE else "Include"
    type_label = _RULE_TYPE_LABELS.get(rule.rule_type, rule.rule_type.value)
    group = sorted(
        (r for r in all_rules if r.action is rule.action),
        key=lambda r: (r.priority, r.rule_id),
    )
    pos_text = ""
    if group:
        idx = next((i for i, r in enumerate(group) if r.rule_id == rule.rule_id), None)
        if idx is not None:
            grp_name = "Exclude" if rule.action is RuleAction.EXCLUDE else "Include"
            pos_text = f" (#{idx + 1} of {len(group)} in {grp_name} group)"

    lines = [
        f"Name:       {rule.name}",
        f"Rule ID:    {rule.rule_id}",
        f"Status:     {'Enabled' if rule.enabled else 'Disabled (ignored during organization)'}",
        f"Action:     {action_label}",
        f"Priority:   {rule.priority}{pos_text}  [lower runs first]",
        f"Type:       {type_label}",
    ]
    if rule.pattern is not None:
        lines.append(f"Pattern:    {rule.pattern}")
        lines.append(
            f"Case mode:  {'Case-sensitive' if rule.case_sensitive else 'Case-insensitive'}"
        )
    else:
        lines.append("Pattern:    (not applicable)")
    if rule.action is RuleAction.INCLUDE:
        lines.append(f"Target:     {rule.target_category or '—'}")
    lines.append(f"Size filter: {_format_size_bounds_text(rule)}")
    lines.append(f"Condition:  {rule.condition_summary()}")
    if rule.description:
        lines.append("")
        lines.append("Description:")
        lines.append(f"  {rule.description}")

    lines.append("")
    lines.append("How this rule works:")
    if rule.action is RuleAction.EXCLUDE:
        lines.append(
            "  All enabled Exclude rules run before any Include rules. "
            "When a file matches this rule, it is skipped and stays in the source folder."
        )
    else:
        lines.append(
            f"  Include rules run after exclusions in ascending priority order. "
            f"When this rule wins, matching files are routed to '{rule.target_category}'."
        )
        ties = [
            r
            for r in group
            if r.enabled
            and r.rule_id != rule.rule_id
            and r.priority == rule.priority
            and r.target_category != rule.target_category
        ]
        if ties and rule.enabled:
            other_names = ", ".join(f"'{r.name}' -> {r.target_category}" for r in ties)
            lines.append(
                f"  Note: same-priority include rule(s) target different categories "
                f"({other_names}). If a file matches both, it is skipped as a conflict."
            )
    if not rule.enabled:
        lines.append(
            "  Because this rule is currently Disabled, it will not affect previews or moves."
        )
    return "\n".join(lines)


def format_rule_test_trace(
    trace: RuleEvaluationTrace,
    *,
    selected_rule: RuleConfig | None = None,
) -> str:
    """
    Format interactive rule-testing output clearly separating the selected
    rule's result from the final result across all active rules.
    """
    size_text = format_bytes(trace.size_bytes) if trace.size_bytes is not None else "not provided"
    lines = [
        f"Sample file: {trace.filename}   |   Size: {size_text}   |   Hidden: {'Yes' if trace.is_hidden else 'No'}",
        "",
    ]

    if selected_rule is not None and trace.selected_rule_detail is not None:
        sd = trace.selected_rule_detail
        status = "MATCHES" if sd.matched else "DOES NOT MATCH"
        if not sd.enabled:
            status = f"{status} (RULE DISABLED — INACTIVE)"
        action_text = (
            "Exclude (skip file)"
            if sd.action is RuleAction.EXCLUDE
            else f"Include -> {sd.target_category}"
        )
        lines.extend(
            [
                f"[Selected Rule] '{sd.rule_name}': {status}",
                f"  Action / State: {action_text}  |  {'Enabled' if sd.enabled else 'Disabled'}  |  Priority {sd.priority}",
                f"  Condition:      {sd.condition_summary}",
                f"  Evaluation:     {sd.explanation}",
            ]
        )
        if sd.enabled and sd.matched:
            if sd.affects_final_result and not sd.shadowed_by:
                lines.append("  Outcome impact: This rule determines the final result.")
            elif sd.shadowed_by:
                lines.append(f"  Outcome impact: Overridden / affected by {sd.shadowed_by}.")
        lines.append("")
    elif selected_rule is None:
        lines.append("[Selected Rule] None selected — showing full rule-set evaluation.")
        lines.append("")

    fr = trace.final_result
    outcome_text = {
        "excluded": "EXCLUDED (file will be skipped)",
        "conflict": "CONFLICT (file will be skipped)",
        "custom_include": f"INCLUDE -> '{fr.category}'",
        "default_category": f"BUILT-IN FALLBACK -> '{fr.category}'",
    }.get(fr.outcome, fr.outcome)
    lines.extend(
        [
            f"[Final Result Across All Rules] {outcome_text}",
            f"  Reason: {fr.reason}",
        ]
    )

    matching_active = [d for d in trace.evaluated_rules if d.enabled and d.matched]
    if matching_active:
        lines.append("")
        lines.append("Active matching rules (in evaluation order):")
        for d in matching_active:
            role = "Exclude" if d.action is RuleAction.EXCLUDE else f"Include->{d.target_category}"
            tag = (
                " [WINNER]"
                if d.affects_final_result
                else (f" [shadowed by {d.shadowed_by}]" if d.shadowed_by else "")
            )
            lines.append(f"  - Pri {d.priority}: '{d.rule_name}' ({role}){tag}")
    return "\n".join(lines)


def format_progress_text(event: ProgressEvent) -> tuple[str, float | None]:
    """Return ``(status_message, percent_or_none_for_indeterminate)``."""
    phase_labels = {
        OperationPhase.SCANNING: "Scanning",
        OperationPhase.PLANNING: "Planning",
        OperationPhase.EXECUTING: "Organizing",
        OperationPhase.ROLLING_BACK: "Rolling back",
        OperationPhase.COMPLETED: "Completed",
        OperationPhase.CANCELLED: "Cancelled",
        OperationPhase.FAILED: "Failed",
    }
    label = phase_labels.get(event.phase, event.phase.value.capitalize())
    if event.total is not None and event.total > 0:
        pct = min(100.0, (event.completed / event.total) * 100.0)
        count_text = f"{event.completed} / {event.total}"
    else:
        pct = None
        count_text = f"{event.completed}" if event.completed else ""

    parts = [label]
    if count_text:
        parts.append(count_text)
    if event.current_file:
        parts.append(event.current_file)
    elif event.message:
        parts.append(event.message)
    return ("  —  ".join(parts), pct)


def format_undo_result(result: UndoResult) -> str:
    """Format a user-facing summary of a persistent Undo attempt."""
    lines = [
        f"Restored files: {len(result.restored_files)}",
        f"Failed/skipped: {len(result.failed_files)}",
        f"Undo status:    {result.undo_status.value.replace('_', ' ').capitalize()}",
        f"History saved:  {'Yes' if result.history_persisted else 'No'}",
    ]
    if result.failed_files:
        lines.append("")
        lines.append("Details for files not restored:")
        for move, reason in result.failed_files[:15]:
            lines.append(f"  - {Path(move.source).name}: {reason}")
        if len(result.failed_files) > 15:
            lines.append(f"  ... and {len(result.failed_files) - 15} more.")
    return "\n".join(lines)


def format_profile_rows(
    profiles: tuple[OrganizationProfile, ...],
    *,
    active_profile_id: str | None,
    active_state: ActiveProfileState | None = None,
) -> tuple[ProfileRowView, ...]:
    """Format saved organization profiles for display in ProfilesView."""
    rows: list[ProfileRowView] = []
    for prof in profiles:
        if active_state is not None:
            is_match = prof.profile_id == active_state.profile_id
            is_active = is_match and active_state.status is ActiveProfileStatus.ACTIVE
            is_modified = is_match and active_state.status is ActiveProfileStatus.MODIFIED
        else:
            is_active = prof.profile_id == active_profile_id
            is_modified = False
        if is_active:
            active_display = "★ Active"
        elif is_modified:
            active_display = "● Modified"
        else:
            active_display = ""
        rows.append(
            ProfileRowView(
                profile_id=prof.profile_id,
                active_display=active_display,
                name=prof.name,
                rules_count_display=str(len(prof.rules_config.rules)),
                categories_count_display=str(len(prof.rules_config.custom_categories)),
                modified_display=format_timestamp(prof.updated_at),
                origin_display="Starter" if prof.is_starter else "Custom",
                is_active=is_active,
                is_starter=prof.is_starter,
                is_modified=is_modified,
            )
        )
    return tuple(rows)


def format_profile_details(
    profile: OrganizationProfile,
    *,
    is_active: bool,
    is_modified: bool = False,
) -> str:
    """Format complete unwrapped metadata and rule summary for one profile."""
    if is_active:
        status_text = "Active (matches current rules)"
    elif is_modified:
        status_text = "Modified (current rules differ from saved profile)"
    else:
        status_text = "Saved (not active)"
    lines = [
        f"Name:         {profile.name}",
        f"Profile ID:   {profile.profile_id}",
        f"Status:       {status_text}",
        f"Origin:       {'Starter example' if profile.is_starter else 'User / imported profile'}",
        f"Created:      {format_timestamp(profile.created_at)}",
        f"Modified:     {format_timestamp(profile.updated_at)}",
        f"Schema ver.:  {profile.schema_version}",
        f"Rules:        {len(profile.rules_config.rules)}",
        f"Categories:   {len(profile.rules_config.custom_categories)}",
    ]
    if profile.rules_config.custom_categories:
        lines.append(f"  Custom:     {', '.join(profile.rules_config.custom_categories)}")
    if profile.description:
        lines.append("")
        lines.append("Description:")
        lines.append(f"  {profile.description}")
    if profile.rules_config.rules:
        enabled_count = sum(1 for r in profile.rules_config.rules if r.enabled)
        exclude_count = sum(1 for r in profile.rules_config.rules if r.action is RuleAction.EXCLUDE)
        include_count = len(profile.rules_config.rules) - exclude_count
        lines.append("")
        lines.append(
            f"Rules summary: {enabled_count} enabled  •  {exclude_count} exclude  •  "
            f"{include_count} include"
        )
        ordered = sorted(
            profile.rules_config.rules,
            key=lambda r: (0 if r.action is RuleAction.EXCLUDE else 1, r.priority, r.rule_id),
        )
        for r in ordered:
            act = "Exclude" if r.action is RuleAction.EXCLUDE else f"Include->{r.target_category}"
            state = "ON" if r.enabled else "OFF"
            lines.append(
                f"  - [{state}] Pri {r.priority}: {r.name} ({act}: {r.condition_summary()})"
            )
    else:
        lines.append("")
        lines.append("Rules summary: No custom rules (uses built-in defaults only).")
    return "\n".join(lines)


def format_percentage(pct: float) -> str:
    """Format a percentage concisely while distinguishing tiny non-zero shares."""
    if pct <= 0.0:
        return "0.0%"
    if pct < 0.1:
        return "<0.1%"
    return f"{pct:.1f}%"


def format_analytics_status_meta(result: AnalyticsResult) -> str:
    """Format scan timestamp, duration, and status concisely for the Analytics header."""
    s = result.summary
    ts = format_timestamp(s.scan_timestamp_iso)
    status_label = {
        "completed": "Completed",
        "partial": f"Partial ({s.inaccessible_entries} err)",
        "cancelled": "Cancelled",
    }.get(s.status.value, s.status.value.capitalize())
    return f"{status_label}  •  {ts}  •  {s.scan_duration_seconds:.2f}s  •  Logical size"


def filter_and_sort_analytics_categories(
    categories: tuple[CategoryBreakdown, ...],
    *,
    sort_column: str | None = None,
    sort_descending: bool = True,
) -> tuple[CategoryBreakdown, ...]:
    """Return categories stably sorted without rescanning or mutating the snapshot."""
    if sort_column == "category":
        return tuple(
            sorted(
                categories,
                key=lambda item: (item.category.casefold(), item.category),
                reverse=sort_descending,
            )
        )
    if sort_column == "files":
        return tuple(
            sorted(
                categories,
                key=lambda item: (item.file_count, item.total_bytes),
                reverse=sort_descending,
            )
        )
    if sort_column == "count_pct":
        return tuple(
            sorted(
                categories,
                key=lambda item: (item.count_percentage, item.file_count),
                reverse=sort_descending,
            )
        )
    if sort_column in ("size", "size_pct", None):
        return tuple(
            sorted(
                categories,
                key=lambda item: (item.total_bytes, item.file_count),
                reverse=sort_descending,
            )
        )
    return categories


def filter_and_sort_analytics_extensions(
    extensions: tuple[ExtensionBreakdown, ...],
    *,
    search_query: str = "",
    sort_column: str | None = None,
    sort_descending: bool = True,
) -> tuple[ExtensionBreakdown, ...]:
    """Filter and stably sort extension breakdowns on the in-memory snapshot."""
    q = search_query.strip().casefold()
    filtered = [ext for ext in extensions if not q or q in ext.extension.casefold()]
    if sort_column == "extension":
        return tuple(
            sorted(
                filtered,
                key=lambda item: (item.extension.casefold(), item.extension),
                reverse=sort_descending,
            )
        )
    if sort_column == "files":
        return tuple(
            sorted(
                filtered,
                key=lambda item: (item.file_count, item.total_bytes),
                reverse=sort_descending,
            )
        )
    if sort_column in ("size", "size_pct", None):
        return tuple(
            sorted(
                filtered,
                key=lambda item: (item.total_bytes, item.file_count),
                reverse=sort_descending,
            )
        )
    return tuple(filtered)


def filter_and_sort_analytics_largest_files(
    files: tuple[LargestFileEntry, ...],
    *,
    search_query: str = "",
    category_filter: str = "all",
    extension_filter: str = "all",
    sort_column: str | None = None,
    sort_descending: bool = True,
) -> tuple[LargestFileEntry, ...]:
    """Filter and stably sort top-N largest files without rescanning."""
    q = search_query.strip().casefold()
    cat_f = category_filter.strip()
    ext_f = extension_filter.strip()
    filtered = [
        item
        for item in files
        if (not q or q in item.filename.casefold() or q in item.category.casefold())
        and (cat_f in ("", "all") or item.category == cat_f)
        and (ext_f in ("", "all") or item.extension == ext_f)
    ]

    if sort_column == "name":
        return tuple(
            sorted(
                filtered,
                key=lambda item: (item.filename.casefold(), item.filename),
                reverse=sort_descending,
            )
        )
    if sort_column == "ext":
        return tuple(
            sorted(
                filtered,
                key=lambda item: (item.extension.casefold(), item.filename.casefold()),
                reverse=sort_descending,
            )
        )
    if sort_column == "category":
        return tuple(
            sorted(
                filtered,
                key=lambda item: (item.category.casefold(), -item.size_bytes),
                reverse=sort_descending,
            )
        )
    if sort_column == "modified":
        return tuple(
            _stable_sort_with_missing_last(
                filtered,
                key_fn=lambda item: item.modified_epoch,
                descending=sort_descending,
            )
        )
    if sort_column in ("size", None):
        return tuple(
            sorted(
                filtered,
                key=lambda item: (item.size_bytes, item.filename.casefold()),
                reverse=sort_descending,
            )
        )
    return tuple(filtered)


@dataclass(frozen=True)
class DuplicateRowView:
    """Formatted table row for one file belonging to a verified duplicate group."""

    iid: str
    group_id: str
    group_index: int
    filename: str
    full_path: str
    location_display: str
    size_bytes: int
    size_display: str
    sha256: str
    sha256_short: str
    modified_display: str
    extension: str
    status_label: str
    is_alias: bool = False
    source_root: str = ""
    relative_path: str = ""
    found_recursively: bool = False


def _compact_location_display(parent_path: Path, *, max_len: int = 30) -> str:
    """Format a directory path so its drive and leaf folder remain visible in narrow tables."""
    full = str(parent_path)
    if len(full) <= max_len:
        return full
    parts = parent_path.parts
    if len(parts) >= 3:
        drive_or_root = parts[0].rstrip("\\/")
        leaf = parts[-1]
        sep = "\\" if "\\" in full else "/"
        short = f"{drive_or_root}{sep}\u2026{sep}{leaf}"
        if len(short) <= max_len or len(parts) == 3:
            return short
    return f"\u2026{full[-(max_len - 1) :]}"


def flatten_duplicate_rows(result: DuplicateScanResult) -> tuple[DuplicateRowView, ...]:
    """Flatten duplicate groups (and their hard-link aliases) into deterministic rows."""
    rows: list[DuplicateRowView] = []
    # Detect whether distinct parent folders share the same leaf name so we disambiguate them.
    distinct_parents = {
        Path(entry.path).parent
        for group in result.groups
        for entry in (*group.files, *group.hard_link_aliases)
    }
    leaf_counts: dict[str, int] = {}
    for parent in distinct_parents:
        key = parent.name.casefold()
        leaf_counts[key] = leaf_counts.get(key, 0) + 1

    def _loc_label(parent_path: Path) -> str:
        if leaf_counts.get(parent_path.name.casefold(), 0) > 1 and len(parent_path.parts) >= 4:
            full = str(parent_path)
            sep = "\\" if "\\" in full else "/"
            drive = parent_path.parts[0].rstrip("\\/")
            return f"{drive}{sep}\u2026{sep}{parent_path.parts[-2]}{sep}{parent_path.parts[-1]}"
        return _compact_location_display(parent_path)

    for g_idx, group in enumerate(result.groups):
        short_hash = f"{group.sha256[:12]}\u2026"
        for f_idx, entry in enumerate(group.files):
            parent_path = Path(entry.path).parent
            modified = (
                format_timestamp(entry.modified_timestamp_iso)
                if entry.modified_timestamp_iso
                else "Unknown date"
            )
            rows.append(
                DuplicateRowView(
                    iid=f"{group.group_id}:{f_idx}",
                    group_id=group.group_id,
                    group_index=g_idx,
                    filename=entry.filename,
                    full_path=entry.path,
                    location_display=_loc_label(parent_path),
                    size_bytes=entry.size_bytes,
                    size_display=format_bytes(entry.size_bytes),
                    sha256=group.sha256,
                    sha256_short=short_hash,
                    modified_display=modified,
                    extension=entry.extension,
                    status_label="Duplicate",
                    is_alias=False,
                    source_root=entry.source_root or result.root_folder,
                    relative_path=entry.relative_path or entry.filename,
                    found_recursively=entry.found_recursively,
                )
            )
        for a_idx, alias in enumerate(group.hard_link_aliases):
            parent_path = Path(alias.path).parent
            modified = (
                format_timestamp(alias.modified_timestamp_iso)
                if alias.modified_timestamp_iso
                else "Unknown date"
            )
            rows.append(
                DuplicateRowView(
                    iid=f"{group.group_id}:alias:{a_idx}",
                    group_id=group.group_id,
                    group_index=g_idx,
                    filename=alias.filename,
                    full_path=alias.path,
                    location_display=_loc_label(parent_path),
                    size_bytes=alias.size_bytes,
                    size_display=format_bytes(alias.size_bytes),
                    sha256=group.sha256,
                    sha256_short=short_hash,
                    modified_display=modified,
                    extension=alias.extension,
                    status_label="Hard-link alias",
                    is_alias=True,
                    source_root=alias.source_root or result.root_folder,
                    relative_path=alias.relative_path or alias.filename,
                    found_recursively=alias.found_recursively,
                )
            )
    return tuple(rows)


def filter_duplicate_rows(
    rows: tuple[DuplicateRowView, ...],
    *,
    search_query: str = "",
    min_size_bytes: int = 0,
    group_filter: str = "all",
    extension_filter: str = "all",
) -> tuple[DuplicateRowView, ...]:
    """Filter flattened duplicate rows strictly in-memory without rescanning."""
    q = search_query.strip().casefold()
    gf = group_filter.strip()
    ef = extension_filter.strip()
    return tuple(
        row
        for row in rows
        if (
            not q
            or q in row.filename.casefold()
            or q in row.full_path.casefold()
            or q in row.source_root.casefold()
            or q in row.relative_path.casefold()
            or q in row.group_id.casefold()
            or q in row.sha256.casefold()
        )
        and row.size_bytes >= min_size_bytes
        and (gf in ("", "all") or row.group_id == gf)
        and (ef in ("", "all") or row.extension == ef)
    )


def format_duplicates_status_meta(result: DuplicateScanResult) -> str:
    """Concise scan status, scope, timestamp, and duration for the Duplicate Finder header."""
    ts = format_timestamp(result.scan_timestamp_iso)
    short_ts = ts[5:16] if len(ts) >= 16 else ts  # MM-DD HH:MM fits comfortably at 900px
    total_roots = len(result.root_folders)
    mode_tag = "Recursive" if result.recursive else ""
    if result.status.value == "partial":
        if result.roots_failed > 0 and total_roots > 1:
            detail = f"{result.roots_completed}/{total_roots} dirs"
        elif result.directories_failed > 0 or result.directories_unstable > 0:
            detail = f"{result.directories_failed + result.directories_unstable} err"
        else:
            detail = f"{result.files_inaccessible + len(result.unstable_files)}"
        status_label = f"Partial (Rec, {detail})" if mode_tag else f"Partial ({detail})"
    elif result.status.value == "completed":
        if total_roots > 1 and mode_tag:
            status_label = f"Done ({mode_tag}, {total_roots} folders)"
        elif total_roots > 1:
            status_label = f"Done ({total_roots} folders)"
        elif mode_tag:
            status_label = "Done (Recursive)"
        else:
            status_label = "Done"
    else:
        status_label = {
            "cancelled": "Cancelled",
            "failed": "Failed",
        }.get(result.status.value, result.status.value.capitalize())
    return f"{status_label} • {short_ts} • {result.total_duration_seconds:.2f}s"


def format_duplicate_group_details(
    group: DuplicateGroup,
    *,
    unstable_warnings: tuple[str, ...] = (),
    selected_paths: set[str] | frozenset[str] = frozenset(),
    root_folders: tuple[str, ...] = (),
    recursive: bool = False,
) -> str:
    """Build a detailed read-only text summary for one duplicate group."""
    import os as _os

    norm_selected = {_os.path.normcase(p) for p in selected_paths}
    is_multi = len(root_folders) > 1
    depth_label = (
        "Recursive (include subfolders)" if recursive else "Non-recursive (top-level only)"
    )
    lines = [
        f"Group ID: {group.group_id}",
        f"SHA-256 (full): {group.sha256}",
        f"File size (logical): {format_bytes(group.size_bytes)} ({group.size_bytes:,} bytes)",
        f"Physically distinct files: {group.file_count}",
        f"Total group logical size: {format_bytes(group.total_bytes)} ({group.total_bytes:,} bytes)",
        (
            "Potentially reclaimable logical size: "
            f"{format_bytes(group.potentially_reclaimable_bytes)} "
            f"({group.potentially_reclaimable_bytes:,} bytes)"
        ),
    ]
    if is_multi:
        lines.append(f"Scan scope: Multi-folder ({len(root_folders)} roots) • {depth_label}")
        lines.append(
            "Quarantine: Disabled for multi-folder scan results (scan a single folder to quarantine)."
        )
    elif root_folders:
        lines.append(f"Scan scope: Single-folder ({root_folders[0]}) • {depth_label}")
        if recursive:
            lines.append(
                "Quarantine: Disabled for recursive scans (turn off Include subfolders to quarantine)."
            )
    lines.extend(
        [
            "",
            "Notice: This report is read-only. No files have been deleted,",
            "moved, renamed, or modified unless you confirm Quarantine.",
            "Reclaimable size is theoretical logical redundancy ((N - 1) × S),",
            "not guaranteed disk-space recovery.",
            "Cryptographic SHA-256 matching carries a negligible theoretical",
            "collision risk.",
            "",
            "Verified duplicate files:",
        ]
    )
    for idx, entry in enumerate(group.files, start=1):
        id_text = (
            f"dev={entry.identity.dev}, ino={entry.identity.ino}"
            if entry.identity is not None
            else "unavailable"
        )
        mod_text = (
            format_timestamp(entry.modified_timestamp_iso)
            if entry.modified_timestamp_iso
            else "Unknown date"
        )
        sel_tag = (
            " [SELECTED FOR QUARANTINE]"
            if _os.path.normcase(entry.path) in norm_selected
            else " [RETAINED]"
        )
        origin_tag = " (subfolder)" if entry.found_recursively else ""
        lines.append(f"  {idx}. {entry.filename}{origin_tag}{sel_tag if norm_selected else ''}")
        if entry.source_root:
            lines.append(f"     Root:     {entry.source_root}")
        if entry.relative_path:
            lines.append(f"     Relative: {entry.relative_path}")
        lines.extend(
            [
                f"     Path:     {entry.path}",
                f"     Size:     {entry.size_bytes:,} bytes  |  Modified: {mod_text}",
                f"     Identity: {id_text}  |  Status: {entry.status.value}",
            ]
        )
    if group.hard_link_aliases:
        lines.append("")
        lines.append(
            "Hard-link aliases (share physical file identity; NOT counted as reclaimable):"
        )
        for alias in group.hard_link_aliases:
            id_text = (
                f"dev={alias.identity.dev}, ino={alias.identity.ino}"
                if alias.identity is not None
                else "unavailable"
            )
            lines.append(f"  - {alias.filename}")
            if alias.source_root:
                lines.append(f"    Root:     {alias.source_root}")
            if alias.relative_path:
                lines.append(f"    Relative: {alias.relative_path}")
            lines.append(f"    Path:     {alias.path}  |  Identity: {id_text}")
    if unstable_warnings:
        lines.append("")
        lines.append("Scan warnings / unstable entries:")
        for w in unstable_warnings[:15]:
            lines.append(f"  - {w}")
        if len(unstable_warnings) > 15:
            lines.append(f"  ... and {len(unstable_warnings) - 15} more warning(s).")
    return "\n".join(lines)


def format_directory_diagnostics(result: DuplicateScanResult) -> str:
    """Format root and directory-level traversal diagnostics for inspection."""
    mode = (
        "Recursive (include subfolders)" if result.recursive else "Non-recursive (top-level only)"
    )
    lines = [
        f"Scan status:          {result.status.value.upper()}",
        f"Scan mode:            {mode}",
        f"Selected roots:       {len(result.root_folders)}",
        f"Roots completed:      {result.roots_completed}",
        f"Roots failed:         {result.roots_failed}",
        f"Overlapping roots:    {'Yes' if result.has_overlapping_roots else 'No'}",
        f"Directories scanned:  {result.directories_scanned:,}",
        f"Directories skipped:  {result.directories_skipped:,}",
        f"Directories failed:   {result.directories_failed:,}",
        f"Directories unstable: {result.directories_unstable:,}",
        f"Files examined:       {result.files_examined:,}",
        f"Files hashed:         {result.files_hashed:,}",
        f"Files inaccessible:   {result.files_inaccessible:,}",
        f"Unstable files:       {len(result.unstable_files):,}",
        "",
        "Root outcomes:",
    ]
    if result.root_outcomes:
        for ro in result.root_outcomes:
            detail_text = f"  ({ro.detail})" if ro.detail else ""
            lines.append(
                f"  [{ro.status.value}] {ro.root_path} — "
                f"{ro.files_examined:,} files, {ro.directories_skipped:,} dirs skipped{detail_text}"
            )
    else:
        for rf in result.root_folders:
            lines.append(f"  [scanned] {rf}")

    non_ok = [d for d in result.directory_outcomes if d.status.value != "scanned"]
    lines.append("")
    lines.append(f"Skipped / failed / unstable directories ({len(non_ok)}):")
    if non_ok:
        for d in non_ok[:200]:
            detail_text = f" — {d.detail}" if d.detail else ""
            kind = "root" if d.is_root else f"rel={d.relative_path}"
            lines.append(f"  [{d.status.value}] ({kind}) {d.directory_path}{detail_text}")
        if len(non_ok) > 200:
            lines.append(f"  ... and {len(non_ok) - 200} more diagnostic record(s).")
    else:
        lines.append("  None.")

    if result.directory_outcomes_truncated > 0:
        lines.append("")
        lines.append(
            f"Note: {result.directory_outcomes_truncated:,} additional directory outcome "
            "record(s) were omitted to bound memory usage."
        )

    if result.warnings:
        lines.append("")
        lines.append(f"Warnings ({len(result.warnings)}):")
        for w in result.warnings:
            lines.append(f"  - {w}")

    return "\n".join(lines)


def resolve_history_destination_folder(record: OperationRecord) -> str | None:
    """Return a single unambiguous destination directory for ``record``, or ``None``.

    - For duplicate quarantine records, returns ``record.quarantine_root``.
    - For organization records, returns the shared parent folder only when all
      recorded moves targeted the exact same directory.
    """
    if record.operation_type == "duplicate_quarantine":
        if record.quarantine_root and record.quarantine_root.strip():
            return record.quarantine_root
        return None
    if not record.moves:
        return None
    parents = {str(Path(move.destination).parent) for move in record.moves if move.destination}
    if len(parents) == 1:
        return next(iter(parents))
    return None


def format_history_selection_summary(
    record: OperationRecord,
    *,
    platform_undo_supported: bool,
    recovery_blocked: bool = False,
) -> str:
    """Format a compact, honest summary for the selected History row (in-memory only)."""
    op_label = (
        "Duplicate Quarantine"
        if record.operation_type == "duplicate_quarantine"
        else "Folder Organization"
    )
    total_moves = len(record.moves)
    undone_count = sum(1 for move in record.moves if move.undone)
    pending_count = total_moves - undone_count
    status_label = record.status.value.capitalize()

    if recovery_blocked:
        undo_note = "Undo paused (recovery journal requires attention)"
    elif not platform_undo_supported:
        undo_note = "Undo unavailable on this platform"
    elif record.undo_status is UndoStatus.UNDONE:
        undo_note = "Already undone"
    elif not record.can_undo or pending_count == 0:
        undo_note = f"Undo ineligible ({record.undo_status.value.replace('_', ' ')})"
    else:
        undo_note = f"Undo available ({pending_count} file(s) remaining)"

    parts = [
        f"{op_label}  •  {format_timestamp(record.timestamp)}  •  {status_label}",
        f"{total_moves} moved ({undone_count} undone)  •  {undo_note}",
    ]
    if record.operation_type == "duplicate_quarantine":
        dest_note = (
            f"Quarantine: {record.quarantine_root}"
            if record.quarantine_root
            else "Quarantine folder not recorded"
        )
    elif resolve_history_destination_folder(record) is not None:
        dest_note = f"Destination: {resolve_history_destination_folder(record)}"
    elif total_moves > 0:
        dest_note = "Destination: Multiple category subfolders inside source folder"
    else:
        dest_note = "Destination: None recorded"

    extra = record.failed_message or next(
        (move.undo_reason for move in record.moves if move.undo_reason), None
    )
    if extra:
        return f"{parts[0]}\n{parts[1]}  •  {dest_note}\nNote: {extra}"
    return f"{parts[0]}\n{parts[1]}  •  {dest_note}"


def format_error_recovery_hint(op_name: str, error: BaseException) -> str:
    """Return a concise, safe plain-English recovery step for common filesystem failures."""
    if isinstance(error, PermissionError):
        return (
            "Next step: Close any app that has the file open and verify folder permissions, "
            "then retry."
        )
    if isinstance(error, FileExistsError):
        return (
            "Next step: Click Refresh to rebuild the preview and resolve the name collision "
            "without overwriting existing files."
        )
    if isinstance(error, FileNotFoundError):
        return (
            "Next step: Confirm the folder or file still exists (it may have been moved, "
            "renamed, or disconnected) and select it again."
        )
    if isinstance(error, (IsADirectoryError, NotADirectoryError)):
        return "Next step: Click Refresh and verify the selected path is a regular folder."
    if isinstance(error, OSError) and error.errno == errno.ENOSPC:
        return "Next step: Free disk space on the target drive and retry the operation."
    if op_name in ("Organize", "Undo", "Quarantine"):
        return (
            "Next step: Review History and Logs (via About) before retrying. "
            "Never delete recovery journal files."
        )
    return ""


__all__ = [
    "CustomRuleRowView",
    "DuplicateRowView",
    "HistoryRowView",
    "PlanRowView",
    "ProfileRowView",
    "RuleRowView",
    "StartupRecoveryState",
    "filter_and_sort_analytics_categories",
    "filter_and_sort_analytics_extensions",
    "filter_and_sort_analytics_largest_files",
    "filter_and_sort_history_items",
    "filter_and_sort_preview_items",
    "filter_duplicate_rows",
    "flatten_duplicate_rows",
    "format_analytics_status_meta",
    "format_bytes",
    "format_custom_rules_rows",
    "format_directory_diagnostics",
    "format_duplicate_group_details",
    "format_duplicates_status_meta",
    "format_error_recovery_hint",
    "format_history_row",
    "format_history_rows",
    "format_history_selection_summary",
    "format_operation_details",
    "format_percentage",
    "format_plan_entry_details",
    "format_plan_rows",
    "format_plan_summary",
    "format_profile_details",
    "format_profile_rows",
    "format_progress_text",
    "format_rule_details",
    "format_rule_test_trace",
    "format_rules_rows",
    "format_timestamp",
    "format_undo_result",
    "history_record_matches_filter",
    "preview_entry_matches_filter",
    "resolve_history_destination_folder",
]
