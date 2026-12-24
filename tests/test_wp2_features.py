"""Tests for WP2: scanning performance, dry run, duplicate handling, progress, and cancellation."""

from __future__ import annotations

import os
import stat
import tempfile
import threading
import unittest
from dataclasses import FrozenInstanceError
from pathlib import Path
from unittest.mock import Mock, patch

from src.core import (
    DryRunResult,
    DuplicateStrategy,
    FileItem,
    OperationCancelledError,
    OperationPhase,
    OrganizationPlan,
    PlanStatus,
    ProgressEvent,
    SourceIdentity,
    build_unique_destination,
    create_organization_plan,
    dry_run,
    emit_progress,
    execute_plan,
    safe_fs,
    scan_folder_items,
)
from src.services import OrganizerService, PlanExecutionError


def _create_file(folder: Path, name: str, content: str = "sample") -> Path:
    path = folder / name
    path.write_text(content, encoding="utf-8")
    return path


def _snapshot_tree(root: Path) -> dict[str, tuple[bytes, int]]:
    """Capture relative path -> (content, mtime_ns) across ``root``."""
    snapshot: dict[str, tuple[bytes, int]] = {}
    for entry in sorted(root.rglob("*")):
        rel = str(entry.relative_to(root))
        if entry.is_dir():
            snapshot[rel + "/"] = (b"<DIR>", 0)
        else:
            st = os.lstat(entry)
            snapshot[rel] = (entry.read_bytes(), st.st_mtime_ns)
    return snapshot


def _make_fake_dir_entry(
    name: str,
    path: Path,
    *,
    is_symlink: bool = False,
    is_junction: bool = False,
    is_file: bool = True,
) -> Mock:
    entry = Mock()
    entry.name = name
    entry.path = str(path)
    entry.is_symlink.return_value = is_symlink
    entry.is_junction.return_value = is_junction
    entry.is_file.return_value = is_file
    return entry


class TestWP2Models(unittest.TestCase):
    def test_progress_event_validation_and_immutability(self):
        event = ProgressEvent(
            phase=OperationPhase.EXECUTING,
            completed=2,
            total=5,
            current_file="report.pdf",
            status="moved",
            message="ok",
        )
        self.assertEqual(event.completed, 2)
        with self.assertRaises(FrozenInstanceError):
            event.completed = 3  # type: ignore[misc]
        with self.assertRaises(TypeError):
            ProgressEvent(phase="executing", completed=0)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            ProgressEvent(phase=OperationPhase.SCANNING, completed=-1)
        with self.assertRaises(ValueError):
            ProgressEvent(phase=OperationPhase.EXECUTING, completed=6, total=5)
        with self.assertRaises(TypeError):
            ProgressEvent(phase=OperationPhase.SCANNING, completed=0, current_file=123)  # type: ignore[arg-type]

    def test_emit_progress_suppresses_exception_only(self):
        def boom(_event: ProgressEvent) -> None:
            raise RuntimeError("UI error")

        event = ProgressEvent(phase=OperationPhase.SCANNING, completed=0)
        self.assertTrue(emit_progress(None, event))
        self.assertFalse(emit_progress(boom, event))

        def interrupt(_event: ProgressEvent) -> None:
            raise KeyboardInterrupt("stop")

        with self.assertRaises(KeyboardInterrupt):
            emit_progress(interrupt, event)

    def test_dry_run_result_invariants(self):
        plan = OrganizationPlan(root=Path("."), scanned_files=(), entries=())
        result = DryRunResult(plan=plan, executed=False)
        self.assertFalse(result.executed)
        self.assertTrue(result.summary()["dry_run"])
        self.assertFalse(result.summary()["executed"])
        with self.assertRaises(ValueError):
            DryRunResult(plan=plan, executed=True)
        with self.assertRaises(TypeError):
            DryRunResult(plan="not a plan")  # type: ignore[arg-type]

    def test_operation_cancelled_error_distinct_from_os_error(self):
        err = OperationCancelledError(
            "cancelled",
            phase=OperationPhase.EXECUTING,
            moved_files=[{"source": Path("a.pdf")}],
            restored_files=[{"source": Path("a.pdf")}],
            unrestored_files=[],
        )
        self.assertNotIsInstance(err, OSError)
        self.assertNotIsInstance(err, PlanExecutionError)
        self.assertEqual(err.phase, OperationPhase.EXECUTING)
        self.assertEqual(len(err.moved_files), 1)
        self.assertEqual(len(err.restored_files), 1)
        self.assertEqual(len(err.unrestored_files), 0)
        with self.assertRaises(TypeError):
            OperationCancelledError("bad", phase="executing")  # type: ignore[arg-type]

    def test_organization_plan_validates_duplicate_strategy(self):
        with self.assertRaises(TypeError):
            OrganizationPlan(
                root=Path("."),
                scanned_files=(),
                entries=(),
                duplicate_strategy="invalid",  # type: ignore[arg-type]
            )


class TestWP2ScanningPerformanceAndSafety(unittest.TestCase):
    def test_scan_uses_single_lstat_per_file_and_deterministic_order(self):
        count = 250
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            for i in range(count):
                ext = (".jpg", ".pdf", ".tar.gz", ".py", ".xyz")[i % 5]
                (root / f"Item_{count - i:03d}{ext}").write_bytes(b"data")
            (root / "SubDir").mkdir()

            real_lstat = os.lstat
            lstat_calls = 0

            def counting_lstat(path):
                nonlocal lstat_calls
                lstat_calls += 1
                return real_lstat(path)

            with patch("src.core.planner.os.lstat", side_effect=counting_lstat):
                items = scan_folder_items(root)

            self.assertEqual(len(items), count)
            self.assertEqual(lstat_calls, count)
            names = [item.name for item in items]
            self.assertEqual(names, sorted(names, key=lambda n: (n.casefold(), n)))
            self.assertTrue(all(item.source_identity is not None for item in items))
            self.assertTrue(all(item.size_bytes == 4 for item in items))

    def test_scan_rejects_symlink_junction_and_reparse_entries(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            good = _create_file(root, "good.pdf", "ok")
            sym_path = root / "link.pdf"
            junc_path = root / "junc.pdf"
            reparse_path = root / "reparse.pdf"

            entries = [
                _make_fake_dir_entry("good.pdf", good),
                _make_fake_dir_entry("link.pdf", sym_path, is_symlink=True),
                _make_fake_dir_entry("junc.pdf", junc_path, is_junction=True),
                _make_fake_dir_entry("reparse.pdf", reparse_path),
            ]

            class FakeCtx:
                def __enter__(self_ctx):
                    return iter(entries)

                def __exit__(self_ctx, *_args):
                    return False

            real_lstat = os.lstat

            def fake_lstat(path):
                if Path(path) == reparse_path:
                    return type(
                        "FakeStat",
                        (),
                        {
                            "st_mode": stat.S_IFREG | 0o600,
                            "st_dev": 1,
                            "st_ino": 999,
                            "st_size": 5,
                            "st_mtime_ns": 1,
                            "st_file_attributes": safe_fs._REPARSE_POINT_ATTR,
                            "st_reparse_tag": safe_fs._SYMLINK_TAG,
                        },
                    )()
                return real_lstat(path)

            with (
                patch("src.core.planner.os.scandir", return_value=FakeCtx()),
                patch("src.core.planner.os.lstat", side_effect=fake_lstat),
                patch("src.core.planner.os.name", "nt"),
            ):
                items = scan_folder_items(root)

            self.assertEqual([item.name for item in items], ["good.pdf"])


class TestWP2DryRun(unittest.TestCase):
    def test_dry_run_makes_zero_filesystem_changes_and_preserves_history(self):
        service = OrganizerService()
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            _create_file(root, "photo.jpg", "img-bytes")
            _create_file(root, "report.pdf", "new-pdf")
            _create_file(root, "backup.tar.gz", "archive")
            docs = root / "Documents"
            docs.mkdir()
            _create_file(docs, "report.pdf", "existing-pdf")

            before = _snapshot_tree(root)
            history = [{"source": root / "prev.txt", "destination": docs / "prev.txt"}]
            history_copy = list(history)
            events: list[ProgressEvent] = []

            result = service.dry_run(root, progress_callback=events.append)

            self.assertIsInstance(result, DryRunResult)
            self.assertFalse(result.executed)
            self.assertEqual(result.would_move_count, 3)
            self.assertEqual(result.would_rename_count, 1)
            self.assertEqual(result.skipped_count, 0)
            self.assertEqual(result.invalid_count, 0)
            self.assertTrue(result.summary()["dry_run"])
            self.assertFalse(result.summary()["executed"])
            self.assertEqual(_snapshot_tree(root), before)
            self.assertEqual(history, history_copy)
            self.assertFalse((root / "Images").exists())
            self.assertFalse((root / "Archives").exists())
            self.assertEqual(events[-1].phase, OperationPhase.COMPLETED)
            self.assertEqual(events[-1].status, "dry_run")

            # Also verify execute_plan(plan, dry_run=True) never mutates disk.
            result_via_exec = service.execute_plan(result.plan, dry_run=True)
            self.assertIsInstance(result_via_exec, DryRunResult)
            self.assertFalse(result_via_exec.executed)
            self.assertEqual(_snapshot_tree(root), before)

    def test_dry_run_helper_handles_empty_plan(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            plan = create_organization_plan(root)
            events: list[ProgressEvent] = []
            result = dry_run(plan, progress_callback=events.append)
            self.assertEqual(result.would_move_count, 0)
            self.assertFalse(result.executed)
            self.assertEqual(events[-1].status, "dry_run")
            self.assertEqual(events[-1].completed, 0)
            self.assertEqual(events[-1].total, 0)


class TestWP2DuplicateStrategies(unittest.TestCase):
    def test_rename_strategy_handles_multiple_and_compound_collisions(self):
        service = OrganizerService()
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            docs = root / "Documents"
            archives = root / "Archives"
            docs.mkdir()
            archives.mkdir()
            _create_file(docs, "report.pdf", "existing-0")
            _create_file(docs, "report_1.pdf", "existing-1")
            _create_file(archives, "backup.tar.gz", "old-archive")
            src_pdf = _create_file(root, "report.pdf", "new-pdf")
            src_arc = _create_file(root, "backup.tar.gz", "new-archive")

            plan = service.create_plan(root, duplicate_strategy=DuplicateStrategy.RENAME)
            self.assertEqual(plan.duplicate_strategy, DuplicateStrategy.RENAME)
            self.assertEqual(plan.renamed_count, 2)
            self.assertEqual(plan.skipped_count, 0)
            by_name = {entry.source.name: entry for entry in plan.entries}
            self.assertEqual(by_name["report.pdf"].destination, docs / "report_2.pdf")
            self.assertEqual(by_name["backup.tar.gz"].destination, archives / "backup_1.tar.gz")

            moved = service.execute_plan(plan)
            self.assertEqual(len(moved), 2)
            self.assertFalse(src_pdf.exists())
            self.assertFalse(src_arc.exists())
            self.assertEqual((docs / "report.pdf").read_text(encoding="utf-8"), "existing-0")
            self.assertEqual((docs / "report_1.pdf").read_text(encoding="utf-8"), "existing-1")
            self.assertEqual((docs / "report_2.pdf").read_text(encoding="utf-8"), "new-pdf")
            self.assertEqual(
                (archives / "backup.tar.gz").read_text(encoding="utf-8"), "old-archive"
            )
            self.assertEqual(
                (archives / "backup_1.tar.gz").read_text(encoding="utf-8"), "new-archive"
            )

    def test_skip_strategy_skips_collisions_and_moves_other_files(self):
        service = OrganizerService()
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            docs = root / "Documents"
            archives = root / "Archives"
            docs.mkdir()
            archives.mkdir()
            _create_file(docs, "report.pdf", "keep-existing")
            _create_file(archives, "backup.tar.gz", "keep-archive")
            src_pdf = _create_file(root, "report.pdf", "stay-here")
            src_arc = _create_file(root, "backup.tar.gz", "stay-archive")
            src_txt = _create_file(root, "notes.txt", "move-me")

            plan = service.create_plan(root, duplicate_strategy=DuplicateStrategy.SKIP)
            self.assertEqual(plan.duplicate_strategy, DuplicateStrategy.SKIP)
            self.assertEqual(plan.ready_count, 1)
            self.assertEqual(plan.renamed_count, 0)
            self.assertEqual(plan.skipped_count, 2)

            by_name = {entry.source.name: entry for entry in plan.entries}
            self.assertEqual(by_name["report.pdf"].status, PlanStatus.SKIPPED)
            self.assertIsNone(by_name["report.pdf"].destination)
            self.assertEqual(by_name["report.pdf"].original_destination, docs / "report.pdf")
            self.assertIn("skipped", by_name["report.pdf"].reason or "")

            moved = service.execute_plan(plan)
            self.assertEqual(len(moved), 1)
            self.assertEqual(moved[0]["source"], src_txt)
            self.assertFalse(src_txt.exists())
            self.assertEqual((docs / "notes.txt").read_text(encoding="utf-8"), "move-me")
            self.assertEqual(src_pdf.read_text(encoding="utf-8"), "stay-here")
            self.assertEqual(src_arc.read_text(encoding="utf-8"), "stay-archive")
            self.assertEqual((docs / "report.pdf").read_text(encoding="utf-8"), "keep-existing")
            self.assertEqual(
                (archives / "backup.tar.gz").read_text(encoding="utf-8"), "keep-archive"
            )
            self.assertFalse((docs / "report_1.pdf").exists())
            self.assertFalse((archives / "backup_1.tar.gz").exists())

    def test_case_insensitive_in_plan_collision_rename_and_skip(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            f1 = _create_file(root, "report.pdf", "one")
            f2 = _create_file(root, "other.pdf", "two")
            st1 = os.lstat(f1)
            st2 = os.lstat(f2)
            items = [
                FileItem(
                    f1,
                    "report.pdf",
                    "Documents",
                    st1.st_size,
                    SourceIdentity(st1.st_dev, st1.st_ino, st1.st_size, st1.st_mtime_ns),
                ),
                FileItem(
                    f2,
                    "REPORT.PDF",
                    "Documents",
                    st2.st_size,
                    SourceIdentity(st2.st_dev, st2.st_ino, st2.st_size, st2.st_mtime_ns),
                ),
            ]
            # Mock link/regular check since REPORT.PDF is a synthetic duplicate name on Windows.
            if os.name == "nt":
                with patch.object(Path, "is_file", return_value=True):
                    renamed_plan = create_organization_plan(
                        root,
                        scanned_files=items,
                        duplicate_strategy=DuplicateStrategy.RENAME,
                    )
                    skipped_plan = create_organization_plan(
                        root,
                        scanned_files=items,
                        duplicate_strategy=DuplicateStrategy.SKIP,
                    )
            else:
                renamed_plan = create_organization_plan(
                    root,
                    scanned_files=items,
                    duplicate_strategy=DuplicateStrategy.RENAME,
                )
                skipped_plan = create_organization_plan(
                    root,
                    scanned_files=items,
                    duplicate_strategy=DuplicateStrategy.SKIP,
                )

            self.assertEqual(renamed_plan.ready_count, 1)
            self.assertEqual(renamed_plan.renamed_count, 1)
            self.assertEqual(skipped_plan.ready_count, 1)
            self.assertEqual(skipped_plan.skipped_count, 1)

    def test_build_unique_destination_with_existing_names_matches_disk(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            existing = {os.path.normcase("backup_1.tar.gz"), os.path.normcase("backup_2.tar.gz")}
            candidate = build_unique_destination(folder, "backup.tar.gz", existing_names=existing)
            self.assertEqual(candidate, folder / "backup_3.tar.gz")

    def test_concurrent_destination_creation_fails_closed_under_skip_and_rename(self):
        service = OrganizerService()
        for strategy in (DuplicateStrategy.RENAME, DuplicateStrategy.SKIP):
            with self.subTest(strategy=strategy), tempfile.TemporaryDirectory() as temp_dir:
                root = Path(temp_dir)
                src = _create_file(root, "doc.pdf", "source")
                plan = service.create_plan(root, duplicate_strategy=strategy)
                docs = root / "Documents"
                docs.mkdir()
                competitor = _create_file(docs, "doc.pdf", "competitor")
                with self.assertRaises(FileExistsError):
                    service.execute_plan(plan)
                self.assertEqual(src.read_text(encoding="utf-8"), "source")
                self.assertEqual(competitor.read_text(encoding="utf-8"), "competitor")


class TestWP2ProgressAndCancellation(unittest.TestCase):
    def test_progress_event_ordering_counts_and_throttling(self):
        service = OrganizerService()
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            for i in range(120):
                _create_file(root, f"f_{i:03d}.txt", "x")

            plan_events: list[ProgressEvent] = []
            plan = service.create_plan(root, progress_callback=plan_events.append)

            self.assertEqual(plan_events[0].phase, OperationPhase.SCANNING)
            self.assertIn(OperationPhase.PLANNING, [e.phase for e in plan_events])
            self.assertEqual(plan_events[-1].phase, OperationPhase.COMPLETED)
            self.assertEqual(plan_events[-1].completed, 120)
            self.assertEqual(plan_events[-1].total, 120)
            # Throttled: strictly fewer than one event per file per phase.
            planning_events = [e for e in plan_events if e.phase is OperationPhase.PLANNING]
            self.assertLess(len(planning_events), 120)

            exec_events: list[ProgressEvent] = []
            moved = service.execute_plan(plan, progress_callback=exec_events.append)
            self.assertEqual(len(moved), 120)
            self.assertEqual(exec_events[0].phase, OperationPhase.EXECUTING)
            self.assertEqual(exec_events[-1].phase, OperationPhase.COMPLETED)
            self.assertEqual(exec_events[-1].completed, 120)
            self.assertEqual(exec_events[-1].total, 120)

    def test_progress_empty_folder_and_callback_exception_safety(self):
        service = OrganizerService()
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            events: list[ProgressEvent] = []
            service.create_plan(root, progress_callback=events.append)
            self.assertEqual(events[-1].phase, OperationPhase.COMPLETED)
            self.assertEqual(events[-1].completed, 0)
            self.assertEqual(events[-1].total, 0)

            _create_file(root, "a.pdf", "alpha")
            _create_file(root, "b.pdf", "beta")
            plan2 = service.create_plan(root)

            def broken_callback(_event: ProgressEvent) -> None:
                raise ValueError("broken observer")

            moved = service.execute_plan(plan2, progress_callback=broken_callback)
            self.assertEqual(len(moved), 2)
            self.assertEqual((root / "Documents" / "a.pdf").read_text(encoding="utf-8"), "alpha")
            self.assertEqual((root / "Documents" / "b.pdf").read_text(encoding="utf-8"), "beta")

    def test_cancel_before_and_during_scanning(self):
        service = OrganizerService()
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            for i in range(5):
                _create_file(root, f"file_{i}.txt", "data")

            already = threading.Event()
            already.set()
            events: list[ProgressEvent] = []
            with self.assertRaises(OperationCancelledError) as ctx:
                service.scan(root, cancel_event=already, progress_callback=events.append)
            self.assertEqual(ctx.exception.phase, OperationPhase.SCANNING)
            self.assertEqual(events[-1].phase, OperationPhase.CANCELLED)

            # Cancel mid-scan after first entry is processed.
            mid_cancel = threading.Event()
            real_lstat = os.lstat
            seen = 0

            def cancel_on_second(path):
                nonlocal seen
                seen += 1
                if seen == 1:
                    mid_cancel.set()
                return real_lstat(path)

            with (
                patch("src.core.planner.os.lstat", side_effect=cancel_on_second),
                self.assertRaises(OperationCancelledError) as ctx2,
            ):
                service.create_plan(root, cancel_event=mid_cancel)
            self.assertEqual(ctx2.exception.phase, OperationPhase.SCANNING)
            self.assertFalse((root / "Documents").exists())

    def test_cancel_before_and_during_planning(self):
        service = OrganizerService()
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            f1 = _create_file(root, "a.pdf", "a")
            f2 = _create_file(root, "b.pdf", "b")
            items = service.scan(root)

            pre = threading.Event()
            pre.set()
            with self.assertRaises(OperationCancelledError) as ctx_pre:
                service.create_plan(root, scanned_files=items, cancel_event=pre)
            self.assertEqual(ctx_pre.exception.phase, OperationPhase.PLANNING)

            mid = threading.Event()

            def cancel_after_first(event: ProgressEvent) -> None:
                if event.phase is OperationPhase.PLANNING and event.completed == 1:
                    mid.set()

            with self.assertRaises(OperationCancelledError) as ctx_mid:
                service.create_plan(
                    root,
                    scanned_files=items,
                    cancel_event=mid,
                    progress_callback=cancel_after_first,
                )
            self.assertEqual(ctx_mid.exception.phase, OperationPhase.PLANNING)
            self.assertTrue(f1.exists())
            self.assertTrue(f2.exists())

    def test_cancel_before_execution_and_mid_execution_rolls_back(self):
        service = OrganizerService()
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            f1 = _create_file(root, "a.pdf", "one")
            f2 = _create_file(root, "b.pdf", "two")
            f3 = _create_file(root, "c.pdf", "three")
            plan = service.create_plan(root)

            pre = threading.Event()
            pre.set()
            pre_events: list[ProgressEvent] = []
            with self.assertRaises(OperationCancelledError) as ctx_pre:
                service.execute_plan(plan, cancel_event=pre, progress_callback=pre_events.append)
            self.assertEqual(ctx_pre.exception.phase, OperationPhase.EXECUTING)
            self.assertEqual(ctx_pre.exception.moved_files, ())
            self.assertEqual(pre_events[-1].phase, OperationPhase.CANCELLED)

            # Cancel after first file moves; rollback MUST finish even with cancel_event set.
            cancel = threading.Event()
            events: list[ProgressEvent] = []

            def on_progress(event: ProgressEvent) -> None:
                events.append(event)
                if event.phase is OperationPhase.EXECUTING and event.status == "moved":
                    cancel.set()

            with self.assertRaises(OperationCancelledError) as ctx:
                execute_plan(plan, cancel_event=cancel, progress_callback=on_progress)

            err = ctx.exception
            self.assertEqual(err.phase, OperationPhase.EXECUTING)
            self.assertEqual([m["source"] for m in err.moved_files], [f1])
            self.assertEqual([r["source"] for r in err.restored_files], [f1])
            self.assertEqual(err.unrestored_files, ())
            self.assertEqual(f1.read_text(encoding="utf-8"), "one")
            self.assertEqual(f2.read_text(encoding="utf-8"), "two")
            self.assertEqual(f3.read_text(encoding="utf-8"), "three")
            self.assertFalse((root / "Documents" / "a.pdf").exists())
            phases = [e.phase for e in events]
            self.assertIn(OperationPhase.ROLLING_BACK, phases)
            self.assertEqual(phases[-1], OperationPhase.CANCELLED)

    def test_cancel_partial_rollback_reports_unrestored_accurately(self):
        service = OrganizerService()
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            first = _create_file(root, "a.pdf", "first")
            second = _create_file(root, "b.pdf", "second")
            third = _create_file(root, "c.pdf", "third")
            plan = service.create_plan(root)

            cancel = threading.Event()
            real_move = safe_fs._move_file

            def move_block_first_and_cancel_after_second(src, dst, *, expected_identity=None):
                real_move(src, dst, expected_identity=expected_identity)
                if src == first:
                    _create_file(root, "a.pdf", "blocker")
                elif src == second:
                    cancel.set()

            with (
                patch(
                    "src.core.safe_fs._move_file",
                    side_effect=move_block_first_and_cancel_after_second,
                ),
                self.assertRaises(OperationCancelledError) as ctx,
            ):
                service.execute_plan(plan, cancel_event=cancel)

            err = ctx.exception
            self.assertEqual([m["source"] for m in err.moved_files], [first, second])
            self.assertEqual([r["source"] for r in err.restored_files], [second])
            self.assertEqual([u["source"] for u in err.unrestored_files], [first])
            self.assertEqual(second.read_text(encoding="utf-8"), "second")
            self.assertEqual(third.read_text(encoding="utf-8"), "third")
            self.assertEqual(first.read_text(encoding="utf-8"), "blocker")
            self.assertEqual(
                (root / "Documents" / "a.pdf").read_text(encoding="utf-8"),
                "first",
            )

    def test_failure_emits_rolling_back_and_failed_events(self):
        service = OrganizerService()
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            _create_file(root, "a.pdf", "first")
            _create_file(root, "b.pdf", "second")
            plan = service.create_plan(root)
            docs = root / "Documents"
            docs.mkdir()
            _create_file(docs, "b.pdf", "competitor")

            events: list[ProgressEvent] = []
            with self.assertRaises(FileExistsError):
                service.execute_plan(plan, progress_callback=events.append)

            phases = [e.phase for e in events]
            self.assertIn(OperationPhase.ROLLING_BACK, phases)
            self.assertEqual(phases[-1], OperationPhase.FAILED)

    def test_keyboard_interrupt_during_execution_rolls_back_moved_files(self):
        service = OrganizerService()
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            first = _create_file(root, "a.pdf", "first")
            second = _create_file(root, "b.pdf", "second")
            third = _create_file(root, "c.pdf", "third")
            plan = service.create_plan(root)

            moved_seen = 0

            def interrupt_after_two(event: ProgressEvent) -> None:
                nonlocal moved_seen
                if event.phase is OperationPhase.EXECUTING and event.status == "moved":
                    moved_seen += 1
                    if moved_seen == 2:
                        raise KeyboardInterrupt("user interrupted execution")

            with self.assertRaises(KeyboardInterrupt) as ctx:
                service.execute_plan(plan, progress_callback=interrupt_after_two)

            self.assertIn("user interrupted execution", str(ctx.exception))
            self.assertEqual(moved_seen, 2)
            self.assertEqual(first.read_text(encoding="utf-8"), "first")
            self.assertEqual(second.read_text(encoding="utf-8"), "second")
            self.assertEqual(third.read_text(encoding="utf-8"), "third")
            docs = root / "Documents"
            self.assertFalse((docs / "a.pdf").exists())
            self.assertFalse((docs / "b.pdf").exists())
            self.assertFalse((docs / "c.pdf").exists())

    def test_keyboard_interrupt_during_rollback_does_not_abort_recovery(self):
        service = OrganizerService()
        for trigger_completed in (0, 1):
            with (
                self.subTest(trigger_completed=trigger_completed),
                tempfile.TemporaryDirectory() as temp_dir,
            ):
                root = Path(temp_dir)
                first = _create_file(root, "a.pdf", "first")
                second = _create_file(root, "b.pdf", "second")
                third = _create_file(root, "c.pdf", "third")
                plan = service.create_plan(root)

                docs = root / "Documents"
                docs.mkdir()
                competitor = _create_file(docs, "c.pdf", "competitor")
                callback_calls_after_raise = 0
                raised = False

                def interrupt_rollback(
                    event: ProgressEvent,
                    target: int = trigger_completed,
                ) -> None:
                    nonlocal raised, callback_calls_after_raise
                    if raised:
                        callback_calls_after_raise += 1
                    if event.phase is OperationPhase.ROLLING_BACK and event.completed == target:
                        raised = True
                        raise KeyboardInterrupt("interrupt during rollback")

                with self.assertRaises(KeyboardInterrupt) as ctx:
                    service.execute_plan(plan, progress_callback=interrupt_rollback)

                self.assertTrue(raised)
                self.assertEqual(callback_calls_after_raise, 0)
                self.assertIsInstance(ctx.exception.__cause__, FileExistsError)
                # Both moved files were restored despite callback interruption.
                self.assertEqual(first.read_text(encoding="utf-8"), "first")
                self.assertEqual(second.read_text(encoding="utf-8"), "second")
                self.assertEqual(third.read_text(encoding="utf-8"), "third")
                self.assertEqual(competitor.read_text(encoding="utf-8"), "competitor")
                self.assertFalse((docs / "a.pdf").exists())
                self.assertFalse((docs / "b.pdf").exists())

    def test_keyboard_interrupt_during_partial_rollback_preserves_plan_error(self):
        service = OrganizerService()
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            first = _create_file(root, "a.pdf", "first")
            second = _create_file(root, "b.pdf", "second")
            third = _create_file(root, "c.pdf", "third")
            plan = service.create_plan(root)

            docs = root / "Documents"
            docs.mkdir()
            competitor = _create_file(docs, "c.pdf", "competitor")
            real_move = safe_fs._move_file

            def move_then_block_first(src, dst, *, expected_identity=None):
                real_move(src, dst, expected_identity=expected_identity)
                if src == first:
                    _create_file(root, "a.pdf", "blocker")

            def interrupt_first_rollback_item(event: ProgressEvent) -> None:
                if event.phase is OperationPhase.ROLLING_BACK and event.completed == 0:
                    raise KeyboardInterrupt("interrupt rollback start")

            with (
                patch("src.core.safe_fs._move_file", side_effect=move_then_block_first),
                self.assertRaises(KeyboardInterrupt) as ctx,
            ):
                service.execute_plan(plan, progress_callback=interrupt_first_rollback_item)

            cause = ctx.exception.__cause__
            self.assertIsInstance(cause, PlanExecutionError)
            assert isinstance(cause, PlanExecutionError)
            self.assertIsInstance(cause.__cause__, FileExistsError)
            self.assertEqual([m["source"] for m in cause.moved_files], [first, second])
            self.assertEqual([r["source"] for r in cause.restored_files], [second])
            self.assertEqual([u["source"] for u in cause.unrestored_files], [first])
            self.assertEqual(second.read_text(encoding="utf-8"), "second")
            self.assertFalse((docs / "b.pdf").exists())
            self.assertEqual(first.read_text(encoding="utf-8"), "blocker")
            self.assertEqual((docs / "a.pdf").read_text(encoding="utf-8"), "first")
            self.assertEqual(third.read_text(encoding="utf-8"), "third")
            self.assertEqual(competitor.read_text(encoding="utf-8"), "competitor")

    def test_custom_base_exception_execution_and_rollback(self):
        class _CustomAbort(BaseException):
            pass

        service = OrganizerService()

        # Subcase 1: raised during execution progress after 2 moves.
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            first = _create_file(root, "a.pdf", "first")
            second = _create_file(root, "b.pdf", "second")
            third = _create_file(root, "c.pdf", "third")
            plan = service.create_plan(root)
            moved_seen = 0

            def custom_abort_on_second(event: ProgressEvent) -> None:
                nonlocal moved_seen
                if event.phase is OperationPhase.EXECUTING and event.status == "moved":
                    moved_seen += 1
                    if moved_seen == 2:
                        raise _CustomAbort("custom exec abort")

            with self.assertRaises(_CustomAbort) as ctx:
                service.execute_plan(plan, progress_callback=custom_abort_on_second)

            self.assertNotIsInstance(ctx.exception, Exception)
            self.assertEqual(first.read_text(encoding="utf-8"), "first")
            self.assertEqual(second.read_text(encoding="utf-8"), "second")
            self.assertEqual(third.read_text(encoding="utf-8"), "third")
            self.assertFalse((root / "Documents" / "a.pdf").exists())
            self.assertFalse((root / "Documents" / "b.pdf").exists())

        # Subcase 2: raised during rollback progress after execution failure.
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            first = _create_file(root, "a.pdf", "first")
            second = _create_file(root, "b.pdf", "second")
            _create_file(root, "c.pdf", "third")
            plan = service.create_plan(root)
            docs = root / "Documents"
            docs.mkdir()
            _create_file(docs, "c.pdf", "competitor")

            def custom_abort_on_rollback(event: ProgressEvent) -> None:
                if event.phase is OperationPhase.ROLLING_BACK and event.completed == 0:
                    raise _CustomAbort("custom rollback abort")

            with self.assertRaises(_CustomAbort) as ctx2:
                service.execute_plan(plan, progress_callback=custom_abort_on_rollback)

            self.assertIsInstance(ctx2.exception.__cause__, FileExistsError)
            self.assertEqual(first.read_text(encoding="utf-8"), "first")
            self.assertEqual(second.read_text(encoding="utf-8"), "second")
            self.assertFalse((docs / "a.pdf").exists())
            self.assertFalse((docs / "b.pdf").exists())

    def test_keyboard_interrupt_during_cancel_rollback_preserves_cancelled_error(self):
        service = OrganizerService()
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            first = _create_file(root, "a.pdf", "first")
            second = _create_file(root, "b.pdf", "second")
            third = _create_file(root, "c.pdf", "third")
            plan = service.create_plan(root)
            cancel = threading.Event()
            moved_seen = 0

            def cancel_then_interrupt_rollback(event: ProgressEvent) -> None:
                nonlocal moved_seen
                if event.phase is OperationPhase.EXECUTING and event.status == "moved":
                    moved_seen += 1
                    if moved_seen == 2:
                        cancel.set()
                elif event.phase is OperationPhase.ROLLING_BACK and event.completed == 0:
                    raise KeyboardInterrupt("interrupt during cancel rollback")

            with self.assertRaises(KeyboardInterrupt) as ctx:
                service.execute_plan(
                    plan,
                    cancel_event=cancel,
                    progress_callback=cancel_then_interrupt_rollback,
                )

            cause = ctx.exception.__cause__
            self.assertIsInstance(cause, OperationCancelledError)
            assert isinstance(cause, OperationCancelledError)
            self.assertEqual([m["source"] for m in cause.moved_files], [first, second])
            self.assertEqual([r["source"] for r in cause.restored_files], [second, first])
            self.assertEqual(cause.unrestored_files, ())
            self.assertEqual(first.read_text(encoding="utf-8"), "first")
            self.assertEqual(second.read_text(encoding="utf-8"), "second")
            self.assertEqual(third.read_text(encoding="utf-8"), "third")
            self.assertFalse((root / "Documents" / "a.pdf").exists())
            self.assertFalse((root / "Documents" / "b.pdf").exists())

    def test_double_base_exception_keeps_original_and_records_notes(self):
        class _ExecAbort(BaseException):
            pass

        service = OrganizerService()
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            first = _create_file(root, "a.pdf", "first")
            second = _create_file(root, "b.pdf", "second")
            plan = service.create_plan(root)
            real_move = safe_fs._move_file

            def move_then_block_first(src, dst, *, expected_identity=None):
                real_move(src, dst, expected_identity=expected_identity)
                if src == first:
                    _create_file(root, "a.pdf", "blocker")

            def abort_exec_then_interrupt_rollback(event: ProgressEvent) -> None:
                if event.phase is OperationPhase.EXECUTING and event.current_file == "b.pdf":
                    raise _ExecAbort("primary exec abort")
                if event.phase is OperationPhase.ROLLING_BACK and event.completed == 0:
                    raise KeyboardInterrupt("secondary rollback interrupt")

            with (
                patch("src.core.safe_fs._move_file", side_effect=move_then_block_first),
                self.assertRaises(_ExecAbort) as ctx,
            ):
                service.execute_plan(plan, progress_callback=abort_exec_then_interrupt_rollback)

            notes = getattr(ctx.exception, "__notes__", [])
            self.assertTrue(any("incomplete" in note for note in notes))
            self.assertTrue(any("KeyboardInterrupt" in note for note in notes))
            self.assertEqual(second.read_text(encoding="utf-8"), "second")
            self.assertFalse((root / "Documents" / "b.pdf").exists())
            self.assertEqual(first.read_text(encoding="utf-8"), "blocker")
            self.assertEqual((root / "Documents" / "a.pdf").read_text(encoding="utf-8"), "first")
