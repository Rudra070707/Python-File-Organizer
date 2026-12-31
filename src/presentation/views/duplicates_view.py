"""Exact Duplicate Finder view with multi-folder and recursive search (WP6-C2..C5)."""

from __future__ import annotations

import contextlib
import os
import tkinter as tk
from collections.abc import Callable, Sequence
from tkinter import ttk

if __package__ and __package__.count(".") >= 2:
    from ...core.duplicates import DuplicateGroup, DuplicateScanResult, DuplicateScanStatus
    from ..dialogs import DetailDialog
    from ..theme import ThemePalette
    from ..viewmodels import (
        DuplicateRowView,
        filter_duplicate_rows,
        flatten_duplicate_rows,
        format_bytes,
        format_directory_diagnostics,
        format_duplicate_group_details,
        format_duplicates_status_meta,
    )
    from ..widgets import (
        CardFrame,
        CollapsibleSection,
        StatCard,
        StatusBanner,
        ViewHeader,
        detach_destroyed_widget_tree,
        snapshot_widget_subtree,
    )
else:
    from core.duplicates import DuplicateGroup, DuplicateScanResult, DuplicateScanStatus
    from presentation.dialogs import DetailDialog
    from presentation.theme import ThemePalette
    from presentation.viewmodels import (
        DuplicateRowView,
        filter_duplicate_rows,
        flatten_duplicate_rows,
        format_bytes,
        format_directory_diagnostics,
        format_duplicate_group_details,
        format_duplicates_status_meta,
    )
    from presentation.widgets import (
        CardFrame,
        CollapsibleSection,
        StatCard,
        StatusBanner,
        ViewHeader,
        detach_destroyed_widget_tree,
        snapshot_widget_subtree,
    )

_MIN_SIZE_OPTIONS: tuple[tuple[str, int], ...] = (
    ("All sizes", 0),
    ("≥ 1 KB", 1024),
    ("≥ 100 KB", 100 * 1024),
    ("≥ 1 MB", 1024 * 1024),
    ("≥ 10 MB", 10 * 1024 * 1024),
    ("≥ 100 MB", 100 * 1024 * 1024),
)
_MIN_SIZE_MAP: dict[str, int] = dict(_MIN_SIZE_OPTIONS)


class DuplicatesView(ttk.Frame):
    """Grouped duplicate report with explicit manual selection and safe quarantine.

    Safety invariants:
        - All files start unselected on every scan (zero auto-selection).
        - Selection is invalidated whenever a new scan result arrives or clears.
        - Hard-link aliases cannot be selected as independent copies.
        - At least one physical file must remain unselected in every group before
          ``Quarantine Selected`` enables (also re-enforced in ``QuarantineService``).
        - NO Delete, Remove, Purge, or Auto-clean actions exist.
    """

    def __init__(
        self,
        master: tk.Misc,
        palette: ThemePalette,
        *,
        initial_folder: str | None = None,
        initial_folders: Sequence[str] = (),
        platform_undo_supported: bool = True,
        on_browse: Callable[[], None],
        on_add_multiple: Callable[[], None] | None = None,
        on_remove_folder: Callable[[str], None] | None = None,
        on_clear_folders: Callable[[], None] | None = None,
        on_recursive_change: Callable[[bool], None] | None = None,
        on_scan: Callable[[], None],
        on_cancel: Callable[[], None],
        on_clear: Callable[[], None] | None = None,
        on_export_csv: Callable[[], None] | None = None,
        on_export_json: Callable[[], None] | None = None,
        on_quarantine: Callable[[], None] | None = None,
        on_open_quarantine: Callable[[], None] | None = None,
        on_context_help: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(master, style="TFrame")
        self._palette = palette
        self._platform_undo_supported = platform_undo_supported
        self._on_clear = on_clear
        self._on_remove_folder = on_remove_folder
        self._on_clear_folders = on_clear_folders
        self._on_recursive_change = on_recursive_change
        self._selected_folders: list[str] = (
            list(initial_folders)
            if initial_folders
            else ([initial_folder] if initial_folder else [])
        )
        self._result: DuplicateScanResult | None = None
        self._groups_by_id: dict[str, DuplicateGroup] = {}
        self._all_rows: tuple[DuplicateRowView, ...] = ()
        self._rows_by_iid: dict[str, DuplicateRowView] = {}
        self._selected_paths: set[str] = set()
        self._last_quarantine_dir: str | None = None
        self._busy = False
        self._cancellable = False
        self._recovery_blocked = False
        self._result_stale = False
        self._suspend_filters = False

        # Header with contextual help (?) button & explicit non-recursive toggle
        self.header = ViewHeader(
            self,
            palette,
            title="Duplicate Finder",
            subtitle=(
                "Find exact SHA-256 duplicates across one or multiple folders "
                "(read-only; never deletes)."
            ),
            on_context_help=on_context_help,
        )
        self.header.pack(fill="x", pady=(0, 6))
        self.recursive_var = tk.BooleanVar(value=False)
        self.recursive_check = ttk.Checkbutton(
            self.header.actions_frame,
            text="Include subfolders",
            variable=self.recursive_var,
            command=self._handle_recursive_toggle,
        )
        self.recursive_check.pack(side="right", anchor="s", padx=(8, 0), pady=(0, 2))

        # Scan roots & action card
        self._folder_card = CardFrame(self, palette, padding=7)
        self._folder_card.pack(fill="x", pady=(0, 4))

        row1 = ttk.Frame(self._folder_card.body, style="Surface.TFrame")
        row1.pack(fill="x")
        self.folder_var = tk.StringVar(value="")
        self.roots_summary_var = tk.StringVar(value="Scan Folders (0)  •  None selected")
        ttk.Label(row1, textvariable=self.roots_summary_var, style="Card.TLabel").pack(
            side="left", fill="x", expand=True, padx=(0, 6)
        )
        self.clear_folders_button = ttk.Button(
            row1,
            text="Clear Folders",
            style="Compact.TButton",
            command=self._handle_clear_folders,
            state="disabled",
        )
        self.clear_folders_button.pack(side="right")
        self.remove_folder_button = ttk.Button(
            row1,
            text="Remove",
            style="Compact.TButton",
            command=self._handle_remove_selected_folder,
            state="disabled",
        )
        self.remove_folder_button.pack(side="right", padx=(0, 4))
        self.add_multiple_button = ttk.Button(
            row1,
            text="Add Multiple...",
            style="Compact.TButton",
            command=on_add_multiple or on_browse,
        )
        self.add_multiple_button.pack(side="right", padx=(0, 4))
        self.browse_button = ttk.Button(
            row1, text="Add Folder...", style="Compact.TButton", command=on_browse
        )
        self.browse_button.pack(side="right", padx=(0, 4))

        list_wrap = ttk.Frame(self._folder_card.body, style="Surface.TFrame")
        list_wrap.pack(fill="x", pady=(4, 0))
        self.roots_listbox = tk.Listbox(
            list_wrap,
            height=3,
            selectmode="single",
            exportselection=False,
            activestyle="none",
            borderwidth=1,
            relief="solid",
            highlightthickness=0,
        )
        roots_vs = ttk.Scrollbar(list_wrap, orient="vertical", command=self.roots_listbox.yview)
        roots_hs = ttk.Scrollbar(list_wrap, orient="horizontal", command=self.roots_listbox.xview)
        self.roots_listbox.configure(yscrollcommand=roots_vs.set, xscrollcommand=roots_hs.set)
        self.roots_listbox.grid(row=0, column=0, sticky="ew")
        roots_vs.grid(row=0, column=1, sticky="ns")
        roots_hs.grid(row=1, column=0, sticky="ew")
        list_wrap.columnconfigure(0, weight=1)
        self.roots_listbox.bind(
            "<<ListboxSelect>>",
            lambda _e: self._sync_root_buttons(),
        )
        self.roots_listbox.bind("<Delete>", lambda _e: self._handle_remove_selected_folder())
        self._apply_roots_listbox_palette(palette)

        row2 = ttk.Frame(self._folder_card.body, style="Surface.TFrame")
        row2.pack(fill="x", pady=(4, 0))
        self.clear_button = ttk.Button(
            row2,
            text="Clear",
            style="Compact.TButton",
            command=self._handle_clear,
            state="disabled",
        )
        self.clear_button.pack(side="right")
        self.export_json_button = ttk.Button(
            row2,
            text="Export JSON",
            style="Compact.TButton",
            command=on_export_json or (lambda: None),
            state="disabled",
        )
        self.export_json_button.pack(side="right", padx=(0, 4))
        self.export_csv_button = ttk.Button(
            row2,
            text="Export CSV",
            style="Compact.TButton",
            command=on_export_csv or (lambda: None),
            state="disabled",
        )
        self.export_csv_button.pack(side="right", padx=(0, 4))
        self.cancel_button = ttk.Button(
            row2,
            text="Cancel",
            style="CompactDanger.TButton",
            command=on_cancel,
            state="disabled",
        )
        self.cancel_button.pack(side="right", padx=(0, 4))
        self.scan_button = ttk.Button(
            row2, text="Start Scan", style="CompactAccent.TButton", command=on_scan
        )
        self.scan_button.pack(side="right", padx=(0, 4))

        self.meta_var = tk.StringVar(value="Not scanned  •  SHA-256")
        ttk.Label(row2, textvariable=self.meta_var, style="CardMuted.TLabel").pack(
            side="left", fill="x", expand=True, padx=(0, 8)
        )

        # Summary stat cards
        stats = ttk.Frame(self, style="TFrame")
        stats.pack(fill="x", pady=(0, 4))
        for col in range(4):
            stats.columnconfigure(col, weight=1, uniform="dup_stats")

        self.stat_groups = StatCard(stats, palette, "Duplicate groups", "0")
        self.stat_files = StatCard(stats, palette, "Duplicate files", "0")
        self.stat_reclaimable = StatCard(stats, palette, "Reclaimable (logical)", "0 B")
        self.stat_hashed = StatCard(stats, palette, "Files hashed", "0")
        self.stat_groups.grid(row=0, column=0, sticky="ew", padx=(0, 4))
        self.stat_files.grid(row=0, column=1, sticky="ew", padx=2)
        self.stat_reclaimable.grid(row=0, column=2, sticky="ew", padx=2)
        self.stat_hashed.grid(row=0, column=3, sticky="ew", padx=(4, 0))

        self.secondary_meta_var = tk.StringVar(
            value="Examined: 0  •  Unique skipped: 0  •  Hard-links: 0  •  Skipped: 0  •  Errors: 0"
        )
        self._secondary_meta_label = ttk.Label(
            self, textvariable=self.secondary_meta_var, style="StatLabel.TLabel"
        )
        self._secondary_meta_label.configure(background=palette.bg)
        self._secondary_meta_label.pack(anchor="w", pady=(0, 3))

        # Safety + status banner
        self.safety_banner = StatusBanner(
            self,
            palette,
            message=(
                "No files are automatically selected or deleted. "
                "Manually select copies to move to reversible quarantine (Undo in History)."
            ),
            kind="info",
        )
        self.safety_banner.pack(fill="x", pady=(0, 5))

        # Quarantine selection bar
        sel_bar = ttk.Frame(self, style="TFrame")
        sel_bar.pack(fill="x", pady=(0, 5))
        self.quarantine_button = ttk.Button(
            sel_bar,
            text="Quarantine Selected",
            style="CompactAccent.TButton",
            command=on_quarantine or (lambda: None),
            state="disabled",
        )
        self.quarantine_button.pack(side="right")
        self.open_quarantine_button = ttk.Button(
            sel_bar,
            text="Open Quarantine",
            style="Compact.TButton",
            command=on_open_quarantine or (lambda: None),
            state="disabled",
        )
        self.open_quarantine_button.pack(side="right", padx=(0, 4))
        self.clear_selection_button = ttk.Button(
            sel_bar,
            text="Clear Selection",
            style="Compact.TButton",
            command=self.clear_selection,
            state="disabled",
        )
        self.clear_selection_button.pack(side="right", padx=(0, 4))
        self.toggle_select_button = ttk.Button(
            sel_bar,
            text="Toggle Select",
            style="Compact.TButton",
            command=self.toggle_focused_row_selection,
            state="disabled",
        )
        self.toggle_select_button.pack(side="right", padx=(0, 6))

        self.selection_var = tk.StringVar(value="Selected: 0 file(s) (0 B)")
        self._selection_label = ttk.Label(sel_bar, textvariable=self.selection_var, style="TLabel")
        self._selection_label.pack(side="left", fill="x", expand=True)

        # Search & filter bar (expanded by default; active count remains visible if collapsed)
        self._filter_section = CollapsibleSection(
            self,
            palette,
            "Search & Filters",
            expanded=True,
            surface_bg=False,
        )
        self._filter_section.pack(fill="x", pady=(0, 5))
        filter_bar = ttk.Frame(self._filter_section.content, style="TFrame")
        filter_bar.pack(fill="x")

        ttk.Label(filter_bar, text="Search:", style="TLabel").pack(side="left", padx=(0, 4))
        self.search_var = tk.StringVar(value="")
        self.search_entry = ttk.Entry(filter_bar, textvariable=self.search_var, width=10)
        self.search_entry.pack(side="left", fill="x", expand=True, padx=(0, 5))
        self._search_trace_id: str | None = self.search_var.trace_add(
            "write", lambda *_a: self._apply_filters()
        )
        self.bind("<Destroy>", self._cleanup_traces, add="+")

        self.diagnostics_button = ttk.Button(
            filter_bar,
            text="Diagnostics",
            style="Compact.TButton",
            command=self.open_diagnostics_dialog,
            state="disabled",
        )
        self.diagnostics_button.pack(side="right")

        self.details_button = ttk.Button(
            filter_bar,
            text="Details",
            style="Compact.TButton",
            command=self.open_selected_group_details,
            state="disabled",
        )
        self.details_button.pack(side="right", padx=(0, 4))

        self.reset_filters_button = ttk.Button(
            filter_bar, text="Reset", style="Compact.TButton", command=self.clear_filters
        )
        self.reset_filters_button.pack(side="right", padx=(0, 4))

        self.group_var = tk.StringVar(value="All")
        self.group_combo = ttk.Combobox(
            filter_bar, textvariable=self.group_var, values=("All",), state="readonly", width=7
        )
        self.group_combo.pack(side="right", padx=(0, 4))
        self.group_combo.bind("<<ComboboxSelected>>", lambda _e: self._apply_filters())
        ttk.Label(filter_bar, text="Group:", style="TLabel").pack(side="right", padx=(0, 3))

        self.min_size_var = tk.StringVar(value=_MIN_SIZE_OPTIONS[0][0])
        self.min_size_combo = ttk.Combobox(
            filter_bar,
            textvariable=self.min_size_var,
            values=tuple(label for label, _b in _MIN_SIZE_OPTIONS),
            state="readonly",
            width=8,
        )
        self.min_size_combo.pack(side="right", padx=(0, 4))
        self.min_size_combo.bind("<<ComboboxSelected>>", lambda _e: self._apply_filters())
        ttk.Label(filter_bar, text="Min:", style="TLabel").pack(side="right", padx=(0, 3))

        # Grouped duplicates table with explicit checkbox column
        table_wrap = ttk.Frame(self, style="TFrame")
        table_wrap.pack(fill="both", expand=True)
        cols = ("sel", "group", "name", "size", "sha256", "modified", "location")
        self.tree = ttk.Treeview(table_wrap, columns=cols, show="headings", selectmode="browse")
        for col, heading, width, anchor, minw in (
            ("sel", "Pick", 48, "center", 46),
            ("group", "Group", 74, "w", 64),
            ("name", "File Name", 190, "w", 115),
            ("size", "Size", 78, "e", 64),
            ("sha256", "SHA-256", 104, "w", 88),
            ("modified", "Modified", 136, "w", 105),
            ("location", "Location", 155, "w", 95),
        ):
            self.tree.heading(col, text=heading, anchor=anchor)
            self.tree.column(col, width=width, anchor=anchor, minwidth=minw)

        v_scroll = ttk.Scrollbar(table_wrap, orient="vertical", command=self.tree.yview)
        h_scroll = ttk.Scrollbar(table_wrap, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=v_scroll.set, xscrollcommand=h_scroll.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        v_scroll.grid(row=0, column=1, sticky="ns")
        h_scroll.grid(row=1, column=0, sticky="ew")
        table_wrap.rowconfigure(0, weight=1)
        table_wrap.columnconfigure(0, weight=1)

        self.tree.bind("<<TreeviewSelect>>", lambda _e: self._sync_selection_controls())
        self.tree.bind("<Button-1>", self._handle_tree_click)
        self.tree.bind("<space>", self._handle_space_toggle)
        self.tree.bind("<Double-1>", lambda _e: self.open_selected_group_details())
        self._apply_tree_tags(palette)

        self._render_roots_listbox()
        self.show_empty_state(
            "No files are automatically selected or deleted. "
            "Add one or more folders and click Start Scan."
        )
        self.update_controls(
            busy=False,
            has_folder=bool(self._selected_folders),
            cancellable=False,
        )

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
            return
        self._widget_destroyed = True
        self._cleanup_traces()
        descendants = snapshot_widget_subtree(self)
        try:
            super().destroy()
        finally:
            detach_destroyed_widget_tree(descendants)
            self.master = None  # type: ignore[assignment]

    # ================================================================
    # PUBLIC PROPERTIES & SELECTION API
    # ================================================================

    @property
    def current_result(self) -> DuplicateScanResult | None:
        return self._result

    @property
    def is_result_stale(self) -> bool:
        """Return True when the displayed scan result is invalidated by subsequent changes."""
        return self._result_stale

    @property
    def visible_row_count(self) -> int:
        return len(self.tree.get_children())

    @property
    def selected_paths(self) -> tuple[str, ...]:
        """Return explicitly selected file paths in deterministic order."""
        return tuple(sorted(self._selected_paths))

    @property
    def last_quarantine_dir(self) -> str | None:
        return self._last_quarantine_dir

    def set_last_quarantine_dir(self, path: str | None) -> None:
        self._last_quarantine_dir = path
        self.update_controls(
            busy=self._busy, has_folder=bool(self.folder_var.get()), cancellable=self._cancellable
        )

    def set_recovery_blocked(self, blocked: bool) -> None:
        self._recovery_blocked = blocked
        self.update_controls(
            busy=self._busy, has_folder=bool(self.folder_var.get()), cancellable=self._cancellable
        )

    def mark_result_stale(self) -> None:
        self._result_stale = True
        self._selected_paths.clear()
        self._refresh_selection_summary()
        self._apply_filters()
        self.update_controls(
            busy=self._busy, has_folder=bool(self.folder_var.get()), cancellable=self._cancellable
        )

    @property
    def selected_folders(self) -> tuple[str, ...]:
        """Return currently selected scan root folders in display order."""
        return tuple(self._selected_folders)

    @property
    def recursive_enabled(self) -> bool:
        """Return True when the user explicitly opted into recursive subfolder scanning."""
        return bool(self.recursive_var.get())

    def set_recursive(self, enabled: bool) -> None:
        """Update the recursive toggle state and invalidate stale results on mode change."""
        new_val = bool(enabled)
        changed = new_val != bool(self.recursive_var.get())
        self.recursive_var.set(new_val)
        self._render_roots_listbox()
        if changed and self._result is not None:
            if self._on_recursive_change is not None:
                self._on_recursive_change(new_val)
            else:
                self.mark_result_stale()

    def _handle_recursive_toggle(self) -> None:
        enabled = bool(self.recursive_var.get())
        self._render_roots_listbox()
        if self._on_recursive_change is not None:
            self._on_recursive_change(enabled)
        elif self._result is not None:
            self.mark_result_stale()

    @property
    def _is_multi_folder_result(self) -> bool:
        return bool(self._result is not None and self._result.is_multi_folder)

    @property
    def _quarantine_blocked_by_scope(self) -> bool:
        return bool(
            self._result is not None and (self._result.is_multi_folder or self._result.recursive)
        )

    @property
    def _quarantine_allowed_for_result(self) -> bool:
        return (
            self._platform_undo_supported
            and self._result is not None
            and not self._quarantine_blocked_by_scope
            and not self._result_stale
            and not self._recovery_blocked
        )

    def _apply_roots_listbox_palette(self, palette: ThemePalette) -> None:
        self.roots_listbox.configure(
            bg=palette.surface,
            fg=palette.text,
            selectbackground=palette.tree_select_bg,
            selectforeground=palette.tree_select_fg,
            highlightbackground=palette.border,
            highlightcolor=palette.accent,
        )

    def _render_roots_listbox(self) -> None:
        self.roots_listbox.delete(0, "end")
        for folder in self._selected_folders:
            self.roots_listbox.insert("end", folder)
        count = len(self._selected_folders)
        mode_text = "Include subfolders" if self.recursive_var.get() else "Top-level only"
        if count == 0:
            self.roots_summary_var.set(f"Scan Folders (0)  •  {mode_text}")
            self.folder_var.set("")
        elif count == 1:
            self.roots_summary_var.set(f"Scan Folders (1)  •  Single-folder ({mode_text})")
            self.folder_var.set(self._selected_folders[0])
        else:
            self.roots_summary_var.set(f"Scan Folders ({count})  •  Multi-folder ({mode_text})")
            self.folder_var.set(f"{count} folders selected")
        self._sync_root_buttons()

    def _sync_root_buttons(self) -> None:
        has_roots = bool(self._selected_folders)
        has_list_sel = bool(self.roots_listbox.curselection())
        self.remove_folder_button.configure(
            state="normal" if (has_list_sel and not self._busy) else "disabled"
        )
        self.clear_folders_button.configure(
            state="normal" if (has_roots and not self._busy) else "disabled"
        )

    def _handle_remove_selected_folder(self) -> None:
        if self._busy:
            return
        sel = self.roots_listbox.curselection()
        if not sel:
            return
        idx = int(sel[0])
        if 0 <= idx < len(self._selected_folders):
            target = self._selected_folders[idx]
            if self._on_remove_folder is not None:
                self._on_remove_folder(target)
            else:
                self._selected_folders.pop(idx)
                self._render_roots_listbox()
                self.update_controls(
                    busy=self._busy,
                    has_folder=bool(self._selected_folders),
                    cancellable=self._cancellable,
                )

    def _handle_clear_folders(self) -> None:
        if self._busy or not self._selected_folders:
            return
        if self._on_clear_folders is not None:
            self._on_clear_folders()
        else:
            self.set_folders(())

    def set_folders(self, folders: Sequence[str]) -> None:
        """Replace displayed scan roots with ``folders`` and sync control states."""
        self._selected_folders = list(folders)
        self._render_roots_listbox()
        self.update_controls(
            busy=self._busy,
            has_folder=bool(self._selected_folders),
            cancellable=self._cancellable,
        )

    def set_path_selected(self, path: str, selected: bool) -> bool:
        """Explicitly select or unselect one verified duplicate path (single non-recursive only)."""
        if self._result is None or self._result_stale or self._quarantine_blocked_by_scope:
            return False
        norm = os.path.normcase(path)
        target_row = next(
            (r for r in self._all_rows if os.path.normcase(r.full_path) == norm),
            None,
        )
        if target_row is None or target_row.is_alias:
            return False
        if selected:
            self._selected_paths.add(target_row.full_path)
        else:
            self._selected_paths.discard(target_row.full_path)
        self._update_row_checkbox(target_row.iid, target_row.full_path in self._selected_paths)
        self._refresh_selection_summary()
        self.update_controls(
            busy=self._busy, has_folder=bool(self.folder_var.get()), cancellable=self._cancellable
        )
        return True

    def clear_selection(self) -> None:
        self._selected_paths.clear()
        for iid, row in self._rows_by_iid.items():
            self._update_row_checkbox(iid, False)
            tag = (
                "alias" if row.is_alias else ("grp_even" if row.group_index % 2 == 0 else "grp_odd")
            )
            self.tree.item(iid, tags=(tag,))
        self._refresh_selection_summary()
        self.update_controls(
            busy=self._busy, has_folder=bool(self.folder_var.get()), cancellable=self._cancellable
        )

    def toggle_focused_row_selection(self) -> None:
        selected = self.tree.selection()
        if not selected:
            return
        row = self._rows_by_iid.get(selected[0])
        if row is None or row.is_alias:
            return
        currently_picked = row.full_path in self._selected_paths
        self.set_path_selected(row.full_path, not currently_picked)

    def _selection_preserves_groups(self) -> tuple[bool, str | None]:
        if (
            not self._selected_paths
            or self._result is None
            or self._result_stale
            or self._quarantine_blocked_by_scope
        ):
            return (False, None)
        selected_norm = {os.path.normcase(p) for p in self._selected_paths}
        for group in self._result.groups:
            group_phys = {
                (e.identity.dev, e.identity.ino)
                for e in group.files
                if e.identity is not None and e.identity.ino > 0
            }
            picked_phys = {
                (e.identity.dev, e.identity.ino)
                for e in group.files
                if os.path.normcase(e.path) in selected_norm
                and e.identity is not None
                and e.identity.ino > 0
            }
            if picked_phys and len(group_phys - picked_phys) < 1:
                return (
                    False,
                    f"Group {group.group_id} must keep at least one copy outside quarantine.",
                )
        return (True, None)

    def _refresh_selection_summary(self) -> None:
        norm_sel = {os.path.normcase(p) for p in self._selected_paths}
        sel_bytes = sum(
            r.size_bytes for r in self._all_rows if os.path.normcase(r.full_path) in norm_sel
        )
        ok, problem = self._selection_preserves_groups()
        if not self._platform_undo_supported:
            self.selection_var.set("Quarantine disabled (POSIX Undo unsupported)")
        elif self._is_multi_folder_result:
            self.selection_var.set("Multi-folder (read-only; quarantine off)")
        elif self._result is not None and self._result.recursive:
            self.selection_var.set("Recursive (read-only; quarantine off)")
        elif self._selected_paths and not ok and problem:
            self.selection_var.set(f"Selected: {len(self._selected_paths)} — {problem}")
        else:
            self.selection_var.set(
                f"Selected: {len(self._selected_paths)} file(s) ({format_bytes(sel_bytes)})"
            )

    def _update_row_checkbox(self, iid: str, checked: bool) -> None:
        if not self.tree.exists(iid):
            return
        vals = list(self.tree.item(iid, "values"))
        if not vals:
            return
        row = self._rows_by_iid.get(iid)
        locked = (row is not None and row.is_alias) or self._quarantine_blocked_by_scope
        vals[0] = "—" if locked else ("\u2611" if checked else "\u2610")
        self.tree.item(iid, values=vals)

    def _handle_tree_click(self, event: tk.Event) -> None:
        col = self.tree.identify_column(event.x)
        if col != "#1" or self._quarantine_blocked_by_scope:
            return
        iid = self.tree.identify_row(event.y)
        if not iid:
            return
        row = self._rows_by_iid.get(iid)
        if row is None or row.is_alias:
            return
        self.tree.selection_set(iid)
        self.set_path_selected(row.full_path, row.full_path not in self._selected_paths)

    def _handle_space_toggle(self, _event: tk.Event) -> str:
        if not self._quarantine_blocked_by_scope:
            self.toggle_focused_row_selection()
        return "break"

    # ================================================================
    # STATE & DISPLAY
    # ================================================================

    def set_folder(self, folder: str | None) -> None:
        self.set_folders((folder,) if folder else ())

    def active_filter_count(self) -> int:
        """Count genuinely active non-default Duplicate Finder filters."""
        count = 0
        if self.search_var.get().strip():
            count += 1
        if self.min_size_var.get() != _MIN_SIZE_OPTIONS[0][0]:
            count += 1
        raw_group = self.group_var.get()
        if raw_group and raw_group != "All":
            count += 1
        return count

    def _update_filter_section_title(self) -> None:
        active = self.active_filter_count()
        title = f"Search & Filters ({active} active)" if active > 0 else "Search & Filters"
        self._filter_section.set_title(title)

    def show_banner(
        self,
        message: str,
        *,
        kind: str = "info",
        action_text: str | None = None,
        on_action: Callable[[], None] | None = None,
    ) -> None:
        self.safety_banner.set_message(
            message,
            kind=kind,
            action_text=action_text,
            on_action=on_action,
        )

    def show_empty_state(self, message: str, *, kind: str = "info") -> None:
        self._result = None
        self._result_stale = False
        self._groups_by_id = {}
        self._all_rows = ()
        self._rows_by_iid = {}
        self._selected_paths.clear()
        self.stat_groups.set_value("0")
        self.stat_files.set_value("0")
        self.stat_reclaimable.set_value("0 B")
        self.stat_hashed.set_value("0")
        self.secondary_meta_var.set(
            "Examined: 0  •  Unique skipped: 0  •  Hard-links: 0  •  Skipped: 0  •  Errors: 0"
        )
        self.meta_var.set("Not scanned  •  SHA-256")
        self.tree.delete(*self.tree.get_children())
        self.group_combo.configure(values=("All",))
        self.group_var.set("All")
        self._update_filter_section_title()
        self.safety_banner.set_message(message, kind=kind)
        self._refresh_selection_summary()
        self._sync_selection_controls()
        self.update_controls(
            busy=self._busy, has_folder=bool(self.folder_var.get()), cancellable=self._cancellable
        )

    def show_result(self, result: DuplicateScanResult) -> None:
        # Every new scan explicitly clears prior selection (no auto-selection!).
        self._result = result
        self._result_stale = False
        self._selected_paths.clear()
        self._groups_by_id = {g.group_id: g for g in result.groups}
        self._all_rows = flatten_duplicate_rows(result)

        self.stat_groups.set_value(f"{result.group_count:,}")
        self.stat_files.set_value(f"{result.duplicate_file_count:,}")
        self.stat_reclaimable.set_value(format_bytes(result.potentially_reclaimable_bytes))
        self.stat_hashed.set_value(f"{result.files_hashed:,}")
        self.meta_var.set(format_duplicates_status_meta(result))
        dir_err_total = result.directories_failed + result.directories_unstable
        dirs_part = f"Dirs: {result.directories_scanned:,}  •  " if result.recursive else ""
        dir_err_part = f"Dir issues: {dir_err_total:,}  •  " if dir_err_total > 0 else ""
        self.secondary_meta_var.set(
            f"{dirs_part}Examined: {result.files_examined:,}  •  "
            f"Unique skipped: {result.unique_size_skipped_count:,}  •  "
            f"Hard-links: {result.hard_link_alias_count:,}  •  "
            f"{dir_err_part}"
            f"Skipped: {result.files_skipped:,}  •  "
            f"Errors: {result.files_inaccessible:,}"
        )

        if not self._platform_undo_supported:
            self.safety_banner.set_message(
                "Duplicate quarantine and persistent Undo are disabled on POSIX. "
                "Read-only detection remains available.",
                kind="warning",
            )
        elif result.is_multi_folder and result.status is DuplicateScanStatus.PARTIAL:
            self.safety_banner.set_message(
                f"Partial multi-folder scan ({result.roots_completed}/"
                f"{len(result.root_folders)} folders; {dir_err_total} dir issue(s), "
                f"{result.files_inaccessible} inaccessible, {len(result.unstable_files)} unstable). "
                "Click Diagnostics for details. Quarantine is disabled.",
                kind="warning",
            )
        elif result.is_multi_folder:
            extra = f" Note: {result.warnings[0]}" if result.warnings else ""
            self.safety_banner.set_message(
                "Multi-folder results ready (read-only). Quarantine is disabled for multi-folder "
                "scans to preserve same-volume Undo safety; scan a single folder to quarantine."
                f"{extra}",
                kind="warning" if result.warnings else "info",
            )
        elif result.recursive and result.status is DuplicateScanStatus.PARTIAL:
            self.safety_banner.set_message(
                f"Partial recursive scan ({dir_err_total} dir issue(s), "
                f"{result.files_inaccessible} inaccessible, {len(result.unstable_files)} unstable). "
                "Click Diagnostics for details. Quarantine is disabled for recursive scans.",
                kind="warning",
            )
        elif result.recursive:
            self.safety_banner.set_message(
                "Recursive scan complete (read-only). Turn off 'Include subfolders' and scan a "
                "single folder to quarantine copies.",
                kind="warning" if result.warnings else "info",
            )
        elif result.status is DuplicateScanStatus.PARTIAL:
            self.safety_banner.set_message(
                f"Partial scan ({result.files_inaccessible} inaccessible, "
                f"{len(result.unstable_files)} unstable). Manually pick copies to quarantine "
                "(no automatic deletion).",
                kind="warning",
            )
        elif result.group_count == 0:
            self.safety_banner.set_message(
                "No exact duplicate files found. No files were moved, renamed, or deleted.",
                kind="success",
            )
        elif result.warnings:
            self.safety_banner.set_message(
                f"Click Pick (☐) or press Space to select copies for reversible quarantine. "
                f"Note: {result.warnings[0]}",
                kind="warning",
            )
        else:
            self.safety_banner.set_message(
                "No files are auto-selected or deleted. Click Pick (☐) or press Space to select "
                "copies for reversible quarantine (Undo in History).",
                kind="info",
            )

        self._suspend_filters = True
        try:
            group_ids = ["All", *[g.group_id for g in result.groups]]
            self.group_combo.configure(values=group_ids)
            if self.group_var.get() not in group_ids:
                self.group_var.set("All")
        finally:
            self._suspend_filters = False

        self._apply_filters()
        self._refresh_selection_summary()
        self.update_controls(
            busy=self._busy, has_folder=bool(self.folder_var.get()), cancellable=self._cancellable
        )

    def clear_filters(self) -> None:
        self._suspend_filters = True
        try:
            self.search_var.set("")
            self.min_size_var.set(_MIN_SIZE_OPTIONS[0][0])
            self.group_var.set("All")
        finally:
            self._suspend_filters = False
        self._apply_filters()

    def _handle_clear(self) -> None:
        self.clear_filters()
        if self._on_clear is not None:
            self._on_clear()
        else:
            self.show_empty_state(
                "No files are automatically selected or deleted. "
                "Select a folder and click Start Scan."
            )

    def _apply_filters(self) -> None:
        if self._suspend_filters:
            return
        self._update_filter_section_title()
        self.tree.delete(*self.tree.get_children())
        self._rows_by_iid = {}
        if self._result is None:
            self._sync_selection_controls()
            return

        min_bytes = _MIN_SIZE_MAP.get(self.min_size_var.get(), 0)
        gf = self.group_var.get()
        visible = filter_duplicate_rows(
            self._all_rows,
            search_query=self.search_var.get(),
            min_size_bytes=min_bytes,
            group_filter="all" if gf == "All" else gf,
        )
        for row in visible:
            self._rows_by_iid[row.iid] = row
            picked = row.full_path in self._selected_paths
            locked = row.is_alias or self._quarantine_blocked_by_scope
            pick_glyph = "—" if locked else ("\u2611" if picked else "\u2610")
            tag = (
                "alias" if row.is_alias else ("grp_even" if row.group_index % 2 == 0 else "grp_odd")
            )
            group_display = f"{row.group_id}*" if row.is_alias else row.group_id
            self.tree.insert(
                "",
                "end",
                iid=row.iid,
                values=(
                    pick_glyph,
                    group_display,
                    row.filename,
                    row.size_display,
                    row.sha256_short,
                    row.modified_display,
                    row.location_display,
                ),
                tags=(tag,),
            )
        self._sync_selection_controls()

    def _sync_selection_controls(self) -> None:
        selected = self.tree.selection()
        has_sel = bool(selected and self._result)
        self.details_button.configure(state="normal" if has_sel else "disabled")
        can_toggle = False
        if (
            has_sel
            and not self._busy
            and not self._result_stale
            and not self._quarantine_blocked_by_scope
            and self._platform_undo_supported
        ):
            row = self._rows_by_iid.get(selected[0])
            can_toggle = bool(row is not None and not row.is_alias)
        self.toggle_select_button.configure(state="normal" if can_toggle else "disabled")

    def open_selected_group_details(self) -> None:
        if self._result is None:
            return
        selected = self.tree.selection()
        if not selected:
            return
        row = self._rows_by_iid.get(selected[0])
        if row is None:
            return
        group = self._groups_by_id.get(row.group_id)
        if group is None:
            return
        DetailDialog(
            self,
            self._palette,
            title=f"Duplicate Group Details — {group.group_id}",
            body_text=format_duplicate_group_details(
                group,
                unstable_warnings=self._result.warnings,
                selected_paths=self._selected_paths,
                root_folders=self._result.root_folders,
                recursive=self._result.recursive,
            ),
        )

    def open_diagnostics_dialog(self) -> None:
        """Open directory and root traversal diagnostics for the current scan result."""
        if self._result is None:
            return
        DetailDialog(
            self,
            self._palette,
            title="Duplicate Scan Diagnostics",
            body_text=format_directory_diagnostics(self._result),
        )

    def update_controls(self, *, busy: bool, has_folder: bool, cancellable: bool) -> None:
        self._busy = busy
        self._cancellable = cancellable
        has_result = self._result is not None
        preserves, _why = self._selection_preserves_groups()
        can_quarantine = (
            not busy
            and self._quarantine_allowed_for_result
            and has_result
            and bool(self._selected_paths)
            and preserves
        )
        self.browse_button.configure(state="disabled" if busy else "normal")
        self.add_multiple_button.configure(state="disabled" if busy else "normal")
        self.recursive_check.configure(state="disabled" if busy else "normal")
        self._sync_root_buttons()
        self.scan_button.configure(state="normal" if (has_folder and not busy) else "disabled")
        self.cancel_button.configure(state="normal" if (busy and cancellable) else "disabled")
        can_export = has_result and not busy and not self._result_stale
        self.export_csv_button.configure(state="normal" if can_export else "disabled")
        self.export_json_button.configure(state="normal" if can_export else "disabled")
        self.clear_button.configure(state="normal" if (has_result and not busy) else "disabled")
        self.diagnostics_button.configure(
            state="normal" if (has_result and not busy) else "disabled"
        )
        self.clear_selection_button.configure(
            state="normal" if (self._selected_paths and not busy) else "disabled"
        )
        self.quarantine_button.configure(state="normal" if can_quarantine else "disabled")
        self.open_quarantine_button.configure(
            state="normal" if (self._last_quarantine_dir and not busy) else "disabled"
        )
        self._sync_selection_controls()

    def _apply_tree_tags(self, palette: ThemePalette) -> None:
        self.tree.tag_configure("grp_even", background=palette.surface, foreground=palette.text)
        self.tree.tag_configure(
            "grp_odd", background=palette.tree_stripe_bg, foreground=palette.text
        )
        self.tree.tag_configure("alias", background=palette.warning_bg, foreground=palette.text)

    def apply_palette(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.header.apply_palette(palette)
        self._folder_card.apply_palette(palette)
        self._filter_section.apply_palette(palette)
        self._apply_roots_listbox_palette(palette)
        self._secondary_meta_label.configure(background=palette.bg)
        for stat in (
            self.stat_groups,
            self.stat_files,
            self.stat_reclaimable,
            self.stat_hashed,
        ):
            stat.apply_palette(palette)
        self.safety_banner.apply_palette(palette)
        self._apply_tree_tags(palette)


__all__ = ["DuplicatesView"]
