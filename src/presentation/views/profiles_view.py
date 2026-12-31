"""Organization Profiles view: save, load, apply, rename, delete, import, and export."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from tkinter import ttk

if __package__ and __package__.count(".") >= 2:
    from ...core.profiles import (
        ActiveProfileState,
        ActiveProfileStatus,
        OrganizationProfile,
    )
    from ..theme import ThemePalette, get_mono_font
    from ..viewmodels import format_profile_details, format_profile_rows
    from ..widgets import (
        CardFrame,
        StatusBanner,
        ViewHeader,
        detach_destroyed_widget_tree,
        snapshot_widget_subtree,
    )
else:
    from core.profiles import (
        ActiveProfileState,
        ActiveProfileStatus,
        OrganizationProfile,
    )
    from presentation.theme import ThemePalette, get_mono_font
    from presentation.viewmodels import format_profile_details, format_profile_rows
    from presentation.widgets import (
        CardFrame,
        StatusBanner,
        ViewHeader,
        detach_destroyed_widget_tree,
        snapshot_widget_subtree,
    )


class ProfilesView(ttk.Frame):
    """Dedicated screen for managing reusable Organization Profiles."""

    def __init__(
        self,
        master: tk.Misc,
        palette: ThemePalette,
        *,
        on_create: Callable[[], None] | None = None,
        on_apply: Callable[[str], None] | None = None,
        on_rename: Callable[[str], None] | None = None,
        on_edit_description: Callable[[str], None] | None = None,
        on_update_from_rules: Callable[[str], None] | None = None,
        on_delete: Callable[[str], None] | None = None,
        on_import: Callable[[], None] | None = None,
        on_export: Callable[[str], None] | None = None,
        on_install_starters: Callable[[], None] | None = None,
        on_context_help: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(master, style="TFrame")
        self._palette = palette
        self._on_apply = on_apply
        self._on_rename = on_rename
        self._on_edit_description = on_edit_description
        self._on_update_from_rules = on_update_from_rules
        self._on_delete = on_delete
        self._on_export = on_export
        self._busy = False
        self._blocked = False
        self._active_profile_id: str | None = None
        self._active_state: ActiveProfileState | None = None
        self._profiles_by_id: dict[str, OrganizationProfile] = {}

        self.header = ViewHeader(
            self,
            palette,
            title="Organization Profiles",
            subtitle=(
                "Save reusable rule configurations, switch between workflows, "
                "and import or export portable JSON profiles."
            ),
            on_context_help=on_context_help,
        )
        self.header.pack(fill="x", pady=(0, 8))
        self._subtitle = self.header.subtitle_label
        self.header._left.bind("<Configure>", self._update_subtitle_wrap)

        # Two compact toolbar rows so every control remains accessible at 900x620.
        toolbar = ttk.Frame(self, style="TFrame")
        toolbar.pack(fill="x", pady=(0, 6))

        row1 = ttk.Frame(toolbar, style="TFrame")
        row1.pack(fill="x")
        self.new_button = ttk.Button(
            row1,
            text="New Profile",
            style="CompactAccent.TButton",
            command=on_create or (lambda: None),
        )
        self.new_button.pack(side="left", padx=(0, 5))
        self.apply_button = ttk.Button(
            row1,
            text="Apply",
            style="Compact.TButton",
            command=lambda: self._dispatch(self._on_apply),
            state="disabled",
        )
        self.apply_button.pack(side="left", padx=(0, 5))
        self.rename_button = ttk.Button(
            row1,
            text="Rename",
            style="Compact.TButton",
            command=lambda: self._dispatch(self._on_rename),
            state="disabled",
        )
        self.rename_button.pack(side="left", padx=(0, 5))
        self.edit_desc_button = ttk.Button(
            row1,
            text="Edit Desc.",
            style="Compact.TButton",
            command=lambda: self._dispatch(self._on_edit_description),
            state="disabled",
        )
        self.edit_desc_button.pack(side="left", padx=(0, 5))
        self.update_rules_button = ttk.Button(
            row1,
            text="Update Rules",
            style="Compact.TButton",
            command=lambda: self._dispatch(self._on_update_from_rules),
            state="disabled",
        )
        self.update_rules_button.pack(side="left", padx=(0, 5))
        self.delete_button = ttk.Button(
            row1,
            text="Delete",
            style="CompactDanger.TButton",
            command=lambda: self._dispatch(self._on_delete),
            state="disabled",
        )
        self.delete_button.pack(side="left")

        row2 = ttk.Frame(toolbar, style="TFrame")
        row2.pack(fill="x", pady=(5, 0))
        self.import_button = ttk.Button(
            row2,
            text="Import...",
            style="Compact.TButton",
            command=on_import or (lambda: None),
        )
        self.import_button.pack(side="left", padx=(0, 5))
        self.export_button = ttk.Button(
            row2,
            text="Export...",
            style="Compact.TButton",
            command=lambda: self._dispatch(self._on_export),
            state="disabled",
        )
        self.export_button.pack(side="left", padx=(0, 5))
        self.starters_button = ttk.Button(
            row2,
            text="+ Starter Profiles",
            style="Compact.TButton",
            command=on_install_starters or (lambda: None),
        )
        self.starters_button.pack(side="left", padx=(0, 8))
        ttk.Label(
            row2,
            text="Importing never auto-activates a profile.",
            style="Subtitle.TLabel",
        ).pack(side="left")

        self.banner = StatusBanner(
            self,
            palette,
            message=(
                "No saved profiles yet. Click 'New Profile' to save your current rules "
                "or '+ Starter Profiles' for Work, Study, and Personal examples."
            ),
            kind="info",
        )
        self.banner.pack(fill="x", pady=(0, 6))

        self._paned = ttk.PanedWindow(self, orient="vertical")
        self._paned.pack(fill="both", expand=True)

        # Profiles table
        self._table_card = CardFrame(self._paned, palette, padding=5)
        self._paned.add(self._table_card, weight=1)

        cols = ("active", "name", "rules", "categories", "modified", "origin")
        self.tree = ttk.Treeview(
            self._table_card.body,
            columns=cols,
            show="headings",
            selectmode="browse",
            height=5,
        )
        self.tree.heading("active", text="Active", anchor="center")
        self.tree.heading("name", text="Profile Name", anchor="w")
        self.tree.heading("rules", text="Rules", anchor="e")
        self.tree.heading("categories", text="Cats", anchor="e")
        self.tree.heading("modified", text="Last Modified", anchor="w")
        self.tree.heading("origin", text="Type", anchor="w")

        self.tree.column("active", width=74, minwidth=62, anchor="center", stretch=False)
        self.tree.column("name", width=210, minwidth=120, anchor="w", stretch=True)
        self.tree.column("rules", width=54, minwidth=46, anchor="e", stretch=False)
        self.tree.column("categories", width=52, minwidth=44, anchor="e", stretch=False)
        self.tree.column("modified", width=140, minwidth=115, anchor="w", stretch=False)
        self.tree.column("origin", width=72, minwidth=60, anchor="w", stretch=False)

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

        self.tree.bind("<<TreeviewSelect>>", self._on_selection_changed)
        self.tree.bind("<Double-1>", lambda _e: self._dispatch(self._on_apply))
        self.tree.bind("<Return>", lambda _e: self._dispatch(self._on_apply))

        # Details panel
        self._details_card = CardFrame(self._paned, palette, padding=6)
        self._paned.add(self._details_card, weight=1)
        ttk.Label(
            self._details_card.body,
            text="Selected Profile Details",
            style="CardTitle.TLabel",
        ).pack(anchor="w", pady=(0, 4))

        detail_inner = ttk.Frame(self._details_card.body, style="Surface.TFrame")
        detail_inner.pack(fill="both", expand=True)

        self.details_text = tk.Text(
            detail_inner,
            wrap="word",
            height=6,
            font=(get_mono_font(), 9),
            bg=palette.surface,
            fg=palette.text,
            insertbackground=palette.text,
            highlightbackground=palette.border,
            highlightthickness=1,
            bd=0,
            padx=8,
            pady=6,
            relief="flat",
        )
        dv_scroll = ttk.Scrollbar(detail_inner, orient="vertical", command=self.details_text.yview)
        self.details_text.configure(yscrollcommand=dv_scroll.set)
        self.details_text.grid(row=0, column=0, sticky="nsew")
        dv_scroll.grid(row=0, column=1, sticky="ns")
        detail_inner.rowconfigure(0, weight=1)
        detail_inner.columnconfigure(0, weight=1)

        self._configure_tree_tags(palette)
        self._set_details_text(
            "Select a profile above to inspect its full description, custom categories, "
            "and complete rule summary."
        )
        self._sync_buttons()

    def _update_subtitle_wrap(self, event: tk.Event) -> None:
        self._subtitle.configure(wraplength=max(260, event.width - 12))

    def _configure_tree_tags(self, palette: ThemePalette) -> None:
        self.tree.tag_configure("odd", background=palette.tree_stripe_bg)
        self.tree.tag_configure("even", background=palette.surface)
        self.tree.tag_configure("active_profile", foreground=palette.accent)
        self.tree.tag_configure("modified_profile", foreground=palette.warning)
        self.tree.tag_configure("starter_profile", foreground=palette.text_secondary)

    def _set_details_text(self, content: str) -> None:
        self.details_text.configure(state="normal")
        self.details_text.delete("1.0", "end")
        self.details_text.insert("1.0", content)
        self.details_text.configure(state="disabled")

    def selected_profile_id(self) -> str | None:
        sel = self.tree.selection()
        return sel[0] if sel else None

    def select_profile(self, profile_id: str) -> bool:
        if not self.tree.exists(profile_id):
            return False
        self.tree.selection_set(profile_id)
        self.tree.see(profile_id)
        self._on_selection_changed()
        return True

    def _dispatch(self, callback: Callable[[str], None] | None) -> None:
        pid = self.selected_profile_id()
        if pid and not self._busy and not self._blocked and callback is not None:
            callback(pid)

    def _on_selection_changed(self, _event: tk.Event | None = None) -> None:
        self._sync_buttons()
        pid = self.selected_profile_id()
        prof = self._profiles_by_id.get(pid) if pid else None
        if prof is None:
            self._set_details_text(
                "Select a profile above to inspect its full description, custom categories, "
                "and complete rule summary."
            )
            return
        if self._active_state is not None:
            is_match = prof.profile_id == self._active_state.profile_id
            is_active = is_match and self._active_state.status is ActiveProfileStatus.ACTIVE
            is_modified = is_match and self._active_state.status is ActiveProfileStatus.MODIFIED
        else:
            is_active = prof.profile_id == self._active_profile_id
            is_modified = False
        self._set_details_text(
            format_profile_details(prof, is_active=is_active, is_modified=is_modified)
        )

    def _sync_buttons(self) -> None:
        has_sel = self.selected_profile_id() is not None
        editable = has_sel and not self._busy and not self._blocked
        sel_state = "normal" if editable else "disabled"
        for btn in (
            self.apply_button,
            self.rename_button,
            self.edit_desc_button,
            self.update_rules_button,
            self.delete_button,
            self.export_button,
        ):
            btn.configure(state=sel_state)

        top_state = "normal" if (not self._busy and not self._blocked) else "disabled"
        for btn in (self.new_button, self.import_button, self.starters_button):
            btn.configure(state=top_state)

    def show_profiles(
        self,
        profiles: tuple[OrganizationProfile, ...],
        *,
        active_profile_id: str | None = None,
        active_state: ActiveProfileState | None = None,
        feedback: str | None = None,
        kind: str = "info",
    ) -> None:
        self._blocked = False
        self._active_profile_id = active_profile_id
        self._active_state = active_state
        self._profiles_by_id = {p.profile_id: p for p in profiles}
        previous = self.selected_profile_id()

        for item_id in self.tree.get_children():
            self.tree.delete(item_id)

        rows = format_profile_rows(
            profiles,
            active_profile_id=active_profile_id,
            active_state=active_state,
        )
        for idx, row in enumerate(rows):
            tags = ["odd" if idx % 2 else "even"]
            if row.is_active:
                tags.append("active_profile")
            elif row.is_modified:
                tags.append("modified_profile")
            elif row.is_starter:
                tags.append("starter_profile")
            self.tree.insert(
                "",
                "end",
                iid=row.profile_id,
                values=(
                    row.active_display,
                    row.name,
                    row.rules_count_display,
                    row.categories_count_display,
                    row.modified_display,
                    row.origin_display,
                ),
                tags=tuple(tags),
            )

        if previous and self.tree.exists(previous):
            self.tree.selection_set(previous)
            self.tree.see(previous)

        if feedback:
            self.banner.set_message(feedback, kind=kind)
        elif not rows:
            self.banner.set_message(
                "No saved profiles yet. Click 'New Profile' to save your current rules "
                "or '+ Starter Profiles' for Work, Study, and Personal examples.",
                kind="info",
            )
        elif active_state is not None and active_state.status is ActiveProfileStatus.MODIFIED:
            self.banner.set_message(
                f"Profile '{active_state.profile_name}' was applied, but current rules were "
                f"modified. Click 'Update Rules' to save changes or 'Apply' to restore.  "
                f"•  {len(rows)} saved profile(s).",
                kind="warning",
            )
        else:
            active_prof = self._profiles_by_id.get(active_profile_id) if active_profile_id else None
            active_text = (
                f"Active profile: {active_prof.name}"
                if active_prof is not None
                else "No active profile selected"
            )
            self.banner.set_message(
                f"{active_text}  •  {len(rows)} saved profile(s).",
                kind="success" if active_prof is not None else "info",
            )
        self._sync_buttons()
        self._on_selection_changed()

    def show_blocked(self, message: str) -> None:
        self._blocked = True
        self.banner.set_message(message, kind="error")
        self._sync_buttons()

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._sync_buttons()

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
        self._table_card.apply_palette(palette)
        self._details_card.apply_palette(palette)
        self.details_text.configure(
            bg=palette.surface,
            fg=palette.text,
            insertbackground=palette.text,
            highlightbackground=palette.border,
        )
        self._configure_tree_tags(palette)


__all__ = ["ProfilesView"]
