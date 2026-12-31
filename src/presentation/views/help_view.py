"""Searchable, categorized Help & Learn center with Back/Forward navigation."""

from __future__ import annotations

import contextlib
import tkinter as tk
from collections.abc import Callable
from tkinter import ttk

if __package__ and __package__.count(".") >= 2:
    from ..help_content import (
        HELP_ARTICLES,
        HELP_CATEGORIES,
        HelpArticle,
        get_article,
        search_articles,
    )
    from ..theme import ThemePalette, get_mono_font, get_ui_font
    from ..widgets import (
        CardFrame,
        ViewHeader,
        detach_destroyed_widget_tree,
        snapshot_widget_subtree,
    )
else:
    from presentation.help_content import (
        HELP_ARTICLES,
        HELP_CATEGORIES,
        HelpArticle,
        get_article,
        search_articles,
    )
    from presentation.theme import ThemePalette, get_mono_font, get_ui_font
    from presentation.widgets import (
        CardFrame,
        ViewHeader,
        detach_destroyed_widget_tree,
        snapshot_widget_subtree,
    )


class HelpView(ttk.Frame):
    """Complete offline beginner-friendly Help & Learn Center."""

    def __init__(
        self,
        master: tk.Misc,
        palette: ThemePalette,
        *,
        on_navigate: Callable[[str], None],
        on_context_help: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(master, style="TFrame")
        self._palette = palette
        self._on_navigate = on_navigate
        self._nav_history: list[str] = []
        self._nav_index: int = -1
        self._current_article: HelpArticle = HELP_ARTICLES[0]
        self._filtered: list[HelpArticle] = list(HELP_ARTICLES)
        self._list_ids: list[str] = []

        self.header = ViewHeader(
            self,
            palette,
            title="Help & Learn",
            subtitle="Everything explained in plain language — searchable and 100% offline.",
            on_context_help=on_context_help,
        )
        self.header.pack(fill="x", pady=(0, 10))

        # Search + Category Filter Strip
        search_card = CardFrame(self, palette, padding=10)
        search_card.pack(fill="x", pady=(0, 10))
        self._search_card = search_card

        srow = tk.Frame(search_card.body, bg=palette.surface)
        srow.pack(fill="x")
        self._srow = srow
        ttk.Label(srow, text="Search:", style="Card.TLabel").pack(side="left", padx=(0, 8))
        self.search_var = tk.StringVar(value="")
        self.search_entry = ttk.Entry(srow, textvariable=self.search_var)
        self.search_entry.pack(side="left", fill="x", expand=True, padx=(0, 10))
        self._search_trace_id: str | None = self.search_var.trace_add(
            "write", lambda *_a: self._apply_filter()
        )
        self.bind("<Destroy>", self._cleanup_traces, add="+")

        ttk.Label(srow, text="Topic:", style="Card.TLabel").pack(side="left", padx=(0, 6))
        self.category_var = tk.StringVar(value="All Topics")
        self.category_combo = ttk.Combobox(
            srow,
            textvariable=self.category_var,
            state="readonly",
            width=19,
            values=("All Topics", *HELP_CATEGORIES),
        )
        self.category_combo.pack(side="left", padx=(0, 8))
        self.category_combo.bind("<<ComboboxSelected>>", lambda _e: self._apply_filter())

        self.clear_button = ttk.Button(
            srow, text="Clear", style="Compact.TButton", command=self.clear_search
        )
        self.clear_button.pack(side="left")

        # Main 2-pane split: Left article list | Right article reader
        split = tk.Frame(self, bg=palette.bg)
        split.pack(fill="both", expand=True)
        split.columnconfigure(0, weight=0)
        split.columnconfigure(1, weight=1)
        split.rowconfigure(0, weight=1)
        self._split = split

        # Left rail
        self._list_card = CardFrame(split, palette, padding=8)
        self._list_card.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        self._count_var = tk.StringVar(value=f"{len(HELP_ARTICLES)} articles")
        ttk.Label(
            self._list_card.body, textvariable=self._count_var, style="CardMuted.TLabel"
        ).pack(anchor="w", padx=4, pady=(0, 4))

        list_wrap = tk.Frame(self._list_card.body, bg=palette.surface)
        list_wrap.pack(fill="both", expand=True)
        self._list_wrap = list_wrap
        self.article_listbox = tk.Listbox(
            list_wrap,
            width=44,
            activestyle="none",
            selectmode="browse",
            bd=0,
            highlightthickness=0,
            exportselection=False,
            font=(get_ui_font(), 9),
        )
        l_scroll = ttk.Scrollbar(list_wrap, orient="vertical", command=self.article_listbox.yview)
        self.article_listbox.configure(yscrollcommand=l_scroll.set)
        self.article_listbox.pack(side="left", fill="both", expand=True)
        l_scroll.pack(side="right", fill="y")
        self.article_listbox.bind("<<ListboxSelect>>", self._on_listbox_select)

        # Right reader
        self._reader_card = CardFrame(split, palette, padding=14)
        self._reader_card.grid(row=0, column=1, sticky="nsew")

        nav_row = tk.Frame(self._reader_card.body, bg=palette.surface)
        nav_row.pack(fill="x", pady=(0, 8))
        self._nav_row = nav_row
        self.back_button = ttk.Button(
            nav_row, text="\u2190 Back", style="Compact.TButton", command=self.go_back
        )
        self.back_button.pack(side="left")
        self.forward_button = ttk.Button(
            nav_row, text="Forward \u2192", style="Compact.TButton", command=self.go_forward
        )
        self.forward_button.pack(side="left", padx=(6, 12))
        self._breadcrumb_var = tk.StringVar(value="")
        ttk.Label(nav_row, textvariable=self._breadcrumb_var, style="Pill.TLabel").pack(side="left")
        self.action_button = ttk.Button(
            nav_row,
            text="",
            style="CompactAccent.TButton",
            command=self._invoke_article_action,
        )

        text_wrap = tk.Frame(self._reader_card.body, bg=palette.surface)
        text_wrap.pack(fill="both", expand=True)
        self._text_wrap = text_wrap
        self.reader = tk.Text(
            text_wrap,
            wrap="word",
            bd=0,
            highlightthickness=0,
            padx=6,
            pady=6,
            spacing3=4,
            cursor="arrow",
            font=(get_ui_font(), 10),
            state="disabled",
        )
        r_scroll = ttk.Scrollbar(text_wrap, orient="vertical", command=self.reader.yview)
        self.reader.configure(yscrollcommand=r_scroll.set)
        self.reader.pack(side="left", fill="both", expand=True)
        r_scroll.pack(side="right", fill="y")

        # Related articles bar at bottom
        self._related_bar = tk.Frame(self._reader_card.body, bg=palette.surface)
        self._related_bar.pack(fill="x", pady=(8, 0))

        self.apply_palette(palette)
        self._apply_filter()
        self.show_article(HELP_ARTICLES[0].article_id)

    def _cleanup_traces(self, event: tk.Event | None = None) -> None:
        """Remove the search StringVar write trace once when this view is destroyed."""
        if event is not None and event.widget is not self:
            return
        if self._search_trace_id is not None:
            trace_id = self._search_trace_id
            self._search_trace_id = None
            with contextlib.suppress(tk.TclError):
                # Tcl may already have torn down the variable during root destruction.
                self.search_var.trace_remove("write", trace_id)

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

    @property
    def current_article_id(self) -> str:
        return self._current_article.article_id

    def clear_search(self) -> None:
        self.search_var.set("")
        self.category_var.set("All Topics")
        self._apply_filter()

    def _apply_filter(self) -> None:
        query = self.search_var.get()
        cat = self.category_var.get()
        self._filtered = search_articles(query, category=cat)
        self.article_listbox.delete(0, "end")
        self._list_ids.clear()
        for article in self._filtered:
            self.article_listbox.insert("end", f"  {article.title}")
            self._list_ids.append(article.article_id)
        self._count_var.set(f"{len(self._filtered)} article(s)")
        # Highlight current if still in list
        if self._current_article.article_id in self._list_ids:
            idx = self._list_ids.index(self._current_article.article_id)
            self.article_listbox.selection_clear(0, "end")
            self.article_listbox.selection_set(idx)
            self.article_listbox.see(idx)

    def _on_listbox_select(self, _event: tk.Event | None = None) -> None:
        sel = self.article_listbox.curselection()
        if not sel:
            return
        idx = sel[0]
        if 0 <= idx < len(self._list_ids):
            self.show_article(self._list_ids[idx])

    def show_article(self, article_id: str, *, push_history: bool = True) -> bool:
        article = get_article(article_id)
        if article is None:
            return False
        self._current_article = article
        if push_history:
            current_hist_id = (
                self._nav_history[self._nav_index]
                if 0 <= self._nav_index < len(self._nav_history)
                else None
            )
            if article.article_id != current_hist_id:
                if self._nav_index < len(self._nav_history) - 1:
                    self._nav_history = self._nav_history[: self._nav_index + 1]
                self._nav_history.append(article.article_id)
                self._nav_index = len(self._nav_history) - 1
        self._sync_nav_buttons()
        self._render_article(article)
        if article.article_id in self._list_ids:
            idx = self._list_ids.index(article.article_id)
            self.article_listbox.selection_clear(0, "end")
            self.article_listbox.selection_set(idx)
            self.article_listbox.see(idx)
        return True

    def go_back(self) -> None:
        if self._nav_index > 0:
            self._nav_index -= 1
            self.show_article(self._nav_history[self._nav_index], push_history=False)

    def go_forward(self) -> None:
        if self._nav_index < len(self._nav_history) - 1:
            self._nav_index += 1
            self.show_article(self._nav_history[self._nav_index], push_history=False)

    def _sync_nav_buttons(self) -> None:
        self.back_button.configure(state="normal" if self._nav_index > 0 else "disabled")
        self.forward_button.configure(
            state="normal" if self._nav_index < len(self._nav_history) - 1 else "disabled"
        )

    def _invoke_article_action(self) -> None:
        if self._current_article.action_view:
            self._on_navigate(self._current_article.action_view)

    def _configure_reader_tags(self, p: ThemePalette) -> None:
        ui = get_ui_font()
        mono = get_mono_font()
        self.reader.tag_configure(
            "title", font=(ui, 15, "bold"), foreground=p.text, spacing1=2, spacing3=4
        )
        self.reader.tag_configure("summary", font=(ui, 10), foreground=p.text_muted, spacing3=10)
        self.reader.tag_configure(
            "h2", font=(ui, 11, "bold"), foreground=p.text, spacing1=8, spacing3=3
        )
        self.reader.tag_configure("body", font=(ui, 10), foreground=p.text_secondary, spacing3=6)
        self.reader.tag_configure(
            "item", font=(ui, 10), foreground=p.text_secondary, lmargin1=14, lmargin2=26, spacing3=4
        )
        self.reader.tag_configure(
            "term_title", font=(ui, 10, "bold"), foreground=p.accent, spacing1=6, spacing3=1
        )
        self.reader.tag_configure(
            "term_body",
            font=(ui, 9),
            foreground=p.text_secondary,
            lmargin1=12,
            lmargin2=12,
            spacing3=5,
        )
        self.reader.tag_configure(
            "code",
            font=(mono, 9),
            foreground=p.text,
            background=p.surface_alt,
            lmargin1=12,
            lmargin2=12,
            rmargin=12,
            spacing1=4,
            spacing3=6,
        )
        self.reader.tag_configure(
            "callout_info",
            font=(ui, 9),
            foreground=p.text,
            background=p.info_bg,
            lmargin1=12,
            lmargin2=12,
            rmargin=12,
            spacing1=4,
            spacing3=6,
        )
        self.reader.tag_configure(
            "callout_success",
            font=(ui, 9),
            foreground=p.text,
            background=p.success_bg,
            lmargin1=12,
            lmargin2=12,
            rmargin=12,
            spacing1=4,
            spacing3=6,
        )
        self.reader.tag_configure(
            "callout_warning",
            font=(ui, 9),
            foreground=p.text,
            background=p.warning_bg,
            lmargin1=12,
            lmargin2=12,
            rmargin=12,
            spacing1=4,
            spacing3=6,
        )

    def _render_article(self, article: HelpArticle) -> None:
        self._breadcrumb_var.set(article.category.upper())
        if article.action_label and article.action_view:
            self.action_button.configure(text=f"{article.action_label} \u2192")
            self.action_button.pack(side="right")
        else:
            self.action_button.pack_forget()

        self.reader.configure(state="normal")
        self.reader.delete("1.0", "end")
        self._configure_reader_tags(self._palette)

        self.reader.insert("end", f"{article.title}\n", "title")
        self.reader.insert("end", f"{article.summary}\n", "summary")
        for block in article.blocks:
            if block.kind == "h2":
                self.reader.insert("end", f"{block.content}\n", "h2")
            elif block.kind == "p":
                self.reader.insert("end", f"{block.content}\n", "body")
            elif block.kind == "bullets":
                for line in block.content:
                    self.reader.insert("end", f"\u2022  {line}\n", "item")
            elif block.kind == "steps":
                for idx, line in enumerate(block.content, start=1):
                    self.reader.insert("end", f"{idx}.  {line}\n", "item")
            elif block.kind == "callout":
                tag = (
                    f"callout_{block.tone}"
                    if block.tone in ("info", "success", "warning")
                    else "callout_info"
                )
                header = f"{block.title}: " if block.title else ""
                self.reader.insert("end", f"  {header}{block.content}  \n", tag)
            elif block.kind in ("code", "diagram"):
                self.reader.insert("end", f"{block.content}\n", "code")
            elif block.kind == "term":
                self.reader.insert("end", f"{block.title}\n", "term_title")
                self.reader.insert("end", f"{block.content}\n", "term_body")
        self.reader.yview_moveto(0.0)
        self.reader.configure(state="disabled")

        # Related links
        for child in self._related_bar.winfo_children():
            child.destroy()
        related_articles = [a for rid in article.related if (a := get_article(rid)) is not None]
        if related_articles:
            ttk.Label(self._related_bar, text="Related:", style="CardMuted.TLabel").pack(
                side="left", padx=(0, 8)
            )
            for rel in related_articles:
                ttk.Button(
                    self._related_bar,
                    text=rel.title,
                    style="Compact.TButton",
                    command=lambda aid=rel.article_id: self.show_article(aid),
                ).pack(side="left", padx=(0, 6))

    def apply_palette(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.header.apply_palette(palette)
        self._search_card.apply_palette(palette)
        self._srow.configure(bg=palette.surface)
        self._split.configure(bg=palette.bg)
        self._list_card.apply_palette(palette)
        self._list_wrap.configure(bg=palette.surface)
        self.article_listbox.configure(
            bg=palette.surface,
            fg=palette.text_secondary,
            selectbackground=palette.sidebar_active,
            selectforeground=palette.accent,
        )
        self._reader_card.apply_palette(palette)
        self._nav_row.configure(bg=palette.surface)
        self._text_wrap.configure(bg=palette.surface)
        self.reader.configure(bg=palette.surface, fg=palette.text)
        self._related_bar.configure(bg=palette.surface)
        y_top = self.reader.yview()[0]
        self._render_article(self._current_article)
        self.reader.yview_moveto(y_top)


__all__ = ["HelpView"]
