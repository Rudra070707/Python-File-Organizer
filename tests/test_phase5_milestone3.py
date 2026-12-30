"""Phase 5 Milestone 3 regression tests: History actions/Undo, keyboard reference, and Settings."""

from __future__ import annotations

import contextlib
import re
import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch

from src.core.models import DuplicateStrategy, FolderIdentity, SourceIdentity
from src.presentation.app import FileOrganizerV2App, build_startup_context
from src.presentation.dialogs import confirm_undo
from src.presentation.help_content import KEYBOARD_SHORTCUTS, get_article
from src.presentation.viewmodels import (
    format_history_selection_summary,
    resolve_history_destination_folder,
)
from src.services.history_service import (
    HistoryOperationStatus,
    MovedFileRecord,
    OperationRecord,
    UndoStatus,
)
from src.services.settings_service import SettingsService, ThemePreference


def _org_record(root: Path, op_id: str, *, multi_cat: bool = False, undone: bool = False):
    moves = [
        MovedFileRecord(
            source=str(root / "a.pdf"),
            destination=str(root / "Documents" / "a.pdf"),
            category="Documents",
            destination_identity=SourceIdentity(dev=1, ino=101, size_bytes=120, mtime_ns=1),
            undone=undone,
        )
    ]
    if multi_cat:
        moves.append(
            MovedFileRecord(
                source=str(root / "b.jpg"),
                destination=str(root / "Images" / "b.jpg"),
                category="Images",
                destination_identity=SourceIdentity(dev=1, ino=102, size_bytes=240, mtime_ns=2),
                undone=undone,
            )
        )
    return OperationRecord(
        operation_id=op_id,
        timestamp="2026-12-29T10:00:00+00:00",
        root_folder=str(root),
        root_identity=FolderIdentity(dev=1, ino=10),
        status=HistoryOperationStatus.COMPLETED,
        undo_status=UndoStatus.UNDONE if undone else UndoStatus.NOT_UNDONE,
        moves=tuple(moves),
    )


def _quarantine_record(root: Path, op_id: str = "op-q1") -> OperationRecord:
    q_dir = root / ".file_organizer_quarantine" / op_id
    return OperationRecord(
        operation_id=op_id,
        timestamp="2026-12-29T11:00:00+00:00",
        root_folder=str(root),
        status=HistoryOperationStatus.COMPLETED,
        undo_status=UndoStatus.NOT_UNDONE,
        operation_type="duplicate_quarantine",
        quarantine_root=str(q_dir),
        moves=(
            MovedFileRecord(
                source=str(root / "dup.bin"),
                destination=str(q_dir / "dup.bin"),
                category="Duplicates",
            ),
        ),
    )


class TestHistoryHelpersAndConfirmUndo(unittest.TestCase):
    """Pure, Tkinter-free verification of History helpers and Undo dialog copy."""

    def test_destination_resolution_handles_single_multi_and_quarantine(self) -> None:
        root = Path("C:/SyntheticRoot")
        self.assertEqual(
            resolve_history_destination_folder(_org_record(root, "op-1", multi_cat=False)),
            str(root / "Documents"),
        )
        self.assertIsNone(
            resolve_history_destination_folder(_org_record(root, "op-2", multi_cat=True))
        )
        q_rec = _quarantine_record(root)
        self.assertEqual(resolve_history_destination_folder(q_rec), q_rec.quarantine_root)

        empty_rec = OperationRecord(
            operation_id="op-0",
            timestamp="2026-12-29T09:00:00+00:00",
            root_folder=str(root),
            status=HistoryOperationStatus.COMPLETED,
            undo_status=UndoStatus.NOT_UNDOABLE,
            moves=(),
        )
        self.assertIsNone(resolve_history_destination_folder(empty_rec))

    def test_selection_summary_reports_honest_eligibility_and_notes(self) -> None:
        root = Path("C:/SyntheticRoot")
        eligible = format_history_selection_summary(
            _org_record(root, "op-1", multi_cat=True),
            platform_undo_supported=True,
        )
        self.assertIn("Undo available (2 file(s) remaining)", eligible)
        self.assertIn("Multiple category subfolders", eligible)

        undone = format_history_selection_summary(
            _org_record(root, "op-2", undone=True),
            platform_undo_supported=True,
        )
        self.assertIn("Already undone", undone)

        posix = format_history_selection_summary(
            _org_record(root, "op-3"),
            platform_undo_supported=False,
        )
        self.assertIn("unavailable on this platform", posix)

        blocked = format_history_selection_summary(
            _org_record(root, "op-4"),
            platform_undo_supported=True,
            recovery_blocked=True,
        )
        self.assertIn("recovery journal", blocked)

    def test_confirm_undo_explains_target_no_clobber_and_limitations(self) -> None:
        parent = unittest.mock.MagicMock()
        with patch("src.presentation.dialogs.messagebox.askyesno", return_value=True) as mock_ask:
            ok = confirm_undo(
                parent,
                move_count=3,
                operation_id="op-abc",
                operation_type="duplicate_quarantine",
                folder_name="DemoFolder",
                already_undone_count=1,
            )
        self.assertTrue(ok)
        _title, message = mock_ask.call_args.args
        self.assertIn("Duplicate Quarantine", message)
        self.assertIn("op-abc", message)
        self.assertIn("DemoFolder", message)
        self.assertIn("Files to attempt: 3", message)
        self.assertIn("Already restored: 1", message)
        self.assertIn("never overwritten", message)
        self.assertIn("not guaranteed", message)
        self.assertIn("never delete history.undo_journal.json", message)


class TestKeyboardShortcutReference(unittest.TestCase):
    """Ensure the Help shortcut catalog matches live root bindings with zero collisions."""

    def test_all_root_bindings_are_documented_without_duplicates(self) -> None:
        app_src = Path("src/presentation/app.py").read_text(encoding="utf-8")
        bound_keys: set[str] = set()
        for match in re.finditer(r'self\.root\.bind\(\s*"<([^>]+)>"', app_src):
            raw = match.group(1)
            if raw.startswith("Control-Key-"):
                bound_keys.add(f"Ctrl+{raw.removeprefix('Control-Key-')}")
            elif raw.startswith("Control-"):
                bound_keys.add(f"Ctrl+{raw.removeprefix('Control-').upper()}")
            else:
                bound_keys.add(raw)

        doc_keys = {keys for _group, keys, _scope, _desc in KEYBOARD_SHORTCUTS}
        self.assertTrue(bound_keys.issubset(doc_keys), f"Undocumented: {bound_keys - doc_keys}")

        seen_pairs: set[tuple[str, str]] = set()
        for group, keys, scope, desc in KEYBOARD_SHORTCUTS:
            pair = (group, keys)
            self.assertNotIn(pair, seen_pairs, f"Duplicate shortcut entry: {pair}")
            seen_pairs.add(pair)
            self.assertTrue(scope.strip())
            self.assertTrue(desc.strip())

        # Ensure Ctrl+D is Dry Run (never Organize) and Delete never implies disk deletion.
        by_key = {(g, k): d for g, k, _s, d in KEYBOARD_SHORTCUTS}
        self.assertIn("Dry Run", by_key[("Operations", "Ctrl+D")])
        self.assertIn("never deletes files", by_key[("Focused Views", "Delete")])

        article = get_article("gs-shortcuts")
        assert article is not None
        self.assertEqual(article.category, "Getting Started")
        rendered = " ".join(
            block.content if isinstance(block.content, str) else " ".join(block.content)
            for block in article.blocks
        )
        for key in bound_keys:
            self.assertIn(key, rendered)


class TestSettingsPersistenceAndRecovery(unittest.TestCase):
    """Verify Settings compatibility, corrupt recovery, and restart persistence."""

    def test_missing_corrupt_and_restart_persistence(self) -> None:
        with tempfile.TemporaryDirectory() as data_dir:
            svc = SettingsService(base_dir=data_dir)
            loaded = svc.load()
            self.assertEqual(loaded.theme, ThemePreference.SYSTEM)
            self.assertEqual(loaded.duplicate_strategy, DuplicateStrategy.RENAME)
            self.assertFalse(loaded.reduced_motion)
            self.assertIsNone(loaded.last_folder)

            # Corrupt settings file falls back safely with recovery warning & backup.
            svc.path.parent.mkdir(parents=True, exist_ok=True)
            svc.path.write_text("{invalid-json", encoding="utf-8")
            recovered = svc.load()
            self.assertTrue(svc.last_load_result.recovered_from_corruption)
            self.assertEqual(recovered.theme, ThemePreference.SYSTEM)
            self.assertIsNotNone(svc.last_load_result.backup_path)

            # Updating one preference preserves unrelated preferences across restart.
            svc.update(
                theme=ThemePreference.DARK,
                duplicate_strategy=DuplicateStrategy.SKIP,
                reduced_motion=True,
                last_folder="C:/ExampleFolder",
            )
            svc.update(last_folder=None)
            restarted = SettingsService(base_dir=data_dir).load()
            self.assertEqual(restarted.theme, ThemePreference.DARK)
            self.assertEqual(restarted.duplicate_strategy, DuplicateStrategy.SKIP)
            self.assertTrue(restarted.reduced_motion)
            self.assertIsNone(restarted.last_folder)


class TestPhase5Milestone3GUI(unittest.TestCase):
    """End-to-end Tk tests for History actions, shortcut link, and Settings UI."""

    def _create_tk_app(self, data_dir: str):
        try:
            root = tk.Tk()
            root.withdraw()
        except tk.TclError as exc:
            self.skipTest(f"Tk unavailable: {exc}")
        ctx = build_startup_context(base_dir=data_dir)
        app = FileOrganizerV2App(root, ctx)
        root.update_idletasks()
        return root, ctx, app

    def _teardown_app(self, root: tk.Tk, ctx, app: FileOrganizerV2App) -> None:
        app._closing = True
        app.animation.dispose()
        if app._poll_job is not None:
            with contextlib.suppress(tk.TclError):
                root.after_cancel(app._poll_job)
            app._poll_job = None
        for handler in list(ctx.logger.handlers):
            handler.close()
            ctx.logger.removeHandler(handler)
        with contextlib.suppress(tk.TclError):
            root.destroy()

    def test_history_contextual_actions_and_verified_folder_opening(self) -> None:
        with (
            tempfile.TemporaryDirectory() as data_dir,
            tempfile.TemporaryDirectory() as work_dir,
        ):
            work = Path(work_dir)
            org_single = _org_record(work, "op-single", multi_cat=False)
            org_multi = _org_record(work, "op-multi", multi_cat=True)
            org_undone = _org_record(work, "op-undone", undone=True)
            q_rec = _quarantine_record(work, "op-q1")
            records = (org_single, org_multi, org_undone, q_rec)

            root, ctx, app = self._create_tk_app(data_dir)
            try:
                app._history_cache = {r.operation_id: r for r in records}
                hv = app.history_view
                hv.show_records(records)

                # Single-category eligible record enables Open Source, Open Destination, Undo.
                hv.tree.selection_set("op-single")
                hv._sync_selection_buttons()
                self.assertEqual(str(hv.open_source_button.cget("state")), "normal")
                self.assertEqual(str(hv.open_dest_button.cget("text")), "Open Destination")
                self.assertEqual(str(hv.open_dest_button.cget("state")), "normal")
                self.assertEqual(
                    str(hv.undo_button.cget("state")),
                    "normal" if app.platform_undo_supported else "disabled",
                )
                self.assertIn("Undo available", hv.detail_var.get())
                self.assertIn("Documents", hv.detail_var.get())

                # Multi-category record disables ambiguous Open Destination.
                hv.tree.selection_set("op-multi")
                hv._sync_selection_buttons()
                self.assertEqual(str(hv.open_dest_button.cget("state")), "disabled")
                self.assertIn("Multiple category subfolders", hv.detail_var.get())

                # Undone record disables Undo.
                hv.tree.selection_set("op-undone")
                hv._sync_selection_buttons()
                self.assertEqual(str(hv.undo_button.cget("state")), "disabled")
                self.assertIn("Already undone", hv.detail_var.get())

                # Quarantine record switches button label to Open Quarantine and uses 3-tier check.
                hv.tree.selection_set("op-q1")
                hv._sync_selection_buttons()
                self.assertEqual(str(hv.open_dest_button.cget("text")), "Open Quarantine")
                self.assertEqual(str(hv.open_dest_button.cget("state")), "normal")
                with patch.object(app, "_open_verified_quarantine_dir") as mock_qopen:
                    app.open_history_destination_folder("op-q1")
                mock_qopen.assert_called_once()

                # Source open rejects relative paths and delegates valid absolute paths.
                bad_rec = _org_record(Path("relative/root"), "op-bad")
                app._history_cache["op-bad"] = bad_rec
                with (
                    patch("src.presentation.app.show_error") as mock_err,
                    patch.object(app, "_open_verified_directory") as mock_open,
                ):
                    app.open_history_source_folder("op-bad")
                mock_err.assert_called_once()
                mock_open.assert_not_called()

                with patch.object(app, "_open_verified_directory") as mock_open:
                    app.open_history_source_folder("op-single")
                mock_open.assert_called_once()
                self.assertEqual(mock_open.call_args.args[0], work)
            finally:
                self._teardown_app(root, ctx, app)

    def test_settings_theme_motion_clear_folder_and_shortcuts_link(self) -> None:
        with tempfile.TemporaryDirectory() as data_dir:
            root, ctx, app = self._create_tk_app(data_dir)
            try:
                sv = app.settings_view
                self.assertEqual(str(sv.clear_folder_button.cget("state")), "normal")
                self.assertIn("No folder saved yet", sv.last_folder_hint_var.get())
                self.assertIn("following Windows System", sv.theme_status_var.get())

                app.set_theme_preference(ThemePreference.DARK)
                self.assertEqual(sv.theme_status_var.get(), "Active now: Dark")
                app.set_reduced_motion(True)
                self.assertTrue(app.animation.reduced_motion)
                self.assertTrue(app.settings.reduced_motion)
                self.assertIn("Reduced motion enabled", sv.banner._text_var.get())

                # Shortcuts button opens Help & Learn directly to gs-shortcuts.
                sv.shortcuts_button.invoke()
                self.assertEqual(app.current_view_name, "help")
                self.assertEqual(app.help_view._current_article.article_id, "gs-shortcuts")
            finally:
                self._teardown_app(root, ctx, app)

    def test_history_view_cancels_pending_after_idle_on_destroy(self) -> None:
        with tempfile.TemporaryDirectory() as data_dir:
            root, ctx, app = self._create_tk_app(data_dir)
            try:
                hv = app.history_view
                # Verify _run_detail_sync clears _detail_sync_job after idle firing,
                # and verify explicit & <Destroy>-triggered cancellation clear pending jobs.
                hv._detail_sync_job = hv._detail_card.after_idle(hv._run_detail_sync)
                self.assertIsNotNone(hv._detail_sync_job)
                hv._cancel_detail_sync()
                self.assertIsNone(hv._detail_sync_job)
                hv._cancel_detail_sync()
                self.assertIsNone(hv._detail_sync_job)
                hv._detail_sync_job = hv._detail_card.after_idle(hv._run_detail_sync)
                self._teardown_app(root, ctx, app)
                self.assertIsNone(hv._detail_sync_job)
                root = None
            finally:
                if root is not None:
                    self._teardown_app(root, ctx, app)


if __name__ == "__main__":
    unittest.main()
