"""Interactive Rules view with responsive tabs, rule inspector, reorder, and tester."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from tkinter import ttk

if __package__ and __package__.count(".") >= 2:
    from ...core.rules import RuleConfig
    from ..theme import ThemePalette, get_mono_font, get_ui_font
    from ..viewmodels import (
        CustomRuleRowView,
        format_custom_rules_rows,
        format_rule_details,
        format_rules_rows,
    )
    from ..widgets import (
        CardFrame,
        StatusBanner,
        ViewHeader,
        detach_destroyed_widget_tree,
        snapshot_widget_subtree,
    )
else:
    from core.rules import RuleConfig
    from presentation.theme import ThemePalette, get_mono_font, get_ui_font
    from presentation.viewmodels import (
        CustomRuleRowView,
        format_custom_rules_rows,
        format_rule_details,
        format_rules_rows,
    )
    from presentation.widgets import (
        CardFrame,
        StatusBanner,
        ViewHeader,
        detach_destroyed_widget_tree,
        snapshot_widget_subtree,
    )

_SIZE_UNITS: dict[str, int] = {
    "B": 1,
    "KB": 1024,
    "MB": 1024 * 1024,
    "GB": 1024 * 1024 * 1024,
}


class RulesView(ttk.Frame):
    """Manages persistent custom rules/exclusions alongside built-in defaults."""

    def __init__(
        self,
        master: tk.Misc,
        palette: ThemePalette,
        *,
        on_add_rule: Callable[[], None] | None = None,
        on_edit_rule: Callable[[str], None] | None = None,
        on_delete_rule: Callable[[str], None] | None = None,
        on_toggle_rule: Callable[[str], None] | None = None,
        on_move_priority: Callable[[str, int], None] | None = None,
        on_move_order: Callable[[str, int], None] | None = None,
        on_test_rule: Callable[[str, int | None, bool, str | None], str] | None = None,
        on_add_temp_exclusions: Callable[[], None] | None = None,
        on_manage_categories: Callable[[], None] | None = None,
        on_context_help: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(master, style="TFrame")
        self._palette = palette
        self._on_edit_rule = on_edit_rule
        self._on_delete_rule = on_delete_rule
        self._on_toggle_rule = on_toggle_rule
        self._on_move_priority = on_move_priority
        self._on_move_order = on_move_order
        self._on_test_rule = on_test_rule
        self._busy = False
        self._blocked = False
        self._rules_cache: tuple[RuleConfig, ...] = ()
        self._rules_by_id: dict[str, RuleConfig] = {}
        self._rows_by_id: dict[str, CustomRuleRowView] = {}
        self._has_tested = False

        self.header = ViewHeader(
            self,
            palette,
            title="Categorization Rules",
            subtitle=(
                "Exclusions run first, then custom include rules by priority (lower first), "
                "then built-in defaults."
            ),
            on_context_help=on_context_help,
        )
        self.header.pack(fill="x", pady=(0, 6))
        self._subtitle_label = self.header.subtitle_label
        self.header._left.bind("<Configure>", self._update_subtitle_wrap)

        self.notebook = ttk.Notebook(self)
        self.notebook.pack(fill="both", expand=True)

        self._custom_tab = ttk.Frame(self.notebook, style="TFrame", padding=(0, 5, 0, 0))
        self._defaults_tab = ttk.Frame(self.notebook, style="TFrame", padding=(0, 6, 0, 0))
        self.notebook.add(self._custom_tab, text="Custom Rules")
        self.notebook.add(self._defaults_tab, text="Built-in Defaults (Fallback)")

        self._build_custom_tab(
            on_add_rule=on_add_rule,
            on_add_temp_exclusions=on_add_temp_exclusions,
            on_manage_categories=on_manage_categories,
        )
        self._build_defaults_tab()

        self._configure_tree_tags(palette)
        self._set_readonly_text(
            self.details_text,
            "Select a custom rule above to inspect its complete configuration, priority, "
            "case sensitivity, size filters, and behavior explanation.",
        )
        self._set_readonly_text(
            self.test_result_text,
            "Enter a sample filename (and optional size / hidden status), then click Test "
            "to inspect both the selected rule and the final outcome across all active rules.",
        )
        self._sync_selection_buttons()

    def _update_subtitle_wrap(self, event: tk.Event) -> None:
        self._subtitle_label.configure(wraplength=max(260, event.width - 12))

    def _build_custom_tab(
        self,
        *,
        on_add_rule: Callable[[], None] | None,
        on_add_temp_exclusions: Callable[[], None] | None,
        on_manage_categories: Callable[[], None] | None,
    ) -> None:
        tab = self._custom_tab

        # Two compact rows so no control clips at 900x620.
        toolbar = ttk.Frame(tab, style="TFrame")
        toolbar.pack(fill="x", pady=(0, 6))

        primary_row = ttk.Frame(toolbar, style="TFrame")
        primary_row.pack(fill="x")

        self.add_button = ttk.Button(
            primary_row,
            text="Add Rule",
            style="CompactAccent.TButton",
            command=on_add_rule or (lambda: None),
        )
        self.add_button.pack(side="left", padx=(0, 5))
        self.edit_button = ttk.Button(
            primary_row,
            text="Edit",
            style="Compact.TButton",
            command=self._handle_edit,
            state="disabled",
        )
        self.edit_button.pack(side="left", padx=(0, 5))
        self.toggle_button = ttk.Button(
            primary_row,
            text="Enable / Disable",
            style="Compact.TButton",
            command=self._handle_toggle,
            state="disabled",
        )
        self.toggle_button.pack(side="left", padx=(0, 5))
        self.up_button = ttk.Button(
            primary_row,
            text="Move Up",
            style="Compact.TButton",
            command=lambda: self._handle_move(-1),
            state="disabled",
        )
        self.up_button.pack(side="left", padx=(0, 5))
        self.down_button = ttk.Button(
            primary_row,
            text="Move Down",
            style="Compact.TButton",
            command=lambda: self._handle_move(1),
            state="disabled",
        )
        self.down_button.pack(side="left", padx=(0, 5))
        self.delete_button = ttk.Button(
            primary_row,
            text="Delete",
            style="CompactDanger.TButton",
            command=self._handle_delete,
            state="disabled",
        )
        self.delete_button.pack(side="left", padx=(0, 5))

        utility_row = ttk.Frame(toolbar, style="TFrame")
        utility_row.pack(fill="x", pady=(5, 0))
        self.temp_exclusions_button = ttk.Button(
            utility_row,
            text="+ Temp Exclusions",
            style="Compact.TButton",
            command=on_add_temp_exclusions or (lambda: None),
        )
        self.temp_exclusions_button.pack(side="left", padx=(0, 5))
        self.categories_button = ttk.Button(
            utility_row,
            text="Categories...",
            style="Compact.TButton",
            command=on_manage_categories or (lambda: None),
        )
        self.categories_button.pack(side="left", padx=(0, 8))
        ttk.Label(
            utility_row,
            text="Order: E# Exclude first, then I# Include (lower Pri first).",
            style="Subtitle.TLabel",
        ).pack(side="left")

        self.banner = StatusBanner(
            tab,
            self._palette,
            message=(
                "No custom rules yet. Click 'Add Rule' to customize extensions, match filenames, "
                "or exclude files (e.g. click '+ Temp Exclusions' for *.tmp, *.part, *.crdownload)."
            ),
            kind="info",
        )
        self.banner.pack(fill="x", pady=(0, 6))

        # Resizable vertical split: rules table above, details/tester below.
        self._paned = ttk.PanedWindow(tab, orient="vertical")
        self._paned.pack(fill="both", expand=True)

        self._custom_card = CardFrame(self._paned, self._palette, padding=5)
        self._paned.add(self._custom_card, weight=1)

        custom_cols = (
            "order",
            "priority",
            "enabled",
            "action",
            "name",
            "type",
            "condition",
            "target",
        )
        self.custom_tree = ttk.Treeview(
            self._custom_card.body,
            columns=custom_cols,
            show="headings",
            selectmode="browse",
            height=4,
        )
        self.custom_tree.heading("order", text="#", anchor="center")
        self.custom_tree.heading("priority", text="Pri", anchor="e")
        self.custom_tree.heading("enabled", text="On", anchor="center")
        self.custom_tree.heading("action", text="Action", anchor="w")
        self.custom_tree.heading("name", text="Name", anchor="w")
        self.custom_tree.heading("type", text="Type", anchor="w")
        self.custom_tree.heading("condition", text="Condition", anchor="w")
        self.custom_tree.heading("target", text="Target", anchor="w")

        self.custom_tree.column("order", width=44, minwidth=36, anchor="center", stretch=False)
        self.custom_tree.column("priority", width=46, minwidth=38, anchor="e", stretch=False)
        self.custom_tree.column("enabled", width=40, minwidth=34, anchor="center", stretch=False)
        self.custom_tree.column("action", width=62, minwidth=54, anchor="w", stretch=False)
        self.custom_tree.column("name", width=135, minwidth=95, anchor="w", stretch=True)
        self.custom_tree.column("type", width=88, minwidth=72, anchor="w", stretch=False)
        self.custom_tree.column("condition", width=175, minwidth=120, anchor="w", stretch=True)
        self.custom_tree.column("target", width=95, minwidth=72, anchor="w", stretch=False)

        cv_scroll = ttk.Scrollbar(
            self._custom_card.body, orient="vertical", command=self.custom_tree.yview
        )
        ch_scroll = ttk.Scrollbar(
            self._custom_card.body, orient="horizontal", command=self.custom_tree.xview
        )
        self.custom_tree.configure(yscrollcommand=cv_scroll.set, xscrollcommand=ch_scroll.set)
        self.custom_tree.grid(row=0, column=0, sticky="nsew")
        cv_scroll.grid(row=0, column=1, sticky="ns")
        ch_scroll.grid(row=1, column=0, sticky="ew")
        self._custom_card.body.rowconfigure(0, weight=1)
        self._custom_card.body.columnconfigure(0, weight=1)

        self.custom_tree.bind("<<TreeviewSelect>>", self._on_selection_changed)
        self.custom_tree.bind("<Double-1>", lambda _e: self._handle_edit())
        self.custom_tree.bind("<Return>", lambda _e: self._handle_edit())

        # Bottom inspector / rule tester notebook.
        self._inspector_card = CardFrame(self._paned, self._palette, padding=5)
        self._paned.add(self._inspector_card, weight=1)

        self.inspector_notebook = ttk.Notebook(self._inspector_card.body)
        self.inspector_notebook.pack(fill="both", expand=True)

        # Details sub-tab
        details_frame = ttk.Frame(self.inspector_notebook, style="Surface.TFrame", padding=(4, 4))
        self.inspector_notebook.add(details_frame, text="Selected Rule Details")

        self.details_text = tk.Text(
            details_frame,
            wrap="word",
            height=7,
            font=(get_mono_font(), 9),
            bg=self._palette.surface,
            fg=self._palette.text,
            insertbackground=self._palette.text,
            highlightbackground=self._palette.border,
            highlightthickness=1,
            bd=0,
            padx=8,
            pady=6,
            relief="flat",
        )
        dv_scroll = ttk.Scrollbar(details_frame, orient="vertical", command=self.details_text.yview)
        self.details_text.configure(yscrollcommand=dv_scroll.set)
        self.details_text.grid(row=0, column=0, sticky="nsew")
        dv_scroll.grid(row=0, column=1, sticky="ns")
        details_frame.rowconfigure(0, weight=1)
        details_frame.columnconfigure(0, weight=1)

        # Interactive Test Rule sub-tab
        tester_frame = ttk.Frame(self.inspector_notebook, style="Surface.TFrame", padding=(4, 6))
        self.inspector_notebook.add(tester_frame, text="Test Rule")
        tester_frame.rowconfigure(1, weight=1)
        tester_frame.columnconfigure(0, weight=1)

        input_row = ttk.Frame(tester_frame, style="Surface.TFrame")
        input_row.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 6))

        ttk.Label(input_row, text="File:", style="Card.TLabel").pack(side="left", padx=(0, 4))
        self.test_filename_var = tk.StringVar(value="")
        self.test_filename_entry = ttk.Entry(input_row, textvariable=self.test_filename_var)
        self.test_filename_entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.test_filename_entry.bind("<Return>", lambda _e: self.run_rule_test())

        ttk.Label(input_row, text="Size:", style="Card.TLabel").pack(side="left", padx=(0, 4))
        self.test_size_var = tk.StringVar(value="")
        self.test_size_entry = ttk.Entry(input_row, textvariable=self.test_size_var, width=8)
        self.test_size_entry.pack(side="left", padx=(0, 4))
        self.test_size_entry.bind("<Return>", lambda _e: self.run_rule_test())

        self.test_unit_var = tk.StringVar(value="KB")
        self.test_unit_combo = ttk.Combobox(
            input_row,
            textvariable=self.test_unit_var,
            values=tuple(_SIZE_UNITS),
            state="readonly",
            width=4,
        )
        self.test_unit_combo.pack(side="left", padx=(0, 8))

        self.test_hidden_var = tk.BooleanVar(value=False)
        self.test_hidden_check = ttk.Checkbutton(
            input_row,
            text="Hidden",
            variable=self.test_hidden_var,
        )
        self.test_hidden_check.pack(side="left", padx=(0, 8))

        self.test_run_button = ttk.Button(
            input_row,
            text="Test",
            style="CompactAccent.TButton",
            command=self.run_rule_test,
        )
        self.test_run_button.pack(side="left")

        self.test_result_text = tk.Text(
            tester_frame,
            wrap="word",
            height=6,
            font=(get_mono_font(), 9),
            bg=self._palette.surface,
            fg=self._palette.text,
            insertbackground=self._palette.text,
            highlightbackground=self._palette.border,
            highlightthickness=1,
            bd=0,
            padx=8,
            pady=6,
            relief="flat",
        )
        tv_scroll = ttk.Scrollbar(
            tester_frame, orient="vertical", command=self.test_result_text.yview
        )
        self.test_result_text.configure(yscrollcommand=tv_scroll.set)
        self.test_result_text.grid(row=1, column=0, sticky="nsew")
        tv_scroll.grid(row=1, column=1, sticky="ns")

    def _build_defaults_tab(self) -> None:
        tab = self._defaults_tab
        ttk.Label(
            tab,
            text=(
                "When no custom exclusion or include rule matches a file, these built-in "
                "extension mappings decide the destination category."
            ),
            style="Subtitle.TLabel",
            wraplength=640,
            justify="left",
        ).pack(anchor="w", pady=(0, 8))

        self._table_card = CardFrame(tab, self._palette, padding=6)
        self._table_card.pack(fill="both", expand=True)

        columns = ("category", "count", "extensions", "notes")
        self.tree = ttk.Treeview(
            self._table_card.body,
            columns=columns,
            show="headings",
            selectmode="none",
        )
        self.tree.heading("category", text="Category", anchor="w")
        self.tree.heading("count", text="Types", anchor="e")
        self.tree.heading("extensions", text="Extensions", anchor="w")
        self.tree.heading("notes", text="Notes", anchor="w")

        self.tree.column("category", width=115, minwidth=90, anchor="w", stretch=False)
        self.tree.column("count", width=55, minwidth=45, anchor="e", stretch=False)
        self.tree.column("extensions", width=420, minwidth=200, anchor="w", stretch=True)
        self.tree.column("notes", width=220, minwidth=120, anchor="w", stretch=True)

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

        for index, row in enumerate(format_rules_rows()):
            tag = "odd" if index % 2 else "even"
            count_text = str(row.extension_count) if row.extension_count else "Any"
            self.tree.insert(
                "",
                "end",
                values=(row.category, count_text, row.extensions_display, row.notes),
                tags=(tag,),
            )

        self._shortcuts_card = CardFrame(tab, self._palette, padding=8)
        self._shortcuts_card.pack(fill="x", pady=(8, 0))
        ttk.Label(
            self._shortcuts_card.body,
            text=(
                "Shortcuts: Ctrl+O Browse   •   Ctrl+R Refresh   •   Ctrl+D Dry Run   •   "
                "Ctrl+1–9 Switch views   •   F1 Context Help   •   Esc Close dialog"
            ),
            style="CardMuted.TLabel",
            font=(get_ui_font(), 9),
        ).pack(anchor="w")

    def _configure_tree_tags(self, palette: ThemePalette) -> None:
        for tree in (self.tree, self.custom_tree):
            tree.tag_configure("odd", background=palette.tree_stripe_bg)
            tree.tag_configure("even", background=palette.surface)
        self.custom_tree.tag_configure("disabled_rule", foreground=palette.text_muted)
        self.custom_tree.tag_configure("exclude_rule", foreground=palette.warning)

    @staticmethod
    def _set_readonly_text(widget: tk.Text, content: str) -> None:
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        widget.insert("1.0", content)
        widget.configure(state="disabled")

    def selected_rule_id(self) -> str | None:
        sel = self.custom_tree.selection()
        return sel[0] if sel else None

    def select_rule(self, rule_id: str) -> bool:
        if not self.custom_tree.exists(rule_id):
            return False
        self.custom_tree.selection_set(rule_id)
        self.custom_tree.see(rule_id)
        self._on_selection_changed()
        return True

    def _handle_edit(self) -> None:
        rid = self.selected_rule_id()
        if rid and not self._busy and not self._blocked and self._on_edit_rule is not None:
            self._on_edit_rule(rid)

    def _handle_toggle(self) -> None:
        rid = self.selected_rule_id()
        if rid and not self._busy and not self._blocked and self._on_toggle_rule is not None:
            self._on_toggle_rule(rid)

    def _handle_delete(self) -> None:
        rid = self.selected_rule_id()
        if rid and not self._busy and not self._blocked and self._on_delete_rule is not None:
            self._on_delete_rule(rid)

    def _handle_move(self, direction: int) -> None:
        rid = self.selected_rule_id()
        if not rid or self._busy or self._blocked:
            return
        row = self._rows_by_id.get(rid)
        if row is not None:
            if direction < 0 and not row.can_move_up:
                return
            if direction > 0 and not row.can_move_down:
                return
        if self._on_move_order is not None:
            self._on_move_order(rid, direction)
        elif self._on_move_priority is not None:
            self._on_move_priority(rid, -10 if direction < 0 else 10)

    def _on_selection_changed(self, _event: tk.Event | None = None) -> None:
        self._sync_selection_buttons()
        self._refresh_selected_rule_details()
        if self._has_tested and self.test_filename_var.get().strip():
            self.run_rule_test()

    def _refresh_selected_rule_details(self) -> None:
        rid = self.selected_rule_id()
        rule = self._rules_by_id.get(rid) if rid else None
        if rule is None:
            self._set_readonly_text(
                self.details_text,
                "Select a custom rule above to inspect its complete configuration, priority, "
                "case sensitivity, size filters, and behavior explanation.",
            )
            return
        self._set_readonly_text(
            self.details_text,
            format_rule_details(rule, all_rules=self._rules_cache),
        )

    def run_rule_test(self) -> str:
        """Evaluate the sample filename/metadata against the active rule set."""
        if self._blocked:
            msg = "Cannot test rules while the persisted rules file is blocked."
            self._set_readonly_text(self.test_result_text, msg)
            return msg

        filename = self.test_filename_var.get().strip()
        if not filename:
            msg = "Enter a sample filename to test (for example: invoice_2026.pdf or download.tmp)."
            self._set_readonly_text(self.test_result_text, msg)
            return msg
        if "/" in filename or "\\" in filename or "\x00" in filename:
            msg = "Invalid sample filename: enter a filename only (no path separators or NUL)."
            self._set_readonly_text(self.test_result_text, msg)
            return msg

        raw_size = self.test_size_var.get().strip()
        size_bytes: int | None = None
        if raw_size:
            try:
                numeric = int(raw_size)
            except ValueError:
                msg = "Invalid size: enter a whole number >= 0 (or leave blank)."
                self._set_readonly_text(self.test_result_text, msg)
                return msg
            if numeric < 0:
                msg = "Invalid size: file size must be 0 or greater."
                self._set_readonly_text(self.test_result_text, msg)
                return msg
            size_bytes = numeric * _SIZE_UNITS.get(self.test_unit_var.get(), 1)

        if self._on_test_rule is None:
            msg = "Rule testing is not configured."
            self._set_readonly_text(self.test_result_text, msg)
            return msg

        self._has_tested = True
        output = self._on_test_rule(
            filename,
            size_bytes,
            bool(self.test_hidden_var.get()),
            self.selected_rule_id(),
        )
        self._set_readonly_text(self.test_result_text, output)
        return output

    def _sync_selection_buttons(self, _event: tk.Event | None = None) -> None:
        rid = self.selected_rule_id()
        has_sel = rid is not None
        editable = has_sel and not self._busy and not self._blocked
        base_state = "normal" if editable else "disabled"
        for btn in (self.edit_button, self.toggle_button, self.delete_button):
            btn.configure(state=base_state)

        row = self._rows_by_id.get(rid) if rid else None
        can_up = editable and (row.can_move_up if row is not None else False)
        can_down = editable and (row.can_move_down if row is not None else False)
        self.up_button.configure(state="normal" if can_up else "disabled")
        self.down_button.configure(state="normal" if can_down else "disabled")

        add_state = "normal" if (not self._busy and not self._blocked) else "disabled"
        self.add_button.configure(state=add_state)
        self.temp_exclusions_button.configure(state=add_state)
        self.categories_button.configure(state=add_state)
        self.test_run_button.configure(state="normal" if not self._blocked else "disabled")

    def show_custom_rules(
        self,
        rules: tuple[RuleConfig, ...],
        *,
        custom_categories: tuple[str, ...] = (),
        feedback: str | None = None,
        kind: str = "info",
    ) -> None:
        self._blocked = False
        self._rules_cache = rules
        self._rules_by_id = {r.rule_id: r for r in rules}
        previous = self.selected_rule_id()
        for item_id in self.custom_tree.get_children():
            self.custom_tree.delete(item_id)

        rows = format_custom_rules_rows(rules)
        self._rows_by_id = {row.rule_id: row for row in rows}
        for index, row in enumerate(rows):
            stripe = "odd" if index % 2 else "even"
            tags = [stripe]
            if not row.enabled:
                tags.append("disabled_rule")
            elif row.action_display == "Exclude":
                tags.append("exclude_rule")
            self.custom_tree.insert(
                "",
                "end",
                iid=row.rule_id,
                values=(
                    row.order_display,
                    row.priority_display,
                    row.enabled_display,
                    row.action_display,
                    row.name,
                    row.type_display,
                    row.condition_display,
                    row.target_display,
                ),
                tags=tuple(tags),
            )
        if previous and self.custom_tree.exists(previous):
            self.custom_tree.selection_set(previous)
            self.custom_tree.see(previous)

        if feedback:
            self.banner.set_message(feedback, kind=kind)
        elif not rows:
            self.banner.set_message(
                "No custom rules yet. Click 'Add Rule' to customize extensions, match filenames, "
                "or exclude files (e.g. click '+ Temp Exclusions' for *.tmp, *.part, *.crdownload).",
                kind="info",
            )
        else:
            enabled_count = sum(1 for r in rows if r.enabled)
            extra_cats = (
                f"  •  {len(custom_categories)} custom "
                f"categor{'y' if len(custom_categories) == 1 else 'ies'}"
                if custom_categories
                else ""
            )
            self.banner.set_message(
                f"{len(rows)} custom rule(s) ({enabled_count} enabled){extra_cats}.",
                kind="info",
            )
        self._sync_selection_buttons()
        self._refresh_selected_rule_details()
        if self._has_tested and self.test_filename_var.get().strip():
            self.run_rule_test()

    def show_blocked(self, message: str) -> None:
        """Disable rule editing when the persisted rules file cannot be safely modified."""
        self._blocked = True
        self.banner.set_message(message, kind="error")
        self._sync_selection_buttons()

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._sync_selection_buttons()

    def destroy(self) -> None:
        """Destroy this view and break descendant ``.master`` reference cycles."""
        if getattr(self, "_widget_destroyed", False):
            return
        self._widget_destroyed = True
        descendants = snapshot_widget_subtree(self)
        try:
            super().destroy()
        finally:
            detach_destroyed_widget_tree(descendants)
            self.master = None  # type: ignore[assignment]

    def apply_palette(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.header.apply_palette(palette)
        self.banner.apply_palette(palette)
        self._custom_card.apply_palette(palette)
        self._inspector_card.apply_palette(palette)
        self._table_card.apply_palette(palette)
        self._shortcuts_card.apply_palette(palette)
        for text_widget in (self.details_text, self.test_result_text):
            text_widget.configure(
                bg=palette.surface,
                fg=palette.text,
                insertbackground=palette.text,
                highlightbackground=palette.border,
            )
        self._configure_tree_tags(palette)


__all__ = ["RulesView"]
