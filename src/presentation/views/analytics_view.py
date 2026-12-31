"""Read-only Storage Analytics & Insights dashboard with native Canvas charts."""

from __future__ import annotations

import contextlib
import tkinter as tk
from collections.abc import Callable, Sequence
from tkinter import ttk

if __package__ and __package__.count(".") >= 2:
    from ...core.analytics import AnalyticsResult, AnalyticsStatus
    from ..motion import AnimationManager
    from ..theme import ThemePalette, get_ui_font
    from ..viewmodels import (
        filter_and_sort_analytics_categories,
        filter_and_sort_analytics_extensions,
        filter_and_sort_analytics_largest_files,
        format_analytics_status_meta,
        format_bytes,
        format_percentage,
        format_timestamp,
    )
    from ..widgets import (
        CardFrame,
        StatCard,
        StatusBanner,
        ViewHeader,
        detach_destroyed_widget_tree,
        snapshot_widget_subtree,
    )
else:
    from core.analytics import AnalyticsResult, AnalyticsStatus
    from presentation.motion import AnimationManager
    from presentation.theme import ThemePalette, get_ui_font
    from presentation.viewmodels import (
        filter_and_sort_analytics_categories,
        filter_and_sort_analytics_extensions,
        filter_and_sort_analytics_largest_files,
        format_analytics_status_meta,
        format_bytes,
        format_percentage,
        format_timestamp,
    )
    from presentation.widgets import (
        CardFrame,
        StatCard,
        StatusBanner,
        ViewHeader,
        detach_destroyed_widget_tree,
        snapshot_widget_subtree,
    )

_CHART_COLORS_LIGHT: tuple[str, ...] = (
    "#2563EB",
    "#0D9488",
    "#D97706",
    "#7C3AED",
    "#DC2626",
    "#0284C7",
    "#16A34A",
    "#64748B",
)
_CHART_COLORS_DARK: tuple[str, ...] = (
    "#60A5FA",
    "#2DD4BF",
    "#FBBF24",
    "#A78BFA",
    "#F87171",
    "#38BDF8",
    "#4ADE80",
    "#94A3B8",
)


def _truncate_label(text: str, max_chars: int = 20) -> str:
    if len(text) <= max_chars:
        return text
    return text[: max_chars - 1] + "\u2026"


class HorizontalBarChart(tk.Canvas):
    """Lightweight stdlib Tkinter Canvas horizontal bar chart with theme support."""

    def __init__(
        self,
        master: tk.Misc,
        palette: ThemePalette,
        *,
        title: str,
        height: int = 190,
        max_bars: int = 8,
    ) -> None:
        super().__init__(
            master,
            height=height,
            bg=palette.surface,
            highlightthickness=0,
            bd=0,
        )
        self._palette = palette
        self._title = title
        self._max_bars = max_bars
        self._items: tuple[tuple[str, int, str], ...] = ()
        self._empty_message = "No data to display."
        self._anim_progress: float = 1.0
        self._animation: AnimationManager | None = None
        self.bind("<Configure>", lambda _e: self._redraw())

    def set_animation_manager(self, animation: AnimationManager | None) -> None:
        self._animation = animation

    def set_data(
        self,
        items: Sequence[tuple[str, int, str]],
        *,
        empty_message: str = "No data to display.",
    ) -> None:
        """Update chart bars as ``(label, value, right_text)`` tuples with smooth animation."""
        self._items = tuple(items)
        self._empty_message = empty_message
        if self._animation is not None and not self._animation.reduced_motion and self._items:

            def _frame(val: float) -> None:
                self._anim_progress = val
                self._redraw()

            self._animation.animate_value(
                f"chart-{id(self)}", 0.15, 1.0, duration_ms=220, on_frame=_frame
            )
        else:
            self._anim_progress = 1.0
            self._redraw()

    def apply_palette(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.configure(bg=palette.surface)
        self._redraw()

    def _palette_colors(self) -> tuple[str, ...]:
        return _CHART_COLORS_DARK if self._palette.name == "dark" else _CHART_COLORS_LIGHT

    def _redraw(self) -> None:
        self.delete("all")
        width = max(240, int(self.winfo_width() or 360))
        height = max(120, int(self.winfo_height() or 190))
        p = self._palette
        ui_font = get_ui_font()

        # Title
        self.create_text(
            10,
            10,
            text=self._title,
            anchor="nw",
            fill=p.text,
            font=(ui_font, 10, "bold"),
        )

        # Roll up long tails cleanly so labels stay legible and never clip vertically.
        active = list(self._items)
        if not active or all(val <= 0 for _lbl, val, _txt in active):
            self.create_text(
                width // 2,
                height // 2 + 10,
                text=self._empty_message,
                anchor="center",
                justify="center",
                width=max(120, width - 28),
                fill=p.text_muted,
                font=(ui_font, 9),
            )
            return

        top_pad = 30
        bottom_pad = 8
        avail_h = max(32, height - top_pad - bottom_pad)
        max_fit = max(2, int(avail_h // 16))
        effective_max = max(2, min(self._max_bars, max_fit))

        if len(active) > effective_max:
            head = active[: effective_max - 1]
            tail = active[effective_max - 1 :]
            tail_sum = sum(val for _lbl, val, _txt in tail)
            total_all = sum(val for _lbl, val, _txt in active)
            tail_pct = (tail_sum / total_all * 100.0) if total_all > 0 else 0.0
            head.append(
                (f"Other ({len(tail)})", tail_sum, f"{format_bytes(tail_sum)} ({tail_pct:.1f}%)")
            )
            active = head

        max_val = max(val for _lbl, val, _txt in active) or 1
        row_count = len(active)
        row_h = min(26, max(15, avail_h / row_count))
        bar_h = max(7, row_h - 7)

        label_w = min(142, max(106, int(width * 0.34)))
        value_w = min(135, max(92, int(width * 0.29)))
        bar_x0 = 10 + label_w + 6
        bar_x1 = max(bar_x0 + 24, width - value_w - 10)
        bar_max_w = bar_x1 - bar_x0
        colors = self._palette_colors()

        max_label_chars = max(14, int(label_w / 5.7))
        for idx, (label, val, right_text) in enumerate(active):
            y0 = top_pad + idx * row_h
            cy = y0 + row_h / 2
            bar_y0 = cy - bar_h / 2
            bar_y1 = cy + bar_h / 2

            self.create_text(
                10,
                cy,
                text=_truncate_label(label, max_label_chars),
                anchor="w",
                fill=p.text_secondary,
                font=(ui_font, 8),
            )

            # Background track
            self.create_rectangle(
                bar_x0,
                bar_y0,
                bar_x1,
                bar_y1,
                fill=p.surface_alt,
                outline="",
            )

            if val > 0:
                full_w = max(3, int((val / max_val) * bar_max_w))
                fill_w = max(2, int(full_w * max(0.05, min(1.0, self._anim_progress))))
                self.create_rectangle(
                    bar_x0,
                    bar_y0,
                    bar_x0 + fill_w,
                    bar_y1,
                    fill=colors[idx % len(colors)],
                    outline="",
                )

            self.create_text(
                width - 10,
                cy,
                text=right_text,
                anchor="e",
                fill=p.text_muted,
                font=(ui_font, 8),
            )


class AnalyticsView(ttk.Frame):
    """Comprehensive read-only Storage Analytics & Insights dashboard."""

    def __init__(
        self,
        master: tk.Misc,
        palette: ThemePalette,
        *,
        initial_folder: str | None = None,
        on_browse: Callable[[], None],
        on_analyze: Callable[[], None],
        on_cancel: Callable[[], None],
        on_export_csv: Callable[[], None] | None = None,
        on_export_json: Callable[[], None] | None = None,
        on_open_folder: Callable[[], None] | None = None,
        on_context_help: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(master, style="TFrame")
        self._palette = palette
        self._on_context_help = on_context_help
        self._on_open_folder = on_open_folder
        self._result: AnalyticsResult | None = None
        self._busy = False
        self._cancellable = False
        self._suspend_queries = False

        self._cat_sort_col: str | None = "size"
        self._cat_sort_desc: bool = True
        self._ext_sort_col: str | None = "size"
        self._ext_sort_desc: bool = True
        self._largest_sort_col: str | None = "size"
        self._largest_sort_desc: bool = True

        self._build_header(
            initial_folder, on_browse, on_analyze, on_cancel, on_export_csv, on_export_json
        )
        self._build_stats()
        self.banner = StatusBanner(self, palette, message="", kind="info")
        self._build_tabs()
        self.show_empty_state(
            "Select a folder and click Analyze to inspect logical file sizes, "
            "categories, extensions, largest files, and age distribution."
        )
        self.update_controls(busy=False, has_folder=bool(initial_folder), cancellable=False)

    def _build_header(
        self,
        initial_folder: str | None,
        on_browse: Callable[[], None],
        on_analyze: Callable[[], None],
        on_cancel: Callable[[], None],
        on_export_csv: Callable[[], None] | None,
        on_export_json: Callable[[], None] | None,
    ) -> None:
        self.header = ViewHeader(
            self,
            self._palette,
            title="Storage Analytics",
            subtitle="Read-only top-level analysis of logical file sizes (never moves or modifies files).",
            on_context_help=self._on_context_help,
        )
        self.header.pack(fill="x", pady=(0, 6))

        self._folder_card = CardFrame(self, self._palette, padding=8)
        self._folder_card.pack(fill="x", pady=(0, 6))

        row1 = ttk.Frame(self._folder_card.body, style="Surface.TFrame")
        row1.pack(fill="x")
        ttk.Label(row1, text="Folder:", style="Card.TLabel").pack(side="left", padx=(0, 6))
        self.folder_var = tk.StringVar(value=initial_folder or "")
        self.folder_entry = ttk.Entry(row1, textvariable=self.folder_var, state="readonly")
        self.folder_entry.pack(side="left", fill="x", expand=True, padx=(0, 6))
        self.browse_button = ttk.Button(
            row1, text="Browse...", style="Compact.TButton", command=on_browse
        )
        self.browse_button.pack(side="left", padx=(0, 5))
        self.open_folder_button = ttk.Button(
            row1,
            text="Open Folder",
            style="Compact.TButton",
            command=self._on_open_folder or (lambda: None),
            state="normal" if (initial_folder and self._on_open_folder is not None) else "disabled",
        )
        self.open_folder_button.pack(side="left")

        row2 = ttk.Frame(self._folder_card.body, style="Surface.TFrame")
        row2.pack(fill="x", pady=(6, 0))
        # Pack action buttons FIRST so they never shrink or clip at 900x620.
        self.cancel_button = ttk.Button(
            row2, text="Cancel", style="CompactDanger.TButton", command=on_cancel, state="disabled"
        )
        self.cancel_button.pack(side="right")
        self.analyze_button = ttk.Button(
            row2, text="Analyze", style="CompactAccent.TButton", command=on_analyze
        )
        self.analyze_button.pack(side="right", padx=(0, 5))
        self.export_json_button = ttk.Button(
            row2,
            text="Export JSON",
            style="Compact.TButton",
            command=on_export_json or (lambda: None),
            state="disabled",
        )
        self.export_json_button.pack(side="right", padx=(0, 5))
        self.export_csv_button = ttk.Button(
            row2,
            text="Export CSV",
            style="Compact.TButton",
            command=on_export_csv or (lambda: None),
            state="disabled",
        )
        self.export_csv_button.pack(side="right", padx=(0, 5))

        self.meta_var = tk.StringVar(value="Not scanned  •  Top-level logical size")
        ttk.Label(row2, textvariable=self.meta_var, style="CardMuted.TLabel").pack(
            side="left", fill="x", expand=True, padx=(0, 8)
        )

    def _build_stats(self) -> None:
        stats_frame = ttk.Frame(self, style="TFrame")
        stats_frame.pack(fill="x", pady=(0, 4))
        for col in range(4):
            stats_frame.columnconfigure(col, weight=1, uniform="analytics_stats")

        self.stat_total_size = StatCard(stats_frame, self._palette, "Total logical size", "0 B")
        self.stat_total_files = StatCard(stats_frame, self._palette, "Total files", "0")
        self.stat_largest = StatCard(stats_frame, self._palette, "Largest file", "0 B")
        self.stat_average = StatCard(stats_frame, self._palette, "Average file size", "0 B")
        self.stat_total_size.grid(row=0, column=0, sticky="ew", padx=(0, 4))
        self.stat_total_files.grid(row=0, column=1, sticky="ew", padx=2)
        self.stat_largest.grid(row=0, column=2, sticky="ew", padx=2)
        self.stat_average.grid(row=0, column=3, sticky="ew", padx=(4, 0))

        self.secondary_meta_var = tk.StringVar(
            value="Categories: 0  •  Exts: 0  •  Excluded: 0  •  Conflicts: 0  •  Unclassified: 0  •  Dirs: 0  •  Skipped: 0  •  Errors: 0"
        )
        self._secondary_meta_label = ttk.Label(
            self, textvariable=self.secondary_meta_var, style="StatLabel.TLabel"
        )
        self._secondary_meta_label.configure(background=self._palette.bg)
        self._secondary_meta_label.pack(anchor="w", pady=(0, 4))

    def _build_tabs(self) -> None:
        self.notebook = ttk.Notebook(self)
        self.notebook.pack(fill="both", expand=True)

        self._cards: list[CardFrame] = [self._folder_card]
        self._charts: list[HorizontalBarChart] = []

        # Tab 1: Overview
        self.overview_tab = ttk.Frame(self.notebook, style="TFrame", padding=6)
        self.notebook.add(self.overview_tab, text="Overview")
        self.overview_tab.columnconfigure(0, weight=1, uniform="ov_charts")
        self.overview_tab.columnconfigure(1, weight=1, uniform="ov_charts")
        self.overview_tab.rowconfigure(0, weight=1)
        self.overview_tab.rowconfigure(1, weight=1)

        ov_cat_card = CardFrame(self.overview_tab, self._palette, padding=4)
        ov_cat_card.grid(row=0, column=0, sticky="nsew", padx=(0, 4), pady=(0, 4))
        self.overview_cat_chart = HorizontalBarChart(
            ov_cat_card.body, self._palette, title="Storage by Category", height=150, max_bars=7
        )
        self.overview_cat_chart.pack(fill="both", expand=True)

        ov_age_card = CardFrame(self.overview_tab, self._palette, padding=4)
        ov_age_card.grid(row=0, column=1, sticky="nsew", padx=(4, 0), pady=(0, 4))
        self.overview_age_chart = HorizontalBarChart(
            ov_age_card.body, self._palette, title="File Age Distribution", height=150, max_bars=7
        )
        self.overview_age_chart.pack(fill="both", expand=True)

        ov_ext_card = CardFrame(self.overview_tab, self._palette, padding=4)
        ov_ext_card.grid(row=1, column=0, columnspan=2, sticky="nsew", pady=(4, 0))
        self.overview_ext_chart = HorizontalBarChart(
            ov_ext_card.body,
            self._palette,
            title="Top Extensions by Logical Size",
            height=145,
            max_bars=8,
        )
        self.overview_ext_chart.pack(fill="both", expand=True)

        self._cards.extend([ov_cat_card, ov_age_card, ov_ext_card])
        self._charts.extend(
            [self.overview_cat_chart, self.overview_age_chart, self.overview_ext_chart]
        )

        # Tab 2: Categories
        self.categories_tab = ttk.Frame(self.notebook, style="TFrame", padding=6)
        self.notebook.add(self.categories_tab, text="Categories")
        cat_chart_card = CardFrame(self.categories_tab, self._palette, padding=4)
        cat_chart_card.pack(fill="x", pady=(0, 6))
        self.cat_chart = HorizontalBarChart(
            cat_chart_card.body, self._palette, title="Category Logical Size Breakdown", height=160
        )
        self.cat_chart.pack(fill="x", expand=True)
        self._cards.append(cat_chart_card)
        self._charts.append(self.cat_chart)

        cat_table_wrap = ttk.Frame(self.categories_tab, style="TFrame")
        cat_table_wrap.pack(fill="both", expand=True)
        cat_cols = ("category", "files", "size", "size_pct", "count_pct")
        self.cat_tree = ttk.Treeview(
            cat_table_wrap, columns=cat_cols, show="headings", selectmode="browse"
        )
        self._cat_headings = {
            "category": "Category",
            "files": "Files",
            "size": "Total Size (Logical)",
            "size_pct": "% of Size",
            "count_pct": "% of Files",
        }
        cat_widths = {"category": 220, "files": 90, "size": 140, "size_pct": 100, "count_pct": 100}
        for col in cat_cols:
            anchor = "w" if col == "category" else "e"
            self.cat_tree.heading(
                col,
                text=self._cat_headings[col],
                anchor=anchor,
                command=lambda c=col: self.sort_categories_by(c),
            )
            self.cat_tree.column(col, width=cat_widths[col], anchor=anchor, minwidth=70)
        cat_scroll = ttk.Scrollbar(cat_table_wrap, orient="vertical", command=self.cat_tree.yview)
        self.cat_tree.configure(yscrollcommand=cat_scroll.set)
        self.cat_tree.pack(side="left", fill="both", expand=True)
        cat_scroll.pack(side="right", fill="y")

        # Tab 3: Extensions
        self.extensions_tab = ttk.Frame(self.notebook, style="TFrame", padding=6)
        self.notebook.add(self.extensions_tab, text="Extensions")
        ext_bar = ttk.Frame(self.extensions_tab, style="TFrame")
        ext_bar.pack(fill="x", pady=(0, 6))
        ttk.Label(ext_bar, text="Search:", style="TLabel").pack(side="left", padx=(0, 4))
        self.ext_search_var = tk.StringVar(value="")
        self.ext_search_entry = ttk.Entry(ext_bar, textvariable=self.ext_search_var)
        self.ext_search_entry.pack(side="left", fill="x", expand=True, padx=(0, 6))
        self._ext_search_trace_id: str | None = self.ext_search_var.trace_add(
            "write", lambda *_a: self._refresh_extensions_table()
        )
        self.bind("<Destroy>", self._cleanup_traces, add="+")
        ttk.Button(
            ext_bar, text="Clear", style="Compact.TButton", command=self.clear_extension_search
        ).pack(side="left")

        ext_chart_card = CardFrame(self.extensions_tab, self._palette, padding=4)
        ext_chart_card.pack(fill="x", pady=(0, 6))
        self.ext_chart = HorizontalBarChart(
            ext_chart_card.body, self._palette, title="Extension Logical Size Breakdown", height=155
        )
        self.ext_chart.pack(fill="x", expand=True)
        self._cards.append(ext_chart_card)
        self._charts.append(self.ext_chart)

        ext_table_wrap = ttk.Frame(self.extensions_tab, style="TFrame")
        ext_table_wrap.pack(fill="both", expand=True)
        ext_cols = ("extension", "files", "size", "size_pct")
        self.ext_tree = ttk.Treeview(
            ext_table_wrap, columns=ext_cols, show="headings", selectmode="browse"
        )
        self._ext_headings = {
            "extension": "Extension",
            "files": "Files",
            "size": "Total Size (Logical)",
            "size_pct": "% of Size",
        }
        ext_widths = {"extension": 200, "files": 90, "size": 150, "size_pct": 110}
        for col in ext_cols:
            anchor = "w" if col == "extension" else "e"
            self.ext_tree.heading(
                col,
                text=self._ext_headings[col],
                anchor=anchor,
                command=lambda c=col: self.sort_extensions_by(c),
            )
            self.ext_tree.column(col, width=ext_widths[col], anchor=anchor, minwidth=70)
        ext_scroll = ttk.Scrollbar(ext_table_wrap, orient="vertical", command=self.ext_tree.yview)
        self.ext_tree.configure(yscrollcommand=ext_scroll.set)
        self.ext_tree.pack(side="left", fill="both", expand=True)
        ext_scroll.pack(side="right", fill="y")

        # Tab 4: Largest Files (strictly read-only — no delete/move actions)
        self.largest_tab = ttk.Frame(self.notebook, style="TFrame", padding=6)
        self.notebook.add(self.largest_tab, text="Largest Files")
        lf_bar = ttk.Frame(self.largest_tab, style="TFrame")
        lf_bar.pack(fill="x", pady=(0, 6))
        ttk.Label(lf_bar, text="Search:", style="TLabel").pack(side="left", padx=(0, 4))
        self.lf_search_var = tk.StringVar(value="")
        self.lf_search_entry = ttk.Entry(lf_bar, textvariable=self.lf_search_var)
        self.lf_search_entry.pack(side="left", fill="x", expand=True, padx=(0, 6))
        self._lf_search_trace_id: str | None = self.lf_search_var.trace_add(
            "write", lambda *_a: self._refresh_largest_table()
        )

        ttk.Label(lf_bar, text="Category:", style="TLabel").pack(side="left", padx=(0, 4))
        self.lf_category_var = tk.StringVar(value="All")
        self.lf_category_combo = ttk.Combobox(
            lf_bar, textvariable=self.lf_category_var, values=("All",), state="readonly", width=13
        )
        self.lf_category_combo.pack(side="left", padx=(0, 6))
        self.lf_category_combo.bind(
            "<<ComboboxSelected>>", lambda _e: self._refresh_largest_table()
        )

        ttk.Label(lf_bar, text="Ext:", style="TLabel").pack(side="left", padx=(0, 4))
        self.lf_ext_var = tk.StringVar(value="All")
        self.lf_ext_combo = ttk.Combobox(
            lf_bar, textvariable=self.lf_ext_var, values=("All",), state="readonly", width=12
        )
        self.lf_ext_combo.pack(side="left", padx=(0, 6))
        self.lf_ext_combo.bind("<<ComboboxSelected>>", lambda _e: self._refresh_largest_table())

        ttk.Button(
            lf_bar, text="Clear", style="Compact.TButton", command=self.clear_largest_filters
        ).pack(side="left")

        lf_table_wrap = ttk.Frame(self.largest_tab, style="TFrame")
        lf_table_wrap.pack(fill="both", expand=True)
        lf_cols = ("name", "ext", "category", "size", "modified")
        self.largest_tree = ttk.Treeview(
            lf_table_wrap, columns=lf_cols, show="headings", selectmode="browse"
        )
        self._largest_headings = {
            "name": "File Name",
            "ext": "Extension",
            "category": "Category",
            "size": "Size (Logical)",
            "modified": "Modified Date",
        }
        lf_widths = {"name": 240, "ext": 95, "category": 120, "size": 115, "modified": 150}
        for col in lf_cols:
            anchor = "e" if col == "size" else "w"
            self.largest_tree.heading(
                col,
                text=self._largest_headings[col],
                anchor=anchor,
                command=lambda c=col: self.sort_largest_by(c),
            )
            self.largest_tree.column(col, width=lf_widths[col], anchor=anchor, minwidth=70)
        lf_scroll = ttk.Scrollbar(lf_table_wrap, orient="vertical", command=self.largest_tree.yview)
        self.largest_tree.configure(yscrollcommand=lf_scroll.set)
        self.largest_tree.pack(side="left", fill="both", expand=True)
        lf_scroll.pack(side="right", fill="y")

        # Tab 5: Age Distribution
        self.age_tab = ttk.Frame(self.notebook, style="TFrame", padding=6)
        self.notebook.add(self.age_tab, text="Age Distribution")
        age_chart_card = CardFrame(self.age_tab, self._palette, padding=4)
        age_chart_card.pack(fill="x", pady=(0, 6))
        self.age_chart = HorizontalBarChart(
            age_chart_card.body, self._palette, title="Modification Age Distribution", height=160
        )
        self.age_chart.pack(fill="x", expand=True)
        self._cards.append(age_chart_card)
        self._charts.append(self.age_chart)

        age_table_wrap = ttk.Frame(self.age_tab, style="TFrame")
        age_table_wrap.pack(fill="both", expand=True)
        age_cols = ("bucket", "files", "size", "size_pct", "count_pct")
        self.age_tree = ttk.Treeview(
            age_table_wrap, columns=age_cols, show="headings", selectmode="browse"
        )
        for col, heading, width, anchor in (
            ("bucket", "Age Bucket (Modified)", 210, "w"),
            ("files", "Files", 90, "e"),
            ("size", "Total Size (Logical)", 140, "e"),
            ("size_pct", "% of Size", 100, "e"),
            ("count_pct", "% of Files", 100, "e"),
        ):
            self.age_tree.heading(col, text=heading, anchor=anchor)
            self.age_tree.column(col, width=width, anchor=anchor, minwidth=70)
        age_scroll = ttk.Scrollbar(age_table_wrap, orient="vertical", command=self.age_tree.yview)
        self.age_tree.configure(yscrollcommand=age_scroll.set)
        self.age_tree.pack(side="left", fill="both", expand=True)
        age_scroll.pack(side="right", fill="y")

    def _cleanup_traces(self, event: tk.Event | None = None) -> None:
        """Remove registered StringVar write traces once when this view is destroyed."""
        if event is not None and event.widget is not self:
            return
        ext_trace = getattr(self, "_ext_search_trace_id", None)
        if ext_trace is not None:
            self._ext_search_trace_id = None
            with contextlib.suppress(tk.TclError):
                # Tcl may already have torn down the variable during root destruction.
                self.ext_search_var.trace_remove("write", ext_trace)
        lf_trace = getattr(self, "_lf_search_trace_id", None)
        if lf_trace is not None:
            self._lf_search_trace_id = None
            with contextlib.suppress(tk.TclError):
                self.lf_search_var.trace_remove("write", lf_trace)

    def destroy(self) -> None:
        """Destroy this view and break descendant ``.master`` reference cycles."""
        if getattr(self, "_widget_destroyed", False):
            self._cleanup_traces()
            return
        self._widget_destroyed = True
        self._cleanup_traces()
        descendants = snapshot_widget_subtree(self)
        try:
            super().destroy()
        finally:
            detach_destroyed_widget_tree(descendants)
            self.master = None  # type: ignore[assignment]

    # ================================================================
    # PUBLIC API
    # ================================================================

    @property
    def current_result(self) -> AnalyticsResult | None:
        return self._result

    def set_folder(self, folder: str | None) -> None:
        self.folder_var.set(folder or "")
        self.update_controls(
            busy=self._busy, has_folder=bool(folder), cancellable=self._cancellable
        )

    def show_banner(self, message: str, *, kind: str = "info") -> None:
        self.banner.set_message(message, kind=kind)
        if not self.banner.winfo_manager():
            self.banner.pack(fill="x", pady=(0, 6), before=self.notebook)

    def hide_banner(self) -> None:
        if self.banner.winfo_manager():
            self.banner.pack_forget()

    def show_empty_state(self, message: str, *, kind: str = "info") -> None:
        self._result = None
        self.stat_total_size.set_value("0 B")
        self.stat_total_files.set_value("0")
        self.stat_largest.set_value("0 B")
        self.stat_average.set_value("0 B")
        self.secondary_meta_var.set(
            "Categories: 0  •  Exts: 0  •  Excluded: 0  •  Conflicts: 0  •  Unclassified: 0  •  Dirs: 0  •  Skipped: 0  •  Errors: 0"
        )
        self.meta_var.set("Not scanned  •  Top-level logical size")
        for tree in (self.cat_tree, self.ext_tree, self.largest_tree, self.age_tree):
            tree.delete(*tree.get_children())
        chart_empty = "No data yet — click Analyze."
        for chart in self._charts:
            chart.set_data((), empty_message=chart_empty)
        self.show_banner(message, kind=kind)
        self.update_controls(
            busy=self._busy, has_folder=bool(self.folder_var.get()), cancellable=self._cancellable
        )

    def show_result(self, result: AnalyticsResult) -> None:
        self._result = result
        s = result.summary

        self.stat_total_size.set_value(format_bytes(s.total_logical_bytes))
        self.stat_total_files.set_value(f"{s.total_files:,}")
        self.stat_largest.set_value(format_bytes(s.largest_file_bytes))
        self.stat_average.set_value(format_bytes(int(round(s.average_file_bytes))))
        self.meta_var.set(format_analytics_status_meta(result))
        self.secondary_meta_var.set(
            f"Categories: {s.categories_count}  •  Exts: {s.extensions_count}  •  "
            f"Excluded: {s.excluded_files}  •  Conflicts: {s.conflict_files}  •  "
            f"Unclassified: {s.unclassified_files}  •  Dirs: {s.total_directories}  •  "
            f"Skipped: {s.skipped_entries}  •  Errors: {s.inaccessible_entries}"
        )

        if s.status is AnalyticsStatus.PARTIAL:
            self.show_banner(
                f"Partial scan: {s.inaccessible_entries} entry/entries could not be inspected. "
                f"Review warnings in the exported report.",
                kind="warning",
            )
        elif s.total_files == 0:
            self.show_banner(
                "No top-level regular files found in the selected folder.", kind="info"
            )
        elif result.warnings:
            self.show_banner(result.warnings[0], kind="warning")
        else:
            self.hide_banner()

        # Populate filter dropdowns from immutable result snapshot.
        self._suspend_queries = True
        try:
            cats = ["All", *sorted({item.category for item in result.largest_files})]
            exts = ["All", *sorted({item.extension for item in result.largest_files})]
            self.lf_category_combo.configure(values=cats)
            self.lf_ext_combo.configure(values=exts)
            if self.lf_category_var.get() not in cats:
                self.lf_category_var.set("All")
            if self.lf_ext_var.get() not in exts:
                self.lf_ext_var.set("All")
        finally:
            self._suspend_queries = False

        # Charts
        cat_chart_items = [
            (
                c.category,
                c.total_bytes,
                f"{format_bytes(c.total_bytes)} ({format_percentage(c.size_percentage)})",
            )
            for c in result.categories
        ]
        ext_chart_items = [
            (
                e.extension,
                e.total_bytes,
                f"{format_bytes(e.total_bytes)} ({format_percentage(e.size_percentage)})",
            )
            for e in result.extensions
        ]
        age_chart_items = [
            (a.bucket, a.total_bytes, f"{a.file_count:,} files ({format_bytes(a.total_bytes)})")
            for a in result.age_distribution
        ]

        empty_msg = "No top-level regular files found."
        self.overview_cat_chart.set_data(cat_chart_items, empty_message=empty_msg)
        self.cat_chart.set_data(cat_chart_items, empty_message=empty_msg)
        self.overview_ext_chart.set_data(ext_chart_items, empty_message=empty_msg)
        self.ext_chart.set_data(ext_chart_items, empty_message=empty_msg)
        self.overview_age_chart.set_data(age_chart_items, empty_message=empty_msg)
        self.age_chart.set_data(age_chart_items, empty_message=empty_msg)

        # Tables
        self._refresh_categories_table()
        self._refresh_extensions_table()
        self._refresh_largest_table()

        self.age_tree.delete(*self.age_tree.get_children())
        for bucket in result.age_distribution:
            self.age_tree.insert(
                "",
                "end",
                values=(
                    bucket.bucket,
                    f"{bucket.file_count:,}",
                    format_bytes(bucket.total_bytes),
                    format_percentage(bucket.size_percentage),
                    format_percentage(bucket.count_percentage),
                ),
            )

        self.update_controls(
            busy=self._busy, has_folder=bool(self.folder_var.get()), cancellable=self._cancellable
        )

    def update_controls(self, *, busy: bool, has_folder: bool, cancellable: bool) -> None:
        self._busy = busy
        self._cancellable = cancellable
        has_result = self._result is not None
        self.browse_button.configure(state="disabled" if busy else "normal")
        self.open_folder_button.configure(
            state="normal"
            if (has_folder and not busy and self._on_open_folder is not None)
            else "disabled"
        )
        self.analyze_button.configure(state="normal" if (has_folder and not busy) else "disabled")
        self.cancel_button.configure(state="normal" if (busy and cancellable) else "disabled")
        self.export_csv_button.configure(
            state="normal" if (has_result and not busy) else "disabled"
        )
        self.export_json_button.configure(
            state="normal" if (has_result and not busy) else "disabled"
        )

    def set_busy(self, busy: bool, *, cancellable: bool = False) -> None:
        self.update_controls(
            busy=busy, has_folder=bool(self.folder_var.get()), cancellable=cancellable
        )

    def sort_categories_by(self, column: str) -> None:
        if self._cat_sort_col == column:
            self._cat_sort_desc = not self._cat_sort_desc
        else:
            self._cat_sort_col = column
            self._cat_sort_desc = column != "category"
        self._update_heading_arrows(
            self.cat_tree, self._cat_headings, self._cat_sort_col, self._cat_sort_desc
        )
        self._refresh_categories_table()

    def sort_extensions_by(self, column: str) -> None:
        if self._ext_sort_col == column:
            self._ext_sort_desc = not self._ext_sort_desc
        else:
            self._ext_sort_col = column
            self._ext_sort_desc = column != "extension"
        self._update_heading_arrows(
            self.ext_tree, self._ext_headings, self._ext_sort_col, self._ext_sort_desc
        )
        self._refresh_extensions_table()

    def sort_largest_by(self, column: str) -> None:
        if self._largest_sort_col == column:
            self._largest_sort_desc = not self._largest_sort_desc
        else:
            self._largest_sort_col = column
            self._largest_sort_desc = column in ("size", "modified")
        self._update_heading_arrows(
            self.largest_tree,
            self._largest_headings,
            self._largest_sort_col,
            self._largest_sort_desc,
        )
        self._refresh_largest_table()

    def clear_extension_search(self) -> None:
        self.ext_search_var.set("")

    def clear_largest_filters(self) -> None:
        self._suspend_queries = True
        try:
            self.lf_search_var.set("")
            self.lf_category_var.set("All")
            self.lf_ext_var.set("All")
        finally:
            self._suspend_queries = False
        self._refresh_largest_table()

    def _update_heading_arrows(
        self,
        tree: ttk.Treeview,
        headings: dict[str, str],
        active_col: str | None,
        descending: bool,
    ) -> None:
        arrow = " \u25bc" if descending else " \u25b2"
        for col, base in headings.items():
            tree.heading(col, text=f"{base}{arrow}" if col == active_col else base)

    def _refresh_categories_table(self) -> None:
        self.cat_tree.delete(*self.cat_tree.get_children())
        if self._result is None:
            return
        rows = filter_and_sort_analytics_categories(
            self._result.categories,
            sort_column=self._cat_sort_col,
            sort_descending=self._cat_sort_desc,
        )
        for cat in rows:
            self.cat_tree.insert(
                "",
                "end",
                values=(
                    cat.category,
                    f"{cat.file_count:,}",
                    format_bytes(cat.total_bytes),
                    format_percentage(cat.size_percentage),
                    format_percentage(cat.count_percentage),
                ),
            )

    def _refresh_extensions_table(self) -> None:
        self.ext_tree.delete(*self.ext_tree.get_children())
        if self._result is None:
            return
        rows = filter_and_sort_analytics_extensions(
            self._result.extensions,
            search_query=self.ext_search_var.get(),
            sort_column=self._ext_sort_col,
            sort_descending=self._ext_sort_desc,
        )
        for ext in rows:
            self.ext_tree.insert(
                "",
                "end",
                values=(
                    ext.extension,
                    f"{ext.file_count:,}",
                    format_bytes(ext.total_bytes),
                    format_percentage(ext.size_percentage),
                ),
            )

    def _refresh_largest_table(self) -> None:
        if self._suspend_queries:
            return
        self.largest_tree.delete(*self.largest_tree.get_children())
        if self._result is None:
            return
        cat_val = self.lf_category_var.get()
        ext_val = self.lf_ext_var.get()
        rows = filter_and_sort_analytics_largest_files(
            self._result.largest_files,
            search_query=self.lf_search_var.get(),
            category_filter="all" if cat_val == "All" else cat_val,
            extension_filter="all" if ext_val == "All" else ext_val,
            sort_column=self._largest_sort_col,
            sort_descending=self._largest_sort_desc,
        )
        for item in rows:
            modified = (
                format_timestamp(item.modified_timestamp_iso)
                if item.modified_timestamp_iso
                else "Unknown date"
            )
            self.largest_tree.insert(
                "",
                "end",
                values=(
                    item.filename,
                    item.extension,
                    item.category,
                    format_bytes(item.size_bytes),
                    modified,
                ),
            )

    def set_animation_manager(self, animation: AnimationManager | None) -> None:
        for chart in self._charts:
            chart.set_animation_manager(animation)

    def apply_palette(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.header.apply_palette(palette)
        self._secondary_meta_label.configure(background=palette.bg)
        for card in self._cards:
            card.apply_palette(palette)
        for stat in (
            self.stat_total_size,
            self.stat_total_files,
            self.stat_largest,
            self.stat_average,
        ):
            stat.apply_palette(palette)
        self.banner.apply_palette(palette)
        for chart in self._charts:
            chart.apply_palette(palette)


__all__ = ["AnalyticsView", "HorizontalBarChart"]
