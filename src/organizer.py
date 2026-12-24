"""
File Organizer - Backward-Compatible Public Façade

This module preserves the existing ``organizer`` public API (``__all__``)
and internal symbol imports used by the GUI and existing test suite while
delegating all logic to the modular ``core`` package:

    - ``core.constants``: category definitions, ordering, and compound extensions.
    - ``core.rules``: extension classification and filename/category validation.
    - ``core.safe_fs``: low-level Windows/POSIX safety and no-clobber primitives.
    - ``core.planner``: read-only scanning and deterministic planning.
    - ``core.executor``: execution, rollback, undo, and legacy unique-path naming.

This module intentionally contains no GUI code.
"""

from __future__ import annotations

if __package__:
    from .core.constants import (
        CATEGORY_ORDER,
        COMPOUND_EXTENSIONS,
        EXTENSION_TO_CATEGORY,
        FILE_CATEGORIES,
        MoveRecord,
        PathLike,
    )
    from .core.executor import (
        _get_destination_path,
        _rollback_moves,
        get_unique_path,
        organize_folder,
        undo_organization,
    )
    from .core.planner import get_files
    from .core.rules import _split_filename, get_category
    from .core.safe_fs import (
        _common_ancestor,
        _cross_volume_move_no_clobber,
        _directory_chain,
        _entry_exists_no_follow,
        _entry_exists_strict,
        _is_anchor_path,
        _is_cross_device_error,
        _is_junction,
        _is_link_or_junction,
        _is_safe_destination_file,
        _is_safe_regular_file,
        _is_same_path,
        _is_within_root,
        _matches_expected_identity,
        _move_file,
        _no_clobber_move,
        _normalize_path,
        _open_source_windows_no_follow,
        _path_exists,
        _preserve_metadata_best_effort,
        _record_paths,
        _rename_windows_verified_handle,
        _resolve_restore_boundary,
        _restore_single_move,
        _safe_category_directory,
        _SourceIdentityChangedError,
        _unlink_if_same_file,
        _UnsafeCategoryPathError,
        _validate_directory_chain,
        _validate_folder,
        _validate_folder_access,
    )
else:
    from core.constants import (
        CATEGORY_ORDER,
        COMPOUND_EXTENSIONS,
        EXTENSION_TO_CATEGORY,
        FILE_CATEGORIES,
        MoveRecord,
        PathLike,
    )
    from core.executor import (
        _get_destination_path,
        _rollback_moves,
        get_unique_path,
        organize_folder,
        undo_organization,
    )
    from core.planner import get_files
    from core.rules import _split_filename, get_category
    from core.safe_fs import (
        _common_ancestor,
        _cross_volume_move_no_clobber,
        _directory_chain,
        _entry_exists_no_follow,
        _entry_exists_strict,
        _is_anchor_path,
        _is_cross_device_error,
        _is_junction,
        _is_link_or_junction,
        _is_safe_destination_file,
        _is_safe_regular_file,
        _is_same_path,
        _is_within_root,
        _matches_expected_identity,
        _move_file,
        _no_clobber_move,
        _normalize_path,
        _open_source_windows_no_follow,
        _path_exists,
        _preserve_metadata_best_effort,
        _record_paths,
        _rename_windows_verified_handle,
        _resolve_restore_boundary,
        _restore_single_move,
        _safe_category_directory,
        _SourceIdentityChangedError,
        _unlink_if_same_file,
        _UnsafeCategoryPathError,
        _validate_directory_chain,
        _validate_folder,
        _validate_folder_access,
    )

# Retain explicit references for backward-compatible re-exports used by
# external callers, gui.py, and existing tests.
_COMPAT_EXPORTS = (
    MoveRecord,
    PathLike,
    _SourceIdentityChangedError,
    _UnsafeCategoryPathError,
    _common_ancestor,
    _cross_volume_move_no_clobber,
    _directory_chain,
    _entry_exists_no_follow,
    _entry_exists_strict,
    _get_destination_path,
    _is_anchor_path,
    _is_cross_device_error,
    _is_junction,
    _is_link_or_junction,
    _is_safe_destination_file,
    _is_safe_regular_file,
    _is_same_path,
    _is_within_root,
    _matches_expected_identity,
    _move_file,
    _no_clobber_move,
    _normalize_path,
    _open_source_windows_no_follow,
    _path_exists,
    _preserve_metadata_best_effort,
    _record_paths,
    _rename_windows_verified_handle,
    _resolve_restore_boundary,
    _restore_single_move,
    _rollback_moves,
    _safe_category_directory,
    _split_filename,
    _unlink_if_same_file,
    _validate_directory_chain,
    _validate_folder,
    _validate_folder_access,
)

# ============================================================================
# PUBLIC API
# ============================================================================

__all__ = [
    "FILE_CATEGORIES",
    "CATEGORY_ORDER",
    "COMPOUND_EXTENSIONS",
    "EXTENSION_TO_CATEGORY",
    "get_category",
    "get_files",
    "get_unique_path",
    "organize_folder",
    "undo_organization",
]
