"""
Unit tests for FileOrganizerApp non-display logic and main entry point.

These tests exercise GUI helper methods, undo-tracking safeguards,
lifecycle cleanup, and the application entry point without requiring
a visible desktop window.
"""

from __future__ import annotations

import queue
import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from src import main as app_main
from src.gui import FileOrganizerApp
from src.organizer import CATEGORY_ORDER


def _make_bare_app() -> FileOrganizerApp:
    """Create a FileOrganizerApp instance without initializing Tk widgets."""
    app = FileOrganizerApp.__new__(FileOrganizerApp)
    app.selected_folder = None
    app.last_operation = None
    app.is_busy = False
    app._poll_job = None
    app._current_result_font_size = 10
    app.root = Mock()
    return app


class TestMainEntryPoint(unittest.TestCase):
    def test_main_calls_start_app(self):
        with patch("src.main.start_app") as mock_start:
            app_main.main()
        mock_start.assert_called_once_with()


class TestGuiHelpers(unittest.TestCase):
    def test_category_order_matches_organizer(self):
        self.assertEqual(FileOrganizerApp.CATEGORY_ORDER, CATEGORY_ORDER)

    def test_format_filename_short_unchanged(self):
        app = _make_bare_app()
        self.assertEqual(app.format_filename("photo.jpg", max_length=72), "photo.jpg")

    def test_format_filename_truncates_preserving_extension(self):
        app = _make_bare_app()
        long_name = "a" * 80 + ".pdf"
        formatted = app.format_filename(long_name, max_length=30)
        self.assertTrue(formatted.endswith(".pdf"))
        self.assertIn("...", formatted)
        self.assertLessEqual(len(formatted), 30)

    def test_format_filename_very_long_extension(self):
        app = _make_bare_app()
        long_name = "file." + "x" * 40
        formatted = app.format_filename(long_name, max_length=20)
        self.assertEqual(len(formatted), 20)
        self.assertTrue(formatted.endswith("..."))

    def test_get_category_counts(self):
        app = _make_bare_app()
        counts = app.get_category_counts([Path("a.jpg"), Path("b.png"), Path("c.pdf")])
        self.assertEqual(counts["Images"], 2)
        self.assertEqual(counts["Documents"], 1)

    def test_create_preview_contains_summary_and_files(self):
        app = _make_bare_app()
        preview = app.create_preview([Path("photo.jpg"), Path("notes.txt")])
        self.assertIn("Total files detected: 2", preview)
        self.assertIn("photo.jpg", preview)
        self.assertIn("notes.txt", preview)
        self.assertIn("Images", preview)
        self.assertIn("Documents", preview)

    def test_create_organization_summary_accepts_str_and_path(self):
        app = _make_bare_app()
        summary = app.create_organization_summary(
            [
                {
                    "source": Path("photo.jpg"),
                    "destination": Path("Images/photo_1.jpg"),
                    "category": "Images",
                },
                {
                    "source": "report.pdf",
                    "destination": "Documents/report.pdf",
                    "category": "Documents",
                },
            ]
        )
        self.assertIn("photo.jpg", summary)
        self.assertIn("photo_1.jpg", summary)
        self.assertIn("report.pdf", summary)

    def test_create_undo_summary_accepts_str_and_path(self):
        app = _make_bare_app()
        summary = app.create_undo_summary(
            [
                {"source": "Images/photo.jpg"},
                {"source": Path("Documents/report.pdf")},
            ]
        )
        self.assertIn("photo.jpg", summary)
        self.assertIn("report.pdf", summary)

    def test_get_remaining_undo_items_filters_safely(self):
        app = _make_bare_app()
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            dest_dir = folder / "Documents"
            dest_dir.mkdir()

            pending_src = folder / "pending.pdf"
            pending_dst = dest_dir / "pending.pdf"
            pending_dst.write_text("ok", encoding="utf-8")

            blocked_src = folder / "blocked.pdf"
            blocked_src.write_text("existing", encoding="utf-8")
            blocked_dst = dest_dir / "blocked.pdf"
            blocked_dst.write_text("organized", encoding="utf-8")

            missing_src = folder / "missing.pdf"
            missing_dst = dest_dir / "missing.pdf"

            pending_item = {"source": pending_src, "destination": pending_dst}
            blocked_item = {"source": blocked_src, "destination": blocked_dst}
            missing_item = {"source": missing_src, "destination": missing_dst}

            operation = [
                pending_item,
                blocked_item,
                missing_item,
                None,
                {},
                {"source": "", "destination": pending_dst},
                {"source": pending_src, "destination": "   "},
                {"source": 123, "destination": pending_dst},
            ]

            remaining = app.get_remaining_undo_items(operation)
            self.assertEqual(remaining, [pending_item])

    def test_get_remaining_undo_items_preserves_item_on_transient_os_error(self):
        app = _make_bare_app()
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            dest_dir = folder / "Documents"
            dest_dir.mkdir()
            item = {"source": folder / "a.pdf", "destination": dest_dir / "a.pdf"}
            with patch.object(
                Path, "is_symlink", side_effect=PermissionError("temporarily locked")
            ):
                self.assertEqual(app.get_remaining_undo_items([item]), [item])

    def test_get_remaining_undo_items_skips_junction_destination(self):
        app = _make_bare_app()
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            dest_dir = folder / "Documents"
            dest_dir.mkdir()
            dst = dest_dir / "a.pdf"
            dst.write_text("data", encoding="utf-8")
            item = {"source": folder / "a.pdf", "destination": dst}
            with patch.object(Path, "is_junction", return_value=True):
                self.assertEqual(app.get_remaining_undo_items([item]), [])

    def test_get_remaining_undo_items_skips_symlink_parent_directory(self):
        app = _make_bare_app()
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            dest_dir = folder / "Documents"
            dest_dir.mkdir()
            dst = dest_dir / "a.pdf"
            dst.write_text("data", encoding="utf-8")
            item = {"source": folder / "a.pdf", "destination": dst}

            def fake_symlink(self_path: Path) -> bool:
                return self_path == dest_dir

            with patch.object(Path, "is_symlink", autospec=True, side_effect=fake_symlink):
                self.assertEqual(app.get_remaining_undo_items([item]), [])

    def test_empty_reorganize_preparation_preserves_undo_history(self):
        app = _make_bare_app()
        existing = [{"source": "a.pdf", "destination": "Documents/a.pdf", "category": "Documents"}]
        app.last_operation = existing
        app.show_message = Mock()
        app.set_status = Mock()
        app.update_button_states = Mock()

        app.handle_organization_preparation_success({"status": "empty", "files": []})

        self.assertEqual(app.last_operation, existing)
        app.show_message.assert_called_once()
        self.assertIn("Undo history has been preserved", app.show_message.call_args.args[0])
        app.update_button_states.assert_called_once_with()

    def test_empty_organization_result_preserves_undo_history(self):
        app = _make_bare_app()
        existing = [{"source": "a.pdf", "destination": "Documents/a.pdf", "category": "Documents"}]
        app.last_operation = existing
        app.show_message = Mock()
        app.set_status = Mock()
        app.update_button_states = Mock()

        app.handle_organization_success([])

        self.assertEqual(app.last_operation, existing)
        app.show_message.assert_called_once()
        self.assertIn("Undo history has been preserved", app.show_message.call_args.args[0])
        app.update_button_states.assert_called_once_with()

    def test_process_operation_queue_handles_destroyed_root_tcl_error(self):
        app = _make_bare_app()
        app.operation_queue = queue.Queue()
        app._poll_job = "after#1"
        app.root.winfo_exists.side_effect = tk.TclError("application has been destroyed")

        app.process_operation_queue()

        self.assertIsNone(app._poll_job)
        app.root.after.assert_not_called()

    def test_process_operation_queue_handles_after_tcl_error(self):
        app = _make_bare_app()
        app.operation_queue = queue.Queue()
        app._poll_job = "after#1"
        app.root.winfo_exists.return_value = True
        app.root.after.side_effect = tk.TclError("invalid command name")

        app.process_operation_queue()

        self.assertIsNone(app._poll_job)

    def test_process_operation_queue_handles_tcl_error_in_result_handler(self):
        app = _make_bare_app()
        app.operation_queue = queue.Queue()
        app.operation_queue.put(("success", "Preview", []))
        app._poll_job = "after#1"
        app.handle_operation_result = Mock(side_effect=tk.TclError("widget destroyed"))

        app.process_operation_queue()

        self.assertIsNone(app._poll_job)
        app.root.after.assert_not_called()

    def test_process_operation_queue_propagates_non_tk_exception(self):
        app = _make_bare_app()
        app.operation_queue = queue.Queue()
        app.operation_queue.put(("success", "Preview", []))
        app.handle_operation_result = Mock(side_effect=RuntimeError("unexpected bug"))

        with self.assertRaises(RuntimeError):
            app.process_operation_queue()

    def test_get_remaining_undo_items_preserves_records_when_root_validation_fails(self):
        app = _make_bare_app()
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            missing_root = root / "missing_root"
            item = {
                "source": missing_root / "a.pdf",
                "destination": missing_root / "Documents" / "a.pdf",
            }
            app.last_operation_root = str(missing_root)
            self.assertEqual(app.get_remaining_undo_items([item]), [item])

            # Path outside explicit root preserves record rather than silently dropping.
            outside_item = {
                "source": root / "other.pdf",
                "destination": root / "Documents" / "other.pdf",
            }
            other_root = root / "different_root"
            other_root.mkdir()
            app.last_operation_root = str(other_root)
            self.assertEqual(app.get_remaining_undo_items([outside_item]), [outside_item])

    def test_get_remaining_undo_items_accepts_linked_selected_root(self):
        app = _make_bare_app()
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            dest_dir = root / "Documents"
            dest_dir.mkdir()
            dst = dest_dir / "a.pdf"
            dst.write_text("data", encoding="utf-8")
            item = {"source": root / "a.pdf", "destination": dst}
            app.last_operation_root = str(root)

            def fake_junction(self_path: Path) -> bool:
                return self_path == root

            with patch.object(Path, "is_junction", autospec=True, side_effect=fake_junction):
                self.assertEqual(app.get_remaining_undo_items([item]), [item])

    def test_perform_undo_forwards_last_operation_root(self):
        app = _make_bare_app()
        operation = [{"source": "a.pdf", "destination": "Documents/a.pdf"}]
        with patch("src.gui.undo_organization", return_value=[]) as mock_undo:
            app._perform_undo(operation, "C:/Work")
        mock_undo.assert_called_once_with(operation, root="C:/Work")

    def test_select_folder_cancels_when_user_keeps_undo_history(self):
        app = _make_bare_app()
        with tempfile.TemporaryDirectory() as temp_dir:
            app.selected_folder = temp_dir
            app.last_operation = [{"source": "a", "destination": "b"}]

            with (
                patch("src.gui.filedialog.askdirectory", return_value=temp_dir),
                patch("src.gui.messagebox.askyesno", return_value=False) as mock_confirm,
            ):
                app.select_folder()

            mock_confirm.assert_called_once()
            self.assertIsNotNone(app.last_operation)

    def test_close_application_cancels_poll_job_before_destroy(self):
        app = _make_bare_app()
        app._poll_job = "after#1"
        app.close_application()
        app.root.after_cancel.assert_called_once_with("after#1")
        app.root.destroy.assert_called_once_with()
        self.assertIsNone(app._poll_job)

    def test_update_button_states_restores_colors_across_busy_cycles(self):
        app = _make_bare_app()
        app.browse_button = Mock()
        app.clear_button = Mock()
        app.preview_button = Mock()
        app.organize_button = Mock()
        app.undo_button = Mock()

        colors = FileOrganizerApp.COLORS

        # Initial enabled state (no folder, no undo).
        app.is_busy = False
        app.selected_folder = None
        app.last_operation = None
        app.update_button_states()

        app.browse_button.config.assert_called_with(state="normal", bg=colors["blue"])
        app.clear_button.config.assert_called_with(state="normal", bg=colors["panel_light"])
        app.preview_button.config.assert_called_with(state="disabled", bg=colors["panel"])
        app.organize_button.config.assert_called_with(state="disabled", bg=colors["panel"])
        app.undo_button.config.assert_called_with(state="disabled", bg=colors["panel"])

        # Repeated busy/idle transitions with folder and undo active.
        app.selected_folder = "C:/Sample"
        app.last_operation = [{"source": "a.pdf", "destination": "Documents/a.pdf"}]
        for _ in range(3):
            app.is_busy = True
            app.update_button_states()
            for btn in (
                app.browse_button,
                app.clear_button,
                app.preview_button,
                app.organize_button,
                app.undo_button,
            ):
                btn.config.assert_called_with(state="disabled", bg=colors["panel"])

            app.is_busy = False
            app.update_button_states()
            app.browse_button.config.assert_called_with(state="normal", bg=colors["blue"])
            app.clear_button.config.assert_called_with(state="normal", bg=colors["panel_light"])
            app.preview_button.config.assert_called_with(state="normal", bg=colors["panel_light"])
            app.organize_button.config.assert_called_with(state="normal", bg=colors["green_dark"])
            app.undo_button.config.assert_called_with(state="normal", bg=colors["panel_light"])

    def test_update_button_states_real_tk_widgets_preserve_colors(self):
        try:
            root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(f"Tk display unavailable: {error}")

        root.withdraw()
        try:
            app = FileOrganizerApp(root)
            colors = FileOrganizerApp.COLORS

            # Initial state.
            self.assertEqual(app.browse_button["bg"], colors["blue"])
            self.assertEqual(app.clear_button["bg"], colors["panel_light"])
            self.assertEqual(str(app.preview_button["state"]), "disabled")
            self.assertEqual(app.preview_button["bg"], colors["panel"])

            # Busy -> idle with folder and undo active, repeated.
            app.selected_folder = "C:/Sample"
            app.last_operation = [{"source": "a.pdf", "destination": "Documents/a.pdf"}]
            for _ in range(3):
                app.set_busy(True, "Working...")
                for btn in (
                    app.browse_button,
                    app.clear_button,
                    app.preview_button,
                    app.organize_button,
                    app.undo_button,
                ):
                    self.assertEqual(str(btn["state"]), "disabled")
                    self.assertEqual(btn["bg"], colors["panel"])

                app.set_busy(False, "Ready")
                self.assertEqual(str(app.browse_button["state"]), "normal")
                self.assertEqual(app.browse_button["bg"], colors["blue"])
                self.assertEqual(str(app.clear_button["state"]), "normal")
                self.assertEqual(app.clear_button["bg"], colors["panel_light"])
                self.assertEqual(str(app.preview_button["state"]), "normal")
                self.assertEqual(app.preview_button["bg"], colors["panel_light"])
                self.assertEqual(str(app.organize_button["state"]), "normal")
                self.assertEqual(app.organize_button["bg"], colors["green_dark"])
                self.assertEqual(str(app.undo_button["state"]), "normal")
                self.assertEqual(app.undo_button["bg"], colors["panel_light"])
        finally:
            if app._poll_job is not None:
                root.after_cancel(app._poll_job)
                app._poll_job = None
            root.destroy()
