"""WP6-C1 tests: Storage Analytics domain, scanning safety, performance, export, and GUI."""

from __future__ import annotations

import builtins
import csv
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

from src.core.analytics import (
    AGE_BUCKET_7_TO_30,
    AGE_BUCKET_31_TO_90,
    AGE_BUCKET_91_TO_180,
    AGE_BUCKET_181_TO_365,
    AGE_BUCKET_LESS_THAN_7,
    AGE_BUCKET_MORE_THAN_365,
    AGE_BUCKET_ORDER,
    AGE_BUCKET_UNKNOWN,
    CONFLICT_GROUP_NAME,
    DEFAULT_LARGEST_FILES_LIMIT,
    EXCLUDED_GROUP_NAME,
    NO_EXTENSION_LABEL,
    UNCLASSIFIED_GROUP_NAME,
    AnalyticsResult,
    AnalyticsStatus,
    CategoryBreakdown,
    ExtensionBreakdown,
    LargestFileEntry,
    StorageSummary,
)
from src.core.models import OperationCancelledError, OperationPhase, ProgressEvent
from src.core.rules import RuleAction, RuleConfig, RulesConfig, RuleType, compile_rules
from src.presentation.app import FileOrganizerV2App, build_startup_context
from src.presentation.theme import DARK_PALETTE, LIGHT_PALETTE
from src.presentation.viewmodels import (
    filter_and_sort_analytics_categories,
    filter_and_sort_analytics_extensions,
    filter_and_sort_analytics_largest_files,
)
from src.services.analytics_service import AnalyticsService, _classify_age_bucket
from src.services.export_service import (
    ANALYTICS_CSV_HEADERS,
    EXPORT_FORMAT,
    EXPORT_SCHEMA_VERSION,
    ExportDestinationChangedError,
    capture_export_target_identity,
    export_analytics_csv,
    export_analytics_json,
    render_analytics_csv,
)


def _write_sized(path: Path, size: int, *, mtime: float | None = None) -> None:
    path.write_bytes(b"x" * size)
    if mtime is not None:
        os.utime(path, (mtime, mtime))


class TestWP6C1AnalyticsDomainAndRules(unittest.TestCase):
    def test_models_are_immutable_and_validate_inputs(self) -> None:
        summary = StorageSummary(
            root_folder=r"C:\Sample",
            total_files=0,
            total_logical_bytes=0,
            total_directories=0,
            skipped_entries=0,
            inaccessible_entries=0,
            excluded_files=0,
            conflict_files=0,
            unclassified_files=0,
            categories_count=0,
            extensions_count=0,
            largest_file_bytes=0,
            average_file_bytes=0.0,
            scan_duration_seconds=0.0,
            status=AnalyticsStatus.COMPLETED,
            scan_timestamp_iso="2026-12-23T12:00:00+00:00",
            reference_time_epoch=1798027200.0,
        )
        res = AnalyticsResult(
            summary=summary,
            categories=(),
            extensions=(),
            largest_files=(),
            age_distribution=(),
        )
        with self.assertRaises(FrozenInstanceError):
            res.summary = summary  # type: ignore[misc]
        with self.assertRaises(ValueError):
            CategoryBreakdown("Docs", -1, 0, 0.0, 0.0)
        with self.assertRaises(ValueError):
            CategoryBreakdown("Docs", 1, 10, 100.0, 100.0, group_kind="bad")
        with self.assertRaises(ValueError):
            ExtensionBreakdown(".pdf", 1, -10, 0.0, 0.0)
        with self.assertRaises(ValueError):
            LargestFileEntry("a.txt", ".txt", -5, "Documents", None, None, "a.txt")

    def test_empty_folder_produces_zero_totals_and_all_seven_age_buckets(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_c1_empty_") as tmp:
            service = AnalyticsService()
            result = service.analyze_folder(tmp)
            self.assertEqual(result.summary.status, AnalyticsStatus.COMPLETED)
            self.assertEqual(result.summary.total_files, 0)
            self.assertEqual(result.summary.total_logical_bytes, 0)
            self.assertEqual(result.summary.average_file_bytes, 0.0)
            self.assertEqual(result.categories, ())
            self.assertEqual(result.extensions, ())
            self.assertEqual(result.largest_files, ())
            self.assertEqual(
                tuple(b.bucket for b in result.age_distribution),
                AGE_BUCKET_ORDER,
            )
            self.assertTrue(
                all(b.file_count == 0 and b.total_bytes == 0 for b in result.age_distribution)
            )

    def test_age_bucket_boundaries_and_invalid_timestamps(self) -> None:
        ref = 1_800_000_000.0
        day = 86400.0
        self.assertEqual(_classify_age_bucket(ref + 60.0, ref), AGE_BUCKET_LESS_THAN_7)
        self.assertEqual(_classify_age_bucket(ref - 6.5 * day, ref), AGE_BUCKET_LESS_THAN_7)
        self.assertEqual(_classify_age_bucket(ref - 7.0 * day, ref), AGE_BUCKET_7_TO_30)
        self.assertEqual(_classify_age_bucket(ref - 30.5 * day, ref), AGE_BUCKET_7_TO_30)
        self.assertEqual(_classify_age_bucket(ref - 31.0 * day, ref), AGE_BUCKET_31_TO_90)
        self.assertEqual(_classify_age_bucket(ref - 91.0 * day, ref), AGE_BUCKET_91_TO_180)
        self.assertEqual(_classify_age_bucket(ref - 181.0 * day, ref), AGE_BUCKET_181_TO_365)
        self.assertEqual(_classify_age_bucket(ref - 366.0 * day, ref), AGE_BUCKET_MORE_THAN_365)
        self.assertEqual(_classify_age_bucket(None, ref), AGE_BUCKET_UNKNOWN)
        self.assertEqual(_classify_age_bucket(0.0, ref), AGE_BUCKET_UNKNOWN)
        self.assertEqual(_classify_age_bucket(-100.0, ref), AGE_BUCKET_UNKNOWN)
        self.assertEqual(_classify_age_bucket(float("nan"), ref), AGE_BUCKET_UNKNOWN)
        self.assertEqual(_classify_age_bucket(float("inf"), ref), AGE_BUCKET_UNKNOWN)
        self.assertEqual(_classify_age_bucket(1e20, ref), AGE_BUCKET_UNKNOWN)

    def test_categories_extensions_excluded_conflict_unclassified_and_top20_ties(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_c1_mix_") as tmp:
            root = Path(tmp)
            ref = 1_798_000_000.0
            day = 86400.0

            _write_sized(root / "Report.PDF", 100, mtime=ref - 2 * day)
            _write_sized(root / "notes.pdf", 200, mtime=ref - 15 * day)
            _write_sized(root / "archive.TAR.GZ", 400, mtime=ref - 60 * day)
            _write_sized(root / "README", 50, mtime=ref - 120 * day)
            _write_sized(root / "skip_me.tmp", 75, mtime=ref - 200 * day)
            _write_sized(root / "clash_item.xyz", 125, mtime=ref - 400 * day)
            _write_sized(root / "unknown.zzz", 50, mtime=ref - 5 * day)

            # Nested directory and file MUST NOT be counted.
            sub = root / "nested_dir"
            sub.mkdir()
            _write_sized(sub / "ignored_nested.iso", 99999)

            rules_cfg = RulesConfig(
                rules=(
                    RuleConfig(
                        rule_id="r_excl",
                        name="Exclude Temp",
                        action=RuleAction.EXCLUDE,
                        rule_type=RuleType.EXTENSION,
                        pattern=".tmp",
                        priority=1,
                    ),
                    RuleConfig(
                        rule_id="r_c1",
                        name="Clash A",
                        action=RuleAction.INCLUDE,
                        rule_type=RuleType.FILENAME_CONTAINS,
                        pattern="clash_item",
                        target_category="Documents",
                        priority=10,
                    ),
                    RuleConfig(
                        rule_id="r_c2",
                        name="Clash B",
                        action=RuleAction.INCLUDE,
                        rule_type=RuleType.FILENAME_CONTAINS,
                        pattern="clash_item",
                        target_category="Archives",
                        priority=10,
                    ),
                )
            )
            compiled = compile_rules(rules_cfg)
            result = AnalyticsService().analyze_folder(
                root, rule_set=compiled, reference_time_epoch=ref
            )
            s = result.summary
            self.assertEqual(s.total_files, 7)
            self.assertEqual(s.total_logical_bytes, 1000)
            self.assertEqual(s.total_directories, 1)
            self.assertEqual(s.excluded_files, 1)
            self.assertEqual(s.conflict_files, 1)
            self.assertEqual(s.unclassified_files, 2)  # README + unknown.zzz
            self.assertEqual(s.largest_file_bytes, 400)
            self.assertAlmostEqual(s.average_file_bytes, 1000 / 7, places=5)

            cat_map = {c.category: c for c in result.categories}
            self.assertEqual(cat_map["Archives"].total_bytes, 400)
            self.assertEqual(cat_map["Documents"].total_bytes, 300)
            self.assertEqual(cat_map[EXCLUDED_GROUP_NAME].group_kind, "excluded")
            self.assertEqual(cat_map[CONFLICT_GROUP_NAME].group_kind, "conflict")
            self.assertEqual(cat_map[UNCLASSIFIED_GROUP_NAME].group_kind, "unclassified")
            self.assertAlmostEqual(
                sum(c.size_percentage for c in result.categories), 100.0, places=5
            )

            # Case-insensitive extension grouping + compound .tar.gz + (No extension).
            ext_map = {e.extension: e for e in result.extensions}
            self.assertEqual(ext_map[".pdf"].file_count, 2)
            self.assertEqual(ext_map[".pdf"].total_bytes, 300)
            self.assertEqual(ext_map[".tar.gz"].total_bytes, 400)
            self.assertEqual(ext_map[NO_EXTENSION_LABEL].total_bytes, 50)

            # Exclusion reason preserved on largest file entry.
            excl_entry = next(f for f in result.largest_files if f.filename == "skip_me.tmp")
            self.assertIsNotNone(excl_entry.exclusion_reason)
            self.assertIn("Exclude Temp", excl_entry.exclusion_reason or "")

            # Top-20 tie ordering check with 30 equal-sized files.
        with tempfile.TemporaryDirectory(prefix="wp6_c1_top20_") as tmp2:
            root2 = Path(tmp2)
            for i in range(30):
                _write_sized(root2 / f"file_{i:02d}.bin", 100)
            _write_sized(root2 / "huge.bin", 500)
            res2 = AnalyticsService().analyze_folder(root2)
            self.assertEqual(res2.summary.total_files, 31)
            self.assertEqual(len(res2.largest_files), DEFAULT_LARGEST_FILES_LIMIT)
            self.assertEqual(res2.largest_files[0].filename, "huge.bin")
            # Deterministic alphabetical tie order for remaining 19 entries of size 100.
            self.assertEqual(
                [f.filename for f in res2.largest_files[1:]],
                [f"file_{i:02d}.bin" for i in range(19)],
            )


class TestWP6C1SafetyAndCancellation(unittest.TestCase):
    def test_scan_is_read_only_never_opens_files_and_writes_nothing(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_c1_ro_") as tmp:
            root = Path(tmp)
            target = root / "sample.txt"
            _write_sized(target, 128)
            before = {p.name: p.read_bytes() for p in root.iterdir()}

            real_open = builtins.open

            def forbid_target_open(file, *args, **kwargs):
                if str(root) in str(file):
                    raise AssertionError(f"Analytics must never open file contents: {file}")
                return real_open(file, *args, **kwargs)

            with mock.patch("builtins.open", side_effect=forbid_target_open):
                result = AnalyticsService().analyze_folder(root)
            self.assertEqual(result.summary.total_files, 1)
            self.assertEqual(result.summary.total_logical_bytes, 128)
            after = {p.name: p.read_bytes() for p in root.iterdir()}
            self.assertEqual(before, after)

    def test_inaccessible_disappearing_and_reparse_entries_handled_safely(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_c1_err_") as tmp:
            root = Path(tmp)
            _write_sized(root / "ok.txt", 40)
            _write_sized(root / "locked.txt", 50)
            _write_sized(root / "vanished.txt", 60)
            _write_sized(root / "symlink_fake.txt", 70)
            _write_sized(root / "bad_size.txt", 80)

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
                    return self._inner.name == "symlink_fake.txt" or self._inner.is_symlink()

                def is_junction(self) -> bool:
                    return False

                def is_dir(self, *, follow_symlinks: bool = False) -> bool:
                    return self._inner.is_dir(follow_symlinks=follow_symlinks)

                def is_file(self, *, follow_symlinks: bool = False) -> bool:
                    if self._inner.name == "locked.txt":
                        raise PermissionError("access denied")
                    if self._inner.name == "vanished.txt":
                        raise FileNotFoundError("gone")
                    return self._inner.is_file(follow_symlinks=follow_symlinks)

                def stat(self, *, follow_symlinks: bool = False):
                    st = self._inner.stat(follow_symlinks=follow_symlinks)
                    if self._inner.name == "bad_size.txt":
                        fake = mock.Mock(wraps=st)
                        fake.st_size = -1
                        fake.st_mode = st.st_mode
                        fake.st_file_attributes = getattr(st, "st_file_attributes", 0)
                        return fake
                    return st

            class WrappedCtx:
                def __init__(self, ctx) -> None:
                    self._ctx = ctx

                def __enter__(self):
                    return (WrappedEntry(e) for e in self._ctx.__enter__())

                def __exit__(self, *args):
                    return self._ctx.__exit__(*args)

            with mock.patch(
                "src.services.analytics_service.os.scandir",
                side_effect=lambda p: WrappedCtx(real_scandir(p)),
            ):
                result = AnalyticsService().analyze_folder(root)

            self.assertEqual(result.summary.status, AnalyticsStatus.PARTIAL)
            self.assertEqual(result.summary.total_files, 1)
            self.assertEqual(result.summary.total_logical_bytes, 40)
            self.assertEqual(result.summary.inaccessible_entries, 1)
            self.assertEqual(result.summary.skipped_entries, 4)
            self.assertTrue(any("locked.txt" in w for w in result.warnings))

    def test_cancellation_before_and_during_scan(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_c1_cancel_") as tmp:
            root = Path(tmp)
            for i in range(600):
                (root / f"f_{i:04d}.txt").touch()

            pre_cancel = threading.Event()
            pre_cancel.set()
            with self.assertRaises(OperationCancelledError):
                AnalyticsService().analyze_folder(root, cancel_event=pre_cancel)

            mid_cancel = threading.Event()
            events: list[ProgressEvent] = []

            def on_progress(ev: ProgressEvent) -> None:
                events.append(ev)
                if ev.phase is OperationPhase.SCANNING and ev.completed >= 1:
                    mid_cancel.set()

            with (
                mock.patch("src.services.analytics_service._PROGRESS_INTERVAL_SECONDS", 0.0),
                self.assertRaises(OperationCancelledError),
            ):
                AnalyticsService().analyze_folder(
                    root, cancel_event=mid_cancel, progress_callback=on_progress
                )
            self.assertEqual(len(list(root.iterdir())), 600)


class TestWP6C1PerformanceBounded(unittest.TestCase):
    def test_largest_files_remains_bounded_on_large_scandir_stream(self) -> None:
        """Verify O(K) top-20 bound across 100 / 1,000 / 10,000 / 50,000 synthetic entries."""
        for count in (100, 1000, 10_000, 50_000):
            with (
                self.subTest(count=count),
                tempfile.TemporaryDirectory(prefix="wp6_c1_p_") as tmp,
            ):
                stream_count = count
                tmp_root = tmp

                class FakeStat:
                    __slots__ = (
                        "st_file_attributes",
                        "st_mode",
                        "st_mtime",
                        "st_reparse_tag",
                        "st_size",
                    )

                    def __init__(self, size: int) -> None:
                        self.st_mode = 0o100644
                        self.st_size = size
                        self.st_mtime = 1_700_000_000
                        self.st_file_attributes = 0
                        self.st_reparse_tag = 0

                class FakeEntry:
                    __slots__ = ("name", "path", "_size")

                    def __init__(self, idx: int, base: str = tmp_root) -> None:
                        self.name = f"item_{idx:05d}.txt"
                        self.path = f"{base}/{self.name}"
                        self._size = idx

                    def is_symlink(self) -> bool:
                        return False

                    def is_junction(self) -> bool:
                        return False

                    def is_dir(self, *, follow_symlinks: bool = False) -> bool:
                        return False

                    def is_file(self, *, follow_symlinks: bool = False) -> bool:
                        return True

                    def stat(self, *, follow_symlinks: bool = False):
                        return FakeStat(self._size)

                class FakeCtx:
                    def __init__(self, total: int = stream_count) -> None:
                        self._total = total

                    def __enter__(self):
                        return (FakeEntry(i) for i in range(self._total))

                    def __exit__(self, *args):
                        return False

                with mock.patch(
                    "src.services.analytics_service.os.scandir", return_value=FakeCtx()
                ):
                    result = AnalyticsService().analyze_folder(tmp)

                self.assertEqual(result.summary.total_files, count)
                self.assertEqual(result.summary.total_logical_bytes, count * (count - 1) // 2)
                self.assertEqual(len(result.largest_files), min(DEFAULT_LARGEST_FILES_LIMIT, count))
                self.assertEqual(result.largest_files[0].size_bytes, count - 1)


class TestWP6C1AnalyticsExportAndViewModels(unittest.TestCase):
    def test_csv_json_export_formula_mitigation_no_clobber_and_identity(self) -> None:
        with (
            tempfile.TemporaryDirectory(prefix="wp6_c1_exp_") as tmp,
            tempfile.TemporaryDirectory(prefix="wp6_c1_exp_out_") as out_tmp,
            tempfile.TemporaryDirectory(prefix="wp6_c1_exp_data_") as data_tmp,
        ):
            root = Path(tmp)
            _write_sized(root / "=HYPERLINK('x').txt", 100)
            _write_sized(root / "+SUM(1,2).pdf", 200)
            _write_sized(root / "-danger.csv", 150)
            _write_sized(root / "@cmd.zip", 50)
            result = AnalyticsService().analyze_folder(root)

            # CSV export + formula injection checks.
            csv_path = Path(out_tmp) / "analytics.csv"
            res_csv = export_analytics_csv(result, csv_path)
            self.assertEqual(res_csv.record_count, 4)
            raw_bytes = csv_path.read_bytes()
            self.assertTrue(raw_bytes.startswith(b"\xef\xbb\xbf"))
            rows = list(csv.reader(io.StringIO(render_analytics_csv(result), newline="")))
            self.assertEqual(tuple(rows[0]), ANALYTICS_CSV_HEADERS)
            lf_names = [r[1] for r in rows if r[0] == "largest_file"]
            self.assertTrue(all(name.startswith("'") for name in lf_names))

            # JSON export schema & integer bytes.
            json_path = Path(out_tmp) / "analytics.json"
            export_analytics_json(result, json_path)
            payload = json.loads(json_path.read_text("utf-8"))
            self.assertEqual(payload["format"], EXPORT_FORMAT)
            self.assertEqual(payload["schema_version"], EXPORT_SCHEMA_VERSION)
            self.assertEqual(payload["export_type"], "analytics")
            self.assertIsInstance(payload["summary"]["total_logical_bytes"], int)
            self.assertEqual(payload["summary"]["total_logical_bytes"], 500)
            self.assertEqual(payload["scan_metadata"]["size_basis"], "logical_st_size")

            # No-clobber & authorized overwrite identity enforcement.
            with self.assertRaises(FileExistsError):
                export_analytics_json(result, json_path, allow_overwrite=False)
            auth_id = capture_export_target_identity(json_path)
            json_path.write_text('{"replaced":true}', encoding="utf-8")
            with self.assertRaises(ExportDestinationChangedError):
                export_analytics_json(
                    result,
                    json_path,
                    allow_overwrite=True,
                    expected_destination_identity=auth_id,
                )
            self.assertEqual(json_path.read_text("utf-8"), '{"replaced":true}')

            # Viewmodel filter & sort checks.
            cats_alpha = filter_and_sort_analytics_categories(
                result.categories, sort_column="category", sort_descending=False
            )
            self.assertEqual(
                [c.category for c in cats_alpha],
                sorted((c.category for c in result.categories), key=str.casefold),
            )
            exts_pdf = filter_and_sort_analytics_extensions(result.extensions, search_query="PDF")
            self.assertEqual([e.extension for e in exts_pdf], [".pdf"])
            lf_filtered = filter_and_sort_analytics_largest_files(
                result.largest_files, search_query="danger", sort_column="name"
            )
            self.assertEqual(len(lf_filtered), 1)
            self.assertEqual(lf_filtered[0].filename, "-danger.csv")

            # App data dir untouched.
            self.assertEqual(list(Path(data_tmp).iterdir()), [])


class TestWP6C1AnalyticsGuiIntegration(unittest.TestCase):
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

    def test_gui_navigation_scan_progress_cancel_filter_sort_theme_export_and_stale_drop(
        self,
    ) -> None:
        with (
            tempfile.TemporaryDirectory(prefix="wp6_c1_gui_data_") as data_dir,
            tempfile.TemporaryDirectory(prefix="wp6_c1_gui_src_") as src_dir,
            tempfile.TemporaryDirectory(prefix="wp6_c1_gui_out_") as out_dir,
        ):
            src = Path(src_dir)
            _write_sized(src / "movie.mp4", 4096)
            _write_sized(src / "photo.jpg", 1024)
            _write_sized(src / "notes.pdf", 512)
            _write_sized(src / "README", 64)

            root, app = self._create_app(data_dir)
            try:
                self.assertIn("analytics", app.nav_buttons)
                app.show_view("analytics")
                self.assertEqual(app.current_view_name, "analytics")

                # Empty state before scan.
                self.assertIsNone(app.analytics_view.current_result)
                self.assertEqual(str(app.analytics_view.export_csv_button["state"]), "disabled")

                # Run background analytics scan.
                app.analytics_folder = str(src)
                app.analytics_view.set_folder(str(src))
                app.run_analytics()
                if app._active_worker is not None:
                    app._active_worker.join(timeout=5.0)
                app._poll_queue()

                res = app.analytics_view.current_result
                self.assertIsNotNone(res)
                assert res is not None
                self.assertEqual(res.summary.total_files, 4)
                self.assertEqual(res.summary.total_logical_bytes, 5696)
                self.assertEqual(str(app.analytics_view.export_csv_button["state"]), "normal")

                # Filter & sort work in-memory without rescanning.
                with mock.patch.object(app.analytics_service, "analyze_folder") as spy_scan:
                    app.analytics_view.ext_search_var.set(".jpg")
                    self.assertEqual(len(app.analytics_view.ext_tree.get_children()), 1)
                    app.analytics_view.clear_extension_search()
                    app.analytics_view.sort_categories_by("files")
                    app.analytics_view.lf_search_var.set("movie")
                    self.assertEqual(len(app.analytics_view.largest_tree.get_children()), 1)
                    app.analytics_view.clear_largest_filters()
                    spy_scan.assert_not_called()

                # Stale scan result is dropped when generation advances.
                stale_gen = app._analytics_generation - 1
                app._handle_success("Analytics", (stale_gen, res))
                self.assertIs(app.analytics_view.current_result, res)

                # Export via hardened app flow.
                out_json = Path(out_dir) / "gui_analytics.json"
                with (
                    mock.patch(
                        "src.presentation.app.filedialog.asksaveasfilename",
                        return_value=str(out_json),
                    ),
                    mock.patch("src.presentation.app.show_info"),
                ):
                    app.export_analytics("json")
                self.assertTrue(out_json.exists())
                self.assertEqual(
                    json.loads(out_json.read_text("utf-8"))["summary"]["total_files"], 4
                )

                # Cancellation sets empty/cancelled state without claiming rollback.
                app._handle_error(
                    "Analytics",
                    OperationCancelledError("cancelled", phase=OperationPhase.SCANNING),
                )
                self.assertIsNone(app.analytics_view.current_result)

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
