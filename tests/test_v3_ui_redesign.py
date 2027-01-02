"""Comprehensive automated tests for the v3.0.0 UI/UX redesign."""

from __future__ import annotations

import contextlib
import json
import logging
import tempfile
import tkinter as tk
import unittest
from pathlib import Path

from src.core.models import DuplicateStrategy
from src.presentation import DARK_PALETTE, LIGHT_PALETTE, FileOrganizerV2App, build_startup_context
from src.presentation.dialogs import AboutDialog, ContextHelpDialog, OnboardingDialog
from src.presentation.help_content import (
    CONTEXT_HELP,
    HELP_ARTICLES,
    HELP_CATEGORIES,
    get_article,
    search_articles,
)
from src.presentation.motion import AnimationManager, ease_out_cubic, lerp_hex
from src.services.history_service import HistoryService
from src.services.organizer_service import OrganizerService
from src.services.settings_service import AppSettings, SettingsService, ThemePreference


def _close_logger(logger: logging.Logger) -> None:
    for handler in list(logger.handlers):
        handler.close()
        logger.removeHandler(handler)


class TestV3SettingsCompatibility(unittest.TestCase):
    """Backward compatibility for v1 settings.json and validation of v3 preferences."""

    def test_loads_legacy_v2_settings_json_with_safe_defaults(self):
        with tempfile.TemporaryDirectory() as td:
            svc = SettingsService(base_dir=td)
            svc.path.parent.mkdir(parents=True, exist_ok=True)
            svc.path.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "data": {
                            "last_folder": r"C:\Demo",
                            "duplicate_strategy": "skip",
                            "theme": "dark",
                        },
                    }
                ),
                encoding="utf-8",
            )
            loaded = svc.load()
            self.assertEqual(loaded.last_folder, r"C:\Demo")
            self.assertEqual(loaded.duplicate_strategy, DuplicateStrategy.SKIP)
            self.assertEqual(loaded.theme, ThemePreference.DARK)
            self.assertFalse(loaded.reduced_motion)
            self.assertFalse(loaded.onboarding_completed)
            self.assertEqual(loaded.onboarding_steps, ())

    def test_round_trip_and_validation_of_v3_preferences(self):
        with tempfile.TemporaryDirectory() as td:
            svc = SettingsService(base_dir=td)
            updated = svc.update(
                reduced_motion=True,
                onboarding_completed=True,
                onboarding_steps=("select_folder", "visit_help", "select_folder"),
            )
            self.assertTrue(updated.reduced_motion)
            self.assertTrue(updated.onboarding_completed)
            self.assertEqual(updated.onboarding_steps, ("select_folder", "visit_help"))

            reloaded = SettingsService(base_dir=td).load()
            self.assertEqual(reloaded, updated)

            with self.assertRaises(ValueError):
                AppSettings(reduced_motion="yes")  # type: ignore[arg-type]
            with self.assertRaises(ValueError):
                AppSettings(onboarding_completed=1)  # type: ignore[arg-type]
            with self.assertRaises(ValueError):
                AppSettings(onboarding_steps=("ok", ""))


class TestV3MotionAndHelpers(unittest.TestCase):
    def test_easing_and_color_interpolation(self):
        self.assertEqual(ease_out_cubic(0.0), 0.0)
        self.assertEqual(ease_out_cubic(1.0), 1.0)
        self.assertGreater(ease_out_cubic(0.5), 0.5)
        self.assertEqual(lerp_hex("#000000", "#ffffff", 0.0), "#000000")
        self.assertEqual(lerp_hex("#000000", "#ffffff", 1.0), "#ffffff")
        self.assertEqual(lerp_hex("#000000", "#ffffff", 0.5), "#808080")
        self.assertEqual(lerp_hex("invalid", "#ffffff", 0.9), "#ffffff")

    def test_animation_manager_reduced_motion_snaps_immediately(self):
        try:
            root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(f"Tk display unavailable: {error}")
        root.withdraw()
        try:
            mgr = AnimationManager(root, reduced_motion=True)
            frames: list[float] = []
            done_called = []
            mgr.animate_value(
                "test",
                0.0,
                1.0,
                duration_ms=200,
                on_frame=frames.append,
                on_done=lambda: done_called.append(True),
            )
            self.assertEqual(frames, [1.0])
            self.assertEqual(done_called, [True])
            self.assertEqual(mgr._jobs, {})

            mgr.set_reduced_motion(False)
            mgr.schedule("pending", 5000, lambda: None)
            self.assertIn("pending", mgr._jobs)
            mgr.dispose()
            self.assertEqual(mgr._jobs, {})
        finally:
            root.destroy()


class TestV3HelpKnowledgeBase(unittest.TestCase):
    def test_all_required_categories_and_context_help_valid(self):
        expected = {
            "Getting Started",
            "Organize Files",
            "Duplicate Finder",
            "Undo and History",
            "Analytics",
            "Profiles and Rules",
            "Settings",
            "Privacy and Safety",
            "Troubleshooting",
            "Glossary",
        }
        self.assertTrue(expected.issubset(set(HELP_CATEGORIES)))
        covered = {a.category for a in HELP_ARTICLES}
        self.assertEqual(covered, set(HELP_CATEGORIES))

        for article in HELP_ARTICLES:
            for rel in article.related:
                self.assertIsNotNone(
                    get_article(rel), f"Broken related id {rel!r} in {article.article_id}"
                )

        for view_key in (
            "dashboard",
            "organize",
            "analytics",
            "duplicates",
            "history",
            "profiles",
            "rules",
            "help",
            "settings",
        ):
            self.assertIn(view_key, CONTEXT_HELP)
            entry = CONTEXT_HELP[view_key]
            self.assertTrue(entry.what_it_does)
            self.assertTrue(entry.why_it_exists)
            self.assertGreaterEqual(len(entry.how_to_use), 1)
            self.assertTrue(entry.what_happens)
            self.assertTrue(entry.precautions)
            self.assertIsNotNone(get_article(entry.article_id))

    def test_search_articles_matches_keywords_and_categories(self):
        sha_hits = search_articles("SHA-256")
        self.assertTrue(any(a.article_id == "dup-sha256" for a in sha_hits))

        glossary_only = search_articles("no-clobber", category="Glossary")
        self.assertEqual([a.article_id for a in glossary_only], ["gl-glossary"])

        self.assertEqual(search_articles("xyznonexistenttoken999"), [])


class TestV3AppIntegration(unittest.TestCase):
    def _create_app(self, data_dir: str):
        try:
            root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(f"Tk display unavailable: {error}")
        root.withdraw()
        ctx = build_startup_context(base_dir=data_dir)
        app = FileOrganizerV2App(root, ctx)
        return root, ctx, app

    def _teardown(self, root: tk.Tk, ctx, app: FileOrganizerV2App) -> None:
        if app._active_worker is not None:
            app._active_worker.join(timeout=3.0)
        app.animation.dispose()
        if app._poll_job is not None:
            with contextlib.suppress(tk.TclError):
                root.after_cancel(app._poll_job)
            app._poll_job = None
        root.destroy()
        _close_logger(ctx.logger)

    def test_all_nine_routes_theme_toggle_reduced_motion_and_help(self):
        with tempfile.TemporaryDirectory() as td:
            root, ctx, app = self._create_app(td)
            try:
                self.assertEqual(app.current_view_name, "dashboard")
                for route in (
                    "dashboard",
                    "organize",
                    "analytics",
                    "duplicates",
                    "history",
                    "profiles",
                    "rules",
                    "help",
                    "settings",
                ):
                    app.show_view(route)
                    self.assertEqual(app.current_view_name, route)

                # Visiting Help recorded onboarding milestone honestly.
                self.assertIn("visit_help", app.settings.onboarding_steps)

                # Help search & Back/Forward history navigation.
                app.help_view.show_article("gs-welcome")
                app.help_view.show_article("dup-sha256")
                self.assertEqual(app.help_view.current_article_id, "dup-sha256")
                app.help_view.go_back()
                self.assertEqual(app.help_view.current_article_id, "gs-welcome")
                app.help_view.go_forward()
                self.assertEqual(app.help_view.current_article_id, "dup-sha256")

                # Quick Light <-> Dark theme toggle persists cleanly.
                initial_name = app.palette.name
                app.toggle_theme_quick()
                self.assertNotEqual(app.palette.name, initial_name)
                expected_palette = DARK_PALETTE if initial_name == "light" else LIGHT_PALETTE
                self.assertEqual(app.palette, expected_palette)

                # Reduced motion toggle persists and disables animation manager.
                app.set_reduced_motion(True)
                self.assertTrue(app.animation.reduced_motion)
                self.assertTrue(SettingsService(base_dir=td).load().reduced_motion)

                # Progressive disclosure collapsible filter toggle on Organize view.
                self.assertFalse(app.organize_view._filter_section.expanded)
                app.organize_view._filter_section.toggle()
                self.assertTrue(app.organize_view._filter_section.expanded)

                # Toast show & hide cleanly.
                app.toast.show("Saved!", kind="success", duration_ms=0)
                self.assertTrue(app.toast.visible)
                self.assertEqual(app.toast.current_message, "Saved!")
                app.toast.hide()
                self.assertFalse(app.toast.visible)

                # Modal dialogs construct cleanly across themes.
                ctx_dlg = ContextHelpDialog(root, app.palette, CONTEXT_HELP["organize"])
                self.assertIn("Organize", ctx_dlg.title())
                ctx_dlg.destroy()

                tour_dlg = OnboardingDialog(root, app.palette)
                self.assertEqual(tour_dlg._index, 0)
                tour_dlg._next()
                self.assertEqual(tour_dlg._index, 1)
                tour_dlg._back()
                self.assertEqual(tour_dlg._index, 0)
                tour_dlg.destroy()

                about_dlg = AboutDialog(
                    root,
                    app.palette,
                    version="3.0.0.dev0",
                    data_dir=td,
                    log_file=str(Path(td) / "logs" / "file-organizer.log"),
                    platform_undo_supported=True,
                )
                about_dlg.update_idletasks()
                self.assertEqual(about_dlg.title(), "About Python File Organizer")

                def _collect_label_texts(widget):
                    found = []
                    for child in widget.winfo_children():
                        with contextlib.suppress(tk.TclError):
                            found.append(str(child.cget("text")))
                        found.extend(_collect_label_texts(child))
                    return found

                labels = " ".join(_collect_label_texts(about_dlg))
                self.assertIn("Rudra Bandekar", labels)
                self.assertIn("Unsigned", labels)
                self.assertIn("Python Software Foundation", labels)
                self.assertIn("not affiliated", labels.lower())
                self.assertLessEqual(about_dlg.winfo_reqwidth(), 520)
                self.assertLessEqual(about_dlg.winfo_reqheight(), 510)
                about_dlg.destroy()
            finally:
                self._teardown(root, ctx, app)

    def test_dashboard_stats_reflect_real_history_only(self):
        with tempfile.TemporaryDirectory() as data_dir, tempfile.TemporaryDirectory() as work_dir:
            work = Path(work_dir)
            (work / "report.pdf").write_text("pdf", encoding="utf-8")
            (work / "photo.jpg").write_text("jpg", encoding="utf-8")

            root, ctx, app = self._create_app(data_dir)
            try:
                # Fresh install shows zero organized & unmeasured duplicates ("—").
                empty_stats = app._compute_dashboard_stats()
                self.assertEqual(empty_stats.files_organized, 0)
                self.assertIsNone(empty_stats.duplicates_identified)
                self.assertIsNone(empty_stats.reclaimable_bytes)
                self.assertEqual(empty_stats.operations_count, 0)

                # Run one real organization and confirm dashboard stats match disk history.
                hist = HistoryService(base_dir=data_dir)
                svc = OrganizerService(history_service=hist)
                plan = svc.create_plan(work)
                svc.execute_plan(plan)

                app.refresh_history()
                real_stats = app._compute_dashboard_stats()
                self.assertEqual(real_stats.files_organized, 2)
                self.assertEqual(real_stats.operations_count, 1)
                self.assertEqual(len(real_stats.recent_activities), 1)
                self.assertEqual(real_stats.recent_activities[0].file_count, 2)

                # Real DuplicateScanResult populates duplicates & reclaimable bytes.
                dup_dir = work / "DupScan"
                dup_dir.mkdir()
                blob = b"EXACT-DUPLICATE-" * 128
                (dup_dir / "copy1.bin").write_bytes(blob)
                (dup_dir / "copy2.bin").write_bytes(blob)
                from src.services.duplicate_service import DuplicateService

                dup_res = DuplicateService().scan_folder(dup_dir, recursive=False)
                app._last_duplicate_scan = dup_res
                dup_stats = app._compute_dashboard_stats()
                self.assertEqual(dup_stats.duplicates_identified, 2)
                self.assertEqual(dup_stats.reclaimable_bytes, len(blob))

                # Recovery-blocked state excludes cached ops from Undo count & organized stats.
                from src.presentation.viewmodels import StartupRecoveryState

                app.recovery_state = StartupRecoveryState("unresolved", "Blocked for test")
                blocked_stats = app._compute_dashboard_stats()
                self.assertTrue(blocked_stats.recovery_blocked)
                self.assertEqual(blocked_stats.undo_available_count, 0)
                self.assertEqual(blocked_stats.operations_count, 0)
                self.assertEqual(blocked_stats.files_organized, 0)
                app.dashboard_view.update_stats(blocked_stats)
                from src.presentation.widgets import EmptyState

                empty_children = app.dashboard_view._recent_body.winfo_children()
                self.assertEqual(len(empty_children), 1)
                self.assertIsInstance(empty_children[0], EmptyState)
                assert isinstance(empty_children[0], EmptyState)
                self.assertIn(
                    "Recovery attention required",
                    empty_children[0]._title_lbl.cget("text"),
                )

                # POSIX (unsupported Undo) excludes operations from Undo-ready count.
                app.recovery_state = StartupRecoveryState("ok", "Ready")
                app.platform_undo_supported = False
                posix_stats = app._compute_dashboard_stats()
                self.assertEqual(posix_stats.undo_available_count, 0)
                self.assertEqual(posix_stats.recent_activities[0].status_label, "POSIX (No Undo)")
            finally:
                self._teardown(root, ctx, app)

    def test_code_review_regressions_history_badges_toast_and_logs(self):
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as data_dir:
            root, ctx, app = self._create_app(data_dir)
            try:
                # HelpView preserves Forward history when clicking the current article again.
                app.help_view.show_article("gs-welcome")
                app.help_view.show_article("org-dry-run")
                app.help_view.show_article("dup-sha256")
                app.help_view.go_back()
                self.assertEqual(app.help_view.current_article_id, "org-dry-run")
                app.help_view.show_article("org-dry-run")  # re-selecting current row
                self.assertEqual(str(app.help_view.forward_button.cget("state")), "normal")
                app.help_view.go_forward()
                self.assertEqual(app.help_view.current_article_id, "dup-sha256")

                # Repeated theme switches keep exactly 1 embedded child canvas per badge.
                for _ in range(4):
                    app.apply_palette(DARK_PALETTE)
                    app.apply_palette(LIGHT_PALETTE)
                self.assertEqual(len(app._brand_logo.winfo_children()), 1)
                self.assertEqual(len(app.dashboard_view._hero_emblem.winfo_children()), 1)
                assert app.dashboard_view.kpi_organized._icon_badge is not None
                self.assertEqual(
                    len(app.dashboard_view.kpi_organized._icon_badge.winfo_children()), 1
                )

                # ViewHeader packs actions_frame before expanding left frame.
                packed_order = [str(w) for w in app.rules_view.header.pack_slaves()]
                self.assertEqual(packed_order[0], str(app.rules_view.header.actions_frame))

                # Organize completion toast does NOT promise Undo on POSIX.
                app.platform_undo_supported = False
                with (
                    patch("src.presentation.app.show_info"),
                    patch.object(app, "refresh_history"),
                    patch.object(app, "refresh_preview"),
                ):
                    app._handle_success("Organize", [{"source": "a", "destination": "b"}])
                self.assertNotIn("Undo available", app.toast.current_message)
                self.assertIn("Recorded in History", app.toast.current_message)

                # _open_logs fallback surfaces info dialog when logs folder is missing.
                logs_dir = app.settings_service.path.parent.parent / "logs"
                captured_callbacks: list = []

                def capture_about(*_args, on_open_logs=None, **_kwargs):
                    captured_callbacks.append(on_open_logs)

                real_is_dir = Path.is_dir
                with (
                    patch("src.presentation.app.show_about", side_effect=capture_about),
                    patch("src.presentation.app.show_info") as mock_info,
                    patch.object(
                        Path,
                        "is_dir",
                        autospec=True,
                        side_effect=lambda p: False if p == logs_dir else real_is_dir(p),
                    ),
                ):
                    app.open_about()
                    captured_callbacks[0]()
                mock_info.assert_called_once()
                self.assertIn("Logs folder", mock_info.call_args.args[2])

                # _open_logs also surfaces error dialog when os.startfile fails.
                captured_callbacks.clear()
                with (
                    patch("src.presentation.app.show_about", side_effect=capture_about),
                    patch("src.presentation.app.show_error") as mock_error,
                    patch("src.presentation.app.os.startfile", side_effect=OSError("boom")),
                ):
                    app.open_about()
                    captured_callbacks[0]()
                mock_error.assert_called_once()
                self.assertIn("boom", mock_error.call_args.args[2])
            finally:
                self._teardown(root, ctx, app)

    def test_custom_category_named_quarantine_not_misclassified(self):
        from src.core.models import FolderIdentity, SourceIdentity
        from src.services.history_service import (
            HistoryOperationStatus,
            MovedFileRecord,
            OperationRecord,
            UndoStatus,
        )

        with tempfile.TemporaryDirectory() as data_dir:
            root, ctx, app = self._create_app(data_dir)
            try:
                fake_op = OperationRecord(
                    operation_id="op-custom-cat",
                    timestamp="2026-12-26T00:00:00+00:00",
                    root_folder=data_dir,
                    root_identity=FolderIdentity(dev=1, ino=2),
                    status=HistoryOperationStatus.COMPLETED,
                    operation_type="organize",
                    undo_status=UndoStatus.NOT_UNDONE,
                    moves=(
                        MovedFileRecord(
                            source=str(Path(data_dir) / "doc.pdf"),
                            destination=str(Path(data_dir) / "Quarantine" / "doc.pdf"),
                            category="Quarantine",
                            size_bytes=512,
                            destination_identity=SourceIdentity(
                                dev=1, ino=3, size_bytes=512, mtime_ns=1
                            ),
                        ),
                    ),
                )
                app._history_cache = {fake_op.operation_id: fake_op}
                stats = app._compute_dashboard_stats()
                self.assertEqual(stats.files_organized, 1)
                self.assertEqual(stats.quarantined_bytes, 0)
                self.assertEqual(stats.recent_activities[0].kind_label, "Organized")
                self.assertEqual(stats.recent_activities[0].status_label, "Undo Ready")

                # Duplicate quarantine records use QUARANTINE_OPERATION_TYPE ("duplicate_quarantine").
                from src.core.quarantine import QUARANTINE_OPERATION_TYPE

                q_op = OperationRecord(
                    operation_id="quarantine-001",
                    timestamp="2026-12-26T00:01:00+00:00",
                    root_folder=data_dir,
                    root_identity=FolderIdentity(dev=1, ino=2),
                    status=HistoryOperationStatus.COMPLETED,
                    operation_type=QUARANTINE_OPERATION_TYPE,
                    undo_status=UndoStatus.NOT_UNDONE,
                    moves=(
                        MovedFileRecord(
                            source=str(Path(data_dir) / "dup_copy.bin"),
                            destination=str(
                                Path(data_dir) / ".file_organizer_quarantine" / "dup_copy.bin"
                            ),
                            category="Duplicates",
                            size_bytes=2048,
                            destination_identity=SourceIdentity(
                                dev=1, ino=4, size_bytes=2048, mtime_ns=2
                            ),
                        ),
                    ),
                )
                app._history_cache = {q_op.operation_id: q_op}
                app._last_duplicate_scan = None
                q_stats = app._compute_dashboard_stats()
                self.assertEqual(q_stats.files_organized, 0)
                self.assertEqual(q_stats.quarantined_bytes, 2048)
                self.assertEqual(q_stats.recent_activities[0].kind_label, "Quarantine")
                app.dashboard_view.update_stats(q_stats)
                self.assertEqual(
                    app.dashboard_view.kpi_space._hint_var.get(), "Moved to quarantine"
                )

                # Undone quarantine moves must not inflate quarantined_bytes.
                q_undone = OperationRecord(
                    operation_id="quarantine-002",
                    timestamp="2026-12-26T00:02:00+00:00",
                    root_folder=data_dir,
                    root_identity=FolderIdentity(dev=1, ino=2),
                    status=HistoryOperationStatus.COMPLETED,
                    operation_type=QUARANTINE_OPERATION_TYPE,
                    undo_status=UndoStatus.UNDONE,
                    moves=(
                        MovedFileRecord(
                            source=str(Path(data_dir) / "restored_dup.bin"),
                            destination=str(
                                Path(data_dir) / ".file_organizer_quarantine" / "restored_dup.bin"
                            ),
                            category="Duplicates",
                            size_bytes=4096,
                            undone=True,
                            destination_identity=SourceIdentity(
                                dev=1, ino=5, size_bytes=4096, mtime_ns=3
                            ),
                        ),
                    ),
                )
                app._history_cache = {q_undone.operation_id: q_undone}
                u_stats = app._compute_dashboard_stats()
                self.assertEqual(u_stats.files_organized, 0)
                self.assertEqual(u_stats.quarantined_bytes, 0)
                self.assertEqual(u_stats.recent_activities[0].kind_label, "Quarantine")
                self.assertEqual(u_stats.recent_activities[0].status_label, "Undone")
            finally:
                self._teardown(root, ctx, app)


if __name__ == "__main__":
    unittest.main()
