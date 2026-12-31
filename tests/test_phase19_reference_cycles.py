"""Phase 19 regression tests: deterministic widget-tree cycle breaking across all 5 views."""

from __future__ import annotations

import contextlib
import gc
import tkinter as tk
import unittest
import weakref
from unittest.mock import patch

from src.core.models import DuplicateStrategy
from src.presentation.theme import DARK_PALETTE, LIGHT_PALETTE, apply_ttk_theme
from src.presentation.views.analytics_view import AnalyticsView
from src.presentation.views.duplicates_view import DuplicatesView
from src.presentation.views.help_view import HelpView
from src.presentation.views.history_view import HistoryView
from src.presentation.views.organize_view import OrganizeView
from src.presentation.widgets import (
    ViewHeader,
    detach_destroyed_widget_tree,
    snapshot_widget_subtree,
)


def _noop(*_args: object, **_kwargs: object) -> None:
    return None


def _build_view(name: str, root: tk.Misc, *, on_help: object = _noop) -> tk.Widget:
    if name == "analytics":
        return AnalyticsView(
            root,
            DARK_PALETTE,
            on_browse=_noop,
            on_analyze=_noop,
            on_cancel=_noop,
            on_context_help=on_help,  # type: ignore[arg-type]
        )
    if name == "duplicates":
        return DuplicatesView(
            root,
            DARK_PALETTE,
            platform_undo_supported=True,
            on_browse=_noop,
            on_scan=_noop,
            on_cancel=_noop,
            on_context_help=on_help,  # type: ignore[arg-type]
        )
    if name == "help":
        return HelpView(
            root,
            DARK_PALETTE,
            on_navigate=_noop,
            on_context_help=on_help,  # type: ignore[arg-type]
        )
    if name == "history":
        return HistoryView(
            root,
            DARK_PALETTE,
            platform_undo_supported=True,
            on_refresh=_noop,
            on_details=_noop,
            on_undo=_noop,
            on_context_help=on_help,  # type: ignore[arg-type]
        )
    if name == "organize":
        return OrganizeView(
            root,
            DARK_PALETTE,
            initial_folder=None,
            initial_strategy=DuplicateStrategy.RENAME,
            on_browse=_noop,
            on_refresh=_noop,
            on_dry_run=_noop,
            on_organize=_noop,
            on_cancel=_noop,
            on_strategy_change=_noop,
            on_context_help=on_help,  # type: ignore[arg-type]
        )
    raise ValueError(f"Unknown view: {name}")


def _trace_specs(view: tk.Widget, name: str) -> tuple[tuple[tk.StringVar, str, str], ...]:
    if name == "analytics":
        assert isinstance(view, AnalyticsView)
        return (
            (view.ext_search_var, "_ext_search_trace_id", "_refresh_extensions_table"),
            (view.lf_search_var, "_lf_search_trace_id", "_refresh_largest_table"),
        )
    if name == "duplicates":
        assert isinstance(view, DuplicatesView)
        return ((view.search_var, "_search_trace_id", "_apply_filters"),)
    if name == "help":
        assert isinstance(view, HelpView)
        return ((view.search_var, "_search_trace_id", "_apply_filter"),)
    if name == "history":
        assert isinstance(view, HistoryView)
        return ((view.search_var, "_search_trace_id", "_populate_tree"),)
    if name == "organize":
        assert isinstance(view, OrganizeView)
        return ((view.search_var, "_search_trace_id", "_populate_tree"),)
    raise ValueError(f"Unknown view: {name}")


class TestPhase19ReferenceCycles(unittest.TestCase):
    """Verify views and roots are immediately collectible with gc.disable() after destroy()."""

    _VIEW_NAMES = ("help", "analytics", "duplicates", "history", "organize")

    def _new_root(self) -> tk.Tk:
        try:
            root = tk.Tk()
            root.withdraw()
        except tk.TclError as exc:
            self.skipTest(f"Tk unavailable: {exc}")
        apply_ttk_theme(root, DARK_PALETTE)
        return root

    def test_all_five_views_freed_without_gc_and_header_detached(self) -> None:
        for name in self._VIEW_NAMES:
            with self.subTest(view=name):
                gc.collect()
                gc.disable()
                try:
                    help_clicks: list[str] = []

                    def _cycle(
                        vname: str = name,
                        hc: list[str] = help_clicks,
                    ) -> tuple[
                        weakref.ref[object],
                        weakref.ref[object],
                        weakref.ref[object],
                        bool,
                        bool,
                        int,
                    ]:
                        root = self._new_root()
                        view = _build_view(
                            vname,
                            root,
                            on_help=lambda nm=vname, clicks=hc: clicks.append(nm),
                        )
                        view.pack()
                        root.update_idletasks()

                        header = view.header  # type: ignore[attr-defined]
                        self.assertIsInstance(header, ViewHeader)
                        owner_alive = header.master is view
                        header.apply_palette(LIGHT_PALETTE)
                        if header.help_button is not None:
                            header.help_button.invoke()

                        wr_view = weakref.ref(view)
                        wr_header = weakref.ref(header)
                        wr_root = weakref.ref(root)
                        descendants = snapshot_widget_subtree(view)
                        self.assertGreater(len(descendants), 0)

                        # Repeated destroy() must be safe and idempotent.
                        view.destroy()
                        view.destroy()
                        header_detached = header.master is None and all(
                            w.master is None for w in descendants
                        )
                        root.destroy()
                        return (
                            wr_view,
                            wr_header,
                            wr_root,
                            owner_alive,
                            header_detached,
                            len(descendants),
                        )

                    wr_view, wr_header, wr_root, owner_alive, header_detached, desc_count = _cycle()
                    self.assertTrue(owner_alive, f"{name} header owner mismatch before destroy")
                    self.assertTrue(header_detached, f"{name} descendants still hold master refs")
                    self.assertGreater(desc_count, 0)
                    self.assertEqual(help_clicks, [name])

                    # Primary Phase 19 acceptance criterion: ZERO cyclic GC required!
                    self.assertIsNone(wr_view(), f"{name} view retained without gc.collect()")
                    self.assertIsNone(
                        wr_header(), f"{name} ViewHeader retained without gc.collect()"
                    )
                    self.assertIsNone(wr_root(), f"{name} Tk root retained without gc.collect()")
                finally:
                    gc.collect()
                    gc.enable()

    def test_unrelated_traces_preserved_and_view_callbacks_silent_after_destroy(self) -> None:
        root = self._new_root()
        try:
            for name in self._VIEW_NAMES:
                with self.subTest(view=name):
                    view = _build_view(name, root)
                    view.pack()
                    root.update_idletasks()
                    specs = _trace_specs(view, name)
                    caller_hits: list[str] = []
                    caller_ids: list[tuple[tk.StringVar, str]] = []
                    mocks = []
                    for var, _attr, handler_name in specs:
                        cid = var.trace_add(
                            "write",
                            lambda *_a, nm=handler_name, ch=caller_hits: ch.append(nm),
                        )
                        caller_ids.append((var, cid))
                        mocks.append(patch.object(view, handler_name).start())
                    try:
                        view.destroy()
                        view.destroy()
                        for var, attr, _h in _trace_specs(view, name):
                            self.assertIsNone(getattr(view, attr))
                            var.set("after-destroy")
                        self.assertEqual(len(caller_hits), len(specs))
                        for m in mocks:
                            self.assertEqual(m.call_count, 0)
                        for var, cid in caller_ids:
                            self.assertIn((("write",), cid), var.trace_info())
                            var.trace_remove("write", cid)
                    finally:
                        patch.stopall()
        finally:
            with contextlib.suppress(tk.TclError):
                root.destroy()

    def test_organize_tooltip_released_and_update_controls_safe_post_destroy(self) -> None:
        root = self._new_root()
        try:
            ov = OrganizeView(
                root,
                DARK_PALETTE,
                initial_folder=None,
                initial_strategy=DuplicateStrategy.RENAME,
                on_browse=_noop,
                on_refresh=_noop,
                on_dry_run=_noop,
                on_organize=_noop,
                on_cancel=_noop,
                on_strategy_change=_noop,
            )
            ov.pack()
            root.update_idletasks()
            self.assertIsNotNone(ov._organize_tooltip)
            wr_tip = weakref.ref(ov._organize_tooltip)  # type: ignore[arg-type]
            ov.search_var.set("invoice")
            self.assertEqual(ov.search_var.get(), "invoice")
            ov.destroy()
            self.assertIsNone(ov._organize_tooltip)
            self.assertIsNone(wr_tip())
        finally:
            with contextlib.suppress(tk.TclError):
                root.destroy()

    def test_help_view_navigation_and_search_before_destroy(self) -> None:
        root = self._new_root()
        try:
            hv = HelpView(root, DARK_PALETTE, on_navigate=_noop)
            hv.pack()
            root.update_idletasks()
            first_id = hv.current_article_id
            total = len(hv._list_ids)
            hv.search_var.set("quarantine")
            self.assertGreater(len(hv._list_ids), 0)
            target = hv._list_ids[0]
            if target != first_id:
                self.assertTrue(hv.show_article(target))
                hv.go_back()
                self.assertEqual(hv.current_article_id, first_id)
                hv.go_forward()
                self.assertEqual(hv.current_article_id, target)
            hv.clear_search()
            self.assertEqual(len(hv._list_ids), total)
            hv.destroy()
            self.assertIsNone(hv.header.master)
        finally:
            with contextlib.suppress(tk.TclError):
                root.destroy()

    def test_partial_init_analytics_destroy_detaches_safely(self) -> None:
        from src.presentation.views import analytics_view as analytics_mod

        root = self._new_root()
        real_chart = analytics_mod.HorizontalBarChart
        captured: list[AnalyticsView] = []
        calls = 0

        def _boom(*args: object, **kwargs: object):
            nonlocal calls
            calls += 1
            if calls == 5:
                frame = args[0]
                if isinstance(frame, tk.Widget):
                    node: tk.Misc | None = frame
                    while node is not None and not isinstance(node, AnalyticsView):
                        node = getattr(node, "master", None)
                    if isinstance(node, AnalyticsView):
                        captured.append(node)
                raise RuntimeError("boom partial init")
            return real_chart(*args, **kwargs)

        try:
            with (
                patch.object(analytics_mod, "HorizontalBarChart", side_effect=_boom),
                self.assertRaisesRegex(RuntimeError, "boom partial init"),
            ):
                AnalyticsView(
                    root, DARK_PALETTE, on_browse=_noop, on_analyze=_noop, on_cancel=_noop
                )
            self.assertEqual(len(captured), 1)
            pv = captured[0]
            self.assertFalse(hasattr(pv, "_lf_search_trace_id"))
            pv.destroy()
            pv.destroy()
            self.assertIsNone(pv._ext_search_trace_id)
            self.assertIsNone(pv.header.master)
        finally:
            with contextlib.suppress(tk.TclError):
                root.destroy()

    def test_detach_helpers_handle_empty_and_partial_objects(self) -> None:
        class _Dummy:
            pass

        dummy = _Dummy()
        self.assertEqual(snapshot_widget_subtree(dummy), [])  # type: ignore[arg-type]
        detach_destroyed_widget_tree([])


if __name__ == "__main__":
    unittest.main()
