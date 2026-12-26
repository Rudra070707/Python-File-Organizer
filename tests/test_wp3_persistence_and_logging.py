"""Tests for WP3: storage, settings, history, persistent Undo, and structured logging."""

from __future__ import annotations

import json
import logging
import os
import sys
import tempfile
import threading
import unittest
from logging.handlers import RotatingFileHandler
from pathlib import Path, PurePosixPath
from unittest.mock import patch

from src.core import DuplicateStrategy, SourceIdentity, safe_fs
from src.infrastructure import (
    AtomicJsonStore,
    CorruptDataError,
    StorageError,
    UnsupportedSchemaVersionError,
    configure_logging,
    format_event,
    get_app_data_paths,
    redact_path,
    resolve_app_data_dir,
    safe_log,
)
from src.services import (
    AppSettings,
    FolderIdentity,
    HistoryOperationStatus,
    HistoryService,
    MovedFileRecord,
    OperationCancelledError,
    OperationRecord,
    OrganizerService,
    PlanExecutionError,
    SettingsService,
    ThemePreference,
    UndoStatus,
)


def _create_file(folder: Path, name: str, content: str = "sample") -> Path:
    path = folder / name
    path.write_text(content, encoding="utf-8")
    return path


def _close_logger_handlers(logger: logging.Logger) -> None:
    for handler in list(logger.handlers):
        handler.close()
        logger.removeHandler(handler)


class TestAppDataPathsAndStorage(unittest.TestCase):
    def test_resolve_app_data_dir_injected_and_does_not_create_dirs(self):
        with tempfile.TemporaryDirectory() as td:
            injected = Path(td) / "CustomAppData"
            paths = get_app_data_paths(injected)
            self.assertEqual(paths.root, injected)
            self.assertEqual(paths.settings_file, injected / "settings" / "settings.json")
            self.assertEqual(paths.history_file, injected / "history" / "history.json")
            self.assertEqual(paths.log_file, injected / "logs" / "file-organizer.log")
            self.assertFalse(injected.exists())

    def test_resolve_app_data_dir_platform_rules(self):
        with (
            patch("src.infrastructure.storage.os.name", "nt"),
            patch.dict(os.environ, {"LOCALAPPDATA": r"C:\Users\Demo\AppData\Local"}, clear=False),
        ):
            self.assertEqual(
                resolve_app_data_dir(),
                Path(r"C:\Users\Demo\AppData\Local") / "FileOrganizer",
            )

        with (
            patch("src.infrastructure.storage.os.name", "nt"),
            patch.dict(os.environ, {"LOCALAPPDATA": ""}, clear=False),
            self.assertRaises(StorageError),
        ):
            resolve_app_data_dir()

        with (
            patch("src.infrastructure.storage.os.name", "nt"),
            patch.dict(os.environ, {"LOCALAPPDATA": "relative/path"}, clear=False),
            self.assertRaises(StorageError),
        ):
            resolve_app_data_dir()

        with (
            patch("src.infrastructure.storage.os.name", "posix"),
            patch("src.infrastructure.storage.Path", PurePosixPath),
            patch.dict(os.environ, {"XDG_DATA_HOME": "/tmp/xdg-data"}, clear=False),
        ):
            resolved = resolve_app_data_dir()
            self.assertEqual(resolved, PurePosixPath("/tmp/xdg-data/FileOrganizer"))

        class _FakePosixPath(PurePosixPath):
            @classmethod
            def home(cls) -> _FakePosixPath:
                return cls("/home/demo")

        with (
            patch("src.infrastructure.storage.os.name", "posix"),
            patch("src.infrastructure.storage.Path", _FakePosixPath),
            patch.dict(os.environ, {"XDG_DATA_HOME": ""}, clear=False),
        ):
            resolved = resolve_app_data_dir()
            self.assertEqual(resolved, PurePosixPath("/home/demo/.local/share/FileOrganizer"))

    def test_storage_rejects_path_traversal_and_invalid_names(self):
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(StorageError):
                AtomicJsonStore(Path(td) / ".." / "escape.json", schema_version=1)
            with self.assertRaises(StorageError):
                AtomicJsonStore("", schema_version=1)
            with self.assertRaises(StorageError):
                AtomicJsonStore("bad\x00.json", schema_version=1)

    def test_atomic_save_load_round_trip_and_unicode(self):
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "sub" / "data.json"
            store = AtomicJsonStore(target, schema_version=1)
            self.assertIsNone(store.load())

            payload = {"name": "café_\U0001f680", "nested": {"count": 3}}
            store.save(payload)
            payload["nested"]["count"] = 999

            loaded = store.load()
            self.assertEqual(loaded, {"name": "café_\U0001f680", "nested": {"count": 3}})
            raw = json.loads(target.read_text(encoding="utf-8"))
            self.assertEqual(raw["schema_version"], 1)
            # No leftover temp files.
            self.assertEqual([p.name for p in target.parent.iterdir()], ["data.json"])

    def test_write_failure_preserves_existing_file_and_cleans_temp(self):
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "data.json"
            store = AtomicJsonStore(target, schema_version=1)
            store.save({"value": "original"})
            original_text = target.read_text(encoding="utf-8")

            with (
                patch("src.infrastructure.storage.os.replace", side_effect=OSError("disk full")),
                self.assertRaises(StorageError),
            ):
                store.save({"value": "replacement"})

            self.assertEqual(target.read_text(encoding="utf-8"), original_text)
            self.assertEqual([p.name for p in target.parent.iterdir()], ["data.json"])

    def test_corrupt_json_and_invalid_utf8_quarantined_without_data_loss(self):
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "data.json"
            store = AtomicJsonStore(target, schema_version=1)

            # Invalid JSON.
            target.write_text("{not valid json", encoding="utf-8")
            with self.assertRaises(CorruptDataError) as ctx_json:
                store.load()
            self.assertIsNotNone(ctx_json.exception.backup_path)
            assert ctx_json.exception.backup_path is not None
            self.assertEqual(
                ctx_json.exception.backup_path.read_text(encoding="utf-8"),
                "{not valid json",
            )
            self.assertEqual(target.read_text(encoding="utf-8"), "{not valid json")

            # Invalid UTF-8.
            bad_bytes = b"\xff\xfe\x00\x01"
            target.write_bytes(bad_bytes)
            with self.assertRaises(CorruptDataError) as ctx_utf8:
                store.load()
            self.assertIsNotNone(ctx_utf8.exception.backup_path)
            assert ctx_utf8.exception.backup_path is not None
            self.assertEqual(ctx_utf8.exception.backup_path.read_bytes(), bad_bytes)

    def test_unsupported_schema_version_and_oversized_and_permission_error(self):
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "data.json"
            target.write_text(
                json.dumps({"schema_version": 99, "data": {"future": True}}),
                encoding="utf-8",
            )
            store = AtomicJsonStore(target, schema_version=1, max_bytes=256)
            before = target.read_text(encoding="utf-8")
            with self.assertRaises(UnsupportedSchemaVersionError) as ctx:
                store.load()
            self.assertEqual(ctx.exception.found_version, 99)
            self.assertEqual(ctx.exception.supported_version, 1)
            self.assertEqual(target.read_text(encoding="utf-8"), before)

            # Oversized read and write.
            target.write_text("x" * 300, encoding="utf-8")
            with self.assertRaises(StorageError):
                store.load()
            with self.assertRaises(StorageError):
                store.save({"blob": "x" * 300})

            # Permission error.
            with (
                patch("src.infrastructure.storage.os.lstat", side_effect=PermissionError("denied")),
                self.assertRaises(StorageError),
            ):
                store.load()

            # Permission error raised while inspecting symlink/junction state (Python 3.11 path).
            with (
                patch(
                    "src.infrastructure.storage.safe_fs._is_link_or_junction",
                    side_effect=PermissionError("denied"),
                ),
                self.assertRaises(StorageError),
            ):
                store.load()

            def deny_parent_only(candidate: Path) -> bool:
                if candidate == target.parent:
                    raise PermissionError("parent denied")
                return False

            with (
                patch(
                    "src.infrastructure.storage.safe_fs._is_link_or_junction",
                    side_effect=deny_parent_only,
                ),
                self.assertRaises(StorageError),
            ):
                store.load()

    def test_concurrent_in_process_access_is_consistent(self):
        with tempfile.TemporaryDirectory() as td:
            store = AtomicJsonStore(Path(td) / "shared.json", schema_version=1)
            errors: list[BaseException] = []

            def worker(idx: int) -> None:
                try:
                    for step in range(15):
                        store.save({"worker": idx, "step": step})
                        data = store.load()
                        assert data is not None and "worker" in data and "step" in data
                except BaseException as exc:  # pragma: no cover
                    errors.append(exc)

            threads = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()

            self.assertEqual(errors, [])
            final = store.load()
            self.assertIsNotNone(final)


class TestSettingsService(unittest.TestCase):
    def test_defaults_round_trip_update_and_no_tkinter(self):
        self.assertNotIn("tkinter", sys.modules.get("src.services.settings_service").__dict__)
        with tempfile.TemporaryDirectory() as td:
            service = SettingsService(base_dir=td)
            loaded = service.load()
            self.assertEqual(loaded, AppSettings())
            self.assertFalse(service.path.exists())

            updated = service.update(
                last_folder=r"C:\Demo\Files",
                duplicate_strategy=DuplicateStrategy.SKIP,
                theme=ThemePreference.DARK,
            )
            self.assertTrue(service.path.exists())
            reloaded = SettingsService(base_dir=td).load()
            self.assertEqual(reloaded, updated)
            self.assertEqual(reloaded.duplicate_strategy, DuplicateStrategy.SKIP)
            self.assertEqual(reloaded.theme, ThemePreference.DARK)

            # Explicit clear of last_folder.
            cleared = service.update(last_folder=None)
            self.assertIsNone(cleared.last_folder)
            self.assertIsNone(SettingsService(base_dir=td).load().last_folder)

    def test_invalid_values_corrupt_file_and_future_version(self):
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(ValueError):
                AppSettings(last_folder="   ")
            with self.assertRaises(ValueError):
                AppSettings(duplicate_strategy="overwrite")  # type: ignore[arg-type]
            with self.assertRaises(ValueError):
                AppSettings(theme="neon")  # type: ignore[arg-type]
            with self.assertRaises(ValueError):
                AppSettings(schema_version=2)

            service = SettingsService(base_dir=td)
            service.path.parent.mkdir(parents=True, exist_ok=True)

            # Corrupt JSON recovered with backup.
            service.path.write_text("{broken", encoding="utf-8")
            recovered = service.load()
            self.assertEqual(recovered, AppSettings())
            self.assertTrue(service.last_load_result.recovered_from_corruption)
            self.assertIsNotNone(service.last_load_result.backup_path)

            # Invalid enum value quarantined and recovered.
            service.path.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "data": {"duplicate_strategy": "clobber", "theme": "dark"},
                    }
                ),
                encoding="utf-8",
            )
            recovered2 = service.load()
            self.assertEqual(recovered2, AppSettings())
            self.assertTrue(service.last_load_result.recovered_from_corruption)

            # Future schema version raises without overwriting.
            future_text = json.dumps({"schema_version": 5, "data": {"theme": "dark"}})
            service.path.write_text(future_text, encoding="utf-8")
            with self.assertRaises(UnsupportedSchemaVersionError):
                service.load()
            self.assertEqual(service.path.read_text(encoding="utf-8"), future_text)

    def test_failed_save_does_not_mutate_current_state(self):
        with tempfile.TemporaryDirectory() as td:
            service = SettingsService(base_dir=td)
            initial = service.update(theme=ThemePreference.LIGHT)
            with (
                patch("src.infrastructure.storage.os.replace", side_effect=OSError("readonly")),
                self.assertRaises(StorageError),
            ):
                service.update(theme=ThemePreference.DARK)
            self.assertEqual(service.current, initial)
            self.assertEqual(SettingsService(base_dir=td).load(), initial)


class TestHistoryAndPersistentUndo(unittest.TestCase):
    def test_end_to_end_organize_restart_and_persistent_undo(self):
        with tempfile.TemporaryDirectory() as data_dir, tempfile.TemporaryDirectory() as work_dir:
            root = Path(work_dir)
            f1 = _create_file(root, "report.pdf", "pdf-body")
            f2 = _create_file(root, "photo.jpg", "jpg-body")
            logger = configure_logging(
                base_dir=data_dir,
                logger_name="file_organizer.test.e2e",
            )
            try:
                history = HistoryService(base_dir=data_dir, logger=logger)
                service = OrganizerService(history_service=history, logger=logger)

                # Dry run must never record history.
                dry = service.dry_run(root)
                self.assertFalse(dry.executed)
                self.assertEqual(history.load_operations(), ())

                plan = service.create_plan(root)
                dry2 = service.execute_plan(plan, dry_run=True)
                self.assertFalse(dry2.executed)
                self.assertEqual(history.load_operations(), ())

                moved = service.execute_plan(plan)
                self.assertEqual(len(moved), 2)
                op_id = service.last_operation_id
                assert op_id is not None

                # Simulate full restart with fresh HistoryService & OrganizerService.
                restarted_history = HistoryService(base_dir=data_dir, logger=logger)
                restarted_service = OrganizerService(
                    history_service=restarted_history, logger=logger
                )
                latest = restarted_history.get_latest_undoable()
                self.assertIsNotNone(latest)
                assert latest is not None
                self.assertEqual(latest.operation_id, op_id)
                self.assertTrue(latest.can_undo)
                self.assertEqual(len(latest.moves), 2)
                self.assertTrue(all(m.destination_identity is not None for m in latest.moves))

                result = restarted_service.undo_operation(op_id)
                self.assertTrue(result.history_persisted)
                self.assertEqual(result.undo_status, UndoStatus.UNDONE)
                self.assertEqual(len(result.restored_files), 2)
                self.assertEqual(result.failed_files, ())
                self.assertEqual(f1.read_text(encoding="utf-8"), "pdf-body")
                self.assertEqual(f2.read_text(encoding="utf-8"), "jpg-body")
                self.assertFalse((root / "Documents" / "report.pdf").exists())
                self.assertFalse((root / "Images" / "photo.jpg").exists())
                self.assertIsNone(restarted_history.get_latest_undoable())

                # Second undo attempt is safely refused.
                second = restarted_service.undo_operation(op_id)
                self.assertFalse(second.history_persisted)
                self.assertEqual(second.restored_files, ())
            finally:
                _close_logger_handlers(logger)

    def test_persistent_undo_rejects_stale_replaced_modified_missing_and_recreated(self):
        with tempfile.TemporaryDirectory() as data_dir, tempfile.TemporaryDirectory() as work_dir:
            root = Path(work_dir)
            f_replaced = _create_file(root, "replaced.pdf", "orig-replaced")
            f_modified = _create_file(root, "modified.pdf", "orig-modified")
            f_missing = _create_file(root, "missing.pdf", "orig-missing")
            f_recreated = _create_file(root, "recreated.pdf", "orig-recreated")
            history = HistoryService(base_dir=data_dir)
            service = OrganizerService(history_service=history)
            plan = service.create_plan(root)
            service.execute_plan(plan)
            op_id = service.last_operation_id
            assert op_id is not None

            docs = root / "Documents"
            # 1. Replace with different file having same name.
            (docs / "replaced.pdf").unlink()
            _create_file(docs, "replaced.pdf", "IMPOSTOR")
            # 2. Modify destination content (changes size/mtime).
            (docs / "modified.pdf").write_text("orig-modified-CHANGED", encoding="utf-8")
            # 3. Delete destination.
            (docs / "missing.pdf").unlink()
            # 4. Recreate original source path.
            _create_file(root, "recreated.pdf", "NEW-SOURCE")

            result = HistoryService(base_dir=data_dir).undo_operation(op_id)
            self.assertFalse(result.history_persisted)
            self.assertEqual(result.restored_files, ())
            self.assertEqual(len(result.failed_files), 4)
            # Zero overwrites or unintended moves.
            self.assertFalse(f_replaced.exists())
            self.assertEqual((docs / "replaced.pdf").read_text(encoding="utf-8"), "IMPOSTOR")
            self.assertFalse(f_modified.exists())
            self.assertEqual(
                (docs / "modified.pdf").read_text(encoding="utf-8"), "orig-modified-CHANGED"
            )
            self.assertFalse(f_missing.exists())
            self.assertEqual(f_recreated.read_text(encoding="utf-8"), "NEW-SOURCE")
            self.assertEqual((docs / "recreated.pdf").read_text(encoding="utf-8"), "orig-recreated")

            # History record preserved unchanged.
            stored = HistoryService(base_dir=data_dir).get_operation(op_id)
            assert stored is not None
            self.assertEqual(stored.undo_status, UndoStatus.NOT_UNDONE)
            self.assertTrue(all(not m.undone for m in stored.moves))

    def test_persistent_undo_rejects_replaced_root_and_junction_dir(self):
        with tempfile.TemporaryDirectory() as data_dir, tempfile.TemporaryDirectory() as work_dir:
            root = Path(work_dir)
            _create_file(root, "report.pdf", "secret")
            history = HistoryService(base_dir=data_dir)
            service = OrganizerService(history_service=history)
            plan = service.create_plan(root)
            service.execute_plan(plan)
            op_id = service.last_operation_id
            assert op_id is not None

            # Junction/symlink destination directory refused.
            docs = root / "Documents"

            def fake_junction(self_path: Path) -> bool:
                return self_path == docs

            with patch("src.core.safe_fs._is_junction", side_effect=fake_junction):
                junc_result = history.undo_operation(op_id)
            self.assertFalse(junc_result.history_persisted)
            self.assertEqual(junc_result.restored_files, ())
            self.assertIn("unsafe", junc_result.failed_files[0][1].lower())

            # Replaced root identity refused.
            op = history.get_operation(op_id)
            assert op is not None
            wrong_root_op = OperationRecord(
                operation_id="wrong-root",
                timestamp=op.timestamp,
                root_folder=op.root_folder,
                root_identity=FolderIdentity(
                    dev=op.root_identity.dev, ino=op.root_identity.ino + 1
                ),  # type: ignore[union-attr]
                status=op.status,
                moves=op.moves,
            )
            history.record_operation(wrong_root_op)
            root_result = history.undo_operation("wrong-root")
            self.assertFalse(root_result.history_persisted)
            self.assertIn("root folder", root_result.failed_files[0][1].lower())

    def test_partial_undo_and_missing_identity_and_dry_run_rejected(self):
        with tempfile.TemporaryDirectory() as data_dir, tempfile.TemporaryDirectory() as work_dir:
            root = Path(work_dir)
            good = _create_file(root, "good.pdf", "good")
            bad = _create_file(root, "bad.pdf", "bad")
            history = HistoryService(base_dir=data_dir)
            service = OrganizerService(history_service=history)

            dry = service.dry_run(root)
            with self.assertRaises(TypeError):
                history.record_from_execution(
                    root=root,
                    status=HistoryOperationStatus.COMPLETED,
                    moved_files=dry,  # type: ignore[arg-type]
                )

            plan = service.create_plan(root)
            service.execute_plan(plan)
            op_id = service.last_operation_id
            assert op_id is not None

            # Block restoring bad.pdf while good.pdf restores cleanly.
            _create_file(root, "bad.pdf", "blocker")
            result = history.undo_operation(op_id)
            self.assertTrue(result.history_persisted)
            self.assertEqual(result.undo_status, UndoStatus.PARTIALLY_UNDONE)
            self.assertEqual(len(result.restored_files), 1)
            self.assertEqual(len(result.failed_files), 1)
            self.assertEqual(good.read_text(encoding="utf-8"), "good")
            self.assertEqual(bad.read_text(encoding="utf-8"), "blocker")

            # Missing identity metadata is marked NOT_UNDOABLE.
            no_id_rec = history.record_from_execution(
                root=root,
                status=HistoryOperationStatus.COMPLETED,
                moved_files=[
                    {
                        "source": root / "x.txt",
                        "destination": root / "Documents" / "x.txt",
                        "category": "Documents",
                    }
                ],
            )
            self.assertFalse(no_id_rec.can_undo)
            self.assertEqual(no_id_rec.undo_status, UndoStatus.NOT_UNDOABLE)

            # _restore_single_move fails closed on zero inode.
            self.assertFalse(
                safe_fs._restore_single_move(
                    good,
                    root / "Documents" / "good.pdf",
                    root=root,
                    expected_identity=(1, 0, 4, 1),
                )
            )

    def test_history_records_partial_cancel_failed_dedup_bounds_and_malformed(self):
        with tempfile.TemporaryDirectory() as data_dir, tempfile.TemporaryDirectory() as work_dir:
            root = Path(work_dir)
            first = _create_file(root, "a.pdf", "first")
            _create_file(root, "b.pdf", "second")
            _create_file(root, "c.pdf", "third")
            history = HistoryService(base_dir=data_dir, max_records=2)
            service = OrganizerService(history_service=history)

            plan = service.create_plan(root)
            docs = root / "Documents"
            docs.mkdir()
            _create_file(docs, "c.pdf", "competitor")
            real_move = safe_fs._move_file

            def move_then_block_first(src, dst, *, expected_identity=None):
                real_move(src, dst, expected_identity=expected_identity)
                if src == first:
                    _create_file(root, "a.pdf", "blocker")

            with (
                patch("src.core.safe_fs._move_file", side_effect=move_then_block_first),
                self.assertRaises(PlanExecutionError),
            ):
                service.execute_plan(plan)

            partial = history.get_operation(service.last_operation_id or "")
            assert partial is not None
            self.assertEqual(partial.status, HistoryOperationStatus.PARTIAL)
            # Only unrestored move (a.pdf) remains recorded; b.pdf was rolled back.
            self.assertEqual([Path(m.source).name for m in partial.moves], ["a.pdf"])
            self.assertEqual(partial.rolled_back_count, 1)

            # Cancelled with full rollback records empty moves & NOT_UNDOABLE.
            cancel = threading.Event()
            cancel.set()
            with self.assertRaises(OperationCancelledError):
                service.execute_plan(plan, cancel_event=cancel)
            cancelled = history.get_operation(service.last_operation_id or "")
            assert cancelled is not None
            self.assertEqual(cancelled.status, HistoryOperationStatus.CANCELLED)
            self.assertEqual(cancelled.moves, ())
            self.assertFalse(cancelled.can_undo)

            # Duplicate operation_id does not duplicate; max_records=2 caps size.
            dup = history.record_operation(cancelled)
            self.assertEqual(dup.operation_id, cancelled.operation_id)
            self.assertEqual(len(history.load_operations()), 2)

            # Malformed record inside list is quarantined & skipped.
            raw = json.loads(history.path.read_text(encoding="utf-8"))
            raw["data"]["operations"].append({"bad": "entry"})
            history.path.write_text(json.dumps(raw), encoding="utf-8")
            loaded = history.load_operations()
            self.assertEqual(len(loaded), 2)
            self.assertIsNotNone(history.last_backup_path)
            self.assertIn("Skipped 1", history.last_load_warning or "")

    def test_failed_history_save_after_undo_raises_storage_error(self):
        with tempfile.TemporaryDirectory() as data_dir, tempfile.TemporaryDirectory() as work_dir:
            root = Path(work_dir)
            src = _create_file(root, "a.pdf", "alpha")
            history = HistoryService(base_dir=data_dir)
            service = OrganizerService(history_service=history)
            service.execute_plan(service.create_plan(root))
            op_id = service.last_operation_id
            assert op_id is not None

            real_replace = os.replace

            def fail_history_replace(temp_file, target_file):
                if Path(target_file) == history.path:
                    raise OSError("disk full")
                return real_replace(temp_file, target_file)

            with (
                patch("src.infrastructure.storage.os.replace", side_effect=fail_history_replace),
                self.assertRaises(StorageError),
            ):
                history.undo_operation(op_id)

            # File was restored on disk and WAL journal was retained for recovery.
            self.assertEqual(src.read_text(encoding="utf-8"), "alpha")
            self.assertFalse((root / "Documents" / "a.pdf").exists())
            self.assertTrue(history.journal_path.exists())
            restarted = HistoryService(base_dir=data_dir)
            report = restarted.recover_pending_undo()
            self.assertEqual(report.recovered_operations, (op_id,))
            self.assertEqual(report.unresolved_operations, ())
            self.assertFalse(restarted.journal_path.exists())
            reconciled = restarted.get_operation(op_id)
            assert reconciled is not None
            self.assertEqual(reconciled.undo_status, UndoStatus.UNDONE)

    def test_history_models_and_identity_validation(self):
        ident = SourceIdentity(dev=1, ino=42, size_bytes=5, mtime_ns=99)
        move = MovedFileRecord(
            source="C:/a.pdf",
            destination="C:/Documents/a.pdf",
            category="Documents",
            destination_identity=ident,
        )
        round_trip = MovedFileRecord.from_dict(move.to_dict())
        self.assertEqual(round_trip, move)
        with self.assertRaises(ValueError):
            MovedFileRecord.from_dict({"source": "", "destination": "x", "category": "Others"})
        with self.assertRaises(ValueError):
            FolderIdentity(dev=1, ino=0)


class TestStructuredLogging(unittest.TestCase):
    def test_configure_logging_idempotent_rotation_and_root_untouched(self):
        root_logger = logging.getLogger()
        root_handlers_before = list(root_logger.handlers)
        root_level_before = root_logger.level
        logger_name = "file_organizer.test.rotation"

        with tempfile.TemporaryDirectory() as td:
            log_file = Path(td) / "logs" / "file-organizer.log"
            logger1 = configure_logging(
                log_file=log_file,
                level=logging.INFO,
                max_bytes=200,
                backup_count=2,
                logger_name=logger_name,
            )
            try:
                logger2 = configure_logging(
                    log_file=log_file,
                    level=logging.DEBUG,
                    max_bytes=200,
                    backup_count=2,
                    logger_name=logger_name,
                )
                self.assertIs(logger1, logger2)
                rotating = [h for h in logger1.handlers if isinstance(h, RotatingFileHandler)]
                self.assertEqual(len(rotating), 1)
                self.assertFalse(logger1.propagate)
                self.assertEqual(list(root_logger.handlers), root_handlers_before)
                self.assertEqual(root_logger.level, root_level_before)

                for i in range(15):
                    safe_log(
                        logger1,
                        logging.INFO,
                        "test_event",
                        index=i,
                        file=redact_path(r"C:\Users\Alice\Private\secret.pdf"),
                    )

                try:
                    raise RuntimeError("boom traceback")
                except RuntimeError:
                    safe_log(logger1, logging.ERROR, "error_event", exc_info=True)

                self.assertTrue(log_file.exists())
                self.assertTrue((log_file.parent / "file-organizer.log.1").exists())
                combined = "\n".join(
                    p.read_text(encoding="utf-8")
                    for p in log_file.parent.glob("file-organizer.log*")
                )
                self.assertIn("event=test_event", combined)
                self.assertIn("file=secret.pdf", combined)
                self.assertNotIn("Alice", combined)
                self.assertIn("Traceback", combined)
                self.assertIn("RuntimeError: boom traceback", combined)
            finally:
                _close_logger_handlers(logger1)

    def test_logging_failures_and_root_guard(self):
        with self.assertRaises(ValueError):
            configure_logging(logger_name="root")
        with self.assertRaises(ValueError):
            configure_logging(logger_name="")

        self.assertEqual(
            format_event("op", b=2, a="x", skipped=None),
            "event=op a=x b=2",
        )
        self.assertEqual(redact_path(None), "<none>")

        broken_logger = logging.getLogger("file_organizer.test.broken")
        self.addCleanup(_close_logger_handlers, broken_logger)
        with patch.object(broken_logger, "log", side_effect=RuntimeError("log failure")):
            # Must never raise or disrupt operations.
            safe_log(broken_logger, logging.INFO, "should_not_raise")

        with tempfile.TemporaryDirectory() as td:
            unwritable = Path(td) / "logs" / "file-organizer.log"
            with patch(
                "src.infrastructure.logging_setup.RotatingFileHandler",
                side_effect=PermissionError("denied"),
            ):
                fallback = configure_logging(
                    log_file=unwritable,
                    logger_name="file_organizer.test.unwritable",
                )
            self.addCleanup(_close_logger_handlers, fallback)
            self.assertTrue(any(isinstance(h, logging.NullHandler) for h in fallback.handlers))
