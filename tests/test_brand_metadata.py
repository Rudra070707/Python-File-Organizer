"""Regression tests guarding centralized brand & compatibility-locked identifiers."""

from __future__ import annotations

import ast
import sys
import tomllib
import unittest
from pathlib import Path

from src import brand
from src.core.quarantine import QUARANTINE_DIR_NAME
from src.infrastructure.single_instance import _MUTEX_PREFIX
from src.infrastructure.storage import APP_DIR_NAME, LOG_FILE_NAME, get_app_data_paths
from src.services.duplicate_service import QUARANTINE_DIR_NAME as DUP_QUARANTINE_DIR_NAME
from src.services.export_service import EXPORT_FORMAT


class TestBrandMetadataAndCompatibility(unittest.TestCase):
    def test_brand_module_is_stdlib_only_and_offline(self) -> None:
        brand_path = Path(__file__).resolve().parent.parent / "src" / "brand.py"
        tree = ast.parse(brand_path.read_text(encoding="utf-8"), filename=str(brand_path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    self.assertIn(top, sys.stdlib_module_names)
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                top = node.module.split(".")[0]
                self.assertIn(top, sys.stdlib_module_names)

    def test_display_constants_are_non_empty(self) -> None:
        for value in (
            brand.PRODUCT_NAME,
            brand.PRODUCT_FULL_NAME,
            brand.PRODUCT_AUTHOR,
            brand.PRODUCT_LICENSE,
            brand.PRODUCT_TAGLINE,
            brand.REPO_URL,
            brand.TRADEMARK_NOTICE,
        ):
            self.assertIsInstance(value, str)
            self.assertTrue(value.strip())

    def test_approved_brand_identity_and_trademark_notice(self) -> None:
        self.assertEqual(brand.PRODUCT_NAME, "File Organizer")
        self.assertEqual(brand.PRODUCT_FULL_NAME, "Python File Organizer")
        self.assertEqual(brand.PRODUCT_AUTHOR, "Rudra Bandekar")
        notice = brand.TRADEMARK_NOTICE
        self.assertIn("Python", notice)
        self.assertIn("Python Software Foundation", notice)
        self.assertIn(brand.PRODUCT_AUTHOR, notice)
        self.assertIn("independent", notice.lower())
        self.assertIn("not affiliated", notice.lower())
        self.assertIn("endorsed", notice.lower())
        self.assertNotIn("with permission", notice.lower())

    def test_readme_documents_trademark_and_unsigned_policy(self) -> None:
        readme_path = Path(__file__).resolve().parent.parent / "README.md"
        text = readme_path.read_text(encoding="utf-8")
        self.assertIn("Python Software Foundation", text)
        self.assertIn("https://www.python.org/psf/trademarks/", text)
        self.assertIn('Get-FileHash -LiteralPath "PATH_TO_FILE" -Algorithm SHA256', text)
        self.assertIn("not publisher identity", text)
        self.assertIn("not affiliated", text.lower())
        self.assertNotIn("with permission", text.lower())

    def test_compatibility_locked_identifiers_preserved(self) -> None:
        # Must remain unchanged unless a tested, reversible migration ships.
        self.assertEqual(brand.APP_DATA_DIR_NAME, "FileOrganizer")
        self.assertEqual(brand.LOG_FILE_NAME, "file-organizer.log")
        self.assertEqual(brand.QUARANTINE_DIR_NAME, ".file_organizer_quarantine")
        self.assertEqual(brand.MUTEX_PREFIX, "Global\\PythonFileOrganizer")
        self.assertEqual(brand.EXPORT_FORMAT, "python-file-organizer-export")

    def test_modules_wire_directly_to_brand_constants(self) -> None:
        self.assertIs(APP_DIR_NAME, brand.APP_DATA_DIR_NAME)
        self.assertIs(LOG_FILE_NAME, brand.LOG_FILE_NAME)
        self.assertIs(QUARANTINE_DIR_NAME, brand.QUARANTINE_DIR_NAME)
        self.assertIs(DUP_QUARANTINE_DIR_NAME, brand.QUARANTINE_DIR_NAME)
        self.assertIs(_MUTEX_PREFIX, brand.MUTEX_PREFIX)
        self.assertIs(EXPORT_FORMAT, brand.EXPORT_FORMAT)
        paths = get_app_data_paths(base_dir=Path(__file__).resolve().parent)
        self.assertEqual(paths.log_file.name, brand.LOG_FILE_NAME)

    def test_setuptools_py_modules_includes_brand(self) -> None:
        pyproject_path = Path(__file__).resolve().parent.parent / "pyproject.toml"
        data = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
        py_modules = data["tool"]["setuptools"]["py-modules"]
        self.assertIn("brand", py_modules)


if __name__ == "__main__":
    unittest.main()
