"""Lightweight stdlib-only UI symbols and programmatic Tk window icon."""

from __future__ import annotations

import tkinter as tk

NAV_ICONS: dict[str, str] = {
    "organize": "\u25a3",  # ▣
    "analytics": "\u25d4",  # ◔
    "duplicates": "\u29c9",  # ⧉
    "history": "\u21ba",  # ↺
    "profiles": "\u25a7",  # ▧
    "rules": "\u2261",  # ≡
    "settings": "\u2699",  # ⚙
}

CATEGORY_ICONS: dict[str, str] = {
    "Images": "\u25a3",
    "Documents": "\u25a4",
    "Videos": "\u25b6",
    "Music": "\u266b",
    "Archives": "\u25a6",
    "Programs": "\u25c6",
    "Others": "\u2022",
}


def create_app_icon(master: tk.Misc, accent: str = "#2563EB") -> tk.PhotoImage | None:
    """Create a simple crisp 32x32 folder icon without external image assets."""
    try:
        img = tk.PhotoImage(master=master, width=32, height=32)
        img.put(accent, to=(3, 9, 29, 27))
        img.put(accent, to=(3, 6, 15, 10))
        img.put("#FFFFFF", to=(7, 14, 25, 16))
        img.put("#FFFFFF", to=(7, 19, 20, 21))
        return img
    except tk.TclError:
        return None


__all__ = ["CATEGORY_ICONS", "NAV_ICONS", "create_app_icon"]
