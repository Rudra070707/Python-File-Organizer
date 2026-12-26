"""Modular Tkinter + ttk presentation layer for Python File Organizer v2.0."""

from .app import FileOrganizerV2App, StartupContext, build_startup_context, start_v2_app
from .theme import (
    DARK_PALETTE,
    LIGHT_PALETTE,
    ThemePalette,
    detect_system_theme,
    resolve_palette,
)
from .viewmodels import StartupRecoveryState

__all__ = [
    "DARK_PALETTE",
    "FileOrganizerV2App",
    "LIGHT_PALETTE",
    "StartupContext",
    "StartupRecoveryState",
    "ThemePalette",
    "build_startup_context",
    "detect_system_theme",
    "resolve_palette",
    "start_v2_app",
]
