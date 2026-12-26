"""WP6-C3 tests: Safe Duplicate Quarantine, WAL recovery, persistent Undo, and GUI."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import threading
import tkinter as tk
import unittest
from pathlib import Path
from unittest import mock

from src.core import safe_fs
from src.core.duplicates import DuplicateEntryStatus, DuplicateFileEntry
from src.core.models import (
    FolderIdentity,
    OperationCancelledError,
    OperationPhase,
    SourceIdentity,
)
from src.core.quarantine import (
    QUARANTINE_DIR_NAME,
    QUARANTINE_OPERATION_TYPE,
    QuarantineExecutionError,
    QuarantineStatus,
    QuarantineValidationError,
)
from src.infrastructure.storage import StorageError, UnsupportedSchemaVersionError
from src.presentation.app import FileOrganizerV2App, build_startup_context
from src.presentation.dialogs import QuarantineConfirmDialog
from src.presentation.theme import DARK_PALETTE, LIGHT_PALETTE
from src.presentation.viewmodels import format_history_row, format_operation_details
from src.services.duplicate_service import DuplicateService
from src.services.history_service import (
    HistoryService,
    MovedFileRecord,
    UndoJournalEntry,
    UndoStatus,
    UnresolvedUndoJournalError,
)
from src.services.quarantine_service import QuarantineService


class _CustomInterrupt(BaseException):
    """Non-Exception BaseException used to test rollback continuity."""


def _make_services(
    data_dir: str | Path,
) -> tuple[DuplicateService, HistoryService, QuarantineService]:
    dup_svc = DuplicateService()
    hist_svc = HistoryService(base_dir=data_dir)
    q_svc = QuarantineService(history_service=hist_svc)
    return (dup_svc, hist_svc, q_svc)


def _seed_duplicates(root: Path) -> tuple[Path, Path, Path]:
    payload = b"QUARANTINE_TEST_DATA_" * 100
    f1 = root / "dup_a.bin"
    f2 = root / "dup_b.bin"
    f3 = root / "dup_c.bin"
    f1.write_bytes(payload)
    f2.write_bytes(payload)
    f3.write_bytes(payload)
    (root / "unique_keep.txt").write_bytes(b"KEEP_ME_FOREVER")
    return (f1, f2, f3)


@unittest.skipUnless(safe_fs.is_persistent_undo_supported(), "Windows persistent Undo only")
class TestWP6C3QuarantineSelectionAndSafety(unittest.TestCase):
    def test_selection_rules_preservation_and_hard_link_rejection(self) -> None:
        with (
            tempfile.TemporaryDirectory(prefix="wp6_c3_data_") as data_dir,
            tempfile.TemporaryDirectory(prefix="wp6_c3_src_") as src_dir,
        ):
            root = Path(src_dir)
            f1, f2, f3 = _seed_duplicates(root)
            dup_svc, _hist_svc, q_svc = _make_services(data_dir)
            scan = dup_svc.scan_folder(root)
            self.assertEqual(scan.group_count, 1)

            # Empty selection rejected.
            with self.assertRaises(QuarantineValidationError):
                q_svc.build_plan(scan, [])

            # Selecting ALL files in a group MUST be rejected by service layer.
            with self.assertRaises(QuarantineValidationError):
                q_svc.build_plan(scan, [str(f1), str(f2), str(f3)])

            # Selecting 2 of 3 leaves 1 copy -> valid!
            plan = q_svc.build_plan(scan, [str(f2), str(f3)])
            self.assertEqual(plan.file_count, 2)
            self.assertEqual(plan.group_count, 1)
            self.assertEqual(plan.affected_group_remaining, (("DUP-001", 1),))
            self.assertTrue(plan.quarantine_root.endswith(QUARANTINE_DIR_NAME))

            # Unknown path rejected.
            with self.assertRaises(QuarantineValidationError):
                q_svc.build_plan(scan, [str(root / "unique_keep.txt")])

            # Hard-link alias selection rejected.
            digest = scan.groups[0].sha256
            alias_entry = DuplicateFileEntry(
                path=str(root / "alias_x.bin"),
                filename="alias_x.bin",
                size_bytes=f1.stat().st_size,
                sha256=digest,
                identity=scan.groups[0].files[0].identity,
                status=DuplicateEntryStatus.HARD_LINK_ALIAS,
            )
            grp_with_alias = scan.groups[0]
            from dataclasses import replace

            scan_alias = replace(
                scan,
                groups=(replace(grp_with_alias, hard_link_aliases=(alias_entry,)),),
            )
            with self.assertRaises(QuarantineValidationError):
                q_svc.build_plan(scan_alias, [alias_entry.path])

    def test_successful_same_volume_quarantine_rescan_exclusion_and_undo(self) -> None:
        with (
            tempfile.TemporaryDirectory(prefix="wp6_c3_data_") as data_dir,
            tempfile.TemporaryDirectory(prefix="wp6_c3_src_") as src_dir,
        ):
            root = Path(src_dir)
            f1, f2, f3 = _seed_duplicates(root)
            orig_bytes = f2.read_bytes()
            orig_stat_f2 = os.lstat(f2)
            dup_svc, hist_svc, q_svc = _make_services(data_dir)
            scan = dup_svc.scan_folder(root)
            plan = q_svc.build_plan(scan, [str(f2), str(f3)])

            result = q_svc.execute_quarantine(plan, scan_result=scan)
            self.assertEqual(result.status, QuarantineStatus.COMPLETED)
            self.assertTrue(result.history_persisted)
            self.assertFalse(result.journal_retained)
            self.assertTrue(f1.exists())
            self.assertFalse(f2.exists())
            self.assertFalse(f3.exists())
            self.assertEqual(len(result.quarantined_files), 2)

            q_f2 = Path(plan.items[0].destination_path)
            self.assertTrue(q_f2.exists())
            self.assertEqual(q_f2.read_bytes(), orig_bytes)
            # Same-volume rename preserved physical inode identity!
            q_stat = os.lstat(q_f2)
            self.assertEqual(
                (q_stat.st_dev, q_stat.st_ino), (orig_stat_f2.st_dev, orig_stat_f2.st_ino)
            )

            # Re-scanning source folder ignores .file_organizer_quarantine completely!
            rescan = dup_svc.scan_folder(root)
            self.assertEqual(rescan.group_count, 0)
            self.assertEqual(rescan.files_examined, 2)  # f1 + unique_keep.txt

            # History record carries Duplicate Quarantine metadata & is undoable.
            ops = hist_svc.load_operations()
            self.assertEqual(len(ops), 1)
            op = ops[0]
            self.assertEqual(op.operation_type, QUARANTINE_OPERATION_TYPE)
            self.assertEqual(op.undo_status, UndoStatus.NOT_UNDONE)
            self.assertTrue(op.can_undo)
            self.assertEqual(op.moves[0].sha256, scan.groups[0].sha256)
            self.assertEqual(op.moves[0].group_id, "DUP-001")

            # Persistent Undo restores both files cleanly!
            undo_res = hist_svc.undo_operation(op.operation_id)
            self.assertEqual(undo_res.undo_status, UndoStatus.UNDONE)
            self.assertTrue(undo_res.history_persisted)
            self.assertTrue(f2.exists())
            self.assertTrue(f3.exists())
            self.assertEqual(f2.read_bytes(), orig_bytes)
            self.assertFalse(q_f2.exists())

            # Repeated Undo is safe and performs no mutations.
            repeat_res = hist_svc.undo_operation(op.operation_id)
            self.assertEqual(len(repeat_res.restored_files), 0)
            self.assertEqual(repeat_res.undo_status, UndoStatus.UNDONE)

    def test_source_modification_replacement_collision_and_cross_volume_rejected(self) -> None:
        with (
            tempfile.TemporaryDirectory(prefix="wp6_c3_data_") as data_dir,
            tempfile.TemporaryDirectory(prefix="wp6_c3_src_") as src_dir,
        ):
            root = Path(src_dir)
            _f1, f2, f3 = _seed_duplicates(root)
            dup_svc, hist_svc, q_svc = _make_services(data_dir)
            scan = dup_svc.scan_folder(root)
            plan = q_svc.build_plan(scan, [str(f2)])

            # 1. Source modified after scan -> rejected before creating journal!
            f2.write_bytes(b"TAMPERED_CONTENT_AFTER_SCAN")
            with self.assertRaises(QuarantineValidationError):
                q_svc.execute_quarantine(plan, scan_result=scan)
            self.assertFalse(hist_svc.journal_path.exists())
            self.assertEqual(f2.read_bytes(), b"TAMPERED_CONTENT_AFTER_SCAN")

            # 2. Cross-volume quarantine dir rejected!
            f2.write_bytes(f3.read_bytes())
            scan2 = dup_svc.scan_folder(root)
            plan2 = q_svc.build_plan(scan2, [str(f2)])
            real_cap = safe_fs._capture_directory_identity

            def fake_diff_vol(directory: Path):
                res = real_cap(directory)
                if res is not None and Path(directory).name == QUARANTINE_DIR_NAME:
                    return (res[0] + 999, res[1])
                return res

            with (
                mock.patch.object(
                    safe_fs, "_capture_directory_identity", side_effect=fake_diff_vol
                ),
                self.assertRaises(QuarantineValidationError),
            ):
                q_svc.execute_quarantine(plan2, scan_result=scan2)
            self.assertTrue(f2.exists())

            # 3. Symlink/junction quarantine root rejected!
            with (
                mock.patch.object(
                    safe_fs,
                    "_is_link_or_junction",
                    side_effect=lambda p: Path(p).name == QUARANTINE_DIR_NAME,
                ),
                self.assertRaises(QuarantineValidationError),
            ):
                q_svc.execute_quarantine(plan2, scan_result=scan2)
            self.assertTrue(f2.exists())

            # 4. Pre-existing destination collision refused without overwrite!
            q_op_dir = Path(plan2.operation_dir)
            q_op_dir.mkdir(parents=True, exist_ok=True)
            dst_collide = Path(plan2.items[0].destination_path)
            dst_collide.write_bytes(b"EXISTING_COLLISION_KEEP")
            with self.assertRaises(QuarantineValidationError):
                q_svc.execute_quarantine(plan2, scan_result=scan2)
            self.assertEqual(dst_collide.read_bytes(), b"EXISTING_COLLISION_KEEP")
            self.assertTrue(f2.exists())

    def test_posix_platform_disables_quarantine_completely(self) -> None:
        with (
            tempfile.TemporaryDirectory(prefix="wp6_c3_data_") as data_dir,
            tempfile.TemporaryDirectory(prefix="wp6_c3_src_") as src_dir,
        ):
            root = Path(src_dir)
            _f1, f2, _f3 = _seed_duplicates(root)
            dup_svc, _hist_svc, q_svc = _make_services(data_dir)
            scan = dup_svc.scan_folder(root)
            plan = q_svc.build_plan(scan, [str(f2)])

            with (
                mock.patch.object(safe_fs, "is_persistent_undo_supported", return_value=False),
                self.assertRaises(QuarantineValidationError),
            ):
                q_svc.build_plan(scan, [str(f2)])
            with (
                mock.patch.object(safe_fs, "is_persistent_undo_supported", return_value=False),
                self.assertRaises(QuarantineValidationError),
            ):
                q_svc.execute_quarantine(plan, scan_result=scan)
            self.assertFalse((root / QUARANTINE_DIR_NAME).exists())


@unittest.skipUnless(safe_fs.is_persistent_undo_supported(), "Windows persistent Undo only")
class TestWP6C3FaultInjectionRecoveryAndUndoConflicts(unittest.TestCase):
    def test_failure_after_first_move_rolls_back_cleanly(self) -> None:
        with (
            tempfile.TemporaryDirectory(prefix="wp6_c3_data_") as data_dir,
            tempfile.TemporaryDirectory(prefix="wp6_c3_src_") as src_dir,
        ):
            root = Path(src_dir)
            _f1, f2, f3 = _seed_duplicates(root)
            orig = f2.read_bytes()
            dup_svc, hist_svc, q_svc = _make_services(data_dir)
            scan = dup_svc.scan_folder(root)
            plan = q_svc.build_plan(scan, [str(f2), str(f3)])

            real_move = safe_fs._no_clobber_move
            calls = 0

            def fail_second(src: Path, dst: Path, *, expected_identity=None):
                nonlocal calls
                calls += 1
                if calls == 2:
                    raise OSError("simulated failure on second move")
                return real_move(src, dst, expected_identity=expected_identity)

            with (
                mock.patch.object(safe_fs, "_no_clobber_move", side_effect=fail_second),
                self.assertRaises(QuarantineExecutionError) as ctx,
            ):
                q_svc.execute_quarantine(plan, scan_result=scan)

            self.assertEqual(ctx.exception.status, QuarantineStatus.FAILED)
            self.assertEqual(len(ctx.exception.restored_paths), 1)
            self.assertEqual(len(ctx.exception.unrestored_paths), 0)
            self.assertFalse(ctx.exception.journal_retained)
            # Both files verified back at original paths with exact bytes!
            self.assertEqual(f2.read_bytes(), orig)
            self.assertEqual(f3.read_bytes(), orig)
            self.assertFalse(hist_svc.journal_path.exists())

    def test_history_persist_failure_retains_journal_and_recovery_is_idempotent(self) -> None:
        with (
            tempfile.TemporaryDirectory(prefix="wp6_c3_data_") as data_dir,
            tempfile.TemporaryDirectory(prefix="wp6_c3_src_") as src_dir,
        ):
            root = Path(src_dir)
            _f1, f2, f3 = _seed_duplicates(root)
            orig = f2.read_bytes()
            dup_svc, hist_svc, q_svc = _make_services(data_dir)
            scan = dup_svc.scan_folder(root)
            plan = q_svc.build_plan(scan, [str(f2), str(f3)])

            with (
                mock.patch.object(
                    hist_svc, "record_operation", side_effect=StorageError("disk full")
                ),
                self.assertRaises(QuarantineExecutionError) as ctx,
            ):
                q_svc.execute_quarantine(plan, scan_result=scan)

            self.assertTrue(ctx.exception.journal_retained)
            self.assertTrue(hist_svc.journal_path.exists())
            self.assertFalse(f2.exists())
            self.assertFalse(f3.exists())

            # Startup recovery reconciles BOTH moved files from disk identities!
            report = hist_svc.recover_pending_undo()
            self.assertEqual(report.unresolved_operations, ())
            self.assertEqual(report.reconciled_moves, 2)
            self.assertFalse(hist_svc.journal_path.exists())

            # Running recovery again is strictly idempotent.
            report2 = hist_svc.recover_pending_undo()
            self.assertEqual(report2.recovered_operations, ())
            self.assertEqual(report2.reconciled_moves, 0)

            # Now user can Undo the recovered quarantine operation cleanly!
            ops = hist_svc.load_operations()
            self.assertEqual(len(ops), 1)
            self.assertEqual(ops[0].operation_type, QUARANTINE_OPERATION_TYPE)
            undo_res = hist_svc.undo_operation(ops[0].operation_id)
            self.assertEqual(undo_res.undo_status, UndoStatus.UNDONE)
            self.assertEqual(f2.read_bytes(), orig)
            self.assertEqual(f3.read_bytes(), orig)

    def test_ambiguous_crash_journal_stays_unresolved_and_blocks_mutations(self) -> None:
        with (
            tempfile.TemporaryDirectory(prefix="wp6_c3_data_") as data_dir,
            tempfile.TemporaryDirectory(prefix="wp6_c3_src_") as src_dir,
        ):
            root = Path(src_dir)
            _f1, f2, f3 = _seed_duplicates(root)
            dup_svc, hist_svc, q_svc = _make_services(data_dir)
            scan = dup_svc.scan_folder(root)
            plan = q_svc.build_plan(scan, [str(f2)])

            raw_root_id = safe_fs._capture_directory_identity(root)
            assert raw_root_id is not None
            # Simulate ambiguous state: neither original nor quarantine matches expected identity.
            bad_journal = UndoJournalEntry(
                operation_id=plan.operation_id,
                started_at="2026-12-23T12:00:00+00:00",
                root_folder=str(root),
                root_identity=FolderIdentity(dev=raw_root_id[0], ino=raw_root_id[1]),
                mode="quarantine",
                quarantine_root=plan.quarantine_root,
                planned_moves=(
                    MovedFileRecord(
                        source=str(f2),
                        destination=plan.items[0].destination_path,
                        category="Quarantine",
                        destination_identity=SourceIdentity(
                            dev=raw_root_id[0], ino=999999999, size_bytes=10, mtime_ns=1
                        ),
                    ),
                ),
            )
            hist_svc._save_journal(bad_journal)

            with self.assertRaises(UnresolvedUndoJournalError):
                hist_svc.load_operations()
            with self.assertRaises(UnresolvedUndoJournalError):
                q_svc.execute_quarantine(plan, scan_result=scan)
            # Journal MUST remain preserved!
            self.assertTrue(hist_svc.journal_path.exists())
            self.assertTrue(f2.exists())

    def test_undo_conflicts_original_occupied_and_quarantine_tampered(self) -> None:
        with (
            tempfile.TemporaryDirectory(prefix="wp6_c3_data_") as data_dir,
            tempfile.TemporaryDirectory(prefix="wp6_c3_src_") as src_dir,
        ):
            root = Path(src_dir)
            _f1, f2, f3 = _seed_duplicates(root)
            orig = f2.read_bytes()
            dup_svc, hist_svc, q_svc = _make_services(data_dir)
            scan = dup_svc.scan_folder(root)
            plan = q_svc.build_plan(scan, [str(f2), str(f3)])
            res = q_svc.execute_quarantine(plan, scan_result=scan)

            # Create competing file at f2 original path AND tamper with quarantined f3.
            f2.write_bytes(b"COMPETING_NEW_USER_FILE")
            q_f3 = Path(plan.items[1].destination_path)
            q_f3.write_bytes(b"TAMPERED_QUARANTINE_FILE")

            undo_res = hist_svc.undo_operation(res.operation_id)
            self.assertEqual(len(undo_res.restored_files), 0)
            self.assertEqual(len(undo_res.failed_files), 2)
            # Competing file untouched; quarantined f2 preserved!
            self.assertEqual(f2.read_bytes(), b"COMPETING_NEW_USER_FILE")
            self.assertEqual(Path(plan.items[0].destination_path).read_bytes(), orig)
            self.assertFalse(f3.exists())
            self.assertEqual(q_f3.read_bytes(), b"TAMPERED_QUARANTINE_FILE")

    def test_backward_compatible_history_and_future_schema_preserved(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_c3_compat_") as data_dir:
            hist_svc = HistoryService(base_dir=data_dir)
            # Legacy v1 envelope without operation_type / quarantine_root / sha256.
            legacy_payload = {
                "schema_version": 1,
                "data": {
                    "operations": [
                        {
                            "operation_id": "legacy-org-1",
                            "timestamp": "2026-01-01T00:00:00+00:00",
                            "root_folder": r"C:\Legacy",
                            "root_identity": {"dev": 1, "ino": 2},
                            "status": "completed",
                            "moves": [
                                {
                                    "source": r"C:\Legacy\doc.pdf",
                                    "destination": r"C:\Legacy\Documents\doc.pdf",
                                    "category": "Documents",
                                    "destination_identity": {
                                        "dev": 1,
                                        "ino": 99,
                                        "size_bytes": 42,
                                        "mtime_ns": 1000,
                                    },
                                    "undone": False,
                                    "undo_reason": None,
                                }
                            ],
                            "skipped_files": [],
                            "rolled_back_count": 0,
                            "failed_message": None,
                            "undo_status": "not_undone",
                            "undo_timestamp": None,
                        }
                    ]
                },
            }
            hist_svc.path.parent.mkdir(parents=True, exist_ok=True)
            hist_svc.path.write_text(json.dumps(legacy_payload), encoding="utf-8")
            ops = hist_svc.load_operations()
            self.assertEqual(len(ops), 1)
            self.assertEqual(ops[0].operation_type, "organize")
            self.assertEqual(
                format_history_row(ops[0], platform_undo_supported=True).status_label, "Completed"
            )

            # Unsupported future schema raises and is NEVER overwritten!
            future_text = json.dumps({"schema_version": 99, "data": {"operations": []}})
            hist_svc.path.write_text(future_text, encoding="utf-8")
            with self.assertRaises(UnsupportedSchemaVersionError):
                hist_svc.load_operations()
            self.assertEqual(hist_svc.path.read_text("utf-8"), future_text)

    def test_cancel_mid_flight_and_custom_base_exception_rollback(self) -> None:
        with (
            tempfile.TemporaryDirectory(prefix="wp6_c3_data_") as data_dir,
            tempfile.TemporaryDirectory(prefix="wp6_c3_src_") as src_dir,
        ):
            root = Path(src_dir)
            _f1, f2, f3 = _seed_duplicates(root)
            orig = f2.read_bytes()
            dup_svc, hist_svc, q_svc = _make_services(data_dir)
            scan = dup_svc.scan_folder(root)
            plan = q_svc.build_plan(scan, [str(f2), str(f3)])

            cancel = threading.Event()

            def on_prog(ev) -> None:
                if ev.phase is OperationPhase.EXECUTING and ev.completed == 0:
                    # Trigger cancel after first move completes
                    pass

            real_move = safe_fs._no_clobber_move
            moved_once = False

            def cancel_after_first(src: Path, dst: Path, *, expected_identity=None):
                nonlocal moved_once
                res = real_move(src, dst, expected_identity=expected_identity)
                if not moved_once:
                    moved_once = True
                    cancel.set()
                return res

            with (
                mock.patch.object(safe_fs, "_no_clobber_move", side_effect=cancel_after_first),
                self.assertRaises(OperationCancelledError) as ctx,
            ):
                q_svc.execute_quarantine(
                    plan, scan_result=scan, cancel_event=cancel, progress_callback=on_prog
                )
            self.assertEqual(len(ctx.exception.restored_files), 1)
            self.assertEqual(len(ctx.exception.unrestored_files), 0)
            self.assertEqual(f2.read_bytes(), orig)
            self.assertEqual(f3.read_bytes(), orig)
            self.assertFalse(hist_svc.journal_path.exists())

            # Custom BaseException on move 2 restores move 1 and propagates un-swallowed.
            scan2 = dup_svc.scan_folder(root)
            plan2 = q_svc.build_plan(scan2, [str(f2), str(f3)])
            cnt = 0

            def interrupt_second(src: Path, dst: Path, *, expected_identity=None):
                nonlocal cnt
                cnt += 1
                if cnt == 2:
                    raise _CustomInterrupt("stop")
                return real_move(src, dst, expected_identity=expected_identity)

            with (
                mock.patch.object(safe_fs, "_no_clobber_move", side_effect=interrupt_second),
                self.assertRaises(_CustomInterrupt),
            ):
                q_svc.execute_quarantine(plan2, scan_result=scan2)
            self.assertEqual(f2.read_bytes(), orig)
            self.assertEqual(f3.read_bytes(), orig)


@unittest.skipUnless(safe_fs.is_persistent_undo_supported(), "Windows persistent Undo only")
class TestWP6C3GuiIntegrationAndDataIsolation(unittest.TestCase):
    def test_gui_end_to_end_quarantine_history_undo_and_data_isolation(self) -> None:
        with (
            tempfile.TemporaryDirectory(prefix="wp6_c3_gui_data_") as data_dir,
            tempfile.TemporaryDirectory(prefix="wp6_c3_gui_src_") as src_dir,
        ):
            src = Path(src_dir)
            f1, f2, f3 = _seed_duplicates(src)
            orig_bytes = f2.read_bytes()
            keep_hash = hashlib.sha256((src / "unique_keep.txt").read_bytes()).hexdigest()

            try:
                root = tk.Tk()
            except tk.TclError as error:
                self.skipTest(f"Tk display unavailable: {error}")
            root.withdraw()
            ctx = build_startup_context(base_dir=data_dir)
            app = FileOrganizerV2App(root, ctx)
            try:
                # Snapshot unrelated config files (settings/rules/profiles).
                data_path = Path(data_dir)
                cfg_before = {
                    str(p.relative_to(data_path)): p.read_bytes()
                    for p in data_path.rglob("*.json")
                    if "history" not in p.name
                }

                app.show_view("duplicates")
                app.duplicates_folder = str(src)
                app.duplicates_view.set_folder(str(src))

                # Scan in background worker.
                app.run_duplicates_scan()
                if app._active_worker is not None:
                    app._active_worker.join(timeout=5.0)
                app._poll_queue()

                # Starts unselected; Quarantine disabled.
                self.assertEqual(app.duplicates_view.selected_paths, ())
                self.assertEqual(str(app.duplicates_view.quarantine_button["state"]), "disabled")

                # Select ALL 3 -> Quarantine MUST stay disabled!
                for p in (f1, f2, f3):
                    self.assertTrue(app.duplicates_view.set_path_selected(str(p), True))
                self.assertEqual(str(app.duplicates_view.quarantine_button["state"]), "disabled")

                # Unselect f1 -> 2 selected, 1 retained -> Quarantine ENABLED!
                app.duplicates_view.set_path_selected(str(f1), False)
                self.assertEqual(str(app.duplicates_view.quarantine_button["state"]), "normal")

                # Confirmation decline leaves everything untouched.
                with mock.patch(
                    "src.presentation.app.confirm_quarantine_duplicates", return_value=False
                ):
                    app.run_quarantine()
                self.assertTrue(f2.exists())
                self.assertTrue(f3.exists())

                # Confirmation accepted -> runs background Quarantine worker!
                with (
                    mock.patch(
                        "src.presentation.app.confirm_quarantine_duplicates", return_value=True
                    ),
                    mock.patch("src.presentation.app.show_info"),
                ):
                    app.run_quarantine()
                    if app._active_worker is not None:
                        app._active_worker.join(timeout=5.0)
                    app._poll_queue()

                self.assertTrue(f1.exists())
                self.assertFalse(f2.exists())
                self.assertFalse(f3.exists())
                self.assertEqual(str(app.duplicates_view.open_quarantine_button["state"]), "normal")
                self.assertEqual(str(app.duplicates_view.quarantine_button["state"]), "disabled")

                # Verify History shows Duplicate Quarantine & full details!
                app.show_view("history")
                ops = app.history_service.load_operations()
                self.assertEqual(len(ops), 1)
                op = ops[0]
                row = format_history_row(op, platform_undo_supported=True)
                self.assertIn("Quarantine", row.status_label)
                details = format_operation_details(op)
                self.assertIn("Duplicate Quarantine", details)
                self.assertIn("DUP-001", details)

                # Undo through app.run_undo() restores both files!
                with (
                    mock.patch("src.presentation.app.confirm_undo", return_value=True),
                    mock.patch("src.presentation.app.show_info"),
                    mock.patch("src.presentation.app.show_warning"),
                    mock.patch("src.presentation.app.show_error") as spy_err,
                ):
                    app.run_undo(op.operation_id)
                    if app._active_worker is not None:
                        app._active_worker.join(timeout=5.0)
                    app._poll_queue()
                spy_err.assert_not_called()
                self.assertTrue(f2.exists())
                self.assertTrue(f3.exists())
                self.assertEqual(f2.read_bytes(), orig_bytes)

                # Verify unselected source file & unrelated config files untouched.
                self.assertEqual(
                    hashlib.sha256((src / "unique_keep.txt").read_bytes()).hexdigest(), keep_hash
                )
                cfg_after = {
                    str(p.relative_to(data_path)): p.read_bytes()
                    for p in data_path.rglob("*.json")
                    if "history" not in p.name
                }
                self.assertEqual(cfg_before, cfg_after)

                # Verify confirmation dialog instantiates cleanly in Light & Dark themes.
                scan_now = app.duplicate_service.scan_folder(src)
                q_plan = app.quarantine_service.build_plan(scan_now, [str(f2)])
                for pal in (LIGHT_PALETTE, DARK_PALETTE):
                    app.apply_palette(pal)
                    dlg = QuarantineConfirmDialog(root, pal, q_plan)
                    dlg.update_idletasks()
                    dlg.destroy()

                # Layout sizes check.
                for w, h in ((900, 620), (1140, 760), (1440, 900)):
                    root.geometry(f"{w}x{h}")
                    root.update_idletasks()
            finally:
                try:
                    root.destroy()
                finally:
                    for h in list(app.logger.handlers):
                        app.logger.removeHandler(h)
                        h.close()

    def test_concurrency_guard_and_history_refresh_deferred_during_quarantine(self) -> None:
        with (
            tempfile.TemporaryDirectory(prefix="wp6_c3_conc_data_") as data_dir,
            tempfile.TemporaryDirectory(prefix="wp6_c3_conc_src_") as src_dir,
        ):
            src = Path(src_dir)
            _f1, f2, _f3 = _seed_duplicates(src)
            try:
                root = tk.Tk()
            except tk.TclError as error:
                self.skipTest(f"Tk display unavailable: {error}")
            root.withdraw()
            ctx = build_startup_context(base_dir=data_dir)
            app = FileOrganizerV2App(root, ctx)
            try:
                app.show_view("duplicates")
                app.duplicates_folder = str(src)
                app.duplicates_view.set_folder(str(src))
                app.run_duplicates_scan()
                if app._active_worker is not None:
                    app._active_worker.join(timeout=5.0)
                app._poll_queue()
                app.duplicates_view.set_path_selected(str(f2), True)

                entered = threading.Event()
                release = threading.Event()
                real_exec = app.quarantine_service.execute_quarantine

                def gated_exec(*args, **kwargs):
                    entered.set()
                    self.assertTrue(release.wait(timeout=5.0))
                    return real_exec(*args, **kwargs)

                with (
                    mock.patch(
                        "src.presentation.app.confirm_quarantine_duplicates", return_value=True
                    ),
                    mock.patch("src.presentation.app.show_warning") as spy_warn,
                    mock.patch("src.presentation.app.show_info"),
                    mock.patch.object(
                        app.quarantine_service, "execute_quarantine", side_effect=gated_exec
                    ),
                    mock.patch.object(app.history_service, "recover_pending_undo") as spy_rec,
                ):
                    app.run_quarantine()
                    self.assertTrue(entered.wait(timeout=5.0))

                    # Second quarantine request while active MUST be rejected!
                    app.run_quarantine()
                    spy_warn.assert_called()

                    # Undo while active MUST be rejected!
                    app.run_undo("fake-op")

                    # History navigation while active MUST defer without calling recovery!
                    app.show_view("history")
                    spy_rec.assert_not_called()

                    release.set()
                    if app._active_worker is not None:
                        app._active_worker.join(timeout=5.0)
                    app._poll_queue()
                    self.assertFalse(f2.exists())
            finally:
                try:
                    root.destroy()
                finally:
                    for h in list(app.logger.handlers):
                        app.logger.removeHandler(h)
                        h.close()

    def test_original_parent_directory_replaced_blocks_undo(self) -> None:
        with (
            tempfile.TemporaryDirectory(prefix="wp6_c3_rootrep_data_") as data_dir,
            tempfile.TemporaryDirectory(prefix="wp6_c3_rootrep_parent_") as parent_dir,
        ):
            root = Path(parent_dir) / "real_folder"
            root.mkdir()
            _f1, f2, _f3 = _seed_duplicates(root)
            dup_svc, hist_svc, q_svc = _make_services(data_dir)
            scan = dup_svc.scan_folder(root)
            plan = q_svc.build_plan(scan, [str(f2)])
            res = q_svc.execute_quarantine(plan, scan_result=scan)

            moved_aside = Path(parent_dir) / "real_folder_aside"
            os.rename(root, moved_aside)
            root.mkdir()
            try:
                undo_res = hist_svc.undo_operation(res.operation_id)
                self.assertEqual(len(undo_res.restored_files), 0)
                self.assertFalse(f2.exists())
            finally:
                os.rmdir(root)
                os.rename(moved_aside, root)


if __name__ == "__main__":
    unittest.main()
