"""Regression tests for v3 view-management keyboard accessibility (P1 fix)."""

from __future__ import annotations

import contextlib
import logging
import tempfile
import tkinter as tk
import unittest
from unittest.mock import patch

from src.presentation import FileOrganizerV2App, build_startup_context
from src.presentation.dialogs import AboutDialog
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


if __name__ == "__main__":
    unittest.main()
