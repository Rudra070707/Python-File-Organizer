"""History view with search, filtering, sorting, export, details, and safe Undo controls."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from tkinter import ttk

if __package__ and __package__.count(".") >= 2:
    from ...services.history_service import OperationRecord
    from ..theme import ThemePalette
    from ..viewmodels import filter_and_sort_history_items
    from ..widgets import CardFrame, StatusBanner, ViewHeader
else:
    from presentation.theme import ThemePalette
    from presentation.viewmodels import filter_and_sort_history_items
    from presentation.widgets import CardFrame, StatusBanner, ViewHeader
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
        on_export_csv: Callable[[], None] | None = None,
        on_export_json: Callable[[], None] | None = None,
        on_context_help: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(master, style="TFrame")
        self._palette = palette
        self._platform_undo_supported = platform_undo_supported
        self._on_details = on_details
        self._on_undo = on_undo
        self._cached_records: tuple[OperationRecord, ...] = ()
        self._visible_pairs: tuple[tuple[object, OperationRecord], ...] = ()
        self._can_undo_map: dict[str, bool] = {}
        self._sort_column: str | None = None
        self._sort_descending: bool = False
        self._busy = False
        self._blocked = False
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
        self.search_var.trace_add("write", self._handle_query_changed)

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
        self.tree.column("operation_id", width=118, minwidth=88, anchor="w", stretch=False)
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

        self.tree.bind("<<TreeviewSelect>>", self._sync_selection_buttons)
        self.tree.bind("<Double-1>", lambda _e: self._handle_details())
        self.tree.bind("<Return>", lambda _e: self._handle_details())
        self._configure_tree_tags(palette)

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
        if self._blocked or op_id is None:
            self.details_button.configure(state="disabled")
            self.undo_button.configure(state="disabled")
            return
        self.details_button.configure(state="normal")
        can_undo = (
            not self._busy
            and self._platform_undo_supported
            and self._can_undo_map.get(op_id, False)
        )
        self.undo_button.configure(state="normal" if can_undo else "disabled")

    def _populate_tree(self) -> None:
        previous = self.selected_operation_id()
        self._can_undo_map.clear()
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
        for index, (row, _rec) in enumerate(visible):
            self._can_undo_map[row.operation_id] = row.can_undo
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

    def show_records(
        self, records: tuple[OperationRecord, ...], *, warning: str | None = None
    ) -> None:
        self._blocked = False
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
        self.banner.set_message(message, kind="info")

    def show_unavailable(self, message: str) -> None:
        """Display an explicit unavailable state without exposing stale records."""
        self._blocked = True
        self._cached_records = ()
        self._visible_pairs = ()
        self._can_undo_map.clear()
        for item_id in self.tree.get_children():
            self.tree.delete(item_id)
        self.count_var.set("Showing 0 of 0 operations")
        self.banner.set_message(message, kind="error")
        self._sync_export_buttons()
        self._sync_selection_buttons()

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        normal_if_idle = "disabled" if busy else "normal"
        self.refresh_button.configure(state=normal_if_idle)
        self.search_entry.configure(state=normal_if_idle)
        self.filter_combo.configure(state="disabled" if busy else "readonly")
        self.clear_filters_button.configure(state=normal_if_idle)
        self._sync_export_buttons()
        self._sync_selection_buttons()

    def apply_palette(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.header.apply_palette(palette)
        self._table_card.apply_palette(palette)
        self.banner.apply_palette(palette)
        self._configure_tree_tags(palette)


__all__ = ["HistoryView"]
