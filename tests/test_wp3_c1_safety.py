"""Adversarial WP3-C1 regression tests for identity continuity, root pinning, and WAL recovery."""

from __future__ import annotations

import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.core import safe_fs
from src.services import (
    HistoryService,
    OrganizerService,
    UndoJournalEntry,
    UndoPersistenceError,
    UndoStatus,
)


def _create_file(folder: Path, name: str, content: str = "sample") -> Path:
    path = folder / name
    path.write_text(content, encoding="utf-8")
    return path


class TestWP3C1AdversarialSafety(unittest.TestCase):
    def test_a_destination_replaced_after_move_before_history_record_never_recorded(self):
        with tempfile.TemporaryDirectory() as data_dir, tempfile.TemporaryDirectory() as work_dir:
            root = Path(work_dir)
            src = _create_file(root, "report.pdf", "ORIGINAL")
            history = HistoryService(base_dir=data_dir)
            service = OrganizerService(history_service=history)
            plan = service.create_plan(root)

            real_move = safe_fs._move_file
            impostor_identity: tuple[int, int] | None = None

            def move_then_swap_destination(source, destination, *, expected_identity=None):
                nonlocal impostor_identity
                moved_id = real_move(source, destination, expected_identity=expected_identity)
                # Simulate another process replacing ``destination`` immediately
                # after the move handle closes and BEFORE history is persisted.
                destination.unlink()
                destination.write_text("IMPOSTOR_FILE", encoding="utf-8")
                imp_stat = os.lstat(destination)
                impostor_identity = (imp_stat.st_dev, imp_stat.st_ino)
                return moved_id

            with patch("src.core.safe_fs._move_file", side_effect=move_then_swap_destination):
                service.execute_plan(plan)

            op_id = service.last_operation_id
            assert op_id is not None
            assert impostor_identity is not None
            record = history.get_operation(op_id)
            assert record is not None
            recorded_id = record.moves[0].destination_identity
            self.assertIsNotNone(recorded_id)
            assert recorded_id is not None
            # Recorded identity must belong to the moved original, NOT the impostor.
            self.assertNotEqual((recorded_id.dev, recorded_id.ino), impostor_identity)

            # Persistent Undo MUST refuse the impostor and leave it untouched.
            result = HistoryService(base_dir=data_dir).undo_operation(op_id)
            self.assertFalse(result.history_persisted)
            self.assertEqual(result.restored_files, ())
            self.assertFalse(src.exists())
            self.assertEqual(
                (root / "Documents" / "report.pdf").read_text(encoding="utf-8"),
                "IMPOSTOR_FILE",
            )

    def test_c_real_root_directory_replacement_rejected_on_undo(self):
        with tempfile.TemporaryDirectory() as data_dir, tempfile.TemporaryDirectory() as parent_dir:
            parent = Path(parent_dir)
            root = parent / "SelectedRoot"
            root.mkdir()
            _create_file(root, "secret.pdf", "ORIGINAL")
            history = HistoryService(base_dir=data_dir)
            service = OrganizerService(history_service=history)
            service.execute_plan(service.create_plan(root))
            op_id = service.last_operation_id
            assert op_id is not None

            # Real directory swap: rename original root and create a brand-new dir at same path.
            moved_root = parent / "SelectedRoot_MOVED"
            os.rename(root, moved_root)
            self.addCleanup(shutil.rmtree, moved_root, ignore_errors=True)
            root.mkdir()
            decoy_docs = root / "Documents"
            decoy_docs.mkdir()
            decoy = _create_file(decoy_docs, "secret.pdf", "DECOY")

            result = HistoryService(base_dir=data_dir).undo_operation(op_id)
            self.assertFalse(result.history_persisted)
            self.assertEqual(result.restored_files, ())
            self.assertFalse((root / "secret.pdf").exists())
            self.assertEqual(decoy.read_text(encoding="utf-8"), "DECOY")
            self.assertEqual(
                (moved_root / "Documents" / "secret.pdf").read_text(encoding="utf-8"),
                "ORIGINAL",
            )

    def test_d_root_replaced_between_planning_and_execution_fails_closed(self):
        with tempfile.TemporaryDirectory() as data_dir, tempfile.TemporaryDirectory() as parent_dir:
            parent = Path(parent_dir)
            root = parent / "Target"
            root.mkdir()
            _create_file(root, "doc.pdf", "ORIGINAL")
            history = HistoryService(base_dir=data_dir)
            service = OrganizerService(history_service=history)
            plan = service.create_plan(root)
            self.assertIsNotNone(plan.root_identity)
            orig_root_id = plan.root_identity

            moved_root = parent / "Target_MOVED"
            os.rename(root, moved_root)
            self.addCleanup(shutil.rmtree, moved_root, ignore_errors=True)
            root.mkdir()
            decoy = _create_file(root, "doc.pdf", "DECOY")

            with self.assertRaises(OSError) as ctx:
                service.execute_plan(plan)

            self.assertIn("root folder changed", str(ctx.exception).lower())
            self.assertEqual(decoy.read_text(encoding="utf-8"), "DECOY")
            self.assertFalse((root / "Documents").exists())
            rec = history.get_operation(service.last_operation_id or "")
            assert rec is not None
            # Stored root_identity must be the pre-execution original, never the replacement.
            self.assertEqual(rec.root_identity, orig_root_id)
            self.assertFalse(rec.can_undo)

    def test_e_undo_persistence_failure_reports_restored_and_recovers_on_restart(self):
        with tempfile.TemporaryDirectory() as data_dir, tempfile.TemporaryDirectory() as work_dir:
            root = Path(work_dir)
            f1 = _create_file(root, "a.pdf", "alpha")
            f2 = _create_file(root, "b.pdf", "beta")
            history = HistoryService(base_dir=data_dir)
            service = OrganizerService(history_service=history)
            service.execute_plan(service.create_plan(root))
            op_id = service.last_operation_id
            assert op_id is not None

            real_replace = os.replace

            def fail_history_commit(src, dst):
                if Path(dst) == history.path:
                    raise OSError("history disk full")
                return real_replace(src, dst)

            with (
                patch("src.infrastructure.storage.os.replace", side_effect=fail_history_commit),
                self.assertRaises(UndoPersistenceError) as ctx,
            ):
                history.undo_operation(op_id)

            err = ctx.exception
            self.assertEqual(err.operation_id, op_id)
            self.assertEqual(len(err.restored_files), 2)
            self.assertEqual(err.unrestored_files, ())
            self.assertEqual(err.undo_status, UndoStatus.UNDONE)
            self.assertTrue(err.journal_retained)
            self.assertFalse(err.manual_recovery_required)
            # Disk has restored files; history.json is still NOT_UNDONE; journal retained.
            self.assertEqual(f1.read_text(encoding="utf-8"), "alpha")
            self.assertEqual(f2.read_text(encoding="utf-8"), "beta")
            self.assertTrue(history.journal_path.exists())
            stale = history._load_operations_raw()[0]
            self.assertEqual(stale.undo_status, UndoStatus.NOT_UNDONE)

            # Service reconstruction recovers automatically from the retained journal.
            restarted = HistoryService(base_dir=data_dir)
            report = restarted.recover_pending_undo()
            self.assertEqual(report.recovered_operations, (op_id,))
            self.assertEqual(report.reconciled_moves, 2)
            self.assertEqual(report.unresolved_operations, ())
            self.assertFalse(restarted.journal_path.exists())

            reconciled = restarted.get_operation(op_id)
            assert reconciled is not None
            self.assertEqual(reconciled.undo_status, UndoStatus.UNDONE)
            # Retry cannot overwrite or move anything again.
            retry = restarted.undo_operation(op_id)
            self.assertFalse(retry.history_persisted)
            self.assertEqual(retry.restored_files, ())

    def test_f_interrupted_undo_journal_recovery_all_boundaries(self):
        with tempfile.TemporaryDirectory() as data_dir, tempfile.TemporaryDirectory() as work_dir:
            root = Path(work_dir)
            f1 = _create_file(root, "a.pdf", "alpha")
            history = HistoryService(base_dir=data_dir)
            service = OrganizerService(history_service=history)
            service.execute_plan(service.create_plan(root))
            op_id = service.last_operation_id
            assert op_id is not None
            op = history.get_operation(op_id)
            assert op is not None and op.root_identity is not None

            # Boundary 1: intent written, crash BEFORE move (file still at destination).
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
            rep1 = HistoryService(base_dir=data_dir).recover_pending_undo()
            self.assertEqual(rep1.reconciled_moves, 0)
            self.assertEqual(rep1.unresolved_operations, ())
            op1 = history.get_operation(op_id)
            assert op1 is not None
            self.assertFalse(op1.moves[0].undone)

            # Boundary 2: crash AFTER move completed on disk (source matches identity).
            os.rename(root / "Documents" / "a.pdf", f1)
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
            rep2 = HistoryService(base_dir=data_dir).recover_pending_undo()
            self.assertEqual(rep2.reconciled_moves, 1)
            self.assertEqual(rep2.unresolved_operations, ())
            op2 = history.get_operation(op_id)
            assert op2 is not None
            self.assertEqual(op2.undo_status, UndoStatus.UNDONE)
            self.assertTrue(op2.moves[0].undone)

        # Boundary 3: ambiguous state (both missing / impostor at source) stays unresolved.
        with tempfile.TemporaryDirectory() as data_dir, tempfile.TemporaryDirectory() as work_dir:
            root = Path(work_dir)
            _create_file(root, "a.pdf", "alpha")
            history = HistoryService(base_dir=data_dir)
            service = OrganizerService(history_service=history)
            service.execute_plan(service.create_plan(root))
            op_id = service.last_operation_id
            assert op_id is not None
            op = history.get_operation(op_id)
            assert op is not None and op.root_identity is not None

            (root / "Documents" / "a.pdf").unlink()
            _create_file(root, "a.pdf", "IMPOSTOR_SOURCE")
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
            rep3 = HistoryService(base_dir=data_dir).recover_pending_undo()
            self.assertEqual(rep3.unresolved_operations, (op_id,))
            self.assertEqual(rep3.reconciled_moves, 0)
            self.assertTrue(history.journal_path.exists())
            op3 = history._load_operations_raw()[0]
            self.assertFalse(op3.moves[0].undone)

    def test_g_cross_volume_returns_created_handle_identity_simulated(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = _create_file(root, "src.bin", "cross-volume-payload")
            destination = root / "dst.bin"
            src_stat = os.lstat(source)
            expected = (src_stat.st_dev, src_stat.st_ino, src_stat.st_size, src_stat.st_mtime_ns)

            returned_id = safe_fs._cross_volume_move_no_clobber(
                source,
                destination,
                expected_identity=expected,
            )
            self.assertIsNotNone(returned_id)
            assert returned_id is not None
            self.assertGreater(returned_id[1], 0)
            actual_stat = os.lstat(destination)
            self.assertEqual(
                (returned_id[0], returned_id[1], returned_id[2]),
                (actual_stat.st_dev, actual_stat.st_ino, actual_stat.st_size),
            )
            self.assertFalse(source.exists())

            # Replacing destination after close must not match the returned identity.
            destination.unlink()
            _create_file(root, "dst.bin", "REPLACED_AFTER_COPY")
            self.assertFalse(safe_fs._matches_expected_identity(os.lstat(destination), returned_id))

    @unittest.skipUnless(os.name == "nt", "Windows verified-handle runtime test")
    def test_h_windows_persistent_undo_uses_verified_handle_never_os_rename(self):
        with tempfile.TemporaryDirectory() as data_dir, tempfile.TemporaryDirectory() as work_dir:
            root = Path(work_dir)
            _create_file(root, "note.txt", "verified")
            history = HistoryService(base_dir=data_dir)
            service = OrganizerService(history_service=history)
            service.execute_plan(service.create_plan(root))
            op_id = service.last_operation_id
            assert op_id is not None

            real_verified_rename = safe_fs._rename_windows_verified_handle
            verified_calls = 0

            def spy_verified(src, dst, expected_identity):
                nonlocal verified_calls
                verified_calls += 1
                return real_verified_rename(src, dst, expected_identity)

            with (
                patch(
                    "src.core.safe_fs._rename_windows_verified_handle",
                    side_effect=spy_verified,
                ),
                patch(
                    "src.core.safe_fs.os.rename",
                    side_effect=AssertionError("os.rename fallback must never run"),
                ),
            ):
                result = history.undo_operation(op_id)

            self.assertEqual(verified_calls, 1)
            self.assertEqual(result.undo_status, UndoStatus.UNDONE)
            self.assertEqual((root / "note.txt").read_text(encoding="utf-8"), "verified")

    def test_reparse_root_marked_not_undoable_for_persistent_history(self):
        with tempfile.TemporaryDirectory() as data_dir, tempfile.TemporaryDirectory() as work_dir:
            root = Path(work_dir)
            _create_file(root, "a.pdf", "alpha")
            history = HistoryService(base_dir=data_dir)
            service = OrganizerService(history_service=history)

            def root_is_junction(self_path: Path) -> bool:
                return self_path == root

            with patch.object(Path, "is_junction", autospec=True, side_effect=root_is_junction):
                plan = service.create_plan(root)
                self.assertIsNone(plan.root_identity)
                service.execute_plan(plan)

            rec = history.get_operation(service.last_operation_id or "")
            assert rec is not None
            self.assertIsNone(rec.root_identity)
            self.assertEqual(rec.undo_status, UndoStatus.NOT_UNDOABLE)
            self.assertFalse(rec.can_undo)
