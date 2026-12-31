"""Phase 20 regression tests: deterministic shutdown, 9-view lifecycle, and theme behavior."""

from __future__ import annotations

import contextlib
import gc
import tempfile
import tkinter as tk
import unittest
import weakref
from pathlib import Path
from tkinter import ttk
from unittest.mock import Mock, patch

from src.core.models import DuplicateStrategy
from src.presentation.app import FileOrganizerV2App, build_startup_context
from src.presentation.theme import DARK_PALETTE, LIGHT_PALETTE, apply_ttk_theme
from src.presentation.views.analytics_view import AnalyticsView
from src.presentation.views.dashboard_view import DashboardView
from src.presentation.views.duplicates_view import DuplicatesView
from src.presentation.views.help_view import HelpView
from src.presentation.views.history_view import HistoryView
from src.presentation.views.organize_view import OrganizeView
from src.presentation.views.profiles_view import ProfilesView
from src.presentation.views.rules_view import RulesView
from src.presentation.views.settings_view import SettingsView
from src.presentation.widgets import ViewHeader
from src.services.settings_service import AppSettings, ThemePreference

ALL_VIEWS = (
    "dashboard",
    "organize",
    "duplicates",
    "analytics",
    "history",
    "profiles",
    "rules",
    "help",
    "settings",
)


def _noop(*_args: object, **_kwargs: object) -> None:
    return None


def _build_view(name: str, root: tk.Misc, *, on_help: object = _noop) -> tk.Widget:
    if name == "dashboard":
        return DashboardView(
            root,
            DARK_PALETTE,
            on_navigate=_noop,
            on_start_tour=_noop,
            on_context_help=on_help,  # type: ignore[arg-type]
        )
    if name == "profiles":
        return ProfilesView(root, DARK_PALETTE, on_context_help=on_help)  # type: ignore[arg-type]
    if name == "rules":
        return RulesView(
            root,
            DARK_PALETTE,
            on_test_rule=lambda fn, _sz, _hid, _rid: f"MATCH:{fn}",
            on_context_help=on_help,  # type: ignore[arg-type]
        )
    if name == "settings":
        return SettingsView(
            root,
            DARK_PALETTE,
            settings=AppSettings(),
            settings_path="synthetic-settings.json",
            on_theme_change=_noop,
            on_strategy_change=_noop,
            on_clear_last_folder=_noop,
            on_context_help=on_help,  # type: ignore[arg-type]
        )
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


def _close_logger_handlers(ctx: object) -> None:
    logger = getattr(ctx, "logger", None)
    if logger is None:
        return
    for handler in list(logger.handlers):
        handler.close()
        logger.removeHandler(handler)


class TestPhase20ShutdownIntegration(unittest.TestCase):
    """Verify deterministic app shutdown, all 9 views, bindings, and theme behavior."""

    def _new_root(self) -> tk.Tk:
        try:
            root = tk.Tk()
            root.withdraw()
        except tk.TclError as exc:
            self.skipTest(f"Tk unavailable: {exc}")
        apply_ttk_theme(root, DARK_PALETTE)
        return root

    def test_all_nine_views_freed_without_gc_via_destroy_and_root_destroy(self) -> None:
        for mode in ("view_then_root", "root_only"):
            for name in ALL_VIEWS:
                with self.subTest(mode=mode, view=name):
                    gc.collect()
                    gc.disable()
                    try:
                        help_hits: list[str] = []

                        def _run_cycle(
                            vname: str = name,
                            rmode: str = mode,
                            hits: list[str] = help_hits,
                        ) -> tuple[
                            weakref.ref[object],
                            weakref.ref[object],
                            weakref.ref[object],
                            bool,
                            bool,
                        ]:
                            root = self._new_root()
                            view = _build_view(
                                vname,
                                root,
                                on_help=lambda nm=vname, hh=hits: hh.append(nm),
                            )
                            view.pack()
                            root.update_idletasks()
                            header = view.header  # type: ignore[attr-defined]
                            self.assertIsInstance(header, ViewHeader)
                            owner_ok = header.master is view
                            header.apply_palette(LIGHT_PALETTE)
                            if header.help_button is not None:
                                header.help_button.invoke()
                            wv = weakref.ref(view)
                            wh = weakref.ref(header)
                            wr = weakref.ref(root)
                            if rmode == "view_then_root":
                                view.destroy()
                                view.destroy()
                                root.destroy()
                            else:
                                root.destroy()
                            hdr_detached = header.master is None and view.master is None
                            return wv, wh, wr, owner_ok, hdr_detached

                        wv, wh, wr, owner_ok, hdr_detached = _run_cycle()
                        self.assertTrue(owner_ok, f"{name} header owner mismatch")
                        self.assertTrue(hdr_detached, f"{name} not detached in {mode}")
                        self.assertEqual(help_hits, [name])
                        self.assertIsNone(wv(), f"{name} retained without GC in {mode}")
                        self.assertIsNone(wh(), f"{name} ViewHeader retained without GC in {mode}")
                        self.assertIsNone(wr(), f"{name} root retained without GC in {mode}")
                    finally:
                        gc.collect()
                        gc.enable()

    def test_dashboard_wheel_unbind_preserves_other_handlers_and_releases_view(self) -> None:
        root = self._new_root()
        try:
            other_hits: list[int] = []
            other_id = root.bind("<MouseWheel>", lambda _e: other_hits.append(1), add="+")
            sibling = ttk.Label(root, text="keep me")
            sibling.pack()
            dv = DashboardView(root, DARK_PALETTE, on_navigate=_noop, on_start_tour=_noop)
            dv.pack()
            root.update_idletasks()
            dash_bind_id = dv._wheel_bind_id
            self.assertIsNotNone(dash_bind_id)
            assert dash_bind_id is not None
            self.assertIn(dash_bind_id, root.bind("<MouseWheel>"))

            wdv = weakref.ref(dv)
            dv.destroy()
            dv.destroy()
            self.assertIsNone(dv._wheel_bind_id)
            self.assertNotIn(dash_bind_id, root.bind("<MouseWheel>"))
            self.assertIn(other_id, root.bind("<MouseWheel>"))
            self.assertTrue(sibling.winfo_exists())
            del dv
            gc.collect()
            self.assertIsNone(wdv(), "DashboardView retained on persistent root after destroy")
        finally:
            with contextlib.suppress(tk.TclError):
                root.destroy()

    def test_history_pending_detail_sync_cancelled_on_destroy(self) -> None:
        root = self._new_root()
        try:
            hv = HistoryView(
                root,
                DARK_PALETTE,
                platform_undo_supported=True,
                on_refresh=_noop,
                on_details=_noop,
                on_undo=_noop,
            )
            self.assertIsNotNone(hv._detail_sync_job)
            hv.destroy()
            self.assertIsNone(hv._detail_sync_job)
            hv.destroy()
            self.assertIsNone(hv._detail_sync_job)
        finally:
            with contextlib.suppress(tk.TclError):
                root.destroy()

    def test_app_close_idempotent_hides_toast_destroys_all_nine_views_and_releases(self) -> None:
        def _run() -> tuple[
            weakref.ref[object],
            weakref.ref[object],
            dict[str, weakref.ref[object]],
            dict[str, weakref.ref[object]],
        ]:
            with tempfile.TemporaryDirectory(prefix="pfo_p20_close_") as td:
                root = self._new_root()
                ctx = build_startup_context(base_dir=Path(td))
                app = FileOrganizerV2App(root, ctx)
                try:
                    # Navigate rapidly across all 9 routes and exercise key view interactions.
                    for route in ALL_VIEWS:
                        app.show_view(route)
                        self.assertEqual(app.current_view_name, route)
                    root.update_idletasks()
                    self.assertTrue(bool(root.protocol("WM_DELETE_WINDOW")))
                    self.assertEqual(
                        app.rules_view.test_filename_var.get(),
                        "",
                    )
                    app.rules_view.test_filename_var.set("invoice.pdf")
                    app.rules_view.run_rule_test()
                    app.help_view.search_var.set("quarantine")
                    self.assertGreater(len(app.help_view._list_ids), 0)
                    app.toast.show("shutdown pending toast", kind="info", duration_ms=5000)
                    self.assertTrue(app.toast.visible)
                    self.assertIn("toast_hide", app.animation._jobs)

                    # Active-operation guard must block close without setting _closing.
                    app._active_op = "Organize"
                    with patch("src.presentation.app.show_warning") as mock_warn:
                        app.close_application()
                    mock_warn.assert_called_once()
                    self.assertFalse(app._closing)
                    app._active_op = None

                    # Pre-destroy one view to verify mixed already-destroyed + live shutdown.
                    app.dashboard_view.destroy()
                    self.assertIsNone(app.dashboard_view.master)

                    w_app = weakref.ref(app)
                    w_root = weakref.ref(root)
                    w_views = {k: weakref.ref(v) for k, v in app.views.items()}
                    w_headers = {k: weakref.ref(v.header) for k, v in app.views.items()}  # type: ignore[attr-defined]

                    _close_logger_handlers(ctx)
                    app.close_application()
                    # Repeated close must be a safe no-op with zero TclError.
                    app.close_application()

                    self.assertTrue(app._closing)
                    self.assertFalse(app.toast.visible)
                    self.assertEqual(app.animation._jobs, {})
                    self.assertIsNone(app._poll_job)
                    for name, view in app.views.items():
                        self.assertIsNone(view.master, f"{name} master retained after close")
                        self.assertIsNone(
                            view.header.master,  # type: ignore[attr-defined]
                            f"{name} header.master retained after close",
                        )
                    return w_app, w_root, w_views, w_headers
                finally:
                    _close_logger_handlers(ctx)
                    with contextlib.suppress(tk.TclError):
                        root.destroy()

        w_app, w_root, w_views, w_headers = _run()
        gc.collect()
        self.assertIsNone(w_app(), "FileOrganizerV2App retained after close + GC")
        self.assertIsNone(w_root(), "Tk root retained after close + GC")
        for name, ref in w_views.items():
            self.assertIsNone(ref(), f"{name} view retained after close + GC")
        for name, ref in w_headers.items():
            self.assertIsNone(ref(), f"{name} ViewHeader retained after close + GC")

    def test_app_close_handles_partial_init_and_wm_delete_protocol(self) -> None:
        # Partial init instance lacking toast, animation, views, _poll_job, logger.
        partial = object.__new__(FileOrganizerV2App)
        partial.root = Mock()
        partial._closing = False
        partial.close_application()
        partial.close_application()
        partial.root.destroy.assert_called_once_with()

        # Verify WM_DELETE_WINDOW invokes close_application directly.
        with tempfile.TemporaryDirectory(prefix="pfo_p20_wm_") as td:
            root = self._new_root()
            ctx = build_startup_context(base_dir=Path(td))
            app = FileOrganizerV2App(root, ctx)
            try:
                root.update_idletasks()
                wm_cmd = root.protocol("WM_DELETE_WINDOW")
                self.assertTrue(bool(wm_cmd))
                _close_logger_handlers(ctx)
                root.tk.call(wm_cmd)
                self.assertTrue(app._closing)
                self.assertIsNone(app._poll_job)
                self.assertFalse(app.toast.visible)
            finally:
                _close_logger_handlers(ctx)
                with contextlib.suppress(tk.TclError):
                    root.destroy()

    def test_apply_ttk_theme_skips_redundant_theme_use_on_live_clam_root(self) -> None:
        root = self._new_root()
        try:
            style = ttk.Style(root)
            self.assertEqual(style.theme_use(), "clam")
            real_theme_use = ttk.Style.theme_use
            calls: list[str] = []

            def _spy(self_style: ttk.Style, themename: str | None = None):
                if themename is not None:
                    calls.append(themename)
                return real_theme_use(self_style, themename)

            with patch.object(ttk.Style, "theme_use", _spy):
                apply_ttk_theme(root, LIGHT_PALETTE)
                apply_ttk_theme(root, DARK_PALETTE)

            self.assertEqual(calls, [])
            self.assertEqual(style.lookup("TFrame", "background"), DARK_PALETTE.bg)
        finally:
            with contextlib.suppress(tk.TclError):
                root.destroy()

    def test_theme_switch_and_reduced_motion_and_settings_functional(self) -> None:
        with tempfile.TemporaryDirectory(prefix="pfo_p20_func_") as td:
            root = self._new_root()
            ctx = build_startup_context(base_dir=Path(td))
            app = FileOrganizerV2App(root, ctx)
            try:
                app.show_view("settings")
                app.set_theme_preference(ThemePreference.DARK)
                self.assertEqual(app.palette, DARK_PALETTE)
                app.set_theme_preference(ThemePreference.LIGHT)
                self.assertEqual(app.palette, LIGHT_PALETTE)
                app.set_reduced_motion(True)
                self.assertTrue(app.animation.reduced_motion)
                app.show_view("organize")
                app.show_view("duplicates")
                app.show_view("analytics")
                app.show_view("history")
                app.show_view("profiles")
                app.show_view("rules")
                app.show_view("help")
                app.show_view("dashboard")
                self.assertEqual(app.current_view_name, "dashboard")
            finally:
                _close_logger_handlers(ctx)
                app.close_application()


if __name__ == "__main__":
    unittest.main()
