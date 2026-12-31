"""Premium v3.0 Home Dashboard displaying real application data & onboarding."""

from __future__ import annotations

import contextlib
import tkinter as tk
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from tkinter import ttk

if __package__ and __package__.count(".") >= 2:
    from ..icons import draw_vector_icon
    from ..theme import ThemePalette, get_ui_font
    from ..viewmodels import format_bytes, format_timestamp
    from ..widgets import (
        CardFrame,
        EmptyState,
        StatCard,
        ViewHeader,
        detach_destroyed_widget_tree,
        snapshot_widget_subtree,
    )
else:
    from presentation.icons import draw_vector_icon
    from presentation.theme import ThemePalette, get_ui_font
    from presentation.viewmodels import format_bytes, format_timestamp
    from presentation.widgets import (
        CardFrame,
        EmptyState,
        StatCard,
        ViewHeader,
        detach_destroyed_widget_tree,
        snapshot_widget_subtree,
    )


@dataclass(frozen=True)
class RecentActivityItem:
    """Real recent operation summarized for the Home Dashboard feed."""

    operation_id: str
    kind_label: str
    folder_name: str
    timestamp: str
    file_count: int
    status_label: str


@dataclass(frozen=True)
class DashboardStats:
    """Strictly real-data dashboard metrics (zero fabricated statistics)."""

    files_organized: int = 0
    quarantined_bytes: int = 0
    operations_count: int = 0
    undo_available_count: int = 0
    duplicates_identified: int | None = None
    reclaimable_bytes: int | None = None
    recent_activities: tuple[RecentActivityItem, ...] = ()
    completed_steps: frozenset[str] = frozenset()
    onboarding_completed: bool = False
    recovery_blocked: bool = False


ONBOARDING_MILESTONES: tuple[tuple[str, str, str], ...] = (
    ("select_folder", "Choose a folder to inspect", "organize"),
    ("preview_or_dry_run", "Run Preview or Dry Run", "organize"),
    ("first_action", "Organize files or analyze storage", "analytics"),
    ("visit_help", "Explore Help & Learn", "help"),
)


class DashboardView(ttk.Frame):
    """Attractive, beginner-friendly Home Dashboard built on real app state."""

    def __init__(
        self,
        master: tk.Misc,
        palette: ThemePalette,
        *,
        on_navigate: Callable[[str], None],
        on_start_tour: Callable[[], None],
        on_context_help: Callable[[], None] | None = None,
        on_dismiss_onboarding: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(master, style="TFrame")
        self._palette = palette
        self._on_navigate = on_navigate
        self._on_start_tour = on_start_tour
        self._on_dismiss_onboarding = on_dismiss_onboarding
        self._stats = DashboardStats()

        # Header row
        self.header = ViewHeader(
            self,
            palette,
            title="Home",
            subtitle="Safe, offline file organization, duplicate cleanup, and storage insights.",
            on_context_help=on_context_help,
        )
        self.header.pack(fill="x", pady=(0, 12))

        # Scrollable body so 900x620 minimum window stays clean without clipping.
        self._scroll_canvas = tk.Canvas(self, bg=palette.bg, bd=0, highlightthickness=0)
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
        self._bind_wheel(self._scroll_canvas)

        # 1. Hero Welcome Card
        self._hero_card = CardFrame(self._inner, palette, padding=16, radius=12)
        self._hero_card.pack(fill="x", pady=(0, 10), padx=(0, 6))

        hero_grid = tk.Frame(self._hero_card.body, bg=palette.surface)
        hero_grid.pack(fill="x")
        hero_grid.columnconfigure(0, weight=1)
        self._hero_grid = hero_grid

        hero_left = tk.Frame(hero_grid, bg=palette.surface)
        hero_left.grid(row=0, column=0, sticky="w")
        self._hero_left = hero_left

        self._hero_badge = tk.Label(
            hero_left,
            text="  OFFLINE  \u2022  NO OVERWRITES  \u2022  NO PERMANENT DELETE  ",
            bg=palette.accent_soft,
            fg=palette.accent,
            font=(get_ui_font(), 7, "bold"),
            padx=8,
            pady=3,
        )
        self._hero_badge.pack(anchor="w", pady=(0, 8))

        self._hero_title = tk.Label(
            hero_left,
            text="Keep your folders calm, tidy, and safe.",
            bg=palette.surface,
            fg=palette.text,
            font=(get_ui_font(), 17, "bold"),
            anchor="w",
        )
        self._hero_title.pack(anchor="w")

        self._hero_desc = tk.Label(
            hero_left,
            text=(
                "Preview every move before touching disk, spot exact duplicate files with "
                "SHA-256, and undo supported Windows operations anytime."
            ),
            bg=palette.surface,
            fg=palette.text_secondary,
            font=(get_ui_font(), 9),
            wraplength=540,
            justify="left",
        )
        self._hero_desc.pack(anchor="w", pady=(4, 14))

        cta_row = tk.Frame(hero_left, bg=palette.surface)
        cta_row.pack(anchor="w")
        self._cta_row = cta_row

        self.organize_cta = ttk.Button(
            cta_row,
            text="Organize Files  \u2192",
            style="Accent.TButton",
            command=lambda: on_navigate("organize"),
        )
        self.organize_cta.pack(side="left")
        self.duplicates_cta = ttk.Button(
            cta_row,
            text="Find Duplicates",
            style="TButton",
            command=lambda: on_navigate("duplicates"),
        )
        self.duplicates_cta.pack(side="left", padx=(10, 0))
        self.tour_cta = ttk.Button(
            cta_row,
            text="Take Quick Tour",
            style="Ghost.TButton",
            command=on_start_tour,
        )
        self.tour_cta.pack(side="left", padx=(10, 0))

        self._hero_emblem = tk.Canvas(
            hero_grid, width=72, height=72, bg=palette.surface, bd=0, highlightthickness=0
        )
        self._hero_emblem.grid(row=0, column=1, sticky="e", padx=(16, 4))
        self._hero_inner_icon = tk.Canvas(
            self._hero_emblem,
            width=32,
            height=32,
            bg=palette.accent_soft,
            bd=0,
            highlightthickness=0,
        )
        self._hero_emblem_win: int | None = None

        # 2. Real-data KPI Row (4 tiles)
        kpi_row = tk.Frame(self._inner, bg=palette.bg)
        kpi_row.pack(fill="x", pady=(0, 10), padx=(0, 6))
        for col in range(4):
            kpi_row.columnconfigure(col, weight=1, uniform="kpi")
        self._kpi_row = kpi_row

        self.kpi_organized = StatCard(
            kpi_row,
            palette,
            "Files organized",
            "0",
            icon_name="organize",
            icon_tone="accent",
            hint="From saved history",
            on_click=lambda: on_navigate("history"),
        )
        self.kpi_organized.grid(row=0, column=0, sticky="nsew", padx=(0, 10))

        self.kpi_duplicates = StatCard(
            kpi_row,
            palette,
            "Duplicates found",
            "\u2014",
            icon_name="duplicates",
            icon_tone="indigo",
            hint="Run a scan to measure",
            on_click=lambda: on_navigate("duplicates"),
        )
        self.kpi_duplicates.grid(row=0, column=1, sticky="nsew", padx=(0, 10))

        self.kpi_space = StatCard(
            kpi_row,
            palette,
            "Space reclaimable",
            "\u2014",
            icon_name="analytics",
            icon_tone="success",
            hint="Measured after scan",
            on_click=lambda: on_navigate("duplicates"),
        )
        self.kpi_space.grid(row=0, column=2, sticky="nsew", padx=(0, 10))

        self.kpi_ops = StatCard(
            kpi_row,
            palette,
            "Operations saved",
            "0",
            icon_name="history",
            icon_tone="warning",
            hint="0 Undo-ready",
            on_click=lambda: on_navigate("history"),
        )
        self.kpi_ops.grid(row=0, column=3, sticky="nsew")

        # 3. Getting Started Checklist Card (real progress, optional/dismissible)
        self._checklist_card = CardFrame(self._inner, palette, padding=12)
        self._checklist_card.pack(fill="x", pady=(0, 10), padx=(0, 6))
        cl_top = tk.Frame(self._checklist_card.body, bg=palette.surface)
        cl_top.pack(fill="x")
        self._cl_top = cl_top
        self._cl_title = tk.Label(
            cl_top,
            text="Getting Started Checklist",
            bg=palette.surface,
            fg=palette.text,
            font=(get_ui_font(), 10, "bold"),
        )
        self._cl_title.pack(side="left")
        self._cl_progress_var = tk.StringVar(value="0 / 4 complete")
        self._cl_progress_lbl = tk.Label(
            cl_top,
            textvariable=self._cl_progress_var,
            bg=palette.surface,
            fg=palette.text_muted,
            font=(get_ui_font(), 8),
        )
        self._cl_progress_lbl.pack(side="left", padx=(10, 0))
        if on_dismiss_onboarding is not None:
            self._cl_dismiss_btn = ttk.Button(
                cl_top, text="Hide", style="Compact.TButton", command=on_dismiss_onboarding
            )
            self._cl_dismiss_btn.pack(side="right")
        else:
            self._cl_dismiss_btn = None

        self._cl_bar = ttk.Progressbar(
            self._checklist_card.body, orient="horizontal", mode="determinate", maximum=100
        )
        self._cl_bar.pack(fill="x", pady=(6, 8))
        self._cl_items_frame = tk.Frame(self._checklist_card.body, bg=palette.surface)
        self._cl_items_frame.pack(fill="x")
        self._cl_items_frame.columnconfigure((0, 1, 2, 3), weight=1, uniform="cl")

        # 4. Lower 2-column workspace: Recent Activity | Recommended + Explore Features
        lower = tk.Frame(self._inner, bg=palette.bg)
        lower.pack(fill="both", expand=True, padx=(0, 6), pady=(0, 8))
        lower.columnconfigure(0, weight=5)
        lower.columnconfigure(1, weight=4)
        self._lower = lower

        # Left: Recent Activity
        self._recent_card = CardFrame(lower, palette, padding=14)
        self._recent_card.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        rec_hdr = tk.Frame(self._recent_card.body, bg=palette.surface)
        rec_hdr.pack(fill="x", pady=(0, 8))
        self._rec_hdr = rec_hdr
        ttk.Label(rec_hdr, text="Recent Activity", style="CardTitle.TLabel").pack(side="left")
        ttk.Button(
            rec_hdr,
            text="View History \u2192",
            style="Ghost.TButton",
            command=lambda: on_navigate("history"),
        ).pack(side="right")
        self._recent_body = tk.Frame(self._recent_card.body, bg=palette.surface)
        self._recent_body.pack(fill="both", expand=True)

        # Right: Recommended Next Step + Explore Features
        right_col = tk.Frame(lower, bg=palette.bg)
        right_col.grid(row=0, column=1, sticky="nsew")
        self._right_col = right_col

        self._rec_next_card = CardFrame(right_col, palette, padding=14, accent_border=False)
        self._rec_next_card.pack(fill="x", pady=(0, 12))
        ttk.Label(
            self._rec_next_card.body, text="Recommended Next Step", style="CardTitle.TLabel"
        ).pack(anchor="w")
        self._next_var = tk.StringVar(value="Start by choosing a folder in Organize Files.")
        self._next_lbl = tk.Label(
            self._rec_next_card.body,
            textvariable=self._next_var,
            bg=palette.surface,
            fg=palette.text_secondary,
            font=(get_ui_font(), 9),
            wraplength=320,
            justify="left",
        )
        self._next_lbl.pack(anchor="w", pady=(4, 8))
        self._next_target = "organize"
        self.next_step_btn = ttk.Button(
            self._rec_next_card.body,
            text="Open Organize Files \u2192",
            style="CompactAccent.TButton",
            command=lambda: self._on_navigate(self._next_target),
        )
        self.next_step_btn.pack(anchor="w")

        self._explore_card = CardFrame(right_col, palette, padding=14)
        self._explore_card.pack(fill="both", expand=True)
        ttk.Label(self._explore_card.body, text="Explore Features", style="CardTitle.TLabel").pack(
            anchor="w", pady=(0, 8)
        )

        self._feature_tiles: list[
            tuple[tk.Frame, tk.Canvas, tk.Frame, tk.Label, tk.Label, str]
        ] = []
        features = (
            ("analytics", "Storage Analytics", "Inspect folder size & file ages", "analytics"),
            ("rules", "Custom Rules", "Sort files your exact way", "rules"),
            ("profiles", "Organization Profiles", "Save & share rule presets", "profiles"),
            ("help", "Help & Learn", "Guides, safety & glossary", "help"),
        )
        for idx, (icon, title, desc, target) in enumerate(features):
            tile = tk.Frame(
                self._explore_card.body,
                bg=palette.surface_alt,
                padx=10,
                pady=8,
                cursor="hand2",
                highlightthickness=1,
                highlightbackground=palette.border,
                highlightcolor=palette.accent,
                takefocus=True,
            )
            tile.pack(fill="x", pady=(0 if idx == 0 else 6, 0))
            ic = tk.Canvas(
                tile, width=20, height=20, bg=palette.surface_alt, bd=0, highlightthickness=0
            )
            ic.pack(side="left", padx=(0, 10))
            tx = tk.Frame(tile, bg=palette.surface_alt)
            tx.pack(side="left", fill="x", expand=True)
            t_lbl = tk.Label(
                tx,
                text=title,
                bg=palette.surface_alt,
                fg=palette.text,
                font=(get_ui_font(), 9, "bold"),
                anchor="w",
            )
            t_lbl.pack(fill="x")
            d_lbl = tk.Label(
                tx,
                text=desc,
                bg=palette.surface_alt,
                fg=palette.text_muted,
                font=(get_ui_font(), 8),
                anchor="w",
            )
            d_lbl.pack(fill="x")
            for w in (tile, ic, tx, t_lbl, d_lbl):
                w.bind("<Button-1>", lambda _e, tgt=target: self._on_navigate(tgt), add="+")
            tile.bind("<Return>", lambda _e, tgt=target: self._on_navigate(tgt), add="+")
            tile.bind("<space>", lambda _e, tgt=target: self._on_navigate(tgt), add="+")
            tile.bind(
                "<FocusIn>",
                lambda _e, fr=tile: fr.configure(highlightbackground=self._palette.accent),
                add="+",
            )
            tile.bind(
                "<FocusOut>",
                lambda _e, fr=tile: fr.configure(highlightbackground=self._palette.border),
                add="+",
            )
            self._feature_tiles.append((tile, ic, tx, t_lbl, d_lbl, icon))

        self.apply_palette(palette)
        self.update_stats(self._stats)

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

    def _draw_hero_emblem(self, palette: ThemePalette) -> None:
        self._hero_emblem.configure(bg=palette.surface)
        self._hero_emblem.delete("all")
        self._hero_emblem.create_oval(
            4, 4, 68, 68, fill=palette.accent_soft, outline=palette.border
        )
        draw_vector_icon(
            self._hero_inner_icon,
            "shield",
            palette.accent,
            size=32,
            stroke=2.0,
            bg=palette.accent_soft,
        )
        self._hero_emblem_win = self._hero_emblem.create_window(
            36, 36, window=self._hero_inner_icon, anchor="center"
        )

    def _render_checklist(self) -> None:
        for child in self._cl_items_frame.winfo_children():
            child.destroy()
        done = self._stats.completed_steps
        completed_count = sum(1 for key, _lbl, _t in ONBOARDING_MILESTONES if key in done)
        total = len(ONBOARDING_MILESTONES)
        self._cl_progress_var.set(f"{completed_count} / {total} complete")
        self._cl_bar.configure(value=(completed_count / total) * 100.0 if total else 0.0)

        if self._stats.onboarding_completed or completed_count == total:
            self._checklist_card.pack_forget()
            return
        if not self._checklist_card.winfo_ismapped():
            self._checklist_card.pack(fill="x", pady=(0, 14), padx=(0, 6), before=self._lower)

        p = self._palette
        for col, (key, label, target) in enumerate(ONBOARDING_MILESTONES):
            is_done = key in done
            chip = tk.Frame(
                self._cl_items_frame,
                bg=p.success_bg if is_done else p.surface_alt,
                padx=8,
                pady=6,
                cursor="hand2",
                highlightthickness=1,
                highlightbackground=p.success if is_done else p.border,
                highlightcolor=p.accent,
                takefocus=True,
            )
            chip.grid(row=0, column=col, sticky="ew", padx=(0 if col == 0 else 6, 0))
            mark = "\u2713" if is_done else str(col + 1)
            lbl = tk.Label(
                chip,
                text=f"{mark}  {label}",
                bg=chip.cget("bg"),
                fg=p.success if is_done else p.text_secondary,
                font=(get_ui_font(), 8, "bold" if is_done else "normal"),
                anchor="w",
                wraplength=175,
                justify="left",
            )
            lbl.pack(fill="x")
            for w in (chip, lbl):
                w.bind("<Button-1>", lambda _e, tgt=target: self._on_navigate(tgt), add="+")
            chip.bind("<Return>", lambda _e, tgt=target: self._on_navigate(tgt), add="+")
            chip.bind("<space>", lambda _e, tgt=target: self._on_navigate(tgt), add="+")
            chip.bind(
                "<FocusIn>",
                lambda _e, fr=chip: fr.configure(highlightbackground=self._palette.accent),
                add="+",
            )
            idle_border = p.success if is_done else p.border
            chip.bind(
                "<FocusOut>",
                lambda _e, fr=chip, b=idle_border: fr.configure(highlightbackground=b),
                add="+",
            )

    def _render_recent_activity(self, items: Sequence[RecentActivityItem]) -> None:
        for child in self._recent_body.winfo_children():
            child.destroy()
        p = self._palette
        if not items:
            if self._stats.recovery_blocked:
                empty = EmptyState(
                    self._recent_body,
                    p,
                    icon_name="warning",
                    title="Recovery attention required",
                    description=(
                        "History and Undo are paused to protect your files. "
                        "Open History to review the recovery warning."
                    ),
                    cta_text="Open History",
                    on_cta=lambda: self._on_navigate("history"),
                    surface_bg=True,
                )
            else:
                empty = EmptyState(
                    self._recent_body,
                    p,
                    icon_name="organize",
                    title="No activity yet",
                    description=(
                        "Once you organize a folder or quarantine duplicates, your real "
                        "operation history will appear right here."
                    ),
                    cta_text="Organize Your First Folder",
                    on_cta=lambda: self._on_navigate("organize"),
                    surface_bg=True,
                )
            empty.pack(fill="both", expand=True)
            return

        for idx, item in enumerate(items[:5]):
            row = tk.Frame(
                self._recent_body,
                bg=p.surface_alt if idx % 2 == 0 else p.surface,
                padx=10,
                pady=8,
                cursor="hand2",
                highlightthickness=1,
                highlightbackground=p.surface_alt if idx % 2 == 0 else p.surface,
                highlightcolor=p.accent,
                takefocus=True,
            )
            row.pack(fill="x", pady=(0 if idx == 0 else 4, 0))
            top = tk.Frame(row, bg=row.cget("bg"))
            top.pack(fill="x")
            title_lbl = tk.Label(
                top,
                text=f"{item.kind_label}  \u2022  {item.folder_name}",
                bg=row.cget("bg"),
                fg=p.text,
                font=(get_ui_font(), 9, "bold"),
                anchor="w",
            )
            title_lbl.pack(side="left", fill="x", expand=True)
            badge = tk.Label(
                top,
                text=item.status_label,
                bg=p.accent_soft,
                fg=p.accent,
                font=(get_ui_font(), 7, "bold"),
                padx=6,
                pady=1,
            )
            badge.pack(side="right")
            meta_lbl = tk.Label(
                row,
                text=f"{item.file_count} file(s)  \u2022  {format_timestamp(item.timestamp)}",
                bg=row.cget("bg"),
                fg=p.text_muted,
                font=(get_ui_font(), 8),
                anchor="w",
            )
            meta_lbl.pack(fill="x", pady=(2, 0))
            for w in (row, top, title_lbl, badge, meta_lbl):
                w.bind("<Button-1>", lambda _e: self._on_navigate("history"), add="+")
            row.bind("<Return>", lambda _e: self._on_navigate("history"), add="+")
            row.bind("<space>", lambda _e: self._on_navigate("history"), add="+")
            idle_row_bg = row.cget("bg")
            row.bind(
                "<FocusIn>",
                lambda _e, fr=row: fr.configure(highlightbackground=self._palette.accent),
                add="+",
            )
            row.bind(
                "<FocusOut>",
                lambda _e, fr=row, bg=idle_row_bg: fr.configure(highlightbackground=bg),
                add="+",
            )

    def _update_recommendation(self, stats: DashboardStats) -> None:
        if stats.operations_count == 0:
            self._next_var.set(
                "Pick a folder in Organize Files and try Dry Run to preview changes safely."
            )
            self._next_target = "organize"
            self.next_step_btn.configure(text="Open Organize Files \u2192")
        elif stats.duplicates_identified is None:
            self._next_var.set(
                "Scan a folder with Duplicate Finder to spot exact copies wasting storage."
            )
            self._next_target = "duplicates"
            self.next_step_btn.configure(text="Open Duplicate Finder \u2192")
        elif "visit_help" not in stats.completed_steps:
            self._next_var.set(
                "Explore Help & Learn to discover custom rules, profiles, and recovery tips."
            )
            self._next_target = "help"
            self.next_step_btn.configure(text="Open Help & Learn \u2192")
        else:
            self._next_var.set(
                "Inspect folder size trends and oldest files in Storage Analytics (read-only)."
            )
            self._next_target = "analytics"
            self.next_step_btn.configure(text="Open Analytics \u2192")

    def update_stats(self, stats: DashboardStats) -> None:
        self._stats = stats
        if stats.duplicates_identified is None:
            self.kpi_duplicates.set_value("\u2014", hint="Run a scan to measure")
        else:
            self.kpi_duplicates.set_value(
                f"{stats.duplicates_identified:,}", hint="Latest session scan"
            )
        if stats.reclaimable_bytes is not None:
            self.kpi_space._label_var.set("Space reclaimable")
            self.kpi_space.set_value(format_bytes(stats.reclaimable_bytes), hint="From latest scan")
        elif stats.quarantined_bytes > 0 and not stats.recovery_blocked:
            self.kpi_space._label_var.set("Quarantined (logical)")
            self.kpi_space.set_value(
                format_bytes(stats.quarantined_bytes), hint="Moved to quarantine"
            )
        else:
            self.kpi_space._label_var.set("Space reclaimable")
            self.kpi_space.set_value("\u2014", hint="Measured after scan")
        if stats.recovery_blocked:
            self.kpi_organized.set_value("\u2014", hint="Recovery attention needed")
            self.kpi_ops.set_value("\u2014", hint="Undo blocked")
        else:
            self.kpi_organized.set_value(f"{stats.files_organized:,}", hint="From saved history")
            self.kpi_ops.set_value(
                f"{stats.operations_count:,}",
                hint=f"{stats.undo_available_count:,} Undo-ready",
            )
        self._render_checklist()
        self._render_recent_activity(stats.recent_activities)
        self._update_recommendation(stats)

    def apply_palette(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.header.apply_palette(palette)
        self._scroll_canvas.configure(bg=palette.bg)
        self._inner.configure(bg=palette.bg)
        self._kpi_row.configure(bg=palette.bg)
        self._lower.configure(bg=palette.bg)
        self._right_col.configure(bg=palette.bg)

        self._hero_card.apply_palette(palette)
        self._hero_grid.configure(bg=palette.surface)
        self._hero_left.configure(bg=palette.surface)
        self._hero_badge.configure(bg=palette.accent_soft, fg=palette.accent)
        self._hero_title.configure(bg=palette.surface, fg=palette.text)
        self._hero_desc.configure(bg=palette.surface, fg=palette.text_secondary)
        self._cta_row.configure(bg=palette.surface)
        self._draw_hero_emblem(palette)

        for card in (self.kpi_organized, self.kpi_duplicates, self.kpi_space, self.kpi_ops):
            card.apply_palette(palette)

        self._checklist_card.apply_palette(palette)
        self._cl_top.configure(bg=palette.surface)
        self._cl_title.configure(bg=palette.surface, fg=palette.text)
        self._cl_progress_lbl.configure(bg=palette.surface, fg=palette.text_muted)
        self._cl_items_frame.configure(bg=palette.surface)

        self._recent_card.apply_palette(palette)
        self._rec_hdr.configure(bg=palette.surface)
        self._recent_body.configure(bg=palette.surface)
        self._rec_next_card.apply_palette(palette)
        self._next_lbl.configure(bg=palette.surface, fg=palette.text_secondary)
        self._explore_card.apply_palette(palette)

        for tile, ic, tx, t_lbl, d_lbl, icon_name in self._feature_tiles:
            tile.configure(
                bg=palette.surface_alt,
                highlightbackground=palette.border,
                highlightcolor=palette.accent,
            )
            tx.configure(bg=palette.surface_alt)
            t_lbl.configure(bg=palette.surface_alt, fg=palette.text)
            d_lbl.configure(bg=palette.surface_alt, fg=palette.text_muted)
            draw_vector_icon(
                ic, icon_name, palette.accent, size=18, stroke=1.6, bg=palette.surface_alt
            )

        self._render_checklist()
        self._render_recent_activity(self._stats.recent_activities)


__all__ = ["DashboardStats", "DashboardView", "ONBOARDING_MILESTONES", "RecentActivityItem"]
