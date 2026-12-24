"""Deterministic regression tests for WP4-C1 concurrency fixes and GUI polish."""

from __future__ import annotations

import contextlib
import logging
import tempfile
import threading
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch

from src.core.models import (
    DryRunResult,
    OperationCancelledError,
    OperationPhase,
    OrganizationPlan,
)
from src.infrastructure.storage import StorageError
from src.presentation import DARK_PALETTE, LIGHT_PALETTE, FileOrganizerV2App, build_startup_context
from src.presentation.theme import apply_ttk_theme
from src.services.history_service import (
    RecoveryReport,
    UndoPersistenceError,
    UndoResult,
    UndoStatus,
    UnresolvedUndoJournalError,
)


def _close_logger(logger: logging.Logger) -> None:
    for handler in list(logger.handlers):
        handler.close()
        logger.removeHandler(handler)


def _create_file(folder: Path, name: str, content: str = "sample") -> Path:
    path = folder / name
    path.write_text(content, encoding="utf-8")
    return path


def _join_and_poll(root: tk.Tk, app: FileOrganizerV2App, timeout: float = 5.0) -> None:
    """Deterministically join the active worker thread, then pump the UI queue once."""
    worker = app._active_worker
    if worker is not None:
        worker.join(timeout=timeout)
        if worker.is_alive():
            raise AssertionError(f"Worker thread {worker.name!r} did not finish in {timeout}s")
    app._poll_queue()
    root.update_idletasks()


def _widget_state(widget: tk.Widget) -> str:
    return str(widget.cget("state"))


class TestWP4C1UndoRecoveryConcurrency(unittest.TestCase):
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

    def _seed_organized_operation(self, app: FileOrganizerV2App, work_dir: Path) -> str:
        _create_file(work_dir, "report.pdf", "PDF-DATA")
        plan = app.organizer_service.create_plan(work_dir)
        app.organizer_service.execute_plan(plan)
        op_id = app.organizer_service.last_operation_id
        assert op_id is not None
        app.refresh_history()
        return op_id

    def test_history_nav_during_active_undo_defers_and_coalesces_refresh(self):
        with tempfile.TemporaryDirectory() as data_dir, tempfile.TemporaryDirectory() as work_dir:
            work = Path(work_dir)
            root, ctx, app = self._create_tk_app(data_dir)
            try:
                op_id = self._seed_organized_operation(app, work)
                undo_entered = threading.Event()
                release_undo = threading.Event()
                real_undo = app.history_service.undo_operation
                load_calls = 0
                recover_calls = 0
                real_load = app.history_service.load_operations
                real_recover = app.history_service.recover_pending_undo

                def gated_undo(target_id: str) -> UndoResult:
                    undo_entered.set()
                    if not release_undo.wait(timeout=5.0):
                        raise TimeoutError("release_undo was never signaled")
                    return real_undo(target_id)

                def tracked_load():
                    nonlocal load_calls
                    load_calls += 1
                    return real_load()

                def tracked_recover():
                    nonlocal recover_calls
                    recover_calls += 1
                    return real_recover()

                with (
                    patch.object(app.history_service, "undo_operation", side_effect=gated_undo),
                    patch.object(app.history_service, "load_operations", side_effect=tracked_load),
                    patch.object(
                        app.history_service, "recover_pending_undo", side_effect=tracked_recover
                    ),
                    patch("src.presentation.app.confirm_undo", return_value=True),
                    patch("src.presentation.app.show_info"),
                ):
                    app.run_undo(op_id)
                    self.assertTrue(undo_entered.wait(timeout=5.0))

                    # Repeated History navigations & direct refresh calls while Undo runs.
                    app.show_view("history")
                    app.show_view("organize")
                    app.show_view("history")
                    app.refresh_history()
                    app._refresh_current_view()

                    # Zero concurrent history reads or recovery calls while Undo is active.
                    self.assertEqual(load_calls, 0)
                    self.assertEqual(recover_calls, 0)
                    self.assertTrue(app._pending_history_refresh)
                    self.assertIn("Undo is in progress", app.history_view.banner._text_var.get())
                    self.assertIn(
                        "refresh automatically when it finishes",
                        app.history_view.banner._text_var.get(),
                    )

                    # Release Undo and let completion run on the main thread.
                    release_undo.set()
                    _join_and_poll(root, app)

                # Exactly ONE coalesced refresh occurred after Undo completed.
                self.assertEqual(load_calls, 1)
                self.assertFalse(app._pending_history_refresh)
                self.assertEqual(app.history_view.tree.get_children(), (op_id,))
                updated_record = app._history_cache[op_id]
                self.assertEqual(updated_record.undo_status, UndoStatus.UNDONE)
                self.assertTrue((work / "report.pdf").exists())
            finally:
                self._teardown_app(root, ctx, app)

    def test_deferred_refresh_runs_after_ordinary_undo_failure(self):
        with tempfile.TemporaryDirectory() as data_dir, tempfile.TemporaryDirectory() as work_dir:
            work = Path(work_dir)
            root, ctx, app = self._create_tk_app(data_dir)
            try:
                op_id = self._seed_organized_operation(app, work)
                undo_entered = threading.Event()
                release_undo = threading.Event()
                load_calls = 0
                real_load = app.history_service.load_operations

                def failing_undo(_target_id: str) -> UndoResult:
                    undo_entered.set()
                    release_undo.wait(timeout=5.0)
                    raise RuntimeError("simulated undo failure")

                def tracked_load():
                    nonlocal load_calls
                    load_calls += 1
                    return real_load()

                with (
                    patch.object(app.history_service, "undo_operation", side_effect=failing_undo),
                    patch.object(app.history_service, "load_operations", side_effect=tracked_load),
                    patch("src.presentation.app.confirm_undo", return_value=True),
                    patch("src.presentation.app.show_error") as mock_err,
                ):
                    app.run_undo(op_id)
                    self.assertTrue(undo_entered.wait(timeout=5.0))
                    app.show_view("history")
                    self.assertEqual(load_calls, 0)
                    self.assertTrue(app._pending_history_refresh)

                    release_undo.set()
                    _join_and_poll(root, app)

                mock_err.assert_called_once()
                self.assertEqual(load_calls, 1)
                self.assertFalse(app._pending_history_refresh)
            finally:
                self._teardown_app(root, ctx, app)

    def test_unresolved_journal_protected_and_no_stale_reload_on_undo_errors(self):
        for exc_factory, expected_dialog in (
            (
                lambda: UnresolvedUndoJournalError(
                    "unresolved journal present",
                    report=RecoveryReport(unresolved_operations=("op-stuck",)),
                ),
                "src.presentation.app.show_warning",
            ),
            (
                lambda: UndoPersistenceError(
                    "history save failed",
                    operation_id="op-stuck",
                    restored_files=(),
                    unrestored_files=(),
                    undo_status=UndoStatus.UNDONE,
                    persistence_error=StorageError("disk full"),
                    journal_retained=True,
                    manual_recovery_required=False,
                ),
                "src.presentation.app.show_error",
            ),
        ):
            with (
                self.subTest(error_type=type(exc_factory()).__name__),
                tempfile.TemporaryDirectory() as data_dir,
                tempfile.TemporaryDirectory() as work_dir,
            ):
                work = Path(work_dir)
                root, ctx, app = self._create_tk_app(data_dir)
                try:
                    op_id = self._seed_organized_operation(app, work)
                    journal_path = app.history_service.journal_path
                    journal_path.parent.mkdir(parents=True, exist_ok=True)
                    raw_journal = b'{"unresolved": true}'
                    journal_path.write_bytes(raw_journal)

                    undo_entered = threading.Event()
                    release_undo = threading.Event()
                    load_calls = 0
                    recover_calls = 0

                    def failing_undo(
                        _target_id: str,
                        _entered: threading.Event = undo_entered,
                        _release: threading.Event = release_undo,
                        _factory=exc_factory,
                    ):
                        _entered.set()
                        _release.wait(timeout=5.0)
                        raise _factory()

                    def spy_load():
                        nonlocal load_calls
                        load_calls += 1
                        return ()

                    def spy_recover():
                        nonlocal recover_calls
                        recover_calls += 1
                        return RecoveryReport()

                    with (
                        patch.object(
                            app.history_service, "undo_operation", side_effect=failing_undo
                        ),
                        patch.object(app.history_service, "load_operations", side_effect=spy_load),
                        patch.object(
                            app.history_service,
                            "recover_pending_undo",
                            side_effect=spy_recover,
                        ),
                        patch("src.presentation.app.confirm_undo", return_value=True),
                        patch(expected_dialog) as mock_dialog,
                    ):
                        app.run_undo(op_id)
                        self.assertTrue(undo_entered.wait(timeout=5.0))
                        app.show_view("history")
                        self.assertEqual(load_calls, 0)
                        self.assertEqual(recover_calls, 0)

                        release_undo.set()
                        _join_and_poll(root, app)

                    mock_dialog.assert_called_once()
                    # Stale history must NOT be reloaded after blocking Undo error.
                    self.assertEqual(load_calls, 0)
                    self.assertEqual(recover_calls, 0)
                    self.assertFalse(app._pending_history_refresh)
                    self.assertTrue(app.recovery_state.is_blocked)
                    self.assertTrue(app.history_view._blocked)
                    self.assertEqual(app.history_view.tree.get_children(), ())
                    # Journal bytes must remain completely untouched.
                    self.assertEqual(journal_path.read_bytes(), raw_journal)
                finally:
                    self._teardown_app(root, ctx, app)

    def test_preview_dry_run_and_organize_defer_history_refresh_until_idle(self):
        with tempfile.TemporaryDirectory() as data_dir, tempfile.TemporaryDirectory() as work_dir:
            work = Path(work_dir)
            _create_file(work, "alpha.txt", "a")
            root, ctx, app = self._create_tk_app(data_dir)
            try:
                app.selected_folder = str(work)
                app.organize_view.set_folder(str(work))
                real_load = app.history_service.load_operations
                real_recover = app.history_service.recover_pending_undo

                for op_label in ("Preview", "Dry Run", "Organize"):
                    with self.subTest(op=op_label):
                        entered = threading.Event()
                        release = threading.Event()
                        load_calls = 0
                        recover_calls = 0

                        def tracked_load():
                            nonlocal load_calls
                            load_calls += 1
                            return real_load()

                        def tracked_recover():
                            nonlocal recover_calls
                            recover_calls += 1
                            return real_recover()

                        def make_worker(
                            label: str,
                            _entered: threading.Event = entered,
                            _release: threading.Event = release,
                        ):
                            def fn():
                                _entered.set()
                                _release.wait(timeout=5.0)
                                if label == "Preview":
                                    return OrganizationPlan(root=work, scanned_files=(), entries=())
                                if label == "Dry Run":
                                    return DryRunResult(
                                        plan=OrganizationPlan(
                                            root=work, scanned_files=(), entries=()
                                        )
                                    )
                                return []

                            return fn

                        with (
                            patch.object(
                                app.history_service, "load_operations", side_effect=tracked_load
                            ),
                            patch.object(
                                app.history_service,
                                "recover_pending_undo",
                                side_effect=tracked_recover,
                            ),
                            patch("src.presentation.app.show_info"),
                            patch("src.presentation.app.show_error") as mock_err,
                        ):
                            started = app._start_worker(
                                op_label, make_worker(op_label), cancel_event=None
                            )
                            self.assertTrue(started)
                            self.assertTrue(entered.wait(timeout=5.0))

                            app.show_view("history")
                            app.show_view("history")
                            self.assertEqual(load_calls, 0)
                            self.assertEqual(recover_calls, 0)
                            self.assertTrue(app._pending_history_refresh)

                            release.set()
                            _join_and_poll(root, app)
                            mock_err.assert_not_called()

                        self.assertEqual(load_calls, 1)
                        self.assertFalse(app._pending_history_refresh)
            finally:
                self._teardown_app(root, ctx, app)


class TestWP4C1SettingsBusyAndThemePolish(unittest.TestCase):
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

    def test_settings_controls_disable_during_active_op_and_restore_on_all_outcomes(self):
        with tempfile.TemporaryDirectory() as data_dir:
            root, ctx, app = self._create_tk_app(data_dir)
            try:
                all_controls = (
                    *app.settings_view.theme_radiobuttons,
                    *app.settings_view.strategy_radiobuttons,
                    app.settings_view.clear_folder_button,
                )
                self.assertEqual(len(app.settings_view.theme_radiobuttons), 3)
                self.assertEqual(len(app.settings_view.strategy_radiobuttons), 2)
                for widget in all_controls:
                    self.assertEqual(_widget_state(widget), "normal")

                for outcome in ("success", "cancel", "error"):
                    with self.subTest(outcome=outcome):
                        entered = threading.Event()
                        release = threading.Event()

                        def worker_fn(
                            mode: str = outcome,
                            _entered: threading.Event = entered,
                            _release: threading.Event = release,
                        ):
                            _entered.set()
                            _release.wait(timeout=5.0)
                            if mode == "cancel":
                                raise OperationCancelledError(
                                    "cancelled", phase=OperationPhase.SCANNING
                                )
                            if mode == "error":
                                raise RuntimeError("boom")
                            return None

                        with (
                            patch("src.presentation.app.show_info"),
                            patch("src.presentation.app.show_error"),
                        ):
                            self.assertTrue(
                                app._start_worker(
                                    "Preview", worker_fn, cancel_event=threading.Event()
                                )
                            )
                            self.assertTrue(entered.wait(timeout=5.0))
                            for widget in all_controls:
                                self.assertEqual(_widget_state(widget), "disabled")

                            release.set()
                            _join_and_poll(root, app)

                        for widget in all_controls:
                            self.assertEqual(_widget_state(widget), "normal")
            finally:
                self._teardown_app(root, ctx, app)

    def test_light_and_dark_disabled_button_and_radiobutton_styles(self):
        try:
            root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(f"Tk display unavailable: {error}")
        root.withdraw()
        try:
            for palette in (LIGHT_PALETTE, DARK_PALETTE):
                with self.subTest(theme=palette.name):
                    style = apply_ttk_theme(root, palette)

                    for btn_style in ("Accent.TButton", "Danger.TButton"):
                        for opt, expected in (
                            ("background", palette.disabled_bg),
                            ("foreground", palette.disabled_fg),
                            ("bordercolor", palette.border),
                            ("lightcolor", palette.disabled_bg),
                            ("darkcolor", palette.disabled_bg),
                        ):
                            entries = dict(style.map(btn_style, opt))
                            self.assertEqual(
                                entries.get("disabled"),
                                expected,
                                f"{palette.name} {btn_style} {opt} disabled mismatch",
                            )

                    ind_bg = dict(style.map("TRadiobutton", "indicatorbackground"))
                    self.assertEqual(ind_bg.get("selected"), palette.accent)
                    self.assertEqual(ind_bg.get("!selected"), palette.input_bg)
                    self.assertEqual(ind_bg.get("disabled"), palette.disabled_bg)
                    self.assertNotEqual(ind_bg.get("selected"), ind_bg.get("!selected"))

                    ind_fg = dict(style.map("TRadiobutton", "indicatorforeground"))
                    self.assertEqual(ind_fg.get("selected"), palette.accent_text)
                    self.assertEqual(ind_fg.get("disabled"), palette.disabled_fg)

                    for border_opt in ("upperbordercolor", "lowerbordercolor"):
                        bmap = dict(style.map("TRadiobutton", border_opt))
                        self.assertEqual(bmap.get("selected"), palette.accent)
                        self.assertEqual(bmap.get("disabled"), palette.border)
                        self.assertEqual(bmap.get("!selected"), palette.text_muted)

                    # Confirm theme switch works live with SettingsView helper.
                    self.assertIsNotNone(style.configure("TRadiobutton", "indicatorbackground"))
        finally:
            root.destroy()
