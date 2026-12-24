"""Shared category definitions, compound extensions, and common type aliases."""

from __future__ import annotations

from pathlib import Path

# ============================================================================
# TYPE ALIASES
# ============================================================================

PathLike = str | Path

# Kept as dict[str, object] for compatibility with the existing project,
# tests, GUI code, and operation-history structures.
MoveRecord = dict[str, object]


# ============================================================================
# FILE CATEGORIES
# ============================================================================

FILE_CATEGORIES: dict[str, set[str]] = {
    "Images": {
        ".jpg",
        ".jpeg",
        ".png",
        ".gif",
        ".bmp",
        ".webp",
        ".svg",
        ".ico",
        ".tiff",
        ".tif",
        ".avif",
        ".heic",
        ".heif",
        ".raw",
        ".cr2",
        ".cr3",
        ".nef",
        ".arw",
    },
    "Documents": {
        ".pdf",
        ".doc",
        ".docx",
        ".txt",
        ".rtf",
        ".odt",
        ".xls",
        ".xlsx",
        ".csv",
        ".ppt",
        ".pptx",
        ".odp",
        ".ods",
        ".md",
        ".markdown",
        ".log",
    },
    "Videos": {
        ".mp4",
        ".mkv",
        ".avi",
        ".mov",
        ".wmv",
        ".flv",
        ".webm",
        ".m4v",
        ".3gp",
        ".mpeg",
        ".mpg",
        ".mts",
        ".m2ts",
    },
    "Music": {
        ".mp3",
        ".wav",
        ".aac",
        ".flac",
        ".ogg",
        ".m4a",
        ".wma",
        ".opus",
        ".aiff",
        ".alac",
    },
    "Archives": {
        ".zip",
        ".rar",
        ".7z",
        ".tar",
        ".gz",
        ".bz2",
        ".xz",
        ".tgz",
        ".tbz2",
    },
    "Programs": {
        ".exe",
        ".msi",
        ".bat",
        ".cmd",
        ".sh",
        ".ps1",
        ".py",
        ".pyw",
        ".c",
        ".h",
        ".cpp",
        ".cc",
        ".cxx",
        ".hpp",
        ".java",
        ".jar",
        ".js",
        ".jsx",
        ".ts",
        ".tsx",
        ".html",
        ".htm",
        ".css",
        ".scss",
        ".sass",
        ".php",
        ".go",
        ".rs",
        ".rb",
        ".swift",
        ".kt",
        ".kts",
        ".dart",
        ".lua",
        ".sql",
        ".json",
        ".xml",
        ".yml",
        ".yaml",
    },
}


# ============================================================================
# CATEGORY ORDER
# ============================================================================

# Kept separate from FILE_CATEGORIES because GUI presentation order may
# differ from the internal category mapping.
CATEGORY_ORDER: list[str] = [
    "Images",
    "Documents",
    "Videos",
    "Music",
    "Archives",
    "Programs",
    "Others",
]


# ============================================================================
# SPECIAL COMPOUND EXTENSIONS
# ============================================================================

# Compound extensions must be checked before Path.suffix.
#
# Example:
#     example.tar.gz
#
# Path.suffix returns ".gz", but the complete archive extension is ".tar.gz".
COMPOUND_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".tar.gz",
        ".tar.bz2",
        ".tar.xz",
        ".tar.zst",
        ".tar.lz",
        ".tar.lzma",
    }
)


# A deterministic order is preferable to iterating directly over a
# frozenset. This does not change classification; it only makes the
# implementation predictable.
_COMPOUND_EXTENSIONS_SORTED: tuple[str, ...] = tuple(
    sorted(
        COMPOUND_EXTENSIONS,
        key=len,
        reverse=True,
    )
)


# ============================================================================
# PRECOMPUTED EXTENSION LOOKUP
# ============================================================================

EXTENSION_TO_CATEGORY: dict[str, str] = {
    extension.casefold(): category
    for category, extensions in FILE_CATEGORIES.items()
    for extension in extensions
}


__all__ = [
    "CATEGORY_ORDER",
    "COMPOUND_EXTENSIONS",
    "EXTENSION_TO_CATEGORY",
    "FILE_CATEGORIES",
    "MoveRecord",
    "PathLike",
]
