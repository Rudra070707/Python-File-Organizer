"""Targeted regression tests for Phase 3 remediation (safety, typing, WCAG, smoke helpers)."""

from __future__ import annotations

import ast
import logging
import os
import stat
import sys
import tkinter as tk
from pathlib import Path
from unittest import mock

import pytest
from src.core.duplicates import (
    DuplicateEntryStatus,
    DuplicateFileEntry,
    DuplicateGroup,
    DuplicateScanResult,
    DuplicateScanStatus,
)
from src.core.models import (
    DuplicateStrategy,
    OperationCancelledError,
    OperationPhase,
    SourceIdentity,
)
from src.core.quarantine import (
    QuarantineExecutionError,
    QuarantineStatus,
    QuarantineValidationError,
)
from src.core.rules import RuleAction, RuleConfig, RulesConfig, RuleType
from src.infrastructure.storage import StorageError
from src.presentation import icons
from src.presentation.app import FileOrganizerV2App
from src.presentation.dialogs import _restore_focus
from src.presentation.theme import DARK_PALETTE, LIGHT_PALETTE, ThemePalette
from src.presentation.views.duplicates_view import DuplicatesView
from src.services import export_service
from src.services.history_service import HistoryService
from src.services.profile_service import ProfileService
from src.services.quarantine_service import QuarantineService
from src.services.rules_service import RulesService
from src.services.settings_service import SettingsService, ThemePreference


def _relative_luminance(hex_color: str) -> float:
    h = hex_color.lstrip("#")
    rgb = [int(h[i : i + 2], 16) / 255.0 for i in (0, 2, 4)]
    lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def _contrast_ratio(fg: str, bg: str) -> float:
    l1 = _relative_luminance(fg)
    l2 = _relative_luminance(bg)
    return (max(l1, l2) + 0.05) / (min(l1, l2) + 0.05)


def _active_normal_text_pairs(palette: ThemePalette) -> list[tuple[str, str, str]]:
    return [
        ("text on bg", palette.text, palette.bg),
        ("text on surface", palette.text, palette.surface),
        ("text on surface_alt", palette.text, palette.surface_alt),
        ("text_secondary on surface", palette.text_secondary, palette.surface),
        ("text_secondary on sidebar_bg", palette.text_secondary, palette.sidebar_bg),
        ("text_muted on bg", palette.text_muted, palette.bg),
        ("text_muted on surface", palette.text_muted, palette.surface),
        ("text_muted on surface_alt", palette.text_muted, palette.surface_alt),
        ("accent on surface", palette.accent, palette.surface),
        ("accent on sidebar_active", palette.accent, palette.sidebar_active),
        ("accent on accent_soft", palette.accent, palette.accent_soft),
        ("accent_text on accent", palette.accent_text, palette.accent),
        ("accent_text on accent_hover", palette.accent_text, palette.accent_hover),
        ("accent_text on error (Danger.TButton)", palette.accent_text, palette.error),
        ("accent_text on success (step badge)", palette.accent_text, palette.success),
        ("success on success_bg", palette.success, palette.success_bg),
        ("success on surface", palette.success, palette.surface),
        ("warning on warning_bg", palette.warning, palette.warning_bg),
        ("warning on surface", palette.warning, palette.surface),
        ("error on error_bg", palette.error, palette.error_bg),
        ("error on surface", palette.error, palette.surface),
        ("indigo on indigo_soft", palette.indigo, palette.indigo_soft),
        ("tree_select_fg on tree_select_bg", palette.tree_select_fg, palette.tree_select_bg),
        ("tooltip_fg on tooltip_bg", palette.tooltip_fg, palette.tooltip_bg),
    ]


@pytest.mark.parametrize("palette", [LIGHT_PALETTE, DARK_PALETTE], ids=["light", "dark"])
def test_palette_wcag_aa_normal_text_contrast(palette: ThemePalette) -> None:
    failures: list[str] = []
    for label, fg, bg in _active_normal_text_pairs(palette):
        ratio = _contrast_ratio(fg, bg)
        if ratio < 4.5:
            failures.append(f"{palette.name} {label} ({fg} on {bg}) = {ratio:.2f}:1")
    assert not failures, "WCAG 2.2 AA contrast failures:\n" + "\n".join(failures)


def test_export_overwrite_missing_identity_fails_closed(tmp_path: Path) -> None:
    target = tmp_path / "out.csv"
    target.write_text("existing\n", encoding="utf-8")
    with pytest.raises(StorageError, match="valid destination identity"):
        export_service.atomic_write_export(
            target,
            "new\n",
            encoding="utf-8",
            allow_overwrite=True,
            expected_destination_identity=None,
        )
    assert target.read_text(encoding="utf-8") == "existing\n"


def test_zero_assert_statements_in_src() -> None:
    """Ensure runtime safety never relies on assert (stripped under python -O)."""
    src_root = Path(__file__).resolve().parents[1] / "src"
    assert_sites: list[str] = []
    for py_file in sorted(src_root.rglob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Assert):
                assert_sites.append(f"{py_file.relative_to(src_root.parent)}:{node.lineno}")
    assert not assert_sites, f"Found assert statement(s) in src/: {assert_sites}"


def test_quarantine_plan_rejects_missing_identity_without_assert(tmp_path: Path) -> None:
    root = tmp_path / "scan"
    root.mkdir()
    f1 = root / "a.txt"
    f2 = root / "b.txt"
    f1.write_text("same", encoding="utf-8")
    f2.write_text("same", encoding="utf-8")
    entry_a = DuplicateFileEntry(
        path=str(f1),
        filename="a.txt",
        size_bytes=4,
        sha256="a" * 64,
        identity=None,
        status=DuplicateEntryStatus.VERIFIED,
    )
    entry_b = DuplicateFileEntry(
        path=str(f2),
        filename="b.txt",
        size_bytes=4,
        sha256="a" * 64,
        identity=SourceIdentity(dev=1, ino=2, size_bytes=4, mtime_ns=1),
        status=DuplicateEntryStatus.VERIFIED,
    )
    group = DuplicateGroup(
        group_id="dup-1",
        sha256="a" * 64,
        size_bytes=4,
        files=(entry_a, entry_b),
        hard_link_aliases=(),
    )
    scan_result = DuplicateScanResult(
        status=DuplicateScanStatus.COMPLETED,
        root_folder=str(root),
        files_examined=2,
        unique_size_skipped_count=0,
        candidate_files_count=2,
        candidate_bytes=8,
        files_hashed=2,
        files_skipped=0,
        files_inaccessible=0,
        directories_skipped=0,
        hard_link_alias_count=0,
        groups=(group,),
    )
    history = HistoryService(base_dir=tmp_path / "appdata")
    qsvc = QuarantineService(history_service=history)
    with (
        mock.patch(
            "src.services.quarantine_service.safe_fs.is_persistent_undo_supported",
            return_value=True,
        ),
        pytest.raises(QuarantineValidationError, match="reliable identity metadata"),
    ):
        qsvc.build_plan(scan_result, (str(f1),))


def test_quarantine_execution_error_type_exists_for_non_assert_guard() -> None:
    err = QuarantineExecutionError(
        "unknown error",
        operation_id="op-1",
        status=QuarantineStatus.FAILED,
        journal_retained=False,
    )
    assert err.status is QuarantineStatus.FAILED
    assert "unknown error" in str(err)


def test_rules_config_rejects_missing_target_category_without_assert() -> None:
    bad_rule = mock.MagicMock(spec=RuleConfig)
    bad_rule.rule_id = "r1"
    bad_rule.name = "Bad Include"
    bad_rule.action = RuleAction.INCLUDE
    bad_rule.rule_type = RuleType.EXTENSION
    bad_rule.enabled = True
    bad_rule.target_category = None
    bad_rule.pattern = ".tmp"
    bad_rule.min_size_bytes = None
    bad_rule.max_size_bytes = None
    bad_rule.case_sensitive = False
    with pytest.raises(ValueError, match="requires target_category"):
        RulesConfig(rules=(bad_rule,))


def test_profile_and_rules_services_handle_missing_storage_path_without_assert(
    tmp_path: Path,
) -> None:
    fake_paths = mock.MagicMock(profiles_file=None, rules_file=None)
    with (
        mock.patch("src.services.profile_service.get_app_data_paths", return_value=fake_paths),
        pytest.raises(StorageError, match="Profiles storage path"),
    ):
        ProfileService(base_dir=tmp_path)
    with (
        mock.patch("src.services.rules_service.get_app_data_paths", return_value=fake_paths),
        pytest.raises(StorageError, match="Rules storage path"),
    ):
        RulesService(base_dir=tmp_path)


def test_open_verified_directory_rejects_links_and_non_dirs(tmp_path: Path) -> None:
    target = tmp_path / "data"
    target.mkdir()
    reg_file = tmp_path / "plain.txt"
    reg_file.write_text("hi", encoding="utf-8")

    fake_app = object.__new__(FileOrganizerV2App)
    fake_app.root = mock.MagicMock()

    with (
        mock.patch("src.presentation.app.safe_fs._is_link_or_junction", return_value=True),
        mock.patch("src.presentation.app.show_error") as mock_err,
        mock.patch.object(os, "startfile", create=True) as mock_start,
    ):
        FileOrganizerV2App._open_verified_directory(
            fake_app,
            target,
            title="Data Folder",
            missing_message="missing",
            non_windows_message="info",
        )
        mock_err.assert_called_once()
        mock_start.assert_not_called()

    with (
        mock.patch(
            "src.presentation.app.safe_fs._is_link_or_junction",
            side_effect=[True, False],
        ),
        mock.patch("src.presentation.app.show_error") as mock_err,
        mock.patch.object(os, "startfile", create=True) as mock_start,
    ):
        FileOrganizerV2App._open_verified_directory(
            fake_app,
            target / "logs",
            title="Logs Folder",
            missing_message="missing",
            non_windows_message="info",
            check_parent=True,
        )
        mock_err.assert_called_once()
        mock_start.assert_not_called()

    with (
        mock.patch("src.presentation.app.safe_fs._is_link_or_junction", return_value=False),
        mock.patch("src.presentation.app.show_error") as mock_err,
        mock.patch.object(os, "startfile", create=True) as mock_start,
    ):
        FileOrganizerV2App._open_verified_directory(
            fake_app,
            reg_file,
            title="Data Folder",
            missing_message="missing",
            non_windows_message="info",
        )
        mock_err.assert_called_once()
        mock_start.assert_not_called()

    with (
        mock.patch("src.presentation.app.safe_fs._is_link_or_junction", return_value=False),
        mock.patch("src.presentation.app.show_info") as mock_info,
        mock.patch.object(os, "startfile", create=True) as mock_start,
    ):
        FileOrganizerV2App._open_verified_directory(
            fake_app,
            tmp_path / "does_not_exist",
            title="Data Folder",
            missing_message="not created yet",
            non_windows_message="info",
        )
        mock_info.assert_called_once()
        mock_start.assert_not_called()

    fake_stat = mock.MagicMock(st_mode=stat.S_IFDIR)
    with (
        mock.patch("src.presentation.app.safe_fs._is_link_or_junction", return_value=False),
        mock.patch("src.presentation.app.os.lstat", return_value=fake_stat),
        mock.patch.object(os, "startfile", create=True) as mock_start,
    ):
        FileOrganizerV2App._open_verified_directory(
            fake_app,
            target,
            title="Data Folder",
            missing_message="missing",
            non_windows_message="info",
        )
        mock_start.assert_called_once_with(str(target))

    real_hasattr = hasattr
    with (
        mock.patch("src.presentation.app.safe_fs._is_link_or_junction", return_value=False),
        mock.patch("src.presentation.app.os.lstat", return_value=fake_stat),
        mock.patch(
            "builtins.hasattr",
            side_effect=lambda obj, name: False if name == "startfile" else real_hasattr(obj, name),
        ),
        mock.patch("src.presentation.app.show_info") as mock_info,
    ):
        FileOrganizerV2App._open_verified_directory(
            fake_app,
            target,
            title="Data Folder",
            missing_message="missing",
            non_windows_message="non-windows info",
        )
        mock_info.assert_called_once_with(fake_app.root, "Data Folder", "non-windows info")


def test_operation_cancelled_error_accepts_sequence_of_mappings() -> None:
    moved: list[dict[str, object]] = [{"source": "a", "destination": "b"}]
    err = OperationCancelledError(
        "cancelled",
        phase=OperationPhase.EXECUTING,
        moved_files=moved,
        restored_files=(),
        unrestored_files=[],
    )
    assert err.moved_files == ({"source": "a", "destination": "b"},)


def test_settings_service_update_unset_sentinel_preserves_and_clears(tmp_path: Path) -> None:
    svc = SettingsService(base_dir=tmp_path)
    svc.load()
    saved = svc.update(
        last_folder=str(tmp_path / "folder"),
        duplicate_strategy=DuplicateStrategy.SKIP,
        theme=ThemePreference.DARK,
        reduced_motion=True,
        onboarding_completed=True,
        onboarding_steps=["select_folder"],
    )
    assert saved.last_folder == str(tmp_path / "folder")
    assert saved.onboarding_steps == ("select_folder",)

    kept = svc.update(reduced_motion=False)
    assert kept.last_folder == str(tmp_path / "folder")
    assert kept.theme is ThemePreference.DARK
    assert kept.reduced_motion is False

    cleared = svc.update(last_folder=None)
    assert cleared.last_folder is None

    with pytest.raises(ValueError, match="onboarding_steps"):
        svc.update(onboarding_steps="invalid")  # type: ignore[arg-type]


def test_profile_and_rules_invalid_values_log_without_kwargs_collision(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    test_logger = logging.getLogger("pfo.phase3.test_services")
    with caplog.at_level(logging.WARNING, logger=test_logger.name):
        psvc = ProfileService(base_dir=tmp_path, logger=test_logger)
        psvc._store.path.parent.mkdir(parents=True, exist_ok=True)
        psvc._store.path.write_text(
            '{"schema_version": 1, "data": {"profiles": "bad"}}', encoding="utf-8"
        )
        loaded_p = psvc.load()
        assert loaded_p.profiles == ()

        rsvc = RulesService(base_dir=tmp_path, logger=test_logger)
        rsvc._store.path.parent.mkdir(parents=True, exist_ok=True)
        rsvc._store.path.write_text(
            '{"schema_version": 1, "data": {"rules": "bad"}}', encoding="utf-8"
        )
        loaded_r = rsvc.load()
        assert loaded_r.rules == ()

    messages = " | ".join(rec.getMessage() for rec in caplog.records)
    assert "profiles_invalid_values_recovered" in messages
    assert "rules_invalid_values_recovered" in messages
    assert "backup_created=True" in messages


def test_icons_draw_all_and_duplicates_listbox_uses_tokens() -> None:
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tk unavailable: {exc}")
    try:
        root.withdraw()
        canvas = tk.Canvas(root, width=24, height=24)
        for name in (
            "dashboard",
            "home",
            "organize",
            "folder",
            "analytics",
            "duplicates",
            "history",
            "undo",
            "profiles",
            "rules",
            "help",
            "book",
            "settings",
            "shield",
            "search",
            "check",
            "arrow_right",
            "back",
            "forward",
            "sun",
            "moon",
            "sparkle",
            "tour",
            "info",
            "warning",
            "lock",
            "refresh",
            "play",
            "about",
            "fallback",
        ):
            icons.draw_vector_icon(canvas, name, DARK_PALETTE.accent, size=18, bg=DARK_PALETTE.bg)
        assert canvas.find_all()

        lb = tk.Listbox(root)
        fake_view = object.__new__(DuplicatesView)
        fake_view.roots_listbox = lb
        DuplicatesView._apply_roots_listbox_palette(fake_view, DARK_PALETTE)
        assert lb.cget("selectbackground") == DARK_PALETTE.tree_select_bg
        assert lb.cget("selectforeground") == DARK_PALETTE.tree_select_fg

        _restore_focus(None)
        fake_widget = mock.MagicMock()
        fake_widget.winfo_exists.return_value = True
        _restore_focus(fake_widget)
        fake_widget.focus_set.assert_called_once()
        gone_widget = mock.MagicMock()
        gone_widget.winfo_exists.return_value = False
        _restore_focus(gone_widget)
        gone_widget.focus_set.assert_not_called()
    finally:
        root.destroy()


def test_smoke_test_pid_family_and_strict_ownership() -> None:
    tools_dir = str(Path(__file__).resolve().parents[1] / "tools" / "gui_smoke")
    if tools_dir not in sys.path:
        sys.path.insert(0, tools_dir)
    import smoke_test

    parent_map = {100: 1, 200: 100, 300: 200, 999: 5}
    family = smoke_test._compute_pid_family(100, parent_map)
    assert family == {100, 200, 300}

    assert smoke_test._is_owned_new_window(
        hwnd=500,
        window_pid=300,
        title="File Organizer v3.0.0.dev0",
        is_visible=True,
        pid_family=family,
        pre_existing_hwnds={400},
    )
    # Reject unrelated process even with matching title
    assert not smoke_test._is_owned_new_window(
        hwnd=501,
        window_pid=999,
        title="File Organizer v3.0.0.dev0",
        is_visible=True,
        pid_family=family,
        pre_existing_hwnds=set(),
    )
    # Reject pre-existing HWND even if PID overlaps
    assert not smoke_test._is_owned_new_window(
        hwnd=400,
        window_pid=200,
        title="File Organizer v3.0.0.dev0",
        is_visible=True,
        pid_family=family,
        pre_existing_hwnds={400},
    )
    # Reject hidden window
    assert not smoke_test._is_owned_new_window(
        hwnd=502,
        window_pid=200,
        title="File Organizer v3.0.0.dev0",
        is_visible=False,
        pid_family=family,
        pre_existing_hwnds=set(),
    )


def test_open_quarantine_folder_validates_grandparent_root_and_structure(tmp_path: Path) -> None:
    root_dir = tmp_path / "selected_root"
    q_container = root_dir / ".file_organizer_quarantine"
    op_dir = q_container / "quarantine-1234"
    op_dir.mkdir(parents=True)

    fake_app = object.__new__(FileOrganizerV2App)
    fake_app.root = mock.MagicMock()
    fake_app.duplicates_view = mock.MagicMock(last_quarantine_dir=str(tmp_path / "wrong" / "op"))

    # 1. Rejects directory not inside .file_organizer_quarantine
    with (
        mock.patch("src.presentation.app.show_error") as mock_err,
        mock.patch("src.presentation.app.FileOrganizerV2App._open_verified_directory") as mock_open,
    ):
        FileOrganizerV2App.open_quarantine_folder(fake_app)
        mock_err.assert_called_once()
        mock_open.assert_not_called()

    # 2. Rejects grandparent <selected_root> when it is a symlink or NTFS junction
    fake_app.duplicates_view.last_quarantine_dir = str(op_dir)
    with (
        mock.patch("src.presentation.app.safe_fs._is_link_or_junction", return_value=True),
        mock.patch("src.presentation.app.show_error") as mock_err,
        mock.patch("src.presentation.app.FileOrganizerV2App._open_verified_directory") as mock_open,
    ):
        FileOrganizerV2App.open_quarantine_folder(fake_app)
        mock_err.assert_called_once()
        mock_open.assert_not_called()

    # 3. Rejects grandparent when lstat reports non-directory
    fake_file_stat = mock.MagicMock(st_mode=stat.S_IFREG)
    with (
        mock.patch("src.presentation.app.safe_fs._is_link_or_junction", return_value=False),
        mock.patch("src.presentation.app.os.lstat", return_value=fake_file_stat),
        mock.patch("src.presentation.app.show_error") as mock_err,
        mock.patch("src.presentation.app.FileOrganizerV2App._open_verified_directory") as mock_open,
    ):
        FileOrganizerV2App.open_quarantine_folder(fake_app)
        mock_err.assert_called_once()
        mock_open.assert_not_called()

    # 5. Rejects NUL byte, relative path, and dot/parent traversal segments
    for bad_path in (
        f"{op_dir}\x00evil",
        "   ",
        "relative/.file_organizer_quarantine/op",
        str(q_container / ".."),
    ):
        fake_app.duplicates_view.last_quarantine_dir = bad_path
        with (
            mock.patch("src.presentation.app.show_error") as mock_err,
            mock.patch(
                "src.presentation.app.FileOrganizerV2App._open_verified_directory"
            ) as mock_open,
        ):
            FileOrganizerV2App.open_quarantine_folder(fake_app)
            mock_err.assert_called_once()
            mock_open.assert_not_called()

    # 6. Handles missing or unreadable grandparent root cleanly
    fake_app.duplicates_view.last_quarantine_dir = str(op_dir)
    with (
        mock.patch("src.presentation.app.safe_fs._is_link_or_junction", return_value=False),
        mock.patch("src.presentation.app.os.lstat", side_effect=FileNotFoundError("gone")),
        mock.patch("src.presentation.app.show_info") as mock_info,
        mock.patch("src.presentation.app.FileOrganizerV2App._open_verified_directory") as mock_open,
    ):
        FileOrganizerV2App.open_quarantine_folder(fake_app)
        mock_info.assert_called_once()
        mock_open.assert_not_called()

    with (
        mock.patch("src.presentation.app.safe_fs._is_link_or_junction", return_value=False),
        mock.patch("src.presentation.app.os.lstat", side_effect=PermissionError("denied")),
        mock.patch("src.presentation.app.show_error") as mock_err,
        mock.patch("src.presentation.app.FileOrganizerV2App._open_verified_directory") as mock_open,
    ):
        FileOrganizerV2App.open_quarantine_folder(fake_app)
        mock_err.assert_called_once()
        mock_open.assert_not_called()

    # 4. Delegates cleanly when all 3 tiers pass validation
    fake_dir_stat = mock.MagicMock(st_mode=stat.S_IFDIR)
    with (
        mock.patch("src.presentation.app.safe_fs._is_link_or_junction", return_value=False),
        mock.patch("src.presentation.app.os.lstat", return_value=fake_dir_stat),
        mock.patch("src.presentation.app.FileOrganizerV2App._open_verified_directory") as mock_open,
    ):
        FileOrganizerV2App.open_quarantine_folder(fake_app)
        mock_open.assert_called_once()
        assert mock_open.call_args.args[0] == op_dir
        assert mock_open.call_args.kwargs["check_parent"] is True
