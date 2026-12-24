"""WP6-C6 targeted hardening tests for Duplicate Finder (WP6-C2..C5 integration)."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from unittest import mock

from src.core import safe_fs
from src.core.duplicates import (
    DuplicateDirectoryStatus,
    DuplicateEntryStatus,
    DuplicateFileEntry,
    DuplicateGroup,
    DuplicateScanResult,
    DuplicateScanStatus,
)
from src.core.models import SourceIdentity
from src.core.quarantine import QuarantineValidationError
from src.presentation.app import FileOrganizerV2App, build_startup_context
from src.presentation.viewmodels import format_directory_diagnostics
from src.services import duplicate_service as dup_mod
from src.services.duplicate_service import DuplicateService
from src.services.export_service import export_duplicates_json
from src.services.quarantine_service import QuarantineService


class TestWP6C6HardeningFixes(unittest.TestCase):
    def test_all_four_scan_modes_metadata_consistency(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_c6_modes_") as tmp:
            base = Path(tmp)
            r1 = base / "R1"
            r2 = base / "R2"
            (r1 / "sub").mkdir(parents=True)
            r2.mkdir()
            payload = b"FOUR_MODES_EXACT_BYTES"
            (r1 / "a.bin").write_bytes(payload)
            (r1 / "sub" / "b.bin").write_bytes(payload)
            (r2 / "c.bin").write_bytes(payload)

            svc = DuplicateService()
            s_flat = svc.scan_folder(r1, recursive=False)
            s_rec = svc.scan_folder(r1, recursive=True)
            m_flat = svc.scan_folders([r1, r2], recursive=False)
            m_rec = svc.scan_folders([r1, r2], recursive=True)

            self.assertFalse(s_flat.is_multi_folder)
            self.assertFalse(s_flat.recursive)
            self.assertEqual(s_flat.group_count, 0)

            self.assertFalse(s_rec.is_multi_folder)
            self.assertTrue(s_rec.recursive)
            self.assertEqual(s_rec.group_count, 1)
            self.assertEqual(s_rec.groups[0].file_count, 2)

            self.assertTrue(m_flat.is_multi_folder)
            self.assertFalse(m_flat.recursive)
            self.assertEqual(m_flat.group_count, 1)
            self.assertEqual(m_flat.groups[0].file_count, 2)

            self.assertTrue(m_rec.is_multi_folder)
            self.assertTrue(m_rec.recursive)
            self.assertEqual(m_rec.group_count, 1)
            self.assertEqual(m_rec.groups[0].file_count, 3)

    def test_f2_quarantine_rejects_contradictory_recursive_or_cross_root_entries(self) -> None:
        with (
            tempfile.TemporaryDirectory(prefix="wp6_c6_f2_src_") as src_tmp,
            tempfile.TemporaryDirectory(prefix="wp6_c6_f2_data_") as data_tmp,
        ):
            base = Path(src_tmp)
            r1 = base / "R1"
            r2 = base / "R2"
            (r1 / "sub").mkdir(parents=True)
            r2.mkdir()
            payload = b"CONTRADICTORY_CHECK"
            f1 = r1 / "a.bin"
            f_sub = r1 / "sub" / "b.bin"
            f_other = r2 / "c.bin"
            for f in (f1, f_sub, f_other):
                f.write_bytes(payload)
            digest = hashlib.sha256(payload).hexdigest()

            e1 = DuplicateFileEntry(
                path=str(f1),
                filename="a.bin",
                size_bytes=len(payload),
                sha256=digest,
                identity=SourceIdentity(dev=1, ino=10, size_bytes=len(payload), mtime_ns=1),
                status=DuplicateEntryStatus.VERIFIED,
                source_root=str(r1),
                found_recursively=False,
            )
            e_sub_flag = DuplicateFileEntry(
                path=str(f_sub),
                filename="b.bin",
                size_bytes=len(payload),
                sha256=digest,
                identity=SourceIdentity(dev=1, ino=11, size_bytes=len(payload), mtime_ns=1),
                status=DuplicateEntryStatus.VERIFIED,
                source_root=str(r1),
                found_recursively=True,
            )
            e_wrong_root = DuplicateFileEntry(
                path=str(f_other),
                filename="c.bin",
                size_bytes=len(payload),
                sha256=digest,
                identity=SourceIdentity(dev=1, ino=12, size_bytes=len(payload), mtime_ns=1),
                status=DuplicateEntryStatus.VERIFIED,
                source_root=str(r2),
                found_recursively=False,
            )

            spoofed_rec = DuplicateScanResult(
                status=DuplicateScanStatus.COMPLETED,
                root_folder=str(r1),
                root_folders=(str(r1),),
                recursive=False,
                files_examined=2,
                unique_size_skipped_count=0,
                candidate_files_count=2,
                candidate_bytes=2 * len(payload),
                files_hashed=2,
                files_skipped=0,
                files_inaccessible=0,
                directories_skipped=0,
                hard_link_alias_count=0,
                groups=(
                    DuplicateGroup(
                        group_id="DUP-001",
                        sha256=digest,
                        size_bytes=len(payload),
                        files=(e1, e_sub_flag),
                    ),
                ),
            )
            spoofed_root = DuplicateScanResult(
                status=DuplicateScanStatus.COMPLETED,
                root_folder=str(r1),
                root_folders=(str(r1),),
                recursive=False,
                files_examined=2,
                unique_size_skipped_count=0,
                candidate_files_count=2,
                candidate_bytes=2 * len(payload),
                files_hashed=2,
                files_skipped=0,
                files_inaccessible=0,
                directories_skipped=0,
                hard_link_alias_count=0,
                groups=(
                    DuplicateGroup(
                        group_id="DUP-001",
                        sha256=digest,
                        size_bytes=len(payload),
                        files=(e1, e_wrong_root),
                    ),
                ),
            )

            ctx = build_startup_context(base_dir=data_tmp)
            try:
                q_svc = QuarantineService(history_service=ctx.history_service)
                with self.assertRaises(QuarantineValidationError) as cm1:
                    q_svc.build_plan(spoofed_rec, [str(f_sub)])
                self.assertIn("recursively", str(cm1.exception).lower())

                with self.assertRaises(QuarantineValidationError) as cm2:
                    q_svc.build_plan(spoofed_root, [str(f_other)])
                self.assertIn("different scan root", str(cm2.exception).lower())
            finally:
                for h in list(ctx.logger.handlers):
                    ctx.logger.removeHandler(h)
                    h.close()

    def test_f4_nested_dir_stat_error_attributed_to_directories_failed(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_c6_f4_") as tmp:
            root = Path(tmp) / "Root"
            bad_sub = root / "BadSub"
            bad_sub.mkdir(parents=True)
            (root / "a.bin").write_bytes(b"DATA")
            (root / "b.bin").write_bytes(b"DATA")

            real_scandir = os.scandir

            class BadStatDirEntry:
                def __init__(self, inner) -> None:
                    self._inner = inner

                @property
                def name(self) -> str:
                    return self._inner.name

                @property
                def path(self) -> str:
                    return self._inner.path

                def is_symlink(self) -> bool:
                    return False

                def is_junction(self) -> bool:
                    return False

                def is_dir(self, *, follow_symlinks: bool = False) -> bool:
                    return self._inner.is_dir(follow_symlinks=follow_symlinks)

                def is_file(self, *, follow_symlinks: bool = False) -> bool:
                    return self._inner.is_file(follow_symlinks=follow_symlinks)

                def stat(self, *, follow_symlinks: bool = False):
                    if self._inner.name == "BadSub":
                        raise PermissionError("cannot stat nested dir")
                    return self._inner.stat(follow_symlinks=follow_symlinks)

            class WrappedCtx:
                def __init__(self, ctx) -> None:
                    self._ctx = ctx

                def __enter__(self):
                    return (BadStatDirEntry(e) for e in self._ctx.__enter__())

                def __exit__(self, *args):
                    return self._ctx.__exit__(*args)

            with mock.patch(
                "src.services.duplicate_service.os.scandir",
                side_effect=lambda p: WrappedCtx(real_scandir(p)),
            ):
                res = DuplicateService().scan_folder(root, recursive=True)

            self.assertEqual(res.status, DuplicateScanStatus.PARTIAL)
            self.assertEqual(res.directories_failed, 1)
            self.assertEqual(res.files_inaccessible, 0)
            failed_dirs = [
                d for d in res.directory_outcomes if d.status is DuplicateDirectoryStatus.FAILED
            ]
            self.assertEqual(len(failed_dirs), 1)
            self.assertEqual(failed_dirs[0].relative_path, "BadSub")

    def test_diagnostic_truncation_recorded_and_exported(self) -> None:
        with (
            tempfile.TemporaryDirectory(prefix="wp6_c6_trunc_src_") as src_tmp,
            tempfile.TemporaryDirectory(prefix="wp6_c6_trunc_out_") as out_tmp,
        ):
            root = Path(src_tmp)
            for i in range(6):
                (root / f"d{i}").mkdir()

            with mock.patch.object(dup_mod, "_MAX_DIRECTORY_OUTCOME_SAMPLES", 3):
                res = DuplicateService().scan_folder(root, recursive=True)

            self.assertEqual(res.directories_scanned, 7)
            self.assertEqual(len(res.directory_outcomes), 3)
            self.assertEqual(res.directory_outcomes_truncated, 4)

            diag = format_directory_diagnostics(res)
            self.assertIn("4 additional directory outcome", diag)

            out_json = Path(out_tmp) / "trunc.json"
            export_duplicates_json(res, out_json)
            data = json.loads(out_json.read_text("utf-8"))
            self.assertEqual(data["scan_metadata"]["directory_outcomes_truncated"], 4)
            self.assertEqual(len(data["scan_metadata"]["directory_outcomes"]), 3)


class TestWP6C6GuiHardening(unittest.TestCase):
    def _create_app(self, data_dir: str) -> tuple[tk.Tk, FileOrganizerV2App]:
        try:
            root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(f"Tk display unavailable: {error}")
        root.withdraw()
        ctx = build_startup_context(base_dir=data_dir)
        return (root, FileOrganizerV2App(root, ctx))

    @staticmethod
    def _cleanup(root: tk.Tk, app: FileOrganizerV2App) -> None:
        try:
            root.destroy()
        finally:
            for h in list(app.logger.handlers):
                app.logger.removeHandler(h)
                h.close()

    def test_f1_f3_f5_stale_export_blocked_set_recursive_invalidates_and_reparse_rejected(
        self,
    ) -> None:
        with (
            tempfile.TemporaryDirectory(prefix="wp6_c6_gui_data_") as data_dir,
            tempfile.TemporaryDirectory(prefix="wp6_c6_gui_src_") as src_dir,
        ):
            src = Path(src_dir)
            payload = b"GUI_HARDENING_PAYLOAD"
            (src / "a.bin").write_bytes(payload)
            (src / "b.bin").write_bytes(payload)

            root, app = self._create_app(data_dir)
            try:
                app.show_view("duplicates")
                app.duplicates_folders = [str(src)]
                app.duplicates_view.set_folders([str(src)])
                app.run_duplicates_scan()
                if app._active_worker is not None:
                    app._active_worker.join(timeout=5.0)
                app._poll_queue()

                # F1: Marking result stale disables export buttons and blocks export_duplicates()
                self.assertEqual(str(app.duplicates_view.export_csv_button["state"]), "normal")
                app.duplicates_view.mark_result_stale()
                self.assertTrue(app.duplicates_view.is_result_stale)
                self.assertEqual(str(app.duplicates_view.export_csv_button["state"]), "disabled")
                self.assertEqual(str(app.duplicates_view.export_json_button["state"]), "disabled")
                with mock.patch("src.presentation.app.show_warning") as mock_warn:
                    app.export_duplicates("csv")
                self.assertTrue(mock_warn.called)

                # Re-scan fresh, then F3: programmatic set_recursive(True) invalidates stale result
                app.run_duplicates_scan()
                if app._active_worker is not None:
                    app._active_worker.join(timeout=5.0)
                app._poll_queue()
                self.assertIsNotNone(app.duplicates_view.current_result)
                self.assertFalse(app.duplicates_view.is_result_stale)
                app.duplicates_view.set_recursive(True)
                self.assertIsNone(app.duplicates_view.current_result)

                # F5: Reparse-point root rejected at UI add time
                reparse_dir = src / "ReparseRoot"
                reparse_dir.mkdir()
                with (
                    mock.patch.object(safe_fs, "_is_link_or_junction", return_value=False),
                    mock.patch(
                        "src.presentation.app._planner._is_reparse_or_link_stat", return_value=True
                    ),
                ):
                    ok, err = app._try_add_duplicate_folder(str(reparse_dir))
                self.assertFalse(ok)
                self.assertIn("reparse", (err or "").lower())
            finally:
                self._cleanup(root, app)


if __name__ == "__main__":
    unittest.main()
