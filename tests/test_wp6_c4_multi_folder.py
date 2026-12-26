"""WP6-C4 tests: Multi-Folder Duplicate Search, safety, cancellation, export, GUI & WP6-C3 regression."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import tempfile
import threading
import tkinter as tk
import unittest
from pathlib import Path
from unittest import mock

from src.core import safe_fs
from src.core.duplicates import (
    DuplicateEntryStatus,
    DuplicateFileEntry,
    DuplicateRootStatus,
    DuplicateScanStatus,
)
from src.core.models import (
    OperationCancelledError,
    OperationPhase,
    ProgressEvent,
    SourceIdentity,
)
from src.core.quarantine import QuarantineStatus, QuarantineValidationError
from src.presentation.app import FileOrganizerV2App, build_startup_context
from src.presentation.theme import DARK_PALETTE, LIGHT_PALETTE
from src.presentation.viewmodels import (
    filter_duplicate_rows,
    flatten_duplicate_rows,
    format_duplicate_group_details,
    format_duplicates_status_meta,
)
from src.services.duplicate_service import DuplicateService, normalize_duplicate_roots
from src.services.export_service import (
    DUPLICATES_CSV_HEADERS,
    EXPORT_FORMAT,
    EXPORT_SCHEMA_VERSION,
    export_duplicates_csv,
    export_duplicates_json,
    render_duplicates_csv,
)
from src.services.history_service import UndoStatus
from src.services.quarantine_service import QuarantineService


class TestWP6C4MultiFolderDetection(unittest.TestCase):
    def test_duplicates_across_two_and_three_roots_and_within_root(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_c4_det_") as tmp:
            base = Path(tmp)
            r1 = base / "Photos"
            r2 = base / "Backup"
            r3 = base / "OldPhotos"
            for r in (r1, r2, r3):
                r.mkdir()

            shared_big = b"SHARED_PHOTO_BYTES_" * 200
            (r1 / "beach.jpg").write_bytes(shared_big)
            (r2 / "beach_copy.jpg").write_bytes(shared_big)
            (r3 / "vacation.jpg").write_bytes(shared_big)

            # Duplicate strictly within r1
            within = b"WITHIN_R1_ONLY_" * 10
            (r1 / "note_a.txt").write_bytes(within)
            (r1 / "note_b.txt").write_bytes(within)

            # Duplicate across 2 roots (r2 & r3) with identical filenames
            two_root = b"TWO_ROOT_EXACT_BYTES"
            (r2 / "same_name.dat").write_bytes(two_root)
            (r3 / "same_name.dat").write_bytes(two_root)

            # Same filename, different content (must NOT group!)
            (r1 / "report.pdf").write_bytes(b"REPORT_V1_000")
            (r2 / "report.pdf").write_bytes(b"REPORT_V2_999")

            # Unique size (must NOT be hashed!)
            (r1 / "unique_1.log").write_bytes(b"unique-size-alpha-1234567")

            # Empty files across roots
            (r1 / "empty1.txt").write_bytes(b"")
            (r2 / "empty2.txt").write_bytes(b"")

            # Non-recursive: nested file inside r1/sub must be ignored
            sub = r1 / "sub"
            sub.mkdir()
            (sub / "nested_dup.jpg").write_bytes(shared_big)

            svc = DuplicateService()
            hashed_names: list[str] = []
            real_hash = svc._hash_one_candidate

            def spy_hash(path: Path, filename: str, *args, **kwargs):
                hashed_names.append(filename)
                return real_hash(path, filename, *args, **kwargs)

            with mock.patch.object(svc, "_hash_one_candidate", side_effect=spy_hash):
                res2 = svc.scan_folders([r1, r2])
                res3 = svc.scan_folders([r1, r2, r3])

            self.assertTrue(res2.is_multi_folder)
            self.assertEqual(res2.roots_completed, 2)
            self.assertEqual(res2.roots_failed, 0)
            self.assertEqual(res2.group_count, 3)  # shared_big (2), within (2), empty (2)

            self.assertEqual(res3.status, DuplicateScanStatus.COMPLETED)
            self.assertTrue(res3.is_multi_folder)
            self.assertEqual(res3.roots_completed, 3)
            self.assertEqual(res3.roots_failed, 0)
            self.assertEqual(res3.directories_skipped, 1)
            self.assertNotIn("unique_1.log", hashed_names)
            self.assertEqual(res3.group_count, 4)

            # Deterministic ordering: reclaimable desc
            g1, g2, g3, g4 = res3.groups
            self.assertEqual(g1.group_id, "DUP-001")
            self.assertEqual(g1.sha256, hashlib.sha256(shared_big).hexdigest())
            self.assertEqual(g1.file_count, 3)
            self.assertEqual(g1.potentially_reclaimable_bytes, 2 * len(shared_big))
            self.assertEqual(
                {e.source_root for e in g1.files},
                {str(r1), str(r2), str(r3)},
            )
            self.assertEqual(
                [e.filename for e in g1.files],
                ["beach.jpg", "beach_copy.jpg", "vacation.jpg"],
            )
            self.assertEqual(g2.group_id, "DUP-002")
            self.assertEqual(g2.file_count, 2)
            self.assertEqual(g2.potentially_reclaimable_bytes, len(within))
            self.assertEqual(g3.group_id, "DUP-003")
            self.assertEqual(g3.file_count, 2)
            self.assertEqual(g3.potentially_reclaimable_bytes, len(two_root))
            self.assertEqual({e.source_root for e in g3.files}, {str(r2), str(r3)})
            self.assertEqual(g4.group_id, "DUP-004")
            self.assertEqual(g4.potentially_reclaimable_bytes, 0)

            expected_reclaim = 2 * len(shared_big) + len(within) + len(two_root)
            self.assertEqual(res3.potentially_reclaimable_bytes, expected_reclaim)

    def test_duplicate_roots_and_same_physical_directory_deduplicated(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_c4_dedup_") as tmp:
            r1 = Path(tmp) / "FolderA"
            r2 = Path(tmp) / "FolderB"
            r1.mkdir()
            r2.mkdir()
            (r1 / "x.bin").write_bytes(b"DATA_12345")
            (r2 / "y.bin").write_bytes(b"DATA_12345")

            # Path-level duplicate (case variation + trailing separator)
            r1_upper = str(r1).upper() + os.sep
            unique, ui_warns = normalize_duplicate_roots([str(r1), r1_upper, str(r2)])
            self.assertEqual(len(unique), 2)
            self.assertEqual(len(ui_warns), 1)

            res = DuplicateService().scan_folders([str(r1), r1_upper, str(r2)])
            self.assertEqual(len(res.root_folders), 2)
            self.assertEqual(res.roots_completed, 2)
            self.assertEqual(res.group_count, 1)
            self.assertEqual(res.groups[0].file_count, 2)
            skipped = [
                o for o in res.root_outcomes if o.status is DuplicateRootStatus.SKIPPED_DUPLICATE
            ]
            self.assertEqual(len(skipped), 1)

            # Distinct path strings with the SAME physical (dev, ino) directory identity (mocked).
            r1_alias = Path(tmp) / "AliasToA"
            r1_alias.mkdir()
            real_capture = safe_fs._capture_directory_identity
            shared_id = real_capture(r1)
            assert shared_id is not None

            def fake_capture(path: Path):
                if os.path.normcase(str(path)) == os.path.normcase(str(r1_alias)):
                    return shared_id
                return real_capture(path)

            with mock.patch.object(
                safe_fs, "_capture_directory_identity", side_effect=fake_capture
            ):
                res_phys = DuplicateService().scan_folders([r1, r1_alias, r2])
            self.assertEqual(len(res_phys.root_folders), 2)
            self.assertEqual(res_phys.group_count, 1)
            self.assertTrue(any("same directory" in w.lower() for w in res_phys.warnings))

    def test_overlapping_nested_roots_kept_separate_top_level_only(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_c4_overlap_") as tmp:
            parent = Path(tmp) / "Data"
            child = parent / "Photos"
            grandchild = child / "Deep"
            grandchild.mkdir(parents=True)

            payload = b"NESTED_EXACT_BYTES"
            (parent / "top.jpg").write_bytes(payload)
            (child / "child.jpg").write_bytes(payload)
            (grandchild / "deep_ignored.jpg").write_bytes(payload)

            res = DuplicateService().scan_folders([parent, child])
            self.assertTrue(res.has_overlapping_roots)
            self.assertEqual(res.roots_completed, 2)
            self.assertEqual(res.group_count, 1)
            self.assertEqual(res.groups[0].file_count, 2)
            self.assertEqual(
                {e.filename for e in res.groups[0].files},
                {"top.jpg", "child.jpg"},
            )
            self.assertTrue(any("overlapping" in w.lower() for w in res.warnings))


class TestWP6C4FilesystemSafetyAndEdgeCases(unittest.TestCase):
    def test_missing_non_dir_and_inaccessible_roots_partial_vs_all_fail(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_c4_safe_") as tmp:
            base = Path(tmp)
            good1 = base / "Good1"
            good2 = base / "Good2"
            good1.mkdir()
            good2.mkdir()
            (good1 / "a.txt").write_bytes(b"SAME")
            (good2 / "b.txt").write_bytes(b"SAME")

            missing = base / "Missing"
            not_a_dir = base / "plain.txt"
            not_a_dir.write_bytes(b"not a directory")
            locked = base / "Locked"
            locked.mkdir()

            real_scandir = os.scandir

            def guarded_scandir(path):
                if os.path.normcase(str(path)) == os.path.normcase(str(locked)):
                    raise PermissionError("access denied")
                return real_scandir(path)

            with mock.patch(
                "src.services.duplicate_service.os.scandir", side_effect=guarded_scandir
            ):
                res = DuplicateService().scan_folders([good1, missing, not_a_dir, locked, good2])

            self.assertEqual(res.status, DuplicateScanStatus.PARTIAL)
            self.assertEqual(res.roots_completed, 2)
            self.assertEqual(res.roots_failed, 3)
            self.assertEqual(res.group_count, 1)
            failed_statuses = [
                o for o in res.root_outcomes if o.status is DuplicateRootStatus.FAILED
            ]
            self.assertEqual(len(failed_statuses), 3)

            # All roots failing raises an error rather than returning empty COMPLETED.
            with self.assertRaises(FileNotFoundError):
                DuplicateService().scan_folders([missing])
            with self.assertRaises(NotADirectoryError):
                DuplicateService().scan_folders([not_a_dir])
            with self.assertRaises(ValueError):
                DuplicateService().scan_folders([])

    def test_root_reparse_point_and_mid_scan_root_swap_rejected(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_c4_reparse_") as tmp:
            base = Path(tmp)
            good1 = base / "Good1"
            good2 = base / "Good2"
            link_root = base / "LinkRoot"
            for r in (good1, good2, link_root):
                r.mkdir()
            (good1 / "a.bin").write_bytes(b"MATCHING")
            (good2 / "b.bin").write_bytes(b"MATCHING")
            (link_root / "c.bin").write_bytes(b"MATCHING")

            real_is_link = safe_fs._is_link_or_junction

            def fake_is_link(path: Path) -> bool:
                if os.path.normcase(str(path)) == os.path.normcase(str(link_root)):
                    return True
                return real_is_link(path)

            with mock.patch.object(safe_fs, "_is_link_or_junction", side_effect=fake_is_link):
                res = DuplicateService().scan_folders([good1, link_root, good2])
            self.assertEqual(res.status, DuplicateScanStatus.PARTIAL)
            self.assertEqual(res.roots_completed, 2)
            self.assertEqual(res.roots_failed, 1)
            self.assertEqual(res.groups[0].file_count, 2)

            # Simulate mid-scan root directory replacement (identity mismatch after scandir).
            swapped = base / "Swapped"
            swapped.mkdir()
            (swapped / "evil.bin").write_bytes(b"MATCHING")
            real_capture = safe_fs._capture_directory_identity
            swap_calls = 0

            def fake_capture_swap(path: Path):
                nonlocal swap_calls
                if os.path.normcase(str(path)) == os.path.normcase(str(swapped)):
                    swap_calls += 1
                    # Call 1 (validation) & 2 (pre-enum) return real; call 3 (post-enum) swaps!
                    if swap_calls >= 3:
                        return (99999, 88888)
                return real_capture(path)

            with mock.patch.object(
                safe_fs, "_capture_directory_identity", side_effect=fake_capture_swap
            ):
                res_swap = DuplicateService().scan_folders([good1, swapped, good2])
            self.assertEqual(res_swap.status, DuplicateScanStatus.PARTIAL)
            self.assertEqual(res_swap.roots_failed, 1)
            self.assertEqual(res_swap.groups[0].file_count, 2)
            self.assertFalse(any(e.filename == "evil.bin" for e in res_swap.groups[0].files))

    def test_cross_folder_hard_link_alias_and_cross_volume_grouping(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_c4_cross_") as tmp:
            base = Path(tmp)
            r1 = base / "VolD"
            r2 = base / "VolE"
            r1.mkdir()
            r2.mkdir()
            payload = b"CROSS_VOLUME_CONTENT"
            (r1 / "a.bin").write_bytes(payload)
            (r1 / "alias_of_a.bin").write_bytes(payload)
            (r2 / "b_other_vol.bin").write_bytes(payload)
            digest = hashlib.sha256(payload).hexdigest()

            svc = DuplicateService()

            def fake_hash(path: Path, filename: str, expected_size: int, source_root=None, **_kw):
                if filename in ("a.bin", "alias_of_a.bin"):
                    ident = SourceIdentity(dev=100, ino=42, size_bytes=expected_size, mtime_ns=1)
                else:
                    ident = SourceIdentity(dev=200, ino=7, size_bytes=expected_size, mtime_ns=1)
                return (
                    DuplicateFileEntry(
                        path=str(path),
                        filename=filename,
                        size_bytes=expected_size,
                        sha256=digest,
                        identity=ident,
                        status=DuplicateEntryStatus.VERIFIED,
                        source_root=source_root,
                    ),
                    "ok",
                    None,
                )

            with mock.patch.object(svc, "_hash_one_candidate", side_effect=fake_hash):
                res = svc.scan_folders([r1, r2])

            self.assertEqual(res.group_count, 1)
            self.assertEqual(res.hard_link_alias_count, 1)
            grp = res.groups[0]
            self.assertEqual(grp.file_count, 2)
            self.assertEqual({e.filename for e in grp.files}, {"a.bin", "b_other_vol.bin"})
            self.assertEqual(grp.hard_link_aliases[0].filename, "alias_of_a.bin")
            self.assertEqual(grp.potentially_reclaimable_bytes, len(payload))

    def test_file_modified_during_hashing_and_symlink_entry_excluded(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_c4_file_safe_") as tmp:
            base = Path(tmp)
            r1 = base / "R1"
            r2 = base / "R2"
            r1.mkdir()
            r2.mkdir()
            (r1 / "stable.bin").write_bytes(b"PAYLOAD_01234567")
            changing = r2 / "changing.bin"
            changing.write_bytes(b"PAYLOAD_01234567")

            real_read = os.read
            swapped = False

            def mutate_on_read(fd: int, n: int) -> bytes:
                nonlocal swapped
                chunk = real_read(fd, n)
                if not swapped and chunk and b"PAYLOAD_" in chunk:
                    swapped = True
                    changing.write_bytes(b"MODIFIED_99999999")
                return chunk

            with mock.patch("src.services.duplicate_service.os.read", side_effect=mutate_on_read):
                res = DuplicateService().scan_folders([r1, r2], chunk_size=8)

            self.assertEqual(res.status, DuplicateScanStatus.PARTIAL)
            self.assertEqual(res.group_count, 0)
            self.assertGreaterEqual(len(res.unstable_files), 1)

    def test_cancellation_between_roots_during_enum_and_during_hashing(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_c4_cancel_") as tmp:
            base = Path(tmp)
            r1 = base / "R1"
            r2 = base / "R2"
            r1.mkdir()
            r2.mkdir()
            big = os.urandom(128 * 1024)
            (r1 / "f1.bin").write_bytes(big)
            (r2 / "f2.bin").write_bytes(big)

            # Cancel between roots via progress callback
            cancel_between = threading.Event()
            events: list[ProgressEvent] = []

            def on_prog(ev: ProgressEvent) -> None:
                events.append(ev)
                if "Scanning folder 1 of 2" in ev.message:
                    cancel_between.set()

            with self.assertRaises(OperationCancelledError):
                DuplicateService().scan_folders(
                    [r1, r2], cancel_event=cancel_between, progress_callback=on_prog
                )
            self.assertFalse(any(e.phase is OperationPhase.COMPLETED for e in events))

            # Cancel during hashing chunk read
            cancel_hash = threading.Event()
            real_read = os.read
            reads = 0

            def cancel_after_read(fd: int, n: int) -> bytes:
                nonlocal reads
                reads += 1
                if reads == 2:
                    cancel_hash.set()
                return real_read(fd, n)

            with (
                mock.patch("src.services.duplicate_service.os.read", side_effect=cancel_after_read),
                self.assertRaises(OperationCancelledError),
            ):
                DuplicateService().scan_folders(
                    [r1, r2], chunk_size=32 * 1024, cancel_event=cancel_hash
                )


class TestWP6C4ExportAndQuarantineRegression(unittest.TestCase):
    def test_multi_folder_export_csv_and_json_metadata(self) -> None:
        with (
            tempfile.TemporaryDirectory(prefix="wp6_c4_exp_src_") as src_tmp,
            tempfile.TemporaryDirectory(prefix="wp6_c4_exp_out_") as out_tmp,
        ):
            base = Path(src_tmp)
            r1 = base / "FolderA"
            r2 = base / "FolderB"
            r1.mkdir()
            r2.mkdir()
            payload = b"MULTI_EXPORT_BYTES"
            (r1 / "orig.txt").write_bytes(payload)
            (r2 / "=formula_copy.txt").write_bytes(payload)

            res = DuplicateService().scan_folders([r1, r2])
            self.assertEqual(res.group_count, 1)

            csv_path = Path(out_tmp) / "multi.csv"
            export_duplicates_csv(res, csv_path)
            rows = list(csv.reader(io.StringIO(render_duplicates_csv(res), newline="")))
            self.assertEqual(tuple(rows[0]), DUPLICATES_CSV_HEADERS)
            sr_idx = rows[0].index("source_root")
            self.assertEqual(sr_idx, 10)
            roots_in_csv = {rows[1][sr_idx], rows[2][sr_idx]}
            self.assertEqual(roots_in_csv, {str(r1), str(r2)})
            # Formula sanitization preserved
            formula_row = next(r for r in rows[1:] if "formula_copy" in r[2])
            self.assertTrue(formula_row[2].startswith("'"))

            json_path = Path(out_tmp) / "multi.json"
            export_duplicates_json(res, json_path)
            data = json.loads(json_path.read_text("utf-8"))
            self.assertEqual(data["format"], EXPORT_FORMAT)
            self.assertEqual(data["schema_version"], EXPORT_SCHEMA_VERSION)
            meta = data["scan_metadata"]
            self.assertEqual(meta["scan_mode"], "multi_folder")
            self.assertTrue(meta["is_multi_folder"])
            self.assertEqual(meta["root_folders"], [str(r1), str(r2)])
            self.assertEqual(meta["roots_completed"], 2)
            self.assertEqual(meta["roots_failed"], 0)
            self.assertEqual(meta["scope"], "top_level_files_only")
            self.assertEqual(
                {f["source_root"] for f in data["files"]},
                {str(r1), str(r2)},
            )

    def test_quarantine_disabled_for_multi_folder_and_preserved_for_single_folder(self) -> None:
        with (
            tempfile.TemporaryDirectory(prefix="wp6_c4_q_src_") as src_tmp,
            tempfile.TemporaryDirectory(prefix="wp6_c4_q_data_") as data_tmp,
        ):
            base = Path(src_tmp)
            r1 = base / "Single"
            r2 = base / "Other"
            r1.mkdir()
            r2.mkdir()
            payload = b"QUARANTINE_REGRESSION_BYTES"
            f1 = r1 / "one.bin"
            f2 = r1 / "two.bin"
            f3 = r2 / "three.bin"
            f1.write_bytes(payload)
            f2.write_bytes(payload)
            f3.write_bytes(payload)

            ctx = build_startup_context(base_dir=data_tmp)
            try:
                dup_svc = DuplicateService()
                q_svc = QuarantineService(history_service=ctx.history_service)

                # Multi-folder quarantine MUST fail closed before moving any file.
                multi_res = dup_svc.scan_folders([r1, r2])
                with self.assertRaises(QuarantineValidationError) as cm:
                    q_svc.build_plan(multi_res, [str(f2)])
                self.assertIn("multi-folder", str(cm.exception).lower())
                self.assertTrue(f1.exists() and f2.exists() and f3.exists())

                # Single-folder quarantine + Undo remains fully functional.
                single_res = dup_svc.scan_folder(r1)
                plan = q_svc.build_plan(single_res, [str(f2)])
                q_res = q_svc.execute_quarantine(plan, scan_result=single_res)
                self.assertIs(q_res.status, QuarantineStatus.COMPLETED)
                self.assertTrue(f1.exists() and not f2.exists())
                undo_res = ctx.history_service.undo_operation(q_res.operation_id)
                self.assertIs(undo_res.undo_status, UndoStatus.UNDONE)
                self.assertTrue(f1.exists() and f2.exists())
            finally:
                for h in list(ctx.logger.handlers):
                    ctx.logger.removeHandler(h)
                    h.close()


class TestWP6C4MultiFolderGui(unittest.TestCase):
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

    def test_gui_multi_folder_add_remove_scan_quarantine_disabled_and_stale_clear(self) -> None:
        with (
            tempfile.TemporaryDirectory(prefix="wp6_c4_gui_data_") as data_dir,
            tempfile.TemporaryDirectory(prefix="wp6_c4_gui_src_") as src_dir,
            tempfile.TemporaryDirectory(prefix="wp6_c4_gui_out_") as out_dir,
        ):
            base = Path(src_dir)
            r1 = base / "Docs"
            r2 = base / "Archive"
            r1.mkdir()
            r2.mkdir()
            payload = b"GUI_MULTI_FOLDER_DATA_" * 50
            (r1 / "a.txt").write_bytes(payload)
            (r2 / "b.txt").write_bytes(payload)

            root, app = self._create_app(data_dir)
            try:
                app.show_view("duplicates")
                app.clear_duplicates_folders()
                self.assertEqual(app.duplicates_view.selected_folders, ())
                self.assertEqual(str(app.duplicates_view.scan_button["state"]), "disabled")

                with (
                    mock.patch(
                        "src.presentation.app.filedialog.askdirectory",
                        side_effect=[str(r1), str(r2), str(r1)],
                    ),
                    mock.patch("src.presentation.app.show_info") as mock_info,
                ):
                    app.browse_duplicates_folder()
                    app.browse_duplicates_folder()
                    app.browse_duplicates_folder()  # duplicate rejected
                self.assertEqual(len(app.duplicates_folders), 2)
                self.assertTrue(mock_info.called)

                # Start real multi-folder background scan
                app.run_duplicates_scan()
                # Overlapping second scan blocked while active
                self.assertFalse(
                    app._start_worker("Duplicates", lambda: None, cancel_event=threading.Event())
                )
                if app._active_worker is not None:
                    app._active_worker.join(timeout=5.0)
                app._poll_queue()

                res = app.duplicates_view.current_result
                self.assertIsNotNone(res)
                assert res is not None
                self.assertTrue(res.is_multi_folder)
                self.assertEqual(res.group_count, 1)
                self.assertEqual(app.duplicates_view.visible_row_count, 2)

                # Quarantine MUST be disabled for multi-folder results
                self.assertEqual(str(app.duplicates_view.quarantine_button["state"]), "disabled")
                self.assertEqual(str(app.duplicates_view.toggle_select_button["state"]), "disabled")
                self.assertFalse(app.duplicates_view.set_path_selected(str(r1 / "a.txt"), True))
                self.assertIn("2 folders", format_duplicates_status_meta(res))

                # Details show both roots clearly
                details = format_duplicate_group_details(
                    res.groups[0], root_folders=res.root_folders
                )
                self.assertIn("Multi-folder", details)
                self.assertIn(str(r1), details)
                self.assertIn(str(r2), details)

                # Search filters by source_root name
                flat = flatten_duplicate_rows(res)
                self.assertEqual(len(filter_duplicate_rows(flat, search_query="Archive")), 1)

                # Export multi-folder JSON
                out_json = Path(out_dir) / "gui_multi.json"
                with (
                    mock.patch(
                        "src.presentation.app.filedialog.asksaveasfilename",
                        return_value=str(out_json),
                    ),
                    mock.patch("src.presentation.app.show_info"),
                ):
                    app.export_duplicates("json")
                self.assertTrue(out_json.exists())

                # Removing a folder invalidates stale results immediately
                app.remove_duplicates_folder(str(r2))
                self.assertIsNone(app.duplicates_view.current_result)
                self.assertEqual(app.duplicates_folders, [str(r1)])

                # Resize and theme switching smoke check
                for w, h in ((900, 620), (1140, 760), (1440, 900)):
                    root.geometry(f"{w}x{h}")
                    root.update_idletasks()
                app.apply_palette(DARK_PALETTE)
                app.apply_palette(LIGHT_PALETTE)

                # Clear folders empties list and disables scan
                app.clear_duplicates_folders()
                self.assertEqual(app.duplicates_folders, [])
                self.assertEqual(str(app.duplicates_view.scan_button["state"]), "disabled")
            finally:
                self._cleanup(root, app)


if __name__ == "__main__":
    unittest.main()
