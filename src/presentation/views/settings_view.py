"""Settings view persisting theme preference, duplicate strategy, and last folder."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from tkinter import ttk

if __package__ and __package__.count(".") >= 2:
    from ...core.models import DuplicateStrategy
    from ...services.settings_service import AppSettings, ThemePreference
    from ..theme import ThemePalette
    from ..widgets import CardFrame, StatusBanner
else:
    from core.models import DuplicateStrategy
    from presentation.theme import ThemePalette
    from presentation.widgets import CardFrame, StatusBanner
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
    ) -> None:
        super().__init__(master, style="TFrame")
        self._palette = palette
        self._on_theme_change = on_theme_change
        self._on_strategy_change = on_strategy_change

        header = ttk.Frame(self, style="TFrame")
        header.pack(fill="x", pady=(0, 12))
        ttk.Label(header, text="Settings", style="Title.TLabel").pack(anchor="w")
        ttk.Label(
            header,
            text="Preferences are validated and persisted atomically across restarts.",
            style="Subtitle.TLabel",
        ).pack(anchor="w", pady=(2, 0))

        self.banner = StatusBanner(
            self,
            palette,
            message=f"Settings file: {settings_path}",
            kind="info",
        )
        self.banner.pack(fill="x", pady=(0, 10))

        # Appearance card
        self._appearance_card = CardFrame(self, palette, padding=14)
        self._appearance_card.pack(fill="x", pady=(0, 10))
        ttk.Label(self._appearance_card.body, text="Appearance", style="CardTitle.TLabel").pack(
            anchor="w"
        )
        ttk.Label(
            self._appearance_card.body,
            text="Choose how the application theme is selected (System reads Windows app theme; falls back to Light elsewhere).",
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
            radio.pack(side="left", padx=(0, 18))
            self.theme_radiobuttons.append(radio)

        # Duplicate handling card
        self._dup_card = CardFrame(self, palette, padding=14)
        self._dup_card.pack(fill="x", pady=(0, 10))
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
            text="Rename (append _1, _2, preserving compound extensions)",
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
        self._folder_card = CardFrame(self, palette, padding=14)
        self._folder_card.pack(fill="x", pady=(0, 10))
        ttk.Label(self._folder_card.body, text="Last Folder", style="CardTitle.TLabel").pack(
            anchor="w"
        )
        self.last_folder_var = tk.StringVar(value=settings.last_folder or "(none)")
        row = ttk.Frame(self._folder_card.body, style="Surface.TFrame")
        row.pack(fill="x", pady=(6, 0))
        ttk.Label(row, textvariable=self.last_folder_var, style="Card.TLabel").pack(
            side="left", fill="x", expand=True
        )
        self.clear_folder_button = ttk.Button(
            row, text="Clear Saved Folder", command=on_clear_last_folder
        )
        self.clear_folder_button.pack(side="right")

    def _handle_theme(self) -> None:
        self._on_theme_change(ThemePreference(self.theme_var.get()))

    def _handle_strategy(self) -> None:
        self._on_strategy_change(DuplicateStrategy(self.strategy_var.get()))

    def set_busy(self, busy: bool) -> None:
        state = "disabled" if busy else "normal"
        for widget in (*self.theme_radiobuttons, *self.strategy_radiobuttons):
            widget.configure(state=state)
        self.clear_folder_button.configure(state=state)

    def sync_settings(self, settings: AppSettings) -> None:
        self.theme_var.set(settings.theme.value)
        self.strategy_var.set(settings.duplicate_strategy.value)
        self.last_folder_var.set(settings.last_folder or "(none)")

    def show_feedback(self, message: str, *, kind: str = "info") -> None:
        self.banner.set_message(message, kind=kind)

    def apply_palette(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.banner.apply_palette(palette)
        self._appearance_card.apply_palette(palette)
        self._dup_card.apply_palette(palette)
        self._folder_card.apply_palette(palette)


__all__ = ["SettingsView"]
