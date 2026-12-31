"""Organize / Dashboard view: search, filter, sort, explainable preview, export, Dry Run, Execute."""

from __future__ import annotations

import contextlib
import tkinter as tk
from collections.abc import Callable
from tkinter import ttk

if __package__ and __package__.count(".") >= 2:
    from ...core.models import DuplicateStrategy, OrganizationPlan, PlanEntry
    from ..dialogs import DetailDialog
    from ..motion import Tooltip
    from ..theme import ThemePalette
    from ..viewmodels import (
        PlanRowView,
        filter_and_sort_preview_items,
        format_plan_entry_details,
        format_plan_rows,
        format_plan_summary,
    )
    from ..widgets import (
        CardFrame,
        CollapsibleSection,
        EmptyState,
        StatCard,
        StatusBanner,
        StepBar,
        ViewHeader,
        detach_destroyed_widget_tree,
        snapshot_widget_subtree,
    )
else:
    from core.models import DuplicateStrategy, OrganizationPlan, PlanEntry
    from presentation.dialogs import DetailDialog
    from presentation.motion import Tooltip
    from presentation.theme import ThemePalette
    from presentation.viewmodels import (
        PlanRowView,
        filter_and_sort_preview_items,
        format_plan_entry_details,
        format_plan_rows,
        format_plan_summary,
    )
    from presentation.widgets import (
        CardFrame,
        CollapsibleSection,
        EmptyState,
        StatCard,
        StatusBanner,
        StepBar,
        ViewHeader,
        detach_destroyed_widget_tree,
        snapshot_widget_subtree,
    )

_PREVIEW_FILTERS: tuple[tuple[str, str], ...] = (
    ("all", "All"),
    ("ready", "Ready"),
    ("renamed", "Renamed"),
    ("excluded", "Excluded"),
    ("skipped", "Skipped"),
    ("custom_include", "Custom rule"),
    ("duplicates", "Duplicates"),
    ("default_category", "Built-in"),
    ("conflict", "Conflicts"),
    ("invalid", "Invalid"),
)
_FILTER_LABEL_TO_KEY: dict[str, str] = {label: key for key, label in _PREVIEW_FILTERS}

_PREVIEW_HEADINGS: dict[str, str] = {
    "file": "File Name",
    "ext": "Ext",
    "category": "Category",
    "destination": "Destination",
    "rule": "Rule / Source",
    "status": "Status",
    "size": "Size",
    "note": "Details",
}


class OrganizeView(ttk.Frame):
    """Primary workflow screen for selecting a folder, previewing, exporting, and organizing."""

    def __init__(
        self,
        master: tk.Misc,
        palette: ThemePalette,
        *,
        initial_folder: str | None,
        initial_strategy: DuplicateStrategy,
        on_browse: Callable[[], None],
        on_refresh: Callable[[], None],
        on_dry_run: Callable[[], None],
        on_organize: Callable[[], None],
        on_cancel: Callable[[], None],
        on_strategy_change: Callable[[DuplicateStrategy], None],
        on_open_folder: Callable[[], None] | None = None,
        on_export_csv: Callable[[], None] | None = None,
        on_export_json: Callable[[], None] | None = None,
        on_context_help: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(master, style="TFrame")
        self._palette = palette
        self._on_browse = on_browse
        self._on_refresh = on_refresh
        self._on_open_folder_cb = on_open_folder
        self._on_strategy_change = on_strategy_change
        self._current_plan: OrganizationPlan | None = None
        self._cached_rows: tuple[tuple[str, PlanRowView, PlanEntry], ...] = ()
        self._visible_items: tuple[tuple[str, PlanRowView, PlanEntry], ...] = ()
        self._entries_by_iid: dict[str, PlanEntry] = {}
        self._rows_by_iid: dict[str, PlanRowView] = {}
        self._sort_column: str | None = None
        self._sort_descending: bool = False
        self._busy = False
        self._empty_state_kind: str | None = None
        self._suspend_query = False

        # Header with contextual help (?) button
        self.header = ViewHeader(
            self,
            palette,
            title="Organize Files",
            subtitle="Pick a folder, review the preview, optionally test with Dry Run, then organize safely.",
            on_context_help=on_context_help,
        )
        self.header.pack(fill="x", pady=(0, 6))

        # 5-step guided visual stepper
        self.step_bar = StepBar(
            self,
            palette,
            ("Select Folder", "Configure", "Preview", "Organize", "Results"),
            active_index=1 if initial_folder else 0,
        )
        self.step_bar.pack(fill="x", pady=(0, 6))

        # Folder & policy card
        self._folder_card = CardFrame(self, palette, padding=8)
        self._folder_card.pack(fill="x", pady=(0, 6))
        folder_row = ttk.Frame(self._folder_card.body, style="Surface.TFrame")
        folder_row.pack(fill="x")

        ttk.Label(folder_row, text="Folder:", style="Card.TLabel").pack(side="left", padx=(0, 6))
        self.folder_var = tk.StringVar(value=initial_folder or "")
        self.folder_entry = ttk.Entry(folder_row, textvariable=self.folder_var, state="readonly")
        self.folder_entry.pack(side="left", fill="x", expand=True, padx=(0, 6))

        self.browse_button = ttk.Button(
            folder_row, text="Browse...", command=on_browse, style="CompactAccent.TButton"
        )
        self.browse_button.pack(side="left", padx=(0, 5))

        self.open_folder_button = ttk.Button(
            folder_row,
            text="Open Folder",
            command=on_open_folder or (lambda: None),
            style="Compact.TButton",
            state="normal" if (initial_folder and on_open_folder is not None) else "disabled",
        )
        self.open_folder_button.pack(side="left")
        self._has_open_folder_cb = on_open_folder is not None

        actions_row = ttk.Frame(self._folder_card.body, style="Surface.TFrame")
        actions_row.pack(fill="x", pady=(6, 0))

        ttk.Label(actions_row, text="Duplicates:", style="Card.TLabel").pack(
            side="left", padx=(0, 5)
        )
        self.strategy_var = tk.StringVar(value=initial_strategy.value)
        self.strategy_combo = ttk.Combobox(
            actions_row,
            textvariable=self.strategy_var,
            values=(DuplicateStrategy.RENAME.value, DuplicateStrategy.SKIP.value),
            state="readonly",
            width=8,
        )
        self.strategy_combo.pack(side="left", padx=(0, 8))
        self.strategy_combo.bind("<<ComboboxSelected>>", self._handle_strategy_selected)

        self.cancel_button = ttk.Button(
            actions_row, text="Cancel", command=on_cancel, style="CompactDanger.TButton"
        )
        self.cancel_button.pack(side="right")

        self.organize_button = ttk.Button(
            actions_row, text="Organize", command=on_organize, style="CompactAccent.TButton"
        )
        self.organize_button.pack(side="right", padx=(0, 5))

        self.dry_run_button = ttk.Button(
            actions_row, text="Dry Run", command=on_dry_run, style="Compact.TButton"
        )
        self.dry_run_button.pack(side="right", padx=(0, 5))

        self.refresh_button = ttk.Button(
            actions_row, text="Refresh", command=on_refresh, style="Compact.TButton"
        )
        self.refresh_button.pack(side="right", padx=(0, 5))

        # Summary stat strip
        stats_frame = ttk.Frame(self, style="TFrame")
        stats_frame.pack(fill="x", pady=(0, 6))
        for col in range(4):
            stats_frame.columnconfigure(col, weight=1, uniform="stats")

        self.stat_total = StatCard(
            stats_frame, palette, "Files scanned", "0", icon_name="folder", icon_tone="accent"
        )
        self.stat_ready = StatCard(
            stats_frame, palette, "Ready to move", "0", icon_name="check", icon_tone="success"
        )
        self.stat_renamed = StatCard(
            stats_frame, palette, "Renamed", "0", icon_name="duplicates", icon_tone="indigo"
        )
        self.stat_skipped = StatCard(
            stats_frame, palette, "Skipped / Invalid", "0", icon_name="warning", icon_tone="warning"
        )
        self.stat_total.grid(row=0, column=0, sticky="ew", padx=(0, 6))
        self.stat_ready.grid(row=0, column=1, sticky="ew", padx=3)
        self.stat_renamed.grid(row=0, column=2, sticky="ew", padx=3)
        self.stat_skipped.grid(row=0, column=3, sticky="ew", padx=(6, 0))

        Tooltip(
            self.strategy_combo,
            "Rename appends _1, _2 on collisions. Skip leaves colliding files untouched.",
            palette_provider=lambda: self._palette,
        )
        Tooltip(
            self.dry_run_button,
            "Simulate the full plan with zero changes on disk (Ctrl+D).",
            palette_provider=lambda: self._palette,
        )
        Tooltip(
            self.open_folder_button,
            "Open the selected folder in File Explorer (verified directory only).",
            palette_provider=lambda: self._palette,
        )
        self._organize_tooltip: Tooltip | None = Tooltip(
            self.organize_button,
            "Move ready files safely using no-clobber atomic operations.",
            palette_provider=lambda: self._palette,
        )

        # Feedback banner
        self.banner = StatusBanner(
            self,
            palette,
            message="Choose a folder to scan and preview planned file moves. No files move until you click Organize.",
            kind="info",
        )
        self.banner.pack(fill="x", pady=(0, 6))

        # Progressive disclosure: Search, Filter & Export tucked cleanly behind toggle
        self._filter_section = CollapsibleSection(
            self,
            palette,
            "Search, Filter & Export Preview",
            expanded=False,
            surface_bg=False,
        )
        self._filter_section.pack(fill="x", pady=(0, 4))
        query_bar = ttk.Frame(self._filter_section.content, style="TFrame")
        query_bar.pack(fill="x", pady=(0, 2))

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

        ttk.Label(q_row1, text="Status:", style="TLabel").pack(side="left", padx=(0, 4))
        self.filter_var = tk.StringVar(value=_PREVIEW_FILTERS[0][1])
        self.filter_combo = ttk.Combobox(
            q_row1,
            textvariable=self.filter_var,
            values=tuple(label for _key, label in _PREVIEW_FILTERS),
            state="readonly",
            width=12,
        )
        self.filter_combo.pack(side="left", padx=(0, 6))
        self.filter_combo.bind("<<ComboboxSelected>>", self._handle_query_changed)

        ttk.Label(q_row1, text="Cat:", style="TLabel").pack(side="left", padx=(0, 4))
        self.category_filter_var = tk.StringVar(value="All")
        self.category_combo = ttk.Combobox(
            q_row1,
            textvariable=self.category_filter_var,
            values=("All",),
            state="readonly",
            width=12,
        )
        self.category_combo.pack(side="left", padx=(0, 6))
        self.category_combo.bind("<<ComboboxSelected>>", self._handle_query_changed)

        self.clear_filters_button = ttk.Button(
            q_row1,
            text="Clear",
            style="Compact.TButton",
            command=self.clear_filters,
        )
        self.clear_filters_button.pack(side="left")

        q_row2 = ttk.Frame(query_bar, style="TFrame")
        q_row2.pack(fill="x", pady=(4, 0))

        self.count_var = tk.StringVar(value="Showing 0 of 0 files")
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

        # Pack explanation bar at bottom BEFORE expanding table so it is never clipped.
        self._detail_card = CardFrame(self, palette, padding=6)
        self._detail_card.pack(side="bottom", fill="x", pady=(6, 0))
        detail_row = ttk.Frame(self._detail_card.body, style="Surface.TFrame")
        detail_row.pack(fill="x")
        detail_row.columnconfigure(0, weight=1)

        self.detail_var = tk.StringVar(
            value="Select a file row to inspect why it matched, was excluded, renamed, or skipped."
        )
        self._detail_label = ttk.Label(
            detail_row,
            textvariable=self.detail_var,
            style="CardMuted.TLabel",
            wraplength=600,
            justify="left",
            anchor="w",
        )
        self._detail_label.grid(row=0, column=0, sticky="ew", padx=(0, 8))

        self.details_button = ttk.Button(
            detail_row,
            text="Explain...",
            style="Compact.TButton",
            command=self.open_selected_details,
            state="disabled",
        )
        self.details_button.grid(row=0, column=1, sticky="e")
        detail_row.bind("<Configure>", self._update_detail_wrap)

        # Preview Treeview card
        self._table_card = CardFrame(self, palette, padding=6)
        self._table_card.pack(fill="both", expand=True)

        columns = ("file", "ext", "category", "destination", "rule", "status", "size", "note")
        self.tree = ttk.Treeview(
            self._table_card.body,
            columns=columns,
            show="headings",
            selectmode="browse",
            height=5,
        )
        for col, label in _PREVIEW_HEADINGS.items():
            anchor = "e" if col == "size" else "w"
            self.tree.heading(
                col,
                text=label,
                anchor=anchor,
                command=lambda c=col: self.sort_by(c),
            )

        self.tree.column("file", width=118, minwidth=82, anchor="w", stretch=True)
        self.tree.column("ext", width=56, minwidth=46, anchor="w", stretch=False)
        self.tree.column("category", width=84, minwidth=68, anchor="w", stretch=False)
        self.tree.column("destination", width=118, minwidth=82, anchor="w", stretch=True)
        self.tree.column("rule", width=112, minwidth=76, anchor="w", stretch=False)
        self.tree.column("status", width=68, minwidth=54, anchor="w", stretch=False)
        self.tree.column("size", width=60, minwidth=48, anchor="e", stretch=False)
        self.tree.column("note", width=130, minwidth=88, anchor="w", stretch=True)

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
            icon_name="folder",
            title="No folder selected",
            description=(
                "Choose a folder to preview how loose top-level files will be organized. "
                "Nothing moves until you click Organize."
            ),
            cta_text="Browse...",
            on_cta=on_browse,
        )

        self.tree.bind("<<TreeviewSelect>>", self._on_selection_changed)
        self.tree.bind("<Double-1>", lambda _e: self.open_selected_details())
        self.tree.bind("<Return>", lambda _e: self.open_selected_details())

        self._configure_tree_tags(palette)
        self.update_controls(busy=False, has_folder=bool(initial_folder), has_actionable=False)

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
        """Destroy this view and break descendant ``.master`` and tooltip reference cycles."""
        if getattr(self, "_widget_destroyed", False):
            self._cleanup_traces()
            return
        self._widget_destroyed = True
        self._cleanup_traces()
        descendants = snapshot_widget_subtree(self)
        try:
            super().destroy()
        finally:
            self._organize_tooltip = None
            detach_destroyed_widget_tree(descendants)
            self.master = None  # type: ignore[assignment]

    @property
    def empty_state_kind(self) -> str | None:
        return self._empty_state_kind

    def _sync_empty_state(self) -> None:
        if self._busy:
            self._empty_state_kind = "loading"
            self.empty_state.configure_state(
                icon_name="folder",
                title="Working...",
                description="Processing folder contents. Preview will update when finished.",
                cta_text=None,
                on_cta=None,
            )
            self.empty_state.grid(row=0, column=0, rowspan=2, columnspan=2, sticky="nsew")
            return
        if not self.folder_var.get():
            self._empty_state_kind = "no_folder"
            self.empty_state.configure_state(
                icon_name="folder",
                title="No folder selected",
                description=(
                    "Choose a folder to preview how loose top-level files will be organized. "
                    "Nothing moves until you click Organize."
                ),
                cta_text="Browse...",
                on_cta=self._on_browse,
            )
            self.empty_state.grid(row=0, column=0, rowspan=2, columnspan=2, sticky="nsew")
            return
        if self._cached_rows and not self._visible_items:
            self._empty_state_kind = "filtered_empty"
            self.empty_state.configure_state(
                icon_name="search",
                title="No matching files",
                description=(
                    f"All {len(self._cached_rows)} file(s) are hidden by your active search "
                    "or filters."
                ),
                cta_text="Clear Filters",
                on_cta=self.clear_filters,
            )
            self.empty_state.grid(row=0, column=0, rowspan=2, columnspan=2, sticky="nsew")
            return
        if self._current_plan is not None and not self._cached_rows:
            self._empty_state_kind = "no_files"
            cta_text = "Open Folder" if self._on_open_folder_cb is not None else "Refresh"
            cta_cb = self._on_open_folder_cb or self._on_refresh
            self.empty_state.configure_state(
                icon_name="check",
                title="No eligible files to organize",
                description=(
                    "This folder has no loose top-level regular files to organize. "
                    "Existing subfolders are left untouched."
                ),
                cta_text=cta_text,
                on_cta=cta_cb,
            )
            self.empty_state.grid(row=0, column=0, rowspan=2, columnspan=2, sticky="nsew")
            return
        if self._current_plan is None and not self._cached_rows:
            self._empty_state_kind = "no_preview"
            self.empty_state.configure_state(
                icon_name="folder",
                title="Preview not loaded",
                description="Click Refresh to scan this folder and inspect planned file moves.",
                cta_text="Refresh",
                on_cta=self._on_refresh,
            )
            self.empty_state.grid(row=0, column=0, rowspan=2, columnspan=2, sticky="nsew")
            return
        self._empty_state_kind = None
        self.empty_state.grid_remove()

    @property
    def visible_count(self) -> int:
        return len(self._visible_items)

    @property
    def total_count(self) -> int:
        return len(self._cached_rows)

    def visible_entries(self) -> tuple[PlanEntry, ...]:
        """Return an immutable snapshot of currently visible entries in displayed order."""
        return tuple(entry for _iid, _row, entry in self._visible_items)

    def _update_detail_wrap(self, event: tk.Event) -> None:
        self._detail_label.configure(wraplength=max(240, event.width - 110))

    def _configure_tree_tags(self, palette: ThemePalette) -> None:
        self.tree.tag_configure("odd", background=palette.tree_stripe_bg)
        self.tree.tag_configure("even", background=palette.surface)
        self.tree.tag_configure("custom_include", foreground=palette.accent)
        self.tree.tag_configure("excluded", foreground=palette.text_muted)
        self.tree.tag_configure("conflict", foreground=palette.error)
        self.tree.tag_configure("renamed", foreground=palette.warning)
        self.tree.tag_configure("skipped", foreground=palette.text_muted)
        self.tree.tag_configure("invalid", foreground=palette.error)

    def _update_heading_indicators(self) -> None:
        for col, base in _PREVIEW_HEADINGS.items():
            if col == self._sort_column:
                arrow = " \u25bc" if self._sort_descending else " \u25b2"
                text = f"{base}{arrow}"
            else:
                text = base
            self.tree.heading(col, text=text)

    def _handle_strategy_selected(self, _event: tk.Event) -> None:
        try:
            strategy = DuplicateStrategy(self.strategy_var.get())
        except ValueError:
            return
        self._on_strategy_change(strategy)

    def _handle_query_changed(self, *_args: object) -> None:
        if self._suspend_query:
            return
        self._populate_tree()

    def set_search(self, query: str) -> None:
        self.search_var.set(query)

    def set_filter(self, filter_key: str) -> None:
        for key, label in _PREVIEW_FILTERS:
            if key == filter_key:
                self.filter_var.set(label)
                self._populate_tree()
                return

    def set_category_filter(self, category: str) -> None:
        self.category_filter_var.set(category or "All")
        self._populate_tree()

    def sort_by(self, column: str, *, descending: bool | None = None) -> None:
        """Sort displayed rows without mutating ``OrganizationPlan`` or re-scanning."""
        if descending is not None:
            self._sort_column = column
            self._sort_descending = descending
        elif self._sort_column == column:
            self._sort_descending = not self._sort_descending
        else:
            self._sort_column = column
            self._sort_descending = False
        self._update_heading_indicators()
        self._populate_tree()

    def clear_filters(self) -> None:
        """Reset search text, status filter, category filter, and sort order."""
        self._suspend_query = True
        try:
            self.search_var.set("")
            self.filter_var.set(_PREVIEW_FILTERS[0][1])
            self.category_filter_var.set("All")
            self._sort_column = None
            self._sort_descending = False
        finally:
            self._suspend_query = False
        self._update_heading_indicators()
        self._populate_tree()

    def set_folder(self, folder: str) -> None:
        self.folder_var.set(folder)

    def set_strategy(self, strategy: DuplicateStrategy) -> None:
        self.strategy_var.set(strategy.value)

    def active_filter_count(self) -> int:
        count = 0
        if self.search_var.get().strip():
            count += 1
        if self.filter_var.get() != _PREVIEW_FILTERS[0][1]:
            count += 1
        raw_cat = self.category_filter_var.get()
        if raw_cat and raw_cat != "All":
            count += 1
        return count

    def _update_filter_section_title(self) -> None:
        active = self.active_filter_count()
        title = (
            f"Search, Filter & Export Preview ({active} active)"
            if active > 0
            else "Search, Filter & Export Preview"
        )
        self._filter_section.set_title(title)

    def _sync_export_buttons(self) -> None:
        can_export = not self._busy and len(self._visible_items) > 0
        state = "normal" if can_export else "disabled"
        self.export_csv_button.configure(state=state)
        self.export_json_button.configure(state=state)

    def show_banner(
        self,
        message: str,
        *,
        kind: str = "info",
        action_text: str | None = None,
        on_action: Callable[[], None] | None = None,
    ) -> None:
        """Display a status, progress, or completion message with optional inline action."""
        self.banner.set_message(
            message,
            kind=kind,
            action_text=action_text,
            on_action=on_action,
        )

    def _populate_tree(self) -> None:
        previous = self.tree.selection()[0] if self.tree.selection() else None
        for item_id in self.tree.get_children():
            self.tree.delete(item_id)

        status_key = _FILTER_LABEL_TO_KEY.get(self.filter_var.get(), "all")
        raw_cat = self.category_filter_var.get()
        cat_key = "all" if (not raw_cat or raw_cat == "All") else raw_cat

        self._visible_items = filter_and_sort_preview_items(
            self._cached_rows,
            search_query=self.search_var.get(),
            status_filter=status_key,
            category_filter=cat_key,
            sort_column=self._sort_column,
            sort_descending=self._sort_descending,
        )
        self._entries_by_iid = {}
        self._rows_by_iid = {}
        for visible_idx, (iid, row, entry) in enumerate(self._visible_items):
            stripe = "odd" if visible_idx % 2 else "even"
            if row.outcome_key in ("conflict", "invalid"):
                tags = (stripe, row.outcome_key)
            elif row.outcome_key == "excluded":
                tags = (stripe, "excluded")
            elif row.outcome_key == "duplicate_rename":
                tags = (stripe, "renamed")
            elif row.outcome_key == "duplicate_skip":
                tags = (stripe, "skipped")
            elif row.outcome_key == "custom_include":
                tags = (stripe, "custom_include")
            else:
                tags = (stripe,)

            self.tree.insert(
                "",
                "end",
                iid=iid,
                values=(
                    row.source_name,
                    row.extension_display,
                    row.category,
                    row.destination_display,
                    row.rule_display,
                    row.status_label,
                    row.size_display,
                    row.detail,
                ),
                tags=tags,
            )
            self._entries_by_iid[iid] = entry
            self._rows_by_iid[iid] = row

        total = len(self._cached_rows)
        shown = len(self._visible_items)
        if total > 0 and shown == 0:
            self.count_var.set(f"Showing 0 of {total} files — no matching entries")
        else:
            self.count_var.set(f"Showing {shown} of {total} files")

        if previous and self.tree.exists(previous):
            self.tree.selection_set(previous)
        self._update_filter_section_title()
        self._sync_export_buttons()
        self._on_selection_changed()
        self._sync_empty_state()

    def _on_selection_changed(self, _event: tk.Event | None = None) -> None:
        sel = self.tree.selection()
        if not sel:
            self.details_button.configure(state="disabled")
            if self._cached_rows and not self._visible_items:
                self.detail_var.set(
                    "No files match the current search or filters. Click Clear to show all files."
                )
            else:
                self.detail_var.set(
                    "Select a file row to inspect why it matched, was excluded, renamed, or skipped."
                )
            return
        iid = sel[0]
        row = self._rows_by_iid.get(iid)
        if row is None:
            self.details_button.configure(state="disabled")
            return
        pri_note = f" (Pri {row.priority_display})" if row.priority_display != "—" else ""
        self.detail_var.set(
            f"{row.source_name} — {row.rule_display}{pri_note}: {row.detail or row.status_label}"
        )
        self.details_button.configure(state="normal")

    def selected_entry_details(self) -> str | None:
        sel = self.tree.selection()
        if not sel or self._current_plan is None:
            return None
        entry = self._entries_by_iid.get(sel[0])
        if entry is None:
            return None
        return format_plan_entry_details(entry, root=self._current_plan.root)

    def open_selected_details(self) -> None:
        details = self.selected_entry_details()
        if details is None:
            return
        DetailDialog(
            self,
            self._palette,
            title="Preview File Explanation",
            body_text=details,
        )

    def _refresh_category_options(self) -> None:
        cats = sorted({entry.category for _iid, _row, entry in self._cached_rows if entry.category})
        values = ("All", *cats)
        self.category_combo.configure(values=values)
        if self.category_filter_var.get() not in values:
            self._suspend_query = True
            try:
                self.category_filter_var.set("All")
            finally:
                self._suspend_query = False

    def show_plan(self, plan: OrganizationPlan, *, dry_run: bool = False) -> None:
        self._current_plan = plan
        rows: tuple[PlanRowView, ...] = format_plan_rows(plan)
        self._cached_rows = tuple(
            (f"entry_{idx}", row, entry)
            for idx, (row, entry) in enumerate(zip(rows, plan.entries, strict=True))
        )
        self._refresh_category_options()
        self._populate_tree()

        self.stat_total.set_value(str(plan.total_scanned))
        self.stat_ready.set_value(str(len(plan.actionable_entries)))
        self.stat_renamed.set_value(str(plan.renamed_count))
        self.stat_skipped.set_value(str(plan.skipped_count + plan.invalid_count))

        if plan.total_scanned == 0:
            self.step_bar.set_step(1)
            self.banner.set_message(
                "No top-level regular files were found in this folder.",
                kind="info",
            )
        else:
            self.step_bar.set_step(2 if not dry_run else 3)
            kind = "warning" if plan.has_errors else ("success" if dry_run else "info")
            self.banner.set_message(format_plan_summary(plan, dry_run=dry_run), kind=kind)

    def clear_plan(
        self, message: str = "Select a folder to preview files.", kind: str = "info"
    ) -> None:
        self._current_plan = None
        self._cached_rows = ()
        self._visible_items = ()
        self._entries_by_iid = {}
        self._rows_by_iid = {}
        self._refresh_category_options()
        for item_id in self.tree.get_children():
            self.tree.delete(item_id)
        self.stat_total.set_value("0")
        self.stat_ready.set_value("0")
        self.stat_renamed.set_value("0")
        self.stat_skipped.set_value("0")
        self.count_var.set("Showing 0 of 0 files")
        self.step_bar.set_step(0 if not self.folder_var.get() else 1)
        self.banner.set_message(message, kind=kind)
        self._update_filter_section_title()
        self._sync_export_buttons()
        self._on_selection_changed()
        self._sync_empty_state()

    def update_controls(
        self,
        *,
        busy: bool,
        has_folder: bool,
        has_actionable: bool,
        cancellable: bool = False,
    ) -> None:
        self._busy = busy
        normal_if_idle = "disabled" if busy else "normal"
        self.browse_button.configure(state=normal_if_idle)
        self.open_folder_button.configure(
            state="normal" if (not busy and has_folder and self._has_open_folder_cb) else "disabled"
        )
        self.strategy_combo.configure(state="disabled" if busy else "readonly")
        self.filter_combo.configure(state="disabled" if busy else "readonly")
        self.category_combo.configure(state="disabled" if busy else "readonly")
        self.search_entry.configure(state=normal_if_idle)
        self.clear_filters_button.configure(state=normal_if_idle)
        self.refresh_button.configure(state="normal" if (not busy and has_folder) else "disabled")
        self.dry_run_button.configure(state="normal" if (not busy and has_folder) else "disabled")
        self.organize_button.configure(
            state="normal" if (not busy and has_folder and has_actionable) else "disabled"
        )
        self.cancel_button.configure(state="normal" if (busy and cancellable) else "disabled")
        if self._organize_tooltip is not None:
            if busy:
                self._organize_tooltip.set_text(
                    "An operation is currently running. Wait or click Cancel."
                )
            elif not has_folder:
                self._organize_tooltip.set_text("Select a folder first using Browse...")
            elif not has_actionable:
                self._organize_tooltip.set_text(
                    "No files are currently ready to move. Check preview or Refresh."
                )
            else:
                self._organize_tooltip.set_text(
                    "Move ready files safely using no-clobber atomic operations."
                )
        self._sync_export_buttons()
        self._sync_empty_state()

    def set_workflow_step(self, index: int) -> None:
        """Advance the 5-step visual workflow indicator (0..4)."""
        self.step_bar.set_step(index)

    def apply_palette(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.header.apply_palette(palette)
        self.step_bar.apply_palette(palette)
        self._filter_section.apply_palette(palette)
        self._folder_card.apply_palette(palette)
        self._table_card.apply_palette(palette)
        self._detail_card.apply_palette(palette)
        self.stat_total.apply_palette(palette)
        self.stat_ready.apply_palette(palette)
        self.stat_renamed.apply_palette(palette)
        self.stat_skipped.apply_palette(palette)
        self.banner.apply_palette(palette)
        self.empty_state.apply_palette(palette)
        self._configure_tree_tags(palette)


__all__ = ["OrganizeView"]
