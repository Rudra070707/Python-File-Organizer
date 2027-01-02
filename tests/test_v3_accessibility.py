"""Regression tests for v3 view-management keyboard accessibility (P1 fix)."""

from __future__ import annotations

import contextlib
import logging
import tempfile
import tkinter as tk
import unittest
from unittest.mock import patch

from src.presentation import FileOrganizerV2App, build_startup_context
from src.presentation.dialogs import AboutDialog, ContextHelpDialog, OnboardingDialog
from src.presentation.help_content import CONTEXT_HELP
from src.presentation.motion import Tooltip
from src.services.settings_service import ThemePreference

ALL_ROUTES: tuple[str, ...] = (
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

FOCUSABLE_CLASSES = frozenset(
    {
        "Button",
        "TButton",
        "TEntry",
        "Entry",
        "Checkbutton",
        "TCheckbutton",
        "TRadiobutton",
        "Radiobutton",
        "TCombobox",
        "Treeview",
        "Listbox",
        "Text",
    }
)


def _close_logger(logger: logging.Logger) -> None:
    for handler in list(logger.handlers):
        handler.close()
        logger.removeHandler(handler)


def _count_managed_focusable(widget: tk.Misc) -> int:
    total = 0
    for child in widget.winfo_children():
        if child.winfo_manager() == "":
            # Unmanaged / grid_remove'd subtree is excluded from Tab/Shift+Tab order.
            continue
        cls = child.winfo_class()
        try:
            tf = str(child.cget("takefocus"))
        except tk.TclError:
            tf = ""
        if cls in FOCUSABLE_CLASSES and tf != "0":
            total += 1
        total += _count_managed_focusable(child)
    return total


def _walk_focus_ring(start: tk.Misc, limit: int = 120) -> list[str]:
    visited: list[str] = []
    cur: tk.Misc = start
    for _ in range(limit):
        nxt = cur.tk_focusNext()
        if nxt is None or str(nxt) == str(start):
            break
        visited.append(str(nxt))
        cur = nxt
    return visited


class TestV3ViewAccessibility(unittest.TestCase):
    def _create_app(self, data_dir: str):
        try:
            root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(f"Tk display unavailable: {error}")
        root.withdraw()
        ctx = build_startup_context(base_dir=data_dir)
        app = FileOrganizerV2App(root, ctx)
        return root, ctx, app

    def _teardown(self, root: tk.Tk, ctx, app: FileOrganizerV2App) -> None:
        if app._poll_job is not None:
            with contextlib.suppress(tk.TclError):
                root.after_cancel(app._poll_job)
            app._poll_job = None
        app.animation.dispose()
        root.destroy()
        _close_logger(ctx.logger)

    def test_only_active_view_is_managed_and_focusable_across_all_routes(self) -> None:
        with tempfile.TemporaryDirectory() as data_dir:
            root, ctx, app = self._create_app(data_dir)
            try:
                for route in ALL_ROUTES:
                    app.show_view(route)
                    root.update_idletasks()
                    for key, view in app.views.items():
                        if key == route:
                            self.assertEqual(
                                view.winfo_manager(), "grid", f"{route} should be gridded"
                            )
                        else:
                            self.assertEqual(
                                view.winfo_manager(), "", f"Hidden view {key} must be unmapped"
                            )
                    active_count = _count_managed_focusable(app.content_container)
                    self.assertGreater(active_count, 0)
                    # Previously all 9 views stayed mapped simultaneously (129 widgets).
                    self.assertLess(
                        active_count, 60, f"{route} exposed too many widgets: {active_count}"
                    )

                    hidden_prefixes = tuple(f"{app.views[k]}." for k in ALL_ROUTES if k != route)
                    hidden_roots = {str(app.views[k]) for k in ALL_ROUTES if k != route}
                    ring = _walk_focus_ring(app.nav_buttons[route], limit=120)
                    leaked = [w for w in ring if w in hidden_roots or w.startswith(hidden_prefixes)]
                    self.assertEqual(
                        leaked,
                        [],
                        f"Hidden widgets leaked into Tab ring on {route}: {leaked[:3]}",
                    )

                # Verify Shift+Tab (tk_focusPrev) also skips hidden views.
                app.show_view("organize")
                root.update_idletasks()
                hidden_prefixes = tuple(f"{app.views[k]}." for k in ALL_ROUTES if k != "organize")
                cur: tk.Misc = app.nav_buttons["dashboard"]
                for _ in range(80):
                    prev = cur.tk_focusPrev()
                    if prev is None or str(prev) == str(app.nav_buttons["dashboard"]):
                        break
                    self.assertFalse(
                        str(prev).startswith(hidden_prefixes),
                        f"Hidden widget leaked into Shift+Tab ring: {prev}",
                    )
                    cur = prev
            finally:
                self._teardown(root, ctx, app)

    def test_view_state_preserved_and_focus_rescued_from_hidden_view(self) -> None:
        with tempfile.TemporaryDirectory() as data_dir:
            root, ctx, app = self._create_app(data_dir)
            try:
                app.show_view("organize")
                root.update_idletasks()
                app.organize_view.search_var.set("invoice")
                with (
                    patch.object(root, "focus_get", return_value=app.organize_view.search_entry),
                    patch.object(app.nav_buttons["settings"], "focus_set") as mock_focus,
                ):
                    app.show_view("settings")
                mock_focus.assert_called_once()
                root.update_idletasks()
                self.assertEqual(app.current_view_name, "settings")
                self.assertEqual(app.views["organize"].winfo_manager(), "")
                self.assertEqual(app.views["settings"].winfo_manager(), "grid")

                # Returning preserves Organize search widget state intact.
                app.show_view("organize")
                root.update_idletasks()
                self.assertEqual(app.organize_view.search_var.get(), "invoice")
            finally:
                self._teardown(root, ctx, app)

    def test_themes_reduced_motion_and_modal_dialog_with_grid_remove(self) -> None:
        with tempfile.TemporaryDirectory() as data_dir:
            root, ctx, app = self._create_app(data_dir)
            try:
                app.set_reduced_motion(True)
                self.assertTrue(app.settings.reduced_motion)
                self.assertTrue(app.animation.reduced_motion)

                app.set_theme_preference(ThemePreference.DARK)
                app.show_view("duplicates")
                root.update_idletasks()
                self.assertEqual(app.views["duplicates"].winfo_manager(), "grid")
                self.assertEqual(app.views["dashboard"].winfo_manager(), "")

                app.set_theme_preference(ThemePreference.LIGHT)
                app.show_view("settings")
                root.update_idletasks()

                dlg = AboutDialog(
                    root,
                    app.palette,
                    version="3.0.0.dev0",
                    data_dir=data_dir,
                    log_file=f"{data_dir}\\logs\\file-organizer.log",
                    platform_undo_supported=True,
                )
                self.assertTrue(bool(dlg.winfo_exists()))
                dlg.destroy()
                root.update_idletasks()
                self.assertEqual(app.views["settings"].winfo_manager(), "grid")
            finally:
                self._teardown(root, ctx, app)

    def test_keyboard_route_bindings_registered(self) -> None:
        with tempfile.TemporaryDirectory() as data_dir:
            root, ctx, app = self._create_app(data_dir)
            try:
                bindings = set(root.bind())
                for idx in range(1, 10):
                    self.assertIn(f"<Control-Key-{idx}>", bindings)
                for key in ("<Control-Key-d>", "<Control-Key-o>", "<Control-Key-r>", "<Key-F1>"):
                    self.assertIn(key, bindings)
            finally:
                self._teardown(root, ctx, app)

    def test_tooltip_supports_keyboard_focus_and_buttons_use_accent_focus_ring(self) -> None:
        with tempfile.TemporaryDirectory() as data_dir:
            root, ctx, app = self._create_app(data_dir)
            try:
                btn = tk.Button(root, text="Sample")
                tip = Tooltip(btn, "Helpful tip", palette_provider=lambda: app.palette)
                bound = set(btn.bind())
                self.assertIn("<FocusIn>", bound)
                self.assertIn("<FocusOut>", bound)
                tip._schedule_show()
                self.assertIsNotNone(tip._after_id)
                tip._hide()
                self.assertIsNone(tip._after_id)

                for theme_pref in (ThemePreference.LIGHT, ThemePreference.DARK):
                    app.set_theme_preference(theme_pref)
                    expected = app.palette.accent.lower()
                    for footer_btn in (
                        app.theme_toggle_btn,
                        app.tour_footer_btn,
                        app.about_footer_btn,
                    ):
                        self.assertEqual(str(footer_btn.cget("highlightcolor")).lower(), expected)
                    help_btn = app.organize_view.header.help_button
                    self.assertIsNotNone(help_btn)
                    self.assertEqual(str(help_btn.cget("highlightcolor")).lower(), expected)
                    toggle_color = str(
                        app.organize_view._filter_section.toggle_btn.cget("highlightcolor")
                    ).lower()
                    self.assertEqual(toggle_color, expected)
            finally:
                self._teardown(root, ctx, app)

    def test_dialogs_expand_cleanly_under_simulated_150_dpi(self) -> None:
        with tempfile.TemporaryDirectory() as data_dir:
            root, ctx, app = self._create_app(data_dir)
            orig_scaling = root.tk.call("tk", "scaling")
            try:
                root.tk.call("tk", "scaling", 1.5 * 96.0 / 72.0)
                root.attributes("-alpha", 0.0)
                root.deiconify()
                max_w = root.winfo_screenwidth() - 40
                max_h = root.winfo_screenheight() - 80

                about = AboutDialog(
                    root,
                    app.palette,
                    version="3.0.0.dev0",
                    data_dir=data_dir,
                    log_file=f"{data_dir}\\logs\\file-organizer.log",
                    platform_undo_supported=True,
                )
                onb = OnboardingDialog(root, app.palette)
                entry = next(iter(CONTEXT_HELP.values()))
                ch = ContextHelpDialog(root, app.palette, entry)
                try:
                    for dlg in (about, onb, ch):
                        dlg.attributes("-alpha", 0.0)
                        dlg.update()
                        self.assertEqual(dlg.resizable(), (True, True))
                        self.assertGreaterEqual(dlg.winfo_width(), min(dlg.winfo_reqwidth(), max_w))
                        self.assertGreaterEqual(
                            dlg.winfo_height(), min(dlg.winfo_reqheight(), max_h)
                        )
                finally:
                    ch.destroy()
                    onb.destroy()
                    about.destroy()
            finally:
                with contextlib.suppress(tk.TclError):
                    root.tk.call("tk", "scaling", orig_scaling)
                self._teardown(root, ctx, app)

    def test_settings_view_scrolls_and_brings_focused_controls_into_view(self) -> None:
        with tempfile.TemporaryDirectory() as data_dir:
            root, ctx, app = self._create_app(data_dir)
            try:
                root.attributes("-alpha", 0.0)
                root.deiconify()
                root.geometry("940x500+0+0")
                app.show_view("settings")
                root.update()
                sv = app.settings_view

                self.assertIsInstance(sv._scroll_canvas, tk.Canvas)
                self.assertTrue(bool(sv._v_scroll.winfo_manager()))
                bbox = sv._scroll_canvas.bbox("all")
                self.assertIsNotNone(bbox)
                self.assertGreater(bbox[3] - bbox[1], sv._scroll_canvas.winfo_height())

                # Focusing a bottom-card button scrolls it into view automatically.
                sv._scroll_canvas.yview_moveto(0.0)
                sv._scroll_widget_into_view(sv.about_button)
                root.update_idletasks()
                top_frac, _bot_frac = sv._scroll_canvas.yview()
                self.assertGreater(top_frac, 0.0)

                # Theme switching updates scroll canvas and inner container backgrounds.
                for pref in (ThemePreference.DARK, ThemePreference.LIGHT):
                    app.set_theme_preference(pref)
                    expected_bg = app.palette.bg.lower()
                    self.assertEqual(str(sv._scroll_canvas.cget("bg")).lower(), expected_bg)
                    self.assertEqual(str(sv._inner.cget("bg")).lower(), expected_bg)

                # Wheel binding detaches cleanly on destroy().
                wheel_id = sv._wheel_bind_id
                self.assertIsNotNone(wheel_id)
                sv.destroy()
                self.assertIsNone(sv._wheel_bind_id)
                remaining = root.bind("<MouseWheel>") or ""
                self.assertNotIn(str(wheel_id), remaining)
            finally:
                self._teardown(root, ctx, app)


if __name__ == "__main__":
    unittest.main()
