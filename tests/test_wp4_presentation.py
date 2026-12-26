"""Tests for WP4 modular presentation layer, startup recovery, themes, and workers."""

from __future__ import annotations

import contextlib
import logging
import os
import tempfile
import threading
import time
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch

from src import gui as legacy_gui
from src.core.constants import CATEGORY_ORDER, COMPOUND_EXTENSIONS
from src.core.executor import PlanExecutionError
from src.core.models import (
    DuplicateStrategy,
    OperationCancelledError,
    OperationPhase,
    ProgressEvent,
)
from src.infrastructure.storage import StorageError
from src.presentation import (
    DARK_PALETTE,
    LIGHT_PALETTE,
    FileOrganizerV2App,
    build_startup_context,
    detect_system_theme,
    resolve_palette,
)
from src.presentation.viewmodels import (
    StartupRecoveryState,
    format_bytes,
    format_history_rows,
    format_operation_details,
    format_plan_rows,
    format_plan_summary,
    format_progress_text,
    format_rules_rows,
    format_timestamp,
    format_undo_result,
)
from src.services import (
    HistoryService,
    OrganizerService,
    SettingsService,
    ThemePreference,
    UndoJournalEntry,
    UndoResult,
    UndoStatus,
    UnresolvedUndoJournalError,
)


def _create_file(folder: Path, name: str, content: str = "sample") -> Path:
    path = folder / name
    path.write_text(content, encoding="utf-8")
    return path


def _close_logger(logger: logging.Logger) -> None:
    for handler in list(logger.handlers):
        handler.close()
        logger.removeHandler(handler)


def _pump_until_idle(root: tk.Tk, app: FileOrganizerV2App, timeout: float = 5.0) -> None:
    """Pump Tk events and queue polling on the main thread until worker completes."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app._poll_queue()
        root.update_idletasks()
        if app._active_op is None and app._event_queue.empty():
            return
        time.sleep(0.01)
    raise AssertionError(f"Background operation {app._active_op!r} did not finish in {timeout}s")


class TestWP4ViewModelsAndTheme(unittest.TestCase):
    def test_formatters_and_rules_match_core_constants(self):
        self.assertEqual(format_bytes(None), "—")
        self.assertEqual(format_bytes(512), "512 B")
        self.assertEqual(format_bytes(2048), "2.0 KB")
        self.assertEqual(format_timestamp(None), "—")
        self.assertEqual(format_timestamp("not-a-date"), "not-a-date")

        rules = format_rules_rows()
        self.assertEqual([r.category for r in rules], CATEGORY_ORDER)
        archives = next(r for r in rules if r.category == "Archives")
        for ext in COMPOUND_EXTENSIONS:
            self.assertIn(ext, archives.notes)

        msg, pct = format_progress_text(
            ProgressEvent(OperationPhase.EXECUTING, 3, 6, current_file="a.pdf")
        )
        self.assertIn("Organizing", msg)
        self.assertIn("3 / 6", msg)
        self.assertIn("a.pdf", msg)
        self.assertEqual(pct, 50.0)

        msg_unknown, pct_unknown = format_progress_text(
            ProgressEvent(OperationPhase.SCANNING, 12, None)
        )
        self.assertIn("Scanning", msg_unknown)
        self.assertIsNone(pct_unknown)

        res_text = format_undo_result(
            UndoResult(
                operation_id="op1",
                restored_files=(),
                failed_files=(),
                undo_status=UndoStatus.NOT_UNDOABLE,
                history_persisted=False,
            )
        )
        self.assertIn("History saved:  No", res_text)

    def test_plan_and_history_row_formatters(self):
        with tempfile.TemporaryDirectory() as data_dir, tempfile.TemporaryDirectory() as work_dir:
            root = Path(work_dir)
            _create_file(root, "photo.jpg", "img")
            _create_file(root, "report.pdf", "pdf")
            history = HistoryService(base_dir=data_dir)
            service = OrganizerService(history_service=history)
            plan = service.create_plan(root)

            rows = format_plan_rows(plan)
            self.assertEqual(len(rows), 2)
            summary_dry = format_plan_summary(plan, dry_run=True)
            self.assertIn("Dry Run", summary_dry)
            self.assertIn("2 ready to move", summary_dry)

            service.execute_plan(plan)
            records = history.load_operations()
            win_rows = format_history_rows(records, platform_undo_supported=True)
            posix_rows = format_history_rows(records, platform_undo_supported=False)
            self.assertTrue(win_rows[0].can_undo)
            self.assertFalse(posix_rows[0].can_undo)
            self.assertIn("POSIX", posix_rows[0].undo_label)

            details = format_operation_details(records[0])
            self.assertIn(records[0].operation_id, details)
            self.assertIn("report.pdf", details)

    def test_theme_resolution_and_system_fallback(self):
        self.assertEqual(resolve_palette(ThemePreference.LIGHT), LIGHT_PALETTE)
        self.assertEqual(resolve_palette(ThemePreference.DARK), DARK_PALETTE)
        with patch("src.presentation.theme.os.name", "posix"):
            self.assertEqual(detect_system_theme(), "light")
            self.assertEqual(resolve_palette(ThemePreference.SYSTEM), LIGHT_PALETTE)
        with patch("src.presentation.theme.detect_system_theme", return_value="dark"):
            self.assertEqual(resolve_palette(ThemePreference.SYSTEM), DARK_PALETTE)

    def test_startup_recovery_state_is_blocked(self):
        self.assertFalse(StartupRecoveryState("ok", "Ready").is_blocked)
        self.assertFalse(StartupRecoveryState("recovered", "Done").is_blocked)
        self.assertTrue(StartupRecoveryState("unresolved", "Blocked").is_blocked)
        self.assertTrue(StartupRecoveryState("error", "Failed").is_blocked)

    def test_gui_start_app_delegates_to_v2(self):
        with patch("src.presentation.start_v2_app") as mock_v2:
            legacy_gui.start_app()
        mock_v2.assert_called_once_with()


class TestWP4StartupRecovery(unittest.TestCase):
    def test_startup_reconciles_resolvable_journal_before_history_load(self):
        with tempfile.TemporaryDirectory() as data_dir, tempfile.TemporaryDirectory() as work_dir:
            root = Path(work_dir)
            src = _create_file(root, "doc.pdf", "alpha")
            history = HistoryService(base_dir=data_dir)
            service = OrganizerService(history_service=history)
            service.execute_plan(service.create_plan(root))
            op_id = service.last_operation_id
            assert op_id is not None
            op = history.get_operation(op_id)
            assert op is not None and op.root_identity is not None

            os.rename(root / "Documents" / "doc.pdf", src)
            history._save_journal(
                UndoJournalEntry(
                    operation_id=op_id,
                    started_at=op.timestamp,
                    root_folder=op.root_folder,
                    root_identity=op.root_identity,
                    current_move_index=0,
                    attempted_indices=(0,),
                )
            )

            ctx = build_startup_context(base_dir=data_dir)
            try:
                self.assertEqual(ctx.recovery_state.status, "recovered")
                self.assertFalse(ctx.recovery_state.is_blocked)
                self.assertFalse(ctx.history_service.journal_path.exists())
                rec = ctx.history_service.get_operation(op_id)
                assert rec is not None
                self.assertEqual(rec.undo_status, UndoStatus.UNDONE)
            finally:
                _close_logger(ctx.logger)

    def test_startup_preserves_corrupt_journal_and_blocks_undo(self):
        with tempfile.TemporaryDirectory() as data_dir:
            journal_path = Path(data_dir) / "history" / "history.undo_journal.json"
            journal_path.parent.mkdir(parents=True, exist_ok=True)
            raw = b"{corrupt-wal"
            journal_path.write_bytes(raw)

            ctx = build_startup_context(base_dir=data_dir)
            try:
                self.assertEqual(ctx.recovery_state.status, "unresolved")
                self.assertTrue(ctx.recovery_state.is_blocked)
                self.assertEqual(journal_path.read_bytes(), raw)
            finally:
                _close_logger(ctx.logger)

    def test_startup_surfaces_storage_error_instead_of_swallowing(self):
        with tempfile.TemporaryDirectory() as data_dir:
            with patch.object(
                HistoryService,
                "recover_pending_undo",
                side_effect=StorageError("journal unreadable"),
            ):
                ctx = build_startup_context(base_dir=data_dir)
            try:
                self.assertEqual(ctx.recovery_state.status, "error")
                self.assertTrue(ctx.recovery_state.is_blocked)
                self.assertIn("journal unreadable", ctx.recovery_state.message)
            finally:
                _close_logger(ctx.logger)


class TestWP4RealTkAppIntegration(unittest.TestCase):
    def _create_tk_app(self, data_dir: str):
        try:
            root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(f"Tk display unavailable: {error}")
        root.withdraw()
        ctx = build_startup_context(base_dir=data_dir)
        app = FileOrganizerV2App(root, ctx)
        return (root, ctx, app)

    def _teardown_app(self, root: tk.Tk, ctx, app: FileOrganizerV2App) -> None:
        if app._active_worker is not None:
            app._active_worker.join(timeout=3.0)
        if app._poll_job is not None:
            with contextlib.suppress(tk.TclError):
                root.after_cancel(app._poll_job)
            app._poll_job = None
        root.destroy()
        _close_logger(ctx.logger)

    def test_navigation_theme_persistence_and_settings_sync(self):
        with tempfile.TemporaryDirectory() as data_dir:
            root, ctx, app = self._create_tk_app(data_dir)
            try:
                for view_name in ("organize", "history", "rules", "settings"):
                    app.show_view(view_name)
                    self.assertEqual(app.current_view_name, view_name)

                # Live theme switch persists via SettingsService.
                app.set_theme_preference(ThemePreference.DARK)
                self.assertEqual(app.palette, DARK_PALETTE)
                self.assertEqual(
                    SettingsService(base_dir=data_dir).load().theme, ThemePreference.DARK
                )

                # Duplicate strategy switch persists & syncs both views.
                app.set_duplicate_strategy(DuplicateStrategy.SKIP)
                self.assertEqual(app.organize_view.strategy_var.get(), "skip")
                self.assertEqual(app.settings_view.strategy_var.get(), "skip")
                self.assertEqual(
                    SettingsService(base_dir=data_dir).load().duplicate_strategy,
                    DuplicateStrategy.SKIP,
                )

                # Close guard blocks exit while an operation is active.
                app._active_op = "Organize"
                with patch("src.presentation.app.show_warning") as mock_warn:
                    app.close_application()
                mock_warn.assert_called_once()
                app._active_op = None
            finally:
                self._teardown_app(root, ctx, app)

    def test_end_to_end_dry_run_organize_undo_via_background_workers(self):
        with tempfile.TemporaryDirectory() as data_dir, tempfile.TemporaryDirectory() as work_dir:
            work = Path(work_dir)
            f1 = _create_file(work, "report.pdf", "PDF")
            f2 = _create_file(work, "photo.jpg", "JPG")
            root, ctx, app = self._create_tk_app(data_dir)
            try:
                app.selected_folder = str(work)
                app.organize_view.set_folder(str(work))

                # 1. Background Dry Run creates NO folders and NO history.
                with patch("src.presentation.app.show_info") as mock_info:
                    app.run_dry_run()
                    self.assertIsNotNone(app._active_worker)
                    assert app._active_worker is not None
                    self.assertFalse(app._active_worker.daemon)
                    # Conflicting operation refused while active.
                    self.assertFalse(app._start_worker("Undo", lambda: None, cancel_event=None))
                    _pump_until_idle(root, app)
                mock_info.assert_called_once()
                self.assertFalse((work / "Documents").exists())
                self.assertEqual(app.history_service.load_operations(), ())

                # 2. Background Organize moves files and persists history.
                with (
                    patch("src.presentation.app.confirm_organize", return_value=True),
                    patch("src.presentation.app.show_info") as mock_org_info,
                ):
                    app.run_organize()
                    _pump_until_idle(root, app)
                mock_org_info.assert_called_once()
                self.assertFalse(f1.exists())
                self.assertFalse(f2.exists())
                self.assertEqual((work / "Documents" / "report.pdf").read_text("utf-8"), "PDF")
                self.assertEqual((work / "Images" / "photo.jpg").read_text("utf-8"), "JPG")

                op_id = app.organizer_service.last_operation_id
                assert op_id is not None

                # 3. Background Persistent Undo restores files cleanly.
                with (
                    patch("src.presentation.app.confirm_undo", return_value=True),
                    patch("src.presentation.app.show_info") as mock_undo_info,
                ):
                    app.run_undo(op_id)
                    _pump_until_idle(root, app)
                mock_undo_info.assert_called_once()
                self.assertEqual(f1.read_text("utf-8"), "PDF")
                self.assertEqual(f2.read_text("utf-8"), "JPG")
            finally:
                self._teardown_app(root, ctx, app)

    def test_blocked_recovery_hides_stale_history_and_error_handlers_surface_failures(self):
        with tempfile.TemporaryDirectory() as data_dir:
            journal_path = Path(data_dir) / "history" / "history.undo_journal.json"
            journal_path.parent.mkdir(parents=True, exist_ok=True)
            raw = b"{unresolved-wal"
            journal_path.write_bytes(raw)

            root, ctx, app = self._create_tk_app(data_dir)
            try:
                self.assertTrue(app.recovery_state.is_blocked)
                self.assertTrue(app.history_view._blocked)
                self.assertEqual(app.history_view.tree.get_children(), ())
                # Attempted Undo refused without touching journal.
                with patch("src.presentation.app.show_error") as mock_err:
                    app.run_undo("any-op")
                mock_err.assert_called_once()
                self.assertEqual(journal_path.read_bytes(), raw)

                # Cancellation with incomplete rollback reports warning (not success).
                cancel_err = OperationCancelledError(
                    "cancelled",
                    phase=OperationPhase.EXECUTING,
                    moved_files=[{"source": Path("a.pdf")}],
                    restored_files=[],
                    unrestored_files=[{"source": Path("a.pdf")}],
                )
                with patch("src.presentation.app.show_warning") as mock_warn:
                    app._handle_error("Organize", cancel_err)
                mock_warn.assert_called_once()
                self.assertIn("incomplete rollback", app.status_var.get().lower())

                # PlanExecutionError reported explicitly.
                plan_err = PlanExecutionError(
                    "partial failure",
                    moved_files=[{"source": Path("a.pdf")}],
                    restored_files=[],
                    unrestored_files=[{"source": Path("a.pdf")}],
                )
                with patch("src.presentation.app.show_error") as mock_plan_err:
                    app._handle_error("Organize", plan_err)
                mock_plan_err.assert_called_once()

                # UnresolvedUndoJournalError flips app into blocked state cleanly.
                from src.services.history_service import RecoveryReport

                unresolved = UnresolvedUndoJournalError(
                    "journal stuck",
                    report=RecoveryReport(unresolved_operations=("op-x",)),
                )
                with patch("src.presentation.app.show_warning") as mock_j_warn:
                    app._handle_error("Undo", unresolved)
                mock_j_warn.assert_called_once()
                self.assertTrue(app.history_view._blocked)
                self.assertEqual(journal_path.read_bytes(), raw)

                # Worker thread exceptions are routed through queue (no direct Tk call).
                done_flag = threading.Event()

                def fail_worker():
                    done_flag.set()
                    raise RuntimeError("worker boom")

                with patch("src.presentation.app.show_error") as mock_w_err:
                    app._start_worker("Preview", fail_worker, cancel_event=None)
                    self.assertTrue(done_flag.wait(timeout=2.0))
                    _pump_until_idle(root, app)
                mock_w_err.assert_called_once()
            finally:
                self._teardown_app(root, ctx, app)
