"""Phase 5 Milestone 1 regression tests: Organize clarity, live progress/cancel, filters & recovery hints."""

from __future__ import annotations

import contextlib
import errno
import tempfile
import threading
import time
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch

from src.core.models import (
    DuplicateStrategy,
    FileItem,
    OperationPhase,
    OrganizationPlan,
    PlanEntry,
    PlanStatus,
    ProgressEvent,
)
from src.presentation.app import FileOrganizerV2App, build_startup_context
from src.presentation.dialogs import confirm_organize
from src.presentation.viewmodels import format_error_recovery_hint


def _pump_until_idle(root: tk.Tk, app: FileOrganizerV2App, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while app._active_op is not None and time.monotonic() < deadline:
        root.update()
        time.sleep(0.01)
    root.update()
    if app._active_op is not None:
        raise TimeoutError(f"Worker {app._active_op!r} did not finish within {timeout}s")


def _sample_plan(root_dir: Path) -> OrganizationPlan:
    items = (
        FileItem(path=root_dir / "a.pdf", name="a.pdf", category="Documents", size_bytes=120),
        FileItem(path=root_dir / "b.pdf", name="b.pdf", category="Documents", size_bytes=80),
        FileItem(path=root_dir / "c.tmp", name="c.tmp", category="Others", size_bytes=40),
    )
    return OrganizationPlan(
        root=root_dir,
        scanned_files=items,
        duplicate_strategy=DuplicateStrategy.RENAME,
        entries=(
            PlanEntry(
                source=root_dir / "a.pdf",
                destination=root_dir / "Documents" / "a.pdf",
                category="Documents",
                status=PlanStatus.READY,
                reason="Matched Documents",
                size_bytes=120,
            ),
            PlanEntry(
                source=root_dir / "b.pdf",
                destination=root_dir / "Documents" / "b_1.pdf",
                original_destination=root_dir / "Documents" / "b.pdf",
                collision=True,
                category="Documents",
                status=PlanStatus.RENAMED,
                reason="Duplicate name",
                size_bytes=80,
            ),
            PlanEntry(
                source=root_dir / "c.tmp",
                destination=None,
                category="Others",
                status=PlanStatus.SKIPPED,
                reason="Excluded by rule",
                size_bytes=40,
            ),
        ),
    )


class TestErrorRecoveryHints(unittest.TestCase):
    """Pure, Tkinter-free verification of plain-English error recovery hints."""

    def test_common_filesystem_errors_return_actionable_hints(self) -> None:
        perm = format_error_recovery_hint("Organize", PermissionError("locked"))
        self.assertIn("Close any app", perm)
        self.assertNotIn("delete", perm.lower())

        exists = format_error_recovery_hint("Organize", FileExistsError("collision"))
        self.assertIn("Refresh", exists)
        self.assertIn("overwriting", exists)

        missing = format_error_recovery_hint("Preview", FileNotFoundError("gone"))
        self.assertIn("still exists", missing)

        not_dir = format_error_recovery_hint("Preview", NotADirectoryError("file"))
        self.assertIn("regular folder", not_dir)

        enospc = OSError(errno.ENOSPC, "No space left on device")
        self.assertIn("disk space", format_error_recovery_hint("Organize", enospc))

    def test_mutation_fallback_warns_never_to_delete_journals(self) -> None:
        hint = format_error_recovery_hint("Undo", RuntimeError("unexpected"))
        self.assertIn("Never delete", hint)
        self.assertIn("Logs", hint)
        self.assertEqual(format_error_recovery_hint("Analytics", RuntimeError("boom")), "")


class TestConfirmOrganizeDialog(unittest.TestCase):
    """Verify confirm_organize preserves backward compatibility and displays safety summary."""

    def test_confirm_organize_shows_folder_breakdown_and_undo_readiness(self) -> None:
        parent = unittest.mock.MagicMock()
        with patch("src.presentation.dialogs.messagebox.askyesno", return_value=True) as mock_ask:
            ok = confirm_organize(
                parent,
                file_count=5,
                strategy_label="Rename",
                folder_name="DownloadsTest",
                renamed_count=2,
                skipped_count=1,
                undo_available=True,
            )
        self.assertTrue(ok)
        _title, message = mock_ask.call_args.args
        self.assertIn("DownloadsTest", message)
        self.assertIn("5 file(s)", message)
        self.assertIn("Will rename:      2 file(s)", message)
        self.assertIn("Skipped/excluded: 1 file(s)", message)
        self.assertIn("Persistent Undo will be available in History", message)

        with patch("src.presentation.dialogs.messagebox.askyesno", return_value=False) as mock_ask:
            ok = confirm_organize(
                parent,
                file_count=3,
                strategy_label="Skip",
                undo_available=False,
            )
        self.assertFalse(ok)
        _title, message = mock_ask.call_args.args
        self.assertIn("currently unavailable", message)
        self.assertNotIn("Will rename", message)


class TestPhase5OrganizeWorkflows(unittest.TestCase):
    """End-to-end Tk tests for Organize clarity, live progress/cancel, and active filters."""

    def _create_tk_app(self, data_dir: str):
        try:
            root = tk.Tk()
            root.withdraw()
        except tk.TclError as exc:
            self.skipTest(f"Tk unavailable: {exc}")
        ctx = build_startup_context(base_dir=data_dir)
        app = FileOrganizerV2App(root, ctx)
        root.update_idletasks()
        return root, ctx, app

    def _teardown_app(self, root: tk.Tk, ctx, app: FileOrganizerV2App) -> None:
        app._closing = True
        app.animation.dispose()
        if app._poll_job is not None:
            with contextlib.suppress(tk.TclError):
                root.after_cancel(app._poll_job)
            app._poll_job = None
        for handler in list(ctx.logger.handlers):
            handler.close()
            ctx.logger.removeHandler(handler)
        with contextlib.suppress(tk.TclError):
            root.destroy()

    def test_active_filter_count_updates_collapsible_section_title(self) -> None:
        with tempfile.TemporaryDirectory() as data_dir:
            root, ctx, app = self._create_tk_app(data_dir)
            try:
                view = app.organize_view
                view.show_plan(_sample_plan(Path(data_dir)))
                self.assertEqual(view.active_filter_count(), 0)
                self.assertEqual(view._filter_section._title, "Search, Filter & Export Preview")

                view.set_search("a.pdf")
                self.assertEqual(view.active_filter_count(), 1)
                self.assertIn("(1 active)", view._filter_section._title)

                view.set_filter("ready")
                self.assertEqual(view.active_filter_count(), 2)
                self.assertIn("(2 active)", view._filter_section._title)

                view.set_category_filter("Documents")
                self.assertEqual(view.active_filter_count(), 3)
                self.assertIn("(3 active)", view._filter_section._title)

                view.clear_filters()
                self.assertEqual(view.active_filter_count(), 0)
                self.assertEqual(view._filter_section._title, "Search, Filter & Export Preview")
            finally:
                self._teardown_app(root, ctx, app)

    def test_open_folder_button_and_dynamic_organize_tooltip(self) -> None:
        with (
            tempfile.TemporaryDirectory() as data_dir,
            tempfile.TemporaryDirectory() as work_dir,
        ):
            root, ctx, app = self._create_tk_app(data_dir)
            try:
                view = app.organize_view
                self.assertEqual(str(view.open_folder_button.cget("state")), "disabled")
                self.assertIn("Browse", view._organize_tooltip._text)

                app.selected_folder = work_dir
                view.set_folder(work_dir)
                app._sync_controls()
                self.assertEqual(str(view.open_folder_button.cget("state")), "normal")
                self.assertIn("No files", view._organize_tooltip._text)

                with patch.object(app, "_open_verified_directory") as mock_open:
                    app.open_selected_folder()
                mock_open.assert_called_once()
                self.assertEqual(mock_open.call_args.args[0], Path(work_dir))

                app.current_plan = _sample_plan(Path(work_dir))
                app._sync_controls()
                self.assertIn("no-clobber", view._organize_tooltip._text)
            finally:
                self._teardown_app(root, ctx, app)

    def test_live_progress_and_cancel_feedback_mirror_to_active_banner(self) -> None:
        with tempfile.TemporaryDirectory() as data_dir:
            root, ctx, app = self._create_tk_app(data_dir)
            try:
                app._active_op = "Organize"
                app._cancel_event = threading.Event()
                app.organize_view.cancel_button.configure(state="normal")
                app._apply_progress(
                    ProgressEvent(
                        phase=OperationPhase.EXECUTING,
                        completed=2,
                        total=5,
                        current_file="report.pdf",
                        message="Moving report.pdf",
                    )
                )
                self.assertIn("2 / 5", app.organize_view.banner._text_var.get())

                app.cancel_active_operation()
                self.assertTrue(app._cancel_event.is_set())
                self.assertIn(
                    "Cancelling safely",
                    app.organize_view.banner._text_var.get(),
                )
                self.assertEqual(str(app.organize_view.cancel_button.cget("state")), "disabled")
                app._active_op = None
                app._cancel_event = None
            finally:
                self._teardown_app(root, ctx, app)

    def test_post_organize_completion_banner_and_step_survive_preview_refresh(self) -> None:
        with (
            tempfile.TemporaryDirectory() as data_dir,
            tempfile.TemporaryDirectory() as work_dir,
        ):
            work = Path(work_dir)
            (work / "report.pdf").write_text("PDF", encoding="utf-8")
            (work / "photo.jpg").write_text("JPG", encoding="utf-8")

            root, ctx, app = self._create_tk_app(data_dir)
            try:
                app.selected_folder = str(work)
                app.organize_view.set_folder(str(work))
                app.refresh_preview()
                _pump_until_idle(root, app)

                with (
                    patch("src.presentation.app.confirm_organize", return_value=True) as mock_conf,
                    patch("src.presentation.app.show_info") as mock_info,
                ):
                    app.run_organize()
                    _pump_until_idle(root, app)
                # Confirm dialog received enriched metadata.
                self.assertEqual(mock_conf.call_args.kwargs["folder_name"], work.name)
                self.assertEqual(
                    mock_conf.call_args.kwargs["undo_available"], app.platform_undo_supported
                )
                # Completion dialog mentions History/Undo status.
                self.assertIn("Organized 2 file(s)", app.organize_view.banner._text_var.get())
                self.assertIn("Folder is up to date", app.organize_view.banner._text_var.get())
                self.assertEqual(app.organize_view.step_bar.active_index, 4)
                self.assertIsNone(app._post_organize_banner)
                mock_info.assert_called_once()

                # Manual Refresh clears the completion state and returns to normal preview step.
                app.refresh_preview()
                _pump_until_idle(root, app)
                self.assertNotIn("Organized 2 file(s)", app.organize_view.banner._text_var.get())
                self.assertNotEqual(app.organize_view.step_bar.active_index, 4)
            finally:
                self._teardown_app(root, ctx, app)

    def test_error_handler_appends_plain_english_recovery_hint(self) -> None:
        with tempfile.TemporaryDirectory() as data_dir:
            root, ctx, app = self._create_tk_app(data_dir)
            try:
                with patch("src.presentation.app.show_error") as mock_err:
                    app._handle_error("Organize", PermissionError("file in use"))
                _parent, title, message = mock_err.call_args.args
                self.assertEqual(title, "Organize Failed")
                self.assertIn("file in use", message)
                self.assertIn("Close any app", message)
            finally:
                self._teardown_app(root, ctx, app)


if __name__ == "__main__":
    unittest.main()
