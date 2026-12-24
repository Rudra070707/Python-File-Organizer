"""WP6-B4 tests: Preview & History search, filtering, sorting, Undo safety, and CSV/JSON export."""

from __future__ import annotations

import csv
import io
import json
import tempfile
import threading
import tkinter as tk
import unittest
from pathlib import Path
from unittest import mock

from src.core import safe_fs
from src.core.models import (
    FileItem,
    FolderIdentity,
    OrganizationPlan,
    PlanEntry,
    PlanStatus,
    SourceIdentity,
)
from src.infrastructure.storage import StorageError
from src.presentation.app import FileOrganizerV2App, build_startup_context
from src.presentation.theme import DARK_PALETTE, LIGHT_PALETTE
from src.presentation.viewmodels import (
    filter_and_sort_history_items,
    filter_and_sort_preview_items,
    format_plan_rows,
)
from src.services.export_service import (
    EXPORT_FORMAT,
    EXPORT_SCHEMA_VERSION,
    HISTORY_CSV_HEADERS,
    PREVIEW_CSV_HEADERS,
    ExportOverwriteError,
    atomic_write_export,
    build_history_export_snapshot,
    build_preview_export_snapshot,
    capture_export_target_identity,
    export_history_csv,
    export_history_json,
    export_preview_csv,
    export_preview_json,
    render_history_csv,
    render_json_export,
    render_preview_csv,
    sanitize_csv_cell,
)
from src.services.history_service import (
    HistoryOperationStatus,
    MovedFileRecord,
    OperationRecord,
    UndoResult,
    UndoStatus,
)


def _sample_plan(root: Path) -> OrganizationPlan:
    entries = (
        PlanEntry(
            source=root / "zebra_report.pdf",
            destination=root / "Documents" / "zebra_report.pdf",
            category="Documents",
            status=PlanStatus.READY,
            size_bytes=500,
            matched_rule_name="Reports Rule",
            matched_rule_type="filename_contains",
            matched_rule_priority=10,
            match_reason="Matched custom rule 'Reports Rule'.",
            match_outcome="custom_include",
        ),
        PlanEntry(
            source=root / "Alpha_backup.tar.gz",
            destination=root / "Archives" / "Alpha_backup.tar.gz",
            category="Archives",
            status=PlanStatus.READY,
            size_bytes=2048,
            match_reason="Default extension rule (.tar.gz).",
            match_outcome="default_category",
        ),
        PlanEntry(
            source=root / "temp_file.tmp",
            destination=None,
            category="Others",
            status=PlanStatus.SKIPPED,
            size_bytes=120,
            matched_rule_name="Exclude Temp",
            matched_rule_type="filename_glob",
            matched_rule_priority=5,
            reason="Excluded by rule 'Exclude Temp'.",
            match_reason="Excluded by rule 'Exclude Temp'.",
            match_outcome="excluded",
        ),
        PlanEntry(
            source=root / "dup_photo.jpg",
            destination=root / "Images" / "dup_photo_1.jpg",
            category="Images",
            status=PlanStatus.RENAMED,
            size_bytes=1024,
            original_destination=root / "Images" / "dup_photo.jpg",
            collision=True,
            reason="Destination exists; planned safe rename to dup_photo_1.jpg.",
            match_reason="Default extension rule (.jpg).",
            match_outcome="default_category",
        ),
        PlanEntry(
            source=root / "conflict_item.txt",
            destination=None,
            category="Others",
            status=PlanStatus.SKIPPED,
            size_bytes=None,
            reason="Conflicting custom rules at priority 10.",
            match_reason="Conflicting custom rules at priority 10.",
            match_outcome="conflict",
        ),
        PlanEntry(
            source=root / "bad_item.bin",
            destination=None,
            category="Others",
            status=PlanStatus.INVALID,
            size_bytes=50,
            reason="Source entry is not a safe regular file.",
        ),
        PlanEntry(
            source=root / "skipped_dup.csv",
            destination=None,
            category="Documents",
            status=PlanStatus.SKIPPED,
            size_bytes=300,
            original_destination=root / "Documents" / "skipped_dup.csv",
            reason="Destination exists; skipped by duplicate policy.",
            match_reason="Default extension rule (.csv).",
            match_outcome="default_category",
        ),
    )
    return OrganizationPlan(
        root=root,
        scanned_files=(),
        entries=entries,
    )


def _sample_history() -> tuple[OperationRecord, ...]:
    sid = SourceIdentity(dev=1, ino=101, size_bytes=10, mtime_ns=1000)
    fid = FolderIdentity(dev=1, ino=10)
    return (
        OperationRecord(
            operation_id="op_alpha_001",
            timestamp="2026-12-01T09:00:00+00:00",
            root_folder=r"C:\Sample\WorkDocs",
            root_identity=fid,
            status=HistoryOperationStatus.COMPLETED,
            moves=(
                MovedFileRecord(
                    source=r"C:\Sample\WorkDocs\a.pdf",
                    destination=r"C:\Sample\WorkDocs\Documents\a.pdf",
                    category="Documents",
                    destination_identity=sid,
                ),
            ),
            undo_status=UndoStatus.NOT_UNDONE,
        ),
        OperationRecord(
            operation_id="op_beta_002",
            timestamp="2026-12-03T14:30:00+00:00",
            root_folder=r"C:\Sample\MediaFolder",
            root_identity=fid,
            status=HistoryOperationStatus.FAILED,
            moves=(),
            failed_message="Permission denied on locked file",
            undo_status=UndoStatus.NOT_UNDOABLE,
        ),
        OperationRecord(
            operation_id="op_gamma_003",
            timestamp="2026-12-02T11:15:00+00:00",
            root_folder=r"C:\Sample\ArchiveBox",
            root_identity=fid,
            status=HistoryOperationStatus.COMPLETED,
            moves=tuple(
                MovedFileRecord(
                    source=rf"C:\Sample\ArchiveBox\f{i}.zip",
                    destination=rf"C:\Sample\ArchiveBox\Archives\f{i}.zip",
                    category="Archives",
                    destination_identity=sid,
                    undone=True,
                )
                for i in range(10)
            ),
            undo_status=UndoStatus.UNDONE,
        ),
        OperationRecord(
            operation_id="op_delta_004",
            timestamp="2026-12-04T08:45:00+00:00",
            root_folder=r"C:\Sample\Downloads",
            root_identity=fid,
            status=HistoryOperationStatus.CANCELLED,
            moves=tuple(
                MovedFileRecord(
                    source=rf"C:\Sample\Downloads\d{i}.jpg",
                    destination=rf"C:\Sample\Downloads\Images\d{i}.jpg",
                    category="Images",
                    destination_identity=sid,
                )
                for i in range(2)
            ),
            rolled_back_count=2,
            failed_message="Cancelled by user",
            undo_status=UndoStatus.NOT_UNDOABLE,
        ),
    )


class TestWP6B4PreviewQueryAndSort(unittest.TestCase):
    def test_search_filter_sort_preserve_original_plan(self) -> None:
        root = Path(r"C:\SampleRoot")
        plan = _sample_plan(root)
        original_order = [e.source.name for e in plan.entries]
        rows = format_plan_rows(plan)
        items = tuple(
            (f"e{i}", r, e) for i, (r, e) in enumerate(zip(rows, plan.entries, strict=True))
        )

        # Search across filename, extension, category, rule name, explanation, status.
        self.assertEqual(
            [
                e.source.name
                for _, _, e in filter_and_sort_preview_items(items, search_query="ZEBRA")
            ],
            ["zebra_report.pdf"],
        )
        self.assertEqual(
            [
                e.source.name
                for _, _, e in filter_and_sort_preview_items(items, search_query=".tar.gz")
            ],
            ["Alpha_backup.tar.gz"],
        )
        self.assertEqual(
            [
                e.source.name
                for _, _, e in filter_and_sort_preview_items(items, search_query="reports rule")
            ],
            ["zebra_report.pdf"],
        )
        self.assertEqual(
            [
                e.source.name
                for _, _, e in filter_and_sort_preview_items(items, search_query="safe rename")
            ],
            ["dup_photo.jpg"],
        )

        # Status + category combined filters.
        self.assertEqual(
            [
                e.source.name
                for _, _, e in filter_and_sort_preview_items(
                    items, status_filter="ready", category_filter="Documents"
                )
            ],
            ["zebra_report.pdf"],
        )
        self.assertEqual(
            [
                e.source.name
                for _, _, e in filter_and_sort_preview_items(items, status_filter="excluded")
            ],
            ["temp_file.tmp"],
        )
        self.assertEqual(
            [
                e.source.name
                for _, _, e in filter_and_sort_preview_items(items, status_filter="conflict")
            ],
            ["conflict_item.txt"],
        )
        self.assertEqual(
            [
                e.source.name
                for _, _, e in filter_and_sort_preview_items(items, status_filter="invalid")
            ],
            ["bad_item.bin"],
        )
        self.assertEqual(
            [
                e.source.name
                for _, _, e in filter_and_sort_preview_items(items, status_filter="renamed")
            ],
            ["dup_photo.jpg"],
        )
        self.assertEqual(
            len(filter_and_sort_preview_items(items, status_filter="skipped")),
            3,
        )
        self.assertEqual(
            filter_and_sort_preview_items(items, search_query="no-such-file"),
            (),
        )

        # Numeric size sort puts None strictly last in both directions.
        asc = [
            e.source.name for _, _, e in filter_and_sort_preview_items(items, sort_column="size")
        ]
        desc = [
            e.source.name
            for _, _, e in filter_and_sort_preview_items(
                items, sort_column="size", sort_descending=True
            )
        ]
        self.assertEqual(asc[0], "bad_item.bin")
        self.assertEqual(asc[-1], "conflict_item.txt")
        self.assertEqual(desc[0], "Alpha_backup.tar.gz")
        self.assertEqual(desc[-1], "conflict_item.txt")

        # Case-insensitive filename sort.
        names_asc = [
            e.source.name for _, _, e in filter_and_sort_preview_items(items, sort_column="file")
        ]
        self.assertEqual(names_asc[0], "Alpha_backup.tar.gz")
        self.assertEqual(names_asc[-1], "zebra_report.pdf")

        # Original plan order strictly unchanged.
        self.assertEqual([e.source.name for e in plan.entries], original_order)

    def test_stable_sorting_preserves_tie_order(self) -> None:
        root = Path(r"C:\Tie")
        e1 = PlanEntry(
            source=root / "first.txt",
            destination=root / "Documents" / "first.txt",
            category="Documents",
            status=PlanStatus.READY,
            size_bytes=100,
        )
        e2 = PlanEntry(
            source=root / "second.txt",
            destination=root / "Documents" / "second.txt",
            category="Documents",
            status=PlanStatus.READY,
            size_bytes=100,
        )
        plan = OrganizationPlan(root=root, scanned_files=(), entries=(e1, e2))
        rows = format_plan_rows(plan)
        items = tuple(
            (f"e{i}", r, e) for i, (r, e) in enumerate(zip(rows, plan.entries, strict=True))
        )
        sorted_items = filter_and_sort_preview_items(items, sort_column="size")
        self.assertEqual([e.source.name for _, _, e in sorted_items], ["first.txt", "second.txt"])


class TestWP6B4HistoryQueryAndSort(unittest.TestCase):
    def test_search_filter_sort_preserve_operation_ids(self) -> None:
        records = _sample_history()

        # Search by ID, folder, status, timestamp, file count, error text.
        self.assertEqual(
            [
                r.operation_id
                for _, r in filter_and_sort_history_items(
                    records, platform_undo_supported=True, search_query="beta_002"
                )
            ],
            ["op_beta_002"],
        )
        self.assertEqual(
            [
                r.operation_id
                for _, r in filter_and_sort_history_items(
                    records, platform_undo_supported=True, search_query="locked file"
                )
            ],
            ["op_beta_002"],
        )
        self.assertEqual(
            [
                r.operation_id
                for _, r in filter_and_sort_history_items(
                    records, platform_undo_supported=True, search_query="archivebox"
                )
            ],
            ["op_gamma_003"],
        )

        # Status & Undo filters.
        self.assertEqual(
            [
                r.operation_id
                for _, r in filter_and_sort_history_items(
                    records, platform_undo_supported=True, status_filter="undoable"
                )
            ],
            ["op_alpha_001"],
        )
        self.assertEqual(
            filter_and_sort_history_items(
                records, platform_undo_supported=False, status_filter="undoable"
            ),
            (),
        )
        self.assertEqual(
            [
                r.operation_id
                for _, r in filter_and_sort_history_items(
                    records, platform_undo_supported=True, status_filter="undone"
                )
            ],
            ["op_gamma_003"],
        )
        self.assertEqual(
            [
                r.operation_id
                for _, r in filter_and_sort_history_items(
                    records, platform_undo_supported=True, status_filter="cancelled"
                )
            ],
            ["op_delta_004"],
        )
        self.assertEqual(
            [
                r.operation_id
                for _, r in filter_and_sort_history_items(
                    records, platform_undo_supported=True, status_filter="failed"
                )
            ],
            ["op_beta_002"],
        )

        # Numeric sort by moved count (10 MUST sort after 2, not before!).
        moved_asc = [
            r.operation_id
            for _, r in filter_and_sort_history_items(
                records, platform_undo_supported=True, sort_column="moved"
            )
        ]
        self.assertEqual(moved_asc, ["op_beta_002", "op_alpha_001", "op_delta_004", "op_gamma_003"])
        moved_desc = [
            r.operation_id
            for _, r in filter_and_sort_history_items(
                records, platform_undo_supported=True, sort_column="moved", sort_descending=True
            )
        ]
        self.assertEqual(
            moved_desc, ["op_gamma_003", "op_delta_004", "op_alpha_001", "op_beta_002"]
        )

        # Timestamp sort ascending/descending.
        ts_asc = [
            r.operation_id
            for _, r in filter_and_sort_history_items(
                records, platform_undo_supported=True, sort_column="timestamp"
            )
        ]
        self.assertEqual(ts_asc, ["op_alpha_001", "op_gamma_003", "op_beta_002", "op_delta_004"])


class TestWP6B4ExportServiceAndSafety(unittest.TestCase):
    def test_csv_formula_injection_unicode_quotes_newlines_and_bom(self) -> None:
        self.assertEqual(sanitize_csv_cell("=HYPERLINK('http://x')"), "'=HYPERLINK('http://x')")
        self.assertEqual(sanitize_csv_cell("+SUM(A1:A2)"), "'+SUM(A1:A2)")
        self.assertEqual(sanitize_csv_cell("@malicious"), "'@malicious")
        self.assertEqual(sanitize_csv_cell("-1+1"), "'-1+1")
        self.assertEqual(sanitize_csv_cell("  =cmd"), "'  =cmd")
        self.assertEqual(sanitize_csv_cell("invoice-2026.pdf"), "invoice-2026.pdf")
        self.assertEqual(sanitize_csv_cell(None), "")

        root = Path(r"C:\Export")
        tricky = (
            PlanEntry(
                source=root / '=HYPERLINK("x").txt',
                destination=root / "Documents" / 'safe, "quoted"\nname.txt',
                category="Documents",
                status=PlanStatus.READY,
                size_bytes=42,
                matched_rule_name="+SUM(1,2)",
                match_reason="Café résumé @malicious",
            ),
            PlanEntry(
                source=root / "-1+1.csv",
                destination=None,
                category="Others",
                status=PlanStatus.SKIPPED,
                size_bytes=None,
                reason="Skipped reason",
            ),
        )
        snap = build_preview_export_snapshot(tricky)
        csv_text = render_preview_csv(snap)
        parsed = list(csv.reader(io.StringIO(csv_text, newline="")))
        self.assertEqual(tuple(parsed[0]), PREVIEW_CSV_HEADERS)
        self.assertEqual(len(parsed), 3)
        self.assertTrue(parsed[1][0].startswith("'="))
        self.assertIn('safe, "quoted"\nname.txt', parsed[1][3])
        self.assertEqual(parsed[1][6], "'+SUM(1,2)")
        self.assertIn("Café résumé", parsed[1][11])
        self.assertTrue(parsed[2][0].startswith("'-1+1"))
        self.assertEqual(parsed[2][5], "")  # missing size_bytes

        # File write includes UTF-8 BOM.
        with tempfile.TemporaryDirectory(prefix="wp6_b4_csv_") as tmp:
            out = Path(tmp) / "preview.csv"
            res = export_preview_csv(snap, out)
            self.assertEqual(res.record_count, 2)
            raw = out.read_bytes()
            self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))

            # History CSV round-trip.
            hist_snap = build_history_export_snapshot(
                _sample_history()[:2], platform_undo_supported=True
            )
            hout = Path(tmp) / "history.csv"
            hres = export_history_csv(hist_snap, hout)
            self.assertEqual(hres.record_count, 2)
            hparsed = list(csv.reader(io.StringIO(render_history_csv(hist_snap), newline="")))
            self.assertEqual(tuple(hparsed[0]), HISTORY_CSV_HEADERS)
            self.assertEqual(len(hparsed), 3)

    def test_json_export_schema_unicode_and_atomic_safety(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_b4_json_") as tmp:
            out_dir = Path(tmp)
            root = out_dir / "src"
            plan = _sample_plan(root)
            snap = build_preview_export_snapshot(plan.entries[:2])
            p_out = out_dir / "preview.json"
            res = export_preview_json(snap, p_out)
            self.assertEqual(res.record_count, 2)
            data = json.loads(p_out.read_text("utf-8"))
            self.assertEqual(data["format"], EXPORT_FORMAT)
            self.assertEqual(data["schema_version"], EXPORT_SCHEMA_VERSION)
            self.assertEqual(data["export_type"], "preview")
            self.assertEqual(data["record_count"], 2)
            self.assertEqual(len(data["records"]), 2)
            self.assertIn("exported_at", data)

            h_snap = build_history_export_snapshot(
                _sample_history()[:1], platform_undo_supported=True
            )
            h_out = out_dir / "history.json"
            export_history_json(h_snap, h_out)
            h_data = json.loads(h_out.read_text("utf-8"))
            self.assertEqual(h_data["export_type"], "history")
            self.assertEqual(h_data["record_count"], 1)

            # Unicode preserved without \u escaping.
            uni = render_json_export(
                "preview",
                build_preview_export_snapshot(
                    [
                        PlanEntry(
                            source=root / "résumé_日本語.pdf",
                            destination=None,
                            category="Documents",
                            status=PlanStatus.SKIPPED,
                            reason="test",
                        )
                    ]
                ),
            )
            self.assertIn("résumé_日本語.pdf", uni)

            # Overwrite refused by default preserves original file.
            p_out.write_text("KEEP_ME", encoding="utf-8")
            with self.assertRaises(FileExistsError):
                atomic_write_export(p_out, "NEW", encoding="utf-8", allow_overwrite=False)
            self.assertEqual(p_out.read_text("utf-8"), "KEEP_ME")

            # Injected commit failure restores destination untouched and cleans temp files.
            expected_id = capture_export_target_identity(p_out)
            real_move = safe_fs._no_clobber_move
            move_calls = 0

            def fail_commit(src: Path, dst: Path, *, expected_identity=None):
                nonlocal move_calls
                move_calls += 1
                if move_calls == 2:
                    raise OSError("disk full")
                return real_move(src, dst, expected_identity=expected_identity)

            with (
                mock.patch.object(safe_fs, "_no_clobber_move", side_effect=fail_commit),
                self.assertRaises(ExportOverwriteError) as ctx,
            ):
                atomic_write_export(
                    p_out,
                    "BROKEN",
                    encoding="utf-8",
                    allow_overwrite=True,
                    expected_destination_identity=expected_id,
                )
            self.assertTrue(ctx.exception.original_restored)
            self.assertIsNone(ctx.exception.backup_path)
            self.assertEqual(p_out.read_text("utf-8"), "KEEP_ME")
            self.assertEqual([p.name for p in out_dir.glob(".*.tmp")], [])
            self.assertEqual([p.name for p in out_dir.glob(".*.bak")], [])

            # Invalid path rejected.
            with self.assertRaises(StorageError):
                atomic_write_export(out_dir / "missing_dir" / "x.json", "{}", encoding="utf-8")


class TestWP6B4GuiIntegration(unittest.TestCase):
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

    def test_preview_and_history_gui_search_filter_sort_undo_and_export(self) -> None:
        with (
            tempfile.TemporaryDirectory(prefix="wp6_b4_gui_data_") as data_dir,
            tempfile.TemporaryDirectory(prefix="wp6_b4_gui_out_") as out_dir,
        ):
            root, app = self._create_app(data_dir)
            try:
                plan = _sample_plan(Path(out_dir) / "folder")
                app.current_plan = plan
                app.organize_view.show_plan(plan, dry_run=True)
                self.assertEqual(app.organize_view.visible_count, 7)

                # Filter + search + sort without rescanning or changing plan!
                app.organize_view.set_filter("ready")
                app.organize_view.set_category_filter("Documents")
                self.assertEqual(app.organize_view.visible_count, 1)
                self.assertEqual(
                    app.organize_view.visible_entries()[0].source.name, "zebra_report.pdf"
                )

                # Export ONLY visible filtered entry (1 of 7).
                export_json_path = Path(out_dir) / "filtered_preview.json"
                with (
                    mock.patch(
                        "src.presentation.app.filedialog.asksaveasfilename",
                        return_value=str(export_json_path),
                    ),
                    mock.patch("src.presentation.app.show_info"),
                ):
                    app.export_preview("json")
                parsed = json.loads(export_json_path.read_text("utf-8"))
                self.assertEqual(parsed["record_count"], 1)
                self.assertEqual(parsed["records"][0]["filename"], "zebra_report.pdf")

                # Cancel export creates no file.
                cancelled_path = Path(out_dir) / "never_created.csv"
                with mock.patch(
                    "src.presentation.app.filedialog.asksaveasfilename", return_value=""
                ):
                    app.export_preview("csv")
                self.assertFalse(cancelled_path.exists())

                # Overwrite decline leaves existing file untouched.
                existing_csv = Path(out_dir) / "keep.csv"
                existing_csv.write_text("OLD", encoding="utf-8")
                with (
                    mock.patch(
                        "src.presentation.app.filedialog.asksaveasfilename",
                        return_value=str(existing_csv),
                    ),
                    mock.patch("src.presentation.app.confirm_overwrite_export", return_value=False),
                ):
                    app.export_preview("csv")
                self.assertEqual(existing_csv.read_text("utf-8"), "OLD")

                # History: filtering & sorting MUST NOT reload disk or invoke recovery,
                # and Undo MUST target the true operation_id!
                records = _sample_history()
                app.history_view.show_records(records)
                app._history_cache = {r.operation_id: r for r in records}
                with (
                    mock.patch.object(app.history_service, "load_operations") as spy_load,
                    mock.patch.object(app.history_service, "recover_pending_undo") as spy_rec,
                ):
                    app.history_view.sort_by("moved", descending=True)
                    app.history_view.set_filter("undoable")
                    self.assertEqual(app.history_view.visible_count, 1)
                    self.assertEqual(
                        app.history_view.visible_records()[0].operation_id,
                        "op_alpha_001",
                    )
                    spy_load.assert_not_called()
                    spy_rec.assert_not_called()

                # Select filtered row and verify Undo targets op_alpha_001.
                kid = app.history_view.tree.get_children()[0]
                self.assertEqual(kid, "op_alpha_001")
                app.history_view.tree.selection_set(kid)
                app.history_view._sync_selection_buttons()
                self.assertEqual(app.history_view.selected_operation_id(), "op_alpha_001")
                captured_ids: list[str] = []
                with (
                    mock.patch("src.presentation.app.confirm_undo", return_value=True),
                    mock.patch("src.presentation.app.show_info"),
                    mock.patch("src.presentation.app.show_warning"),
                    mock.patch.object(
                        app.history_service,
                        "undo_operation",
                        side_effect=lambda op_id: (
                            captured_ids.append(op_id)
                            or UndoResult(
                                operation_id=op_id,
                                restored_files=(),
                                failed_files=(),
                                undo_status=UndoStatus.UNDONE,
                                history_persisted=True,
                            )
                        ),
                    ),
                ):
                    app.platform_undo_supported = True
                    app.run_undo(app.history_view.selected_operation_id() or "")
                    if app._active_worker is not None:
                        app._active_worker.join(timeout=5.0)
                    app._poll_queue()
                self.assertEqual(captured_ids, ["op_alpha_001"])

                # Sizes & themes smoke check.
                for w, h in ((900, 620), (1140, 760), (1440, 900)):
                    root.geometry(f"{w}x{h}")
                    root.update_idletasks()
                app.apply_palette(DARK_PALETTE)
                app.apply_palette(LIGHT_PALETTE)
            finally:
                self._cleanup(root, app)


class TestWP6B4C1ExtensionColumnAndExportSafety(unittest.TestCase):
    def test_extension_extraction_compound_extensionless_and_stable_sort(self) -> None:
        root = Path(r"C:\ExtSort")
        entries = (
            PlanEntry(
                source=root / "readme",
                destination=root / "Others" / "readme",
                category="Others",
                status=PlanStatus.READY,
                size_bytes=10,
            ),
            PlanEntry(
                source=root / "z_doc.PDF",
                destination=root / "Documents" / "z_doc.PDF",
                category="Documents",
                status=PlanStatus.READY,
                size_bytes=20,
            ),
            PlanEntry(
                source=root / "a_doc.pdf",
                destination=root / "Documents" / "a_doc.pdf",
                category="Documents",
                status=PlanStatus.READY,
                size_bytes=30,
            ),
            PlanEntry(
                source=root / "bundle.tar.gz",
                destination=root / "Archives" / "bundle.tar.gz",
                category="Archives",
                status=PlanStatus.READY,
                size_bytes=40,
            ),
            PlanEntry(
                source=root / "image.bmp",
                destination=root / "Images" / "image.bmp",
                category="Images",
                status=PlanStatus.READY,
                size_bytes=50,
            ),
        )
        plan = OrganizationPlan(
            root=root,
            scanned_files=tuple(
                FileItem(
                    path=e.source, name=e.source.name, category=e.category, size_bytes=e.size_bytes
                )
                for e in entries
            ),
            entries=entries,
        )
        original_order = [e.source.name for e in plan.entries]
        rows = format_plan_rows(plan)
        by_name = {r.source_name: r for r in rows}
        self.assertEqual(by_name["readme"].extension_display, "—")
        self.assertEqual(by_name["bundle.tar.gz"].extension_display, ".tar.gz")
        self.assertEqual(by_name["z_doc.PDF"].extension_display, ".pdf")

        items = tuple((f"e{i}", r, e) for i, (r, e) in enumerate(zip(rows, entries, strict=True)))
        asc = [e.source.name for _, _, e in filter_and_sort_preview_items(items, sort_column="ext")]
        # Case-insensitive alphabetical; ties preserve original order (z_doc.PDF before a_doc.pdf);
        # extensionless "readme" sorts strictly last in both directions!
        self.assertEqual(asc, ["image.bmp", "z_doc.PDF", "a_doc.pdf", "bundle.tar.gz", "readme"])
        desc = [
            e.source.name
            for _, _, e in filter_and_sort_preview_items(
                items, sort_column="ext", sort_descending=True
            )
        ]
        self.assertEqual(desc, ["bundle.tar.gz", "z_doc.PDF", "a_doc.pdf", "image.bmp", "readme"])
        # Plan and executor order untouched.
        self.assertEqual([e.source.name for e in plan.entries], original_order)

    def test_organize_view_visible_ext_column_and_heading_sort(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_b4_c1_gui_") as data_dir:
            try:
                root = tk.Tk()
            except tk.TclError as error:
                self.skipTest(f"Tk display unavailable: {error}")
            root.withdraw()
            ctx = build_startup_context(base_dir=data_dir)
            app = FileOrganizerV2App(root, ctx)
            try:
                cols = tuple(app.organize_view.tree["columns"])
                self.assertIn("ext", cols)
                self.assertIn("size", cols)
                sample_root = Path(data_dir) / "files"
                entries = (
                    PlanEntry(
                        source=sample_root / "README",
                        destination=sample_root / "Others" / "README",
                        category="Others",
                        status=PlanStatus.READY,
                        size_bytes=12,
                    ),
                    PlanEntry(
                        source=sample_root / "notes.txt",
                        destination=sample_root / "Documents" / "notes.txt",
                        category="Documents",
                        status=PlanStatus.READY,
                        size_bytes=24,
                    ),
                    PlanEntry(
                        source=sample_root / "backup.tar.gz",
                        destination=sample_root / "Archives" / "backup.tar.gz",
                        category="Archives",
                        status=PlanStatus.READY,
                        size_bytes=36,
                    ),
                )
                plan = OrganizationPlan(
                    root=sample_root,
                    scanned_files=tuple(
                        FileItem(
                            path=e.source,
                            name=e.source.name,
                            category=e.category,
                            size_bytes=e.size_bytes,
                        )
                        for e in entries
                    ),
                    entries=entries,
                )
                app.organize_view.show_plan(plan, dry_run=True)
                app.organize_view.sort_by("ext")
                order_asc = [e.source.name for e in app.organize_view.visible_entries()]
                self.assertEqual(order_asc, ["backup.tar.gz", "notes.txt", "README"])
                app.organize_view.sort_by("ext")
                order_desc = [e.source.name for e in app.organize_view.visible_entries()]
                self.assertEqual(order_desc, ["notes.txt", "backup.tar.gz", "README"])

                # Verify cell displays extension / "—" cleanly.
                vals = [
                    app.organize_view.tree.item(iid, "values")[1]
                    for iid in app.organize_view.tree.get_children()
                ]
                self.assertEqual(vals, [".txt", ".tar.gz", "—"])
            finally:
                try:
                    root.destroy()
                finally:
                    for h in list(app.logger.handlers):
                        app.logger.removeHandler(h)
                        h.close()

    def test_export_race_no_clobber_preserves_competing_file(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_b4_c1_race_") as tmp:
            out_dir = Path(tmp)
            target = out_dir / "race_export.csv"
            self.assertFalse(target.exists())

            entered_commit = threading.Event()
            competitor_done = threading.Event()
            orig_move = safe_fs._no_clobber_move

            def competitor() -> None:
                self.assertTrue(entered_commit.wait(timeout=5.0))
                target.write_text("COMPETITOR_DATA", encoding="utf-8")
                competitor_done.set()

            def gated_move(src: Path, dst: Path, *, expected_identity=None):
                entered_commit.set()
                self.assertTrue(competitor_done.wait(timeout=5.0))
                return orig_move(src, dst, expected_identity=expected_identity)

            comp_thread = threading.Thread(target=competitor)
            comp_thread.start()
            with (
                mock.patch.object(safe_fs, "_no_clobber_move", side_effect=gated_move),
                self.assertRaises(FileExistsError),
            ):
                atomic_write_export(target, "EXPORT_DATA", encoding="utf-8", allow_overwrite=False)
            comp_thread.join(timeout=5.0)
            self.assertFalse(comp_thread.is_alive())
            # Competing file created inside the race window MUST remain untouched!
            self.assertEqual(target.read_text("utf-8"), "COMPETITOR_DATA")
            self.assertEqual(list(out_dir.glob(".*.tmp")), [])

    def test_export_authorized_overwrite_symlinks_permissions_and_app_data_untouched(self) -> None:
        with (
            tempfile.TemporaryDirectory(prefix="wp6_b4_c1_safe_") as tmp,
            tempfile.TemporaryDirectory(prefix="wp6_b4_c1_data_") as data_dir,
        ):
            out_dir = Path(tmp)
            target = out_dir / "report.json"

            # 1. Initially absent destination succeeds.
            atomic_write_export(target, '{"v":1}', encoding="utf-8", allow_overwrite=False)
            self.assertEqual(target.read_text("utf-8"), '{"v":1}')

            # 2. Unauthorized overwrite fails before creating any temp file.
            with (
                mock.patch("src.services.export_service.tempfile.mkstemp") as spy_tmp,
                self.assertRaises(FileExistsError),
            ):
                atomic_write_export(target, '{"v":2}', encoding="utf-8", allow_overwrite=False)
                spy_tmp.assert_not_called()
            self.assertEqual(target.read_text("utf-8"), '{"v":1}')

            # 3. Authorized overwrite with captured identity replaces safely and leaves no temp/backup.
            target_id = capture_export_target_identity(target)
            atomic_write_export(
                target,
                '{"v":3}',
                encoding="utf-8",
                allow_overwrite=True,
                expected_destination_identity=target_id,
            )
            self.assertEqual(target.read_text("utf-8"), '{"v":3}')
            self.assertEqual(list(out_dir.glob(".*.tmp")), [])
            self.assertEqual(list(out_dir.glob(".*.bak")), [])

            # 4. Write failure preserves existing file and cleans temp file.
            target_id_v3 = capture_export_target_identity(target)
            with (
                mock.patch("src.services.export_service.os.fsync", side_effect=OSError("io error")),
                self.assertRaises(StorageError),
            ):
                atomic_write_export(
                    target,
                    '{"v":4}',
                    encoding="utf-8",
                    allow_overwrite=True,
                    expected_destination_identity=target_id_v3,
                )
            self.assertEqual(target.read_text("utf-8"), '{"v":3}')
            self.assertEqual(list(out_dir.glob(".*.tmp")), [])
            self.assertEqual(list(out_dir.glob(".*.bak")), [])

            # 5. Permission error surfaces cleanly as StorageError.
            with (
                mock.patch(
                    "src.services.export_service.tempfile.mkstemp",
                    side_effect=PermissionError("denied"),
                ),
                self.assertRaises(StorageError),
            ):
                atomic_write_export(out_dir / "denied.csv", "x", encoding="utf-8")

            # 6. Destination symlink/junction rejected (guarded via _is_link_or_junction).
            with (
                mock.patch.object(
                    safe_fs,
                    "_is_link_or_junction",
                    side_effect=lambda p: Path(p) == target,
                ),
                self.assertRaises(StorageError),
            ):
                atomic_write_export(
                    target,
                    '{"v":5}',
                    encoding="utf-8",
                    allow_overwrite=True,
                    expected_destination_identity=target_id_v3,
                )

            # 7. Parent symlink/junction rejected.
            with (
                mock.patch.object(
                    safe_fs,
                    "_is_link_or_junction",
                    side_effect=lambda p: Path(p) == out_dir,
                ),
                self.assertRaises(StorageError),
            ):
                atomic_write_export(target, '{"v":6}', encoding="utf-8", allow_overwrite=False)

            # 8. App data directory remains completely untouched by export operations.
            self.assertEqual(list(Path(data_dir).iterdir()), [])


if __name__ == "__main__":
    unittest.main()
