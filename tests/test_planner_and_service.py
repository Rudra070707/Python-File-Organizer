"""Tests for Phase 1 core models, deterministic planner, and OrganizerService."""

from __future__ import annotations

import os
import shutil
import stat
import tempfile
import unittest
from dataclasses import FrozenInstanceError
from pathlib import Path
from unittest.mock import patch

from src.core import (
    FileItem,
    OrganizationPlan,
    PlanEntry,
    PlanStatus,
    SourceIdentity,
    build_unique_destination,
    create_organization_plan,
    scan_folder_items,
)
from src.organizer import (
    COMPOUND_EXTENSIONS,
    FILE_CATEGORIES,
    _cross_volume_move_no_clobber,
    _no_clobber_move,
    _rename_windows_verified_handle,
    _SourceIdentityChangedError,
)
from src.services import OrganizerService, PlanExecutionError


def _create_file(folder: Path, name: str, content: str = "sample") -> Path:
    path = folder / name
    path.write_text(content, encoding="utf-8")
    return path


def _stat_identity(path: Path) -> SourceIdentity:
    st = os.lstat(path)
    return SourceIdentity(
        dev=st.st_dev,
        ino=st.st_ino,
        size_bytes=st.st_size,
        mtime_ns=st.st_mtime_ns,
    )


class TestCoreModels(unittest.TestCase):
    def test_source_identity_valid_immutable_and_validation(self):
        ident = SourceIdentity(dev=1, ino=42, size_bytes=100, mtime_ns=123456)
        self.assertEqual(ident.as_tuple(), (1, 42, 100, 123456))
        with self.assertRaises(FrozenInstanceError):
            ident.ino = 99  # type: ignore[misc]
        with self.assertRaises(ValueError):
            SourceIdentity(dev=1, ino=0, size_bytes=100, mtime_ns=123)
        with self.assertRaises(ValueError):
            SourceIdentity(dev=True, ino=1, size_bytes=100, mtime_ns=123)
        with self.assertRaises(ValueError):
            SourceIdentity(dev=1, ino=1, size_bytes=-5, mtime_ns=123)
        with self.assertRaises(ValueError):
            SourceIdentity(dev=1, ino=1, size_bytes=10, mtime_ns=False)

    def test_file_item_valid_and_immutable(self):
        ident = SourceIdentity(dev=1, ino=42, size_bytes=42, mtime_ns=10)
        item = FileItem(
            path=Path("photo.jpg"),
            name="photo.jpg",
            category="Images",
            size_bytes=42,
            source_identity=ident,
        )
        self.assertEqual(item.size_bytes, 42)
        self.assertEqual(item.source_identity, ident)
        with self.assertRaises(FrozenInstanceError):
            item.name = "other.jpg"  # type: ignore[misc]

    def test_file_item_rejects_invalid_values(self):
        with self.assertRaises(TypeError):
            FileItem(path="photo.jpg", name="photo.jpg", category="Images")  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            FileItem(path=Path("a.jpg"), name="   ", category="Images")
        with self.assertRaises(ValueError):
            FileItem(path=Path("a.jpg"), name="a.jpg", category="")
        with self.assertRaises(ValueError):
            FileItem(path=Path("a.jpg"), name="a.jpg", category="Images", size_bytes=-1)
        with self.assertRaises(ValueError):
            FileItem(path=Path("a.jpg"), name="a.jpg", category="Images", size_bytes=True)
        with self.assertRaises(TypeError):
            FileItem(
                path=Path("a.jpg"),
                name="a.jpg",
                category="Images",
                source_identity="bad",  # type: ignore[arg-type]
            )

    def test_plan_entry_validation_and_immutability(self):
        entry = PlanEntry(
            source=Path("a.pdf"),
            destination=Path("Documents/a.pdf"),
            category="Documents",
            status=PlanStatus.READY,
            size_bytes=10,
        )
        self.assertTrue(entry.is_actionable)
        with self.assertRaises(FrozenInstanceError):
            entry.category = "Others"  # type: ignore[misc]

        # READY invariants.
        with self.assertRaises(ValueError):
            PlanEntry(
                source=Path("a.pdf"),
                destination=None,
                category="Documents",
                status=PlanStatus.READY,
            )
        with self.assertRaises(ValueError):
            PlanEntry(
                source=Path("a.pdf"),
                destination=Path("Documents/a.pdf"),
                category="Documents",
                status=PlanStatus.READY,
                collision=True,
            )

        # RENAMED invariants.
        with self.assertRaises(ValueError):
            PlanEntry(
                source=Path("a.pdf"),
                destination=None,
                category="Documents",
                status=PlanStatus.RENAMED,
                original_destination=Path("Documents/a.pdf"),
                collision=True,
            )
        with self.assertRaises(ValueError):
            PlanEntry(
                source=Path("a.pdf"),
                destination=Path("Documents/a_1.pdf"),
                category="Documents",
                status=PlanStatus.RENAMED,
                original_destination=None,
                collision=True,
            )
        with self.assertRaises(ValueError):
            PlanEntry(
                source=Path("a.pdf"),
                destination=Path("Documents/a_1.pdf"),
                category="Documents",
                status=PlanStatus.RENAMED,
                original_destination=Path("Documents/a.pdf"),
                collision=False,
            )
        with self.assertRaises(ValueError):
            PlanEntry(
                source=Path("a.pdf"),
                destination=Path("Documents/a.pdf"),
                category="Documents",
                status=PlanStatus.RENAMED,
                original_destination=Path("Documents/a.pdf"),
                collision=True,
            )

        # SKIPPED / INVALID invariants.
        for non_actionable in (PlanStatus.SKIPPED, PlanStatus.INVALID):
            with self.assertRaises(ValueError):
                PlanEntry(
                    source=Path("a.pdf"),
                    destination=Path("Documents/a.pdf"),
                    category="Documents",
                    status=non_actionable,
                )
            with self.assertRaises(ValueError):
                PlanEntry(
                    source=Path("a.pdf"),
                    destination=None,
                    category="Documents",
                    status=non_actionable,
                    collision=True,
                )

        # Type validation.
        with self.assertRaises(TypeError):
            PlanEntry(
                source=Path("a.pdf"),
                destination=Path("Documents/a.pdf"),
                category="Documents",
                status="ready",  # type: ignore[arg-type]
            )
        with self.assertRaises(TypeError):
            PlanEntry(
                source="a.pdf",  # type: ignore[arg-type]
                destination=None,
                category="Documents",
                status=PlanStatus.SKIPPED,
            )
        with self.assertRaises(TypeError):
            PlanEntry(
                source=Path("a.pdf"),
                destination="Documents/a.pdf",  # type: ignore[arg-type]
                category="Documents",
                status=PlanStatus.READY,
            )
        with self.assertRaises(TypeError):
            PlanEntry(
                source=Path("a.pdf"),
                destination=None,
                category="Documents",
                status=PlanStatus.SKIPPED,
                original_destination="Documents/a.pdf",  # type: ignore[arg-type]
            )
        with self.assertRaises(TypeError):
            PlanEntry(
                source=Path("a.pdf"),
                destination=None,
                category="Documents",
                status=PlanStatus.SKIPPED,
                source_identity="bad",  # type: ignore[arg-type]
            )

    def test_organization_plan_summary_ordering_and_immutability(self):
        root = Path("C:/Demo")
        f1 = FileItem(root / "z.pdf", "z.pdf", "Documents", 200)
        f2 = FileItem(root / "a.jpg", "a.jpg", "Images", 100)
        f3 = FileItem(root / "c.tmp", "c.tmp", "Others", 50)
        f4 = FileItem(root / "d.pdf", "d.pdf", "Documents", 25)

        plan = OrganizationPlan(
            root=root,
            scanned_files=[f1, f2, f3, f4],  # type: ignore[arg-type]
            entries=[  # type: ignore[arg-type]
                PlanEntry(
                    f1.path,
                    root / "Documents" / "z_1.pdf",
                    "Documents",
                    PlanStatus.RENAMED,
                    200,
                    original_destination=root / "Documents" / "z.pdf",
                    collision=True,
                ),
                PlanEntry(f2.path, root / "Images" / "a.jpg", "Images", PlanStatus.READY, 100),
                PlanEntry(f3.path, None, "Others", PlanStatus.SKIPPED, 50, reason="Skipped"),
                PlanEntry(f4.path, None, "Documents", PlanStatus.INVALID, 25, reason="Unsafe"),
            ],
            warnings=["warn"],  # type: ignore[arg-type]
            errors=["err"],  # type: ignore[arg-type]
        )

        self.assertIsInstance(plan.scanned_files, tuple)
        self.assertIsInstance(plan.entries, tuple)
        self.assertIsInstance(plan.warnings, tuple)
        self.assertIsInstance(plan.errors, tuple)
        self.assertTrue(plan.has_errors)
        self.assertEqual(plan.total_scanned, 4)
        self.assertEqual(len(plan.actionable_entries), 2)
        self.assertEqual(plan.ready_count, 1)
        self.assertEqual(plan.renamed_count, 1)
        self.assertEqual(plan.skipped_count, 1)
        self.assertEqual(plan.invalid_count, 1)
        self.assertEqual(plan.total_bytes, 300)
        # CATEGORY_ORDER places Images before Documents even though Documents appeared first.
        self.assertEqual(list(plan.category_counts.items()), [("Images", 1), ("Documents", 1)])
        self.assertEqual(
            plan.summary(),
            {
                "root": root,
                "duplicate_strategy": "rename",
                "total_scanned": 4,
                "actionable": 2,
                "ready": 1,
                "renamed": 1,
                "skipped": 1,
                "invalid": 1,
                "total_bytes": 300,
                "category_counts": {"Images": 1, "Documents": 1},
                "warnings": 1,
                "errors": 1,
            },
        )

    def test_organization_plan_rejects_duplicate_destinations_and_bad_root(self):
        root = Path("C:/Demo")
        with self.assertRaises(TypeError):
            OrganizationPlan(root="C:/Demo", scanned_files=(), entries=())  # type: ignore[arg-type]

        e1 = PlanEntry(root / "a.jpg", root / "Images" / "photo.jpg", "Images", PlanStatus.READY)
        e2 = PlanEntry(root / "b.jpg", root / "Images" / "photo.jpg", "Images", PlanStatus.READY)
        with self.assertRaises(ValueError):
            OrganizationPlan(root=root, scanned_files=(), entries=(e1, e2))

        if os.name == "nt":
            e3 = PlanEntry(
                root / "c.jpg", root / "Images" / "PHOTO.JPG", "Images", PlanStatus.READY
            )
            with self.assertRaises(ValueError):
                OrganizationPlan(root=root, scanned_files=(), entries=(e1, e3))


class TestPlanner(unittest.TestCase):
    def test_empty_directory_plan(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            plan = create_organization_plan(root)
            self.assertEqual(plan.total_scanned, 0)
            self.assertEqual(plan.entries, ())
            self.assertFalse(plan.has_errors)
            self.assertEqual(list(root.iterdir()), [])

    def test_plans_all_categories_and_unknown_without_modifying_disk(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            expected: dict[str, str] = {}
            for category, extensions in FILE_CATEGORIES.items():
                ext = sorted(extensions)[0]
                name = f"sample_{category.lower()}{ext}"
                _create_file(root, name, "hello")
                expected[name] = category
            _create_file(root, "mystery.xyz", "unknown")
            expected["mystery.xyz"] = "Others"
            (root / "ExistingSubdir").mkdir()

            before = sorted(p.name for p in root.iterdir())
            plan = create_organization_plan(root)
            after = sorted(p.name for p in root.iterdir())

            self.assertEqual(before, after)
            self.assertEqual(plan.total_scanned, len(expected))
            self.assertEqual(plan.ready_count, len(expected))
            self.assertFalse(plan.has_errors)
            for entry in plan.entries:
                self.assertEqual(entry.status, PlanStatus.READY)
                self.assertEqual(entry.category, expected[entry.source.name])
                self.assertEqual(entry.destination, root / entry.category / entry.source.name)
                self.assertIsNotNone(entry.source_identity)
                self.assertEqual(entry.size_bytes, len(entry.source.read_bytes()))

    def test_compound_extension_collision_naming(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            archives = root / "Archives"
            archives.mkdir()

            for ext in sorted(COMPOUND_EXTENSIONS):
                name = f"backup{ext}"
                _create_file(archives, name, "existing")
                _create_file(root, name, "incoming")

            _create_file(archives, "backup_1.tar.gz", "existing-1")

            plan = create_organization_plan(root)
            by_name = {entry.source.name: entry for entry in plan.entries}
            for ext in sorted(COMPOUND_EXTENSIONS):
                entry = by_name[f"backup{ext}"]
                self.assertEqual(entry.status, PlanStatus.RENAMED)
                self.assertTrue(entry.collision)
                expected_name = f"backup_2{ext}" if ext == ".tar.gz" else f"backup_1{ext}"
                self.assertEqual(entry.destination, archives / expected_name)
                self.assertEqual(entry.original_destination, archives / f"backup{ext}")

    def test_directory_collision_triggers_safe_rename(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            docs = root / "Documents"
            (docs / "report.pdf").mkdir(parents=True)
            _create_file(root, "report.pdf", "content")

            plan = create_organization_plan(root)
            self.assertEqual(plan.renamed_count, 1)
            self.assertEqual(plan.entries[0].destination, docs / "report_1.pdf")
            self.assertEqual(plan.entries[0].original_destination, docs / "report.pdf")

    def test_deterministic_ordering_independent_of_scan_order(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            items = []
            for name, category in (
                ("zeta.txt", "Documents"),
                ("Beta.jpg", "Images"),
                ("alpha.mp3", "Music"),
            ):
                p = _create_file(root, name, "x")
                items.append(FileItem(p, name, category, 1, _stat_identity(p)))

            plan_a = create_organization_plan(root, scanned_files=items)
            plan_b = create_organization_plan(root, scanned_files=reversed(items))

            self.assertEqual(plan_a, plan_b)
            self.assertEqual(
                [e.source.name for e in plan_a.entries],
                ["alpha.mp3", "Beta.jpg", "zeta.txt"],
            )

    def test_in_plan_reserved_collision_avoidance(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            p = _create_file(root, "photo.jpg", "data")
            ident = _stat_identity(p)
            dup_items = [
                FileItem(p, "photo.jpg", "Images", 4, ident),
                FileItem(p, "photo.jpg", "Images", 4, ident),
            ]
            plan = create_organization_plan(root, scanned_files=dup_items)
            destinations = [e.destination for e in plan.entries]
            self.assertEqual(
                destinations,
                [root / "Images" / "photo.jpg", root / "Images" / "photo_1.jpg"],
            )
            self.assertEqual(plan.entries[0].status, PlanStatus.READY)
            self.assertEqual(plan.entries[1].status, PlanStatus.RENAMED)

    def test_build_unique_destination_real_collision_reserved_and_os_error(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            _create_file(folder, "backup_1.tar.gz", "disk")
            reserved = {os.path.normcase(str(folder / "backup_2.tar.gz"))}
            candidate = build_unique_destination(folder, "backup.tar.gz", reserved)
            self.assertEqual(candidate, folder / "backup_3.tar.gz")

            with (
                patch(
                    "src.core.safe_fs._entry_exists_strict",
                    side_effect=OSError("Stat failed"),
                ),
                self.assertRaises(OSError),
            ):
                build_unique_destination(folder, "doc.pdf")

    def test_planner_rejects_nested_invalid_categories_and_bad_filename(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            sub = root / "Sub"
            sub.mkdir()
            nested = _create_file(sub, "nested.pdf", "nested")
            top = _create_file(root, "top.pdf", "top")
            ident = _stat_identity(top)

            items = [
                FileItem(nested, "nested.pdf", "Documents", 6, _stat_identity(nested)),
                FileItem(top, "top.pdf", "Documents/Nested", 3, ident),
                FileItem(top, "top.pdf", "Documents\\Nested", 3, ident),
                FileItem(top, "top.pdf", "../Escape", 3, ident),
                FileItem(top, "top.pdf", "NotACategory", 3, ident),
                FileItem(top, "sub/top.pdf", "Documents", 3, ident),
            ]
            plan = create_organization_plan(root, scanned_files=items)
            self.assertEqual(plan.invalid_count, 6)
            self.assertEqual(plan.ready_count, 0)
            self.assertEqual(len(plan.actionable_entries), 0)
            self.assertTrue(plan.has_errors)

    def test_planner_skips_missing_identity_and_source_os_error(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            f1 = _create_file(root, "no_id.pdf", "abc")
            f2 = _create_file(root, "err.pdf", "def")

            items = [
                FileItem(f1, "no_id.pdf", "Documents", 3, source_identity=None),
                FileItem(f2, "err.pdf", "Documents", 3, source_identity=_stat_identity(f2)),
            ]

            def fail_is_file(self_path: Path) -> bool:
                if self_path == f2:
                    raise PermissionError("Cannot inspect source")
                return True

            with patch.object(Path, "is_file", autospec=True, side_effect=fail_is_file):
                plan = create_organization_plan(root, scanned_files=items)

            by_name = {e.source.name: e for e in plan.entries}
            self.assertEqual(by_name["no_id.pdf"].status, PlanStatus.SKIPPED)
            self.assertIn("identity", by_name["no_id.pdf"].reason or "")
            self.assertEqual(by_name["err.pdf"].status, PlanStatus.SKIPPED)
            self.assertIn("Cannot inspect source", by_name["err.pdf"].reason or "")

    def test_planner_marks_destination_check_os_error_invalid(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            docs = root / "Documents"
            docs.mkdir()
            _create_file(root, "report.pdf", "data")

            real_scandir = os.scandir

            def fail_docs_scandir(path):
                if Path(path) == docs:
                    raise PermissionError("Cannot check destination")
                return real_scandir(path)

            with patch("src.core.planner.os.scandir", side_effect=fail_docs_scandir):
                plan = create_organization_plan(root)

            self.assertEqual(plan.invalid_count, 1)
            self.assertTrue(plan.has_errors)
            self.assertIn("Cannot check destination", plan.entries[0].reason or "")

    def test_planner_allows_linked_selected_root_and_rejects_descendant_link(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            docs = root / "Documents"
            docs.mkdir()
            _create_file(root, "report.pdf", "data")

            # Linked selected root alone is trusted and planned cleanly.
            def root_only(self_path: Path) -> bool:
                return self_path == root

            with patch.object(Path, "is_junction", autospec=True, side_effect=root_only):
                ok_plan = create_organization_plan(root)
            self.assertEqual(ok_plan.ready_count, 1)
            self.assertFalse(ok_plan.has_errors)

            # Linked descendant under the same linked root must be rejected.
            def root_and_descendant(self_path: Path) -> bool:
                return self_path in (root, docs)

            with patch.object(Path, "is_junction", autospec=True, side_effect=root_and_descendant):
                bad_plan = create_organization_plan(root)
            self.assertEqual(bad_plan.ready_count, 0)
            self.assertEqual(bad_plan.invalid_count, 1)
            self.assertIsNone(bad_plan.entries[0].destination)
            self.assertIn("junction", bad_plan.entries[0].reason or "")

    def test_planner_marks_file_as_category_dir_invalid(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            _create_file(root, "Documents", "not a dir")
            _create_file(root, "report.pdf", "data")

            plan = create_organization_plan(root)
            by_name = {e.source.name: e for e in plan.entries}
            self.assertEqual(plan.invalid_count, 1)
            self.assertEqual(by_name["report.pdf"].status, PlanStatus.INVALID)
            self.assertIn("not a directory", by_name["report.pdf"].reason or "")

    def test_planner_marks_outside_root_and_missing_source(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            outside = root.parent / "outside.pdf"
            missing = root / "gone.pdf"
            items = [
                FileItem(outside, "outside.pdf", "Documents", 1),
                FileItem(missing, "gone.pdf", "Documents", 1),
            ]
            plan = create_organization_plan(root, scanned_files=items)
            by_name = {e.source.name: e for e in plan.entries}
            self.assertEqual(by_name["outside.pdf"].status, PlanStatus.INVALID)
            self.assertEqual(by_name["gone.pdf"].status, PlanStatus.SKIPPED)

    def test_scan_folder_items_errors_and_unavailable_inode(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            (root / "Subfolder").mkdir()
            real = _create_file(root, "real.txt", "ok")

            items = scan_folder_items(root)
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0].path, real)
            self.assertIsNotNone(items[0].source_identity)

            # Inode 0 maps to source_identity=None safely.
            real_lstat = os.lstat

            def zero_inode_lstat(path):
                st = real_lstat(path)
                return type(
                    "FakeStat",
                    (),
                    {
                        "st_mode": st.st_mode,
                        "st_dev": st.st_dev,
                        "st_ino": 0,
                        "st_size": st.st_size,
                        "st_mtime_ns": st.st_mtime_ns,
                        "st_file_attributes": getattr(st, "st_file_attributes", 0),
                        "st_reparse_tag": getattr(st, "st_reparse_tag", 0),
                    },
                )()

            with patch("src.core.planner.os.lstat", side_effect=zero_inode_lstat):
                zero_items = scan_folder_items(root)
            self.assertEqual(len(zero_items), 1)
            self.assertIsNone(zero_items[0].source_identity)

            with (
                patch("src.core.planner.os.scandir", side_effect=PermissionError("Denied")),
                self.assertRaises(PermissionError),
            ):
                scan_folder_items(root)

            with (
                patch("src.core.planner.os.scandir", side_effect=OSError("IO failure")),
                self.assertRaises(OSError),
            ):
                scan_folder_items(root)

    @unittest.skipUnless(os.name == "nt", "Windows NTFS junctions only exist on Windows")
    def test_planner_real_junction_category_rejected_when_permitted(self):
        import _winapi

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            outside = Path(tempfile.mkdtemp())
            self.addCleanup(shutil.rmtree, outside, ignore_errors=True)
            junction = root / "Documents"
            try:
                _winapi.CreateJunction(str(outside), str(junction))
            except OSError as error:
                self.skipTest(
                    f"Creating Windows NTFS junctions is not permitted in this environment: {error}"
                )
            self.addCleanup(lambda: os.rmdir(junction) if junction.exists() else None)

            _create_file(root, "report.pdf", "data")
            plan = create_organization_plan(root)
            self.assertEqual(plan.invalid_count, 1)
            self.assertTrue(plan.has_errors)


class TestOrganizerService(unittest.TestCase):
    def test_scan_plan_execute_single_scan_and_undo(self):
        service = OrganizerService()
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            archives = root / "Archives"
            archives.mkdir()
            _create_file(archives, "backup.tar.gz", "existing archive")
            src_archive = _create_file(root, "backup.tar.gz", "new archive")
            src_doc = _create_file(root, "notes.txt", "hello notes")

            original_scandir = os.scandir
            root_scans = 0

            def count_scandir(path):
                nonlocal root_scans
                if Path(path) == root:
                    root_scans += 1
                return original_scandir(path)

            with patch("src.core.planner.os.scandir", side_effect=count_scandir):
                items = service.scan(root)
                plan = service.create_plan(root, scanned_files=items)
                moved = service.execute_plan(plan)

            self.assertEqual(root_scans, 1)
            self.assertEqual(len(moved), 2)
            self.assertFalse(src_archive.exists())
            self.assertFalse(src_doc.exists())
            self.assertEqual(
                (archives / "backup.tar.gz").read_text(encoding="utf-8"), "existing archive"
            )
            self.assertEqual(
                (archives / "backup_1.tar.gz").read_text(encoding="utf-8"), "new archive"
            )
            self.assertEqual(
                (root / "Documents" / "notes.txt").read_text(encoding="utf-8"), "hello notes"
            )

            restored = service.undo(moved, root=root)
            self.assertEqual(len(restored), 2)
            self.assertTrue(src_archive.exists())
            self.assertTrue(src_doc.exists())

    def test_execute_plan_skips_replaced_and_modified_sources(self):
        service = OrganizerService()
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            replaced = _create_file(root, "replaced.pdf", "original A")
            modified = _create_file(root, "modified.txt", "short")
            kept = _create_file(root, "kept.jpg", "photo")

            plan = service.create_plan(root)

            # Replace first file with a new inode.
            replaced.unlink()
            _create_file(root, "replaced.pdf", "different file B")

            # Modify second file in place (size changes).
            modified.write_text("much longer modified content", encoding="utf-8")

            moved = service.execute_plan(plan)
            self.assertEqual(len(moved), 1)
            self.assertEqual(moved[0]["source"], kept)
            self.assertEqual(replaced.read_text(encoding="utf-8"), "different file B")
            self.assertEqual(modified.read_text(encoding="utf-8"), "much longer modified content")
            self.assertFalse((root / "Documents" / "replaced.pdf").exists())
            self.assertFalse((root / "Documents" / "modified.txt").exists())

    @unittest.skipUnless(os.name == "nt", "Win32 verified-handle rename race")
    def test_execute_plan_skips_on_handle_level_identity_race(self):
        service = OrganizerService()
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            raced = _create_file(root, "a.pdf", "orig")
            kept = _create_file(root, "b.txt", "stay")

            plan = service.create_plan(root)
            real_move = _rename_windows_verified_handle

            def race_first(src: Path, dst: Path, expected_identity):
                if src == raced:
                    raise _SourceIdentityChangedError("Swapped before open")
                return real_move(src, dst, expected_identity)

            with patch("src.core.safe_fs._rename_windows_verified_handle", side_effect=race_first):
                moved = service.execute_plan(plan)

            self.assertEqual(len(moved), 1)
            self.assertEqual(moved[0]["source"], kept)
            self.assertTrue(raced.exists())

    def test_posix_identity_mismatch_skips_without_linking(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = _create_file(root, "a.pdf", "orig")
            destination = root / "Documents" / "a.pdf"
            destination.parent.mkdir()

            ident = _stat_identity(source).as_tuple()
            wrong_ident = (ident[0], ident[1] + 1, ident[2], ident[3])

            with (
                patch("src.core.safe_fs.os.name", "posix"),
                patch("src.core.safe_fs.os.supports_follow_symlinks", set()),
                patch("src.core.safe_fs.os.link") as mock_link,
                self.assertRaises(_SourceIdentityChangedError),
            ):
                _no_clobber_move(source, destination, expected_identity=wrong_ident)

            mock_link.assert_not_called()
            self.assertTrue(source.exists())
            self.assertFalse(destination.exists())

    @unittest.skipUnless(os.name == "nt", "Win32 verified-handle rename test")
    def test_windows_verified_handle_rename_checks_identity_and_no_clobber(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = _create_file(root, "doc.pdf", "hello")
            ident = _stat_identity(source).as_tuple()
            wrong_ident = (ident[0], ident[1] + 1, ident[2], ident[3])
            dst = root / "dst.pdf"

            with self.assertRaises(_SourceIdentityChangedError):
                _rename_windows_verified_handle(source, dst, wrong_ident)
            self.assertTrue(source.exists())
            self.assertFalse(dst.exists())

            existing = _create_file(root, "existing.pdf", "KEEP")
            with self.assertRaises(FileExistsError):
                _rename_windows_verified_handle(source, existing, ident)
            self.assertEqual(source.read_text(encoding="utf-8"), "hello")
            self.assertEqual(existing.read_text(encoding="utf-8"), "KEEP")

            _rename_windows_verified_handle(source, dst, ident)
            self.assertFalse(source.exists())
            self.assertEqual(dst.read_text(encoding="utf-8"), "hello")

    @unittest.skipUnless(os.name == "nt", "Win32 FILE_RENAME_INFO Unicode runtime test")
    def test_windows_verified_handle_rename_unicode_and_readonly(self):
        cases = [
            ("ascii", "simple_dir", "report.pdf"),
            ("bmp", "café_日本語", "résumé_naïve.txt"),
            ("emoji_file", "Images", "photo_\U0001f600_\U0001f389.jpg"),
            ("emoji_dir", "\U0001f4c1_folder", "document.pdf"),
            ("mixed", "résumé_\U0001f4c1", "naïve_\U0001f680_日本語.txt"),
        ]
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            for label, dir_name, file_name in cases:
                with self.subTest(case=label):
                    src = _create_file(root, f"src_{label}.txt", f"payload-{label}")
                    target_dir = root / dir_name
                    target_dir.mkdir(exist_ok=True)
                    dst = target_dir / file_name
                    ident = _stat_identity(src).as_tuple()

                    _rename_windows_verified_handle(src, dst, ident)
                    self.assertFalse(src.exists())
                    self.assertEqual(dst.read_text(encoding="utf-8"), f"payload-{label}")

            # Read-only source file moves cleanly via verified handle.
            ro_src = _create_file(root, "readonly.txt", "read only payload")
            os.chmod(ro_src, stat.S_IREAD)
            ro_dst = root / "readonly_moved.txt"
            try:
                _rename_windows_verified_handle(ro_src, ro_dst, _stat_identity(ro_src).as_tuple())
                self.assertFalse(ro_src.exists())
                self.assertEqual(ro_dst.read_text(encoding="utf-8"), "read only payload")
            finally:
                target = ro_dst if ro_dst.exists() else ro_src
                if target.exists():
                    os.chmod(target, stat.S_IWRITE | stat.S_IREAD)

    def test_cross_volume_move_identity_mismatch_never_creates_destination(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = _create_file(root, "src.bin", "untouched")
            destination = root / "dst.bin"
            ident = _stat_identity(source).as_tuple()
            wrong_ident = (ident[0], ident[1] + 1, ident[2], ident[3])

            real_open = os.open

            def fail_if_write_open(path, flags, *args):
                if str(path) == str(destination):
                    raise AssertionError("Destination must not be opened on identity mismatch")
                return real_open(path, flags, *args)

            with (
                patch("src.core.safe_fs.os.open", side_effect=fail_if_write_open),
                self.assertRaises(_SourceIdentityChangedError),
            ):
                _cross_volume_move_no_clobber(
                    source,
                    destination,
                    expected_identity=wrong_ident,
                )

            self.assertFalse(destination.exists())
            self.assertEqual(source.read_text(encoding="utf-8"), "untouched")

    def test_execute_plan_rolls_back_on_non_os_error(self):
        service = OrganizerService()
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            first = _create_file(root, "a.pdf", "first")
            second = _create_file(root, "b.pdf", "second")

            plan = service.create_plan(root)
            real_move_file = __import__("src.organizer", fromlist=["_move_file"])._move_file

            def fail_second_with_value_error(src, dst, *, expected_identity=None):
                if src == second:
                    raise ValueError("Unexpected non-OS error")
                real_move_file(src, dst, expected_identity=expected_identity)

            with (
                patch("src.core.safe_fs._move_file", side_effect=fail_second_with_value_error),
                self.assertRaises(ValueError) as context,
            ):
                service.execute_plan(plan)

            self.assertIn("Unexpected non-OS error", str(context.exception))
            self.assertEqual(first.read_text(encoding="utf-8"), "first")
            self.assertEqual(second.read_text(encoding="utf-8"), "second")
            self.assertFalse((root / "Documents" / "a.pdf").exists())
            self.assertFalse((root / "Documents" / "b.pdf").exists())

    def test_execute_plan_detects_new_collision_and_rolls_back(self):
        service = OrganizerService()
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            first = _create_file(root, "a.pdf", "first")
            second = _create_file(root, "b.pdf", "second")

            plan = service.create_plan(root)
            self.assertEqual(plan.ready_count, 2)

            docs = root / "Documents"
            docs.mkdir()
            competitor = _create_file(docs, "b.pdf", "competitor")

            with self.assertRaises(FileExistsError):
                service.execute_plan(plan)

            self.assertEqual(first.read_text(encoding="utf-8"), "first")
            self.assertEqual(second.read_text(encoding="utf-8"), "second")
            self.assertEqual(competitor.read_text(encoding="utf-8"), "competitor")

    def test_execute_plan_reports_partial_rollback_failure(self):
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

            # Move a.pdf and b.pdf, then block rollback of a.pdf only while
            # allowing b.pdf to be restored cleanly when c.pdf collides.
            real_move_file = __import__("src.organizer", fromlist=["_move_file"])._move_file

            def move_then_block_first_rollback(src, dst, *, expected_identity=None):
                real_move_file(src, dst, expected_identity=expected_identity)
                if src == first:
                    _create_file(root, "a.pdf", "blocking file")

            with (
                patch("src.core.safe_fs._move_file", side_effect=move_then_block_first_rollback),
                self.assertRaises(PlanExecutionError) as context,
            ):
                service.execute_plan(plan)

            error = context.exception
            self.assertIsInstance(error.__cause__, FileExistsError)
            self.assertEqual([m["source"] for m in error.moved_files], [first, second])
            self.assertEqual([r["source"] for r in error.restored_files], [second])
            self.assertEqual([u["source"] for u in error.unrestored_files], [first])
            # b.pdf was restored; a.pdf's competing file and c.pdf's competitor stay intact.
            self.assertEqual(second.read_text(encoding="utf-8"), "second")
            self.assertFalse((docs / "b.pdf").exists())
            self.assertEqual(first.read_text(encoding="utf-8"), "blocking file")
            self.assertEqual((docs / "a.pdf").read_text(encoding="utf-8"), "first")
            self.assertEqual(third.read_text(encoding="utf-8"), "third")
            self.assertEqual(competitor.read_text(encoding="utf-8"), "competitor")

    def test_execute_plan_skips_source_that_disappears_after_planning(self):
        service = OrganizerService()
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            gone = _create_file(root, "gone.pdf", "bye")
            kept = _create_file(root, "kept.txt", "stay")

            plan = service.create_plan(root)
            gone.unlink()

            moved = service.execute_plan(plan)
            self.assertEqual(len(moved), 1)
            self.assertEqual(moved[0]["source"], kept)
            self.assertTrue((root / "Documents" / "kept.txt").exists())

    def test_execute_plan_rejects_crafted_invalid_plans(self):
        service = OrganizerService()
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            sub = root / "Sub"
            sub.mkdir()
            nested = _create_file(sub, "doc.pdf", "nested")
            source = _create_file(root, "doc.pdf", "data")
            ident = _stat_identity(source)

            bad_plans = [
                # Missing source_identity.
                OrganizationPlan(
                    root=root,
                    scanned_files=(),
                    entries=(
                        PlanEntry(
                            source, root / "Documents" / "doc.pdf", "Documents", PlanStatus.READY
                        ),
                    ),
                ),
                # Nested source.
                OrganizationPlan(
                    root=root,
                    scanned_files=(),
                    entries=(
                        PlanEntry(
                            nested,
                            root / "Documents" / "doc.pdf",
                            "Documents",
                            PlanStatus.READY,
                            source_identity=_stat_identity(nested),
                        ),
                    ),
                ),
                # Source outside root.
                OrganizationPlan(
                    root=root,
                    scanned_files=(),
                    entries=(
                        PlanEntry(
                            root.parent / "doc.pdf",
                            root / "Documents" / "doc.pdf",
                            "Documents",
                            PlanStatus.READY,
                            source_identity=ident,
                        ),
                    ),
                ),
                # Category traversal / nested / unknown.
                OrganizationPlan(
                    root=root,
                    scanned_files=(),
                    entries=(
                        PlanEntry(
                            source,
                            root / "Documents" / "Nested" / "doc.pdf",
                            "Documents/Nested",
                            PlanStatus.READY,
                            source_identity=ident,
                        ),
                    ),
                ),
                OrganizationPlan(
                    root=root,
                    scanned_files=(),
                    entries=(
                        PlanEntry(
                            source,
                            root / "UnknownCat" / "doc.pdf",
                            "UnknownCat",
                            PlanStatus.READY,
                            source_identity=ident,
                        ),
                    ),
                ),
                # Mismatched destination parent.
                OrganizationPlan(
                    root=root,
                    scanned_files=(),
                    entries=(
                        PlanEntry(
                            source,
                            root / "Documents" / "Nested" / "doc.pdf",
                            "Documents",
                            PlanStatus.READY,
                            source_identity=ident,
                        ),
                    ),
                ),
                # Destination outside root.
                OrganizationPlan(
                    root=root,
                    scanned_files=(),
                    entries=(
                        PlanEntry(
                            source,
                            root.parent / "escape.pdf",
                            "Documents",
                            PlanStatus.READY,
                            source_identity=ident,
                        ),
                    ),
                ),
            ]

            for bad_plan in bad_plans:
                with self.subTest(entry=bad_plan.entries[0]), self.assertRaises(OSError):
                    service.execute_plan(bad_plan)
            self.assertTrue(source.exists())
            self.assertTrue(nested.exists())
