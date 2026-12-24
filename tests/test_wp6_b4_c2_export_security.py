"""WP6-B4-C2 deterministic security tests for authorized overwrite & parent pinning."""

from __future__ import annotations

import json
import os
import tempfile
import threading
import tkinter as tk
import unittest
from pathlib import Path
from unittest import mock

from src.core import safe_fs
from src.core.models import OrganizationPlan, PlanEntry, PlanStatus
from src.infrastructure.storage import StorageError
from src.presentation.app import FileOrganizerV2App, build_startup_context
from src.services.export_service import (
    ExportDestinationChangedError,
    ExportOverwriteError,
    atomic_write_export,
    capture_export_target_identity,
)


class _CustomInterrupt(BaseException):
    """Custom non-Exception BaseException for rollback interruption checks."""


class TestWP6B4C2AuthorizedOverwriteSecurity(unittest.TestCase):
    def test_a_authorized_destination_replaced_before_commit_preserves_file_b(self) -> None:
        """Case A: File A authorized; file B replaces A before commit; B MUST NOT be overwritten."""
        with tempfile.TemporaryDirectory(prefix="wp6_b4_c2_case_a_") as tmp:
            out_dir = Path(tmp)
            target = out_dir / "report.csv"
            target.write_text("FILE_A_ORIGINAL", encoding="utf-8")
            authorized_id = capture_export_target_identity(target)

            entered_stage1 = threading.Event()
            replaced_done = threading.Event()
            real_move = safe_fs._no_clobber_move

            def competitor() -> None:
                self.assertTrue(entered_stage1.wait(timeout=5.0))
                replacement = out_dir / "replacement_b.tmp"
                replacement.write_text("FILE_B_UNRELATED_LONG", encoding="utf-8")
                os.replace(replacement, target)
                replaced_done.set()

            def gated_move(src: Path, dst: Path, *, expected_identity=None):
                if Path(src) == target:
                    entered_stage1.set()
                    self.assertTrue(replaced_done.wait(timeout=5.0))
                return real_move(src, dst, expected_identity=expected_identity)

            thread = threading.Thread(target=competitor)
            thread.start()
            with (
                mock.patch.object(safe_fs, "_no_clobber_move", side_effect=gated_move),
                self.assertRaises(ExportDestinationChangedError),
            ):
                atomic_write_export(
                    target,
                    "NEW_EXPORT_CONTENT",
                    encoding="utf-8",
                    allow_overwrite=True,
                    expected_destination_identity=authorized_id,
                )
            thread.join(timeout=5.0)
            self.assertFalse(thread.is_alive())
            # File B must remain completely untouched; no temp or backup artifacts left.
            self.assertEqual(target.read_text("utf-8"), "FILE_B_UNRELATED_LONG")
            self.assertEqual(list(out_dir.glob(".*.tmp")), [])
            self.assertEqual(list(out_dir.glob(".*.bak")), [])

    def test_a_authorized_destination_modified_in_place_is_rejected(self) -> None:
        """Case A (variant): same-inode size/mtime change after authorization fails closed."""
        with tempfile.TemporaryDirectory(prefix="wp6_b4_c2_case_a2_") as tmp:
            out_dir = Path(tmp)
            target = out_dir / "report.json"
            target.write_text('{"v":1}', encoding="utf-8")
            authorized_id = capture_export_target_identity(target)

            target.write_text('{"v":999,"modified":true}', encoding="utf-8")
            with self.assertRaises(ExportDestinationChangedError):
                atomic_write_export(
                    target,
                    '{"v":2}',
                    encoding="utf-8",
                    allow_overwrite=True,
                    expected_destination_identity=authorized_id,
                )
            self.assertEqual(target.read_text("utf-8"), '{"v":999,"modified":true}')
            self.assertEqual(list(out_dir.glob(".*.tmp")), [])
            self.assertEqual(list(out_dir.glob(".*.bak")), [])

    def test_b_authorized_destination_unchanged_succeeds_cleanly(self) -> None:
        """Case B: Authorized file unchanged -> overwrite succeeds with zero leftover artifacts."""
        with tempfile.TemporaryDirectory(prefix="wp6_b4_c2_case_b_") as tmp:
            out_dir = Path(tmp)
            target = out_dir / "report.json"
            target.write_text("OLD_CONTENT", encoding="utf-8")
            authorized_id = capture_export_target_identity(target)

            result = atomic_write_export(
                target,
                "NEW_CONTENT",
                encoding="utf-8",
                allow_overwrite=True,
                expected_destination_identity=authorized_id,
            )
            self.assertEqual(result, target)
            self.assertEqual(target.read_text("utf-8"), "NEW_CONTENT")
            self.assertEqual(list(out_dir.glob(".*.tmp")), [])
            self.assertEqual(list(out_dir.glob(".*.bak")), [])

    def test_c_destination_disappears_after_authorization_fails_closed(self) -> None:
        """Case C: Disappeared destination fails closed without creating a surprise file."""
        with tempfile.TemporaryDirectory(prefix="wp6_b4_c2_case_c_") as tmp:
            out_dir = Path(tmp)
            target = out_dir / "gone.csv"
            target.write_text("ORIGIN", encoding="utf-8")
            authorized_id = capture_export_target_identity(target)

            # Subcase C1: Deleted before atomic_write_export begins.
            target.unlink()
            with self.assertRaises(ExportDestinationChangedError):
                atomic_write_export(
                    target,
                    "NEW",
                    encoding="utf-8",
                    allow_overwrite=True,
                    expected_destination_identity=authorized_id,
                )
            self.assertFalse(target.exists())
            self.assertEqual(list(out_dir.glob(".*.tmp")), [])
            self.assertEqual(list(out_dir.glob(".*.bak")), [])

            # Subcase C2: Deleted during race right before Stage 1.
            target.write_text("ORIGIN2", encoding="utf-8")
            authorized_id_2 = capture_export_target_identity(target)
            entered_stage1 = threading.Event()
            deleted_done = threading.Event()
            real_move = safe_fs._no_clobber_move

            def deleter() -> None:
                self.assertTrue(entered_stage1.wait(timeout=5.0))
                target.unlink()
                deleted_done.set()

            def gated_move(src: Path, dst: Path, *, expected_identity=None):
                if Path(src) == target:
                    entered_stage1.set()
                    self.assertTrue(deleted_done.wait(timeout=5.0))
                return real_move(src, dst, expected_identity=expected_identity)

            thread = threading.Thread(target=deleter)
            thread.start()
            with (
                mock.patch.object(safe_fs, "_no_clobber_move", side_effect=gated_move),
                self.assertRaises(ExportDestinationChangedError),
            ):
                atomic_write_export(
                    target,
                    "NEW2",
                    encoding="utf-8",
                    allow_overwrite=True,
                    expected_destination_identity=authorized_id_2,
                )
            thread.join(timeout=5.0)
            self.assertFalse(thread.is_alive())
            self.assertFalse(target.exists())
            self.assertEqual(list(out_dir.glob(".*.tmp")), [])
            self.assertEqual(list(out_dir.glob(".*.bak")), [])

    @unittest.skipUnless(os.name == "nt", "Windows directory handle pinning blocks rename")
    def test_d_windows_parent_directory_pin_blocks_concurrent_rename(self) -> None:
        """Case D (Windows): _pin_directory omits FILE_SHARE_DELETE so rename is blocked."""
        with tempfile.TemporaryDirectory(prefix="wp6_b4_c2_case_d_win_") as tmp:
            container = Path(tmp)
            parent = container / "export_dir"
            renamed = container / "export_dir_renamed"
            parent.mkdir()
            target = parent / "data.csv"

            rename_errors: list[BaseException] = []
            entered_pin = threading.Event()
            rename_attempted = threading.Event()
            real_move = safe_fs._no_clobber_move

            def try_rename() -> None:
                self.assertTrue(entered_pin.wait(timeout=5.0))
                try:
                    os.rename(parent, renamed)
                except OSError as error:
                    rename_errors.append(error)
                finally:
                    rename_attempted.set()

            def gated_move(src: Path, dst: Path, *, expected_identity=None):
                entered_pin.set()
                self.assertTrue(rename_attempted.wait(timeout=5.0))
                return real_move(src, dst, expected_identity=expected_identity)

            thread = threading.Thread(target=try_rename)
            thread.start()
            with mock.patch.object(safe_fs, "_no_clobber_move", side_effect=gated_move):
                atomic_write_export(target, "PINNED_EXPORT", encoding="utf-8")
            thread.join(timeout=5.0)
            self.assertFalse(thread.is_alive())
            self.assertEqual(len(rename_errors), 1)
            self.assertTrue(parent.exists())
            self.assertFalse(renamed.exists())
            self.assertEqual(target.read_text("utf-8"), "PINNED_EXPORT")

    def test_d_parent_identity_mismatch_fails_closed(self) -> None:
        """Case D (deterministic cross-platform): changed parent identity aborts before commit."""
        with tempfile.TemporaryDirectory(prefix="wp6_b4_c2_case_d_alt_") as tmp:
            out_dir = Path(tmp)
            target = out_dir / "report.csv"
            target.write_text("KEEP_ORIG", encoding="utf-8")
            authorized_id = capture_export_target_identity(target)
            real_capture = safe_fs._capture_directory_identity
            calls = 0

            def swapped_parent(directory: Path):
                nonlocal calls
                calls += 1
                real_id = real_capture(directory)
                if calls >= 2 and real_id is not None:
                    return (real_id[0], real_id[1] + 999999)
                return real_id

            with (
                mock.patch.object(
                    safe_fs, "_capture_directory_identity", side_effect=swapped_parent
                ),
                self.assertRaises(StorageError),
            ):
                atomic_write_export(
                    target,
                    "SHOULD_NOT_COMMIT",
                    encoding="utf-8",
                    allow_overwrite=True,
                    expected_destination_identity=authorized_id,
                )
            self.assertEqual(target.read_text("utf-8"), "KEEP_ORIG")
            self.assertEqual(list(out_dir.glob(".*.tmp")), [])
            self.assertEqual(list(out_dir.glob(".*.bak")), [])

    def test_e_multistep_failures_restore_or_preserve_backup(self) -> None:
        """Case E: Injected failure at each stage never silently loses original data."""
        with tempfile.TemporaryDirectory(prefix="wp6_b4_c2_case_e_") as tmp:
            out_dir = Path(tmp)
            target = out_dir / "data.json"
            target.write_text("ORIGINAL_DATA", encoding="utf-8")
            authorized_id = capture_export_target_identity(target)
            real_move = safe_fs._no_clobber_move

            # E1: Stage 1 (target -> backup) fails -> original untouched, tmp removed.
            with (
                mock.patch.object(
                    safe_fs, "_no_clobber_move", side_effect=PermissionError("locked")
                ),
                self.assertRaises(StorageError),
            ):
                atomic_write_export(
                    target,
                    "NEW_E1",
                    encoding="utf-8",
                    allow_overwrite=True,
                    expected_destination_identity=authorized_id,
                )
            self.assertEqual(target.read_text("utf-8"), "ORIGINAL_DATA")
            self.assertEqual(list(out_dir.glob(".*.tmp")), [])
            self.assertEqual(list(out_dir.glob(".*.bak")), [])

            # E2: Stage 2 (tmp -> target) fails, Stage 2b restore succeeds.
            stage = 0

            def fail_stage2(src: Path, dst: Path, *, expected_identity=None):
                nonlocal stage
                stage += 1
                if stage == 2:
                    raise OSError("commit io error")
                return real_move(src, dst, expected_identity=expected_identity)

            with (
                mock.patch.object(safe_fs, "_no_clobber_move", side_effect=fail_stage2),
                self.assertRaises(ExportOverwriteError) as ctx_e2,
            ):
                atomic_write_export(
                    target,
                    "NEW_E2",
                    encoding="utf-8",
                    allow_overwrite=True,
                    expected_destination_identity=authorized_id,
                )
            self.assertTrue(ctx_e2.exception.original_restored)
            self.assertIsNone(ctx_e2.exception.backup_path)
            self.assertEqual(target.read_text("utf-8"), "ORIGINAL_DATA")
            self.assertEqual(list(out_dir.glob(".*.tmp")), [])
            self.assertEqual(list(out_dir.glob(".*.bak")), [])

            # E3: Competing file C appears between Stage 1 and Stage 2 -> C untouched, A kept in backup.
            stage = 0
            authorized_id = capture_export_target_identity(target)

            def sneak_file_c(src: Path, dst: Path, *, expected_identity=None):
                nonlocal stage
                stage += 1
                if stage == 2:
                    target.write_text("COMPETING_FILE_C", encoding="utf-8")
                return real_move(src, dst, expected_identity=expected_identity)

            with (
                mock.patch.object(safe_fs, "_no_clobber_move", side_effect=sneak_file_c),
                self.assertRaises(ExportOverwriteError) as ctx_e3,
            ):
                atomic_write_export(
                    target,
                    "NEW_E3",
                    encoding="utf-8",
                    allow_overwrite=True,
                    expected_destination_identity=authorized_id,
                )
            self.assertFalse(ctx_e3.exception.original_restored)
            backup_e3 = ctx_e3.exception.backup_path
            self.assertIsNotNone(backup_e3)
            assert backup_e3 is not None
            self.assertTrue(backup_e3.exists())
            self.assertEqual(backup_e3.read_text("utf-8"), "ORIGINAL_DATA")
            self.assertEqual(target.read_text("utf-8"), "COMPETING_FILE_C")
            self.assertEqual(list(out_dir.glob(".*.tmp")), [])
            backup_e3.unlink()

            # E4: Stage 2 and Stage 2b both fail -> backup preserved and path reported.
            target.write_text("ORIGINAL_DATA_E4", encoding="utf-8")
            authorized_id_e4 = capture_export_target_identity(target)
            stage = 0

            def fail_stage2_and_restore(src: Path, dst: Path, *, expected_identity=None):
                nonlocal stage
                stage += 1
                if stage in (2, 3):
                    raise OSError(f"stage {stage} boom")
                return real_move(src, dst, expected_identity=expected_identity)

            with (
                mock.patch.object(safe_fs, "_no_clobber_move", side_effect=fail_stage2_and_restore),
                self.assertRaises(ExportOverwriteError) as ctx_e4,
            ):
                atomic_write_export(
                    target,
                    "NEW_E4",
                    encoding="utf-8",
                    allow_overwrite=True,
                    expected_destination_identity=authorized_id_e4,
                )
            self.assertFalse(ctx_e4.exception.original_restored)
            backup_e4 = ctx_e4.exception.backup_path
            self.assertIsNotNone(backup_e4)
            assert backup_e4 is not None
            self.assertEqual(backup_e4.read_text("utf-8"), "ORIGINAL_DATA_E4")
            self.assertEqual(list(out_dir.glob(".*.tmp")), [])
            backup_e4.unlink()

            # E5: Custom BaseException during Stage 2 restores original and propagates.
            target.write_text("ORIGINAL_DATA_E5", encoding="utf-8")
            authorized_id_e5 = capture_export_target_identity(target)
            stage = 0

            def interrupt_stage2(src: Path, dst: Path, *, expected_identity=None):
                nonlocal stage
                stage += 1
                if stage == 2:
                    raise _CustomInterrupt("stop")
                return real_move(src, dst, expected_identity=expected_identity)

            with (
                mock.patch.object(safe_fs, "_no_clobber_move", side_effect=interrupt_stage2),
                self.assertRaises(_CustomInterrupt),
            ):
                atomic_write_export(
                    target,
                    "NEW_E5",
                    encoding="utf-8",
                    allow_overwrite=True,
                    expected_destination_identity=authorized_id_e5,
                )
            self.assertEqual(target.read_text("utf-8"), "ORIGINAL_DATA_E5")
            self.assertEqual(list(out_dir.glob(".*.tmp")), [])
            self.assertEqual(list(out_dir.glob(".*.bak")), [])

            # Case E6: Stage 3 backup cleanup failure logs warning and keeps committed export.
            authorized_id_e6 = capture_export_target_identity(target)
            with (
                mock.patch.object(safe_fs, "_unlink_if_same_file", return_value=False),
                self.assertLogs("src.services.export_service", level="WARNING") as logs,
            ):
                atomic_write_export(
                    target,
                    "COMMITTED_E6",
                    encoding="utf-8",
                    allow_overwrite=True,
                    expected_destination_identity=authorized_id_e6,
                )
            self.assertEqual(target.read_text("utf-8"), "COMMITTED_E6")
            self.assertTrue(any("backup file was retained" in msg for msg in logs.output))
            for leftover in out_dir.glob(".*.bak"):
                leftover.unlink()

            # Case E7: Stage 3 backup replaced before unlink -> replacement preserved, warning logged.
            target.write_text("ORIGINAL_DATA_E7", encoding="utf-8")
            authorized_id_e7 = capture_export_target_identity(target)
            captured_backup: list[Path] = []
            stage = 0

            def swap_backup_after_commit(src: Path, dst: Path, *, expected_identity=None):
                nonlocal stage
                stage += 1
                res = real_move(src, dst, expected_identity=expected_identity)
                if stage == 1:
                    captured_backup.append(Path(dst))
                elif stage == 2 and captured_backup:
                    backup_file = captured_backup[0]
                    replacement = out_dir / "unrelated_bak.tmp"
                    replacement.write_text("UNRELATED_BACKUP_ENTRY", encoding="utf-8")
                    os.replace(replacement, backup_file)
                return res

            with (
                mock.patch.object(
                    safe_fs, "_no_clobber_move", side_effect=swap_backup_after_commit
                ),
                self.assertLogs("src.services.export_service", level="WARNING") as logs_e7,
            ):
                atomic_write_export(
                    target,
                    "COMMITTED_E7",
                    encoding="utf-8",
                    allow_overwrite=True,
                    expected_destination_identity=authorized_id_e7,
                )
            self.assertEqual(target.read_text("utf-8"), "COMMITTED_E7")
            self.assertEqual(len(captured_backup), 1)
            self.assertTrue(captured_backup[0].exists())
            self.assertEqual(captured_backup[0].read_text("utf-8"), "UNRELATED_BACKUP_ENTRY")
            self.assertTrue(any("backup file was retained" in msg for msg in logs_e7.output))
            captured_backup[0].unlink()

    def test_f_and_g_absent_race_and_unauthorized_or_missing_identity(self) -> None:
        """Cases F & G: absent no-clobber race, unauthorized overwrite, invalid identity."""
        with tempfile.TemporaryDirectory(prefix="wp6_b4_c2_case_fg_") as tmp:
            out_dir = Path(tmp)

            # Case F: initially absent destination with competing creation.
            absent = out_dir / "absent.csv"
            entered = threading.Event()
            done = threading.Event()
            real_move = safe_fs._no_clobber_move

            def racer() -> None:
                self.assertTrue(entered.wait(timeout=5.0))
                absent.write_text("RACE_WINNER", encoding="utf-8")
                done.set()

            def gated(src: Path, dst: Path, *, expected_identity=None):
                entered.set()
                self.assertTrue(done.wait(timeout=5.0))
                return real_move(src, dst, expected_identity=expected_identity)

            thread = threading.Thread(target=racer)
            thread.start()
            with (
                mock.patch.object(safe_fs, "_no_clobber_move", side_effect=gated),
                self.assertRaises(FileExistsError),
            ):
                atomic_write_export(absent, "EXPORT_LOSER", encoding="utf-8", allow_overwrite=False)
            thread.join(timeout=5.0)
            self.assertFalse(thread.is_alive())
            self.assertEqual(absent.read_text("utf-8"), "RACE_WINNER")
            self.assertEqual(list(out_dir.glob(".*.tmp")), [])

            # Case G1: unauthorized overwrite rejected before temp file creation.
            with mock.patch("src.services.export_service.tempfile.mkstemp") as spy_tmp:
                with self.assertRaises(FileExistsError):
                    atomic_write_export(
                        absent, "UNAUTHORIZED", encoding="utf-8", allow_overwrite=False
                    )
                spy_tmp.assert_not_called()
            self.assertEqual(absent.read_text("utf-8"), "RACE_WINNER")

            # Case G2: allow_overwrite=True without valid identity fails closed before temp creation.
            bad_identities: tuple[object, ...] = (
                None,
                (1, 0, 10, 100),
                (1, 2, 3),
                (True, 2, 3, 4),
            )
            for bad_id in bad_identities:
                with mock.patch("src.services.export_service.tempfile.mkstemp") as spy_tmp:
                    with self.assertRaises(ExportOverwriteError):
                        atomic_write_export(
                            absent,
                            "NO_ID",
                            encoding="utf-8",
                            allow_overwrite=True,
                            expected_destination_identity=bad_id,  # type: ignore[arg-type]
                        )
                    spy_tmp.assert_not_called()
            self.assertEqual(absent.read_text("utf-8"), "RACE_WINNER")

    def test_h_app_gui_overwrite_authorization_identity_and_data_isolation(self) -> None:
        """Case H + GUI wiring: authorized overwrite passes identity; app data stays untouched."""
        with (
            tempfile.TemporaryDirectory(prefix="wp6_b4_c2_gui_data_") as data_dir,
            tempfile.TemporaryDirectory(prefix="wp6_b4_c2_gui_out_") as out_dir,
        ):
            try:
                root = tk.Tk()
            except tk.TclError as error:
                self.skipTest(f"Tk display unavailable: {error}")
            root.withdraw()
            ctx = build_startup_context(base_dir=data_dir)
            app = FileOrganizerV2App(root, ctx)
            try:
                data_path = Path(data_dir)
                snapshot_before = {
                    str(p.relative_to(data_path)): p.read_bytes()
                    for p in data_path.rglob("*")
                    if p.is_file()
                }
                plan_root = Path(out_dir) / "sample"
                plan = OrganizationPlan(
                    root=plan_root,
                    scanned_files=(),
                    entries=(
                        PlanEntry(
                            source=plan_root / "note.txt",
                            destination=plan_root / "Documents" / "note.txt",
                            category="Documents",
                            status=PlanStatus.READY,
                            size_bytes=12,
                        ),
                    ),
                )
                app.current_plan = plan
                app.organize_view.show_plan(plan, dry_run=True)

                target = Path(out_dir) / "existing.json"
                target.write_text("ORIGINAL_A", encoding="utf-8")

                # 1. User authorizes A, but B replaces A while confirmation dialog is open.
                def swap_during_confirm(_parent, *, filename: str) -> bool:
                    replacement = Path(out_dir) / "b.tmp"
                    replacement.write_text("COMPETING_B", encoding="utf-8")
                    os.replace(replacement, target)
                    return True

                with (
                    mock.patch(
                        "src.presentation.app.filedialog.asksaveasfilename",
                        return_value=str(target),
                    ),
                    mock.patch(
                        "src.presentation.app.confirm_overwrite_export",
                        side_effect=swap_during_confirm,
                    ),
                    mock.patch("src.presentation.app.show_error") as spy_error,
                ):
                    app.export_preview("json")
                spy_error.assert_called_once()
                self.assertEqual(target.read_text("utf-8"), "COMPETING_B")

                # 2. User authorizes B and B stays unchanged -> overwrite succeeds.
                with (
                    mock.patch(
                        "src.presentation.app.filedialog.asksaveasfilename",
                        return_value=str(target),
                    ),
                    mock.patch("src.presentation.app.confirm_overwrite_export", return_value=True),
                    mock.patch("src.presentation.app.show_info") as spy_info,
                ):
                    app.export_preview("json")
                spy_info.assert_called_once()
                parsed = json.loads(target.read_text("utf-8"))
                self.assertEqual(parsed["record_count"], 1)
                self.assertEqual(parsed["records"][0]["filename"], "note.txt")

                # 3. Verify no rules/profiles/settings/history/journals/logs changed in app data.
                snapshot_after = {
                    str(p.relative_to(data_path)): p.read_bytes()
                    for p in data_path.rglob("*")
                    if p.is_file()
                }
                self.assertEqual(snapshot_before, snapshot_after)
            finally:
                try:
                    root.destroy()
                finally:
                    for handler in list(app.logger.handlers):
                        app.logger.removeHandler(handler)
                        handler.close()


if __name__ == "__main__":
    unittest.main()
