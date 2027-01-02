"""Upgraded v3.0 Settings view: Appearance, Motion, Duplicates, Onboarding, and About."""

from __future__ import annotations

import contextlib
import tkinter as tk
from collections.abc import Callable
from tkinter import ttk

if __package__ and __package__.count(".") >= 2:
    from ...brand import PRODUCT_NAME
    from ...core.models import DuplicateStrategy
    from ...services.settings_service import AppSettings, ThemePreference
    from ..theme import ThemePalette
    from ..widgets import (
        CardFrame,
        StatusBanner,
        ViewHeader,
        detach_destroyed_widget_tree,
        snapshot_widget_subtree,
    )
else:
    from brand import PRODUCT_NAME
    from core.models import DuplicateStrategy
    from presentation.theme import ThemePalette
    from presentation.widgets import (
        CardFrame,
        StatusBanner,
        ViewHeader,
        detach_destroyed_widget_tree,
        snapshot_widget_subtree,
    )
    from services.settings_service import AppSettings, ThemePreference


class SettingsView(ttk.Frame):
    """Configures persisted application preferences through ``SettingsService``."""

    def __init__(
        self,
        master: tk.Misc,
        palette: ThemePalette,
        *,
        settings: AppSettings,
        settings_path: str,
        on_theme_change: Callable[[ThemePreference], None],
        on_strategy_change: Callable[[DuplicateStrategy], None],
        on_clear_last_folder: Callable[[], None],
        on_reduced_motion_change: Callable[[bool], None] | None = None,
        on_replay_tour: Callable[[], None] | None = None,
        on_reset_onboarding: Callable[[], None] | None = None,
        on_open_about: Callable[[], None] | None = None,
        on_open_data_folder: Callable[[], None] | None = None,
        on_open_shortcuts: Callable[[], None] | None = None,
        on_context_help: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(master, style="TFrame")
        self._palette = palette
        self._busy = False
        self._has_last_folder = bool(settings.last_folder)
        self._on_theme_change = on_theme_change
        self._on_strategy_change = on_strategy_change
        self._on_reduced_motion_change = on_reduced_motion_change

        self.header = ViewHeader(
            self,
            palette,
            title="Settings",
            subtitle="Preferences save atomically across restarts — zero cloud or telemetry.",
            on_context_help=on_context_help,
        )
        self.header.pack(fill="x", pady=(0, 10))

        self.banner = StatusBanner(
            self,
            palette,
            message=f"Settings file: {settings_path}",
            kind="info",
        )
        self.banner.pack(fill="x", pady=(0, 10))

        # Scrollable body so small window heights and >=125% DPI keep all controls reachable.
        self._scroll_canvas = tk.Canvas(
            self, bg=palette.bg, bd=0, highlightthickness=0, takefocus=0
        )
        self._v_scroll = ttk.Scrollbar(self, orient="vertical", command=self._scroll_canvas.yview)
        self._scroll_canvas.configure(yscrollcommand=self._v_scroll.set)
        self._v_scroll.pack(side="right", fill="y")
        self._scroll_canvas.pack(side="left", fill="both", expand=True)

        self._inner = tk.Frame(self._scroll_canvas, bg=palette.bg)
        self._inner_win = self._scroll_canvas.create_window((0, 0), window=self._inner, anchor="nw")
        self._inner.bind(
            "<Configure>",
            lambda _e: self._scroll_canvas.configure(scrollregion=self._scroll_canvas.bbox("all")),
        )
        self._scroll_canvas.bind(
            "<Configure>",
            lambda e: self._scroll_canvas.itemconfigure(self._inner_win, width=e.width),
        )
        self._scroll_canvas.bind(
            "<Prior>", lambda _e: self._scroll_canvas.yview_scroll(-1, "pages")
        )
        self._scroll_canvas.bind("<Next>", lambda _e: self._scroll_canvas.yview_scroll(1, "pages"))
        self._scroll_canvas.bind("<Home>", lambda _e: self._scroll_canvas.yview_moveto(0.0))
        self._scroll_canvas.bind("<End>", lambda _e: self._scroll_canvas.yview_moveto(1.0))
        self._bind_wheel(self._scroll_canvas)

        # Appearance & Motion card
        self._appearance_card = CardFrame(self._inner, palette, padding=14)
        self._appearance_card.pack(fill="x", pady=(0, 10), padx=(0, 6))
        ttk.Label(
            self._appearance_card.body, text="Appearance & Motion", style="CardTitle.TLabel"
        ).pack(anchor="w")
        ttk.Label(
            self._appearance_card.body,
            text="System (recommended default) follows your Windows Light/Dark mode.",
            style="CardMuted.TLabel",
        ).pack(anchor="w", pady=(2, 8))

        self.theme_var = tk.StringVar(value=settings.theme.value)
        theme_row = ttk.Frame(self._appearance_card.body, style="Surface.TFrame")
        theme_row.pack(anchor="w")
        self.theme_radiobuttons: list[ttk.Radiobutton] = []
        for label, value in (
            ("System", ThemePreference.SYSTEM.value),
            ("Light", ThemePreference.LIGHT.value),
            ("Dark", ThemePreference.DARK.value),
        ):
            radio = ttk.Radiobutton(
                theme_row,
                text=label,
                value=value,
                variable=self.theme_var,
                command=self._handle_theme,
            )
            radio.pack(side="left", padx=(0, 20))
            self.theme_radiobuttons.append(radio)

        self.reduced_motion_var = tk.BooleanVar(value=settings.reduced_motion)
        self.reduced_motion_check = ttk.Checkbutton(
            self._appearance_card.body,
            text="Reduce animations (applies immediately to hover transitions, progress, charts, and toasts)",
            variable=self.reduced_motion_var,
            command=self._handle_reduced_motion,
        )
        self.reduced_motion_check.pack(anchor="w", pady=(10, 0))

        self.theme_status_var = tk.StringVar(value="")
        ttk.Label(
            self._appearance_card.body,
            textvariable=self.theme_status_var,
            style="CardMuted.TLabel",
        ).pack(anchor="w", pady=(6, 0))

        # Duplicate handling card
        self._dup_card = CardFrame(self._inner, palette, padding=14)
        self._dup_card.pack(fill="x", pady=(0, 10), padx=(0, 6))
        ttk.Label(self._dup_card.body, text="Duplicate Handling", style="CardTitle.TLabel").pack(
            anchor="w"
        )
        ttk.Label(
            self._dup_card.body,
            text="Default behavior when a destination filename already exists (existing files are never overwritten).",
            style="CardMuted.TLabel",
        ).pack(anchor="w", pady=(2, 8))

        self.strategy_var = tk.StringVar(value=settings.duplicate_strategy.value)
        dup_row = ttk.Frame(self._dup_card.body, style="Surface.TFrame")
        dup_row.pack(anchor="w")
        rename_radio = ttk.Radiobutton(
            dup_row,
            text="Rename — recommended (append _1, _2, preserving compound extensions)",
            value=DuplicateStrategy.RENAME.value,
            variable=self.strategy_var,
            command=self._handle_strategy,
        )
        rename_radio.pack(anchor="w", pady=2)
        skip_radio = ttk.Radiobutton(
            dup_row,
            text="Skip (leave colliding file untouched in source folder)",
            value=DuplicateStrategy.SKIP.value,
            variable=self.strategy_var,
            command=self._handle_strategy,
        )
        skip_radio.pack(anchor="w", pady=2)
        self.strategy_radiobuttons: list[ttk.Radiobutton] = [rename_radio, skip_radio]

        # Folder memory card
        self._folder_card = CardFrame(self._inner, palette, padding=14)
        self._folder_card.pack(fill="x", pady=(0, 10), padx=(0, 6))
        ttk.Label(self._folder_card.body, text="Last Folder", style="CardTitle.TLabel").pack(
            anchor="w"
        )
        self.last_folder_var = tk.StringVar(value=settings.last_folder or "(none)")
        self.last_folder_hint_var = tk.StringVar(value="")
        row = ttk.Frame(self._folder_card.body, style="Surface.TFrame")
        row.pack(fill="x", pady=(6, 0))
        ttk.Label(row, textvariable=self.last_folder_var, style="Card.TLabel").pack(
            side="left", fill="x", expand=True
        )
        self.clear_folder_button = ttk.Button(
            row, text="Clear Saved Folder", command=on_clear_last_folder
        )
        self.clear_folder_button.pack(side="right")
        ttk.Label(
            self._folder_card.body,
            textvariable=self.last_folder_hint_var,
            style="CardMuted.TLabel",
        ).pack(anchor="w", pady=(4, 0))

        # Onboarding, Help & Diagnostics card
        self._extras_card = CardFrame(self._inner, palette, padding=14)
        self._extras_card.pack(fill="x", padx=(0, 6))
        ttk.Label(
            self._extras_card.body, text="Guided Tour, Help & Diagnostics", style="CardTitle.TLabel"
        ).pack(anchor="w")
        ttk.Label(
            self._extras_card.body,
            text="Replay the welcome walkthrough, browse keyboard shortcuts, reset the Home checklist, or inspect app info and logs.",
            style="CardMuted.TLabel",
        ).pack(anchor="w", pady=(2, 8))
        erow = ttk.Frame(self._extras_card.body, style="Surface.TFrame")
        erow.pack(anchor="w")
        self.shortcuts_button = ttk.Button(
            erow,
            text="Keyboard Shortcuts",
            style="Compact.TButton",
            command=on_open_shortcuts or (lambda: None),
        )
        self.shortcuts_button.pack(side="left", padx=(0, 8))
        self.replay_tour_button = ttk.Button(
            erow,
            text="Replay Quick Tour",
            style="Compact.TButton",
            command=on_replay_tour or (lambda: None),
        )
        self.replay_tour_button.pack(side="left", padx=(0, 8))
        self.reset_onboarding_button = ttk.Button(
            erow,
            text="Reset Checklist",
            style="Compact.TButton",
            command=on_reset_onboarding or (lambda: None),
        )
        self.reset_onboarding_button.pack(side="left", padx=(0, 8))
        self.open_data_button = ttk.Button(
            erow,
            text="Open Data Folder",
            style="Compact.TButton",
            command=on_open_data_folder or (lambda: None),
        )
        self.open_data_button.pack(side="left", padx=(0, 8))
        self.about_button = ttk.Button(
            erow,
            text=f"About {PRODUCT_NAME}",
            style="Compact.TButton",
            command=on_open_about or (lambda: None),
        )
        self.about_button.pack(side="left")
        self._bind_focus_scroll(
            (
                *self.theme_radiobuttons,
                self.reduced_motion_check,
                *self.strategy_radiobuttons,
                self.clear_folder_button,
                self.shortcuts_button,
                self.replay_tour_button,
                self.reset_onboarding_button,
                self.open_data_button,
                self.about_button,
            )
        )
        self.sync_settings(settings)

    def _bind_focus_scroll(self, widgets: tuple[tk.Widget, ...]) -> None:
        for widget in widgets:
            widget.bind(
                "<FocusIn>",
                lambda _e, target=widget: self._scroll_widget_into_view(target),
                add="+",
            )

    def _scroll_widget_into_view(self, widget: tk.Widget) -> None:
        with contextlib.suppress(tk.TclError):
            self.update_idletasks()
            bbox = self._scroll_canvas.bbox("all")
            view_h = self._scroll_canvas.winfo_height()
            if not bbox or view_h <= 1:
                return
            total_h = max(1, bbox[3] - bbox[1])
            if total_h <= view_h:
                return
            inner_top = self._inner.winfo_rooty()
            w_top = widget.winfo_rooty() - inner_top
            w_bot = w_top + widget.winfo_height()
            cur_top_frac, cur_bot_frac = self._scroll_canvas.yview()
            cur_top = cur_top_frac * total_h
            cur_bot = cur_bot_frac * total_h
            pad = 16
            if w_top - pad < cur_top:
                self._scroll_canvas.yview_moveto(max(0.0, (w_top - pad) / total_h))
            elif w_bot + pad > cur_bot:
                self._scroll_canvas.yview_moveto(
                    min(1.0, max(0.0, (w_bot + pad - view_h) / total_h))
                )

    def _bind_wheel(self, canvas: tk.Canvas) -> None:
        toplevel = self.winfo_toplevel()

        def on_wheel(event: tk.Event) -> None:
            if not self.winfo_exists() or not self.winfo_ismapped():
                return
            delta = getattr(event, "delta", 0)
            if not delta:
                return
            rx, ry = event.x_root, event.y_root
            x0 = canvas.winfo_rootx()
            y0 = canvas.winfo_rooty()
            if x0 <= rx <= x0 + canvas.winfo_width() and y0 <= ry <= y0 + canvas.winfo_height():
                canvas.yview_scroll(int(-1 * (delta / 120)), "units")

        self._wheel_toplevel: tk.Misc | None = toplevel
        self._wheel_bind_id: str | None = toplevel.bind("<MouseWheel>", on_wheel, add="+")

    def _unbind_wheel(self) -> None:
        bind_id = getattr(self, "_wheel_bind_id", None)
        toplevel = getattr(self, "_wheel_toplevel", None)
        self._wheel_bind_id = None
        self._wheel_toplevel = None
        if bind_id is None or toplevel is None:
            return
        with contextlib.suppress(tk.TclError):
            current = toplevel.bind("<MouseWheel>")
            if current:
                remaining = [ln for ln in current.splitlines() if ln.strip() and bind_id not in ln]
                if remaining:
                    toplevel.bind("<MouseWheel>", "\n".join(remaining))
                else:
                    toplevel.unbind("<MouseWheel>")
        with contextlib.suppress(tk.TclError):
            toplevel.deletecommand(bind_id)

    def _update_theme_status(self) -> None:
        effective = self._palette.name.capitalize()
        pref = self.theme_var.get()
        if pref == ThemePreference.SYSTEM.value:
            self.theme_status_var.set(f"Active now: {effective} (following Windows System setting)")
        else:
            self.theme_status_var.set(f"Active now: {effective}")

    def _handle_theme(self) -> None:
        self._on_theme_change(ThemePreference(self.theme_var.get()))

    def _handle_strategy(self) -> None:
        self._on_strategy_change(DuplicateStrategy(self.strategy_var.get()))

    def _handle_reduced_motion(self) -> None:
        if self._on_reduced_motion_change is not None:
            self._on_reduced_motion_change(bool(self.reduced_motion_var.get()))

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        state = "disabled" if busy else "normal"
        for widget in (*self.theme_radiobuttons, *self.strategy_radiobuttons):
            widget.configure(state=state)
        self.reduced_motion_check.configure(state=state)
        self.clear_folder_button.configure(state=state)

    def sync_settings(self, settings: AppSettings) -> None:
        self.theme_var.set(settings.theme.value)
        self.strategy_var.set(settings.duplicate_strategy.value)
        self.reduced_motion_var.set(settings.reduced_motion)
        self._has_last_folder = bool(settings.last_folder)
        self.last_folder_var.set(settings.last_folder or "(none)")
        self.last_folder_hint_var.set(
            "Restored as your starting Organize folder on next launch."
            if self._has_last_folder
            else "No folder saved yet."
        )
        self._update_theme_status()

    def show_feedback(self, message: str, *, kind: str = "info") -> None:
        self.banner.set_message(message, kind=kind)

    def destroy(self) -> None:
        """Destroy this view, detach toplevel wheel binding, and break ``.master`` cycles."""
        if getattr(self, "_widget_destroyed", False):
            self._unbind_wheel()
            return
        self._widget_destroyed = True
        self._unbind_wheel()
        descendants = snapshot_widget_subtree(self)
        try:
            super().destroy()
        finally:
            detach_destroyed_widget_tree(descendants)
            self.master = None  # type: ignore[assignment]

    def apply_palette(self, palette: ThemePalette) -> None:
        self._palette = palette
        self._update_theme_status()
        self.header.apply_palette(palette)
        self.banner.apply_palette(palette)
        self._scroll_canvas.configure(bg=palette.bg)
        self._inner.configure(bg=palette.bg)
        self._appearance_card.apply_palette(palette)
        self._dup_card.apply_palette(palette)
        self._folder_card.apply_palette(palette)
        self._extras_card.apply_palette(palette)


__all__ = ["SettingsView"]
