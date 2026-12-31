"""Phase 12 regression tests: StringVar trace cleanup and view/app lifecycle retention."""

from __future__ import annotations

import contextlib
import gc
import tempfile
import tkinter as tk
import unittest
import weakref
from pathlib import Path
from unittest.mock import patch

from src.core.analytics import (
    AnalyticsResult,
    AnalyticsStatus,
    CategoryBreakdown,
    ExtensionBreakdown,
    LargestFileEntry,
    StorageSummary,
)
from src.core.duplicates import (
    DuplicateFileEntry,
    DuplicateGroup,
    DuplicateScanResult,
    DuplicateScanStatus,
)
from src.core.models import (
    DuplicateStrategy,
    FileItem,
    FolderIdentity,
    OrganizationPlan,
    PlanEntry,
    PlanStatus,
    SourceIdentity,
)
from src.presentation.app import FileOrganizerV2App, build_startup_context
from src.presentation.theme import DARK_PALETTE, apply_ttk_theme
from src.presentation.views.analytics_view import AnalyticsView
from src.presentation.views.duplicates_view import DuplicatesView
from src.presentation.views.help_view import HelpView
from src.presentation.views.history_view import HistoryView
from src.presentation.views.organize_view import OrganizeView
from src.services.history_service import (
    HistoryOperationStatus,
    MovedFileRecord,
    OperationRecord,
    UndoStatus,
)


def _noop(*_args: object, **_kwargs: object) -> None:
    return None


def _build_view(name: str, root: tk.Misc) -> tk.Widget:
    if name == "analytics":
        return AnalyticsView(root, DARK_PALETTE, on_browse=_noop, on_analyze=_noop, on_cancel=_noop)
    if name == "duplicates":
        return DuplicatesView(
            root,
            DARK_PALETTE,
            platform_undo_supported=True,
            on_browse=_noop,
            on_scan=_noop,
            on_cancel=_noop,
        )
    if name == "help":
        return HelpView(root, DARK_PALETTE, on_navigate=_noop)
    if name == "history":
        return HistoryView(
            root,
            DARK_PALETTE,
            platform_undo_supported=True,
            on_refresh=_noop,
            on_details=_noop,
            on_undo=_noop,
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
        )
    raise ValueError(f"Unknown view: {name}")


def _view_trace_specs(view: tk.Widget, name: str) -> tuple[tuple[tk.StringVar, str, str], ...]:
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


class TestPhase12TraceLifecycle(unittest.TestCase):
    """Verify registration, idempotent removal, functional integrity, and GC collection."""

    _VIEW_NAMES = ("analytics", "duplicates", "help", "history", "organize")

    def _new_root(self) -> tk.Tk:
        try:
            root = tk.Tk()
            root.withdraw()
        except tk.TclError as exc:
            self.skipTest(f"Tk unavailable: {exc}")
        apply_ttk_theme(root, DARK_PALETTE)
        return root

    def test_traces_registered_cleaned_on_destroy_and_preserve_unrelated_traces(self) -> None:
        root = self._new_root()
        try:
            for name in self._VIEW_NAMES:
                with self.subTest(view=name):
                    view = _build_view(name, root)
                    view.pack()
                    root.update_idletasks()

                    specs = _view_trace_specs(view, name)
                    unrelated_events: list[str] = []
                    unrelated_ids: list[tuple[tk.StringVar, str]] = []
                    saved_vars: list[tuple[tk.StringVar, str, str]] = []

                    for var, attr, handler_name in specs:
                        trace_id = getattr(view, attr)
                        self.assertIsInstance(trace_id, str)
                        self.assertIn((("write",), trace_id), var.trace_info())

                        # Attach an unrelated caller trace that cleanup must NEVER remove.
                        uid = var.trace_add(
                            "write",
                            lambda *_a, ev=unrelated_events, nm=handler_name: ev.append(nm),
                        )
                        unrelated_ids.append((var, uid))
                        saved_vars.append((var, attr, trace_id))

                        # Verify the view callback fires before destruction.
                        with patch.object(view, handler_name) as mock_handler:
                            var.set("probe-before-destroy")
                            self.assertGreaterEqual(mock_handler.call_count, 1)

                    # Destroying a child widget must NOT prematurely clean up the view's traces.
                    child = tk.Frame(view)
                    child.destroy()
                    root.update_idletasks()
                    for var, attr, trace_id in saved_vars:
                        self.assertEqual(getattr(view, attr), trace_id)
                        self.assertIn((("write",), trace_id), var.trace_info())

                    # Destroy the owning view while root remains alive.
                    handler_mocks = [
                        (handler_name, patch.object(view, handler_name).start())
                        for _var, _attr, handler_name in specs
                    ]
                    try:
                        view.destroy()
                        root.update_idletasks()

                        # All view traces must be removed and their IDs cleared.
                        for var, attr, trace_id in saved_vars:
                            self.assertIsNone(getattr(view, attr))
                            self.assertNotIn((("write",), trace_id), var.trace_info())

                        # Unrelated traces must remain intact and active; view callbacks must NOT fire.
                        unrelated_events.clear()
                        for var, uid in unrelated_ids:
                            self.assertIn((("write",), uid), var.trace_info())
                            var.set("probe-after-destroy")
                        self.assertEqual(len(unrelated_events), len(saved_vars))
                        for _name, mock_cb in handler_mocks:
                            self.assertEqual(mock_cb.call_count, 0)

                        # Repeated manual cleanup calls must remain harmless and idempotent.
                        view._cleanup_traces()  # type: ignore[attr-defined]
                        view._cleanup_traces()  # type: ignore[attr-defined]
                        for _var, attr, _trace_id in saved_vars:
                            self.assertIsNone(getattr(view, attr))
                        for var, uid in unrelated_ids:
                            self.assertIn((("write",), uid), var.trace_info())
                            var.trace_remove("write", uid)
                    finally:
                        patch.stopall()
        finally:
            with contextlib.suppress(tk.TclError):
                root.destroy()

    def test_cleanup_handles_already_destroyed_tcl_variable_safely(self) -> None:
        root = self._new_root()
        view = HelpView(root, DARK_PALETTE, on_navigate=_noop)
        root.update_idletasks()
        with patch.object(view.search_var, "trace_remove", side_effect=tk.TclError("destroyed")):
            view._cleanup_traces()
        self.assertIsNone(view._search_trace_id)
        root.destroy()

    def test_all_five_views_collectible_after_root_destroy(self) -> None:
        # Run each view in a helper frame so no test locals retain references.
        def _cycle(view_name: str) -> tuple[weakref.ref[object], weakref.ref[object]]:
            root = self._new_root()
            view = _build_view(view_name, root)
            view.pack()
            root.update_idletasks()
            wr_view = weakref.ref(view)
            wr_root = weakref.ref(root)
            root.destroy()
            del view, root
            gc.collect()
            return wr_view, wr_root

        for name in self._VIEW_NAMES:
            with self.subTest(view=name):
                refs = [_cycle(name) for _ in range(3)]
                gc.collect()
                self.assertTrue(all(wv() is None for wv, _wr in refs), f"{name} view retained")
                self.assertTrue(all(wr() is None for _wv, wr in refs), f"{name} root retained")

    def test_repeated_view_churn_in_persistent_root_leaves_no_accumulated_traces(self) -> None:
        root = self._new_root()
        try:
            for name in self._VIEW_NAMES:
                with self.subTest(view=name):
                    retained_refs: list[weakref.ref[object]] = []
                    for _ in range(4):
                        view = _build_view(name, root)
                        view.pack()
                        root.update_idletasks()
                        retained_refs.append(weakref.ref(view))
                        view.destroy()
                        root.update_idletasks()
                        del view
                    gc.collect()
                    self.assertTrue(all(wr() is None for wr in retained_refs))
                    # Creating a fresh view afterward must still register a single working trace.
                    fresh = _build_view(name, root)
                    fresh.pack()
                    root.update_idletasks()
                    for var, attr, _hname in _view_trace_specs(fresh, name):
                        write_traces = [m for m in var.trace_info() if "write" in m[0]]
                        self.assertEqual(len(write_traces), 1)
                        self.assertEqual(write_traces[0][1], getattr(fresh, attr))
                    fresh.destroy()
                    root.update_idletasks()
        finally:
            with contextlib.suppress(tk.TclError):
                root.destroy()

    def test_full_app_close_application_releases_app_views_and_root(self) -> None:
        def _run_app_cycle() -> tuple[
            weakref.ref[object],
            weakref.ref[object],
            dict[str, weakref.ref[object]],
            dict[str, object],
        ]:
            with tempfile.TemporaryDirectory(prefix="pfo_p12_test_") as data_dir:
                root = self._new_root()
                ctx = build_startup_context(base_dir=data_dir)
                app = FileOrganizerV2App(root, ctx)
                root.update_idletasks()
                for route in ("organize", "duplicates", "analytics", "history", "help"):
                    app.show_view(route)
                    root.update_idletasks()

                wr_app = weakref.ref(app)
                wr_root = weakref.ref(root)
                wr_views: dict[str, weakref.ref[object]] = {
                    "analytics": weakref.ref(app.analytics_view),
                    "duplicates": weakref.ref(app.duplicates_view),
                    "help": weakref.ref(app.help_view),
                    "history": weakref.ref(app.history_view),
                    "organize": weakref.ref(app.organize_view),
                }
                # Close logger handlers before close_application() destroys root so temp dir cleans.
                for handler in list(ctx.logger.handlers):
                    handler.close()
                    ctx.logger.removeHandler(handler)
                app.close_application()
                trace_ids = {
                    "analytics_ext": app.analytics_view._ext_search_trace_id,
                    "analytics_lf": app.analytics_view._lf_search_trace_id,
                    "duplicates": app.duplicates_view._search_trace_id,
                    "help": app.help_view._search_trace_id,
                    "history": app.history_view._search_trace_id,
                    "organize": app.organize_view._search_trace_id,
                }
                del app, ctx, root
            gc.collect()
            return wr_app, wr_root, wr_views, trace_ids

        for idx in range(3):
            with self.subTest(cycle=idx + 1):
                wr_app, wr_root, wr_views, trace_ids = _run_app_cycle()
                gc.collect()
                self.assertTrue(all(v is None for v in trace_ids.values()), trace_ids)
                self.assertIsNone(wr_app(), "FileOrganizerV2App remained retained")
                self.assertIsNone(wr_root(), "Tk root remained retained")
                for vname, wr_v in wr_views.items():
                    self.assertIsNone(wr_v(), f"{vname} view remained retained")

    def test_search_and_filter_behavior_preserved_in_all_five_views(self) -> None:
        root = self._new_root()
        try:
            # 1. HelpView search filter
            hv = HelpView(root, DARK_PALETTE, on_navigate=_noop)
            initial_count = len(hv._list_ids)
            hv.search_var.set("quarantine")
            self.assertGreater(len(hv._list_ids), 0)
            self.assertLessEqual(len(hv._list_ids), initial_count)
            hv.clear_search()
            self.assertEqual(len(hv._list_ids), initial_count)
            hv.destroy()

            # 2. AnalyticsView extension & largest-file search filters
            av = AnalyticsView(
                root, DARK_PALETTE, on_browse=_noop, on_analyze=_noop, on_cancel=_noop
            )
            av.show_result(
                AnalyticsResult(
                    summary=StorageSummary(
                        root_folder="C:/Synth",
                        total_files=2,
                        total_logical_bytes=300,
                        total_directories=0,
                        skipped_entries=0,
                        inaccessible_entries=0,
                        excluded_files=0,
                        conflict_files=0,
                        unclassified_files=0,
                        categories_count=2,
                        extensions_count=2,
                        largest_file_bytes=200,
                        average_file_bytes=150.0,
                        scan_duration_seconds=0.01,
                        status=AnalyticsStatus.COMPLETED,
                        scan_timestamp_iso="2026-12-30T00:00:00+00:00",
                        reference_time_epoch=1798588800.0,
                    ),
                    categories=(
                        CategoryBreakdown("Documents", 1, 200, 66.7, 50.0),
                        CategoryBreakdown("Images", 1, 100, 33.3, 50.0),
                    ),
                    extensions=(
                        ExtensionBreakdown(".pdf", 1, 200, 66.7, 50.0),
                        ExtensionBreakdown(".png", 1, 100, 33.3, 50.0),
                    ),
                    largest_files=(
                        LargestFileEntry(
                            "report.pdf",
                            ".pdf",
                            200,
                            "Documents",
                            "2026-12-30T00:00:00+00:00",
                            1798588800.0,
                            "report.pdf",
                        ),
                        LargestFileEntry(
                            "photo.png",
                            ".png",
                            100,
                            "Images",
                            "2026-12-30T00:00:00+00:00",
                            1798588800.0,
                            "photo.png",
                        ),
                    ),
                    age_distribution=(),
                )
            )
            av.ext_search_var.set(".pdf")
            self.assertEqual(len(av.ext_tree.get_children()), 1)
            av.lf_search_var.set("photo")
            self.assertEqual(len(av.largest_tree.get_children()), 1)
            av.destroy()

            # 3. DuplicatesView search filter
            dv = DuplicatesView(
                root,
                DARK_PALETTE,
                platform_undo_supported=True,
                on_browse=_noop,
                on_scan=_noop,
                on_cancel=_noop,
            )
            f1 = DuplicateFileEntry(
                path="C:/Synth/alpha_1.txt",
                filename="alpha_1.txt",
                size_bytes=10,
                sha256="a" * 64,
                identity=SourceIdentity(dev=1, ino=1, size_bytes=10, mtime_ns=1),
            )
            f2 = DuplicateFileEntry(
                path="C:/Synth/alpha_2.txt",
                filename="alpha_2.txt",
                size_bytes=10,
                sha256="a" * 64,
                identity=SourceIdentity(dev=1, ino=2, size_bytes=10, mtime_ns=1),
            )
            dv.show_result(
                DuplicateScanResult(
                    status=DuplicateScanStatus.COMPLETED,
                    root_folder="C:/Synth",
                    files_examined=2,
                    unique_size_skipped_count=0,
                    candidate_files_count=2,
                    candidate_bytes=20,
                    files_hashed=2,
                    files_skipped=0,
                    files_inaccessible=0,
                    directories_skipped=0,
                    hard_link_alias_count=0,
                    groups=(DuplicateGroup("G1", "a" * 64, 10, (f1, f2)),),
                )
            )
            dv.search_var.set("no-such-duplicate")
            self.assertEqual(dv.visible_row_count, 0)
            dv.search_var.set("alpha_1")
            self.assertEqual(dv.visible_row_count, 1)
            dv.destroy()

            # 4. HistoryView search filter
            hist_view = HistoryView(
                root,
                DARK_PALETTE,
                platform_undo_supported=True,
                on_refresh=_noop,
                on_details=_noop,
                on_undo=_noop,
            )
            hist_view.show_records(
                (
                    OperationRecord(
                        operation_id="op-alpha",
                        timestamp="2026-12-30T00:00:00+00:00",
                        root_folder="C:/AlphaFolder",
                        root_identity=FolderIdentity(dev=1, ino=10),
                        status=HistoryOperationStatus.COMPLETED,
                        undo_status=UndoStatus.NOT_UNDONE,
                        moves=(
                            MovedFileRecord(
                                source="C:/AlphaFolder/doc.pdf",
                                destination="C:/AlphaFolder/Documents/doc.pdf",
                                category="Documents",
                            ),
                        ),
                    ),
                )
            )
            hist_view.search_var.set("missing-op")
            self.assertEqual(len(hist_view.tree.get_children()), 0)
            hist_view.search_var.set("Alpha")
            self.assertEqual(len(hist_view.tree.get_children()), 1)
            hist_view.destroy()

            # 5. OrganizeView search filter
            ov = OrganizeView(
                root,
                DARK_PALETTE,
                initial_folder="C:/Synth",
                initial_strategy=DuplicateStrategy.RENAME,
                on_browse=_noop,
                on_refresh=_noop,
                on_dry_run=_noop,
                on_organize=_noop,
                on_cancel=_noop,
                on_strategy_change=_noop,
            )
            ov.show_plan(
                OrganizationPlan(
                    root=Path("C:/Synth"),
                    duplicate_strategy=DuplicateStrategy.RENAME,
                    scanned_files=(
                        FileItem(
                            path=Path("C:/Synth/invoice.pdf"),
                            name="invoice.pdf",
                            category="Documents",
                            size_bytes=500,
                        ),
                    ),
                    entries=(
                        PlanEntry(
                            source=Path("C:/Synth/invoice.pdf"),
                            destination=Path("C:/Synth/Documents/invoice.pdf"),
                            category="Documents",
                            status=PlanStatus.READY,
                            size_bytes=500,
                        ),
                    ),
                )
            )
            ov.search_var.set("nope")
            self.assertEqual(len(ov.tree.get_children()), 0)
            ov.search_var.set("invoice")
            self.assertEqual(len(ov.tree.get_children()), 1)
            ov.destroy()
        finally:
            with contextlib.suppress(tk.TclError):
                root.destroy()

    def test_edge1_pre_destroy_cleanup_then_destroy_is_idempotent(self) -> None:
        """EDGE1: Explicit cleanup before destroy leaves Destroy handler safe and idempotent."""
        root = self._new_root()
        try:
            for name in self._VIEW_NAMES:
                with self.subTest(view=name):
                    view = _build_view(name, root)
                    view.pack()
                    root.update_idletasks()
                    wr_view = weakref.ref(view)
                    specs = _view_trace_specs(view, name)
                    saved: list[tuple[tk.StringVar, str, str, str]] = []
                    for var, attr, _handler_name in specs:
                        trace_id = getattr(view, attr)
                        self.assertIsInstance(trace_id, str)
                        caller_id = var.trace_add("write", lambda *_a: None)
                        saved.append((var, attr, trace_id, caller_id))

                    # Explicit pre-destroy cleanup must remove view traces immediately.
                    view._cleanup_traces()  # type: ignore[attr-defined]
                    for var, attr, trace_id, caller_id in saved:
                        self.assertIsNone(getattr(view, attr))
                        self.assertNotIn((("write",), trace_id), var.trace_info())
                        self.assertIn((("write",), caller_id), var.trace_info())

                    # Destroy fires <Destroy> a second time; must stay safe and preserve caller trace.
                    view.destroy()
                    root.update_idletasks()
                    for var, attr, trace_id, caller_id in saved:
                        self.assertIsNone(getattr(view, attr))
                        self.assertNotIn((("write",), trace_id), var.trace_info())
                        self.assertIn((("write",), caller_id), var.trace_info())
                        var.trace_remove("write", caller_id)
                    del view, saved
                    gc.collect()
                    self.assertIsNone(wr_view(), f"{name} view retained after EDGE1")
        finally:
            with contextlib.suppress(tk.TclError):
                root.destroy()

    def test_edge2_reentrant_cleanup_inside_trace_callback_is_safe(self) -> None:
        """EDGE2: Invoking cleanup re-entrantly from inside a write trace must not fail."""
        root = self._new_root()
        try:
            for name in self._VIEW_NAMES:
                probe = _build_view(name, root)
                spec_count = len(_view_trace_specs(probe, name))
                probe.destroy()
                root.update_idletasks()
                del probe

                for spec_idx in range(spec_count):
                    with self.subTest(view=name, spec_index=spec_idx):
                        wr_view: weakref.ref[object]

                        def _run_reentrant(idx: int = spec_idx, vname: str = name) -> None:
                            nonlocal wr_view
                            view = _build_view(vname, root)
                            view.pack()
                            root.update_idletasks()
                            wr_view = weakref.ref(view)
                            specs = _view_trace_specs(view, vname)
                            var, attr, handler_name = specs[idx]
                            trace_id = getattr(view, attr)
                            self.assertIsInstance(trace_id, str)
                            calls: list[str] = []

                            def _reentrant(*_a: object) -> None:
                                calls.append(handler_name)
                                view._cleanup_traces()  # type: ignore[attr-defined]

                            with patch.object(view, handler_name, side_effect=_reentrant):
                                var.set("trigger-reentrant")
                                # All traces on this view (including sibling trace on AnalyticsView)
                                # must be cleared and detached without recursion or Tcl errors.
                                for s_var, s_attr, _s_handler in specs:
                                    self.assertIsNone(getattr(view, s_attr))
                                    write_ids = [
                                        m[1] for m in s_var.trace_info() if "write" in m[0]
                                    ]
                                    self.assertEqual(write_ids, [])
                                # Follow-up mutation must NOT fire the detached callback.
                                var.set("after-reentrant")
                                self.assertEqual(calls, [handler_name])

                            view.destroy()
                            root.update_idletasks()

                        _run_reentrant()
                        gc.collect()
                        self.assertIsNone(
                            wr_view(), f"{name}[{spec_idx}] view retained after EDGE2"
                        )
        finally:
            with contextlib.suppress(tk.TclError):
                root.destroy()

    def test_edge3_partial_tcl_error_still_cleans_remaining_traces(self) -> None:
        """EDGE3: TclError removing one trace on AnalyticsView must not block removing the other."""
        root = self._new_root()
        try:
            for failing_first in (True, False):
                with self.subTest(failing_first=failing_first):
                    view = AnalyticsView(
                        root, DARK_PALETTE, on_browse=_noop, on_analyze=_noop, on_cancel=_noop
                    )
                    view.pack()
                    root.update_idletasks()
                    ext_id = view._ext_search_trace_id
                    lf_id = view._lf_search_trace_id
                    self.assertIsInstance(ext_id, str)
                    self.assertIsInstance(lf_id, str)

                    fail_var = view.ext_search_var if failing_first else view.lf_search_var
                    ok_var = view.lf_search_var if failing_first else view.ext_search_var
                    ok_id = lf_id if failing_first else ext_id
                    assert isinstance(ok_id, str)

                    with patch.object(
                        fail_var,
                        "trace_remove",
                        side_effect=tk.TclError("simulated partial teardown"),
                    ):
                        view._cleanup_traces()

                    self.assertIsNone(view._ext_search_trace_id)
                    self.assertIsNone(view._lf_search_trace_id)
                    self.assertNotIn((("write",), ok_id), ok_var.trace_info())
                    view.destroy()
                    root.update_idletasks()
        finally:
            with contextlib.suppress(tk.TclError):
                root.destroy()

    def test_edge4_unmapped_view_cleanup_and_destroy_without_pack_or_update(self) -> None:
        """EDGE4: Views destroyed before mapping or update_idletasks still release traces and GC."""
        for name in self._VIEW_NAMES:
            with self.subTest(view=name):
                root = self._new_root()
                try:
                    view = _build_view(name, root)
                    self.assertFalse(bool(view.winfo_ismapped()))
                    wr_view = weakref.ref(view)
                    specs = _view_trace_specs(view, name)
                    saved = [(var, attr, getattr(view, attr)) for var, attr, _h in specs]
                    for var, _attr, trace_id in saved:
                        self.assertIsInstance(trace_id, str)
                        self.assertIn((("write",), trace_id), var.trace_info())

                    view.destroy()
                    for var, attr, trace_id in saved:
                        self.assertIsNone(getattr(view, attr))
                        self.assertNotIn((("write",), trace_id), var.trace_info())
                    del view, saved
                finally:
                    with contextlib.suppress(tk.TclError):
                        root.destroy()
                gc.collect()
                self.assertIsNone(wr_view(), f"{name} unmapped view retained after EDGE4")

    def test_edge5_partial_init_failure_cleanup_is_safe(self) -> None:
        """EDGE5: Failure after registering first AnalyticsView trace leaves cleanup safe."""
        from src.presentation.views import analytics_view as analytics_mod

        root = self._new_root()
        real_chart = analytics_mod.HorizontalBarChart
        captured_vars: list[tuple[tk.StringVar, str]] = []
        created_views: list[AnalyticsView] = []
        chart_calls = 0

        def _fail_on_ext_chart(*args: object, **kwargs: object):
            nonlocal chart_calls
            chart_calls += 1
            if chart_calls == 5:
                # ext_search_var trace is registered and <Destroy> bound; lf_search_var is absent.
                frame = args[0]
                if isinstance(frame, tk.Widget):
                    parent = frame
                    while parent is not None and not isinstance(parent, AnalyticsView):
                        parent = parent.master  # type: ignore[assignment]
                    if isinstance(parent, AnalyticsView):
                        created_views.append(parent)
                        if isinstance(parent._ext_search_trace_id, str):
                            captured_vars.append(
                                (parent.ext_search_var, parent._ext_search_trace_id)
                            )
                raise RuntimeError("simulated partial init failure")
            return real_chart(*args, **kwargs)

        try:
            with (
                patch.object(analytics_mod, "HorizontalBarChart", side_effect=_fail_on_ext_chart),
                self.assertRaisesRegex(RuntimeError, "simulated partial init failure"),
            ):
                AnalyticsView(
                    root, DARK_PALETTE, on_browse=_noop, on_analyze=_noop, on_cancel=_noop
                )

            self.assertEqual(len(created_views), 1)
            partial_view = created_views[0]
            self.assertEqual(len(captured_vars), 1)
            self.assertFalse(hasattr(partial_view, "_lf_search_trace_id"))
            ext_var, ext_id = captured_vars[0]
            self.assertIn((("write",), ext_id), ext_var.trace_info())

            # Cleanup on partially initialized view must remove ext trace and tolerate missing lf attr.
            partial_view._cleanup_traces()
            self.assertIsNone(partial_view._ext_search_trace_id)
            self.assertNotIn((("write",), ext_id), ext_var.trace_info())
            partial_view.destroy()
            root.update_idletasks()
        finally:
            with contextlib.suppress(tk.TclError):
                root.destroy()


if __name__ == "__main__":
    unittest.main()
