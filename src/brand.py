"""Single source of truth for product branding and legacy compatibility IDs.

Separates:
  1. Public-facing display branding (owner-approved under B-7 Option 3:
     retained as ``File Organizer`` / ``Python File Organizer`` published by
     ``Rudra Bandekar`` with Python Software Foundation trademark attribution
     and non-endorsement notice; no legal trademark clearance claimed).
  2. Compatibility-locked storage, IPC, quarantine, and export identifiers.
     Do NOT change compatibility-locked constants without a tested, reversible
     migration strategy covering existing user data, Undo journals, and
     quarantine records.
"""

from __future__ import annotations

# ---------------------------------------------------------------------------
# 1. Public-facing display identity (single edit point for approved rebrand)
# ---------------------------------------------------------------------------
PRODUCT_NAME = "File Organizer"
PRODUCT_FULL_NAME = "Python File Organizer"
PRODUCT_AUTHOR = "Rudra Bandekar"
PRODUCT_LICENSE = "MIT License"
PRODUCT_TAGLINE = "Offline, safe file organization for Windows"
REPO_URL = "https://github.com/Rudra070707/Python-File-Organizer"
TRADEMARK_NOTICE = (
    '"Python" is a trademark or registered trademark of the Python Software '
    "Foundation. Python File Organizer is an independent open-source project "
    "by Rudra Bandekar and is not affiliated with, sponsored by, endorsed by, "
    "or certified by the Python Software Foundation."
)

# ---------------------------------------------------------------------------
# 2. Compatibility-locked identifiers (preserve for v2.0 / v3.0 data safety)
# ---------------------------------------------------------------------------
APP_DATA_DIR_NAME = "FileOrganizer"
LOG_FILE_NAME = "file-organizer.log"
QUARANTINE_DIR_NAME = ".file_organizer_quarantine"
MUTEX_PREFIX = "Global\\PythonFileOrganizer"
EXPORT_FORMAT = "python-file-organizer-export"

__all__ = [
    "APP_DATA_DIR_NAME",
    "EXPORT_FORMAT",
    "LOG_FILE_NAME",
    "MUTEX_PREFIX",
    "PRODUCT_AUTHOR",
    "PRODUCT_FULL_NAME",
    "PRODUCT_LICENSE",
    "PRODUCT_NAME",
    "PRODUCT_TAGLINE",
    "QUARANTINE_DIR_NAME",
    "REPO_URL",
    "TRADEMARK_NOTICE",
]
