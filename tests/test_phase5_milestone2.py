"""Phase 5 Milestone 2 regression tests: post-action nav, empty states, filter & quarantine clarity."""

from __future__ import annotations

import contextlib
import tempfile
import time
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch

from src.core.duplicates import (
    DuplicateFileEntry,
    DuplicateGroup,
    DuplicateScanResult,
    DuplicateScanStatus,
)
from src.core.models import (
    DuplicateStrategy,
    FileItem,
    OrganizationPlan,
    PlanEntry,
    PlanStatus,
    SourceIdentity,
)
from src.core.quarantine import (
    QuarantinePlan,
    QuarantinePlanItem,
    QuarantineResult,
    QuarantineStatus,
)
from src.presentation.app import FileOrganizerV2App, build_startup_context
from src.presentation.dialogs import QuarantineConfirmDialog
from src.presentation.theme import LIGHT_PALETTE
from src.services.history_service import (
    HistoryOperationStatus,
    MovedFileRecord,
    OperationRecord,
    UndoStatus,
)


def _pump_until_idle(root: tk.Tk, app: FileOrganizerV2App, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while app._active_op is not None and time.monotonic() < deadline:
        root.update()
        time.sleep(0.01)
    root.update()
    if app._active_op is not None:
        raise TimeoutError(f"Worker {app._active_op!r} did not finish within {timeout}s")


def _sample_plan(root_dir: Path, *, empty: bool = False) -> OrganizationPlan:
    if empty:
        return OrganizationPlan(
            root=root_dir,
            scanned_files=(),
            entries=(),
            duplicate_strategy=DuplicateStrategy.RENAME,
        )
    item = FileItem(path=root_dir / "a.pdf", name="a.pdf", category="Documents", size_bytes=120)
    return OrganizationPlan(
        root=root_dir,
        scanned_files=(item,),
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
        ),
    )


def _sample_history_record(root_dir: Path, op_id: str = "op-001") -> OperationRecord:
    return OperationRecord(
        operation_id=op_id,
        timestamp="2026-12-29T10:00:00+00:00",
        root_folder=str(root_dir),
        status=HistoryOperationStatus.COMPLETED,
        undo_status=UndoStatus.NOT_UNDONE,
        moves=(
            MovedFileRecord(
                source=str(root_dir / "report.pdf"),
                destination=str(root_dir / "Documents" / "report.pdf"),
                category="Documents",
            ),
        ),
    )


def _sample_dup_result(root_dir: Path) -> DuplicateScanResult:
    digest = "a" * 64
    f1 = DuplicateFileEntry(
        path=str(root_dir / "one.bin"),
        filename="one.bin",
        size_bytes=2048,
        modified_timestamp_iso="2026-12-29T09:00:00+00:00",
        identity=SourceIdentity(dev=1, ino=101, size_bytes=2048, mtime_ns=1),
    )
    f2 = DuplicateFileEntry(
        path=str(root_dir / "two.bin"),
        filename="two.bin",
        size_bytes=2048,
        modified_timestamp_iso="2026-12-29T09:01:00+00:00",
        identity=SourceIdentity(dev=1, ino=102, size_bytes=2048, mtime_ns=2),
    )
    return DuplicateScanResult(
        status=DuplicateScanStatus.COMPLETED,
        root_folder=str(root_dir),
        groups=(DuplicateGroup(group_id="G001", sha256=digest, size_bytes=2048, files=(f1, f2)),),
        files_examined=2,
        unique_size_skipped_count=0,
        candidate_files_count=2,
        candidate_bytes=4096,
        files_hashed=2,
        files_skipped=0,
        files_inaccessible=0,
        directories_skipped=0,
        hard_link_alias_count=0,
        total_duration_seconds=0.01,
    )


def _sample_quarantine_plan(root_dir: Path, *, remaining: int = 1) -> QuarantinePlan:
    digest = "b" * 64
    q_root = root_dir / ".file_organizer_quarantine"
    op_dir = q_root / "op-q1"
    return QuarantinePlan(
        operation_id="op-q1",
        root_folder=str(root_dir),
        quarantine_root=str(q_root),
        operation_dir=str(op_dir),
        items=(
            QuarantinePlanItem(
                group_id="G001",
                sha256=digest,
                source_path=str(root_dir / "copy.bin"),
                destination_path=str(op_dir / "copy.bin"),
                filename="copy.bin",
                size_bytes=2048,
                expected_identity=SourceIdentity(dev=1, ino=202, size_bytes=2048, mtime_ns=3),
            ),
        ),
        affected_group_remaining=(("G001", remaining),),
    )


class TestPhase5Milestone2(unittest.TestCase):
    """End-to-end Tk regression tests for Milestone 2 workflows."""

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

    def test_organize_completion_offers_view_in_history_and_preserves_banner(self) -> None:
        with (
            tempfile.TemporaryDirectory() as data_dir,
            tempfile.TemporaryDirectory() as work_dir,
        ):
            work = Path(work_dir)
            (work / "report.pdf").write_text("PDF", encoding="utf-8")
            root, ctx, app = self._create_tk_app(data_dir)
            try:
                app.show_view("organize")
                app.selected_folder = str(work)
                app.organize_view.set_folder(str(work))
                app.refresh_preview()
                _pump_until_idle(root, app)

                self.assertFalse(app.organize_view.banner._action_visible)
                with (
                    patch("src.presentation.app.confirm_organize", return_value=True),
                    patch("src.presentation.app.show_info"),
                ):
                    app.run_organize()
                    _pump_until_idle(root, app)

                banner = app.organize_view.banner
                self.assertTrue(banner._action_visible)
                self.assertEqual(str(banner.action_button.cget("text")), "View in History")
                saved_text = banner._text_var.get()
                self.assertIn("Organized 1 file(s)", saved_text)

                # Invoking View in History switches routes without re-running Organize.
                with patch.object(app, "run_organize") as mock_org:
                    banner.action_button.invoke()
                mock_org.assert_not_called()
                self.assertEqual(app.current_view_name, "history")

                # Switching back preserves completion banner and action until manual Refresh.
                app.show_view("organize")
                self.assertTrue(banner._action_visible)
                self.assertEqual(banner._text_var.get(), saved_text)

                app.refresh_preview()
                _pump_until_idle(root, app)
                self.assertFalse(banner._action_visible)
                self.assertNotIn("Organized 1 file(s)", banner._text_var.get())
            finally:
                self._teardown_app(root, ctx, app)

    def test_organize_guided_empty_states_cover_all_scenarios(self) -> None:
        with (
            tempfile.TemporaryDirectory() as data_dir,
            tempfile.TemporaryDirectory() as work_dir,
        ):
            work = Path(work_dir)
            root, ctx, app = self._create_tk_app(data_dir)
            try:
                view = app.organize_view
                self.assertEqual(view.empty_state_kind, "no_folder")
                assert view.empty_state.cta_button is not None
                self.assertEqual(str(view.empty_state.cta_button.cget("text")), "Browse...")

                # Folder selected with zero eligible files.
                view.set_folder(str(work))
                view.show_plan(_sample_plan(work, empty=True))
                self.assertEqual(view.empty_state_kind, "no_files")
                self.assertEqual(str(view.empty_state.cta_button.cget("text")), "Open Folder")

                # Plan has files, but filter hides all of them -> Clear Filters restores table.
                view.show_plan(_sample_plan(work, empty=False))
                self.assertIsNone(view.empty_state_kind)
                view.set_search("does-not-match.xyz")
                self.assertEqual(view.empty_state_kind, "filtered_empty")
                self.assertEqual(str(view.empty_state.cta_button.cget("text")), "Clear Filters")
                view.empty_state.cta_button.invoke()
                self.assertIsNone(view.empty_state_kind)
                self.assertEqual(view.visible_count, 1)

                # Busy/loading hides misleading empty states and suppresses CTA.
                view.update_controls(busy=True, has_folder=True, has_actionable=False)
                self.assertEqual(view.empty_state_kind, "loading")
                self.assertEqual(view.empty_state.cta_button.winfo_manager(), "")
                view.update_controls(busy=False, has_folder=True, has_actionable=True)
                self.assertIsNone(view.empty_state_kind)
            finally:
                self._teardown_app(root, ctx, app)

    def test_duplicates_quarantine_banner_action_and_filter_count_parity(self) -> None:
        with (
            tempfile.TemporaryDirectory() as data_dir,
            tempfile.TemporaryDirectory() as work_dir,
        ):
            work = Path(work_dir)
            root, ctx, app = self._create_tk_app(data_dir)
            try:
                view = app.duplicates_view
                self.assertEqual(view.active_filter_count(), 0)
                self.assertEqual(view._filter_section._title, "Search & Filters")
                self.assertFalse(view.safety_banner._action_visible)

                view.show_result(_sample_dup_result(work))
                # Whitespace search does not count as active.
                view.search_var.set("   ")
                self.assertEqual(view.active_filter_count(), 0)
                self.assertEqual(view._filter_section._title, "Search & Filters")

                view.search_var.set("one")
                self.assertEqual(view.active_filter_count(), 1)
                self.assertIn("(1 active)", view._filter_section._title)

                view.min_size_var.set("≥ 1 KB")
                view._apply_filters()
                self.assertEqual(view.active_filter_count(), 2)
                self.assertIn("(2 active)", view._filter_section._title)

                view.group_var.set("G001")
                view._apply_filters()
                self.assertEqual(view.active_filter_count(), 3)
                # Count remains visible when filter section is collapsed.
                view._filter_section.set_expanded(False)
                self.assertIn("(3 active)", str(view._filter_section.toggle_btn.cget("text")))

                view.clear_filters()
                self.assertEqual(view.active_filter_count(), 0)
                self.assertEqual(view._filter_section._title, "Search & Filters")

                # Quarantine completion adds contextual View in History button without deletion claim.
                q_res = QuarantineResult(
                    operation_id="op-q1",
                    status=QuarantineStatus.COMPLETED,
                    root_folder=str(work),
                    quarantine_dir=str(work / ".file_organizer_quarantine" / "op-q1"),
                    quarantined_files=(str(work / "two.bin"),),
                    message="Quarantined 1 file.",
                )
                with patch("src.presentation.app.show_info"):
                    app._handle_success("Quarantine", q_res)
                self.assertTrue(view.safety_banner._action_visible)
                self.assertIn("NOT deleted", view.safety_banner._text_var.get())
                self.assertEqual(
                    str(view.safety_banner.action_button.cget("text")), "View in History"
                )
                view.safety_banner.action_button.invoke()
                self.assertEqual(app.current_view_name, "history")

                # Clearing results clears any stale View in History button.
                app.clear_duplicates_results()
                self.assertFalse(view.safety_banner._action_visible)
            finally:
                self._teardown_app(root, ctx, app)

    def test_quarantine_confirm_dialog_accuracy_for_retained_copies(self) -> None:
        with (
            tempfile.TemporaryDirectory() as data_dir,
            tempfile.TemporaryDirectory() as work_dir,
        ):
            work = Path(work_dir)
            root, ctx, app = self._create_tk_app(data_dir)
            try:
                dlg_keep = QuarantineConfirmDialog(
                    root, LIGHT_PALETTE, _sample_quarantine_plan(work, remaining=1)
                )
                try:
                    self.assertIn("at least 1 verified physical copy", dlg_keep.summary_text)
                    self.assertIn("NOT permanently delete", dlg_keep.summary_text)
                    self.assertIn("does NOT free disk space", dlg_keep.summary_text)
                    self.assertIn("History → Undo", dlg_keep.summary_text)
                    self.assertIn("hard-link aliases", dlg_keep.summary_text)
                finally:
                    dlg_keep.destroy()

                dlg_zero = QuarantineConfirmDialog(
                    root, LIGHT_PALETTE, _sample_quarantine_plan(work, remaining=0)
                )
                try:
                    self.assertNotIn("at least", dlg_zero.summary_text)
                    self.assertIn("no copy retention is assumed", dlg_zero.summary_text)
                finally:
                    dlg_zero.destroy()
            finally:
                self._teardown_app(root, ctx, app)

    def test_analytics_open_folder_validates_target_safely(self) -> None:
        with (
            tempfile.TemporaryDirectory() as data_dir,
            tempfile.TemporaryDirectory() as work_dir,
        ):
            root, ctx, app = self._create_tk_app(data_dir)
            try:
                view = app.analytics_view
                self.assertEqual(str(view.open_folder_button.cget("state")), "disabled")

                # Missing folder handled gracefully via _open_verified_directory.
                missing = str(Path(work_dir) / "missing_sub")
                app.analytics_folder = missing
                view.set_folder(missing)
                self.assertEqual(str(view.open_folder_button.cget("state")), "normal")
                with patch("src.presentation.app.show_info") as mock_info:
                    app.open_analytics_folder()
                mock_info.assert_called_once()

                # Relative and NUL-byte paths rejected without calling os.startfile.
                for bad in ("relative/folder", "bad\x00path"):
                    app.analytics_folder = bad
                    with (
                        patch("src.presentation.app.show_error") as mock_err,
                        patch.object(app, "_open_verified_directory") as mock_open,
                    ):
                        app.open_analytics_folder()
                    mock_err.assert_called_once()
                    mock_open.assert_not_called()

                # Verified existing folder delegates cleanly to _open_verified_directory.
                app.analytics_folder = work_dir
                with patch.object(app, "_open_verified_directory") as mock_open:
                    app.open_analytics_folder()
                mock_open.assert_called_once()
                self.assertEqual(mock_open.call_args.args[0], Path(work_dir))
            finally:
                self._teardown_app(root, ctx, app)

    def test_history_empty_filtered_loading_and_error_states(self) -> None:
        with (
            tempfile.TemporaryDirectory() as data_dir,
            tempfile.TemporaryDirectory() as work_dir,
        ):
            root, ctx, app = self._create_tk_app(data_dir)
            try:
                view = app.history_view
                # Truly empty history.
                view.show_records(())
                self.assertEqual(view.empty_state_kind, "empty")
                assert view.empty_state.cta_button is not None
                self.assertEqual(str(view.empty_state.cta_button.cget("text")), "Refresh")

                # Loading / deferred refresh with no cached rows.
                view.show_deferred_notice("Organize is in progress.")
                self.assertEqual(view.empty_state_kind, "loading")
                self.assertEqual(view.empty_state.cta_button.winfo_manager(), "")

                # Records exist, but filter hides all rows -> Clear Filters restores table.
                view.show_records((_sample_history_record(Path(work_dir)),))
                self.assertIsNone(view.empty_state_kind)
                view.set_search("no-such-op-xyz")
                self.assertEqual(view.empty_state_kind, "filtered_empty")
                self.assertEqual(str(view.empty_state.cta_button.cget("text")), "Clear Filters")
                view.empty_state.cta_button.invoke()
                self.assertIsNone(view.empty_state_kind)
                self.assertEqual(view.visible_count, 1)

                # Retrieval error never looks like empty history.
                view.show_unavailable("Corrupt journal detected.")
                self.assertEqual(view.empty_state_kind, "error")
                self.assertEqual(view.empty_state.cta_button.winfo_manager(), "")
                self.assertIn("History unavailable", str(view.empty_state._title_lbl.cget("text")))
            finally:
                self._teardown_app(root, ctx, app)


if __name__ == "__main__":
    unittest.main()
