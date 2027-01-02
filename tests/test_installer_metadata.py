"""Metadata, branding, and notice parity checks for Windows installer packaging."""

from __future__ import annotations

import re
import tomllib
import unittest
from pathlib import Path

from src import brand, version

REPO_ROOT = Path(__file__).resolve().parent.parent
ISS_PATH = REPO_ROOT / "packaging" / "installer.iss"
NOTICES_PATH = REPO_ROOT / "packaging" / "THIRD_PARTY_NOTICES.txt"
VERSION_INFO_PATH = REPO_ROOT / "packaging" / "version_info.txt"
PYPROJECT_PATH = REPO_ROOT / "pyproject.toml"


class TestInstallerMetadata(unittest.TestCase):
    def test_version_parity_across_source_pyproject_and_packaging(self) -> None:
        pyproject = tomllib.loads(PYPROJECT_PATH.read_text(encoding="utf-8"))
        self.assertEqual(pyproject["project"]["version"], version.__version__)

        vi_text = VERSION_INFO_PATH.read_text(encoding="utf-8")
        self.assertIn(f'StringStruct("FileVersion", "{version.__version__}")', vi_text)
        self.assertIn(f'StringStruct("ProductVersion", "{version.__version__}")', vi_text)

        iss_text = ISS_PATH.read_text(encoding="utf-8")
        self.assertIn(f'#define AppVersion "{version.__version__}"', iss_text)

    def test_installer_matches_approved_branding_and_safety_invariants(self) -> None:
        iss_text = ISS_PATH.read_text(encoding="utf-8")
        self.assertIn(f'#define AppName "{brand.PRODUCT_NAME}"', iss_text)
        self.assertIn(f'#define AppFullName "{brand.PRODUCT_FULL_NAME}"', iss_text)
        self.assertIn(f'#define AppPublisher "{brand.PRODUCT_AUTHOR}"', iss_text)
        self.assertIn("#define AppCopyright", iss_text)
        self.assertIn("VersionInfoCopyright={#AppCopyright}", iss_text)
        self.assertIn("VersionInfoProductVersion={#AppFileVersion}", iss_text)
        self.assertIn("VersionInfoProductTextVersion={#AppVersion}", iss_text)
        self.assertIn("VersionInfoTextVersion={#AppVersion}", iss_text)
        self.assertIn("PrivilegesRequired=lowest", iss_text)
        self.assertIn("AppId={{8C3A7E4B-5D21-4E69-9A14-2B8F6C0D7E52}", iss_text)
        self.assertIn("ArchitecturesAllowed=x64compatible", iss_text)
        self.assertIsNone(re.search(r"^\s*\[UninstallDelete\]", iss_text, re.MULTILINE))
        self.assertIn("function InitializeSetup(): Boolean;", iss_text)
        self.assertIn("function ParsePfoVersion(", iss_text)
        self.assertIn("function EvaluateInstallDecision(", iss_text)
        self.assertIn("DECISION_DOWNGRADE", iss_text)
        self.assertIn("DECISION_MISSING_META", iss_text)
        self.assertIn("DECISION_MALFORMED_INSTALLED", iss_text)

    def test_third_party_notices_contains_psf_trademark_notice(self) -> None:
        notices = NOTICES_PATH.read_text(encoding="utf-8")
        self.assertIn("Python Software Foundation", notices)
        self.assertIn(brand.PRODUCT_AUTHOR, notices)
        self.assertIn("not affiliated with", notices.lower())
        self.assertIn("https://www.python.org/psf/trademarks/", notices)
        self.assertNotIn("with permission", notices.lower())


if __name__ == "__main__":
    unittest.main()
