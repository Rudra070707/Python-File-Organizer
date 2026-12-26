"""Adversarial WP3-C3 tests for POSIX Undo policy, journal protection, and read safety."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.core import safe_fs
from src.infrastructure import StorageError
from src.services import (
    HistoryOperationStatus,
    HistoryService,
    OrganizerService,
    UndoJournalEntry,
    UndoStatus,
    UnresolvedUndoJournalError,
)


def _create_file(folder: Path, name: str, content: str = "sample") -> Path:
    path = folder / name
    path.write_text(content, encoding="utf-8")
    return path


class TestWP3C3PosixAndJournalSafety(unittest.TestCase):
    def test_a_posix_persistent_undo_disabled_while_organize_works_mocked(self):
        # Platform-mocked test on Windows host (not a native POSIX CI run).
        with tempfile.TemporaryDirectory() as data_dir, tempfile.TemporaryDirectory() as work_dir:
            root = Path(work_dir)
            src = _create_file(root, "report.pdf", "data")
            history = HistoryService(base_dir=data_dir)
            service = OrganizerService(history_service=history)

            # Plan/organize normally on Windows first? Test policy directly by
            # patching safe_fs.is_persistent_undo_supported + os.name check.
            with patch("src.core.safe_fs.os.name", "posix"):
                self.assertFalse(safe_fs.is_persistent_undo_supported())

            # Execute real move on Windows, then record & attempt Undo under POSIX policy.
            plan = service.create_plan(root)
            moved = service.execute_plan(plan, record_history=False)
            self.assertFalse(src.exists())
            self.assertEqual(
                (root / "Documents" / "report.pdf").read_text(encoding="utf-8"), "data"
            )

            with patch("src.core.safe_fs.is_persistent_undo_supported", return_value=False):
                rec = history.record_from_execution(
                    root=root,
                    status=HistoryOperationStatus.COMPLETED,
                    moved_files=moved,
                    root_identity=plan.root_identity,
                )
                self.assertEqual(rec.undo_status, UndoStatus.NOT_UNDOABLE)
                self.assertFalse(rec.can_undo)
                self.assertIsNone(history.get_latest_undoable())

                res = history.undo_operation(rec.operation_id)
                self.assertEqual(res.undo_status, UndoStatus.NOT_UNDOABLE)
                self.assertFalse(res.history_persisted)
                self.assertEqual(res.restored_files, ())
                self.assertFalse(history.journal_path.exists())
                # File remains untouched at destination.
                self.assertFalse(src.exists())
                self.assertEqual(
                    (root / "Documents" / "report.pdf").read_text(encoding="utf-8"), "data"
                )

    def test_a_get_latest_undoable_returns_none_on_posix_even_with_windows_record(self):
        with tempfile.TemporaryDirectory() as data_dir, tempfile.TemporaryDirectory() as work_dir:
            root = Path(work_dir)
            _create_file(root, "note.txt", "hello")
            history = HistoryService(base_dir=data_dir)
            service = OrganizerService(history_service=history)
            service.execute_plan(service.create_plan(root))
            self.assertIsNotNone(history.get_latest_undoable())

            with patch("src.core.safe_fs.is_persistent_undo_supported", return_value=False):
                self.assertIsNone(history.get_latest_undoable())

    def test_b_unresolved_journal_blocks_new_undo_and_preserves_bytes(self):
        with (
            tempfile.TemporaryDirectory() as data_dir,
            tempfile.TemporaryDirectory() as work1,
            tempfile.TemporaryDirectory() as work2,
        ):
            root1 = Path(work1)
            root2 = Path(work2)
            _create_file(root1, "first.pdf", "ONE")
            src2 = _create_file(root2, "second.pdf", "TWO")

            history = HistoryService(base_dir=data_dir)
            service = OrganizerService(history_service=history)
            service.execute_plan(service.create_plan(root1))
            op1_id = service.last_operation_id
            assert op1_id is not None
            service.execute_plan(service.create_plan(root2))
            op2_id = service.last_operation_id
            assert op2_id is not None

            op1 = history.get_operation(op1_id)
            assert op1 is not None and op1.root_identity is not None

            # Create ambiguous state for op1 so journal stays unresolved.
            (root1 / "Documents" / "first.pdf").unlink()
            _create_file(root1, "first.pdf", "IMPOSTOR")
            history._save_journal(
                UndoJournalEntry(
                    operation_id=op1_id,
                    started_at=op1.timestamp,
                    root_folder=op1.root_folder,
                    root_identity=op1.root_identity,
                    current_move_index=0,
                    attempted_indices=(0,),
                )
            )
            journal_bytes_before = history.journal_path.read_bytes()

            with self.assertRaises(UnresolvedUndoJournalError) as ctx:
                history.undo_operation(op2_id)

            self.assertEqual(ctx.exception.unresolved_operations, (op1_id,))
            self.assertEqual(history.journal_path.read_bytes(), journal_bytes_before)
            # op2 must NOT have been restored.
            self.assertFalse(src2.exists())
            self.assertEqual(
                (root2 / "Documents" / "second.pdf").read_text(encoding="utf-8"), "TWO"
            )

    def test_c_corrupt_and_malformed_journal_cannot_be_overwritten(self):
        cases = [
            ("corrupt_json", b"{not valid json", "corrupt_journal"),
            (
                "malformed_entry",
                json.dumps({"schema_version": 1, "data": {"bad": True}}).encode("utf-8"),
                "malformed_journal",
            ),
        ]
        for label, payload, expected_tag in cases:
            with (
                self.subTest(case=label),
                tempfile.TemporaryDirectory() as data_dir,
                tempfile.TemporaryDirectory() as work_dir,
            ):
                root = Path(work_dir)
                src = _create_file(root, "doc.pdf", "KEEP")
                history = HistoryService(base_dir=data_dir)
                service = OrganizerService(history_service=history)
                service.execute_plan(service.create_plan(root))
                op_id = service.last_operation_id
                assert op_id is not None

                history.journal_path.parent.mkdir(parents=True, exist_ok=True)
                history.journal_path.write_bytes(payload)

                report = history.recover_pending_undo()
                self.assertEqual(report.unresolved_operations, (expected_tag,))
                self.assertEqual(history.journal_path.read_bytes(), payload)

                with self.assertRaises(UnresolvedUndoJournalError) as ctx:
                    history.undo_operation(op_id)
                self.assertEqual(ctx.exception.unresolved_operations, (expected_tag,))
                self.assertEqual(history.journal_path.read_bytes(), payload)
                self.assertFalse(src.exists())
                self.assertEqual(
                    (root / "Documents" / "doc.pdf").read_text(encoding="utf-8"), "KEEP"
                )

    def test_d_history_read_apis_block_on_unresolved_and_reconcile_when_resolvable(self):
        with tempfile.TemporaryDirectory() as data_dir, tempfile.TemporaryDirectory() as work_dir:
            root = Path(work_dir)
            src = _create_file(root, "doc.pdf", "DATA")
            history = HistoryService(base_dir=data_dir)
            service = OrganizerService(history_service=history)
            service.execute_plan(service.create_plan(root))
            op_id = service.last_operation_id
            assert op_id is not None
            op = history.get_operation(op_id)
            assert op is not None and op.root_identity is not None

            # 1. Corrupt journal blocks ALL three read APIs.
            history.journal_path.write_text("{corrupt", encoding="utf-8")
            with self.assertRaises(UnresolvedUndoJournalError):
                history.load_operations()
            with self.assertRaises(UnresolvedUndoJournalError):
                history.get_operation(op_id)
            with self.assertRaises(UnresolvedUndoJournalError):
                history.get_latest_undoable()

            # 2. Resolvable journal reconciles cleanly before exposing history.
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
            loaded = history.load_operations()
            self.assertEqual(loaded[0].undo_status, UndoStatus.UNDONE)
            self.assertFalse(history.journal_path.exists())
            self.assertEqual(history.get_operation(op_id).undo_status, UndoStatus.UNDONE)  # type: ignore[union-attr]
            self.assertIsNone(history.get_latest_undoable())

    def test_e_recovery_persistence_failure_retains_journal_and_blocks_new_undo(self):
        with tempfile.TemporaryDirectory() as data_dir, tempfile.TemporaryDirectory() as work_dir:
            root = Path(work_dir)
            src = _create_file(root, "doc.pdf", "ALPHA")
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
            journal_bytes = history.journal_path.read_bytes()

            real_replace = os.replace

            def fail_history_save(temp_file, target_file):
                if Path(target_file) == history.path:
                    raise OSError("disk full during recovery")
                return real_replace(temp_file, target_file)

            with (
                patch("src.infrastructure.storage.os.replace", side_effect=fail_history_save),
                self.assertRaises(StorageError),
            ):
                history.recover_pending_undo()

            self.assertEqual(history.journal_path.read_bytes(), journal_bytes)

            with (
                patch("src.infrastructure.storage.os.replace", side_effect=fail_history_save),
                self.assertRaises(StorageError),
            ):
                history.undo_operation(op_id)

            self.assertEqual(history.journal_path.read_bytes(), journal_bytes)

            # Once storage recovers, retrying recovery reconciles idempotently.
            report = HistoryService(base_dir=data_dir).recover_pending_undo()
            self.assertEqual(report.recovered_operations, (op_id,))
            self.assertEqual(report.reconciled_moves, 1)
            self.assertEqual(report.unresolved_operations, ())
            self.assertFalse(history.journal_path.exists())
            self.assertEqual(history.get_operation(op_id).undo_status, UndoStatus.UNDONE)  # type: ignore[union-attr]
