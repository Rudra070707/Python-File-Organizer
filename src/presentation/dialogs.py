"""Reusable dialogs and confirmation flows for the v2.0 presentation layer."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable, Sequence
from tkinter import messagebox, ttk

if __package__ and "." in __package__:
    from ..brand import (
        PRODUCT_AUTHOR,
        PRODUCT_FULL_NAME,
        PRODUCT_LICENSE,
        PRODUCT_NAME,
        TRADEMARK_NOTICE,
    )
    from ..core.profiles import normalize_profile_description, normalize_profile_name
    from ..core.quarantine import QuarantinePlan
    from ..core.rules import (
        RuleAction,
        RuleConfig,
        RuleType,
        generate_rule_id,
        validate_custom_category_name,
    )
else:
    from brand import (
        PRODUCT_AUTHOR,
        PRODUCT_FULL_NAME,
        PRODUCT_LICENSE,
        PRODUCT_NAME,
        TRADEMARK_NOTICE,
    )
    from core.profiles import normalize_profile_description, normalize_profile_name
    from core.quarantine import QuarantinePlan
    from core.rules import (
        RuleAction,
        RuleConfig,
        RuleType,
        generate_rule_id,
        validate_custom_category_name,
    )

from .help_content import ContextHelpEntry
from .icons import draw_vector_icon
from .theme import ThemePalette, get_mono_font, get_ui_font

_SIZE_UNITS: dict[str, int] = {
    "B": 1,
    "KB": 1024,
    "MB": 1024 * 1024,
    "GB": 1024 * 1024 * 1024,
}


def _bytes_to_value_and_unit(size_bytes: int | None) -> tuple[str, str]:
    if size_bytes is None:
        return ("", "KB")
    for unit in ("GB", "MB", "KB"):
        factor = _SIZE_UNITS[unit]
        if size_bytes >= factor and size_bytes % factor == 0:
            return (str(size_bytes // factor), unit)
    return (str(size_bytes), "B")


def _parse_optional_size(raw: str, unit: str, label: str) -> int | None:
    cleaned = raw.strip()
    if not cleaned:
        return None
    try:
        value = int(cleaned)
    except ValueError as error:
        raise ValueError(f"{label} must be a whole number (or leave blank).") from error
    if value < 0:
        raise ValueError(f"{label} must be 0 or greater.")
    return value * _SIZE_UNITS.get(unit, 1)


def confirm_organize(
    parent: tk.Misc,
    *,
    file_count: int,
    strategy_label: str,
    folder_name: str | None = None,
    renamed_count: int = 0,
    skipped_count: int = 0,
    undo_available: bool | None = None,
) -> bool:
    """Confirm before executing real filesystem moves."""
    target_clause = f" in '{folder_name}'" if folder_name else ""
    details = [f"  Duplicate policy: {strategy_label}"]
    if renamed_count > 0:
        details.append(f"  Will rename:      {renamed_count} file(s)")
    if skipped_count > 0:
        details.append(f"  Skipped/excluded: {skipped_count} file(s)")
    if undo_available is True:
        undo_line = "Persistent Undo will be available in History after completion."
    elif undo_available is False:
        undo_line = "Note: Persistent Undo is currently unavailable on this platform or while recovery is blocked."
    else:
        undo_line = ""
    parts = [
        f"Organize {file_count} file(s){target_clause}?",
        "\n".join(details),
        "Files will be moved into category subfolders with no-clobber safety checks.",
    ]
    if undo_line:
        parts.append(undo_line)
    return bool(
        messagebox.askyesno(
            "Confirm Organization",
            "\n\n".join(parts),
            parent=parent,
        )
    )


def confirm_undo(
    parent: tk.Misc,
    *,
    move_count: int,
    operation_id: str | None = None,
    operation_type: str | None = None,
    folder_name: str | None = None,
    already_undone_count: int = 0,
) -> bool:
    """Confirm before attempting identity-verified Undo from a persisted operation."""
    op_label = (
        "Duplicate Quarantine"
        if operation_type == "duplicate_quarantine"
        else "Folder Organization"
    )
    header_parts = [f"Attempt to undo {op_label}"]
    if operation_id:
        header_parts.append(f"({operation_id})")
    if folder_name:
        header_parts.append(f"in '{folder_name}'")
    header = " ".join(header_parts) + "?"

    details = [f"  Files to attempt: {move_count}"]
    if already_undone_count > 0:
        details.append(f"  Already restored: {already_undone_count}")
    return bool(
        messagebox.askyesno(
            "Confirm Persistent Undo",
            (
                f"{header}\n\n"
                f"{chr(10).join(details)}\n\n"
                "Expected result: Eligible files will be moved back to their original paths. "
                "Only files whose recorded identity still matches will be restored.\n\n"
                "If an original location is occupied, moved, locked, or deleted externally, "
                "existing files are never overwritten — Undo skips that file and reports Partial Undo. "
                "Restoration is not guaranteed regardless of disk state.\n\n"
                "Recovery: A write-ahead journal protects interrupted restores. Check History → "
                "View Details or Logs (via About) if errors occur; never delete history.undo_journal.json."
            ),
            parent=parent,
        )
    )


def show_info(parent: tk.Misc, title: str, message: str) -> None:
    messagebox.showinfo(title, message, parent=parent)


def show_warning(parent: tk.Misc, title: str, message: str) -> None:
    messagebox.showwarning(title, message, parent=parent)


def show_error(parent: tk.Misc, title: str, message: str) -> None:
    messagebox.showerror(title, message, parent=parent)


def confirm_apply_profile(
    parent: tk.Misc,
    *,
    profile_name: str,
    rule_count: int,
    category_count: int,
) -> bool:
    """Confirm before replacing active rules with a saved profile."""
    return bool(
        messagebox.askyesno(
            "Apply Profile",
            (
                f"Apply profile '{profile_name}'?\n\n"
                f"This replaces your active rules ({rule_count} rule(s), "
                f"{category_count} custom categor{'y' if category_count == 1 else 'ies'}) "
                "and clears any existing preview plan."
            ),
            parent=parent,
        )
    )


def confirm_update_profile(parent: tk.Misc, *, profile_name: str) -> bool:
    """Confirm before overwriting a saved profile with the current active rules."""
    return bool(
        messagebox.askyesno(
            "Update Profile Rules",
            (
                f"Overwrite saved profile '{profile_name}' with your current active "
                "rules and custom categories?"
            ),
            parent=parent,
        )
    )


def confirm_delete_profile(parent: tk.Misc, *, profile_name: str, is_active: bool) -> bool:
    """Confirm before deleting a saved profile."""
    extra = (
        "\n\nThis profile is currently active. Deleting it clears the active profile indicator "
        "but keeps your current rules intact."
        if is_active
        else ""
    )
    return bool(
        messagebox.askyesno(
            "Delete Profile",
            f"Delete saved profile '{profile_name}'? This cannot be undone.{extra}",
            parent=parent,
        )
    )


def confirm_overwrite_export(parent: tk.Misc, *, filename: str) -> bool:
    """Confirm before replacing an existing file during CSV/JSON export."""
    return bool(
        messagebox.askyesno(
            "Confirm Overwrite",
            f"The file '{filename}' already exists.\n\nReplace it with the exported data?",
            parent=parent,
        )
    )


class DetailDialog(tk.Toplevel):
    """Scrollable read-only modal dialog for operation details with Escape support."""

    def __init__(
        self,
        parent: tk.Misc,
        palette: ThemePalette,
        *,
        title: str,
        body_text: str,
    ) -> None:
        super().__init__(parent)
        self.title(title)
        self.geometry("680x460")
        self.minsize(480, 320)
        self.configure(bg=palette.bg)
        self.transient(parent.winfo_toplevel())
        self.grab_set()

        container = ttk.Frame(self, padding=16)
        container.pack(fill="both", expand=True)

        text_frame = ttk.Frame(container)
        text_frame.pack(fill="both", expand=True)

        text = tk.Text(
            text_frame,
            wrap="none",
            font=(get_mono_font(), 9),
            bg=palette.surface,
            fg=palette.text,
            insertbackground=palette.text,
            highlightbackground=palette.border,
            highlightthickness=1,
            bd=0,
            padx=10,
            pady=10,
        )
        v_scroll = ttk.Scrollbar(text_frame, orient="vertical", command=text.yview)
        h_scroll = ttk.Scrollbar(text_frame, orient="horizontal", command=text.xview)
        text.configure(yscrollcommand=v_scroll.set, xscrollcommand=h_scroll.set)

        text.grid(row=0, column=0, sticky="nsew")
        v_scroll.grid(row=0, column=1, sticky="ns")
        h_scroll.grid(row=1, column=0, sticky="ew")
        text_frame.rowconfigure(0, weight=1)
        text_frame.columnconfigure(0, weight=1)

        text.insert("1.0", body_text)
        text.configure(state="disabled")

        footer = ttk.Frame(container)
        footer.pack(fill="x", pady=(12, 0))
        close_btn = ttk.Button(footer, text="Close", command=self.destroy)
        close_btn.pack(side="right")
        close_btn.focus_set()

        self.bind("<Escape>", lambda _e: self.destroy())
        self.protocol("WM_DELETE_WINDOW", self.destroy)


class RuleEditorDialog(tk.Toplevel):
    """Modal dialog for creating or editing a validated custom ``RuleConfig``."""

    def __init__(
        self,
        parent: tk.Misc,
        palette: ThemePalette,
        *,
        categories: Sequence[str],
        existing: RuleConfig | None = None,
        validate_callback: Callable[[RuleConfig], str | None] | None = None,
    ) -> None:
        super().__init__(parent)
        self._palette = palette
        self._existing = existing
        self._validate_callback = validate_callback
        self.result: RuleConfig | None = None

        self.title("Edit Rule" if existing is not None else "Add Rule")
        self.geometry("560x500")
        self.minsize(500, 460)
        self.configure(bg=palette.bg)
        self.transient(parent.winfo_toplevel())
        self.grab_set()

        outer = ttk.Frame(self, padding=16, style="TFrame")
        outer.pack(fill="both", expand=True)
        outer.columnconfigure(1, weight=1)

        row = 0
        ttk.Label(outer, text="Rule name:").grid(row=row, column=0, sticky="w", pady=4)
        self.name_var = tk.StringVar(value=existing.name if existing else "")
        self.name_entry = ttk.Entry(outer, textvariable=self.name_var)
        self.name_entry.grid(row=row, column=1, columnspan=2, sticky="ew", padx=(10, 0), pady=4)

        row += 1
        ttk.Label(outer, text="Action:").grid(row=row, column=0, sticky="w", pady=4)
        self.action_var = tk.StringVar(
            value=existing.action.value if existing else RuleAction.INCLUDE.value
        )
        self.action_combo = ttk.Combobox(
            outer,
            textvariable=self.action_var,
            values=(RuleAction.INCLUDE.value, RuleAction.EXCLUDE.value),
            state="readonly",
            width=18,
        )
        self.action_combo.grid(row=row, column=1, sticky="w", padx=(10, 0), pady=4)
        self.action_combo.bind("<<ComboboxSelected>>", self._sync_field_states)

        row += 1
        ttk.Label(outer, text="Rule type:").grid(row=row, column=0, sticky="w", pady=4)
        self.type_var = tk.StringVar(
            value=existing.rule_type.value if existing else RuleType.EXTENSION.value
        )
        self.type_combo = ttk.Combobox(
            outer,
            textvariable=self.type_var,
            values=tuple(rt.value for rt in RuleType),
            state="readonly",
            width=18,
        )
        self.type_combo.grid(row=row, column=1, sticky="w", padx=(10, 0), pady=4)
        self.type_combo.bind("<<ComboboxSelected>>", self._sync_field_states)

        row += 1
        ttk.Label(outer, text="Pattern:").grid(row=row, column=0, sticky="w", pady=4)
        self.pattern_var = tk.StringVar(value=existing.pattern or "" if existing else "")
        self.pattern_entry = ttk.Entry(outer, textvariable=self.pattern_var)
        self.pattern_entry.grid(row=row, column=1, columnspan=2, sticky="ew", padx=(10, 0), pady=4)

        row += 1
        self.case_var = tk.BooleanVar(value=existing.case_sensitive if existing else False)
        self.case_check = ttk.Checkbutton(
            outer, text="Case-sensitive match", variable=self.case_var
        )
        self.case_check.grid(row=row, column=1, sticky="w", padx=(10, 0), pady=2)

        row += 1
        ttk.Label(outer, text="Target category:").grid(row=row, column=0, sticky="w", pady=4)
        default_cat = (
            existing.target_category or ""
            if existing
            else (categories[0] if categories else "Documents")
        )
        self.category_var = tk.StringVar(value=default_cat)
        self.category_combo = ttk.Combobox(
            outer,
            textvariable=self.category_var,
            values=tuple(categories),
            state="readonly",
        )
        self.category_combo.grid(row=row, column=1, columnspan=2, sticky="ew", padx=(10, 0), pady=4)

        min_val, min_unit = _bytes_to_value_and_unit(existing.min_size_bytes if existing else None)
        max_val, max_unit = _bytes_to_value_and_unit(existing.max_size_bytes if existing else None)

        row += 1
        ttk.Label(outer, text="Min size (incl.):").grid(row=row, column=0, sticky="w", pady=4)
        self.min_size_var = tk.StringVar(value=min_val)
        self.min_size_entry = ttk.Entry(outer, textvariable=self.min_size_var, width=14)
        self.min_size_entry.grid(row=row, column=1, sticky="w", padx=(10, 0), pady=4)
        self.min_unit_var = tk.StringVar(value=min_unit)
        ttk.Combobox(
            outer,
            textvariable=self.min_unit_var,
            values=tuple(_SIZE_UNITS),
            state="readonly",
            width=6,
        ).grid(row=row, column=2, sticky="w", padx=(6, 0), pady=4)

        row += 1
        ttk.Label(outer, text="Max size (incl.):").grid(row=row, column=0, sticky="w", pady=4)
        self.max_size_var = tk.StringVar(value=max_val)
        self.max_size_entry = ttk.Entry(outer, textvariable=self.max_size_var, width=14)
        self.max_size_entry.grid(row=row, column=1, sticky="w", padx=(10, 0), pady=4)
        self.max_unit_var = tk.StringVar(value=max_unit)
        ttk.Combobox(
            outer,
            textvariable=self.max_unit_var,
            values=tuple(_SIZE_UNITS),
            state="readonly",
            width=6,
        ).grid(row=row, column=2, sticky="w", padx=(6, 0), pady=4)

        row += 1
        ttk.Label(outer, text="Priority (lower first):").grid(row=row, column=0, sticky="w", pady=4)
        self.priority_var = tk.StringVar(value=str(existing.priority if existing else 100))
        self.priority_entry = ttk.Entry(outer, textvariable=self.priority_var, width=10)
        self.priority_entry.grid(row=row, column=1, sticky="w", padx=(10, 0), pady=4)
        self.enabled_var = tk.BooleanVar(value=existing.enabled if existing else True)
        ttk.Checkbutton(outer, text="Enabled", variable=self.enabled_var).grid(
            row=row, column=2, sticky="w", padx=(6, 0), pady=4
        )

        row += 1
        ttk.Label(outer, text="Description:").grid(row=row, column=0, sticky="w", pady=4)
        self.desc_var = tk.StringVar(value=existing.description if existing else "")
        self.desc_entry = ttk.Entry(outer, textvariable=self.desc_var)
        self.desc_entry.grid(row=row, column=1, columnspan=2, sticky="ew", padx=(10, 0), pady=4)

        row += 1
        self.error_var = tk.StringVar(value="")
        self.error_label = tk.Label(
            outer,
            textvariable=self.error_var,
            bg=palette.bg,
            fg=palette.error,
            font=(get_ui_font(), 9),
            anchor="w",
            justify="left",
            wraplength=510,
        )
        self.error_label.grid(row=row, column=0, columnspan=3, sticky="ew", pady=(10, 4))

        row += 1
        footer = ttk.Frame(outer, style="TFrame")
        footer.grid(row=row, column=0, columnspan=3, sticky="ew", pady=(8, 0))
        ttk.Button(footer, text="Cancel", command=self.destroy).pack(side="right", padx=(8, 0))
        ttk.Button(
            footer, text="Save Rule", style="Accent.TButton", command=self._handle_save
        ).pack(side="right")

        self._sync_field_states()
        self.name_entry.focus_set()
        self.bind("<Escape>", lambda _e: self.destroy())
        self.protocol("WM_DELETE_WINDOW", self.destroy)

    def _sync_field_states(self, _event: tk.Event | None = None) -> None:
        is_include = self.action_var.get() == RuleAction.INCLUDE.value
        self.category_combo.configure(state="readonly" if is_include else "disabled")
        needs_pattern = self.type_var.get() not in (
            RuleType.HIDDEN_FILE.value,
            RuleType.SIZE_RANGE.value,
        )
        self.pattern_entry.configure(state="normal" if needs_pattern else "disabled")
        self.case_check.configure(state="normal" if needs_pattern else "disabled")

    def build_rule(self) -> RuleConfig:
        try:
            priority = int(self.priority_var.get().strip())
        except ValueError as error:
            raise ValueError("Priority must be a whole number (e.g. 10, 50, 100).") from error

        min_bytes = _parse_optional_size(
            self.min_size_var.get(), self.min_unit_var.get(), "Min size"
        )
        max_bytes = _parse_optional_size(
            self.max_size_var.get(), self.max_unit_var.get(), "Max size"
        )
        action = RuleAction(self.action_var.get())
        rule_type = RuleType(self.type_var.get())
        pattern = (
            None
            if rule_type in (RuleType.HIDDEN_FILE, RuleType.SIZE_RANGE)
            else self.pattern_var.get()
        )
        target_category = self.category_var.get() if action is RuleAction.INCLUDE else None

        return RuleConfig(
            rule_id=self._existing.rule_id if self._existing else generate_rule_id(),
            name=self.name_var.get(),
            action=action,
            rule_type=rule_type,
            enabled=bool(self.enabled_var.get()),
            priority=priority,
            pattern=pattern,
            case_sensitive=bool(self.case_var.get()),
            target_category=target_category,
            min_size_bytes=min_bytes,
            max_size_bytes=max_bytes,
            description=self.desc_var.get(),
        )

    def _handle_save(self) -> None:
        try:
            rule = self.build_rule()
        except ValueError as error:
            self.error_var.set(str(error))
            return

        if self._validate_callback is not None:
            external_error = self._validate_callback(rule)
            if external_error is not None:
                self.error_var.set(external_error)
                return

        self.result = rule
        self.destroy()


class CustomCategoriesDialog(tk.Toplevel):
    """Modal dialog for managing safe user-defined single-segment categories."""

    def __init__(
        self,
        parent: tk.Misc,
        palette: ThemePalette,
        *,
        custom_categories: Sequence[str],
        on_add: Callable[[str], str | None],
        on_remove: Callable[[str], str | None],
    ) -> None:
        super().__init__(parent)
        self._palette = palette
        self._on_add = on_add
        self._on_remove = on_remove
        self._categories = list(custom_categories)

        self.title("Manage Custom Categories")
        self.geometry("440x340")
        self.minsize(380, 300)
        self.configure(bg=palette.bg)
        self.transient(parent.winfo_toplevel())
        self.grab_set()

        outer = ttk.Frame(self, padding=16, style="TFrame")
        outer.pack(fill="both", expand=True)

        ttk.Label(
            outer,
            text="Custom categories create flat subfolders inside the selected root.",
            style="Subtitle.TLabel",
        ).pack(anchor="w", pady=(0, 8))

        add_row = ttk.Frame(outer, style="TFrame")
        add_row.pack(fill="x", pady=(0, 8))
        self.new_cat_var = tk.StringVar(value="")
        self.new_cat_entry = ttk.Entry(add_row, textvariable=self.new_cat_var)
        self.new_cat_entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        ttk.Button(add_row, text="Add", style="Accent.TButton", command=self._handle_add).pack(
            side="right"
        )

        self.listbox = tk.Listbox(
            outer,
            bg=palette.surface,
            fg=palette.text,
            selectbackground=palette.tree_select_bg,
            selectforeground=palette.tree_select_fg,
            highlightbackground=palette.border,
            highlightthickness=1,
            bd=0,
            font=(get_ui_font(), 10),
        )
        self.listbox.pack(fill="both", expand=True)
        self._refresh_list()

        self.error_var = tk.StringVar(value="")
        tk.Label(
            outer,
            textvariable=self.error_var,
            bg=palette.bg,
            fg=palette.error,
            font=(get_ui_font(), 9),
            anchor="w",
            wraplength=400,
        ).pack(fill="x", pady=(6, 0))

        footer = ttk.Frame(outer, style="TFrame")
        footer.pack(fill="x", pady=(8, 0))
        ttk.Button(footer, text="Remove Selected", command=self._handle_remove).pack(side="left")
        ttk.Button(footer, text="Close", command=self.destroy).pack(side="right")

        self.new_cat_entry.focus_set()
        self.bind("<Escape>", lambda _e: self.destroy())
        self.protocol("WM_DELETE_WINDOW", self.destroy)

    def _refresh_list(self) -> None:
        self.listbox.delete(0, "end")
        for cat in self._categories:
            self.listbox.insert("end", cat)

    def _handle_add(self) -> None:
        name = self.new_cat_var.get()
        err = validate_custom_category_name(name)
        if err is not None:
            self.error_var.set(err)
            return
        save_err = self._on_add(name)
        if save_err is not None:
            self.error_var.set(save_err)
            return
        self._categories.append(name)
        self.new_cat_var.set("")
        self.error_var.set("")
        self._refresh_list()

    def _handle_remove(self) -> None:
        sel = self.listbox.curselection()
        if not sel:
            return
        name = self._categories[sel[0]]
        rm_err = self._on_remove(name)
        if rm_err is not None:
            self.error_var.set(rm_err)
            return
        self._categories.pop(sel[0])
        self.error_var.set("")
        self._refresh_list()


class ProfileEditorDialog(tk.Toplevel):
    """Modal dialog for creating, renaming, editing descriptions, or naming imports."""

    def __init__(
        self,
        parent: tk.Misc,
        palette: ThemePalette,
        *,
        title: str,
        initial_name: str = "",
        initial_description: str = "",
        submit_label: str = "Save Profile",
        show_description: bool = True,
        allow_name_edit: bool = True,
        validate_callback: Callable[[str, str], str | None] | None = None,
    ) -> None:
        super().__init__(parent)
        self._palette = palette
        self._show_description = show_description
        self._allow_name_edit = allow_name_edit
        self._validate_callback = validate_callback
        self.result: tuple[str, str] | None = None

        self.title(title)
        self.geometry("480x290" if show_description else "440x185")
        self.minsize(400, 175)
        self.configure(bg=palette.bg)
        self.transient(parent.winfo_toplevel())
        self.grab_set()

        outer = ttk.Frame(self, padding=16, style="TFrame")
        outer.pack(fill="both", expand=True)
        outer.columnconfigure(1, weight=1)

        ttk.Label(outer, text="Profile name:").grid(row=0, column=0, sticky="w", pady=(0, 6))
        self.name_var = tk.StringVar(value=initial_name)
        self.name_entry = ttk.Entry(outer, textvariable=self.name_var)
        self.name_entry.grid(row=0, column=1, sticky="ew", padx=(10, 0), pady=(0, 6))
        if not allow_name_edit:
            self.name_entry.configure(state="readonly")

        row_idx = 1
        self.desc_text: tk.Text | None = None
        if show_description:
            ttk.Label(outer, text="Description:").grid(row=row_idx, column=0, sticky="nw", pady=4)
            self.desc_text = tk.Text(
                outer,
                wrap="word",
                height=5,
                font=(get_ui_font(), 9),
                bg=palette.surface,
                fg=palette.text,
                insertbackground=palette.text,
                highlightbackground=palette.border,
                highlightthickness=1,
                bd=0,
                padx=8,
                pady=6,
            )
            self.desc_text.grid(row=row_idx, column=1, sticky="nsew", padx=(10, 0), pady=4)
            outer.rowconfigure(row_idx, weight=1)
            if initial_description:
                self.desc_text.insert("1.0", initial_description)
            row_idx += 1

        self.error_var = tk.StringVar(value="")
        tk.Label(
            outer,
            textvariable=self.error_var,
            bg=palette.bg,
            fg=palette.error,
            font=(get_ui_font(), 9),
            anchor="w",
            justify="left",
            wraplength=430,
        ).grid(row=row_idx, column=0, columnspan=2, sticky="ew", pady=(6, 4))

        footer = ttk.Frame(outer, style="TFrame")
        footer.grid(row=row_idx + 1, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        ttk.Button(footer, text="Cancel", command=self.destroy).pack(side="right", padx=(8, 0))
        ttk.Button(
            footer,
            text=submit_label,
            style="Accent.TButton",
            command=self._handle_submit,
        ).pack(side="right")

        if allow_name_edit:
            self.name_entry.focus_set()
            self.name_entry.selection_range(0, "end")
        elif self.desc_text is not None:
            self.desc_text.focus_set()
        self.bind("<Escape>", lambda _e: self.destroy())
        self.protocol("WM_DELETE_WINDOW", self.destroy)

    def _current_description(self) -> str:
        if self.desc_text is None:
            return ""
        return self.desc_text.get("1.0", "end").strip()

    def _handle_submit(self) -> None:
        try:
            valid_name = normalize_profile_name(self.name_var.get())
            valid_desc = normalize_profile_description(self._current_description())
        except ValueError as error:
            self.error_var.set(str(error))
            return
        if self._validate_callback is not None:
            ext_err = self._validate_callback(valid_name, valid_desc)
            if ext_err is not None:
                self.error_var.set(ext_err)
                return
        self.result = (valid_name, valid_desc)
        self.destroy()


class QuarantineConfirmDialog(tk.Toplevel):
    """Explicit scrollable confirmation dialog for Safe Duplicate Quarantine."""

    def __init__(
        self,
        parent: tk.Misc,
        palette: ThemePalette,
        plan: QuarantinePlan,
    ) -> None:
        super().__init__(parent)
        self.confirmed = False
        self.title("Confirm Duplicate Quarantine")
        self.configure(bg=palette.bg)
        self.geometry("760x520")
        self.minsize(600, 380)
        self.transient(parent.winfo_toplevel())
        self.grab_set()

        outer = ttk.Frame(self, style="TFrame", padding=16)
        outer.pack(fill="both", expand=True)

        ttk.Label(
            outer,
            text=f"Quarantine {plan.file_count} duplicate file(s)?",
            style="Title.TLabel",
        ).pack(anchor="w")

        total_mb = plan.total_bytes
        if total_mb >= 1024 * 1024:
            size_txt = f"{total_mb / (1024 * 1024):.2f} MB ({total_mb:,} bytes)"
        elif total_mb >= 1024:
            size_txt = f"{total_mb / 1024:.1f} KB ({total_mb:,} bytes)"
        else:
            size_txt = f"{total_mb:,} bytes"

        all_keep_one = bool(plan.affected_group_remaining) and all(
            remaining >= 1 for _gid, remaining in plan.affected_group_remaining
        )
        if all_keep_one:
            min_remaining = min(remaining for _gid, remaining in plan.affected_group_remaining)
            retained_line = (
                f"Copies retained outside quarantine: at least {min_remaining} verified "
                "physical copy/copies per affected group (details below)."
            )
        else:
            retained_line = (
                "Check the per-group remaining counts below before confirming "
                "(no copy retention is assumed where count is 0)."
            )

        summary_lines = [
            f"Files selected to quarantine: {plan.file_count}  •  "
            f"Groups affected: {plan.group_count}  •  Logical size: {size_txt}",
            retained_line,
            "Quarantine MOVES selected copies into a same-volume folder — it does NOT "
            "permanently delete files and does NOT free disk space while quarantined.",
            "Reversible on Windows: Recorded in History with a write-ahead recovery journal. "
            "Use History → Undo to restore eligible files (never overwrites existing files).",
            "Scope: Only verified single-folder, non-recursive duplicate copies with unchanged "
            "file identity are eligible; hard-link aliases cannot be quarantined.",
        ]
        self.summary_text = "\n".join(summary_lines)
        ttk.Label(
            outer,
            text=self.summary_text,
            style="Subtitle.TLabel",
            justify="left",
            wraplength=710,
        ).pack(anchor="w", pady=(6, 10))

        body_lines = [
            f"Operation ID: {plan.operation_id}",
            f"Quarantine folder: {plan.operation_dir}",
            "",
            "Files remaining outside quarantine per group:",
        ]
        for gid, remaining in plan.affected_group_remaining:
            body_lines.append(f"  • {gid}: {remaining} copy/copies will remain")
        body_lines.append("")
        body_lines.append("Scheduled moves (NOT permanent deletion):")
        for idx, item in enumerate(plan.items, start=1):
            body_lines.extend(
                [
                    f"  {idx}. [{item.group_id}] {item.filename} ({item.size_bytes:,} bytes)",
                    f"     From: {item.source_path}",
                    f"     To:   {item.destination_path}",
                ]
            )
        self.body_text = "\n".join(body_lines)

        # Pack buttons FIRST on bottom so they can never be clipped below the dialog fold.
        btn_row = ttk.Frame(outer, style="TFrame")
        btn_row.pack(side="bottom", fill="x", pady=(10, 0))
        ttk.Button(
            btn_row,
            text="Quarantine Selected Files",
            style="Accent.TButton",
            command=self._accept,
        ).pack(side="right")
        ttk.Button(
            btn_row,
            text="Cancel",
            style="TButton",
            command=self.destroy,
        ).pack(side="right", padx=(0, 8))

        text_frame = ttk.Frame(outer, style="Surface.TFrame")
        text_frame.pack(fill="both", expand=True)
        text_widget = tk.Text(
            text_frame,
            wrap="none",
            font=(get_mono_font(), 9),
            bg=palette.surface,
            fg=palette.text,
            relief="solid",
            bd=1,
            highlightthickness=0,
            padx=10,
            pady=8,
        )
        v_scroll = ttk.Scrollbar(text_frame, orient="vertical", command=text_widget.yview)
        h_scroll = ttk.Scrollbar(text_frame, orient="horizontal", command=text_widget.xview)
        text_widget.configure(yscrollcommand=v_scroll.set, xscrollcommand=h_scroll.set)
        text_widget.grid(row=0, column=0, sticky="nsew")
        v_scroll.grid(row=0, column=1, sticky="ns")
        h_scroll.grid(row=1, column=0, sticky="ew")
        text_frame.rowconfigure(0, weight=1)
        text_frame.columnconfigure(0, weight=1)
        text_widget.insert("1.0", "\n".join(body_lines))
        text_widget.configure(state="disabled")

        self.bind("<Escape>", lambda _e: self.destroy())
        self.protocol("WM_DELETE_WINDOW", self.destroy)

    def _accept(self) -> None:
        self.confirmed = True
        self.destroy()


def _restore_focus(widget: tk.Misc | None) -> None:
    """Best-effort return of keyboard focus after closing a modal dialog."""
    if widget is None:
        return
    try:
        if widget.winfo_exists():
            widget.focus_set()
    except tk.TclError:
        pass


def confirm_quarantine_duplicates(
    parent: tk.Misc,
    palette: ThemePalette,
    plan: QuarantinePlan,
) -> bool:
    """Display the explicit Quarantine confirmation dialog and return user choice."""
    try:
        prev_focus = parent.focus_get()
    except tk.TclError:
        prev_focus = None
    dialog = QuarantineConfirmDialog(parent, palette, plan)
    parent.wait_window(dialog)
    _restore_focus(prev_focus)
    return dialog.confirmed


def _apply_responsive_geometry(dialog: tk.Toplevel, base_w: int, base_h: int) -> None:
    """Ensure dialogs preserve compact 100% sizing while growing safely at higher DPI."""
    dialog.update_idletasks()
    max_w = max(base_w, dialog.winfo_screenwidth() - 40)
    max_h = max(base_h, dialog.winfo_screenheight() - 80)
    target_w = min(max_w, max(base_w, dialog.winfo_reqwidth()))
    target_h = min(max_h, max(base_h, dialog.winfo_reqheight()))
    dialog.geometry(f"{target_w}x{target_h}")


class ContextHelpDialog(tk.Toplevel):
    """Five-part contextual screen explanation opened by each screen's ``?`` button."""

    def __init__(
        self,
        parent: tk.Misc,
        palette: ThemePalette,
        entry: ContextHelpEntry,
        *,
        on_open_article: Callable[[str], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self.title(f"About {entry.screen_name}")
        self.configure(bg=palette.bg)
        self.geometry("560x500")
        self.minsize(460, 380)
        self.transient(parent.winfo_toplevel())
        self.grab_set()

        outer = ttk.Frame(self, style="TFrame", padding=18)
        outer.pack(fill="both", expand=True)

        ttk.Label(outer, text=entry.screen_name, style="Title.TLabel").pack(anchor="w")
        ttk.Label(outer, text="Quick guide to this screen", style="Subtitle.TLabel").pack(
            anchor="w", pady=(2, 10)
        )

        # Pack bottom buttons first so they are always reachable.
        btn_row = ttk.Frame(outer, style="TFrame")
        btn_row.pack(side="bottom", fill="x", pady=(12, 0))
        ttk.Button(btn_row, text="Got it", style="Accent.TButton", command=self.destroy).pack(
            side="right"
        )
        if on_open_article is not None:

            def _open() -> None:
                self.destroy()
                on_open_article(entry.article_id)

            ttk.Button(
                btn_row,
                text="Open full guide in Help & Learn \u2192",
                style="TButton",
                command=_open,
            ).pack(side="left")

        text_frame = ttk.Frame(outer, style="Surface.TFrame")
        text_frame.pack(fill="both", expand=True)
        tw = tk.Text(
            text_frame,
            wrap="word",
            bd=0,
            highlightthickness=1,
            highlightbackground=palette.border,
            bg=palette.surface,
            fg=palette.text,
            padx=14,
            pady=12,
            font=(get_ui_font(), 9),
        )
        scroll = ttk.Scrollbar(text_frame, orient="vertical", command=tw.yview)
        tw.configure(yscrollcommand=scroll.set)
        tw.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

        ui = get_ui_font()
        tw.tag_configure(
            "h", font=(ui, 10, "bold"), foreground=palette.accent, spacing1=6, spacing3=2
        )
        tw.tag_configure("b", font=(ui, 9), foreground=palette.text_secondary, spacing3=6)
        tw.tag_configure(
            "warn",
            font=(ui, 9),
            foreground=palette.text,
            background=palette.warning_bg,
            lmargin1=6,
            lmargin2=6,
            spacing1=2,
            spacing3=4,
        )

        tw.insert("end", "What this screen does\n", "h")
        tw.insert("end", f"{entry.what_it_does}\n", "b")
        tw.insert("end", "Why this feature exists\n", "h")
        tw.insert("end", f"{entry.why_it_exists}\n", "b")
        tw.insert("end", "How to use it\n", "h")
        for idx, step in enumerate(entry.how_to_use, start=1):
            tw.insert("end", f"{idx}. {step}\n", "b")
        tw.insert("end", "What happens when you act\n", "h")
        tw.insert("end", f"{entry.what_happens}\n", "b")
        tw.insert("end", "Risks & precautions\n", "h")
        tw.insert("end", f"  {entry.precautions}  \n", "warn")
        tw.configure(state="disabled")

        _apply_responsive_geometry(self, 560, 500)
        self.bind("<Escape>", lambda _e: self.destroy())
        self.protocol("WM_DELETE_WINDOW", self.destroy)


class OnboardingDialog(tk.Toplevel):
    """Interactive 5-step first-launch welcome walkthrough."""

    SLIDES: tuple[tuple[str, str, str, str], ...] = (
        (
            "shield",
            f"Welcome to {PRODUCT_NAME}",
            "Organize cluttered folders safely, offline, and without losing data.",
            "Every operation stays 100% on your computer — no cloud, no account, and "
            "no third-party runtime dependencies. Existing files are never overwritten.",
        ),
        (
            "organize",
            "Organize in 5 Simple Steps",
            "From messy folder to neat categories with full preview.",
            "1. Select a folder  •  2. Confirm safe defaults (Rename)  •  "
            "3. Inspect Preview or run Dry Run  •  4. Organize  •  5. Review results or Undo.",
        ),
        (
            "duplicates",
            "Exact Duplicate Finder",
            "Find byte-for-byte copies using SHA-256 — never guesses by filename.",
            "Duplicate Finder scans strictly read-only. There is NO permanent Delete button — "
            "eligible single-folder duplicates can be moved to reversible Quarantine instead.",
        ),
        (
            "history",
            "Crash-Safe Persistent Undo",
            "Change your mind anytime on Windows — even after restarting.",
            "Operations save with file identities and a write-ahead recovery journal so "
            "Undo restores files safely without overwriting anything new at the original path.",
        ),
        (
            "help",
            "Help & Learn Whenever You Need",
            "Click the ? button on any screen or press F1 for plain-English guidance.",
            "Explore the built-in searchable Help & Learn center for tutorials, privacy notes, "
            "troubleshooting, and a friendly glossary. You're ready to start!",
        ),
    )

    def __init__(
        self,
        parent: tk.Misc,
        palette: ThemePalette,
        *,
        on_finish: Callable[[str | None], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self.title(f"Quick Tour — {PRODUCT_FULL_NAME}")
        self.configure(bg=palette.bg)
        self.geometry("560x410")
        self.minsize(480, 360)
        self.resizable(True, True)
        self.transient(parent.winfo_toplevel())
        self.grab_set()

        self._palette = palette
        self._index = 0
        self._on_finish = on_finish
        self.completed = False

        outer = tk.Frame(self, bg=palette.bg, padx=26, pady=22)
        outer.pack(fill="both", expand=True)

        # Pack bottom controls and dots first so navigation stays reachable at high DPI.
        nav = tk.Frame(outer, bg=palette.bg)
        nav.pack(side="bottom", fill="x")
        self.skip_btn = ttk.Button(nav, text="Skip Tour", style="TButton", command=self._skip)
        self.skip_btn.pack(side="left")
        self.next_btn = ttk.Button(
            nav, text="Next \u2192", style="Accent.TButton", command=self._next
        )
        self.next_btn.pack(side="right")
        self.back_btn = ttk.Button(nav, text="\u2190 Back", style="TButton", command=self._back)
        self.back_btn.pack(side="right", padx=(0, 8))

        self._dots = tk.Canvas(outer, height=20, bg=palette.bg, bd=0, highlightthickness=0)
        self._dots.pack(side="bottom", fill="x", pady=(14, 10))

        self._card = tk.Frame(
            outer,
            bg=palette.surface,
            highlightthickness=1,
            highlightbackground=palette.border,
            padx=26,
            pady=24,
        )
        self._card.pack(fill="both", expand=True)

        self._icon_canvas = tk.Canvas(
            self._card, width=56, height=56, bg=palette.surface, bd=0, highlightthickness=0
        )
        self._icon_canvas.pack(pady=(4, 12))
        self._icon_inner = tk.Canvas(
            self._icon_canvas,
            width=26,
            height=26,
            bg=palette.accent_soft,
            bd=0,
            highlightthickness=0,
        )

        self._title_lbl = tk.Label(
            self._card,
            text="",
            bg=palette.surface,
            fg=palette.text,
            font=(get_ui_font(), 15, "bold"),
        )
        self._title_lbl.pack()
        self._sub_lbl = tk.Label(
            self._card,
            text="",
            bg=palette.surface,
            fg=palette.accent,
            font=(get_ui_font(), 9, "bold"),
            wraplength=440,
            justify="center",
        )
        self._sub_lbl.pack(pady=(4, 10))
        self._body_lbl = tk.Label(
            self._card,
            text="",
            bg=palette.surface,
            fg=palette.text_secondary,
            font=(get_ui_font(), 10),
            wraplength=440,
            justify="center",
        )
        self._body_lbl.pack(expand=True)

        self._render()
        _apply_responsive_geometry(self, 560, 410)
        self.bind("<Escape>", lambda _e: self._skip())
        self.protocol("WM_DELETE_WINDOW", self._skip)

    def _render(self) -> None:
        icon_name, title, subtitle, body = self.SLIDES[self._index]
        p = self._palette
        self._icon_canvas.delete("all")
        self._icon_canvas.create_oval(2, 2, 54, 54, fill=p.accent_soft, outline=p.border)
        draw_vector_icon(
            self._icon_inner, icon_name, p.accent, size=26, stroke=1.8, bg=p.accent_soft
        )
        self._icon_canvas.create_window(28, 28, window=self._icon_inner, anchor="center")

        self._title_lbl.configure(text=title)
        self._sub_lbl.configure(text=subtitle)
        self._body_lbl.configure(text=body)

        self._dots.delete("all")
        n = len(self.SLIDES)
        dot_w = max(self._dots.winfo_width(), 508)
        cx0 = (dot_w / 2.0) - (n - 1) * 10
        for i in range(n):
            cx = cx0 + i * 20
            color = p.accent if i == self._index else p.border_strong
            r = 5 if i == self._index else 4
            self._dots.create_oval(cx - r, 10 - r, cx + r, 10 + r, fill=color, outline="")

        self.back_btn.configure(state="normal" if self._index > 0 else "disabled")
        is_last = self._index == n - 1
        self.next_btn.configure(text="Start Organizing \u2192" if is_last else "Next \u2192")

    def _back(self) -> None:
        if self._index > 0:
            self._index -= 1
            self._render()

    def _next(self) -> None:
        if self._index < len(self.SLIDES) - 1:
            self._index += 1
            self._render()
        else:
            self.completed = True
            self.destroy()
            if self._on_finish is not None:
                self._on_finish("organize")

    def _skip(self) -> None:
        self.completed = True
        self.destroy()
        if self._on_finish is not None:
            self._on_finish(None)


class AboutDialog(tk.Toplevel):
    """Clean About & Diagnostics dialog showing version, privacy, and data paths."""

    def __init__(
        self,
        parent: tk.Misc,
        palette: ThemePalette,
        *,
        version: str,
        data_dir: str,
        log_file: str,
        platform_undo_supported: bool,
        on_open_logs: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self.title(f"About {PRODUCT_FULL_NAME}")
        self.configure(bg=palette.bg)
        self.geometry("520x510")
        self.minsize(460, 420)
        self.resizable(True, True)
        self.transient(parent.winfo_toplevel())
        self.grab_set()

        outer = tk.Frame(self, bg=palette.bg, padx=24, pady=20)
        outer.pack(fill="both", expand=True)

        # Pack bottom buttons and trademark notice first so controls remain reachable at high DPI.
        btns = tk.Frame(outer, bg=palette.bg)
        btns.pack(side="bottom", fill="x", pady=(14, 0))
        if on_open_logs is not None:
            ttk.Button(btns, text="Open Logs Folder", style="TButton", command=on_open_logs).pack(
                side="left"
            )
        ttk.Button(btns, text="Close", style="Accent.TButton", command=self.destroy).pack(
            side="right"
        )

        tk.Label(
            outer,
            text=TRADEMARK_NOTICE,
            anchor="w",
            justify="left",
            wraplength=472,
            bg=palette.bg,
            fg=palette.text_muted,
            font=(get_ui_font(), 8),
        ).pack(side="bottom", fill="x", pady=(10, 0))

        header = tk.Frame(outer, bg=palette.bg)
        header.pack(fill="x", pady=(0, 14))
        ic = tk.Canvas(header, width=48, height=48, bg=palette.bg, bd=0, highlightthickness=0)
        ic.pack(side="left", padx=(0, 12))
        ic.create_oval(2, 2, 46, 46, fill=palette.accent_soft, outline=palette.border)
        inner = tk.Canvas(
            ic, width=24, height=24, bg=palette.accent_soft, bd=0, highlightthickness=0
        )
        draw_vector_icon(
            inner, "shield", palette.accent, size=24, stroke=1.8, bg=palette.accent_soft
        )
        ic.create_window(24, 24, window=inner, anchor="center")

        ht = tk.Frame(header, bg=palette.bg)
        ht.pack(side="left", fill="x")
        ttk.Label(ht, text=PRODUCT_FULL_NAME, style="Title.TLabel").pack(anchor="w")
        ttk.Label(
            ht, text=f"Version {version}  \u2022  {PRODUCT_LICENSE}", style="Subtitle.TLabel"
        ).pack(anchor="w")

        card = tk.Frame(
            outer,
            bg=palette.surface,
            highlightthickness=1,
            highlightbackground=palette.border,
            padx=16,
            pady=14,
        )
        card.pack(fill="both", expand=True)
        undo_txt = (
            "Supported (Windows identity-verified + WAL journal)"
            if platform_undo_supported
            else "Disabled on POSIX (NOT_UNDOABLE)"
        )
        info = [
            ("Publisher:", PRODUCT_AUTHOR),
            ("Privacy:", "100% offline — zero uploads, zero telemetry"),
            ("Signing:", "Unsigned — verify SHA-256 from official GitHub Releases"),
            ("Runtime:", "Python standard library + Tkinter (zero runtime deps)"),
            ("Persistent Undo:", undo_txt),
            ("Data folder:", data_dir),
            ("Log file:", log_file),
        ]
        for label, value in info:
            r = tk.Frame(card, bg=palette.surface)
            r.pack(fill="x", pady=3)
            tk.Label(
                r,
                text=label,
                width=15,
                anchor="w",
                bg=palette.surface,
                fg=palette.text_muted,
                font=(get_ui_font(), 9, "bold"),
            ).pack(side="left")
            tk.Label(
                r,
                text=value,
                anchor="w",
                justify="left",
                wraplength=300,
                bg=palette.surface,
                fg=palette.text,
                font=(get_ui_font(), 9),
            ).pack(side="left", fill="x", expand=True)

        _apply_responsive_geometry(self, 520, 510)
        self.bind("<Escape>", lambda _e: self.destroy())
        self.protocol("WM_DELETE_WINDOW", self.destroy)


def show_context_help(
    parent: tk.Misc,
    palette: ThemePalette,
    entry: ContextHelpEntry,
    *,
    on_open_article: Callable[[str], None] | None = None,
) -> None:
    try:
        prev_focus = parent.focus_get()
    except tk.TclError:
        prev_focus = None
    dialog = ContextHelpDialog(parent, palette, entry, on_open_article=on_open_article)
    parent.wait_window(dialog)
    _restore_focus(prev_focus)


def show_onboarding(
    parent: tk.Misc,
    palette: ThemePalette,
    *,
    on_finish: Callable[[str | None], None] | None = None,
) -> bool:
    try:
        prev_focus = parent.focus_get()
    except tk.TclError:
        prev_focus = None
    dialog = OnboardingDialog(parent, palette, on_finish=on_finish)
    parent.wait_window(dialog)
    _restore_focus(prev_focus)
    return dialog.completed


def show_about(
    parent: tk.Misc,
    palette: ThemePalette,
    *,
    version: str,
    data_dir: str,
    log_file: str,
    platform_undo_supported: bool,
    on_open_logs: Callable[[], None] | None = None,
) -> None:
    try:
        prev_focus = parent.focus_get()
    except tk.TclError:
        prev_focus = None
    dialog = AboutDialog(
        parent,
        palette,
        version=version,
        data_dir=data_dir,
        log_file=log_file,
        platform_undo_supported=platform_undo_supported,
        on_open_logs=on_open_logs,
    )
    parent.wait_window(dialog)
    _restore_focus(prev_focus)


__all__ = [
    "AboutDialog",
    "ContextHelpDialog",
    "CustomCategoriesDialog",
    "DetailDialog",
    "OnboardingDialog",
    "ProfileEditorDialog",
    "QuarantineConfirmDialog",
    "RuleEditorDialog",
    "confirm_apply_profile",
    "confirm_delete_profile",
    "confirm_organize",
    "confirm_overwrite_export",
    "confirm_quarantine_duplicates",
    "confirm_undo",
    "confirm_update_profile",
    "show_about",
    "show_context_help",
    "show_error",
    "show_info",
    "show_onboarding",
    "show_warning",
]
