"""
File Organizer - Comprehensive Organizer Test Suite

This module validates the filesystem logic used by the File Organizer
application.

Test coverage includes:
    - File category detection.
    - Case-insensitive extensions.
    - Compound archive extensions.
    - Files without extensions.
    - Hidden files.
    - Folder scanning.
    - Directory and symbolic-link safety.
    - Stable file ordering.
    - Unique filename generation.
    - Filename collision handling.
    - File organization.
    - Content preservation.
    - Non-recursive processing.
    - Rollback after partial failures.
    - Undo operations.
    - Existing-file protection.
    - Filesystem error handling.
    - String and Path compatibility.

The tests intentionally preserve the existing public API and behavior.
"""

from __future__ import annotations

import errno
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from src.organizer import (
    CATEGORY_ORDER,
    COMPOUND_EXTENSIONS,
    EXTENSION_TO_CATEGORY,
    FILE_CATEGORIES,
    _cross_volume_move_no_clobber,
    _entry_exists_strict,
    _get_destination_path,
    _is_junction,
    _is_link_or_junction,
    _is_safe_destination_file,
    _is_safe_regular_file,
    _move_file,
    _no_clobber_move,
    _open_source_windows_no_follow,
    _path_exists,
    _record_paths,
    _resolve_restore_boundary,
    _rollback_moves,
    _safe_category_directory,
    _split_filename,
    _unlink_if_same_file,
    _UnsafeCategoryPathError,
    _validate_directory_chain,
    _validate_folder,
    get_category,
    get_files,
    get_unique_path,
    organize_folder,
    undo_organization,
)

# ============================================================================
# TEST HELPERS
# ============================================================================


def remove_path(path: Path) -> None:
    """
    Remove a file, directory, or symbolic link if it exists.

    This helper is used only for test cleanup.
    """
    try:
        if path.is_symlink() or path.is_file():
            path.unlink()
        elif path.is_dir():
            shutil.rmtree(path)
    except FileNotFoundError:
        pass


def create_file(
    folder: Path,
    filename: str,
    content: str = "",
) -> Path:
    """
    Create a test file and return its path.
    """
    path = folder / filename
    path.write_text(content, encoding="utf-8")
    return path


# ============================================================================
# CATEGORY TESTS
# ============================================================================


class TestGetCategory(unittest.TestCase):
    def test_image_file(self):
        self.assertEqual(
            get_category(Path("photo.jpg")),
            "Images",
        )

    def test_document_file(self):
        self.assertEqual(
            get_category(Path("report.pdf")),
            "Documents",
        )

    def test_video_file(self):
        self.assertEqual(
            get_category(Path("movie.mp4")),
            "Videos",
        )

    def test_music_file(self):
        self.assertEqual(
            get_category(Path("song.mp3")),
            "Music",
        )

    def test_archive_file(self):
        self.assertEqual(
            get_category(Path("backup.zip")),
            "Archives",
        )

    def test_program_file(self):
        self.assertEqual(
            get_category(Path("program.py")),
            "Programs",
        )

    def test_unknown_file(self):
        self.assertEqual(
            get_category(Path("unknown.xyz")),
            "Others",
        )

    def test_uppercase_extension(self):
        self.assertEqual(
            get_category(Path("PHOTO.JPG")),
            "Images",
        )

    def test_compound_archive_extension(self):
        self.assertEqual(
            get_category(Path("backup.tar.gz")),
            "Archives",
        )

    def test_tar_bz2_archive(self):
        self.assertEqual(
            get_category(Path("backup.tar.bz2")),
            "Archives",
        )

    def test_tar_xz_archive(self):
        self.assertEqual(
            get_category(Path("backup.tar.xz")),
            "Archives",
        )

    def test_file_without_extension(self):
        self.assertEqual(
            get_category(Path("README")),
            "Others",
        )

    def test_hidden_file(self):
        self.assertEqual(
            get_category(Path(".gitignore")),
            "Others",
        )

    def test_extension_with_mixed_case(self):
        self.assertEqual(
            get_category(Path("PHOTO.JpG")),
            "Images",
        )

    def test_path_object_with_nested_path(self):
        self.assertEqual(
            get_category(Path("some_folder") / "photo.PNG"),
            "Images",
        )

    def test_unknown_compound_extension(self):
        self.assertEqual(
            get_category(Path("archive.tar.unknown")),
            "Others",
        )

    def test_all_registered_extensions_have_categories(self):
        for category, extensions in FILE_CATEGORIES.items():
            for extension in extensions:
                with self.subTest(
                    category=category,
                    extension=extension,
                ):
                    self.assertEqual(
                        get_category(Path(f"example{extension}")),
                        category,
                    )

    def test_registered_extensions_are_case_insensitive(self):
        for category, extensions in FILE_CATEGORIES.items():
            for extension in extensions:
                uppercase_extension = extension.upper()

                with self.subTest(
                    category=category,
                    extension=extension,
                ):
                    self.assertEqual(
                        get_category(Path(f"example{uppercase_extension}")),
                        category,
                    )

    def test_compound_extensions_are_case_insensitive(self):
        for extension in COMPOUND_EXTENSIONS:
            with self.subTest(extension=extension):
                self.assertEqual(
                    get_category(Path(f"backup{extension.upper()}")),
                    "Archives",
                )

    def test_filename_with_multiple_dots(self):
        self.assertEqual(
            get_category(Path("my.final.photo.jpg")),
            "Images",
        )

    def test_filename_with_dot_in_parent_directory(self):
        self.assertEqual(
            get_category(Path("folder.with.dots") / "report.pdf"),
            "Documents",
        )

    def test_directory_like_name_does_not_matter(self):
        self.assertEqual(
            get_category(Path("folder") / "archive.tar.gz"),
            "Archives",
        )

    def test_empty_suffix_is_others(self):
        self.assertEqual(
            get_category(Path("filename")),
            "Others",
        )

    def test_dot_only_filename_is_others(self):
        self.assertEqual(
            get_category(Path(".")),
            "Others",
        )

    def test_extension_lookup_matches_public_mapping(self):
        for extension, category in EXTENSION_TO_CATEGORY.items():
            with self.subTest(
                extension=extension,
                category=category,
            ):
                self.assertEqual(
                    get_category(Path(f"test{extension}")),
                    category,
                )


# ============================================================================
# GET FILES TESTS
# ============================================================================


class TestGetFiles(unittest.TestCase):
    def test_returns_only_files(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            (folder / "photo.jpg").touch()
            (folder / "document.pdf").touch()
            (folder / "subfolder").mkdir()

            files = get_files(folder)

            file_names = {file.name for file in files}

            self.assertEqual(
                file_names,
                {
                    "photo.jpg",
                    "document.pdf",
                },
            )

    def test_empty_folder(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            files = get_files(temp_dir)

            self.assertEqual(
                files,
                [],
            )

    def test_missing_folder(self):
        missing_folder = (
            Path(tempfile.gettempdir()) / "python_file_organizer_folder_that_does_not_exist"
        )

        remove_path(missing_folder)

        with self.assertRaises(FileNotFoundError):
            get_files(missing_folder)

    def test_path_is_not_directory(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            file_path = Path(temp_dir) / "file.txt"
            file_path.touch()

            with self.assertRaises(NotADirectoryError):
                get_files(file_path)

    def test_accepts_path_object(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            file_path = folder / "photo.jpg"
            file_path.touch()

            files = get_files(folder)

            self.assertEqual(
                files,
                [file_path],
            )

    def test_accepts_string_path(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            file_path = folder / "photo.jpg"
            file_path.touch()

            files = get_files(str(folder))

            self.assertEqual(
                files,
                [file_path],
            )

    def test_files_are_sorted_case_insensitively(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            (folder / "zebra.txt").touch()
            (folder / "Apple.txt").touch()
            (folder / "banana.txt").touch()

            files = get_files(folder)

            self.assertEqual(
                [file.name for file in files],
                [
                    "Apple.txt",
                    "banana.txt",
                    "zebra.txt",
                ],
            )

    def test_ignores_directories(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            (folder / "document.pdf").touch()
            (folder / "Documents").mkdir()
            (folder / "Images").mkdir()

            files = get_files(folder)

            self.assertEqual(
                files,
                [folder / "document.pdf"],
            )

    def test_ignores_symbolic_files_when_supported(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            real_file = folder / "real.txt"
            real_file.touch()

            link = folder / "linked.txt"

            try:
                link.symlink_to(real_file)
            except (OSError, NotImplementedError):
                self.skipTest("Symbolic links are not available.")

            files = get_files(folder)

            self.assertEqual(
                files,
                [real_file],
            )

    def test_get_files_permission_error(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            with (
                patch(
                    "src.core.safe_fs.Path.iterdir",
                    side_effect=PermissionError("Permission denied"),
                ),
                self.assertRaises(PermissionError),
            ):
                get_files(folder)

    def test_get_files_os_error(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            with (
                patch(
                    "src.core.safe_fs.Path.iterdir",
                    side_effect=OSError("Filesystem failure"),
                ),
                self.assertRaises(OSError) as context,
            ):
                get_files(folder)

            self.assertIn(
                "Could not read the selected folder",
                str(context.exception),
            )

    def test_nested_files_are_not_returned(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            nested = folder / "nested"
            nested.mkdir()

            (nested / "hidden.jpg").touch()
            (folder / "visible.jpg").touch()

            files = get_files(folder)

            self.assertEqual(
                files,
                [folder / "visible.jpg"],
            )

    def test_hidden_regular_file_is_returned(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            hidden = folder / ".secret"
            hidden.touch()

            files = get_files(folder)

            self.assertEqual(
                files,
                [hidden],
            )

    def test_many_files_are_sorted_deterministically(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            names = [
                "z.txt",
                "A.txt",
                "m.txt",
                "B.txt",
                "a.txt",
            ]

            for name in names:
                (folder / name).touch()

            files = get_files(folder)

            actual_names = [file.name for file in files]

            # Windows normally uses a case-insensitive filesystem, so
            # "A.txt" and "a.txt" cannot exist as two independent files.
            # Build the expected result from the files that actually exist.
            expected_names = sorted(
                {file.name for file in folder.iterdir() if file.is_file()},
                key=str.casefold,
            )

            self.assertEqual(
                actual_names,
                expected_names,
            )


# ============================================================================
# UNIQUE PATH TESTS
# ============================================================================


class TestGetUniquePath(unittest.TestCase):
    def test_returns_unique_filename(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            result = get_unique_path(
                folder,
                "photo.jpg",
            )

            self.assertEqual(
                result,
                folder / "photo_1.jpg",
            )

    def test_skips_existing_names(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            (folder / "photo_1.jpg").touch()
            (folder / "photo_2.jpg").touch()

            result = get_unique_path(
                folder,
                "photo.jpg",
            )

            self.assertEqual(
                result,
                folder / "photo_3.jpg",
            )

    def test_unique_name_without_extension(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            result = get_unique_path(
                folder,
                "README",
            )

            self.assertEqual(
                result,
                folder / "README_1",
            )

    def test_original_name_is_not_returned_when_it_exists(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            (folder / "photo.jpg").touch()

            result = get_unique_path(
                folder,
                "photo.jpg",
            )

            self.assertNotEqual(
                result,
                folder / "photo.jpg",
            )

            self.assertEqual(
                result,
                folder / "photo_1.jpg",
            )

    def test_multiple_existing_names_are_skipped(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            for number in range(1, 6):
                (folder / f"file_{number}.txt").touch()

            result = get_unique_path(
                folder,
                "file.txt",
            )

            self.assertEqual(
                result,
                folder / "file_6.txt",
            )

    def test_path_object_filename(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            result = get_unique_path(
                folder,
                Path("photo.jpg"),
            )

            self.assertEqual(
                result,
                folder / "photo_1.jpg",
            )

    def test_collision_with_directory(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            (folder / "photo_1.jpg").mkdir()

            result = get_unique_path(
                folder,
                "photo.jpg",
            )

            self.assertEqual(
                result,
                folder / "photo_2.jpg",
            )

    def test_collision_with_symbolic_link_when_supported(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            target = folder / "target.txt"
            target.touch()

            link = folder / "photo_1.jpg"

            try:
                link.symlink_to(target)
            except (OSError, NotImplementedError):
                self.skipTest("Symbolic links are not available.")

            result = get_unique_path(
                folder,
                "photo.jpg",
            )

            self.assertEqual(
                result,
                folder / "photo_2.jpg",
            )

    def test_compound_extension_preserves_filename_suffix_behavior(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            result = get_unique_path(
                folder,
                "backup.tar.gz",
            )

            self.assertEqual(
                result,
                folder / "backup.tar_1.gz",
            )


# ============================================================================
# FILENAME SPLITTING TESTS
# ============================================================================


class TestSplitFilename(unittest.TestCase):
    def test_compound_extension(self):
        self.assertEqual(
            _split_filename("archive.tar.gz"),
            ("archive", ".tar.gz"),
        )

    def test_second_compound_extension(self):
        self.assertEqual(
            _split_filename("backup.tar.bz2"),
            ("backup", ".tar.bz2"),
        )

    def test_compound_extension_is_case_insensitive(self):
        self.assertEqual(
            _split_filename("BACKUP.TAR.GZ"),
            ("BACKUP", ".TAR.GZ"),
        )

    def test_regular_extension(self):
        self.assertEqual(
            _split_filename("photo.jpg"),
            ("photo", ".jpg"),
        )

    def test_filename_without_extension(self):
        self.assertEqual(
            _split_filename("README"),
            ("README", ""),
        )

    def test_multiple_dots_without_known_compound_extension(self):
        self.assertEqual(
            _split_filename("report.final.pdf"),
            ("report.final", ".pdf"),
        )


# ============================================================================
# ORGANIZATION TESTS
# ============================================================================


class TestOrganizeFolder(unittest.TestCase):
    def test_organizes_files_into_categories(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            (folder / "photo.jpg").touch()
            (folder / "document.pdf").touch()
            (folder / "song.mp3").touch()
            (folder / "movie.mp4").touch()
            (folder / "archive.zip").touch()
            (folder / "program.py").touch()
            (folder / "unknown.xyz").touch()

            moved_files = organize_folder(folder)

            self.assertEqual(
                len(moved_files),
                7,
            )

            self.assertTrue((folder / "Images" / "photo.jpg").exists())

            self.assertTrue((folder / "Documents" / "document.pdf").exists())

            self.assertTrue((folder / "Music" / "song.mp3").exists())

            self.assertTrue((folder / "Videos" / "movie.mp4").exists())

            self.assertTrue((folder / "Archives" / "archive.zip").exists())

            self.assertTrue((folder / "Programs" / "program.py").exists())

            self.assertTrue((folder / "Others" / "unknown.xyz").exists())

            self.assertFalse((folder / "photo.jpg").exists())

    def test_organize_empty_folder(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            moved_files = organize_folder(temp_dir)

            self.assertEqual(
                moved_files,
                [],
            )

    def test_handles_duplicate_filename(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            images_folder = folder / "Images"
            images_folder.mkdir()

            existing_file = images_folder / "photo.jpg"
            existing_file.touch()

            source_file = folder / "photo.jpg"
            source_file.touch()

            moved_files = organize_folder(folder)

            self.assertEqual(
                len(moved_files),
                1,
            )

            self.assertTrue((images_folder / "photo_1.jpg").exists())

            self.assertTrue(existing_file.exists())

            self.assertFalse(source_file.exists())

    def test_returned_move_information_is_correct(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            source = folder / "document.pdf"
            source.touch()

            moved_files = organize_folder(folder)

            self.assertEqual(
                len(moved_files),
                1,
            )

            item = moved_files[0]

            self.assertEqual(
                item["source"],
                source,
            )

            self.assertEqual(
                item["category"],
                "Documents",
            )

            self.assertEqual(
                item["destination"],
                (folder / "Documents" / "document.pdf"),
            )

    def test_organize_does_not_process_subdirectories(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            subfolder = folder / "Subfolder"
            subfolder.mkdir()

            nested_file = subfolder / "photo.jpg"
            nested_file.touch()

            moved_files = organize_folder(folder)

            self.assertEqual(
                moved_files,
                [],
            )

            self.assertTrue(nested_file.exists())

    def test_organize_creates_only_required_category_folder(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            (folder / "photo.jpg").touch()

            organize_folder(folder)

            self.assertTrue((folder / "Images").is_dir())

            self.assertFalse((folder / "Documents").exists())

            self.assertFalse((folder / "Videos").exists())

            self.assertFalse((folder / "Music").exists())

    def test_organize_multiple_files_same_category(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            (folder / "photo1.jpg").touch()
            (folder / "photo2.png").touch()
            (folder / "photo3.gif").touch()

            moved_files = organize_folder(folder)

            self.assertEqual(
                len(moved_files),
                3,
            )

            images_folder = folder / "Images"

            self.assertTrue((images_folder / "photo1.jpg").exists())

            self.assertTrue((images_folder / "photo2.png").exists())

            self.assertTrue((images_folder / "photo3.gif").exists())

    def test_organize_accepts_string_path(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            source = folder / "document.pdf"
            source.touch()

            moved_files = organize_folder(str(folder))

            self.assertEqual(
                len(moved_files),
                1,
            )

            self.assertTrue((folder / "Documents" / "document.pdf").exists())

    def test_organize_missing_folder(self):
        missing_folder = (
            Path(tempfile.gettempdir()) / "python_file_organizer_organize_missing_folder"
        )

        remove_path(missing_folder)

        with self.assertRaises(FileNotFoundError):
            organize_folder(missing_folder)

    def test_organize_path_that_is_file(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            file_path = Path(temp_dir) / "document.pdf"
            file_path.touch()

            with self.assertRaises(NotADirectoryError):
                organize_folder(file_path)

    def test_organize_failure_rolls_back_previous_moves(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            first_file = folder / "first.pdf"
            second_file = folder / "second.pdf"

            first_file.write_text(
                "first",
                encoding="utf-8",
            )
            second_file.write_text(
                "second",
                encoding="utf-8",
            )

            original_move = _no_clobber_move
            call_count = 0

            def failing_move(
                source,
                destination,
            ):
                nonlocal call_count

                call_count += 1

                if call_count == 2:
                    raise OSError("Simulated move failure")

                return original_move(
                    source,
                    destination,
                )

            with (
                patch(
                    "src.core.safe_fs._no_clobber_move",
                    side_effect=failing_move,
                ),
                self.assertRaises(OSError),
            ):
                organize_folder(folder)

            self.assertTrue(first_file.exists())

            self.assertTrue(second_file.exists())

            self.assertEqual(
                first_file.read_text(encoding="utf-8"),
                "first",
            )

            self.assertEqual(
                second_file.read_text(encoding="utf-8"),
                "second",
            )

    def test_rollback_skips_invalid_history_entry(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            destination = folder / "Documents" / "document.pdf"
            destination.parent.mkdir()

            destination.touch()

            moved_files = [
                {},
                {
                    "source": None,
                    "destination": destination,
                },
                {
                    "source": folder / "document.pdf",
                },
            ]

            _rollback_moves(moved_files)

            self.assertTrue(destination.exists())

    def test_rollback_skips_symbolic_destination(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            real_target = folder / "real.txt"
            real_target.touch()

            destination = folder / "Documents" / "document.pdf"
            destination.parent.mkdir()

            try:
                destination.symlink_to(real_target)
            except (OSError, NotImplementedError):
                self.skipTest("Symbolic links are not available.")

            source = folder / "document.pdf"

            moved_files = [
                {
                    "source": source,
                    "destination": destination,
                    "category": "Documents",
                }
            ]

            _rollback_moves(moved_files)

            self.assertTrue(destination.is_symlink())
            self.assertFalse(source.exists())

    def test_organize_move_failure_on_first_file(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            source = folder / "document.pdf"
            source.touch()

            with (
                patch(
                    "src.core.safe_fs._no_clobber_move",
                    side_effect=OSError("Simulated failure"),
                ),
                self.assertRaises(OSError),
            ):
                organize_folder(folder)

            self.assertTrue(source.exists())

    def test_organize_handles_shutil_error(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            source = folder / "document.pdf"
            source.touch()

            with (
                patch(
                    "src.core.safe_fs._no_clobber_move",
                    side_effect=shutil.Error("Simulated shutil failure"),
                ),
                self.assertRaises(shutil.Error),
            ):
                organize_folder(folder)

            self.assertTrue(source.exists())

    def test_organize_preserves_file_content(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            source = folder / "document.txt"
            content = "Important content."

            source.write_text(
                content,
                encoding="utf-8",
            )

            moved_files = organize_folder(folder)

            self.assertEqual(
                len(moved_files),
                1,
            )

            destination = folder / "Documents" / "document.txt"

            self.assertTrue(destination.exists())

            self.assertEqual(
                destination.read_text(encoding="utf-8"),
                content,
            )

    def test_organize_duplicate_multiple_times(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            images = folder / "Images"
            images.mkdir()

            (images / "photo.jpg").touch()
            (images / "photo_1.jpg").touch()
            (images / "photo_2.jpg").touch()

            source = folder / "photo.jpg"
            source.touch()

            moved_files = organize_folder(folder)

            self.assertEqual(
                len(moved_files),
                1,
            )

            self.assertTrue((images / "photo_3.jpg").exists())

    def test_organize_does_not_overwrite_existing_files(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            images = folder / "Images"
            images.mkdir()

            existing = images / "photo.jpg"
            existing.write_text(
                "existing",
                encoding="utf-8",
            )

            source = folder / "photo.jpg"
            source.write_text(
                "new",
                encoding="utf-8",
            )

            organize_folder(folder)

            self.assertEqual(
                existing.read_text(encoding="utf-8"),
                "existing",
            )

            self.assertTrue((images / "photo_1.jpg").exists())

    def test_rollback_skips_missing_destination(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            source = folder / "document.pdf"

            moved_files = [
                {
                    "source": source,
                    "destination": (folder / "Documents" / "document.pdf"),
                    "category": "Documents",
                }
            ]

            _rollback_moves(moved_files)

            self.assertFalse(source.exists())

    def test_rollback_does_not_overwrite_source(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            source = folder / "document.pdf"
            source.write_text(
                "original",
                encoding="utf-8",
            )

            destination_folder = folder / "Documents"
            destination_folder.mkdir()

            destination = destination_folder / "document.pdf"
            destination.write_text(
                "organized",
                encoding="utf-8",
            )

            moved_files = [
                {
                    "source": source,
                    "destination": destination,
                    "category": "Documents",
                }
            ]

            _rollback_moves(moved_files)

            self.assertEqual(
                source.read_text(encoding="utf-8"),
                "original",
            )

            self.assertEqual(
                destination.read_text(encoding="utf-8"),
                "organized",
            )

    def test_rollback_handles_move_failure(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            source = folder / "document.pdf"

            destination_folder = folder / "Documents"
            destination_folder.mkdir()

            destination = destination_folder / "document.pdf"
            destination.touch()

            moved_files = [
                {
                    "source": source,
                    "destination": destination,
                    "category": "Documents",
                }
            ]

            with patch(
                "src.core.safe_fs._no_clobber_move",
                side_effect=OSError("Rollback failure"),
            ):
                _rollback_moves(moved_files)

            self.assertTrue(destination.exists())

    def test_organize_preserves_unicode_filename(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            source = folder / "résumé.pdf"
            source.write_text(
                "Unicode filename test.",
                encoding="utf-8",
            )

            moved_files = organize_folder(folder)

            self.assertEqual(
                len(moved_files),
                1,
            )

            destination = folder / "Documents" / "résumé.pdf"

            self.assertTrue(destination.exists())

            self.assertEqual(
                destination.read_text(encoding="utf-8"),
                "Unicode filename test.",
            )

    def test_organize_preserves_empty_file(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            source = folder / "empty.txt"
            source.touch()

            organize_folder(folder)

            destination = folder / "Documents" / "empty.txt"

            self.assertTrue(destination.exists())

            self.assertEqual(
                destination.stat().st_size,
                0,
            )

    def test_organize_does_not_create_unused_categories(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            source = folder / "readme.txt"
            source.touch()

            organize_folder(folder)

            created_categories = {path.name for path in folder.iterdir() if path.is_dir()}

            self.assertEqual(
                created_categories,
                {"Documents"},
            )

    def test_organize_result_order_matches_scan_order(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            create_file(folder, "z.pdf", "z")
            create_file(folder, "A.pdf", "a")
            create_file(folder, "m.pdf", "m")

            moved_files = organize_folder(folder)

            self.assertEqual(
                [Path(item["source"]).name for item in moved_files],
                [
                    "A.pdf",
                    "m.pdf",
                    "z.pdf",
                ],
            )

    def test_organize_symbolic_file_is_ignored_when_supported(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            real_file = folder / "real.pdf"
            real_file.touch()

            link = folder / "linked.pdf"

            try:
                link.symlink_to(real_file)
            except (OSError, NotImplementedError):
                self.skipTest("Symbolic links are not available.")

            moved_files = organize_folder(folder)

            self.assertEqual(
                len(moved_files),
                1,
            )

            self.assertTrue((folder / "Documents" / "real.pdf").exists())

            self.assertTrue(link.is_symlink())

    def test_organize_existing_category_directory_is_reused(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            documents = folder / "Documents"
            documents.mkdir()

            source = folder / "report.pdf"
            source.touch()

            organize_folder(folder)

            self.assertTrue(documents.is_dir())

            self.assertTrue((documents / "report.pdf").exists())

    def test_organize_rejects_category_symlink_when_supported(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            outside = Path(tempfile.mkdtemp())
            self.addCleanup(
                shutil.rmtree,
                outside,
                ignore_errors=True,
            )

            documents_link = folder / "Documents"

            try:
                documents_link.symlink_to(
                    outside,
                    target_is_directory=True,
                )
            except (OSError, NotImplementedError):
                self.skipTest("Symbolic links are not available.")

            source = folder / "report.pdf"
            source.touch()

            with self.assertRaises(OSError):
                organize_folder(folder)

            self.assertTrue(source.exists())

            self.assertFalse((outside / "report.pdf").exists())

    def test_organize_does_not_overwrite_destination_after_collision_check(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            source = folder / "document.pdf"
            source.write_text(
                "source",
                encoding="utf-8",
            )

            documents = folder / "Documents"
            documents.mkdir()

            destination = documents / "document.pdf"

            def create_destination_after_check(path: Path) -> bool:
                if path == destination:
                    destination.write_text(
                        "pre-existing",
                        encoding="utf-8",
                    )
                return False

            with (
                patch(
                    "src.core.safe_fs._entry_exists_strict",
                    side_effect=create_destination_after_check,
                ),
                self.assertRaises(FileExistsError),
            ):
                organize_folder(folder)

            self.assertTrue(source.exists())
            self.assertEqual(
                source.read_text(encoding="utf-8"),
                "source",
            )
            self.assertEqual(
                destination.read_text(encoding="utf-8"),
                "pre-existing",
            )

    def test_safe_category_directory_handles_os_error(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            with (
                patch(
                    "src.core.safe_fs.Path.mkdir",
                    side_effect=OSError("Filesystem failure"),
                ),
                self.assertRaises(OSError) as context,
            ):
                _safe_category_directory(
                    folder,
                    "Documents",
                )

            self.assertIn(
                "Could not create category directory",
                str(context.exception),
            )

    def test_category_order_preserves_expected_order(self):
        self.assertEqual(
            CATEGORY_ORDER,
            [
                "Images",
                "Documents",
                "Videos",
                "Music",
                "Archives",
                "Programs",
                "Others",
            ],
        )

    def test_get_unique_path_treats_broken_symlink_as_collision(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            broken_link = folder / "photo_1.jpg"
            missing_target = folder / "does_not_exist.txt"

            try:
                broken_link.symlink_to(missing_target)
            except (OSError, NotImplementedError):
                self.skipTest("Symbolic links are not available.")

            result = get_unique_path(
                folder,
                "photo.jpg",
            )

            self.assertEqual(
                result,
                folder / "photo_2.jpg",
            )

    def test_organize_rejects_broken_category_symlink(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            documents_link = folder / "Documents"
            missing_target = folder / "missing_documents"

            try:
                documents_link.symlink_to(
                    missing_target,
                    target_is_directory=True,
                )
            except (OSError, NotImplementedError):
                self.skipTest("Symbolic links are not available.")

            source = folder / "report.pdf"
            source.touch()

            with self.assertRaises(OSError):
                organize_folder(folder)

            self.assertTrue(source.exists())

    def test_organize_hidden_file(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            source = folder / ".hidden.txt"
            source.write_text(
                "hidden",
                encoding="utf-8",
            )

            moved_files = organize_folder(folder)

            self.assertEqual(
                len(moved_files),
                1,
            )

            destination = folder / "Documents" / ".hidden.txt"

            self.assertTrue(destination.exists())
            self.assertFalse(source.exists())

    def test_organize_compound_archive(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            source = folder / "backup.tar.gz"
            source.write_text(
                "archive test",
                encoding="utf-8",
            )

            moved_files = organize_folder(folder)

            self.assertEqual(
                len(moved_files),
                1,
            )

            destination = folder / "Archives" / "backup.tar.gz"

            self.assertTrue(destination.exists())
            self.assertEqual(
                destination.read_text(encoding="utf-8"),
                "archive test",
            )

    def test_organize_file_without_extension(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            source = folder / "README"
            source.write_text(
                "readme",
                encoding="utf-8",
            )

            moved_files = organize_folder(folder)

            self.assertEqual(
                len(moved_files),
                1,
            )

            destination = folder / "Others" / "README"

            self.assertTrue(destination.exists())
            self.assertFalse(source.exists())


# ============================================================================
# UNDO TESTS
# ============================================================================


class TestUndoOrganization(unittest.TestCase):
    def test_undo_restores_files(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            source = folder / "document.pdf"
            source.touch()

            moved_files = organize_folder(folder)

            self.assertFalse(source.exists())

            restored_files = undo_organization(moved_files)

            self.assertEqual(
                len(restored_files),
                1,
            )

            self.assertTrue(source.exists())

            self.assertFalse((folder / "Documents" / "document.pdf").exists())

    def test_undo_empty_list(self):
        restored_files = undo_organization([])

        self.assertEqual(
            restored_files,
            [],
        )

    def test_undo_none(self):
        restored_files = undo_organization(None)

        self.assertEqual(
            restored_files,
            [],
        )

    def test_undo_skips_missing_destination(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            source = folder / "document.pdf"

            destination = folder / "Documents" / "document.pdf"

            moved_files = [
                {
                    "source": source,
                    "destination": destination,
                    "category": "Documents",
                }
            ]

            restored_files = undo_organization(moved_files)

            self.assertEqual(
                restored_files,
                [],
            )

    def test_undo_does_not_overwrite_existing_source(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            source = folder / "document.pdf"

            destination_folder = folder / "Documents"
            destination_folder.mkdir()

            destination = destination_folder / "document.pdf"

            source.write_text(
                "original",
                encoding="utf-8",
            )
            destination.write_text(
                "organized",
                encoding="utf-8",
            )

            moved_files = [
                {
                    "source": source,
                    "destination": destination,
                    "category": "Documents",
                }
            ]

            restored_files = undo_organization(moved_files)

            self.assertEqual(
                restored_files,
                [],
            )

            self.assertTrue(source.exists())

            self.assertTrue(destination.exists())

            self.assertEqual(
                source.read_text(encoding="utf-8"),
                "original",
            )

            self.assertEqual(
                destination.read_text(encoding="utf-8"),
                "organized",
            )

    def test_undo_multiple_files(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            first = folder / "first.pdf"
            second = folder / "second.jpg"
            third = folder / "third.mp3"

            first.write_text(
                "first",
                encoding="utf-8",
            )
            second.write_text(
                "second",
                encoding="utf-8",
            )
            third.write_text(
                "third",
                encoding="utf-8",
            )

            moved_files = organize_folder(folder)

            self.assertEqual(
                len(moved_files),
                3,
            )

            restored_files = undo_organization(moved_files)

            self.assertEqual(
                len(restored_files),
                3,
            )

            self.assertTrue(first.exists())

            self.assertTrue(second.exists())

            self.assertTrue(third.exists())

    def test_undo_restores_file_content(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            source = folder / "document.txt"

            original_content = "Important test content."

            source.write_text(
                original_content,
                encoding="utf-8",
            )

            moved_files = organize_folder(folder)

            restored_files = undo_organization(moved_files)

            self.assertEqual(
                len(restored_files),
                1,
            )

            self.assertTrue(source.exists())

            self.assertEqual(
                source.read_text(encoding="utf-8"),
                original_content,
            )

    def test_undo_skips_when_source_parent_cannot_be_created(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            source = folder / "MissingFolder" / "document.pdf"

            destination_folder = folder / "Documents"
            destination_folder.mkdir()

            destination = destination_folder / "document.pdf"

            destination.touch()

            moved_files = [
                {
                    "source": source,
                    "destination": destination,
                    "category": "Documents",
                }
            ]

            with patch(
                "src.core.safe_fs.Path.mkdir",
                side_effect=PermissionError("Permission denied"),
            ):
                restored_files = undo_organization(moved_files)

            self.assertEqual(
                restored_files,
                [],
            )

            self.assertTrue(destination.exists())

    def test_undo_does_not_fail_when_destination_disappears(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            source = folder / "document.pdf"

            destination_folder = folder / "Documents"
            destination_folder.mkdir()

            destination = destination_folder / "document.pdf"

            destination.touch()

            moved_files = [
                {
                    "source": source,
                    "destination": destination,
                    "category": "Documents",
                }
            ]

            destination.unlink()

            restored_files = undo_organization(moved_files)

            self.assertEqual(
                restored_files,
                [],
            )

    def test_undo_move_failure_is_skipped(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            source = folder / "document.pdf"

            destination_folder = folder / "Documents"
            destination_folder.mkdir()

            destination = destination_folder / "document.pdf"

            destination.touch()

            moved_files = [
                {
                    "source": source,
                    "destination": destination,
                    "category": "Documents",
                }
            ]

            with patch(
                "src.core.safe_fs._no_clobber_move",
                side_effect=OSError("Simulated undo failure"),
            ):
                restored_files = undo_organization(moved_files)

            self.assertEqual(
                restored_files,
                [],
            )

            self.assertTrue(destination.exists())

    def test_undo_shutil_error_is_skipped(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            source = folder / "document.pdf"

            destination_folder = folder / "Documents"
            destination_folder.mkdir()

            destination = destination_folder / "document.pdf"

            destination.touch()

            moved_files = [
                {
                    "source": source,
                    "destination": destination,
                    "category": "Documents",
                }
            ]

            with patch(
                "src.core.safe_fs._no_clobber_move",
                side_effect=shutil.Error("Simulated shutil failure"),
            ):
                restored_files = undo_organization(moved_files)

            self.assertEqual(
                restored_files,
                [],
            )

            self.assertTrue(destination.exists())

    def test_undo_returns_correct_move_information(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            source = folder / "document.pdf"

            source.write_text(
                "content",
                encoding="utf-8",
            )

            moved_files = organize_folder(folder)

            destination = folder / "Documents" / "document.pdf"

            restored_files = undo_organization(moved_files)

            self.assertEqual(
                restored_files,
                [
                    {
                        "source": destination,
                        "destination": source,
                    }
                ],
            )

    def test_undo_processes_operations_in_reverse_order(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            first = create_file(
                folder,
                "first.txt",
                "first",
            )
            second = create_file(
                folder,
                "second.txt",
                "second",
            )

            moved_files = organize_folder(folder)

            restored_files = undo_organization(moved_files)

            self.assertEqual(
                len(restored_files),
                2,
            )

            self.assertTrue(first.exists())

            self.assertTrue(second.exists())

    def test_undo_accepts_generator(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            source = create_file(
                folder,
                "document.pdf",
                "content",
            )

            moved_files = organize_folder(folder)

            history_generator = (item for item in moved_files)

            restored_files = undo_organization(history_generator)

            self.assertEqual(
                len(restored_files),
                1,
            )

            self.assertTrue(source.exists())

    def test_undo_invalid_history_entry_is_skipped(self):
        restored_files = undo_organization(
            [
                {},
                {
                    "source": None,
                    "destination": None,
                },
            ]
        )

        self.assertEqual(
            restored_files,
            [],
        )

    def test_undo_does_not_restore_through_symbolic_source_when_supported(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            real_source = folder / "real.txt"
            real_source.touch()

            source_link = folder / "source.txt"

            try:
                source_link.symlink_to(real_source)
            except (OSError, NotImplementedError):
                self.skipTest("Symbolic links are not available.")

            destination_folder = folder / "Documents"
            destination_folder.mkdir()

            destination = destination_folder / "source.txt"
            destination.touch()

            moved_files = [
                {
                    "source": source_link,
                    "destination": destination,
                    "category": "Documents",
                }
            ]

            restored_files = undo_organization(moved_files)

            self.assertEqual(
                restored_files,
                [],
            )

            self.assertTrue(destination.exists())

    def test_undo_skips_broken_symbolic_source(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            source = folder / "source.txt"
            missing_target = folder / "missing.txt"

            try:
                source.symlink_to(missing_target)
            except (OSError, NotImplementedError):
                self.skipTest("Symbolic links are not available.")

            destination_folder = folder / "Documents"
            destination_folder.mkdir()

            destination = destination_folder / "source.txt"
            destination.touch()

            moved_files = [
                {
                    "source": source,
                    "destination": destination,
                    "category": "Documents",
                }
            ]

            restored_files = undo_organization(moved_files)

            self.assertEqual(
                restored_files,
                [],
            )

            self.assertTrue(source.is_symlink())
            self.assertTrue(destination.exists())

    def test_undo_skips_non_mapping_history_entries(self):
        restored_files = undo_organization(
            [
                None,
                "invalid",
                123,
                [],
                {},
            ]
        )

        self.assertEqual(
            restored_files,
            [],
        )

    def test_undo_restores_valid_entries_and_skips_invalid_entries(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            source = folder / "document.pdf"
            source.write_text(
                "content",
                encoding="utf-8",
            )

            moved_files = organize_folder(folder)

            history = [
                {},
                None,
                moved_files[0],
                {"source": None, "destination": None},
            ]

            restored_files = undo_organization(history)

            self.assertEqual(
                len(restored_files),
                1,
            )

            self.assertTrue(source.exists())


# ============================================================================
# MOVE RECORD TESTS
# ============================================================================


class TestRecordPaths(unittest.TestCase):
    """Tests for safe extraction of source/destination paths."""

    def test_valid_path_values(self):
        source = Path("source.txt")
        destination = Path("Documents") / "source.txt"

        result = _record_paths(
            {
                "source": source,
                "destination": destination,
            }
        )

        self.assertEqual(
            result,
            (source, destination),
        )

    def test_valid_string_values(self):
        result = _record_paths(
            {
                "source": "source.txt",
                "destination": "Documents/source.txt",
            }
        )

        self.assertEqual(
            result,
            (
                Path("source.txt"),
                Path("Documents/source.txt"),
            ),
        )

    def test_missing_source_returns_none(self):
        result = _record_paths(
            {
                "destination": "Documents/source.txt",
            }
        )

        self.assertIsNone(result)

    def test_missing_destination_returns_none(self):
        result = _record_paths(
            {
                "source": "source.txt",
            }
        )

        self.assertIsNone(result)

    def test_non_string_source_returns_none(self):
        result = _record_paths(
            {
                "source": 123,
                "destination": "Documents/source.txt",
            }
        )

        self.assertIsNone(result)

    def test_non_path_destination_returns_none(self):
        result = _record_paths(
            {
                "source": "source.txt",
                "destination": 123,
            }
        )

        self.assertIsNone(result)

    def test_none_source_returns_none(self):
        result = _record_paths(
            {
                "source": None,
                "destination": "Documents/source.txt",
            }
        )

        self.assertIsNone(result)

    def test_none_destination_returns_none(self):
        result = _record_paths(
            {
                "source": "source.txt",
                "destination": None,
            }
        )

        self.assertIsNone(result)

    def test_empty_mapping_returns_none(self):
        self.assertIsNone(_record_paths({}))

    def test_invalid_mapping_type_returns_none(self):
        self.assertIsNone(_record_paths(None))

    def test_extra_fields_are_ignored(self):
        source = Path("source.txt")
        destination = Path("Documents") / "source.txt"

        result = _record_paths(
            {
                "source": source,
                "destination": destination,
                "category": "Documents",
                "extra": "ignored",
            }
        )

        self.assertEqual(
            result,
            (source, destination),
        )


# ============================================================================
# PUBLIC CONSTANT TESTS
# ============================================================================


class TestPublicConstants(unittest.TestCase):
    def test_category_order_contains_all_categories(self):
        expected_categories = set(FILE_CATEGORIES)
        expected_categories.add("Others")

        self.assertEqual(
            set(CATEGORY_ORDER),
            expected_categories,
        )

    def test_category_order_has_no_duplicates(self):
        self.assertEqual(
            len(CATEGORY_ORDER),
            len(set(CATEGORY_ORDER)),
        )

    def test_extension_lookup_is_casefolded(self):
        for extension in EXTENSION_TO_CATEGORY:
            self.assertEqual(
                extension,
                extension.casefold(),
            )

    def test_file_categories_are_non_empty(self):
        for category, extensions in FILE_CATEGORIES.items():
            with self.subTest(category=category):
                self.assertTrue(extensions)

    def test_all_extensions_begin_with_dot(self):
        for category, extensions in FILE_CATEGORIES.items():
            for extension in extensions:
                with self.subTest(
                    category=category,
                    extension=extension,
                ):
                    self.assertTrue(extension.startswith("."))


# ============================================================================
# SAFETY HELPER TESTS
# ============================================================================
class TestSafetyHelpers(unittest.TestCase):
    """Tests for the internal filesystem-safety helpers."""

    def test_is_safe_regular_file_rejects_symbolic_link(self):
        fake_path = Mock()
        fake_path.is_symlink.return_value = True

        self.assertFalse(_is_safe_regular_file(fake_path))
        fake_path.is_file.assert_not_called()

    def test_is_safe_regular_file_handles_os_error(self):
        fake_path = Mock()
        fake_path.is_symlink.side_effect = OSError("Filesystem failure")

        self.assertFalse(_is_safe_regular_file(fake_path))

    def test_is_safe_regular_file_accepts_regular_file(self):
        fake_path = Mock()
        fake_path.is_symlink.return_value = False
        fake_path.is_file.return_value = True

        self.assertTrue(_is_safe_regular_file(fake_path))

    def test_is_safe_regular_file_rejects_directory(self):
        fake_path = Mock()
        fake_path.is_symlink.return_value = False
        fake_path.is_file.return_value = False

        self.assertFalse(_is_safe_regular_file(fake_path))

    def test_path_exists_returns_true_for_existing_path(self):
        fake_path = Mock()
        fake_path.exists.return_value = True
        fake_path.is_symlink.return_value = False

        self.assertTrue(_path_exists(fake_path))

    def test_path_exists_detects_symbolic_link(self):
        fake_path = Mock()
        fake_path.exists.return_value = False
        fake_path.is_symlink.return_value = True

        self.assertTrue(_path_exists(fake_path))

    def test_path_exists_handles_os_error(self):
        fake_path = Mock()
        fake_path.exists.side_effect = OSError("Filesystem failure")

        self.assertFalse(_path_exists(fake_path))

    def test_path_exists_returns_false_for_missing_path(self):
        fake_path = Mock()
        fake_path.exists.return_value = False
        fake_path.is_symlink.return_value = False

        self.assertFalse(_path_exists(fake_path))

    def test_path_exists_returns_false_when_symlink_check_fails(self):
        fake_path = Mock()
        fake_path.exists.return_value = False
        fake_path.is_symlink.side_effect = OSError("Filesystem failure")

        self.assertFalse(_path_exists(fake_path))

    def test_is_safe_destination_file_rejects_symbolic_link(self):
        fake_path = Mock()
        fake_path.is_symlink.return_value = True

        self.assertFalse(_is_safe_destination_file(fake_path))
        fake_path.is_file.assert_not_called()

    def test_is_safe_destination_file_handles_os_error(self):
        fake_path = Mock()
        fake_path.is_symlink.side_effect = OSError("Filesystem failure")

        self.assertFalse(_is_safe_destination_file(fake_path))

    def test_is_safe_destination_file_accepts_regular_file(self):
        fake_path = Mock()
        fake_path.is_symlink.return_value = False
        fake_path.is_file.return_value = True

        self.assertTrue(_is_safe_destination_file(fake_path))

    def test_is_safe_destination_file_rejects_directory(self):
        fake_path = Mock()
        fake_path.is_symlink.return_value = False
        fake_path.is_file.return_value = False

        self.assertFalse(_is_safe_destination_file(fake_path))

    def test_safe_category_directory_creates_directory(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            result = _safe_category_directory(
                folder,
                "Documents",
            )

            self.assertEqual(
                result,
                folder / "Documents",
            )
            self.assertTrue(result.is_dir())

    def test_safe_category_directory_rejects_existing_file(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            category_path = folder / "Documents"

            category_path.write_text("not a directory")

            with self.assertRaises(NotADirectoryError):
                _safe_category_directory(
                    folder,
                    "Documents",
                )

    def test_safe_category_directory_rejects_symbolic_link_before_creation(self):
        fake_destination = Mock()
        fake_destination.is_symlink.return_value = True

        with (
            patch(
                "src.core.safe_fs.Path.__truediv__",
                return_value=fake_destination,
            ),
            self.assertRaises(OSError),
        ):
            _safe_category_directory(
                Path("."),
                "Documents",
            )

    def test_safe_category_directory_handles_permission_error(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)

            with (
                patch(
                    "src.core.safe_fs.Path.mkdir",
                    side_effect=PermissionError("Permission denied"),
                ),
                self.assertRaises(PermissionError) as context,
            ):
                _safe_category_directory(
                    folder,
                    "Documents",
                )

            self.assertIn(
                "Permission denied while accessing category directory",
                str(context.exception),
            )

    def test_safe_category_directory_rejects_symbolic_link_after_creation(self):
        fake_destination = Mock()
        fake_destination.is_symlink.side_effect = [False, True]

        with patch(
            "src.core.safe_fs.Path.__truediv__",
            return_value=fake_destination,
        ):
            fake_destination.exists.return_value = False
            fake_destination.mkdir.return_value = None

            with self.assertRaises(OSError):
                _safe_category_directory(
                    Path("."),
                    "Documents",
                )

    def test_safe_category_directory_rejects_non_directory_after_creation(self):
        fake_destination = Mock()
        fake_destination.is_symlink.return_value = False
        fake_destination.exists.return_value = False
        fake_destination.is_dir.side_effect = [False, False]

        with (
            patch(
                "src.core.safe_fs.Path.__truediv__",
                return_value=fake_destination,
            ),
            self.assertRaises(NotADirectoryError),
        ):
            _safe_category_directory(
                Path("."),
                "Documents",
            )

    def test_validate_folder_exists_permission_error(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            with (
                patch(
                    "src.core.safe_fs.Path.exists",
                    side_effect=PermissionError("Denied"),
                ),
                self.assertRaises(PermissionError) as context,
            ):
                _validate_folder(folder)
            self.assertIn("Permission denied", str(context.exception))

    def test_validate_folder_exists_os_error(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            with (
                patch(
                    "src.core.safe_fs.Path.exists",
                    side_effect=OSError("IO error"),
                ),
                self.assertRaises(OSError) as context,
            ):
                _validate_folder(folder)
            self.assertIn("Could not inspect the selected folder", str(context.exception))

    def test_validate_folder_is_dir_permission_error(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            with (
                patch(
                    "src.core.safe_fs.Path.is_dir",
                    side_effect=PermissionError("Denied"),
                ),
                self.assertRaises(PermissionError) as context,
            ):
                _validate_folder(folder)
            self.assertIn("Permission denied", str(context.exception))

    def test_validate_folder_is_dir_os_error(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            with (
                patch(
                    "src.core.safe_fs.Path.is_dir",
                    side_effect=OSError("IO error"),
                ),
                self.assertRaises(OSError) as context,
            ):
                _validate_folder(folder)
            self.assertIn("Could not inspect the selected folder", str(context.exception))

    def test_validate_folder_iterdir_permission_error(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            with (
                patch(
                    "src.core.safe_fs.Path.iterdir",
                    side_effect=PermissionError("Denied"),
                ),
                self.assertRaises(PermissionError) as context,
            ):
                _validate_folder(folder)
            self.assertIn("Permission denied while reading", str(context.exception))

    def test_validate_folder_iterdir_os_error(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            with (
                patch(
                    "src.core.safe_fs.Path.iterdir",
                    side_effect=OSError("Read failed"),
                ),
                self.assertRaises(OSError) as context,
            ):
                _validate_folder(folder)
            self.assertIn("Could not read the selected folder", str(context.exception))

    def test_validate_folder_succeeds_for_valid_directory(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            self.assertEqual(_validate_folder(folder), folder)

    def test_is_link_or_junction_detects_symlink(self):
        fake_path = Mock()
        fake_path.is_symlink.return_value = True
        self.assertTrue(_is_link_or_junction(fake_path))

    def test_is_link_or_junction_detects_real_path_junction(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            if hasattr(Path, "is_junction"):
                with patch("src.core.safe_fs.Path.is_junction", return_value=True):
                    self.assertTrue(_is_link_or_junction(folder))
            else:
                fake_stat = Mock(st_file_attributes=0x400, st_reparse_tag=0xA0000003)
                with (
                    patch("src.core.safe_fs.os.name", "nt"),
                    patch("src.core.safe_fs.os.lstat", return_value=fake_stat),
                ):
                    self.assertTrue(_is_link_or_junction(folder))

    def test_is_link_or_junction_returns_false_for_regular_path(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            self.assertFalse(_is_link_or_junction(folder))

    def test_is_link_or_junction_returns_false_for_non_path_non_symlink(self):
        fake_path = Mock()
        fake_path.is_symlink.return_value = False
        self.assertFalse(_is_link_or_junction(fake_path))

    def test_entry_exists_strict_propagates_os_error(self):
        fake_path = Mock()
        fake_path.is_symlink.return_value = False
        fake_path.exists.side_effect = OSError("Cannot inspect")
        with self.assertRaises(OSError):
            _entry_exists_strict(fake_path)

    def test_safe_category_directory_preserves_refusal_message_for_junction(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            with (
                patch("src.core.safe_fs._is_junction", return_value=True),
                self.assertRaises(OSError) as context,
            ):
                _safe_category_directory(folder, "Documents")
            self.assertIn("Refusing to use symbolic-link or junction", str(context.exception))

    def test_safe_category_directory_rejects_junction_after_creation(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            with (
                patch("src.core.safe_fs._is_junction", side_effect=[False, True]),
                self.assertRaises(OSError) as context,
            ):
                _safe_category_directory(folder, "Documents")
            self.assertIn("Refusing to use symbolic-link or junction", str(context.exception))

    def test_get_unique_path_fails_closed_on_os_error(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            with (
                patch(
                    "src.core.safe_fs._entry_exists_strict",
                    side_effect=OSError("Inspect failed"),
                ),
                self.assertRaises(OSError) as context,
            ):
                get_unique_path(folder, "photo.jpg")
            self.assertIn("Could not check destination path", str(context.exception))

    def test_get_destination_path_fails_closed_on_os_error(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            with (
                patch(
                    "src.core.safe_fs._entry_exists_strict",
                    side_effect=OSError("Inspect failed"),
                ),
                self.assertRaises(OSError) as context,
            ):
                _get_destination_path(folder, "photo.jpg")
            self.assertIn("Could not check destination path", str(context.exception))

    def test_move_file_raises_when_source_missing(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            with self.assertRaises(FileNotFoundError):
                _move_file(folder / "missing.txt", folder / "dest.txt")

    def test_move_file_raises_when_destination_exists(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            source = create_file(folder, "src.txt", "a")
            dest = create_file(folder, "dst.txt", "b")
            with self.assertRaises(FileExistsError):
                _move_file(source, dest)
            self.assertEqual(dest.read_text(encoding="utf-8"), "b")

    def test_move_file_fails_closed_when_destination_inspection_fails(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            source = create_file(folder, "src.txt", "a")
            dest = folder / "dst.txt"
            with (
                patch(
                    "src.core.safe_fs._entry_exists_strict",
                    side_effect=OSError("Stat failed"),
                ),
                self.assertRaises(OSError) as context,
            ):
                _move_file(source, dest)
            self.assertIn("Could not check destination path", str(context.exception))

    def test_move_file_wraps_move_file_exists_error(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            source = create_file(folder, "src.txt", "a")
            dest = folder / "dst.txt"
            with (
                patch(
                    "src.core.safe_fs._no_clobber_move",
                    side_effect=FileExistsError("Already there"),
                ),
                self.assertRaises(FileExistsError) as context,
            ):
                _move_file(source, dest)
            self.assertIn("Already there", str(context.exception))

    def test_move_file_raises_when_source_still_exists_after_move(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            source = create_file(folder, "src.txt", "a")
            dest = folder / "dst.txt"
            with (
                patch("src.core.safe_fs._no_clobber_move", return_value=None),
                self.assertRaises(OSError) as context,
            ):
                _move_file(source, dest)
            self.assertIn("File move did not complete safely", str(context.exception))

    def test_move_file_fails_closed_when_post_move_source_check_fails(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            source = create_file(folder, "src.txt", "a")
            dest = folder / "dst.txt"
            with (
                patch("src.core.safe_fs._no_clobber_move", return_value=None),
                patch(
                    "src.core.safe_fs._entry_exists_strict",
                    side_effect=[False, OSError("Post-move check failed")],
                ),
                self.assertRaises(OSError) as context,
            ):
                _move_file(source, dest)
            self.assertIn("Could not verify file move completed safely", str(context.exception))

    def test_organize_folder_skips_file_that_disappears_after_scan(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            vanished = create_file(folder, "gone.pdf", "x")
            kept = create_file(folder, "kept.pdf", "y")

            original_is_safe = _is_safe_regular_file
            calls = {"vanished": 0}

            def mock_is_safe(path: Path) -> bool:
                if path == vanished:
                    calls["vanished"] += 1
                    if calls["vanished"] >= 2:
                        return False
                return original_is_safe(path)

            with patch("src.core.safe_fs._is_safe_regular_file", side_effect=mock_is_safe):
                moved = organize_folder(folder)

            self.assertEqual(len(moved), 1)
            self.assertEqual(moved[0]["source"], kept)
            self.assertTrue(vanished.exists())

    def test_organize_folder_scans_directory_once(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            create_file(folder, "a.pdf", "a")

            original_iterdir = Path.iterdir
            iterdir_calls = 0

            def counting_iterdir(self_path: Path):
                nonlocal iterdir_calls
                iterdir_calls += 1
                return original_iterdir(self_path)

            with patch.object(Path, "iterdir", autospec=True, side_effect=counting_iterdir):
                organize_folder(folder)

            self.assertEqual(iterdir_calls, 1)

    def test_rollback_skips_non_mapping_entries(self):
        _rollback_moves([None, "invalid", 123, []])

    def test_rollback_skips_when_source_inspection_fails(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            source = folder / "doc.pdf"
            dest_dir = folder / "Documents"
            dest_dir.mkdir()
            destination = create_file(dest_dir, "doc.pdf", "data")

            with patch(
                "src.core.safe_fs._entry_exists_strict",
                side_effect=OSError("Inspect failed"),
            ):
                _rollback_moves([{"source": source, "destination": destination}])

            self.assertTrue(destination.exists())
            self.assertFalse(source.exists())

    def test_rollback_skips_when_source_appears_before_move(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            source = folder / "doc.pdf"
            dest_dir = folder / "Documents"
            dest_dir.mkdir()
            destination = create_file(dest_dir, "doc.pdf", "data")

            with patch(
                "src.core.safe_fs._entry_exists_strict",
                side_effect=[False, True],
            ):
                _rollback_moves([{"source": source, "destination": destination}])

            self.assertTrue(destination.exists())

    def test_rollback_skips_when_source_is_mocked_symlink(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            source = folder / "doc.pdf"
            dest_dir = folder / "Documents"
            dest_dir.mkdir()
            destination = create_file(dest_dir, "doc.pdf", "data")

            def fake_symlink(self_path: Path) -> bool:
                return self_path == source

            with patch.object(Path, "is_symlink", autospec=True, side_effect=fake_symlink):
                _rollback_moves([{"source": source, "destination": destination}])

            self.assertTrue(destination.exists())

    def test_undo_skips_when_source_inspection_fails(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            source = folder / "doc.pdf"
            dest_dir = folder / "Documents"
            dest_dir.mkdir()
            destination = create_file(dest_dir, "doc.pdf", "data")

            with patch(
                "src.core.safe_fs._entry_exists_strict",
                side_effect=OSError("Inspect failed"),
            ):
                restored = undo_organization([{"source": source, "destination": destination}])

            self.assertEqual(restored, [])
            self.assertTrue(destination.exists())

    def test_undo_skips_when_source_appears_before_move(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            source = folder / "doc.pdf"
            dest_dir = folder / "Documents"
            dest_dir.mkdir()
            destination = create_file(dest_dir, "doc.pdf", "data")

            with patch(
                "src.core.safe_fs._entry_exists_strict",
                side_effect=[False, True],
            ):
                restored = undo_organization([{"source": source, "destination": destination}])

            self.assertEqual(restored, [])
            self.assertTrue(destination.exists())

    def test_undo_skips_when_source_is_mocked_symlink(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            source = folder / "doc.pdf"
            dest_dir = folder / "Documents"
            dest_dir.mkdir()
            destination = create_file(dest_dir, "doc.pdf", "data")

            def fake_symlink(self_path: Path) -> bool:
                return self_path == source

            with patch.object(Path, "is_symlink", autospec=True, side_effect=fake_symlink):
                restored = undo_organization([{"source": source, "destination": destination}])

            self.assertEqual(restored, [])
            self.assertTrue(destination.exists())

    def test_record_paths_rejects_empty_and_whitespace_strings(self):
        self.assertIsNone(_record_paths({"source": "", "destination": "a.txt"}))
        self.assertIsNone(_record_paths({"source": "   ", "destination": "a.txt"}))
        self.assertIsNone(_record_paths({"source": "a.txt", "destination": ""}))
        self.assertIsNone(_record_paths({"source": "a.txt", "destination": "   "}))


# ============================================================================
# NO-CLOBBER MOVE & PARENT-DIRECTORY SAFETY REGRESSION TESTS
# ============================================================================


class TestNoClobberMoveAndParentSafety(unittest.TestCase):
    """Regression tests exercising real filesystem no-clobber and parent safety."""

    def test_no_clobber_move_refuses_existing_destination_file(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            source = create_file(folder, "source.txt", "new content")
            destination = create_file(folder, "dest.txt", "existing content")

            with self.assertRaises(FileExistsError):
                _no_clobber_move(source, destination)

            self.assertEqual(source.read_text(encoding="utf-8"), "new content")
            self.assertEqual(destination.read_text(encoding="utf-8"), "existing content")

    def test_no_clobber_move_refuses_existing_destination_directory(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            source = create_file(folder, "source.txt", "new content")
            dest_dir = folder / "dest_dir"
            dest_dir.mkdir()

            with self.assertRaises(FileExistsError):
                _no_clobber_move(source, dest_dir)

            self.assertTrue(source.exists())
            self.assertEqual(source.read_text(encoding="utf-8"), "new content")
            self.assertEqual(list(dest_dir.iterdir()), [])

    def test_move_file_race_when_destination_directory_appears_after_check(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            source = create_file(folder, "report.pdf", "important")
            dest_dir = folder / "Documents"
            dest_dir.mkdir()
            target = dest_dir / "report.pdf"

            def create_dir_after_check(path: Path) -> bool:
                if path == target:
                    target.mkdir()
                return False

            with (
                patch("src.core.safe_fs._entry_exists_strict", side_effect=create_dir_after_check),
                self.assertRaises(FileExistsError),
            ):
                _move_file(source, target)

            self.assertTrue(source.exists())
            self.assertEqual(source.read_text(encoding="utf-8"), "important")
            self.assertTrue(target.is_dir())
            self.assertEqual(list(target.iterdir()), [])

    @unittest.skipUnless(os.name == "nt", "Windows file-locking semantics")
    def test_no_clobber_move_windows_locked_source_stays_intact(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            source = create_file(folder, "locked.pdf", "keep me")
            destination = folder / "dest.pdf"

            with open(source, "rb"), self.assertRaises(PermissionError):
                _no_clobber_move(source, destination)

            self.assertTrue(source.exists())
            self.assertEqual(source.read_text(encoding="utf-8"), "keep me")
            self.assertFalse(destination.exists())

    def test_no_clobber_move_permission_error_does_not_fallback(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            source = create_file(folder, "src.txt", "data")
            destination = folder / "dst.txt"

            with (
                patch("src.core.safe_fs.os.rename", side_effect=PermissionError("Denied")),
                patch("src.core.safe_fs._cross_volume_move_no_clobber") as mock_cross,
                self.assertRaises(PermissionError),
            ):
                _no_clobber_move(source, destination)

            mock_cross.assert_not_called()
            self.assertTrue(source.exists())
            self.assertFalse(destination.exists())

    def test_simulated_cross_volume_move_succeeds_and_preserves_content(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            payload = "cross-volume payload " * 100
            source = create_file(folder, "src.bin", payload)
            destination = folder / "dst.bin"

            with patch(
                "src.core.safe_fs.os.rename",
                side_effect=OSError(errno.EXDEV, "Invalid cross-device link"),
            ):
                _no_clobber_move(source, destination)

            self.assertFalse(source.exists())
            self.assertEqual(destination.read_text(encoding="utf-8"), payload)

    def test_cross_volume_move_refuses_existing_file_and_directory(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            source = create_file(folder, "src.txt", "new")
            existing_file = create_file(folder, "existing.txt", "old")
            existing_dir = folder / "existing_dir"
            existing_dir.mkdir()

            with self.assertRaises(FileExistsError):
                _cross_volume_move_no_clobber(source, existing_file)
            self.assertEqual(existing_file.read_text(encoding="utf-8"), "old")
            self.assertEqual(source.read_text(encoding="utf-8"), "new")

            with self.assertRaises(FileExistsError):
                _cross_volume_move_no_clobber(source, existing_dir)
            self.assertTrue(source.exists())
            self.assertEqual(list(existing_dir.iterdir()), [])

    def test_cross_volume_move_cleans_partial_copy_on_fsync_failure(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            source = create_file(folder, "src.txt", "must survive failure")
            destination = folder / "dst.txt"

            with (
                patch("src.core.safe_fs.os.fsync", side_effect=OSError("Disk full")),
                self.assertRaises(OSError) as context,
            ):
                _cross_volume_move_no_clobber(source, destination)

            self.assertIn("Disk full", str(context.exception))
            self.assertTrue(source.exists())
            self.assertEqual(source.read_text(encoding="utf-8"), "must survive failure")
            self.assertFalse(destination.exists())

    def test_cross_volume_move_cleans_copy_when_source_unlink_fails(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            source = create_file(folder, "src.txt", "keep source")
            destination = folder / "dst.txt"

            real_unlink = os.unlink

            def fail_source_unlink(path):
                if Path(path) == source:
                    raise PermissionError("Source is locked")
                return real_unlink(path)

            with (
                patch("src.core.safe_fs.os.unlink", side_effect=fail_source_unlink),
                self.assertRaises(PermissionError),
            ):
                _cross_volume_move_no_clobber(source, destination)

            self.assertTrue(source.exists())
            self.assertEqual(source.read_text(encoding="utf-8"), "keep source")
            self.assertFalse(destination.exists())

    def test_cross_volume_move_preserves_both_files_if_source_changes_mid_copy(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            source = create_file(folder, "src.txt", "original bytes")
            destination = folder / "dst.txt"

            real_fsync = os.fsync

            def replace_source_during_fsync(fd):
                real_fsync(fd)
                source.write_text("modified bytes!!", encoding="utf-8")

            with (
                patch("src.core.safe_fs.os.fsync", side_effect=replace_source_during_fsync),
                self.assertRaises(OSError) as context,
            ):
                _cross_volume_move_no_clobber(source, destination)

            self.assertIn("Source file changed", str(context.exception))
            self.assertEqual(source.read_text(encoding="utf-8"), "modified bytes!!")
            self.assertEqual(destination.read_text(encoding="utf-8"), "original bytes")

    def test_posix_hardlink_move_path_and_unlink_failure_cleanup(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            source = create_file(folder, "src.txt", "posix test")
            destination = folder / "dst.txt"

            real_unlink = os.unlink
            fake_link_created = False

            def fake_link(src, dst):
                nonlocal fake_link_created
                fake_link_created = True
                shutil.copy2(src, dst)

            def fail_source_unlink(path):
                if str(path) == str(source):
                    raise PermissionError("Cannot unlink")
                return real_unlink(path)

            real_lstat = os.lstat

            def fake_lstat(path):
                result = real_lstat(path)
                if fake_link_created and str(path) == str(destination):
                    src_real = real_lstat(source)
                    return Mock(
                        st_mode=result.st_mode,
                        st_dev=src_real.st_dev,
                        st_ino=src_real.st_ino,
                    )
                return result

            with (
                patch("src.core.safe_fs.os.name", "posix"),
                patch("src.core.safe_fs.os.supports_follow_symlinks", set()),
                patch("src.core.safe_fs.os.link", side_effect=fake_link),
                patch("src.core.safe_fs.os.lstat", side_effect=fake_lstat),
                patch("src.core.safe_fs.os.unlink", side_effect=fail_source_unlink),
                self.assertRaises(PermissionError) as context,
            ):
                _no_clobber_move(source, destination)

            self.assertIn("Cannot unlink", str(context.exception))
            self.assertTrue(source.exists())
            self.assertEqual(source.read_text(encoding="utf-8"), "posix test")
            self.assertFalse(destination.exists())

    def test_posix_hardlink_fallback_on_enotsup(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            source = create_file(folder, "src.txt", "fallback data")
            destination = folder / "dst.txt"

            with (
                patch("src.core.safe_fs.os.name", "posix"),
                patch("src.core.safe_fs.os.supports_follow_symlinks", set()),
                patch(
                    "src.core.safe_fs.os.link",
                    side_effect=OSError(errno.ENOTSUP, "Not supported"),
                ),
            ):
                _no_clobber_move(source, destination)

            self.assertFalse(source.exists())
            self.assertEqual(destination.read_text(encoding="utf-8"), "fallback data")

    def test_undo_and_rollback_refuse_symlink_destination_parent_when_mocked(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            dest_dir = folder / "Documents"
            dest_dir.mkdir()
            destination = create_file(dest_dir, "doc.pdf", "outside data")
            source = folder / "doc.pdf"

            def fake_symlink(self_path: Path) -> bool:
                return self_path == dest_dir

            with patch.object(Path, "is_symlink", autospec=True, side_effect=fake_symlink):
                _rollback_moves([{"source": source, "destination": destination}])
                restored = undo_organization([{"source": source, "destination": destination}])

            self.assertEqual(restored, [])
            self.assertFalse(source.exists())
            self.assertTrue(destination.exists())

    def test_undo_and_rollback_refuse_junction_source_parent_when_mocked(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            dest_dir = folder / "Documents"
            dest_dir.mkdir()
            destination = create_file(dest_dir, "doc.pdf", "organized")
            sub_dir = folder / "Sub"
            sub_dir.mkdir()
            source = sub_dir / "doc.pdf"

            def fake_junction(self_path: Path) -> bool:
                return self_path == sub_dir

            with patch("src.core.safe_fs._is_junction", side_effect=fake_junction):
                _rollback_moves([{"source": source, "destination": destination}])
                restored = undo_organization([{"source": source, "destination": destination}])

            self.assertEqual(restored, [])
            self.assertFalse(source.exists())
            self.assertTrue(destination.exists())

    def test_undo_and_rollback_refuse_real_symlink_parent_when_supported(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            outside = Path(tempfile.mkdtemp())
            self.addCleanup(shutil.rmtree, outside, ignore_errors=True)
            outside_file = create_file(outside, "doc.pdf", "external")

            link_dir = folder / "Documents"
            try:
                link_dir.symlink_to(outside, target_is_directory=True)
            except (OSError, NotImplementedError):
                self.skipTest("Symbolic links require elevated privileges in this environment.")

            source = folder / "doc.pdf"
            destination = link_dir / "doc.pdf"

            _rollback_moves([{"source": source, "destination": destination}])
            restored = undo_organization([{"source": source, "destination": destination}])

            self.assertEqual(restored, [])
            self.assertFalse(source.exists())
            self.assertTrue(outside_file.exists())

    @unittest.skipUnless(os.name == "nt", "Windows NTFS junctions only exist on Windows")
    def test_organize_and_undo_refuse_real_windows_junction(self):
        import _winapi

        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            outside = Path(tempfile.mkdtemp())
            self.addCleanup(shutil.rmtree, outside, ignore_errors=True)
            outside_file = create_file(outside, "doc.pdf", "external")

            junction = folder / "Documents"
            try:
                _winapi.CreateJunction(str(outside), str(junction))
            except OSError as error:
                self.skipTest(
                    f"Creating Windows NTFS junctions is not permitted in this environment: {error}"
                )

            self.addCleanup(lambda: os.rmdir(junction) if junction.exists() else None)

            source = create_file(folder, "report.pdf", "local")
            with self.assertRaises(OSError) as context:
                organize_folder(folder)
            self.assertIn("junction", str(context.exception).lower())
            self.assertTrue(source.exists())
            self.assertFalse((outside / "report.pdf").exists())

            restored = undo_organization(
                [{"source": folder / "doc.pdf", "destination": junction / "doc.pdf"}]
            )
            self.assertEqual(restored, [])
            self.assertTrue(outside_file.exists())
            self.assertFalse((folder / "doc.pdf").exists())

    def test_undo_race_when_source_file_appears_after_validation(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            dest_dir = folder / "Documents"
            dest_dir.mkdir()
            destination = create_file(dest_dir, "doc.pdf", "organized")
            source = folder / "doc.pdf"

            calls = 0

            def appear_before_move(path: Path) -> bool:
                nonlocal calls
                if path == source:
                    calls += 1
                    if calls == 2:
                        source.write_text("concurrent user file", encoding="utf-8")
                        return False
                return False

            with patch("src.core.safe_fs._entry_exists_strict", side_effect=appear_before_move):
                restored = undo_organization([{"source": source, "destination": destination}])

            self.assertEqual(restored, [])
            self.assertEqual(source.read_text(encoding="utf-8"), "concurrent user file")
            self.assertEqual(destination.read_text(encoding="utf-8"), "organized")

    def test_validate_directory_chain_rejects_missing_when_disallowed(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            missing = folder / "Missing"
            with self.assertRaises(FileNotFoundError):
                _validate_directory_chain(missing, stop_at=folder, allow_missing=False)

    def test_is_junction_fallback_for_python_without_path_is_junction(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            fake_stat = Mock(
                st_file_attributes=0x400,
                st_reparse_tag=0xA0000003,
            )
            real_getattr = getattr

            def hide_is_junction(obj, name, *default):
                if name == "is_junction":
                    return None
                return real_getattr(obj, name, *default)

            with (
                patch("src.core.safe_fs.os.name", "nt"),
                patch("src.core.safe_fs.getattr", side_effect=hide_is_junction),
                patch("src.core.safe_fs.os.lstat", return_value=fake_stat),
            ):
                self.assertTrue(_is_junction(folder))


# ============================================================================
# SELECTED-ROOT POLICY, IDENTITY CHECKS, AND WINDOWS NO-FOLLOW TESTS
# ============================================================================


class TestRootBoundaryIdentityAndNoFollow(unittest.TestCase):
    """Regression tests for linked root policy, identity-checked cleanup, and Win32 open."""

    def test_linked_selected_root_allows_organize_rollback_and_undo_mocked(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            first = create_file(folder, "first.pdf", "one")
            second = create_file(folder, "second.pdf", "two")

            def fake_junction(self_path: Path) -> bool:
                return self_path == folder

            with patch("src.core.safe_fs._is_junction", side_effect=fake_junction):
                moved = organize_folder(folder)
                self.assertEqual(len(moved), 2)
                self.assertFalse(first.exists())
                self.assertFalse(second.exists())

                restored = undo_organization(moved, root=folder)
                self.assertEqual(len(restored), 2)
                self.assertTrue(first.exists())
                self.assertTrue(second.exists())

                # Rollback on partial failure inside the linked selected root.
                original_move = _no_clobber_move
                call_count = 0

                def fail_second(src: Path, dst: Path) -> None:
                    nonlocal call_count
                    call_count += 1
                    if call_count == 2:
                        raise OSError("Simulated failure on second file")
                    original_move(src, dst)

                with (
                    patch("src.core.safe_fs._no_clobber_move", side_effect=fail_second),
                    self.assertRaises(OSError),
                ):
                    organize_folder(folder)

                self.assertTrue(first.exists())
                self.assertTrue(second.exists())
                self.assertEqual(first.read_text(encoding="utf-8"), "one")
                self.assertEqual(second.read_text(encoding="utf-8"), "two")

    def test_linked_selected_root_still_rejects_descendant_symlink_and_junction(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            docs = folder / "Documents"
            docs.mkdir()
            source = create_file(folder, "report.pdf", "data")

            def fake_symlink_root_and_descendant(self_path: Path) -> bool:
                return self_path in (folder, docs)

            with (
                patch.object(
                    Path,
                    "is_symlink",
                    autospec=True,
                    side_effect=fake_symlink_root_and_descendant,
                ),
                self.assertRaises(OSError) as context,
            ):
                organize_folder(folder)

            self.assertIn("symbolic-link or junction", str(context.exception))
            self.assertTrue(source.exists())

            destination = create_file(docs, "doc.pdf", "organized")
            with patch(
                "src.core.safe_fs._is_junction",
                side_effect=fake_symlink_root_and_descendant,
            ):
                restored = undo_organization(
                    [{"source": folder / "doc.pdf", "destination": destination}],
                    root=folder,
                )
            self.assertEqual(restored, [])
            self.assertTrue(destination.exists())

    def test_resolve_restore_boundary_rejects_escape_and_avoids_anchors(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            outside = root.parent / "outside.pdf"
            traversal = root / "Documents" / ".." / "escape.pdf"

            with self.assertRaises(_UnsafeCategoryPathError):
                _resolve_restore_boundary(root / "doc.pdf", outside, root=root)

            with self.assertRaises(_UnsafeCategoryPathError):
                _resolve_restore_boundary(root / "doc.pdf", traversal, root=root)

            # Explicit root accepts valid descendants.
            boundary, is_explicit = _resolve_restore_boundary(
                root / "doc.pdf",
                root / "Documents" / "doc.pdf",
                root=root,
            )
            self.assertEqual(boundary, root)
            self.assertTrue(is_explicit)

            # Mixed relative/absolute rejected when explicit root is set.
            with self.assertRaises(_UnsafeCategoryPathError):
                _resolve_restore_boundary(
                    Path("doc.pdf"), root / "Documents" / "doc.pdf", root=root
                )

        # Filesystem anchor is never substituted as a trusted selected root.
        if os.name == "nt":
            b, explicit = _resolve_restore_boundary(Path("C:/A/a.pdf"), Path("C:/B/b.pdf"))
        else:
            b, explicit = _resolve_restore_boundary(Path("/var/a.pdf"), Path("/tmp/b.pdf"))
        self.assertIsNone(b)
        self.assertFalse(explicit)

        # Unrelated "." is never substituted as a trusted selected root.
        b_rel, explicit_rel = _resolve_restore_boundary(Path("dirA/a.pdf"), Path("dirB/b.pdf"))
        self.assertIsNone(b_rel)
        self.assertFalse(explicit_rel)

    @unittest.skipUnless(os.name == "nt", "Windows NTFS junctions only exist on Windows")
    def test_real_junction_selected_root_organize_and_undo_when_permitted(self):
        import _winapi

        with tempfile.TemporaryDirectory() as temp_dir:
            base = Path(temp_dir)
            real_target = base / "real_folder"
            real_target.mkdir()
            junction_root = base / "linked_root"
            try:
                _winapi.CreateJunction(str(real_target), str(junction_root))
            except OSError as error:
                self.skipTest(
                    f"Creating Windows NTFS junctions is not permitted in this environment: {error}"
                )
            self.addCleanup(lambda: os.rmdir(junction_root) if junction_root.exists() else None)

            source = create_file(junction_root, "note.txt", "hello")
            moved = organize_folder(junction_root)
            self.assertEqual(len(moved), 1)
            self.assertTrue((junction_root / "Documents" / "note.txt").exists())

            restored = undo_organization(moved, root=junction_root)
            self.assertEqual(len(restored), 1)
            self.assertTrue(source.exists())

    def test_unlink_if_same_file_refuses_replacement_and_missing_inode(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            original = create_file(folder, "file.txt", "original")
            orig_stat = os.lstat(original)

            # Missing inode (0) fails closed without deleting.
            self.assertFalse(_unlink_if_same_file(original, orig_stat.st_dev, 0))
            self.assertTrue(original.exists())

            # Replaced file has a different inode and must NOT be deleted.
            original.unlink()
            replacement = create_file(folder, "file.txt", "unrelated replacement")
            self.assertFalse(_unlink_if_same_file(replacement, orig_stat.st_dev, orig_stat.st_ino))
            self.assertEqual(replacement.read_text(encoding="utf-8"), "unrelated replacement")

            # Matching identity unlinks cleanly.
            rep_stat = os.lstat(replacement)
            self.assertTrue(_unlink_if_same_file(replacement, rep_stat.st_dev, rep_stat.st_ino))
            self.assertFalse(replacement.exists())

    def test_cross_volume_cleanup_preserves_replaced_destination(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            source = create_file(folder, "src.txt", "source payload")
            destination = folder / "dst.txt"

            real_fsync = os.fsync

            def replace_destination_then_fail(fd):
                real_fsync(fd)
                # Simulate another process moving our temp file aside and placing
                # an unrelated file at destination after fsync fails.
                raise OSError("Simulated fsync failure")

            real_unlink_if_same = _unlink_if_same_file

            def swap_dest_before_cleanup(path: Path, dev: int, ino: int) -> bool:
                if path == destination:
                    saved = folder / "saved_created.tmp"
                    os.rename(destination, saved)
                    destination.write_text("unrelated user file", encoding="utf-8")
                return real_unlink_if_same(path, dev, ino)

            with (
                patch("src.core.safe_fs.os.fsync", side_effect=replace_destination_then_fail),
                patch(
                    "src.core.safe_fs._unlink_if_same_file",
                    side_effect=swap_dest_before_cleanup,
                ),
                self.assertRaises(OSError),
            ):
                _cross_volume_move_no_clobber(source, destination)

            self.assertEqual(source.read_text(encoding="utf-8"), "source payload")
            self.assertEqual(destination.read_text(encoding="utf-8"), "unrelated user file")

    def test_posix_hardlink_preserves_both_files_if_source_replaced_after_link(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            source = create_file(folder, "src.txt", "original")
            destination = folder / "dst.txt"

            real_lstat = os.lstat

            def link_then_replace_source(src, dst, **kwargs):
                shutil.copy2(src, dst)
                moved_aside = folder / "moved_aside.txt"
                os.rename(src, moved_aside)
                source.write_text("new unrelated source", encoding="utf-8")

            with (
                patch("src.core.safe_fs.os.name", "posix"),
                patch("src.core.safe_fs.os.supports_follow_symlinks", set()),
                patch("src.core.safe_fs.os.link", side_effect=link_then_replace_source),
                patch("src.core.safe_fs.os.lstat", side_effect=real_lstat),
                self.assertRaises(OSError) as context,
            ):
                _no_clobber_move(source, destination)

            self.assertIn("changed during move", str(context.exception))
            self.assertEqual(source.read_text(encoding="utf-8"), "new unrelated source")
            self.assertEqual(destination.read_text(encoding="utf-8"), "original")

    def test_posix_hardlink_unlink_failure_preserves_replaced_destination(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            source = create_file(folder, "src.txt", "original")
            destination = folder / "dst.txt"

            real_unlink = os.unlink
            real_lstat = os.lstat
            linked = False
            replaced_dest = False

            def fake_link(src, dst, **kwargs):
                nonlocal linked
                shutil.copy2(src, dst)
                linked = True

            def fake_lstat(path):
                result = real_lstat(path)
                if linked and not replaced_dest and str(path) == str(destination):
                    src_real = real_lstat(source)
                    return Mock(
                        st_mode=result.st_mode,
                        st_dev=src_real.st_dev,
                        st_ino=src_real.st_ino,
                    )
                if replaced_dest and str(path) == str(destination):
                    return Mock(st_mode=result.st_mode, st_dev=1, st_ino=888888)
                return result

            def fail_source_unlink_and_replace_dest(path):
                nonlocal replaced_dest
                if str(path) == str(source):
                    saved = folder / "saved_link.tmp"
                    os.rename(destination, saved)
                    destination.write_text("unrelated dest", encoding="utf-8")
                    replaced_dest = True
                    raise PermissionError("Source locked")
                return real_unlink(path)

            with (
                patch("src.core.safe_fs.os.name", "posix"),
                patch("src.core.safe_fs.os.supports_follow_symlinks", set()),
                patch("src.core.safe_fs.os.link", side_effect=fake_link),
                patch("src.core.safe_fs.os.lstat", side_effect=fake_lstat),
                patch(
                    "src.core.safe_fs.os.unlink", side_effect=fail_source_unlink_and_replace_dest
                ),
                self.assertRaises(PermissionError) as context,
            ):
                _no_clobber_move(source, destination)

            self.assertIn("Source locked", str(context.exception))
            self.assertEqual(source.read_text(encoding="utf-8"), "original")
            self.assertEqual(destination.read_text(encoding="utf-8"), "unrelated dest")

    @unittest.skipUnless(os.name == "nt", "Win32 CreateFileW no-follow test")
    def test_open_source_windows_no_follow_reads_regular_file(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            source = create_file(folder, "regular.txt", "safe win32 bytes")
            fd = _open_source_windows_no_follow(source)
            with os.fdopen(fd, "rb") as fp:
                self.assertEqual(fp.read(), b"safe win32 bytes")

    @unittest.skipUnless(os.name == "nt", "Win32 CreateFileW no-follow test")
    def test_open_source_windows_no_follow_rejects_reparse_symlink_and_junction(self):
        import ctypes

        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            source = create_file(folder, "file.txt", "do not read")
            destination = folder / "dst.txt"

            for tag in (0xA000000C, 0xA0000003):
                with self.subTest(reparse_tag=hex(tag)):
                    real_win_dll = ctypes.WinDLL

                    def make_fake_dll(
                        name,
                        use_last_error=False,
                        _tag=tag,
                        _real_win_dll=real_win_dll,
                    ):
                        real_dll = _real_win_dll(name, use_last_error=use_last_error)
                        fake = Mock(wraps=real_dll)

                        def fake_get_info(handle, info_class, buf_ptr, buf_size):
                            info = ctypes.cast(
                                buf_ptr,
                                ctypes.POINTER(ctypes.c_uint32 * 2),
                            ).contents
                            info[0] = 0x400  # FILE_ATTRIBUTE_REPARSE_POINT
                            info[1] = _tag
                            return 1

                        fake.GetFileInformationByHandleEx = fake_get_info
                        return fake

                    with (
                        patch("ctypes.WinDLL", side_effect=make_fake_dll),
                        self.assertRaises(OSError) as context,
                    ):
                        _cross_volume_move_no_clobber(source, destination)

                    self.assertIn("symbolic link or junction", str(context.exception))
                    self.assertFalse(destination.exists())
                    self.assertTrue(source.exists())


# ============================================================================
# TEST RUNNER
# ============================================================================


if __name__ == "__main__":
    unittest.main()
