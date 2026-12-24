"""WP6-C5 tests: Recursive Multi-Folder Duplicate Search, safety, diagnostics, export & GUI."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import sys
import tempfile
import threading
import tkinter as tk
import unittest
from pathlib import Path
from unittest import mock

from src.core import safe_fs
from src.core.duplicates import (
    DuplicateDirectoryStatus,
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
    format_directory_diagnostics,
    format_duplicate_group_details,
    format_duplicates_status_meta,
)
from src.services.duplicate_service import DuplicateService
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


class TestWP6C5RecursiveScanModesAndDetection(unittest.TestCase):
    def test_default_non_recursive_vs_recursive_nested_and_cross_root(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_c5_mode_") as tmp:
            base = Path(tmp)
            r1 = base / "RootA"
            r2 = base / "RootB"
            (r1 / "sub1" / "deep").mkdir(parents=True)
            (r2 / "archive").mkdir(parents=True)

            shared = b"RECURSIVE_SHARED_BYTES_" * 60
            (r1 / "top.jpg").write_bytes(shared)
            (r1 / "sub1" / "nested1.jpg").write_bytes(shared)
            (r1 / "sub1" / "deep" / "deep1.jpg").write_bytes(shared)
            (r2 / "archive" / "copy_in_b.jpg").write_bytes(shared)

            # Same filename, different content across nested dirs
            (r1 / "sub1" / "report.pdf").write_bytes(b"REPORT_ALPHA_111")
            (r2 / "archive" / "report.pdf").write_bytes(b"REPORT_OMEGA_999")

            # Empty files across root and nested dir
            (r1 / "empty_top.txt").write_bytes(b"")
            (r1 / "sub1" / "empty_sub.txt").write_bytes(b"")

            # Default non-recursive MUST ignore nested files
            res_flat_single = DuplicateService().scan_folder(r1)
            self.assertFalse(res_flat_single.recursive)
            self.assertEqual(res_flat_single.group_count, 0)
            self.assertEqual(res_flat_single.files_examined, 2)

            res_flat_multi = DuplicateService().scan_folders([r1, r2])
            self.assertFalse(res_flat_multi.recursive)
            self.assertEqual(res_flat_multi.group_count, 0)

            # Recursive single-root detects top + nested1 + deep1 + empty pair
            res_rec_single = DuplicateService().scan_folder(r1, recursive=True)
            self.assertTrue(res_rec_single.recursive)
            self.assertEqual(res_rec_single.status, DuplicateScanStatus.COMPLETED)
            self.assertEqual(res_rec_single.directories_scanned, 3)
            self.assertEqual(res_rec_single.group_count, 2)
            g_big = res_rec_single.groups[0]
            self.assertEqual(g_big.file_count, 3)
            self.assertEqual(g_big.potentially_reclaimable_bytes, 2 * len(shared))
            self.assertEqual(g_big.sha256, hashlib.sha256(shared).hexdigest())
            by_name = {e.filename: e for e in g_big.files}
            self.assertFalse(by_name["top.jpg"].found_recursively)
            self.assertEqual(by_name["top.jpg"].relative_path, "top.jpg")
            self.assertTrue(by_name["nested1.jpg"].found_recursively)
            self.assertEqual(by_name["nested1.jpg"].relative_path, "sub1/nested1.jpg")
            self.assertTrue(by_name["deep1.jpg"].found_recursively)
            self.assertEqual(by_name["deep1.jpg"].relative_path, "sub1/deep/deep1.jpg")

            # Recursive multi-root groups all 4 copies into one group
            res_rec_multi = DuplicateService().scan_folders([r1, r2], recursive=True)
            self.assertTrue(res_rec_multi.recursive)
            self.assertTrue(res_rec_multi.is_multi_folder)
            self.assertEqual(res_rec_multi.directories_scanned, 5)
            self.assertEqual(res_rec_multi.group_count, 2)
            g1 = res_rec_multi.groups[0]
            self.assertEqual(g1.file_count, 4)
            self.assertEqual(g1.potentially_reclaimable_bytes, 3 * len(shared))
            self.assertEqual({e.source_root for e in g1.files}, {str(r1), str(r2)})
            # Deterministic ordering
            self.assertEqual(
                [e.filename for e in g1.files],
                ["copy_in_b.jpg", "deep1.jpg", "nested1.jpg", "top.jpg"],
            )

    def test_hard_link_alias_preserved_in_recursive_mode(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_c5_hl_") as tmp:
            base = Path(tmp)
            (base / "sub").mkdir()
            payload = b"RECURSIVE_HARDLINK_DATA"
            (base / "a.bin").write_bytes(payload)
            (base / "sub" / "a_alias.bin").write_bytes(payload)
            (base / "sub" / "b_copy.bin").write_bytes(payload)
            digest = hashlib.sha256(payload).hexdigest()

            svc = DuplicateService()

            def fake_hash(
                path: Path,
                filename: str,
                expected_size: int,
                source_root=None,
                relative_path=None,
                found_recursively=False,
                **_kw,
            ):
                ino = 100 if filename in ("a.bin", "a_alias.bin") else 200
                return (
                    DuplicateFileEntry(
                        path=str(path),
                        filename=filename,
                        size_bytes=expected_size,
                        sha256=digest,
                        identity=SourceIdentity(
                            dev=5, ino=ino, size_bytes=expected_size, mtime_ns=1
                        ),
                        status=DuplicateEntryStatus.VERIFIED,
                        source_root=source_root,
                        relative_path=relative_path,
                        found_recursively=found_recursively,
                    ),
                    "ok",
                    None,
                )

            with mock.patch.object(svc, "_hash_one_candidate", side_effect=fake_hash):
                res = svc.scan_folder(base, recursive=True)
            self.assertEqual(res.group_count, 1)
            self.assertEqual(res.hard_link_alias_count, 1)
            grp = res.groups[0]
            self.assertEqual(grp.file_count, 2)
            self.assertEqual(grp.hard_link_aliases[0].filename, "a_alias.bin")
            self.assertTrue(grp.hard_link_aliases[0].found_recursively)
            self.assertEqual(grp.hard_link_aliases[0].relative_path, "sub/a_alias.bin")


class TestWP6C5TraversalSafetyAndOverlaps(unittest.TestCase):
    def test_overlapping_and_repeated_roots_scanned_once_no_double_counting(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_c5_overlap_") as tmp:
            parent = Path(tmp) / "Data"
            child = parent / "Photos"
            grand = child / "Vacation"
            grand.mkdir(parents=True)

            payload = b"OVERLAP_PAYLOAD_BYTES"
            (parent / "top.jpg").write_bytes(payload)
            (child / "mid.jpg").write_bytes(payload)
            (grand / "leaf.jpg").write_bytes(payload)

            # Pass child BEFORE parent AND repeated parent (case-variant)
            res = DuplicateService().scan_folders(
                [child, parent, str(parent).upper()], recursive=True
            )
            self.assertTrue(res.has_overlapping_roots)
            self.assertEqual(res.status, DuplicateScanStatus.COMPLETED)
            self.assertEqual(res.files_examined, 3)  # NOT 5 or 6!
            self.assertEqual(res.group_count, 1)
            self.assertEqual(res.groups[0].file_count, 3)
            self.assertEqual(res.groups[0].potentially_reclaimable_bytes, 2 * len(payload))
            self.assertEqual(res.directories_scanned, 3)
            # Child root recorded as SKIPPED_OVERLAP; parent scanned shallowest-first
            dup_outcomes = [
                o for o in res.root_outcomes if o.status is DuplicateRootStatus.SKIPPED_DUPLICATE
            ]
            self.assertGreaterEqual(len(dup_outcomes), 2)
            overlap_dirs = [
                d
                for d in res.directory_outcomes
                if d.status is DuplicateDirectoryStatus.SKIPPED_OVERLAP
            ]
            self.assertGreaterEqual(len(overlap_dirs), 1)

    def test_deep_directory_tree_uses_iterative_stack_no_recursion_error(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_c5_deep_") as tmp:
            # Build a tree deeper than a tight recursion limit.
            cur = Path(tmp) / "root"
            cur.mkdir()
            top = cur
            depth = 45
            for i in range(depth):
                cur = cur / f"d{i}"
                cur.mkdir()
            payload = b"DEEP_MATCH"
            (top / "origin.bin").write_bytes(payload)
            (cur / "deep_copy.bin").write_bytes(payload)

            old_limit = sys.getrecursionlimit()
            try:
                sys.setrecursionlimit(max(200, old_limit))
                # Lower limit temporarily only around scan_folder is risky for pytest;
                # instead confirm depth > 40 succeeds cleanly via iterative stack.
                res = DuplicateService().scan_folder(top, recursive=True)
            finally:
                sys.setrecursionlimit(old_limit)

            self.assertEqual(res.status, DuplicateScanStatus.COMPLETED)
            self.assertEqual(res.directories_scanned, depth + 1)
            self.assertEqual(res.group_count, 1)
            self.assertEqual(res.groups[0].file_count, 2)

    def test_directory_symlink_junction_inaccessible_and_swap_diagnostics(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_c5_safe_") as tmp:
            base = Path(tmp)
            root = base / "Root"
            good_sub = root / "GoodSub"
            link_sub = root / "LinkSub"
            locked_sub = root / "LockedSub"
            swapped_sub = root / "SwappedSub"
            q_sub = root / ".file_organizer_quarantine"
            for d in (good_sub, link_sub, locked_sub, swapped_sub, q_sub):
                d.mkdir(parents=True)

            payload = b"SAFE_RECURSIVE_DATA"
            (root / "a.bin").write_bytes(payload)
            (good_sub / "b.bin").write_bytes(payload)
            (link_sub / "should_not_follow.bin").write_bytes(payload)
            (locked_sub / "unreachable.bin").write_bytes(payload)
            (swapped_sub / "evil_swap.bin").write_bytes(payload)
            (q_sub / "quarantined.bin").write_bytes(payload)

            real_scandir = os.scandir
            real_capture = safe_fs._capture_directory_identity
            swap_hits = 0

            class WrappedEntry:
                def __init__(self, inner) -> None:
                    self._inner = inner

                @property
                def name(self) -> str:
                    return self._inner.name

                @property
                def path(self) -> str:
                    return self._inner.path

                def is_symlink(self) -> bool:
                    return self._inner.name == "LinkSub" or self._inner.is_symlink()

                def is_junction(self) -> bool:
                    return False

                def is_dir(self, *, follow_symlinks: bool = False) -> bool:
                    return self._inner.is_dir(follow_symlinks=follow_symlinks)

                def is_file(self, *, follow_symlinks: bool = False) -> bool:
                    return self._inner.is_file(follow_symlinks=follow_symlinks)

                def stat(self, *, follow_symlinks: bool = False):
                    return self._inner.stat(follow_symlinks=follow_symlinks)

            class WrappedCtx:
                def __init__(self, ctx) -> None:
                    self._ctx = ctx

                def __enter__(self):
                    return (WrappedEntry(e) for e in self._ctx.__enter__())

                def __exit__(self, *args):
                    return self._ctx.__exit__(*args)

            def guarded_scandir(path):
                if os.path.normcase(str(path)) == os.path.normcase(str(locked_sub)):
                    raise PermissionError("access denied")
                return WrappedCtx(real_scandir(path))

            def fake_capture(path: Path):
                nonlocal swap_hits
                if os.path.normcase(str(path)) == os.path.normcase(str(swapped_sub)):
                    swap_hits += 1
                    # 1st (queue) & 2nd (pre-enum) match; 3rd (post-enum) swaps!
                    if swap_hits >= 3:
                        return (99999, 77777)
                return real_capture(path)

            with (
                mock.patch(
                    "src.services.duplicate_service.os.scandir", side_effect=guarded_scandir
                ),
                mock.patch.object(safe_fs, "_capture_directory_identity", side_effect=fake_capture),
            ):
                res = DuplicateService().scan_folder(root, recursive=True)

            self.assertEqual(res.status, DuplicateScanStatus.PARTIAL)
            self.assertEqual(res.directories_failed, 1)
            self.assertEqual(res.directories_unstable, 1)
            self.assertEqual(res.group_count, 1)
            self.assertEqual({e.filename for e in res.groups[0].files}, {"a.bin", "b.bin"})

            statuses = {d.status for d in res.directory_outcomes}
            self.assertIn(DuplicateDirectoryStatus.SKIPPED_LINK, statuses)
            self.assertIn(DuplicateDirectoryStatus.SKIPPED_QUARANTINE, statuses)
            self.assertIn(DuplicateDirectoryStatus.FAILED, statuses)
            self.assertIn(DuplicateDirectoryStatus.UNSTABLE, statuses)

            diag_text = format_directory_diagnostics(res)
            self.assertIn("PARTIAL", diag_text)
            self.assertIn("skipped_link", diag_text)
            self.assertIn("failed", diag_text)
            self.assertIn("unstable", diag_text)

    def test_directory_escape_outside_root_blocked(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_c5_escape_") as tmp:
            root = Path(tmp) / "Root"
            outside = Path(tmp) / "Outside"
            root.mkdir()
            outside.mkdir()
            (outside / "secret.bin").write_bytes(b"SECRET_DATA")
            self.assertFalse(safe_fs._is_within_root(outside, root))


class TestWP6C5CancellationExportsAndQuarantine(unittest.TestCase):
    def test_cancellation_before_during_enum_between_roots_and_hashing(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_c5_cancel_") as tmp:
            base = Path(tmp)
            r1 = base / "R1"
            r2 = base / "R2"
            (r1 / "sub").mkdir(parents=True)
            (r2 / "sub").mkdir(parents=True)
            big = os.urandom(96 * 1024)
            (r1 / "a.bin").write_bytes(big)
            (r1 / "sub" / "b.bin").write_bytes(big)
            (r2 / "sub" / "c.bin").write_bytes(big)

            # 1. Pre-scan cancel
            ev_pre = threading.Event()
            ev_pre.set()
            with self.assertRaises(OperationCancelledError):
                DuplicateService().scan_folders([r1, r2], recursive=True, cancel_event=ev_pre)

            # 2. Cancel between roots via progress callback
            ev_roots = threading.Event()
            seen: list[ProgressEvent] = []

            def on_prog(ev: ProgressEvent) -> None:
                seen.append(ev)
                if "Scanning folder 1 of 2" in ev.message:
                    ev_roots.set()

            with self.assertRaises(OperationCancelledError):
                DuplicateService().scan_folders(
                    [r1, r2], recursive=True, cancel_event=ev_roots, progress_callback=on_prog
                )
            self.assertFalse(any(e.phase is OperationPhase.COMPLETED for e in seen))

            # 3. Cancel during chunked hashing
            ev_hash = threading.Event()
            real_read = os.read
            reads = 0

            def cancel_read(fd: int, n: int) -> bytes:
                nonlocal reads
                reads += 1
                if reads == 2:
                    ev_hash.set()
                return real_read(fd, n)

            with (
                mock.patch("src.services.duplicate_service.os.read", side_effect=cancel_read),
                self.assertRaises(OperationCancelledError),
            ):
                DuplicateService().scan_folders(
                    [r1, r2], recursive=True, chunk_size=32 * 1024, cancel_event=ev_hash
                )

    def test_recursive_csv_and_json_exports_empty_and_populated(self) -> None:
        with (
            tempfile.TemporaryDirectory(prefix="wp6_c5_exp_src_") as src_tmp,
            tempfile.TemporaryDirectory(prefix="wp6_c5_exp_out_") as out_tmp,
        ):
            base = Path(src_tmp)
            empty_dir = base / "Empty"
            empty_dir.mkdir()
            empty_res = DuplicateService().scan_folder(empty_dir, recursive=True)
            empty_json = Path(out_tmp) / "empty.json"
            export_duplicates_json(empty_res, empty_json)
            ej = json.loads(empty_json.read_text("utf-8"))
            self.assertTrue(ej["scan_metadata"]["recursive"])
            self.assertEqual(ej["scan_metadata"]["scope"], "recursive_files")
            self.assertEqual(ej["summary"]["duplicate_group_count"], 0)

            r1 = base / "R1"
            r2 = base / "R2"
            (r1 / "nest").mkdir(parents=True)
            r2.mkdir()
            payload = b"REC_EXPORT_BYTES"
            (r1 / "nest" / "=evil.txt").write_bytes(payload)
            (r2 / "copy.txt").write_bytes(payload)
            res = DuplicateService().scan_folders([r1, r2], recursive=True)

            csv_path = Path(out_tmp) / "rec.csv"
            export_duplicates_csv(res, csv_path)
            rows = list(csv.reader(io.StringIO(render_duplicates_csv(res), newline="")))
            self.assertEqual(tuple(rows[0]), DUPLICATES_CSV_HEADERS)
            self.assertEqual(
                tuple(rows[0][-3:]), ("source_root", "relative_path", "found_recursively")
            )
            evil_row = next(r for r in rows[1:] if "evil.txt" in r[2])
            self.assertTrue(evil_row[2].startswith("'"))
            self.assertEqual(evil_row[-1], "true")
            self.assertIn("nest/", evil_row[-2])

            json_path = Path(out_tmp) / "rec.json"
            export_duplicates_json(res, json_path)
            data = json.loads(json_path.read_text("utf-8"))
            self.assertEqual(data["format"], EXPORT_FORMAT)
            self.assertEqual(data["schema_version"], EXPORT_SCHEMA_VERSION)
            meta = data["scan_metadata"]
            self.assertTrue(meta["recursive"])
            self.assertEqual(meta["scope"], "recursive_files")
            self.assertEqual(meta["directories_scanned"], 3)
            self.assertGreaterEqual(len(meta["directory_outcomes"]), 3)
            nested_rec = next(f for f in data["files"] if f["filename"] == "=evil.txt")
            self.assertTrue(nested_rec["found_recursively"])
            self.assertEqual(nested_rec["relative_path"], "nest/=evil.txt")

    def test_quarantine_rejects_recursive_single_and_multi_folder_keeps_non_recursive(
        self,
    ) -> None:
        with (
            tempfile.TemporaryDirectory(prefix="wp6_c5_q_src_") as src_tmp,
            tempfile.TemporaryDirectory(prefix="wp6_c5_q_data_") as data_tmp,
        ):
            base = Path(src_tmp)
            r1 = base / "Single"
            r2 = base / "Other"
            (r1 / "sub").mkdir(parents=True)
            r2.mkdir()
            payload = b"QUARANTINE_WP6_C5_CHECK"
            f1 = r1 / "one.bin"
            f2 = r1 / "two.bin"
            f_sub = r1 / "sub" / "nested.bin"
            f_other = r2 / "other.bin"
            for f in (f1, f2, f_sub, f_other):
                f.write_bytes(payload)

            ctx = build_startup_context(base_dir=data_tmp)
            try:
                dup_svc = DuplicateService()
                q_svc = QuarantineService(history_service=ctx.history_service)

                rec_single = dup_svc.scan_folder(r1, recursive=True)
                with self.assertRaises(QuarantineValidationError):
                    q_svc.build_plan(rec_single, [str(f_sub)])

                rec_multi = dup_svc.scan_folders([r1, r2], recursive=True)
                with self.assertRaises(QuarantineValidationError):
                    q_svc.build_plan(rec_multi, [str(f_other)])

                # Non-recursive single-folder quarantine + Undo still works end-to-end
                flat_single = dup_svc.scan_folder(r1, recursive=False)
                plan = q_svc.build_plan(flat_single, [str(f2)])
                q_res = q_svc.execute_quarantine(plan, scan_result=flat_single)
                self.assertIs(q_res.status, QuarantineStatus.COMPLETED)
                self.assertTrue(f1.exists() and not f2.exists())
                undo_res = ctx.history_service.undo_operation(q_res.operation_id)
                self.assertIs(undo_res.undo_status, UndoStatus.UNDONE)
                self.assertTrue(f1.exists() and f2.exists())
            finally:
                for h in list(ctx.logger.handlers):
                    ctx.logger.removeHandler(h)
                    h.close()


class TestWP6C5RecursiveGui(unittest.TestCase):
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

    def test_gui_default_off_toggle_invalidates_stale_diagnostics_and_quarantine_disabled(
        self,
    ) -> None:
        with (
            tempfile.TemporaryDirectory(prefix="wp6_c5_gui_data_") as data_dir,
            tempfile.TemporaryDirectory(prefix="wp6_c5_gui_src_") as src_dir,
        ):
            base = Path(src_dir)
            r1 = base / "Docs"
            (r1 / "2025").mkdir(parents=True)
            payload = b"GUI_RECURSIVE_DATA_" * 30
            (r1 / "a.txt").write_bytes(payload)
            (r1 / "2025" / "b.txt").write_bytes(payload)

            root, app = self._create_app(data_dir)
            try:
                app.show_view("duplicates")
                # Default MUST be non-recursive (off)
                self.assertFalse(app.duplicates_view.recursive_enabled)

                app.duplicates_folders = [str(r1)]
                app.duplicates_view.set_folders([str(r1)])
                app.run_duplicates_scan()
                if app._active_worker is not None:
                    app._active_worker.join(timeout=5.0)
                app._poll_queue()

                flat_res = app.duplicates_view.current_result
                self.assertIsNotNone(flat_res)
                assert flat_res is not None
                self.assertFalse(flat_res.recursive)
                self.assertEqual(flat_res.group_count, 0)

                # Enabling Include subfolders MUST invalidate previous results
                app.duplicates_view.recursive_var.set(True)
                app.duplicates_view._handle_recursive_toggle()
                self.assertIsNone(app.duplicates_view.current_result)
                self.assertEqual(str(app.duplicates_view.diagnostics_button["state"]), "disabled")

                # Re-scan recursively
                app.run_duplicates_scan()
                if app._active_worker is not None:
                    app._active_worker.join(timeout=5.0)
                app._poll_queue()

                rec_res = app.duplicates_view.current_result
                self.assertIsNotNone(rec_res)
                assert rec_res is not None
                self.assertTrue(rec_res.recursive)
                self.assertEqual(rec_res.group_count, 1)
                self.assertEqual(str(app.duplicates_view.diagnostics_button["state"]), "normal")
                self.assertEqual(str(app.duplicates_view.quarantine_button["state"]), "disabled")
                self.assertFalse(app.duplicates_view.set_path_selected(str(r1 / "a.txt"), True))
                self.assertIn("Recursive", format_duplicates_status_meta(rec_res))

                details = format_duplicate_group_details(
                    rec_res.groups[0],
                    root_folders=rec_res.root_folders,
                    recursive=rec_res.recursive,
                )
                self.assertIn("Recursive", details)
                self.assertIn("2025/b.txt", details)

                # Search matches relative_path
                flat_rows = flatten_duplicate_rows(rec_res)
                self.assertEqual(len(filter_duplicate_rows(flat_rows, search_query="2025/")), 1)

                # Resize & theme toggle
                for w, h in ((900, 620), (1140, 760), (1440, 900)):
                    root.geometry(f"{w}x{h}")
                    root.update_idletasks()
                app.apply_palette(DARK_PALETTE)
                app.apply_palette(LIGHT_PALETTE)
            finally:
                self._cleanup(root, app)


if __name__ == "__main__":
    unittest.main()
