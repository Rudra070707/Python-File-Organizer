"""Reusable themed Tkinter/ttk widgets for the v2.0 presentation layer."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from tkinter import ttk

from .theme import ThemePalette, get_ui_font


class CardFrame(tk.Frame):
    """Subtle bordered surface container supporting live theme switching."""

    def __init__(self, master: tk.Misc, palette: ThemePalette, *, padding: int = 12) -> None:
        super().__init__(
            master,
            bg=palette.surface,
            highlightbackground=palette.border,
            highlightthickness=1,
            bd=0,
        )
        self.body = ttk.Frame(self, style="Surface.TFrame", padding=padding)
        self.body.pack(fill="both", expand=True)

    def apply_palette(self, palette: ThemePalette) -> None:
        self.configure(bg=palette.surface, highlightbackground=palette.border)


class StatCard(CardFrame):
    """Compact numeric summary tile used on the Organize screen."""

    def __init__(
        self, master: tk.Misc, palette: ThemePalette, label: str, value: str = "0"
    ) -> None:
        super().__init__(master, palette, padding=10)
        self._value_var = tk.StringVar(value=value)
        self._label_var = tk.StringVar(value=label)
        self.value_label = ttk.Label(
            self.body,
            textvariable=self._value_var,
            style="StatValue.TLabel",
            anchor="w",
        )
        self.value_label.pack(fill="x")
        self.caption_label = ttk.Label(
            self.body,
            textvariable=self._label_var,
            style="StatLabel.TLabel",
            anchor="w",
        )
        self.caption_label.pack(fill="x", pady=(2, 0))

    def set_value(self, value: str) -> None:
        self._value_var.set(value)


class StatusBanner(tk.Frame):
    """Contextual info / warning / error banner with live theme updates."""

    def __init__(
        self,
        master: tk.Misc,
        palette: ThemePalette,
        *,
        message: str = "",
        kind: str = "info",
    ) -> None:
        super().__init__(
            master,
            bg=palette.info_bg,
            highlightthickness=1,
            highlightbackground=palette.border,
            bd=0,
        )
        self._kind = kind
        self._palette = palette
        self._text_var = tk.StringVar(value=message)
        self._label = tk.Label(
            self,
            textvariable=self._text_var,
            bg=palette.info_bg,
            fg=palette.text,
            font=(get_ui_font(), 9),
            anchor="w",
            justify="left",
            wraplength=760,
            padx=12,
            pady=8,
        )
        self._label.pack(fill="x")
        self.bind("<Configure>", self._update_wrap)
        self.apply_palette(palette)

    def _update_wrap(self, event: tk.Event) -> None:
        new_wrap = max(240, event.width - 28)
        self._label.configure(wraplength=new_wrap)

    def _colors_for_kind(self, palette: ThemePalette, kind: str) -> tuple[str, str]:
        if kind == "error":
            return (palette.error_bg, palette.error)
        if kind == "warning":
            return (palette.warning_bg, palette.warning)
        if kind == "success":
            return (palette.success_bg, palette.success)
        return (palette.info_bg, palette.accent)

    def set_message(self, message: str, *, kind: str = "info") -> None:
        self._kind = kind
        self._text_var.set(message)
        self.apply_palette(self._palette)

    def apply_palette(self, palette: ThemePalette) -> None:
        self._palette = palette
        bg, border = self._colors_for_kind(palette, self._kind)
        self.configure(bg=bg, highlightbackground=border)
        self._label.configure(bg=bg, fg=palette.text)


class NavButton(tk.Button):
    """Accessible sidebar navigation item with active/hover/focus states."""

    def __init__(
        self,
        master: tk.Misc,
        palette: ThemePalette,
        *,
        text: str,
        icon: str,
        command: Callable[[], None],
    ) -> None:
        self._palette = palette
        self._active = False
        super().__init__(
            master,
            text=f"  {icon}   {text}",
            command=command,
            anchor="w",
            relief="flat",
            bd=0,
            padx=14,
            pady=10,
            cursor="hand2",
            font=(get_ui_font(), 10),
            takefocus=True,
            highlightthickness=2,
        )
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Return>", lambda _e: self.invoke())
        self.bind("<space>", lambda _e: self.invoke())
        self.apply_palette(palette)

    def set_active(self, active: bool) -> None:
        self._active = active
        self.apply_palette(self._palette)

    def _on_enter(self, _event: tk.Event) -> None:
        if not self._active:
            self.configure(bg=self._palette.sidebar_hover)

    def _on_leave(self, _event: tk.Event) -> None:
        self.apply_palette(self._palette)

    def apply_palette(self, palette: ThemePalette) -> None:
        self._palette = palette
        if self._active:
            bg = palette.sidebar_active
            fg = palette.accent
            font_style = (get_ui_font(), 10, "bold")
        else:
            bg = palette.sidebar_bg
            fg = palette.text_secondary
            font_style = (get_ui_font(), 10)
        self.configure(
            bg=bg,
            fg=fg,
            activebackground=palette.sidebar_active,
            activeforeground=palette.accent,
            highlightbackground=bg,
            highlightcolor=palette.accent,
            font=font_style,
        )


__all__ = ["CardFrame", "NavButton", "StatCard", "StatusBanner"]
