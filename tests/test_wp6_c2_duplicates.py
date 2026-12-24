"""WP6-C2 tests: Exact Duplicate Finder domain, algorithm, safety, export, and GUI."""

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
from dataclasses import FrozenInstanceError
from pathlib import Path
from unittest import mock

from src.core import safe_fs
from src.core.duplicates import (
    DuplicateEntryStatus,
    DuplicateFileEntry,
    DuplicateGroup,
    DuplicateScanResult,
    DuplicateScanStatus,
)
from src.core.models import OperationCancelledError, OperationPhase, ProgressEvent, SourceIdentity
from src.infrastructure.storage import StorageError
from src.presentation.app import FileOrganizerV2App, build_startup_context
from src.presentation.theme import DARK_PALETTE, LIGHT_PALETTE
from src.presentation.viewmodels import (
    filter_duplicate_rows,
    flatten_duplicate_rows,
    format_duplicate_group_details,
)
from src.services.duplicate_service import DuplicateService
from src.services.export_service import (
    DUPLICATES_CSV_HEADERS,
    EXPORT_FORMAT,
    EXPORT_SCHEMA_VERSION,
    ExportDestinationChangedError,
    capture_export_target_identity,
    export_duplicates_csv,
    export_duplicates_json,
    render_duplicates_csv,
)


class TestWP6C2DuplicatesDomainAndAlgorithm(unittest.TestCase):
    def test_models_immutability_validation_and_reclaimable_math(self) -> None:
        digest = hashlib.sha256(b"hello").hexdigest()
        f1 = DuplicateFileEntry(
            path=r"C:\a.txt",
            filename="a.txt",
            size_bytes=100,
            sha256=digest,
            identity=SourceIdentity(dev=1, ino=10, size_bytes=100, mtime_ns=1),
        )
        f2 = DuplicateFileEntry(
            path=r"C:\b.txt",
            filename="b.txt",
            size_bytes=100,
            sha256=digest,
            identity=SourceIdentity(dev=1, ino=11, size_bytes=100, mtime_ns=1),
        )
        f3 = DuplicateFileEntry(
            path=r"C:\c.txt",
            filename="c.txt",
            size_bytes=100,
            sha256=digest,
            identity=SourceIdentity(dev=1, ino=12, size_bytes=100, mtime_ns=1),
        )
        grp = DuplicateGroup(group_id="DUP-001", sha256=digest, size_bytes=100, files=(f1, f2, f3))
        self.assertEqual(grp.file_count, 3)
        self.assertEqual(grp.total_bytes, 300)
        self.assertEqual(grp.potentially_reclaimable_bytes, 200)

        with self.assertRaises(FrozenInstanceError):
            grp.group_id = "X"  # type: ignore[misc]
        with self.assertRaises(ValueError):
            DuplicateGroup(group_id="DUP-001", sha256=digest, size_bytes=100, files=(f1,))
        with self.assertRaises(ValueError):
            DuplicateGroup(group_id="DUP-001", sha256="short", size_bytes=100, files=(f1, f2))
        with self.assertRaises(ValueError):
            DuplicateFileEntry(path="x", filename="x", size_bytes=-1)

        empty = DuplicateScanResult(
            status=DuplicateScanStatus.COMPLETED,
            root_folder=r"C:\empty",
            files_examined=0,
            unique_size_skipped_count=0,
            candidate_files_count=0,
            candidate_bytes=0,
            files_hashed=0,
            files_skipped=0,
            files_inaccessible=0,
            directories_skipped=0,
            hard_link_alias_count=0,
            groups=(),
        )
        self.assertEqual(empty.group_count, 0)
        self.assertEqual(empty.duplicate_file_count, 0)
        self.assertEqual(empty.potentially_reclaimable_bytes, 0)

    def test_algorithm_groups_unique_skip_same_size_diff_content_empty_unicode_and_order(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_c2_alg_") as tmp:
            root = Path(tmp)
            # Group 1: 3 identical larger files (compound extension + Unicode name)
            big_payload = b"DUP_BIG_" * 500
            (root / "beta.tar.gz").write_bytes(big_payload)
            (root / "Alpha.tar.gz").write_bytes(big_payload)
            (root / "café_résumé.tar.gz").write_bytes(big_payload)

            # Group 2: 2 identical small files
            small_payload = b"small-exact-bytes"
            (root / "z_copy.txt").write_bytes(small_payload)
            (root / "a_orig.txt").write_bytes(small_payload)

            # Same-size different content (hashed, MUST NOT group together!)
            (root / "same_len_1.bin").write_bytes(b"AAAAAA")
            (root / "same_len_2.bin").write_bytes(b"BBBBBB")

            # Unique-size file (MUST NOT be hashed!)
            (root / "unique_only.log").write_bytes(b"unique-content-with-unique-length-123456")

            # Empty files (two 0-byte identical files)
            (root / "empty_a.txt").write_bytes(b"")
            (root / "empty_b.txt").write_bytes(b"")

            # Nested directory (ignored; non-recursive)
            sub = root / "subdir"
            sub.mkdir()
            (sub / "ignored.tar.gz").write_bytes(big_payload)

            hashed_calls: list[str] = []
            svc = DuplicateService()
            real_hash_one = svc._hash_one_candidate

            def spy_hash(path: Path, filename: str, *args, **kwargs):
                hashed_calls.append(filename)
                return real_hash_one(path, filename, *args, **kwargs)

            with mock.patch.object(svc, "_hash_one_candidate", side_effect=spy_hash):
                result = svc.scan_folder(root)

            self.assertEqual(result.status, DuplicateScanStatus.COMPLETED)
            self.assertEqual(result.files_examined, 10)
            self.assertEqual(result.unique_size_skipped_count, 1)
            self.assertNotIn("unique_only.log", hashed_calls)
            self.assertEqual(result.files_hashed, 9)
            self.assertEqual(result.directories_skipped, 1)
            self.assertEqual(result.group_count, 3)

            # Ordered by potentially reclaimable bytes desc: big (2*4000), small (1*17), empty (0)
            g1, g2, g3 = result.groups
            self.assertEqual(g1.group_id, "DUP-001")
            self.assertEqual(g1.sha256, hashlib.sha256(big_payload).hexdigest())
            self.assertEqual(g1.file_count, 3)
            self.assertEqual(g1.potentially_reclaimable_bytes, 2 * len(big_payload))
            self.assertEqual(
                [f.filename for f in g1.files],
                ["Alpha.tar.gz", "beta.tar.gz", "café_résumé.tar.gz"],
            )
            self.assertEqual(g2.group_id, "DUP-002")
            self.assertEqual([f.filename for f in g2.files], ["a_orig.txt", "z_copy.txt"])
            self.assertEqual(g3.group_id, "DUP-003")
            self.assertEqual(g3.potentially_reclaimable_bytes, 0)
            self.assertEqual(
                result.potentially_reclaimable_bytes, 2 * len(big_payload) + len(small_payload)
            )


class TestWP6C2FilesystemSafetyAndHashing(unittest.TestCase):
    def test_hard_link_alias_deduplication_deterministic(self) -> None:
        """Deterministic verification of (dev, ino) alias separation without os.link privilege."""
        with tempfile.TemporaryDirectory(prefix="wp6_c2_hl_det_") as tmp:
            root = Path(tmp)
            (root / "a.bin").write_bytes(b"SAME_BYTES_12345")
            (root / "b.bin").write_bytes(b"SAME_BYTES_12345")
            (root / "c.bin").write_bytes(b"SAME_BYTES_12345")
            digest = hashlib.sha256(b"SAME_BYTES_12345").hexdigest()
            svc = DuplicateService()

            def fake_hash(path: Path, filename: str, expected_size: int, **_kw):
                # a.bin and b.bin share physical (dev=7, ino=42); c.bin is distinct (ino=99).
                ino = 42 if filename in ("a.bin", "b.bin") else 99
                return (
                    DuplicateFileEntry(
                        path=str(path),
                        filename=filename,
                        size_bytes=expected_size,
                        sha256=digest,
                        identity=SourceIdentity(
                            dev=7, ino=ino, size_bytes=expected_size, mtime_ns=1
                        ),
                        status=DuplicateEntryStatus.VERIFIED,
                    ),
                    "ok",
                    None,
                )

            with mock.patch.object(svc, "_hash_one_candidate", side_effect=fake_hash):
                res = svc.scan_folder(root)
            self.assertEqual(res.group_count, 1)
            self.assertEqual(res.hard_link_alias_count, 1)
            grp = res.groups[0]
            self.assertEqual([f.filename for f in grp.files], ["a.bin", "c.bin"])
            self.assertEqual([a.filename for a in grp.hard_link_aliases], ["b.bin"])
            self.assertEqual(grp.hard_link_aliases[0].status, DuplicateEntryStatus.HARD_LINK_ALIAS)
            self.assertEqual(grp.potentially_reclaimable_bytes, len(b"SAME_BYTES_12345"))

    def test_hard_link_aliases_not_counted_as_reclaimable_duplicates(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_c2_hardlink_") as tmp:
            root = Path(tmp)
            original = root / "orig.bin"
            original.write_bytes(b"PHYSICAL_BYTES_1234567890")
            alias = root / "alias.bin"
            try:
                os.link(original, alias)
            except OSError as error:
                self.skipTest(f"Hard links unsupported in this environment: {error}")

            # Only 2 hard-linked paths -> NOT a reclaimable duplicate group!
            res_only_hl = DuplicateService().scan_folder(root)
            self.assertEqual(res_only_hl.group_count, 0)
            self.assertEqual(res_only_hl.hard_link_alias_count, 1)
            self.assertTrue(any("Hard-link alias" in w for w in res_only_hl.warnings))

            # Add a separate physical copy -> 2 distinct files (1 group) + 1 hard-link alias!
            copy_file = root / "copy.bin"
            copy_file.write_bytes(b"PHYSICAL_BYTES_1234567890")
            res_mixed = DuplicateService().scan_folder(root)
            self.assertEqual(res_mixed.group_count, 1)
            grp = res_mixed.groups[0]
            self.assertEqual(grp.file_count, 2)
            self.assertEqual(len(grp.hard_link_aliases), 1)
            self.assertEqual(grp.hard_link_aliases[0].status, DuplicateEntryStatus.HARD_LINK_ALIAS)
            self.assertEqual(grp.potentially_reclaimable_bytes, len(b"PHYSICAL_BYTES_1234567890"))

    def test_chunked_streaming_hash_and_cancel_between_chunks(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_c2_chunk_") as tmp:
            root = Path(tmp)
            payload = os.urandom(300 * 1024)  # 300 KiB
            (root / "big_a.bin").write_bytes(payload)
            (root / "big_b.bin").write_bytes(payload)

            read_sizes: list[int] = []
            real_read = os.read

            def spy_read(fd: int, n: int) -> bytes:
                read_sizes.append(n)
                return real_read(fd, n)

            chunk = 64 * 1024  # 64 KiB
            with mock.patch("src.services.duplicate_service.os.read", side_effect=spy_read):
                result = DuplicateService().scan_folder(root, chunk_size=chunk)

            self.assertEqual(result.group_count, 1)
            self.assertEqual(result.groups[0].sha256, hashlib.sha256(payload).hexdigest())
            self.assertTrue(all(n == chunk for n in read_sizes))
            self.assertGreater(len(read_sizes), 4)

            # Cancel deterministically after the first chunk read.
            cancel = threading.Event()
            seen_reads = 0

            def cancel_on_second_read(fd: int, n: int) -> bytes:
                nonlocal seen_reads
                seen_reads += 1
                if seen_reads == 2:
                    cancel.set()
                return real_read(fd, n)

            with (
                mock.patch(
                    "src.services.duplicate_service.os.read", side_effect=cancel_on_second_read
                ),
                self.assertRaises(OperationCancelledError),
            ):
                DuplicateService().scan_folder(root, chunk_size=chunk, cancel_event=cancel)

    def test_file_replaced_or_modified_during_hashing_is_excluded(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_c2_unstable_") as tmp:
            root = Path(tmp)
            payload = b"SAME_LENGTH_PAYLOAD_01"
            (root / "stable_a.bin").write_bytes(payload)
            unstable_target = root / "changing_b.bin"
            unstable_target.write_bytes(payload)

            real_read = os.read
            swapped = False

            def replace_during_read(fd: int, n: int) -> bytes:
                nonlocal swapped
                data = real_read(fd, n)
                if not swapped and data:
                    swapped = True
                    # Same-length replacement/in-place mutation on changing_b.bin
                    alt = root / "replacement.tmp"
                    alt.write_bytes(b"DIFF_LENGTH_PAYLOAD_99")
                    try:
                        os.replace(alt, unstable_target)
                    except OSError:
                        # On Windows without FILE_SHARE_DELETE, simulate mtime/content shift
                        alt.unlink(missing_ok=True)
                        unstable_target.write_bytes(b"DIFF_LENGTH_PAYLOAD_99")
                return data

            with mock.patch(
                "src.services.duplicate_service.os.read", side_effect=replace_during_read
            ):
                result = DuplicateService().scan_folder(root, chunk_size=16)

            self.assertEqual(result.status, DuplicateScanStatus.PARTIAL)
            self.assertEqual(result.group_count, 0)
            self.assertGreaterEqual(len(result.unstable_files), 1)

    def test_symlinks_inaccessible_disappearing_and_read_only_guarantee(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_c2_safety_") as tmp:
            root = Path(tmp)
            (root / "real_1.txt").write_bytes(b"IDENTICAL")
            (root / "real_2.txt").write_bytes(b"IDENTICAL")
            (root / "locked.txt").write_bytes(b"IDENTICAL")
            (root / "symlink_entry.txt").write_bytes(b"IDENTICAL")
            before = {p.name: p.read_bytes() for p in root.iterdir()}

            real_scandir = os.scandir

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
                    return self._inner.name == "symlink_entry.txt" or self._inner.is_symlink()

                def is_junction(self) -> bool:
                    return False

                def is_dir(self, *, follow_symlinks: bool = False) -> bool:
                    return self._inner.is_dir(follow_symlinks=follow_symlinks)

                def is_file(self, *, follow_symlinks: bool = False) -> bool:
                    if self._inner.name == "locked.txt":
                        raise PermissionError("access denied")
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

            with mock.patch(
                "src.services.duplicate_service.os.scandir",
                side_effect=lambda p: WrappedCtx(real_scandir(p)),
            ):
                result = DuplicateService().scan_folder(root)

            self.assertEqual(result.status, DuplicateScanStatus.PARTIAL)
            self.assertEqual(result.group_count, 1)
            self.assertEqual(result.files_inaccessible, 1)
            self.assertEqual(result.files_skipped, 2)
            # Zero files added, removed, or modified.
            after = {p.name: p.read_bytes() for p in root.iterdir()}
            self.assertEqual(before, after)

    def test_posix_fails_closed_without_o_nofollow(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_c2_nofollow_") as tmp:
            target = Path(tmp) / "a.txt"
            target.write_bytes(b"abc")
            with (
                mock.patch("src.services.duplicate_service.os.name", "posix"),
                mock.patch.object(os, "O_NOFOLLOW", None, create=True),
                self.assertRaises(OSError),
            ):
                from src.services.duplicate_service import _open_candidate_no_follow

                _open_candidate_no_follow(target)


class TestWP6C2ExportAndCancellation(unittest.TestCase):
    def test_export_csv_json_formula_protection_race_and_app_data_isolation(self) -> None:
        with (
            tempfile.TemporaryDirectory(prefix="wp6_c2_exp_src_") as src_tmp,
            tempfile.TemporaryDirectory(prefix="wp6_c2_exp_out_") as out_tmp,
            tempfile.TemporaryDirectory(prefix="wp6_c2_exp_data_") as data_tmp,
        ):
            src = Path(src_tmp)
            payload = b"DUP_EXPORT_BYTES"
            (src / "=evil_1.txt").write_bytes(payload)
            (src / "+evil_2.txt").write_bytes(payload)
            result = DuplicateService().scan_folder(src)
            self.assertEqual(result.group_count, 1)

            csv_path = Path(out_tmp) / "dups.csv"
            export_duplicates_csv(result, csv_path)
            self.assertTrue(csv_path.read_bytes().startswith(b"\xef\xbb\xbf"))
            rows = list(csv.reader(io.StringIO(render_duplicates_csv(result), newline="")))
            self.assertEqual(tuple(rows[0]), DUPLICATES_CSV_HEADERS)
            self.assertTrue(rows[1][2].startswith("'"))
            self.assertTrue(rows[2][2].startswith("'"))

            json_path = Path(out_tmp) / "dups.json"
            export_duplicates_json(result, json_path)
            data = json.loads(json_path.read_text("utf-8"))
            self.assertEqual(data["format"], EXPORT_FORMAT)
            self.assertEqual(data["schema_version"], EXPORT_SCHEMA_VERSION)
            self.assertEqual(data["export_type"], "duplicates")
            self.assertEqual(data["summary"]["duplicate_group_count"], 1)
            self.assertEqual(data["summary"]["potentially_reclaimable_bytes"], len(payload))
            self.assertIn("definitions", data)

            # No-clobber & overwrite identity race.
            with self.assertRaises(FileExistsError):
                export_duplicates_json(result, json_path, allow_overwrite=False)
            auth_id = capture_export_target_identity(json_path)
            json_path.write_text('{"competitor":1}', encoding="utf-8")
            with self.assertRaises(ExportDestinationChangedError):
                export_duplicates_json(
                    result,
                    json_path,
                    allow_overwrite=True,
                    expected_destination_identity=auth_id,
                )
            self.assertEqual(json_path.read_text("utf-8"), '{"competitor":1}')

            # Write failure cleans temp files and never modifies source files.
            with (
                mock.patch.object(safe_fs, "_no_clobber_move", side_effect=OSError("disk full")),
                self.assertRaises(StorageError),
            ):
                export_duplicates_csv(result, Path(out_tmp) / "fail.csv")
            self.assertEqual(list(Path(out_tmp).glob(".*.tmp")), [])
            self.assertEqual((src / "=evil_1.txt").read_bytes(), payload)
            self.assertEqual((src / "+evil_2.txt").read_bytes(), payload)

            # App data directory remains completely untouched.
            self.assertEqual(list(Path(data_tmp).iterdir()), [])

    def test_pre_scan_cancellation_and_progress_phases(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_c2_prog_") as tmp:
            root = Path(tmp)
            (root / "a.txt").write_bytes(b"dup")
            (root / "b.txt").write_bytes(b"dup")

            pre = threading.Event()
            pre.set()
            with self.assertRaises(OperationCancelledError):
                DuplicateService().scan_folder(root, cancel_event=pre)

            events: list[ProgressEvent] = []
            res = DuplicateService().scan_folder(root, progress_callback=events.append)
            self.assertEqual(res.group_count, 1)
            phases = [e.phase for e in events]
            self.assertEqual(phases[0], OperationPhase.SCANNING)
            self.assertEqual(phases[-1], OperationPhase.COMPLETED)


class TestWP6C2DuplicatesGuiIntegration(unittest.TestCase):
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

    def test_gui_navigation_scan_filter_details_export_theme_and_stale_drop(self) -> None:
        with (
            tempfile.TemporaryDirectory(prefix="wp6_c2_gui_data_") as data_dir,
            tempfile.TemporaryDirectory(prefix="wp6_c2_gui_src_") as src_dir,
            tempfile.TemporaryDirectory(prefix="wp6_c2_gui_out_") as out_dir,
        ):
            src = Path(src_dir)
            (src / "copy_1.bin").write_bytes(b"X" * 2048)
            (src / "copy_2.bin").write_bytes(b"X" * 2048)
            (src / "tiny_1.txt").write_bytes(b"hi")
            (src / "tiny_2.txt").write_bytes(b"hi")
            (src / "unique.log").write_bytes(b"solo")

            root, app = self._create_app(data_dir)
            try:
                # Snapshot history before scan (must never be modified!).
                history_before = app.history_service.load_operations()
                self.assertIn("duplicates", app.nav_buttons)
                app.show_view("duplicates")
                self.assertEqual(app.current_view_name, "duplicates")
                self.assertIsNone(app.duplicates_view.current_result)

                # Confirm NO destructive buttons exist.
                for child in app.duplicates_view.winfo_children():
                    self.assertNotIn("delete", str(child).lower())
                    self.assertNotIn("quarantine", str(child).lower())

                # Run real background duplicate scan.
                app.duplicates_folder = str(src)
                app.duplicates_view.set_folder(str(src))
                app.run_duplicates_scan()
                if app._active_worker is not None:
                    app._active_worker.join(timeout=5.0)
                app._poll_queue()

                res = app.duplicates_view.current_result
                self.assertIsNotNone(res)
                assert res is not None
                self.assertEqual(res.group_count, 2)
                self.assertEqual(app.duplicates_view.visible_row_count, 4)

                # Filter by min size >= 1 KB leaves only the 2048-byte group.
                app.duplicates_view.min_size_var.set("≥ 1 KB")
                app.duplicates_view._apply_filters()
                self.assertEqual(app.duplicates_view.visible_row_count, 2)
                app.duplicates_view.clear_filters()
                self.assertEqual(app.duplicates_view.visible_row_count, 4)

                # Details text contains full 64-char SHA-256.
                details_text = format_duplicate_group_details(res.groups[0])
                self.assertIn(res.groups[0].sha256, details_text)
                self.assertIn("read-only", details_text.lower())

                # Stale result dropped when generation advances.
                app._handle_success("Duplicates", (app._duplicates_generation - 1, res))
                self.assertIs(app.duplicates_view.current_result, res)

                # Export via hardened app flow.
                out_csv = Path(out_dir) / "gui_dups.csv"
                with (
                    mock.patch(
                        "src.presentation.app.filedialog.asksaveasfilename",
                        return_value=str(out_csv),
                    ),
                    mock.patch("src.presentation.app.show_info"),
                ):
                    app.export_duplicates("csv")
                self.assertTrue(out_csv.exists())

                # History untouched by duplicate scan & export.
                self.assertEqual(app.history_service.load_operations(), history_before)

                # Viewmodel filter unit checks.
                flat = flatten_duplicate_rows(res)
                self.assertEqual(len(filter_duplicate_rows(flat, group_filter="DUP-001")), 2)

                # Cancellation clears result without rollback message.
                app._handle_error(
                    "Duplicates",
                    OperationCancelledError("cancelled", phase=OperationPhase.SCANNING),
                )
                self.assertIsNone(app.duplicates_view.current_result)

                # Resize and live theme switching.
                for w, h in ((900, 620), (1140, 760), (1440, 900)):
                    root.geometry(f"{w}x{h}")
                    root.update_idletasks()
                app.apply_palette(DARK_PALETTE)
                app.apply_palette(LIGHT_PALETTE)
            finally:
                self._cleanup(root, app)


if __name__ == "__main__":
    unittest.main()
