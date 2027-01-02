"""Metadata, branding, and notice parity checks for Windows installer packaging."""

from __future__ import annotations

import ast
import re
import tomllib
import unittest
from pathlib import Path
from typing import Any

from src import brand, version

REPO_ROOT = Path(__file__).resolve().parent.parent
ISS_PATH = REPO_ROOT / "packaging" / "installer.iss"
NOTICES_PATH = REPO_ROOT / "packaging" / "THIRD_PARTY_NOTICES.txt"
VERSION_INFO_PATH = REPO_ROOT / "packaging" / "version_info.txt"
PYPROJECT_PATH = REPO_ROOT / "pyproject.toml"

VS_FF_PRERELEASE = 0x00000002
_VERSION_CORE_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)(.*)$")
_PRERELEASE_SUFFIX_RE = re.compile(r"(dev|a|b|rc|alpha|beta|pre|preview)", re.IGNORECASE)
_ALLOWED_PE_CALLS = frozenset(
    {
        "VSVersionInfo",
        "FixedFileInfo",
        "StringFileInfo",
        "StringTable",
        "StringStruct",
        "VarFileInfo",
        "VarStruct",
    }
)


def _eval_pe_node(node: ast.AST) -> Any:
    """Safely evaluate a PyInstaller VSVersionInfo AST node without exec/eval."""
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        if node.func.id not in _ALLOWED_PE_CALLS:
            raise ValueError(f"Unexpected PE resource constructor: {node.func.id}")
        return (
            node.func.id,
            [_eval_pe_node(arg) for arg in node.args],
            {kw.arg: _eval_pe_node(kw.value) for kw in node.keywords if kw.arg is not None},
        )
    if isinstance(node, ast.List):
        return [_eval_pe_node(elt) for elt in node.elts]
    if isinstance(node, ast.Tuple):
        return tuple(_eval_pe_node(elt) for elt in node.elts)
    return ast.literal_eval(node)


def parse_pe_version_info(text: str) -> dict[str, Any]:
    """Parse PyInstaller version_info.txt into structured FixedFileInfo and StringTable data."""
    expr = ast.parse(text, mode="eval")
    root_name, root_args, root_kwargs = _eval_pe_node(expr.body)
    if root_name != "VSVersionInfo" or root_args:
        raise ValueError("Top-level node must be VSVersionInfo(...)")
    ffi_node = root_kwargs.get("ffi")
    if not isinstance(ffi_node, tuple) or ffi_node[0] != "FixedFileInfo":
        raise ValueError("VSVersionInfo must define ffi=FixedFileInfo(...)")
    ffi: dict[str, Any] = ffi_node[2]

    strings: dict[str, str] = {}
    for kid in root_kwargs.get("kids", []):
        if kid[0] != "StringFileInfo":
            continue
        for table in kid[1][0]:
            if table[0] != "StringTable":
                continue
            for entry in table[1][1]:
                if entry[0] == "StringStruct" and len(entry[1]) == 2:
                    key, val = entry[1]
                    strings[str(key)] = str(val)
    return {"ffi": ffi, "strings": strings}


def expected_numeric_core_and_prerelease(ver: str) -> tuple[tuple[int, int, int, int], bool]:
    """Derive 4-tuple PE version and prerelease expectation from PEP 440-style version."""
    match = _VERSION_CORE_RE.match(ver)
    if match is None:
        raise ValueError(f"Unexpected version format: {ver!r}")
    core = (int(match.group(1)), int(match.group(2)), int(match.group(3)), 0)
    is_prerelease = bool(_PRERELEASE_SUFFIX_RE.search(match.group(4)))
    return core, is_prerelease


def validate_pe_version_info(parsed: dict[str, Any], expected_version: str) -> None:
    """Validate numeric versions, string fields, mask, and VS_FF_PRERELEASE flag."""
    expected_core, expect_prerelease = expected_numeric_core_and_prerelease(expected_version)
    ffi = parsed["ffi"]
    strings = parsed["strings"]

    for field in ("filevers", "prodvers"):
        actual = ffi.get(field)
        if actual != expected_core:
            raise AssertionError(f"{field} mismatch: expected {expected_core}, got {actual!r}")

    mask = ffi.get("mask")
    flags = ffi.get("flags")
    if not isinstance(mask, int) or isinstance(mask, bool):
        raise AssertionError(f"Invalid FixedFileInfo mask: {mask!r}")
    if not isinstance(flags, int) or isinstance(flags, bool):
        raise AssertionError(f"Invalid FixedFileInfo flags: {flags!r}")
    if (mask & VS_FF_PRERELEASE) == 0:
        raise AssertionError(f"FixedFileInfo mask {hex(mask)} must include VS_FF_PRERELEASE (0x2)")

    prerelease_set = (flags & VS_FF_PRERELEASE) != 0
    if expect_prerelease != prerelease_set:
        raise AssertionError(
            f"VS_FF_PRERELEASE mismatch for {expected_version!r}: "
            f"expected {expect_prerelease}, got {prerelease_set} (flags={hex(flags)})"
        )
    if not expect_prerelease and flags != 0x0:
        raise AssertionError(
            f"Final release {expected_version!r} must use flags=0x0, got {hex(flags)}"
        )

    if strings.get("FileVersion") != expected_version:
        raise AssertionError(
            f"FileVersion mismatch: expected {expected_version!r}, got {strings.get('FileVersion')!r}"
        )
    if strings.get("ProductVersion") != expected_version:
        raise AssertionError(
            f"ProductVersion mismatch: expected {expected_version!r}, got {strings.get('ProductVersion')!r}"
        )
    if strings.get("OriginalFilename") != "FileOrganizer.exe":
        raise AssertionError(f"OriginalFilename mismatch: {strings.get('OriginalFilename')!r}")


class TestInstallerMetadata(unittest.TestCase):
    def test_version_parity_across_source_pyproject_and_packaging(self) -> None:
        pyproject = tomllib.loads(PYPROJECT_PATH.read_text(encoding="utf-8"))
        self.assertEqual(pyproject["project"]["version"], version.__version__)

        vi_parsed = parse_pe_version_info(VERSION_INFO_PATH.read_text(encoding="utf-8"))
        self.assertEqual(vi_parsed["strings"].get("FileVersion"), version.__version__)
        self.assertEqual(vi_parsed["strings"].get("ProductVersion"), version.__version__)

        iss_text = ISS_PATH.read_text(encoding="utf-8")
        self.assertIn(f'#define AppVersion "{version.__version__}"', iss_text)
        expected_core, _ = expected_numeric_core_and_prerelease(version.__version__)
        expected_dotted = ".".join(str(part) for part in expected_core)
        self.assertIn(f'#define AppFileVersion "{expected_dotted}"', iss_text)

    def test_pe_version_resource_clears_prerelease_for_final_release(self) -> None:
        vi_parsed = parse_pe_version_info(VERSION_INFO_PATH.read_text(encoding="utf-8"))
        validate_pe_version_info(vi_parsed, version.__version__)
        _, expect_prerelease = expected_numeric_core_and_prerelease(version.__version__)
        self.assertEqual(vi_parsed["ffi"]["filevers"], (3, 0, 0, 0))
        self.assertEqual(vi_parsed["ffi"]["prodvers"], (3, 0, 0, 0))
        self.assertEqual(vi_parsed["ffi"]["flags"], 0x2 if expect_prerelease else 0x0)
        self.assertEqual(bool(vi_parsed["ffi"]["flags"] & VS_FF_PRERELEASE), expect_prerelease)

    def test_pe_version_validator_rejects_bad_flags_and_versions(self) -> None:
        base_text = VERSION_INFO_PATH.read_text(encoding="utf-8")
        parsed = parse_pe_version_info(base_text)

        # Final release with VS_FF_PRERELEASE (0x2) set must fail.
        with_prerelease = {
            "ffi": {**parsed["ffi"], "flags": VS_FF_PRERELEASE},
            "strings": dict(parsed["strings"]),
        }
        with self.assertRaisesRegex(AssertionError, "VS_FF_PRERELEASE mismatch"):
            validate_pe_version_info(with_prerelease, "3.0.0")

        # Final release with debug + prerelease flags (0x3) must fail.
        with_debug_pre = {
            "ffi": {**parsed["ffi"], "flags": 0x3},
            "strings": dict(parsed["strings"]),
        }
        with self.assertRaisesRegex(AssertionError, "VS_FF_PRERELEASE mismatch"):
            validate_pe_version_info(with_debug_pre, "3.0.0")

        # Prerelease version missing VS_FF_PRERELEASE must fail.
        pre_strings = {
            **parsed["strings"],
            "FileVersion": "3.0.0.dev0",
            "ProductVersion": "3.0.0.dev0",
        }
        with self.assertRaisesRegex(AssertionError, "VS_FF_PRERELEASE mismatch"):
            validate_pe_version_info(
                {"ffi": {**parsed["ffi"], "flags": 0x0}, "strings": pre_strings}, "3.0.0.dev0"
            )

        # Mask omitting VS_FF_PRERELEASE must fail.
        with self.assertRaisesRegex(AssertionError, "mask .* VS_FF_PRERELEASE"):
            validate_pe_version_info(
                {"ffi": {**parsed["ffi"], "mask": 0x0}, "strings": dict(parsed["strings"])}, "3.0.0"
            )

        # Mismatched numeric version must fail.
        with self.assertRaisesRegex(AssertionError, "filevers mismatch"):
            validate_pe_version_info(
                {
                    "ffi": {**parsed["ffi"], "filevers": (3, 0, 0, 1)},
                    "strings": dict(parsed["strings"]),
                },
                "3.0.0",
            )

        # Non-zero final flag (e.g. VS_FF_DEBUG=0x1) must fail.
        with self.assertRaisesRegex(AssertionError, "flags=0x0"):
            validate_pe_version_info(
                {"ffi": {**parsed["ffi"], "flags": 0x1}, "strings": dict(parsed["strings"])},
                "3.0.0",
            )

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
