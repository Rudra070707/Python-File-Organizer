"""Centralized Light, Dark, and System theme palettes and ttk styling."""

from __future__ import annotations

import os
import tkinter as tk
from dataclasses import dataclass
from tkinter import ttk

if __package__ and "." in __package__:
    from ..services.settings_service import ThemePreference
else:
    from services.settings_service import ThemePreference


@dataclass(frozen=True)
class ThemePalette:
    """Color tokens for a coherent, high-contrast desktop theme."""

    name: str
    bg: str
    surface: str
    surface_alt: str
    sidebar_bg: str
    sidebar_active: str
    sidebar_hover: str
    border: str
    text: str
    text_secondary: str
    text_muted: str
    accent: str
    accent_hover: str
    accent_text: str
    success: str
    success_bg: str
    warning: str
    warning_bg: str
    error: str
    error_bg: str
    info_bg: str
    input_bg: str
    disabled_bg: str
    disabled_fg: str
    tree_select_bg: str
    tree_select_fg: str
    tree_stripe_bg: str


LIGHT_PALETTE = ThemePalette(
    name="light",
    bg="#F4F6F9",
    surface="#FFFFFF",
    surface_alt="#EEF2F6",
    sidebar_bg="#EAEFF5",
    sidebar_active="#DBEAFE",
    sidebar_hover="#E2E8F0",
    border="#CBD5E1",
    text="#0F172A",
    text_secondary="#334155",
    text_muted="#64748B",
    accent="#2563EB",
    accent_hover="#1D4ED8",
    accent_text="#FFFFFF",
    success="#15803D",
    success_bg="#DCFCE7",
    warning="#B45309",
    warning_bg="#FEF3C7",
    error="#B91C1C",
    error_bg="#FEE2E2",
    info_bg="#DBEAFE",
    input_bg="#FFFFFF",
    disabled_bg="#E2E8F0",
    disabled_fg="#94A3B8",
    tree_select_bg="#2563EB",
    tree_select_fg="#FFFFFF",
    tree_stripe_bg="#F8FAFC",
)

DARK_PALETTE = ThemePalette(
    name="dark",
    bg="#0F172A",
    surface="#1E293B",
    surface_alt="#273449",
    sidebar_bg="#111C31",
    sidebar_active="#1E3A5F",
    sidebar_hover="#1A2942",
    border="#334155",
    text="#F8FAFC",
    text_secondary="#CBD5E1",
    text_muted="#94A3B8",
    accent="#3B82F6",
    accent_hover="#60A5FA",
    accent_text="#FFFFFF",
    success="#22C55E",
    success_bg="#0D2B1C",
    warning="#F59E0B",
    warning_bg="#33260C",
    error="#EF4444",
    error_bg="#34141A",
    info_bg="#152B4A",
    input_bg="#0F172A",
    disabled_bg="#1F2B3F",
    disabled_fg="#64748B",
    tree_select_bg="#2563EB",
    tree_select_fg="#FFFFFF",
    tree_stripe_bg="#182334",
)


def detect_system_theme() -> str:
    """
    Detect the OS preferred app theme (``"light"`` or ``"dark"``).

    - Windows: reads ``AppsUseLightTheme`` from
      ``HKCU\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Themes\\Personalize``
      using stdlib ``winreg``.
    - Other platforms or unavailable registry keys: safely falls back to
      ``"light"`` rather than guessing.
    """
    if os.name != "nt":
        return "light"

    try:
        import winreg

        key_path = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Themes\Personalize"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
            value, _reg_type = winreg.QueryValueEx(key, "AppsUseLightTheme")
        return "light" if int(value) != 0 else "dark"
    except OSError:
        return "light"


def resolve_palette(preference: ThemePreference) -> ThemePalette:
    """Resolve a ``ThemePreference`` to a concrete ``ThemePalette``."""
    if preference is ThemePreference.DARK:
        return DARK_PALETTE
    if preference is ThemePreference.LIGHT:
        return LIGHT_PALETTE
    detected = detect_system_theme()
    return DARK_PALETTE if detected == "dark" else LIGHT_PALETTE


def get_ui_font() -> str:
    """Return a clean platform-appropriate sans-serif font family."""
    return "Segoe UI" if os.name == "nt" else "TkDefaultFont"


def get_mono_font() -> str:
    """Return a clean platform-appropriate monospace font family."""
    return "Consolas" if os.name == "nt" else "TkFixedFont"


def enable_windows_dpi_awareness() -> None:
    """Best-effort per-monitor/system DPI awareness on Windows."""
    if os.name != "nt":
        return
    try:
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        pass


def apply_ttk_theme(root: tk.Misc, palette: ThemePalette) -> ttk.Style:
    """Configure coherent ttk widget styles using the ``clam`` theme engine."""
    style = ttk.Style(root)
    if "clam" in style.theme_names():
        style.theme_use("clam")

    ui_font = get_ui_font()
    root.configure(bg=palette.bg)  # type: ignore[call-arg]

    style.configure(".", background=palette.bg, foreground=palette.text, font=(ui_font, 10))
    style.configure("TFrame", background=palette.bg)
    style.configure("Surface.TFrame", background=palette.surface)
    style.configure("Sidebar.TFrame", background=palette.sidebar_bg)

    style.configure("TLabel", background=palette.bg, foreground=palette.text, font=(ui_font, 10))
    style.configure(
        "Title.TLabel",
        background=palette.bg,
        foreground=palette.text,
        font=(ui_font, 17, "bold"),
    )
    style.configure(
        "Subtitle.TLabel",
        background=palette.bg,
        foreground=palette.text_muted,
        font=(ui_font, 10),
    )
    style.configure(
        "Card.TLabel",
        background=palette.surface,
        foreground=palette.text,
        font=(ui_font, 10),
    )
    style.configure(
        "CardTitle.TLabel",
        background=palette.surface,
        foreground=palette.text,
        font=(ui_font, 11, "bold"),
    )
    style.configure(
        "CardMuted.TLabel",
        background=palette.surface,
        foreground=palette.text_muted,
        font=(ui_font, 9),
    )
    style.configure(
        "StatValue.TLabel",
        background=palette.surface,
        foreground=palette.text,
        font=(ui_font, 16, "bold"),
    )
    style.configure(
        "StatLabel.TLabel",
        background=palette.surface,
        foreground=palette.text_muted,
        font=(ui_font, 9),
    )
    style.configure(
        "SidebarBrand.TLabel",
        background=palette.sidebar_bg,
        foreground=palette.text,
        font=(ui_font, 12, "bold"),
    )
    style.configure(
        "SidebarVersion.TLabel",
        background=palette.sidebar_bg,
        foreground=palette.text_muted,
        font=(ui_font, 9),
    )

    style.configure(
        "TButton",
        background=palette.surface_alt,
        foreground=palette.text,
        bordercolor=palette.border,
        lightcolor=palette.surface_alt,
        darkcolor=palette.surface_alt,
        padding=(12, 6),
        font=(ui_font, 10),
    )
    style.map(
        "TButton",
        background=[
            ("disabled", palette.disabled_bg),
            ("active", palette.sidebar_hover),
        ],
        foreground=[("disabled", palette.disabled_fg)],
    )

    style.configure(
        "Accent.TButton",
        background=palette.accent,
        foreground=palette.accent_text,
        bordercolor=palette.accent,
        lightcolor=palette.accent,
        darkcolor=palette.accent,
        padding=(14, 6),
        font=(ui_font, 10, "bold"),
    )
    style.map(
        "Accent.TButton",
        background=[
            ("disabled", palette.disabled_bg),
            ("active", palette.accent_hover),
        ],
        foreground=[("disabled", palette.disabled_fg)],
        bordercolor=[("disabled", palette.border)],
        lightcolor=[("disabled", palette.disabled_bg)],
        darkcolor=[("disabled", palette.disabled_bg)],
    )

    style.configure(
        "Danger.TButton",
        background=palette.error,
        foreground="#FFFFFF",
        bordercolor=palette.error,
        lightcolor=palette.error,
        darkcolor=palette.error,
        padding=(12, 6),
        font=(ui_font, 10, "bold"),
    )
    style.map(
        "Danger.TButton",
        background=[("disabled", palette.disabled_bg)],
        foreground=[("disabled", palette.disabled_fg)],
        bordercolor=[("disabled", palette.border)],
        lightcolor=[("disabled", palette.disabled_bg)],
        darkcolor=[("disabled", palette.disabled_bg)],
    )

    style.configure(
        "TEntry",
        fieldbackground=palette.input_bg,
        foreground=palette.text,
        bordercolor=palette.border,
        insertcolor=palette.text,
        padding=6,
    )
    style.map(
        "TEntry",
        fieldbackground=[("disabled", palette.disabled_bg)],
        foreground=[("disabled", palette.disabled_fg)],
    )

    style.configure(
        "TCombobox",
        fieldbackground=palette.input_bg,
        background=palette.surface_alt,
        foreground=palette.text,
        arrowcolor=palette.text,
        bordercolor=palette.border,
        padding=5,
    )
    style.map(
        "TCombobox",
        fieldbackground=[
            ("readonly", palette.input_bg),
            ("disabled", palette.disabled_bg),
        ],
        foreground=[
            ("readonly", palette.text),
            ("disabled", palette.disabled_fg),
        ],
    )

    style.configure(
        "TRadiobutton",
        background=palette.surface,
        foreground=palette.text,
        indicatorbackground=palette.input_bg,
        indicatorforeground=palette.accent_text,
        upperbordercolor=palette.text_muted,
        lowerbordercolor=palette.text_muted,
        focuscolor=palette.accent,
        font=(ui_font, 10),
    )
    style.map(
        "TRadiobutton",
        background=[("active", palette.surface)],
        foreground=[("disabled", palette.disabled_fg)],
        indicatorbackground=[
            ("disabled", palette.disabled_bg),
            ("selected", palette.accent),
            ("active", palette.surface_alt),
            ("!selected", palette.input_bg),
        ],
        indicatorforeground=[
            ("disabled", palette.disabled_fg),
            ("selected", palette.accent_text),
        ],
        upperbordercolor=[
            ("disabled", palette.border),
            ("selected", palette.accent),
            ("active", palette.accent),
            ("focus", palette.accent),
            ("!selected", palette.text_muted),
        ],
        lowerbordercolor=[
            ("disabled", palette.border),
            ("selected", palette.accent),
            ("active", palette.accent),
            ("focus", palette.accent),
            ("!selected", palette.text_muted),
        ],
    )

    style.configure(
        "Treeview",
        background=palette.surface,
        foreground=palette.text,
        fieldbackground=palette.surface,
        bordercolor=palette.border,
        rowheight=26,
        font=(ui_font, 9),
    )
    style.configure(
        "Treeview.Heading",
        background=palette.surface_alt,
        foreground=palette.text_secondary,
        bordercolor=palette.border,
        font=(ui_font, 9, "bold"),
        padding=(8, 5),
    )
    style.map(
        "Treeview",
        background=[("selected", palette.tree_select_bg)],
        foreground=[("selected", palette.tree_select_fg)],
    )

    style.configure(
        "TProgressbar",
        background=palette.accent,
        troughcolor=palette.surface_alt,
        bordercolor=palette.border,
        lightcolor=palette.accent,
        darkcolor=palette.accent,
        thickness=10,
    )

    style.configure(
        "TScrollbar",
        background=palette.surface_alt,
        troughcolor=palette.bg,
        bordercolor=palette.border,
        arrowcolor=palette.text_muted,
    )
    style.configure("TSeparator", background=palette.border)

    style.configure(
        "Compact.TButton",
        background=palette.surface_alt,
        foreground=palette.text,
        bordercolor=palette.border,
        lightcolor=palette.surface_alt,
        darkcolor=palette.surface_alt,
        padding=(8, 4),
        font=(ui_font, 9),
    )
    style.map(
        "Compact.TButton",
        background=[
            ("disabled", palette.disabled_bg),
            ("active", palette.sidebar_hover),
        ],
        foreground=[("disabled", palette.disabled_fg)],
    )

    style.configure(
        "CompactAccent.TButton",
        background=palette.accent,
        foreground=palette.accent_text,
        bordercolor=palette.accent,
        lightcolor=palette.accent,
        darkcolor=palette.accent,
        padding=(10, 4),
        font=(ui_font, 9, "bold"),
    )
    style.map(
        "CompactAccent.TButton",
        background=[
            ("disabled", palette.disabled_bg),
            ("active", palette.accent_hover),
        ],
        foreground=[("disabled", palette.disabled_fg)],
        bordercolor=[("disabled", palette.border)],
        lightcolor=[("disabled", palette.disabled_bg)],
        darkcolor=[("disabled", palette.disabled_bg)],
    )

    style.configure(
        "CompactDanger.TButton",
        background=palette.error,
        foreground="#FFFFFF",
        bordercolor=palette.error,
        lightcolor=palette.error,
        darkcolor=palette.error,
        padding=(8, 4),
        font=(ui_font, 9, "bold"),
    )
    style.map(
        "CompactDanger.TButton",
        background=[("disabled", palette.disabled_bg)],
        foreground=[("disabled", palette.disabled_fg)],
        bordercolor=[("disabled", palette.border)],
        lightcolor=[("disabled", palette.disabled_bg)],
        darkcolor=[("disabled", palette.disabled_bg)],
    )

    style.configure(
        "TNotebook",
        background=palette.bg,
        bordercolor=palette.border,
        tabmargins=(0, 0, 0, 0),
    )
    style.configure(
        "TNotebook.Tab",
        background=palette.surface_alt,
        foreground=palette.text_secondary,
        bordercolor=palette.border,
        padding=(12, 5),
        font=(ui_font, 9, "bold"),
    )
    style.map(
        "TNotebook.Tab",
        background=[
            ("selected", palette.surface),
            ("active", palette.sidebar_hover),
        ],
        foreground=[
            ("selected", palette.accent),
            ("active", palette.text),
        ],
    )

    style.configure(
        "TCheckbutton",
        background=palette.surface,
        foreground=palette.text,
        indicatorbackground=palette.input_bg,
        indicatorforeground=palette.accent_text,
        upperbordercolor=palette.text_muted,
        lowerbordercolor=palette.text_muted,
        focuscolor=palette.accent,
        font=(ui_font, 9),
    )
    style.map(
        "TCheckbutton",
        background=[("active", palette.surface)],
        foreground=[("disabled", palette.disabled_fg)],
        indicatorbackground=[
            ("disabled", palette.disabled_bg),
            ("selected", palette.accent),
            ("!selected", palette.input_bg),
        ],
        indicatorforeground=[
            ("disabled", palette.disabled_fg),
            ("selected", palette.accent_text),
        ],
    )

    style.configure("TPanedwindow", background=palette.bg)
    style.configure("Sash", sashthickness=5, gripcount=6, background=palette.border)

    return style


__all__ = [
    "DARK_PALETTE",
    "LIGHT_PALETTE",
    "ThemePalette",
    "apply_ttk_theme",
    "detect_system_theme",
    "enable_windows_dpi_awareness",
    "get_mono_font",
    "get_ui_font",
    "resolve_palette",
]
