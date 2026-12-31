"""History view with search, filtering, sorting, export, details, and safe Undo controls."""

from __future__ import annotations

import contextlib
import tkinter as tk
from collections.abc import Callable
from tkinter import ttk

if __package__ and __package__.count(".") >= 2:
    from ...services.history_service import OperationRecord
    from ..theme import ThemePalette
    from ..viewmodels import (
        HistoryRowView,
        filter_and_sort_history_items,
        format_history_selection_summary,
        resolve_history_destination_folder,
    )
    from ..widgets import (
        CardFrame,
        EmptyState,
        StatusBanner,
        ViewHeader,
        detach_destroyed_widget_tree,
        snapshot_widget_subtree,
    )
else:
    from presentation.theme import ThemePalette
    from presentation.viewmodels import (
        HistoryRowView,
        filter_and_sort_history_items,
        format_history_selection_summary,
        resolve_history_destination_folder,
    )
    from presentation.widgets import (
        CardFrame,
        EmptyState,
        StatusBanner,
        ViewHeader,
        detach_destroyed_widget_tree,
        snapshot_widget_subtree,
    )
    from services.history_service import OperationRecord

_HISTORY_FILTERS: tuple[tuple[str, str], ...] = (
    ("all", "All"),
    ("completed", "Completed"),
    ("partial", "Partial"),
    ("cancelled", "Cancelled"),
    ("failed", "Failed"),
    ("undoable", "Undoable"),
    ("undone", "Undone"),
    ("partially_undone", "Partial Undo"),
    ("not_undoable", "Not undoable"),
)
_HISTORY_FILTER_LABEL_TO_KEY: dict[str, str] = {label: key for key, label in _HISTORY_FILTERS}

_HISTORY_HEADINGS: dict[str, str] = {
    "timestamp": "Date & Time",
    "operation_id": "Operation ID",
    "folder": "Source Folder",
    "moved": "Moved",
    "status": "Outcome",
    "undo": "Undo Status",
}


class HistoryView(ttk.Frame):
    """Displays persisted operation history and identity-validated Undo actions."""

    def __init__(
        self,
        master: tk.Misc,
        palette: ThemePalette,
        *,
        platform_undo_supported: bool,
        on_refresh: Callable[[], None],
        on_details: Callable[[str], None],
        on_undo: Callable[[str], None],
        on_open_source: Callable[[str], None] | None = None,
        on_open_destination: Callable[[str], None] | None = None,
        on_export_csv: Callable[[], None] | None = None,
        on_export_json: Callable[[], None] | None = None,
        on_context_help: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(master, style="TFrame")
        self._palette = palette
        self._platform_undo_supported = platform_undo_supported
        self._on_refresh = on_refresh
        self._on_details = on_details
        self._on_undo = on_undo
        self._on_open_source = on_open_source
        self._on_open_destination = on_open_destination
        self._cached_records: tuple[OperationRecord, ...] = ()
        self._visible_pairs: tuple[tuple[HistoryRowView, OperationRecord], ...] = ()
        self._records_by_id: dict[str, OperationRecord] = {}
        self._can_undo_map: dict[str, bool] = {}
        self._sort_column: str | None = None
        self._sort_descending: bool = False
        self._busy = False
        self._blocked = False
        self._loading = False
        self._error_message = ""
        self._empty_state_kind: str | None = None
        self._suspend_query = False

        subtitle = (
            "Review completed organization operations and safely restore eligible files."
            if platform_undo_supported
            else "Review completed operations. Persistent Undo is disabled on this platform for safety."
        )
        self.header = ViewHeader(
            self,
            palette,
            title="History & Undo",
            subtitle=subtitle,
            on_context_help=on_context_help,
        )
        self.header.pack(fill="x", pady=(0, 8))

        toolbar = ttk.Frame(self, style="TFrame")
        toolbar.pack(fill="x", pady=(0, 6))
        self.refresh_button = ttk.Button(
            toolbar, text="Refresh", style="Compact.TButton", command=on_refresh
        )
        self.refresh_button.pack(side="left", padx=(0, 6))
        self.details_button = ttk.Button(
            toolbar,
            text="View Details",
            style="Compact.TButton",
            command=self._handle_details,
            state="disabled",
        )
        self.details_button.pack(side="left", padx=(0, 6))
        self.open_source_button = ttk.Button(
            toolbar,
            text="Open Source",
            style="Compact.TButton",
            command=self._handle_open_source,
            state="disabled",
        )
        self.open_source_button.pack(side="left", padx=(0, 6))
        self.open_dest_button = ttk.Button(
            toolbar,
            text="Open Destination",
            style="Compact.TButton",
            command=self._handle_open_destination,
            state="disabled",
        )
        self.open_dest_button.pack(side="left", padx=(0, 6))
        self.undo_button = ttk.Button(
            toolbar,
            text="Undo Selected",
            command=self._handle_undo,
            style="CompactAccent.TButton",
            state="disabled",
        )
        self.undo_button.pack(side="right")

        # Compact search / filter / export bar (purely in-memory — never reloads disk or recovery)
        query_bar = ttk.Frame(self, style="TFrame")
        query_bar.pack(fill="x", pady=(0, 6))

        q_row1 = ttk.Frame(query_bar, style="TFrame")
        q_row1.pack(fill="x")

        ttk.Label(q_row1, text="Search:", style="TLabel").pack(side="left", padx=(0, 4))
        self.search_var = tk.StringVar(value="")
        self.search_entry = ttk.Entry(q_row1, textvariable=self.search_var)
        self.search_entry.pack(side="left", fill="x", expand=True, padx=(0, 6))
        self._search_trace_id: str | None = self.search_var.trace_add(
            "write", self._handle_query_changed
        )
        self.bind("<Destroy>", self._cleanup_traces, add="+")

        ttk.Label(q_row1, text="Filter:", style="TLabel").pack(side="left", padx=(0, 4))
        self.filter_var = tk.StringVar(value=_HISTORY_FILTERS[0][1])
        self.filter_combo = ttk.Combobox(
            q_row1,
            textvariable=self.filter_var,
            values=tuple(label for _key, label in _HISTORY_FILTERS),
            state="readonly",
            width=14,
        )
        self.filter_combo.pack(side="left", padx=(0, 6))
        self.filter_combo.bind("<<ComboboxSelected>>", self._handle_query_changed)

        self.clear_filters_button = ttk.Button(
            q_row1,
            text="Clear",
            style="Compact.TButton",
            command=self.clear_filters,
        )
        self.clear_filters_button.pack(side="left")

        q_row2 = ttk.Frame(query_bar, style="TFrame")
        q_row2.pack(fill="x", pady=(4, 0))

        self.count_var = tk.StringVar(value="Showing 0 of 0 operations")
        ttk.Label(q_row2, textvariable=self.count_var, style="Subtitle.TLabel").pack(side="left")

        self.export_json_button = ttk.Button(
            q_row2,
            text="Export JSON",
            style="Compact.TButton",
            command=on_export_json or (lambda: None),
            state="disabled",
        )
        self.export_json_button.pack(side="right")

        self.export_csv_button = ttk.Button(
            q_row2,
            text="Export CSV",
            style="Compact.TButton",
            command=on_export_csv or (lambda: None),
            state="disabled",
        )
        self.export_csv_button.pack(side="right", padx=(0, 5))

        self.banner = StatusBanner(
            self,
            palette,
            message="No persisted operations recorded yet.",
            kind="info",
        )
        self.banner.pack(fill="x", pady=(0, 6))

        # Pack compact selected-operation summary strip BEFORE expanding table so it never clips.
        self._detail_card = CardFrame(self, palette, padding=8)
        self._detail_card._canvas.configure(height=64)
        self._detail_card.pack(side="bottom", fill="x", pady=(6, 0))
        self.detail_var = tk.StringVar(
            value="Select an operation to inspect its type, destination, Undo eligibility, and any recovery notes."
        )
        self._detail_label = ttk.Label(
            self._detail_card.body,
            textvariable=self.detail_var,
            style="CardMuted.TLabel",
            wraplength=760,
            justify="left",
            anchor="w",
        )
        self._detail_label.pack(fill="x")
        self._detail_card.body.bind(
            "<Configure>",
            lambda e: self._detail_label.configure(wraplength=max(240, e.width - 12)),
        )
        self._detail_sync_job: str | None = self._detail_card.after_idle(self._run_detail_sync)
        self._detail_card.bind("<Destroy>", self._cancel_detail_sync, add="+")

        self._table_card = CardFrame(self, palette, padding=6)
        self._table_card.pack(fill="both", expand=True)

        columns = ("timestamp", "operation_id", "folder", "moved", "status", "undo")
        self.tree = ttk.Treeview(
            self._table_card.body,
            columns=columns,
            show="headings",
            selectmode="browse",
        )
        for col, label in _HISTORY_HEADINGS.items():
            anchor = "e" if col == "moved" else "w"
            self.tree.heading(
                col,
                text=label,
                anchor=anchor,
                command=lambda c=col: self.sort_by(c),
            )

        self.tree.column("timestamp", width=148, minwidth=125, anchor="w", stretch=False)
        self.tree.column("operation_id", width=150, minwidth=110, anchor="w", stretch=False)
        self.tree.column("folder", width=175, minwidth=115, anchor="w", stretch=True)
        self.tree.column("moved", width=78, minwidth=66, anchor="e", stretch=False)
        self.tree.column("status", width=90, minwidth=72, anchor="w", stretch=False)
        self.tree.column("undo", width=122, minwidth=92, anchor="w", stretch=False)

        v_scroll = ttk.Scrollbar(self._table_card.body, orient="vertical", command=self.tree.yview)
        h_scroll = ttk.Scrollbar(
            self._table_card.body, orient="horizontal", command=self.tree.xview
        )
        self.tree.configure(yscrollcommand=v_scroll.set, xscrollcommand=h_scroll.set)

        self.tree.grid(row=0, column=0, sticky="nsew")
        v_scroll.grid(row=0, column=1, sticky="ns")
        h_scroll.grid(row=1, column=0, sticky="ew")
        self._table_card.body.rowconfigure(0, weight=1)
        self._table_card.body.columnconfigure(0, weight=1)

        self.empty_state = EmptyState(
            self._table_card.body,
            palette,
            icon_name="history",
            title="No operations recorded yet",
            description=(
                "Completed folder organizations and duplicate quarantines will appear here "
                "with Undo status."
            ),
            cta_text="Refresh",
            on_cta=on_refresh,
        )

        self.tree.bind("<<TreeviewSelect>>", self._sync_selection_buttons)
        self.tree.bind("<Double-1>", lambda _e: self._handle_details())
        self.tree.bind("<Return>", lambda _e: self._handle_details())
        self._configure_tree_tags(palette)
        self._sync_empty_state()

    def _cleanup_traces(self, event: tk.Event | None = None) -> None:
        """Remove the search StringVar write trace once when this view is destroyed."""
        if event is not None and event.widget is not self:
            return
        if self._search_trace_id is not None:
            trace_id = self._search_trace_id
            self._search_trace_id = None
            with contextlib.suppress(tk.TclError):
                # Tcl may already have torn down the variable during root destruction.
                self.search_var.trace_remove("write", trace_id)

    def destroy(self) -> None:
        """Destroy this view and break descendant ``.master`` reference cycles."""
        if getattr(self, "_widget_destroyed", False):
            self._cleanup_traces()
            self._cancel_detail_sync()
            return
        self._widget_destroyed = True
        self._cleanup_traces()
        self._cancel_detail_sync()
        descendants = snapshot_widget_subtree(self)
        try:
            super().destroy()
        finally:
            detach_destroyed_widget_tree(descendants)
            self.master = None  # type: ignore[assignment]

    def _run_detail_sync(self) -> None:
        self._detail_sync_job = None
        self._detail_card._sync_requested_size()

    def _cancel_detail_sync(self, event: tk.Event | None = None) -> None:
        if event is not None and event.widget is not self._detail_card:
            return
        if self._detail_sync_job is not None:
            with contextlib.suppress(tk.TclError):
                self._detail_card.after_cancel(self._detail_sync_job)
            self._detail_sync_job = None

    @property
    def empty_state_kind(self) -> str | None:
        return self._empty_state_kind

    def _sync_empty_state(self) -> None:
        if self._blocked:
            self._empty_state_kind = "error"
            self.empty_state.configure_state(
                icon_name="warning",
                title="History unavailable",
                description=(
                    self._error_message
                    or "History could not be loaded safely. Check Logs via About."
                ),
                cta_text=None,
                on_cta=None,
            )
            self.empty_state.grid(row=0, column=0, rowspan=2, columnspan=2, sticky="nsew")
            return
        if (self._busy or self._loading) and not self._cached_records:
            self._empty_state_kind = "loading"
            self.empty_state.configure_state(
                icon_name="history",
                title="Refreshing history...",
                description="History will appear automatically when the current operation finishes.",
                cta_text=None,
                on_cta=None,
            )
            self.empty_state.grid(row=0, column=0, rowspan=2, columnspan=2, sticky="nsew")
            return
        if not self._cached_records:
            self._empty_state_kind = "empty"
            self.empty_state.configure_state(
                icon_name="history",
                title="No operations recorded yet",
                description=(
                    "Completed folder organizations and duplicate quarantines will appear here "
                    "with Undo status."
                ),
                cta_text="Refresh",
                on_cta=self._on_refresh,
            )
            self.empty_state.grid(row=0, column=0, rowspan=2, columnspan=2, sticky="nsew")
            return
        if not self._visible_pairs:
            self._empty_state_kind = "filtered_empty"
            self.empty_state.configure_state(
                icon_name="search",
                title="No matching operations",
                description=(
                    f"All {len(self._cached_records)} recorded operation(s) are hidden by "
                    "your current search or filter."
                ),
                cta_text="Clear Filters",
                on_cta=self.clear_filters,
            )
            self.empty_state.grid(row=0, column=0, rowspan=2, columnspan=2, sticky="nsew")
            return
        self._empty_state_kind = None
        self.empty_state.grid_remove()

    @property
    def visible_count(self) -> int:
        return len(self._visible_pairs)

    @property
    def total_count(self) -> int:
        return len(self._cached_records)

    def visible_records(self) -> tuple[OperationRecord, ...]:
        """Return an immutable snapshot of currently visible records in displayed order."""
        return tuple(rec for _row, rec in self._visible_pairs)

    def _configure_tree_tags(self, palette: ThemePalette) -> None:
        self.tree.tag_configure("odd", background=palette.tree_stripe_bg)
        self.tree.tag_configure("even", background=palette.surface)

    def _update_heading_indicators(self) -> None:
        for col, base in _HISTORY_HEADINGS.items():
            if col == self._sort_column:
                arrow = " \u25bc" if self._sort_descending else " \u25b2"
                text = f"{base}{arrow}"
            else:
                text = base
            self.tree.heading(col, text=text)

    def _handle_query_changed(self, *_args: object) -> None:
        if self._suspend_query or self._blocked:
            return
        self._populate_tree()

    def set_search(self, query: str) -> None:
        self.search_var.set(query)

    def set_filter(self, filter_key: str) -> None:
        for key, label in _HISTORY_FILTERS:
            if key == filter_key:
                self.filter_var.set(label)
                if not self._blocked:
                    self._populate_tree()
                return

    def sort_by(self, column: str, *, descending: bool | None = None) -> None:
        """Sort visible history rows in memory without mutating records or reloading disk."""
        if descending is not None:
            self._sort_column = column
            self._sort_descending = descending
        elif self._sort_column == column:
            self._sort_descending = not self._sort_descending
        else:
            self._sort_column = column
            self._sort_descending = False
        self._update_heading_indicators()
        if not self._blocked:
            self._populate_tree()

    def clear_filters(self) -> None:
        """Reset search query, status filter, and sort order."""
        self._suspend_query = True
        try:
            self.search_var.set("")
            self.filter_var.set(_HISTORY_FILTERS[0][1])
            self._sort_column = None
            self._sort_descending = False
        finally:
            self._suspend_query = False
        self._update_heading_indicators()
        if not self._blocked:
            self._populate_tree()

    def selected_operation_id(self) -> str | None:
        selection = self.tree.selection()
        return selection[0] if selection else None

    def _handle_details(self) -> None:
        op_id = self.selected_operation_id()
        if op_id and not self._blocked:
            self._on_details(op_id)

    def _handle_open_source(self) -> None:
        op_id = self.selected_operation_id()
        if op_id and not self._blocked and not self._busy and self._on_open_source is not None:
            self._on_open_source(op_id)

    def _handle_open_destination(self) -> None:
        op_id = self.selected_operation_id()
        if op_id and not self._blocked and not self._busy and self._on_open_destination is not None:
            self._on_open_destination(op_id)

    def _handle_undo(self) -> None:
        op_id = self.selected_operation_id()
        if op_id and not self._busy and not self._blocked and self._can_undo_map.get(op_id, False):
            self._on_undo(op_id)

    def _sync_export_buttons(self) -> None:
        can_export = not self._busy and not self._blocked and len(self._visible_pairs) > 0
        state = "normal" if can_export else "disabled"
        self.export_csv_button.configure(state=state)
        self.export_json_button.configure(state=state)

    def _sync_selection_buttons(self, _event: tk.Event | None = None) -> None:
        op_id = self.selected_operation_id()
        record = self._records_by_id.get(op_id) if op_id is not None else None
        if self._blocked or op_id is None or record is None:
            self.details_button.configure(state="disabled")
            self.open_source_button.configure(state="disabled")
            self.open_dest_button.configure(text="Open Destination", state="disabled")
            self.undo_button.configure(state="disabled")
            if self._blocked:
                self.detail_var.set(
                    "History is paused while recovery attention is required. Check Logs via About."
                )
            else:
                self.detail_var.set(
                    "Select an operation to inspect its type, destination, Undo eligibility, "
                    "and any recovery notes."
                )
            return
        self.details_button.configure(state="normal")
        has_src = (
            not self._busy and self._on_open_source is not None and bool(record.root_folder.strip())
        )
        self.open_source_button.configure(state="normal" if has_src else "disabled")
        dest_folder = resolve_history_destination_folder(record)
        dest_label = (
            "Open Quarantine"
            if record.operation_type == "duplicate_quarantine"
            else "Open Destination"
        )
        has_dest = (
            not self._busy and self._on_open_destination is not None and dest_folder is not None
        )
        self.open_dest_button.configure(
            text=dest_label,
            state="normal" if has_dest else "disabled",
        )
        can_undo = (
            not self._busy
            and self._platform_undo_supported
            and self._can_undo_map.get(op_id, False)
        )
        self.undo_button.configure(state="normal" if can_undo else "disabled")
        self.detail_var.set(
            format_history_selection_summary(
                record,
                platform_undo_supported=self._platform_undo_supported,
                recovery_blocked=self._blocked,
            )
        )
        self._detail_card._sync_requested_size()

    def _populate_tree(self) -> None:
        previous = self.selected_operation_id()
        self._can_undo_map.clear()
        self._records_by_id.clear()
        for item_id in self.tree.get_children():
            self.tree.delete(item_id)

        filter_key = _HISTORY_FILTER_LABEL_TO_KEY.get(self.filter_var.get(), "all")
        visible = filter_and_sort_history_items(
            self._cached_records,
            platform_undo_supported=self._platform_undo_supported,
            search_query=self.search_var.get(),
            status_filter=filter_key,
            sort_column=self._sort_column,
            sort_descending=self._sort_descending,
        )
        self._visible_pairs = visible
        for index, (row, rec) in enumerate(visible):
            self._can_undo_map[row.operation_id] = row.can_undo
            self._records_by_id[row.operation_id] = rec
            tag = "odd" if index % 2 else "even"
            self.tree.insert(
                "",
                "end",
                iid=row.operation_id,
                values=(
                    row.timestamp_display,
                    row.operation_id,
                    row.folder_display,
                    row.moved_display,
                    row.status_label,
                    row.undo_label,
                ),
                tags=(tag,),
            )

        total = len(self._cached_records)
        shown = len(visible)
        if total > 0 and shown == 0:
            self.count_var.set(f"Showing 0 of {total} operations — no matching entries")
        else:
            self.count_var.set(f"Showing {shown} of {total} operation(s)")

        if previous and self.tree.exists(previous):
            self.tree.selection_set(previous)
            self.tree.see(previous)

        self._sync_export_buttons()
        self._sync_selection_buttons()
        self._sync_empty_state()

    def show_records(
        self, records: tuple[OperationRecord, ...], *, warning: str | None = None
    ) -> None:
        self._blocked = False
        self._loading = False
        self._error_message = ""
        self._cached_records = records
        self._populate_tree()

        if warning:
            self.banner.set_message(warning, kind="warning")
        elif not self._platform_undo_supported:
            self.banner.set_message(
                f"Showing {len(self._visible_pairs)} of {len(records)} operation(s). "
                "Persistent Undo is disabled on POSIX platforms.",
                kind="warning",
            )
        elif not records:
            self.banner.set_message("No persisted operations recorded yet.", kind="info")
        elif not self._visible_pairs:
            self.banner.set_message(
                "No operations match the current search or filter. Click Clear to show all.",
                kind="info",
            )
        else:
            undoable_count = sum(1 for row, _rec in self._visible_pairs if row.can_undo)
            self.banner.set_message(
                f"Showing {len(self._visible_pairs)} of {len(records)} operation(s)  •  "
                f"{undoable_count} eligible for Undo.",
                kind="info",
            )

    def show_deferred_notice(self, message: str) -> None:
        """Inform the user that History refresh is deferred while an operation is active."""
        self._loading = True
        self.banner.set_message(message, kind="info")
        self._sync_empty_state()

    def show_unavailable(self, message: str) -> None:
        """Display an explicit unavailable state without exposing stale records."""
        self._blocked = True
        self._loading = False
        self._error_message = message
        self._cached_records = ()
        self._visible_pairs = ()
        self._can_undo_map.clear()
        self._records_by_id.clear()
        for item_id in self.tree.get_children():
            self.tree.delete(item_id)
        self.count_var.set("Showing 0 of 0 operations")
        self.banner.set_message(message, kind="error")
        self._sync_export_buttons()
        self._sync_selection_buttons()
        self._sync_empty_state()

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        normal_if_idle = "disabled" if busy else "normal"
        self.refresh_button.configure(state=normal_if_idle)
        self.search_entry.configure(state=normal_if_idle)
        self.filter_combo.configure(state="disabled" if busy else "readonly")
        self.clear_filters_button.configure(state=normal_if_idle)
        self._sync_export_buttons()
        self._sync_selection_buttons()
        self._sync_empty_state()

    def apply_palette(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.header.apply_palette(palette)
        self._table_card.apply_palette(palette)
        self._detail_card.apply_palette(palette)
        self.banner.apply_palette(palette)
        self.empty_state.apply_palette(palette)
        self._configure_tree_tags(palette)


__all__ = ["HistoryView"]
