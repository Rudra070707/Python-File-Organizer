"""Lightweight, non-blocking animations, tooltips, and toast notifications.

All scheduling uses Tk's native ``after()`` event loop — zero background
threads, full cancellation on close, and instant single-frame fallback when
``reduced_motion`` is enabled.
"""

from __future__ import annotations

import contextlib
import tkinter as tk
from collections.abc import Callable

from .theme import ThemePalette, get_ui_font


def ease_out_cubic(t: float) -> float:
    """Smooth cubic ease-out curve for ``0.0 <= t <= 1.0``."""
    clamped = max(0.0, min(1.0, t))
    inv = 1.0 - clamped
    return 1.0 - (inv * inv * inv)


def _hex_to_rgb(color: str) -> tuple[int, int, int] | None:
    raw = color.strip().lstrip("#")
    if len(raw) != 6:
        return None
    try:
        return int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16)
    except ValueError:
        return None


def lerp_hex(start: str, end: str, t: float) -> str:
    """Linearly interpolate between two ``#RRGGBB`` hex colors."""
    c1 = _hex_to_rgb(start)
    c2 = _hex_to_rgb(end)
    if c1 is None or c2 is None:
        return end if t >= 0.5 else start
    clamped = max(0.0, min(1.0, t))
    r = round(c1[0] + (c2[0] - c1[0]) * clamped)
    g = round(c1[1] + (c2[1] - c1[1]) * clamped)
    b = round(c1[2] + (c2[2] - c1[2]) * clamped)
    return f"#{r:02x}{g:02x}{b:02x}"


class AnimationManager:
    """Central coordinator for cancellable, reduced-motion-aware UI transitions."""

    def __init__(self, root: tk.Misc, *, reduced_motion: bool = False) -> None:
        self._root = root
        self.reduced_motion = reduced_motion
        self._jobs: dict[str, str] = {}
        self._next_id = 0
        self._disposed = False

    def set_reduced_motion(self, enabled: bool) -> None:
        self.reduced_motion = bool(enabled)
        if self.reduced_motion:
            self.cancel_all()

    def cancel(self, key: str) -> None:
        job = self._jobs.pop(key, None)
        if job is not None:
            with contextlib.suppress(tk.TclError):
                self._root.after_cancel(job)

    def cancel_all(self) -> None:
        for job in list(self._jobs.values()):
            with contextlib.suppress(tk.TclError):
                self._root.after_cancel(job)
        self._jobs.clear()

    def dispose(self) -> None:
        self._disposed = True
        self.cancel_all()

    def schedule(self, key: str | None, delay_ms: int, callback: Callable[[], None]) -> str:
        """Schedule a single cancellable callback on the Tk event loop."""
        if key is None:
            self._next_id += 1
            job_key = f"anon-{self._next_id}"
        else:
            self.cancel(key)
            job_key = key

        if self._disposed:
            return job_key

        def runner() -> None:
            self._jobs.pop(job_key, None)
            if not self._disposed:
                with contextlib.suppress(tk.TclError):
                    callback()

        with contextlib.suppress(tk.TclError):
            self._jobs[job_key] = self._root.after(max(1, delay_ms), runner)
        return job_key

    def animate_value(
        self,
        key: str,
        start: float,
        end: float,
        *,
        duration_ms: int = 180,
        frame_ms: int = 16,
        easing: Callable[[float], float] = ease_out_cubic,
        on_frame: Callable[[float], None],
        on_done: Callable[[], None] | None = None,
    ) -> None:
        """Interpolate a scalar value smoothly, or snap immediately under reduced motion."""
        self.cancel(key)
        if self._disposed:
            return
        if self.reduced_motion or duration_ms <= 0 or abs(end - start) < 1e-6:
            with contextlib.suppress(tk.TclError):
                on_frame(end)
                if on_done is not None:
                    on_done()
            return

        total_steps = max(2, round(duration_ms / max(8, frame_ms)))
        state = {"step": 0}

        def tick() -> None:
            state["step"] += 1
            t = min(1.0, state["step"] / total_steps)
            value = start + (end - start) * easing(t)
            with contextlib.suppress(tk.TclError):
                on_frame(value)
            if t < 1.0 and not self._disposed:
                self.schedule(key, frame_ms, tick)
            elif on_done is not None and not self._disposed:
                with contextlib.suppress(tk.TclError):
                    on_done()

        self.schedule(key, frame_ms, tick)


class Tooltip:
    """Clean themed hover tooltip safe on headless/destroyed widgets."""

    def __init__(
        self,
        widget: tk.Widget,
        text: str,
        *,
        palette_provider: Callable[[], ThemePalette],
        delay_ms: int = 420,
    ) -> None:
        self._widget = widget
        self._text = text
        self._palette_provider = palette_provider
        self._delay_ms = delay_ms
        self._after_id: str | None = None
        self._tip_win: tk.Toplevel | None = None

        widget.bind("<Enter>", self._schedule_show, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<FocusIn>", self._schedule_show, add="+")
        widget.bind("<FocusOut>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")
        widget.bind("<Destroy>", self._hide, add="+")

    def set_text(self, text: str) -> None:
        self._text = text

    def _schedule_show(self, _event: tk.Event | None = None) -> None:
        self._cancel_timer()
        if not self._text:
            return
        with contextlib.suppress(tk.TclError):
            self._after_id = self._widget.after(self._delay_ms, self._show)

    def _cancel_timer(self) -> None:
        if self._after_id is not None:
            with contextlib.suppress(tk.TclError):
                self._widget.after_cancel(self._after_id)
            self._after_id = None

    def _show(self) -> None:
        self._after_id = None
        if self._tip_win is not None or not self._text:
            return
        with contextlib.suppress(tk.TclError):
            if not self._widget.winfo_viewable():
                return
            palette = self._palette_provider()
            x = self._widget.winfo_rootx() + 10
            y = self._widget.winfo_rooty() + self._widget.winfo_height() + 6
            tip = tk.Toplevel(self._widget)
            tip.wm_overrideredirect(True)
            tip.wm_geometry(f"+{x}+{y}")
            tip.configure(bg=palette.tooltip_bg, bd=0)
            label = tk.Label(
                tip,
                text=self._text,
                bg=palette.tooltip_bg,
                fg=palette.tooltip_fg,
                font=(get_ui_font(), 8),
                padx=9,
                pady=5,
                wraplength=280,
                justify="left",
            )
            label.pack()
            self._tip_win = tip

    def _hide(self, _event: tk.Event | None = None) -> None:
        self._cancel_timer()
        if self._tip_win is not None:
            with contextlib.suppress(tk.TclError):
                self._tip_win.destroy()
            self._tip_win = None


class ToastManager:
    """Sleek floating in-app toast notification anchored inside the main pane."""

    def __init__(
        self,
        host: tk.Misc,
        palette: ThemePalette,
        animation: AnimationManager,
    ) -> None:
        self._host = host
        self._palette = palette
        self._animation = animation
        self._container = tk.Frame(
            host,
            bg=palette.surface,
            highlightthickness=1,
            highlightbackground=palette.border_strong,
            bd=0,
        )
        self._stripe = tk.Frame(self._container, bg=palette.accent, width=4)
        self._stripe.pack(side="left", fill="y")
        self._msg_var = tk.StringVar(value="")
        self._label = tk.Label(
            self._container,
            textvariable=self._msg_var,
            bg=palette.surface,
            fg=palette.text,
            font=(get_ui_font(), 9),
            anchor="w",
            justify="left",
            wraplength=360,
            padx=12,
            pady=9,
        )
        self._label.pack(side="left", fill="both", expand=True)
        self._close_btn = tk.Button(
            self._container,
            text="\u00d7",
            command=self.hide,
            relief="flat",
            bd=0,
            padx=8,
            pady=4,
            cursor="hand2",
            bg=palette.surface,
            fg=palette.text_muted,
            activebackground=palette.surface_alt,
            activeforeground=palette.text,
            font=(get_ui_font(), 12, "bold"),
        )
        self._close_btn.pack(side="right", padx=(0, 4))
        self._visible = False
        self._kind = "info"
        self.apply_palette(palette)

    @property
    def visible(self) -> bool:
        return self._visible

    @property
    def current_message(self) -> str:
        return self._msg_var.get()

    def _accent_for(self, palette: ThemePalette, kind: str) -> str:
        if kind == "success":
            return palette.success
        if kind == "warning":
            return palette.warning
        if kind == "error":
            return palette.error
        return palette.accent

    def show(self, message: str, *, kind: str = "info", duration_ms: int = 3600) -> None:
        self._kind = kind
        self._msg_var.set(message)
        self.apply_palette(self._palette)
        self._visible = True
        self._animation.cancel("toast_hide")
        if self._animation.reduced_motion:
            with contextlib.suppress(tk.TclError):
                self._container.place(relx=1.0, rely=1.0, x=-18, y=-14, anchor="se")
                self._container.lift()
        else:

            def frame(offset: float) -> None:
                self._container.place(relx=1.0, rely=1.0, x=-18, y=int(offset), anchor="se")
                self._container.lift()

            self._animation.animate_value(
                "toast_slide", 26.0, -14.0, duration_ms=170, on_frame=frame
            )
        if duration_ms > 0:
            self._animation.schedule("toast_hide", duration_ms, self.hide)

    def hide(self) -> None:
        self._animation.cancel("toast_hide")
        self._animation.cancel("toast_slide")
        self._visible = False
        with contextlib.suppress(tk.TclError):
            self._container.place_forget()

    def apply_palette(self, palette: ThemePalette) -> None:
        self._palette = palette
        accent = self._accent_for(palette, self._kind)
        with contextlib.suppress(tk.TclError):
            self._container.configure(
                bg=palette.surface,
                highlightbackground=accent
                if self._kind in ("warning", "error")
                else palette.border_strong,
            )
            self._stripe.configure(bg=accent)
            self._label.configure(bg=palette.surface, fg=palette.text)
            self._close_btn.configure(
                bg=palette.surface,
                fg=palette.text_muted,
                activebackground=palette.surface_alt,
                activeforeground=palette.text,
            )


__all__ = [
    "AnimationManager",
    "ToastManager",
    "Tooltip",
    "ease_out_cubic",
    "lerp_hex",
]
