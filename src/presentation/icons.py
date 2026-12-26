"""Crisp pure-stdlib geometric vector icons & programmatic Tk window emblem."""

from __future__ import annotations

import tkinter as tk

# Legacy string fallback map kept for compatibility with callers/tests.
NAV_ICONS: dict[str, str] = {
    "dashboard": "home",
    "organize": "organize",
    "analytics": "analytics",
    "duplicates": "duplicates",
    "history": "history",
    "profiles": "profiles",
    "rules": "rules",
    "help": "help",
    "settings": "settings",
}

CATEGORY_ICONS: dict[str, str] = {
    "Images": "image",
    "Documents": "doc",
    "Videos": "video",
    "Music": "music",
    "Archives": "archive",
    "Programs": "code",
    "Others": "folder",
}


def draw_vector_icon(
    canvas: tk.Canvas,
    name: str,
    color: str,
    *,
    size: int = 18,
    stroke: float = 1.6,
    bg: str | None = None,
) -> None:
    """Draw a clean geometric icon centered in ``canvas`` at ``size`` × ``size`` px."""
    canvas.delete("all")
    if bg is not None:
        canvas.configure(bg=bg)

    s = size / 24.0  # Design on a clean 24×24 coordinate grid.
    p = lambda v: v * s  # noqa: E731

    if name in ("dashboard", "home"):
        canvas.create_line(
            p(3),
            p(11),
            p(12),
            p(4),
            p(21),
            p(11),
            fill=color,
            width=stroke,
            capstyle="round",
            joinstyle="round",
        )
        canvas.create_line(
            p(5.5),
            p(10),
            p(5.5),
            p(20),
            p(18.5),
            p(20),
            p(18.5),
            p(10),
            fill=color,
            width=stroke,
            capstyle="round",
            joinstyle="round",
        )
        canvas.create_rectangle(
            p(9.5),
            p(14),
            p(14.5),
            p(20),
            outline=color,
            width=stroke,
        )
    elif name in ("organize", "folder"):
        canvas.create_polygon(
            p(3),
            p(7),
            p(9.5),
            p(7),
            p(11.5),
            p(9.5),
            p(21),
            p(9.5),
            p(21),
            p(19),
            p(3),
            p(19),
            outline=color,
            fill="",
            width=stroke,
            joinstyle="round",
        )
        if name == "organize":
            canvas.create_line(
                p(8), p(14), p(16), p(14), fill=color, width=stroke, capstyle="round"
            )
            canvas.create_line(
                p(13.2),
                p(11.5),
                p(16),
                p(14),
                p(13.2),
                p(16.5),
                fill=color,
                width=stroke,
                capstyle="round",
                joinstyle="round",
            )
    elif name == "analytics":
        canvas.create_line(p(4), p(19), p(20), p(19), fill=color, width=stroke, capstyle="round")
        canvas.create_rectangle(p(5.5), p(12), p(8.5), p(19), outline=color, width=stroke)
        canvas.create_rectangle(p(10.5), p(7), p(13.5), p(19), outline=color, width=stroke)
        canvas.create_rectangle(p(15.5), p(10), p(18.5), p(19), outline=color, width=stroke)
    elif name == "duplicates":
        canvas.create_rectangle(p(4), p(8), p(14), p(20), outline=color, width=stroke)
        canvas.create_line(
            p(9),
            p(8),
            p(9),
            p(4.5),
            p(19),
            p(4.5),
            p(19),
            p(16),
            p(14),
            p(16),
            fill=color,
            width=stroke,
            joinstyle="round",
        )
    elif name in ("history", "undo"):
        canvas.create_arc(
            p(4),
            p(4),
            p(20),
            p(20),
            start=135,
            extent=-275,
            style="arc",
            outline=color,
            width=stroke,
        )
        canvas.create_line(
            p(4.5),
            p(5.5),
            p(4.5),
            p(10.5),
            p(9.5),
            p(10.5),
            fill=color,
            width=stroke,
            capstyle="round",
            joinstyle="round",
        )
        if name == "history":
            canvas.create_line(
                p(12),
                p(8.5),
                p(12),
                p(12.5),
                p(15),
                p(14.5),
                fill=color,
                width=stroke,
                capstyle="round",
                joinstyle="round",
            )
    elif name == "profiles":
        canvas.create_line(
            p(12),
            p(4.5),
            p(20.5),
            p(9),
            p(12),
            p(13.5),
            p(3.5),
            p(9),
            p(12),
            p(4.5),
            fill=color,
            width=stroke,
            joinstyle="round",
        )
        canvas.create_line(
            p(3.5),
            p(13.2),
            p(12),
            p(17.7),
            p(20.5),
            p(13.2),
            fill=color,
            width=stroke,
            capstyle="round",
            joinstyle="round",
        )
        canvas.create_line(
            p(3.5),
            p(17),
            p(12),
            p(21.2),
            p(20.5),
            p(17),
            fill=color,
            width=stroke,
            capstyle="round",
            joinstyle="round",
        )
    elif name == "rules":
        for yy, cx in ((7, 9), (12, 15.5), (17, 10.5)):
            canvas.create_line(
                p(4), p(yy), p(20), p(yy), fill=color, width=stroke, capstyle="round"
            )
            canvas.create_oval(
                p(cx - 2.1),
                p(yy - 2.1),
                p(cx + 2.1),
                p(yy + 2.1),
                outline=color,
                fill=bg or "",
                width=stroke,
            )
    elif name in ("help", "book"):
        canvas.create_oval(p(3.5), p(3.5), p(20.5), p(20.5), outline=color, width=stroke)
        canvas.create_arc(
            p(9),
            p(7),
            p(15),
            p(13),
            start=170,
            extent=-235,
            style="arc",
            outline=color,
            width=stroke,
        )
        canvas.create_line(
            p(12), p(12.8), p(12), p(14.2), fill=color, width=stroke, capstyle="round"
        )
        canvas.create_oval(p(11.1), p(16.2), p(12.9), p(18), fill=color, outline="")
    elif name == "settings":
        canvas.create_oval(p(8.5), p(8.5), p(15.5), p(15.5), outline=color, width=stroke)
        canvas.create_oval(
            p(4.8), p(4.8), p(19.2), p(19.2), outline=color, width=stroke, dash=(3, 2)
        )
    elif name == "shield":
        canvas.create_polygon(
            p(12),
            p(3.5),
            p(19.5),
            p(6.5),
            p(19),
            p(13),
            p(12),
            p(20.5),
            p(5),
            p(13),
            p(4.5),
            p(6.5),
            outline=color,
            fill="",
            width=stroke,
            joinstyle="round",
        )
        canvas.create_line(
            p(8.8),
            p(12.2),
            p(11.2),
            p(14.6),
            p(15.5),
            p(9.5),
            fill=color,
            width=stroke,
            capstyle="round",
            joinstyle="round",
        )
    elif name == "search":
        canvas.create_oval(p(4.5), p(4.5), p(15.5), p(15.5), outline=color, width=stroke)
        canvas.create_line(
            p(14), p(14), p(19.5), p(19.5), fill=color, width=stroke, capstyle="round"
        )
    elif name == "check":
        canvas.create_line(
            p(5),
            p(12.5),
            p(10),
            p(17.5),
            p(19),
            p(6.5),
            fill=color,
            width=stroke * 1.2,
            capstyle="round",
            joinstyle="round",
        )
    elif name == "arrow_right":
        canvas.create_line(p(5), p(12), p(19), p(12), fill=color, width=stroke, capstyle="round")
        canvas.create_line(
            p(13),
            p(6.5),
            p(19),
            p(12),
            p(13),
            p(17.5),
            fill=color,
            width=stroke,
            capstyle="round",
            joinstyle="round",
        )
    elif name == "back":
        canvas.create_line(
            p(15),
            p(6),
            p(8),
            p(12),
            p(15),
            p(18),
            fill=color,
            width=stroke,
            capstyle="round",
            joinstyle="round",
        )
    elif name == "forward":
        canvas.create_line(
            p(9),
            p(6),
            p(16),
            p(12),
            p(9),
            p(18),
            fill=color,
            width=stroke,
            capstyle="round",
            joinstyle="round",
        )
    elif name == "sun":
        canvas.create_oval(p(8), p(8), p(16), p(16), outline=color, width=stroke)
        for x1, y1, x2, y2 in (
            (12, 3, 12, 5.5),
            (12, 18.5, 12, 21),
            (3, 12, 5.5, 12),
            (18.5, 12, 21, 12),
            (5.6, 5.6, 7.4, 7.4),
            (16.6, 16.6, 18.4, 18.4),
            (18.4, 5.6, 16.6, 7.4),
            (7.4, 16.6, 5.6, 18.4),
        ):
            canvas.create_line(
                p(x1), p(y1), p(x2), p(y2), fill=color, width=stroke, capstyle="round"
            )
    elif name == "moon":
        canvas.create_arc(
            p(4.5),
            p(4.5),
            p(19.5),
            p(19.5),
            start=55,
            extent=250,
            style="arc",
            outline=color,
            width=stroke,
        )
        canvas.create_arc(
            p(9.5),
            p(3.5),
            p(21),
            p(15),
            start=-140,
            extent=-155,
            style="arc",
            outline=color,
            width=stroke,
        )
    elif name in ("sparkle", "tour"):
        canvas.create_polygon(
            p(12),
            p(3),
            p(14.5),
            p(9.5),
            p(21),
            p(12),
            p(14.5),
            p(14.5),
            p(12),
            p(21),
            p(9.5),
            p(14.5),
            p(3),
            p(12),
            p(9.5),
            p(9.5),
            outline=color,
            fill="",
            width=stroke,
            joinstyle="round",
        )
    elif name == "info":
        canvas.create_oval(p(3.5), p(3.5), p(20.5), p(20.5), outline=color, width=stroke)
        canvas.create_oval(p(11.1), p(7), p(12.9), p(8.8), fill=color, outline="")
        canvas.create_line(p(12), p(11), p(12), p(17), fill=color, width=stroke, capstyle="round")
    elif name == "warning":
        canvas.create_polygon(
            p(12),
            p(3.5),
            p(21),
            p(19.5),
            p(3),
            p(19.5),
            outline=color,
            fill="",
            width=stroke,
            joinstyle="round",
        )
        canvas.create_line(p(12), p(9.5), p(12), p(14), fill=color, width=stroke, capstyle="round")
        canvas.create_oval(p(11.1), p(16), p(12.9), p(17.8), fill=color, outline="")
    elif name == "lock":
        canvas.create_rectangle(p(5.5), p(11), p(18.5), p(20), outline=color, width=stroke)
        canvas.create_arc(
            p(8), p(5), p(16), p(14), start=0, extent=180, style="arc", outline=color, width=stroke
        )
    elif name == "refresh":
        canvas.create_arc(
            p(4.5),
            p(4.5),
            p(19.5),
            p(19.5),
            start=25,
            extent=295,
            style="arc",
            outline=color,
            width=stroke,
        )
        canvas.create_line(
            p(15.5),
            p(4.5),
            p(19.5),
            p(5),
            p(19),
            p(9),
            fill=color,
            width=stroke,
            capstyle="round",
            joinstyle="round",
        )
    elif name == "play":
        canvas.create_polygon(
            p(7),
            p(5),
            p(19),
            p(12),
            p(7),
            p(19),
            outline=color,
            fill="",
            width=stroke,
            joinstyle="round",
        )
    elif name == "about":
        canvas.create_oval(p(3.5), p(3.5), p(20.5), p(20.5), outline=color, width=stroke)
        canvas.create_line(
            p(12), p(10.5), p(12), p(16.5), fill=color, width=stroke, capstyle="round"
        )
        canvas.create_oval(p(11), p(6.8), p(13), p(8.8), fill=color, outline="")
    else:
        canvas.create_oval(p(7), p(7), p(17), p(17), outline=color, width=stroke)


def create_app_icon(master: tk.Misc, accent: str = "#2563EB") -> tk.PhotoImage | None:
    """Create a crisp 32x32 layered rounded folder emblem without external assets."""
    try:
        img = tk.PhotoImage(master=master, width=32, height=32)
        # Back tab & rounded folder body
        img.put("#1D4ED8", to=(4, 5, 14, 10))
        img.put("#1D4ED8", to=(3, 7, 29, 13))
        img.put(accent, to=(3, 10, 29, 26))
        img.put(accent, to=(5, 26, 27, 27))
        # Subtle layered sheet highlight
        img.put("#DBEAFE", to=(7, 8, 25, 10))
        # Crisp white organization bars
        img.put("#FFFFFF", to=(7, 15, 25, 17))
        img.put("#FFFFFF", to=(7, 20, 20, 22))
        img.put("#93C5FD", to=(22, 20, 25, 22))
        return img
    except tk.TclError:
        return None


__all__ = ["CATEGORY_ICONS", "NAV_ICONS", "create_app_icon", "draw_vector_icon"]
