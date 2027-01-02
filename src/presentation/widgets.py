"""Premium v3.0 rounded-surface, vector-icon, and progressive-disclosure widgets."""

from __future__ import annotations

import contextlib
import tkinter as tk
from collections.abc import Callable
from tkinter import ttk

from .icons import draw_vector_icon
from .motion import AnimationManager, Tooltip, lerp_hex
from .theme import ThemePalette, get_ui_font


def _rounded_rect_points(x1: float, y1: float, x2: float, y2: float, r: float) -> list[float]:
    """Polygon vertex list for a smooth rounded rectangle on ``tk.Canvas``."""
    radius = max(0.0, min(r, (x2 - x1) / 2.0, (y2 - y1) / 2.0))
    return [
        x1 + radius,
        y1,
        x2 - radius,
        y1,
        x2,
        y1,
        x2,
        y1 + radius,
        x2,
        y2 - radius,
        x2,
        y2,
        x2 - radius,
        y2,
        x1 + radius,
        y2,
        x1,
        y2,
        x1,
        y2 - radius,
        x1,
        y1 + radius,
        x1,
        y1,
    ]


class CardFrame(tk.Frame):
    """Subtle rounded elevated surface card supporting live theme switching."""

    def __init__(
        self,
        master: tk.Misc,
        palette: ThemePalette,
        *,
        padding: int = 14,
        radius: int = 10,
        parent_bg: str | None = None,
        accent_border: bool = False,
        interactive: bool = False,
        on_click: Callable[[], None] | None = None,
    ) -> None:
        self._palette = palette
        self._padding = padding
        self._radius = radius
        self._parent_bg = parent_bg
        self._accent_border = accent_border
        self._interactive = interactive or on_click is not None
        self._hovered = False
        self._focused = False
        self._on_click = on_click
        outer_bg = parent_bg or palette.bg

        super().__init__(
            master,
            bg=outer_bg,
            bd=0,
            highlightthickness=2 if self._interactive else 0,
            highlightbackground=outer_bg,
            highlightcolor=palette.accent,
            takefocus=self._interactive,
        )
        self._canvas = tk.Canvas(self, bg=outer_bg, bd=0, highlightthickness=0, takefocus=0)
        self._canvas.pack(fill="both", expand=True)
        # Keep padding inside rounded edge so body never overlaps border arcs.
        self.body = tk.Frame(self, bg=palette.surface, bd=0, highlightthickness=0)
        self._canvas_win = self._canvas.create_window(
            padding, padding, window=self.body, anchor="nw"
        )
        self.body.bind("<Configure>", self._sync_requested_size)
        self._canvas.bind("<Configure>", self._redraw)
        if self._interactive:
            self.configure(cursor="hand2")
            self._canvas.configure(cursor="hand2")
            self.body.configure(cursor="hand2")
            for w in (self, self._canvas, self.body):
                w.bind("<Enter>", self._on_enter, add="+")
                w.bind("<Leave>", self._on_leave, add="+")
                if on_click is not None:
                    w.bind("<Button-1>", lambda _e: on_click(), add="+")
            if on_click is not None:
                self.bind("<Return>", lambda _e: on_click(), add="+")
                self.bind("<space>", lambda _e: on_click(), add="+")
            self.bind("<FocusIn>", self._on_focus_in, add="+")
            self.bind("<FocusOut>", self._on_focus_out, add="+")
        self._redraw()

    def _effective_parent_bg(self) -> str:
        return self._parent_bg or self._palette.bg

    def _sync_requested_size(self, _event: tk.Event | None = None) -> None:
        with contextlib.suppress(tk.TclError):
            req_w = self.body.winfo_reqwidth() + self._padding * 2 + 2
            req_h = self.body.winfo_reqheight() + self._padding * 2 + 6
            self._canvas.configure(width=max(40, req_w), height=max(28, req_h))

    def _on_enter(self, _event: tk.Event | None = None) -> None:
        self._hovered = True
        self._redraw()

    def _on_leave(self, _event: tk.Event | None = None) -> None:
        self._hovered = False
        self._redraw()

    def _on_focus_in(self, _event: tk.Event | None = None) -> None:
        self._focused = True
        self._redraw()

    def _on_focus_out(self, _event: tk.Event | None = None) -> None:
        self._focused = False
        self._redraw()

    def _redraw(self, event: tk.Event | None = None) -> None:
        with contextlib.suppress(tk.TclError):
            w = event.width if event is not None else max(self._canvas.winfo_width(), 60)
            h = event.height if event is not None else max(self._canvas.winfo_height(), 40)
            outer_bg = self._effective_parent_bg()
            if self._interactive:
                self.configure(
                    bg=outer_bg,
                    highlightbackground=outer_bg,
                    highlightcolor=self._palette.accent,
                )
            else:
                self.configure(bg=outer_bg)
            self._canvas.configure(bg=outer_bg)
            self._canvas.delete("card_bg")
            # Subtle 1px drop shadow for depth
            shadow_pts = _rounded_rect_points(1, 2, w - 1, h - 1, self._radius)
            self._canvas.create_polygon(
                shadow_pts,
                smooth=True,
                splinesteps=16,
                fill=self._palette.shadow,
                outline="",
                tags="card_bg",
            )
            outline = (
                self._palette.accent
                if (self._accent_border or (self._interactive and (self._hovered or self._focused)))
                else self._palette.border
            )
            card_pts = _rounded_rect_points(0, 0, w - 2, h - 3, self._radius)
            self._canvas.create_polygon(
                card_pts,
                smooth=True,
                splinesteps=16,
                fill=self._palette.surface,
                outline=outline,
                width=1.5 if (self._hovered and self._interactive) else 1,
                tags="card_bg",
            )
            self._canvas.tag_lower("card_bg")
            inner_w = max(1, w - 2 - self._padding * 2)
            inner_h = max(1, h - 3 - self._padding * 2)
            self._canvas.coords(self._canvas_win, self._padding, self._padding)
            self._canvas.itemconfigure(self._canvas_win, width=inner_w, height=inner_h)

    def apply_palette(self, palette: ThemePalette) -> None:
        self._palette = palette
        with contextlib.suppress(tk.TclError):
            self.body.configure(bg=palette.surface)
        self._redraw()


class StatCard(CardFrame):
    """Elevated KPI summary tile with optional tinted vector icon and sub-caption."""

    def __init__(
        self,
        master: tk.Misc,
        palette: ThemePalette,
        label: str,
        value: str = "0",
        *,
        icon_name: str | None = None,
        icon_tone: str = "accent",
        hint: str = "",
        on_click: Callable[[], None] | None = None,
    ) -> None:
        self._icon_name = icon_name
        self._icon_tone = icon_tone
        self._value_var = tk.StringVar(value=value)
        self._label_var = tk.StringVar(value=label)
        self._hint_var = tk.StringVar(value=hint)
        super().__init__(
            master, palette, padding=12, interactive=on_click is not None, on_click=on_click
        )

        top = tk.Frame(self.body, bg=palette.surface)
        top.pack(fill="x")
        self._top_row = top

        text_col = tk.Frame(top, bg=palette.surface)
        text_col.pack(side="left", fill="x", expand=True)
        self._text_col = text_col

        self.value_label = ttk.Label(
            text_col,
            textvariable=self._value_var,
            style="StatValue.TLabel",
            anchor="w",
        )
        self.value_label.pack(fill="x")
        self.caption_label = ttk.Label(
            text_col,
            textvariable=self._label_var,
            style="StatLabel.TLabel",
            anchor="w",
        )
        self.caption_label.pack(fill="x", pady=(2, 0))

        self._icon_badge: tk.Canvas | None = None
        self._inner_icon: tk.Canvas | None = None
        if icon_name:
            self._icon_badge = tk.Canvas(
                top, width=36, height=36, bg=palette.surface, bd=0, highlightthickness=0
            )
            self._icon_badge.pack(side="right", padx=(8, 0), anchor="n")
            bg_tint, _fg = self._tone_colors(palette)
            self._inner_icon = tk.Canvas(
                self._icon_badge, width=18, height=18, bg=bg_tint, bd=0, highlightthickness=0
            )
            self._draw_icon_badge(palette)

        self._hint_label: tk.Label | None = None
        if hint:
            self._hint_label = tk.Label(
                self.body,
                textvariable=self._hint_var,
                bg=palette.surface,
                fg=palette.text_muted,
                font=(get_ui_font(), 8),
                anchor="w",
            )
            self._hint_label.pack(fill="x", pady=(5, 0))

        if on_click is not None:
            for w in (top, text_col, self.value_label, self.caption_label):
                w.configure(cursor="hand2")
                w.bind("<Button-1>", lambda _e: on_click(), add="+")
            if self._icon_badge is not None:
                self._icon_badge.configure(cursor="hand2")
                self._icon_badge.bind("<Button-1>", lambda _e: on_click(), add="+")
            if self._inner_icon is not None:
                self._inner_icon.configure(cursor="hand2")
                self._inner_icon.bind("<Button-1>", lambda _e: on_click(), add="+")

    def _tone_colors(self, palette: ThemePalette) -> tuple[str, str]:
        if self._icon_tone == "success":
            return palette.success_bg, palette.success
        if self._icon_tone == "warning":
            return palette.warning_bg, palette.warning
        if self._icon_tone == "indigo":
            return palette.indigo_soft, palette.indigo
        if self._icon_tone == "error":
            return palette.error_bg, palette.error
        return palette.accent_soft, palette.accent

    def _draw_icon_badge(self, palette: ThemePalette) -> None:
        if self._icon_badge is None or self._inner_icon is None or not self._icon_name:
            return
        bg_tint, fg = self._tone_colors(palette)
        self._icon_badge.configure(bg=palette.surface)
        self._icon_badge.delete("all")
        pts = _rounded_rect_points(1, 1, 35, 35, 9)
        self._icon_badge.create_polygon(pts, smooth=True, splinesteps=12, fill=bg_tint, outline="")
        draw_vector_icon(self._inner_icon, self._icon_name, fg, size=18, stroke=1.6, bg=bg_tint)
        self._icon_badge.create_window(18, 18, window=self._inner_icon, anchor="center")

    def set_value(self, value: str, *, hint: str | None = None) -> None:
        self._value_var.set(value)
        if hint is not None:
            self._hint_var.set(hint)

    def apply_palette(self, palette: ThemePalette) -> None:
        super().apply_palette(palette)
        self._top_row.configure(bg=palette.surface)
        self._text_col.configure(bg=palette.surface)
        if self._hint_label is not None:
            self._hint_label.configure(bg=palette.surface, fg=palette.text_muted)
        self._draw_icon_badge(palette)


class StatusBanner(tk.Frame):
    """Sleek accent-striped info / warning / error / success banner."""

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
        self._stripe = tk.Frame(self, bg=palette.accent, width=4)
        self._stripe.pack(side="left", fill="y")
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
        self._label.pack(side="left", fill="x", expand=True)
        self.action_button = ttk.Button(
            self,
            text="",
            style="Compact.TButton",
            command=lambda: None,
        )
        self._action_visible = False
        self._last_width = 760
        self.bind("<Configure>", self._update_wrap)
        self.apply_palette(palette)

    def _update_wrap(self, event: tk.Event | None = None) -> None:
        if event is not None:
            self._last_width = event.width
        reserve = 160 if self._action_visible else 36
        new_wrap = max(200, self._last_width - reserve)
        self._label.configure(wraplength=new_wrap)

    def _colors_for_kind(self, palette: ThemePalette, kind: str) -> tuple[str, str]:
        if kind == "error":
            return (palette.error_bg, palette.error)
        if kind == "warning":
            return (palette.warning_bg, palette.warning)
        if kind == "success":
            return (palette.success_bg, palette.success)
        return (palette.info_bg, palette.accent)

    def set_action(self, text: str, command: Callable[[], None]) -> None:
        """Display a keyboard-accessible inline action button inside the banner."""
        self.action_button.configure(text=text, command=command)
        if not self._action_visible:
            self.action_button.pack(side="right", padx=(6, 10), pady=6)
            self._action_visible = True
            self._update_wrap()

    def clear_action(self) -> None:
        """Hide any inline banner action button."""
        if self._action_visible:
            self.action_button.pack_forget()
            self._action_visible = False
            self._update_wrap()

    def set_message(
        self,
        message: str,
        *,
        kind: str = "info",
        action_text: str | None = None,
        on_action: Callable[[], None] | None = None,
        preserve_action: bool = False,
    ) -> None:
        self._kind = kind
        self._text_var.set(message)
        if action_text and on_action is not None:
            self.set_action(action_text, on_action)
        elif not preserve_action:
            self.clear_action()
        self.apply_palette(self._palette)

    def apply_palette(self, palette: ThemePalette) -> None:
        self._palette = palette
        bg, accent = self._colors_for_kind(palette, self._kind)
        self.configure(bg=bg, highlightbackground=palette.border)
        self._stripe.configure(bg=accent)
        self._label.configure(bg=bg, fg=palette.text)


class NavButton(tk.Frame):
    """Fluent-style sidebar navigation item with active pill bar & vector icon."""

    def __init__(
        self,
        master: tk.Misc,
        palette: ThemePalette,
        *,
        text: str,
        icon: str,
        command: Callable[[], None],
        shortcut: str = "",
        animation: AnimationManager | None = None,
    ) -> None:
        self._palette = palette
        self._text = text
        self._icon_name = icon
        self._command = command
        self._shortcut = shortcut
        self._animation = animation
        self._active = False
        self._hovered = False
        self._current_bg = palette.sidebar_bg

        super().__init__(
            master,
            bg=palette.sidebar_bg,
            highlightthickness=2,
            highlightbackground=palette.sidebar_bg,
            highlightcolor=palette.accent,
            takefocus=True,
            cursor="hand2",
        )
        self._pill = tk.Frame(self, width=3, bg=palette.sidebar_bg)
        self._pill.pack(side="left", fill="y", padx=(0, 8), pady=6)

        self._icon_canvas = tk.Canvas(
            self, width=18, height=18, bg=palette.sidebar_bg, bd=0, highlightthickness=0
        )
        self._icon_canvas.pack(side="left", pady=8)

        self._label = tk.Label(
            self,
            text=text,
            bg=palette.sidebar_bg,
            fg=palette.text_secondary,
            font=(get_ui_font(), 9),
            anchor="w",
            padx=10,
            pady=8,
        )
        self._label.pack(side="left", fill="x", expand=True)

        self._shortcut_lbl: tk.Label | None = None
        if shortcut:
            self._shortcut_lbl = tk.Label(
                self,
                text=shortcut,
                bg=palette.sidebar_bg,
                fg=palette.text_muted,
                font=(get_ui_font(), 7),
                padx=8,
            )
            self._shortcut_lbl.pack(side="right")

        for widget in self._parts():
            widget.bind("<Enter>", self._on_enter, add="+")
            widget.bind("<Leave>", self._on_leave, add="+")
            widget.bind("<Button-1>", lambda _e: self.invoke(), add="+")
        self.bind("<Return>", lambda _e: self.invoke())
        self.bind("<space>", lambda _e: self.invoke())
        self.apply_palette(palette)

    def _parts(self) -> tuple[tk.Widget, ...]:
        parts: list[tk.Widget] = [self, self._pill, self._icon_canvas, self._label]
        if self._shortcut_lbl is not None:
            parts.append(self._shortcut_lbl)
        return tuple(parts)

    def invoke(self) -> None:
        self._command()

    def set_active(self, active: bool) -> None:
        self._active = active
        self.apply_palette(self._palette)

    def _paint_bg(self, bg: str) -> None:
        self._current_bg = bg
        with contextlib.suppress(tk.TclError):
            self.configure(bg=bg, highlightbackground=bg)
            self._icon_canvas.configure(bg=bg)
            self._label.configure(bg=bg)
            if self._shortcut_lbl is not None:
                self._shortcut_lbl.configure(bg=bg)
            if not self._active:
                self._pill.configure(bg=bg)

    def _on_enter(self, _event: tk.Event | None = None) -> None:
        self._hovered = True
        if self._active:
            return
        if self._animation is not None and not self._animation.reduced_motion:
            start = self._current_bg
            target = self._palette.sidebar_hover
            self._animation.animate_value(
                f"nav-{id(self)}",
                0.0,
                1.0,
                duration_ms=110,
                on_frame=lambda t: self._paint_bg(lerp_hex(start, target, t)),
            )
        else:
            self._paint_bg(self._palette.sidebar_hover)

    def _on_leave(self, _event: tk.Event | None = None) -> None:
        self._hovered = False
        if self._active:
            return
        if self._animation is not None and not self._animation.reduced_motion:
            start = self._current_bg
            target = self._palette.sidebar_bg
            self._animation.animate_value(
                f"nav-{id(self)}",
                0.0,
                1.0,
                duration_ms=110,
                on_frame=lambda t: self._paint_bg(lerp_hex(start, target, t)),
            )
        else:
            self._paint_bg(self._palette.sidebar_bg)

    def apply_palette(self, palette: ThemePalette) -> None:
        self._palette = palette
        if self._active:
            bg = palette.sidebar_active
            fg = palette.accent
            pill_bg = palette.accent
            font_style = (get_ui_font(), 9, "bold")
        else:
            bg = palette.sidebar_hover if self._hovered else palette.sidebar_bg
            fg = palette.text_secondary
            pill_bg = bg
            font_style = (get_ui_font(), 9)
        self._current_bg = bg
        with contextlib.suppress(tk.TclError):
            self.configure(bg=bg, highlightbackground=bg, highlightcolor=palette.accent)
            self._pill.configure(bg=pill_bg)
            self._label.configure(bg=bg, fg=fg, font=font_style)
            if self._shortcut_lbl is not None:
                self._shortcut_lbl.configure(bg=bg, fg=palette.text_muted)
            draw_vector_icon(
                self._icon_canvas,
                self._icon_name,
                fg,
                size=18,
                stroke=1.7 if self._active else 1.5,
                bg=bg,
            )


class ViewHeader(tk.Frame):
    """Consistent v3.0 page header with title, subtitle, optional actions, and `?` Help."""

    def __init__(
        self,
        master: tk.Misc,
        palette: ThemePalette,
        *,
        title: str,
        subtitle: str,
        on_context_help: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(master, bg=palette.bg, bd=0)
        self._palette = palette
        self._on_context_help = on_context_help

        # Reserve right-side action controls BEFORE expanding text so `?` never clips.
        self.actions_frame = tk.Frame(self, bg=palette.bg, bd=0)
        self.actions_frame.pack(side="right", anchor="ne", pady=(4, 0), padx=(10, 0))

        left = tk.Frame(self, bg=palette.bg, bd=0)
        left.pack(side="left", fill="x", expand=True)
        self._left = left

        self.title_label = ttk.Label(left, text=title, style="Title.TLabel")
        self.title_label.pack(anchor="w")
        self.subtitle_label = ttk.Label(
            left, text=subtitle, style="Subtitle.TLabel", wraplength=640, justify="left"
        )
        self.subtitle_label.pack(anchor="w", pady=(2, 0))
        left.bind(
            "<Configure>",
            lambda e: self.subtitle_label.configure(wraplength=max(200, e.width - 8)),
        )

        self.help_button: tk.Button | None = None
        if on_context_help is not None:
            self.help_button = tk.Button(
                self.actions_frame,
                text="?",
                command=on_context_help,
                width=3,
                relief="flat",
                bd=0,
                padx=4,
                pady=3,
                cursor="hand2",
                font=(get_ui_font(), 10, "bold"),
                highlightthickness=1,
            )
            self.help_button.pack(side="right", padx=(8, 0))
            Tooltip(
                self.help_button,
                "About this screen (F1)",
                palette_provider=lambda: self._palette,
            )
        self.apply_palette(palette)

    def apply_palette(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.configure(bg=palette.bg)
        self._left.configure(bg=palette.bg)
        self.actions_frame.configure(bg=palette.bg)
        if self.help_button is not None:
            self.help_button.configure(
                bg=palette.surface,
                fg=palette.accent,
                activebackground=palette.accent_soft,
                activeforeground=palette.accent,
                highlightbackground=palette.border_strong,
                highlightcolor=palette.accent,
            )


class StepBar(tk.Frame):
    """Clean horizontal 5-step workflow indicator for Organize Files."""

    def __init__(
        self,
        master: tk.Misc,
        palette: ThemePalette,
        steps: tuple[str, ...],
        *,
        active_index: int = 0,
    ) -> None:
        super().__init__(master, bg=palette.bg, bd=0)
        self._palette = palette
        self._steps = steps
        self._active_index = active_index
        self._canvas = tk.Canvas(self, height=44, bg=palette.bg, bd=0, highlightthickness=0)
        self._canvas.pack(fill="x", expand=True)
        self._canvas.bind("<Configure>", self._redraw)

    def set_step(self, index: int) -> None:
        self._active_index = max(0, min(len(self._steps) - 1, index))
        self._redraw()

    @property
    def active_index(self) -> int:
        return self._active_index

    def _redraw(self, event: tk.Event | None = None) -> None:
        with contextlib.suppress(tk.TclError):
            w = event.width if event is not None else max(self._canvas.winfo_width(), 520)
            p = self._palette
            self.configure(bg=p.bg)
            self._canvas.configure(bg=p.bg)
            self._canvas.delete("all")
            count = len(self._steps)
            if count == 0:
                return
            pad_x = 46
            span = max(1, w - pad_x * 2)
            step_x = [pad_x + (span * i / max(1, count - 1)) for i in range(count)]
            cy = 14
            r = 11

            # Connector lines
            for i in range(count - 1):
                line_color = p.success if i < self._active_index else p.border_strong
                self._canvas.create_line(
                    step_x[i] + r + 2,
                    cy,
                    step_x[i + 1] - r - 2,
                    cy,
                    fill=line_color,
                    width=2,
                )

            # Nodes + captions
            ui_font = get_ui_font()
            for i, label in enumerate(self._steps):
                cx = step_x[i]
                if i < self._active_index:
                    fill, outline, txt_color, caption_color = (
                        p.success,
                        p.success,
                        p.accent_text,
                        p.success,
                    )
                    symbol = "\u2713"
                elif i == self._active_index:
                    fill, outline, txt_color, caption_color = (
                        p.accent,
                        p.accent,
                        p.accent_text,
                        p.accent,
                    )
                    symbol = str(i + 1)
                else:
                    fill, outline, txt_color, caption_color = (
                        p.surface,
                        p.border_strong,
                        p.text_muted,
                        p.text_muted,
                    )
                    symbol = str(i + 1)
                self._canvas.create_oval(
                    cx - r, cy - r, cx + r, cy + r, fill=fill, outline=outline, width=1.5
                )
                self._canvas.create_text(
                    cx, cy, text=symbol, fill=txt_color, font=(ui_font, 8, "bold")
                )
                self._canvas.create_text(
                    cx,
                    34,
                    text=label,
                    fill=caption_color,
                    font=(ui_font, 8, "bold" if i == self._active_index else "normal"),
                )

    def apply_palette(self, palette: ThemePalette) -> None:
        self._palette = palette
        self._redraw()


class CollapsibleSection(tk.Frame):
    """Progressive-disclosure toggle section hiding optional/advanced controls."""

    def __init__(
        self,
        master: tk.Misc,
        palette: ThemePalette,
        title: str,
        *,
        expanded: bool = False,
        surface_bg: bool = True,
    ) -> None:
        self._palette = palette
        self._title = title
        self._expanded = expanded
        self._surface_bg = surface_bg
        bg = palette.surface if surface_bg else palette.bg
        super().__init__(master, bg=bg, bd=0, highlightthickness=0)

        self.toggle_btn = tk.Button(
            self,
            text=self._label_text(),
            command=self.toggle,
            anchor="w",
            relief="flat",
            bd=0,
            padx=2,
            pady=4,
            cursor="hand2",
            bg=bg,
            fg=palette.accent,
            activebackground=bg,
            activeforeground=palette.accent_hover,
            font=(get_ui_font(), 9, "bold"),
            highlightthickness=1,
            highlightbackground=bg,
            highlightcolor=palette.accent,
        )
        self.toggle_btn.pack(fill="x")
        self.content = tk.Frame(self, bg=bg, bd=0, highlightthickness=0)
        if self._expanded:
            self.content.pack(fill="x", pady=(4, 0))

    @property
    def expanded(self) -> bool:
        return self._expanded

    def _label_text(self) -> str:
        arrow = "\u25be" if self._expanded else "\u25b8"
        return f"{arrow}  {self._title}"

    def set_title(self, title: str) -> None:
        if title == self._title:
            return
        self._title = title
        with contextlib.suppress(tk.TclError):
            self.toggle_btn.configure(text=self._label_text())

    def set_expanded(self, expanded: bool) -> None:
        if expanded == self._expanded:
            return
        self._expanded = expanded
        self.toggle_btn.configure(text=self._label_text())
        if self._expanded:
            self.content.pack(fill="x", pady=(4, 0))
        else:
            self.content.pack_forget()

    def toggle(self) -> None:
        self.set_expanded(not self._expanded)

    def apply_palette(self, palette: ThemePalette) -> None:
        self._palette = palette
        bg = palette.surface if self._surface_bg else palette.bg
        self.configure(bg=bg)
        self.toggle_btn.configure(
            bg=bg,
            fg=palette.accent,
            activebackground=bg,
            activeforeground=palette.accent_hover,
            highlightbackground=bg,
            highlightcolor=palette.accent,
        )
        self.content.configure(bg=bg)


class EmptyState(tk.Frame):
    """Friendly centered empty state with vector icon, message, and optional CTA."""

    def __init__(
        self,
        master: tk.Misc,
        palette: ThemePalette,
        *,
        icon_name: str,
        title: str,
        description: str,
        cta_text: str | None = None,
        on_cta: Callable[[], None] | None = None,
        surface_bg: bool = True,
    ) -> None:
        self._palette = palette
        self._icon_name = icon_name
        self._surface_bg = surface_bg
        bg = palette.surface if surface_bg else palette.bg
        super().__init__(master, bg=bg, bd=0, padx=24, pady=24)

        self._badge = tk.Canvas(self, width=48, height=48, bg=bg, bd=0, highlightthickness=0)
        self._badge.pack(pady=(0, 10))
        self._badge_inner = tk.Canvas(
            self._badge, width=22, height=22, bg=palette.accent_soft, bd=0, highlightthickness=0
        )
        self._title_lbl = tk.Label(
            self,
            text=title,
            bg=bg,
            fg=palette.text,
            font=(get_ui_font(), 12, "bold"),
        )
        self._title_lbl.pack()
        self._desc_lbl = tk.Label(
            self,
            text=description,
            bg=bg,
            fg=palette.text_muted,
            font=(get_ui_font(), 9),
            wraplength=420,
            justify="center",
        )
        self._desc_lbl.pack(pady=(4, 0))
        self.cta_button: ttk.Button | None = None
        if cta_text and on_cta is not None:
            self.cta_button = ttk.Button(
                self, text=cta_text, style="Accent.TButton", command=on_cta
            )
            self.cta_button.pack(pady=(12, 0))
        self._draw_badge(palette)

    def configure_state(
        self,
        *,
        icon_name: str | None = None,
        title: str,
        description: str,
        cta_text: str | None = None,
        on_cta: Callable[[], None] | None = None,
    ) -> None:
        """Update icon, copy, and optional single primary action without recreating widgets."""
        if icon_name and icon_name != self._icon_name:
            self._icon_name = icon_name
            self._draw_badge(self._palette)
        self._title_lbl.configure(text=title)
        self._desc_lbl.configure(text=description)
        if cta_text and on_cta is not None:
            if self.cta_button is None:
                self.cta_button = ttk.Button(
                    self, text=cta_text, style="Accent.TButton", command=on_cta
                )
            else:
                self.cta_button.configure(text=cta_text, command=on_cta)
            if not self.cta_button.winfo_manager():
                self.cta_button.pack(pady=(12, 0))
        elif self.cta_button is not None and self.cta_button.winfo_manager():
            self.cta_button.pack_forget()

    def _draw_badge(self, palette: ThemePalette) -> None:
        bg = palette.surface if self._surface_bg else palette.bg
        self._badge.configure(bg=bg)
        self._badge.delete("all")
        pts = _rounded_rect_points(1, 1, 47, 47, 13)
        self._badge.create_polygon(
            pts, smooth=True, splinesteps=12, fill=palette.accent_soft, outline=""
        )
        draw_vector_icon(
            self._badge_inner,
            self._icon_name,
            palette.accent,
            size=22,
            stroke=1.7,
            bg=palette.accent_soft,
        )
        self._badge.create_window(24, 24, window=self._badge_inner, anchor="center")

    def apply_palette(self, palette: ThemePalette) -> None:
        self._palette = palette
        bg = palette.surface if self._surface_bg else palette.bg
        self.configure(bg=bg)
        self._title_lbl.configure(bg=bg, fg=palette.text)
        self._desc_lbl.configure(bg=bg, fg=palette.text_muted)
        self._draw_badge(palette)


def snapshot_widget_subtree(root_widget: tk.Misc) -> list[tk.BaseWidget]:
    """Iteratively snapshot all descendant ``tk.BaseWidget`` instances before destroy."""
    nodes: list[tk.BaseWidget] = []
    children = getattr(root_widget, "children", None)
    if not children:
        return nodes
    stack: list[tk.Misc] = list(children.values())
    seen: set[int] = set()
    while stack:
        current = stack.pop()
        obj_id = id(current)
        if obj_id in seen:
            continue
        seen.add(obj_id)
        if isinstance(current, tk.BaseWidget):
            nodes.append(current)
        nested = getattr(current, "children", None)
        if nested:
            stack.extend(nested.values())
    return nodes


def detach_destroyed_widget_tree(nodes: list[tk.BaseWidget]) -> None:
    """Break child-to-parent ``.master`` cycles after ``destroy()`` finishes."""
    for widget in nodes:
        widget.master = None  # type: ignore[assignment]
        widget._tclCommands = None  # type: ignore[attr-defined]


__all__ = [
    "CardFrame",
    "CollapsibleSection",
    "EmptyState",
    "NavButton",
    "StatCard",
    "StatusBanner",
    "StepBar",
    "ViewHeader",
    "detach_destroyed_widget_tree",
    "snapshot_widget_subtree",
]
