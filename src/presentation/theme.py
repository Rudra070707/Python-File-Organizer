"""Centralized v3.0 Fluent-inspired Light, Dark, and System design tokens & ttk theme."""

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
    """Color tokens for a coherent, high-contrast modern desktop theme."""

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
    # v3.0 elevation, secondary accent, and semantic pill tokens
    shadow: str = "#DCE3EE"
    accent_soft: str = "#EFF6FF"
    indigo: str = "#4F46E5"
    indigo_soft: str = "#EEF2FF"
    border_strong: str = "#CBD5E1"
    tooltip_bg: str = "#0F172A"
    tooltip_fg: str = "#F8FAFC"


LIGHT_PALETTE = ThemePalette(
    name="light",
    bg="#F4F6FB",
    surface="#FFFFFF",
    surface_alt="#EEF2F7",
    sidebar_bg="#EBF0F7",
    sidebar_active="#DBEAFE",
    sidebar_hover="#E1E8F2",
    border="#E2E8F0",
    text="#0F172A",
    text_secondary="#334155",
    text_muted="#526073",
    accent="#1D4ED8",
    accent_hover="#1E40AF",
    accent_text="#FFFFFF",
    success="#15803D",
    success_bg="#DCFCE7",
    warning="#B45309",
    warning_bg="#FEF3C7",
    error="#B91C1C",
    error_bg="#FEE2E2",
    info_bg="#EFF6FF",
    input_bg="#FFFFFF",
    disabled_bg="#E8EDF4",
    disabled_fg="#64748B",
    tree_select_bg="#1D4ED8",
    tree_select_fg="#FFFFFF",
    tree_stripe_bg="#F8FAFC",
    shadow="#DCE4F0",
    accent_soft="#EFF6FF",
    indigo="#4F46E5",
    indigo_soft="#EEF2FF",
    border_strong="#CBD5E1",
    tooltip_bg="#0F172A",
    tooltip_fg="#F8FAFC",
)

DARK_PALETTE = ThemePalette(
    name="dark",
    bg="#0B1120",
    surface="#131C31",
    surface_alt="#1B2740",
    sidebar_bg="#0F172A",
    sidebar_active="#1A3256",
    sidebar_hover="#17233A",
    border="#24324D",
    text="#F1F5F9",
    text_secondary="#CBD5E1",
    text_muted="#94A3B8",
    accent="#60A5FA",
    accent_hover="#93C5FD",
    accent_text="#0B1120",
    success="#22C55E",
    success_bg="#0B2C1B",
    warning="#F59E0B",
    warning_bg="#2E2209",
    error="#F87171",
    error_bg="#321319",
    info_bg="#142642",
    input_bg="#0E1729",
    disabled_bg="#1D2940",
    disabled_fg="#94A3B8",
    tree_select_bg="#2563EB",
    tree_select_fg="#FFFFFF",
    tree_stripe_bg="#172238",
    shadow="#070B14",
    accent_soft="#16294A",
    indigo="#818CF8",
    indigo_soft="#1E2146",
    border_strong="#334569",
    tooltip_bg="#E2E8F0",
    tooltip_fg="#0F172A",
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
    """Configure coherent v3.0 ttk widget styles using the ``clam`` theme engine."""
    style = ttk.Style(root)
    if "clam" in style.theme_names() and style.theme_use() != "clam":
        style.theme_use("clam")

    ui_font = get_ui_font()
    root.configure(bg=palette.bg)  # type: ignore[call-arg]

    style.configure(".", background=palette.bg, foreground=palette.text, font=(ui_font, 10))
    style.configure("TFrame", background=palette.bg)
    style.configure("Surface.TFrame", background=palette.surface)
    style.configure("SurfaceAlt.TFrame", background=palette.surface_alt)
    style.configure("Sidebar.TFrame", background=palette.sidebar_bg)

    style.configure("TLabel", background=palette.bg, foreground=palette.text, font=(ui_font, 10))
    style.configure(
        "Display.TLabel",
        background=palette.surface,
        foreground=palette.text,
        font=(ui_font, 20, "bold"),
    )
    style.configure(
        "Title.TLabel",
        background=palette.bg,
        foreground=palette.text,
        font=(ui_font, 18, "bold"),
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
        font=(ui_font, 18, "bold"),
    )
    style.configure(
        "StatLabel.TLabel",
        background=palette.surface,
        foreground=palette.text_muted,
        font=(ui_font, 9),
        padding=(0, 1, 0, 2),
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
        font=(ui_font, 8),
    )
    style.configure(
        "SidebarSection.TLabel",
        background=palette.sidebar_bg,
        foreground=palette.text_muted,
        font=(ui_font, 8, "bold"),
    )
    style.configure(
        "Pill.TLabel",
        background=palette.accent_soft,
        foreground=palette.accent,
        font=(ui_font, 8, "bold"),
        padding=(7, 2),
    )

    style.configure(
        "TButton",
        background=palette.surface_alt,
        foreground=palette.text,
        bordercolor=palette.border_strong,
        lightcolor=palette.surface_alt,
        darkcolor=palette.surface_alt,
        padding=(13, 6),
        font=(ui_font, 9),
        relief="flat",
    )
    style.map(
        "TButton",
        background=[
            ("disabled", palette.disabled_bg),
            ("pressed", palette.sidebar_active),
            ("active", palette.sidebar_hover),
        ],
        foreground=[("disabled", palette.disabled_fg)],
        bordercolor=[
            ("disabled", palette.border),
            ("focus", palette.accent),
            ("active", palette.border_strong),
        ],
    )

    style.configure(
        "Accent.TButton",
        background=palette.accent,
        foreground=palette.accent_text,
        bordercolor=palette.accent,
        lightcolor=palette.accent,
        darkcolor=palette.accent,
        padding=(15, 7),
        font=(ui_font, 9, "bold"),
        relief="flat",
    )
    style.map(
        "Accent.TButton",
        background=[
            ("disabled", palette.disabled_bg),
            ("pressed", palette.accent_hover),
            ("active", palette.accent_hover),
        ],
        foreground=[("disabled", palette.disabled_fg)],
        bordercolor=[
            ("disabled", palette.border),
            ("focus", palette.text),
        ],
        lightcolor=[("disabled", palette.disabled_bg)],
        darkcolor=[("disabled", palette.disabled_bg)],
    )

    style.configure(
        "Danger.TButton",
        background=palette.error,
        foreground=palette.accent_text,
        bordercolor=palette.error,
        lightcolor=palette.error,
        darkcolor=palette.error,
        padding=(13, 6),
        font=(ui_font, 9, "bold"),
        relief="flat",
    )
    style.map(
        "Danger.TButton",
        background=[("disabled", palette.disabled_bg)],
        foreground=[("disabled", palette.disabled_fg)],
        bordercolor=[("disabled", palette.border), ("focus", palette.text)],
        lightcolor=[("disabled", palette.disabled_bg)],
        darkcolor=[("disabled", palette.disabled_bg)],
    )

    style.configure(
        "Ghost.TButton",
        background=palette.surface,
        foreground=palette.accent,
        bordercolor=palette.surface,
        lightcolor=palette.surface,
        darkcolor=palette.surface,
        padding=(10, 5),
        font=(ui_font, 9, "bold"),
        relief="flat",
    )
    style.map(
        "Ghost.TButton",
        background=[
            ("disabled", palette.surface),
            ("active", palette.accent_soft),
        ],
        foreground=[("disabled", palette.disabled_fg)],
        bordercolor=[("focus", palette.accent)],
    )

    style.configure(
        "TEntry",
        fieldbackground=palette.input_bg,
        foreground=palette.text,
        bordercolor=palette.border_strong,
        lightcolor=palette.border_strong,
        darkcolor=palette.border_strong,
        insertcolor=palette.text,
        padding=(8, 6),
    )
    style.map(
        "TEntry",
        fieldbackground=[("disabled", palette.disabled_bg)],
        foreground=[("disabled", palette.disabled_fg)],
        bordercolor=[("focus", palette.accent)],
    )

    style.configure(
        "TCombobox",
        fieldbackground=palette.input_bg,
        background=palette.surface_alt,
        foreground=palette.text,
        arrowcolor=palette.text_secondary,
        bordercolor=palette.border_strong,
        padding=(6, 5),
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
        bordercolor=[("focus", palette.accent)],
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
        rowheight=30,
        font=(ui_font, 9),
    )
    style.configure(
        "Treeview.Heading",
        background=palette.surface_alt,
        foreground=palette.text_secondary,
        bordercolor=palette.border,
        font=(ui_font, 9, "bold"),
        padding=(10, 7),
        relief="flat",
    )
    style.map(
        "Treeview.Heading",
        background=[("active", palette.sidebar_hover)],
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
        bordercolor=palette.surface_alt,
        lightcolor=palette.accent,
        darkcolor=palette.accent,
        thickness=8,
    )

    style.configure(
        "TScrollbar",
        background=palette.border_strong,
        troughcolor=palette.surface,
        bordercolor=palette.surface,
        arrowcolor=palette.text_muted,
        width=10,
    )
    style.map(
        "TScrollbar",
        background=[("active", palette.text_muted)],
    )
    style.configure("TSeparator", background=palette.border)

    style.configure(
        "Compact.TButton",
        background=palette.surface_alt,
        foreground=palette.text,
        bordercolor=palette.border_strong,
        lightcolor=palette.surface_alt,
        darkcolor=palette.surface_alt,
        padding=(10, 6),
        font=(ui_font, 9),
        relief="flat",
    )
    style.map(
        "Compact.TButton",
        background=[
            ("disabled", palette.disabled_bg),
            ("active", palette.sidebar_hover),
        ],
        foreground=[("disabled", palette.disabled_fg)],
        bordercolor=[
            ("disabled", palette.border),
            ("focus", palette.accent),
        ],
    )

    style.configure(
        "CompactAccent.TButton",
        background=palette.accent,
        foreground=palette.accent_text,
        bordercolor=palette.accent,
        lightcolor=palette.accent,
        darkcolor=palette.accent,
        padding=(12, 6),
        font=(ui_font, 9, "bold"),
        relief="flat",
    )
    style.map(
        "CompactAccent.TButton",
        background=[
            ("disabled", palette.disabled_bg),
            ("active", palette.accent_hover),
        ],
        foreground=[("disabled", palette.disabled_fg)],
        bordercolor=[("disabled", palette.border), ("focus", palette.text)],
        lightcolor=[("disabled", palette.disabled_bg)],
        darkcolor=[("disabled", palette.disabled_bg)],
    )

    style.configure(
        "CompactDanger.TButton",
        background=palette.error,
        foreground=palette.accent_text,
        bordercolor=palette.error,
        lightcolor=palette.error,
        darkcolor=palette.error,
        padding=(10, 5),
        font=(ui_font, 9, "bold"),
        relief="flat",
    )
    style.map(
        "CompactDanger.TButton",
        background=[("disabled", palette.disabled_bg)],
        foreground=[("disabled", palette.disabled_fg)],
        bordercolor=[("disabled", palette.border), ("focus", palette.text)],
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
        padding=(14, 6),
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
        bordercolor=[("focus", palette.accent)],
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
