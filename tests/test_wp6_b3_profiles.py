"""Deterministic tests for WP6-B3 Organization Profiles."""

from __future__ import annotations

import json
import tempfile
import threading
import tkinter as tk
import unittest
from pathlib import Path
from unittest import mock

from src.core.planner import create_organization_plan
from src.core.profiles import (
    PROFILE_SCHEMA_VERSION,
    DuplicateProfileIdError,
    DuplicateProfileNameError,
    OrganizationProfile,
    ProfileNotFoundError,
    ProfilesStoreData,
    ProfileValidationError,
    build_starter_profiles,
)
from src.core.rules import RuleAction, RuleConfig, RulesConfig, RuleType
from src.infrastructure.storage import StorageError, UnsupportedSchemaVersionError
from src.presentation.app import FileOrganizerV2App, build_startup_context
from src.presentation.dialogs import ProfileEditorDialog
from src.presentation.theme import DARK_PALETTE, LIGHT_PALETTE
from src.presentation.viewmodels import format_profile_details, format_profile_rows
from src.services.organizer_service import OrganizerService, StalePlanError
from src.services.profile_service import ProfileService
from src.services.rules_service import RulesService


def _rich_rules() -> RulesConfig:
    return RulesConfig(
        custom_categories=("Invoices", "BigMedia"),
        rules=(
            RuleConfig(
                rule_id="ex_tmp",
                name="Exclude Temp",
                action=RuleAction.EXCLUDE,
                rule_type=RuleType.FILENAME_GLOB,
                priority=5,
                pattern="*.tmp",
                description="Skip temporary files.",
            ),
            RuleConfig(
                rule_id="ex_hidden",
                name="Exclude Hidden",
                action=RuleAction.EXCLUDE,
                rule_type=RuleType.HIDDEN_FILE,
                enabled=False,
                priority=15,
            ),
            RuleConfig(
                rule_id="in_inv",
                name="Invoices Rule",
                action=RuleAction.INCLUDE,
                rule_type=RuleType.FILENAME_CONTAINS,
                priority=10,
                pattern="invoice",
                target_category="Invoices",
                description="Route invoices flat.",
            ),
            RuleConfig(
                rule_id="in_exact",
                name="Exact Case README",
                action=RuleAction.INCLUDE,
                rule_type=RuleType.FILENAME_EXACT,
                priority=20,
                pattern="README.md",
                case_sensitive=True,
                target_category="Documents",
            ),
            RuleConfig(
                rule_id="in_ext",
                name="Custom Extension",
                action=RuleAction.INCLUDE,
                rule_type=RuleType.EXTENSION,
                priority=30,
                pattern=".applog",
                case_sensitive=True,
                target_category="Documents",
            ),
            RuleConfig(
                rule_id="in_size",
                name="Large Media",
                action=RuleAction.INCLUDE,
                rule_type=RuleType.SIZE_RANGE,
                priority=40,
                min_size_bytes=1024,
                max_size_bytes=1024 * 1024,
                target_category="BigMedia",
            ),
        ),
    )


def _assert_lock_unlocked(test: unittest.TestCase, lock: threading.RLock, label: str) -> None:
    acquired: list[bool] = []
    done = threading.Event()

    def probe() -> None:
        ok = lock.acquire(blocking=False)
        acquired.append(ok)
        if ok:
            lock.release()
        done.set()

    t = threading.Thread(target=probe)
    t.start()
    test.assertTrue(done.wait(timeout=5.0), f"{label}: probe hung")
    t.join(timeout=5.0)
    test.assertEqual(acquired, [True], f"{label}: lock remained held")


class TestWP6B3ProfileModelsAndService(unittest.TestCase):
    def test_crud_full_config_preservation_and_reload(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_b3_crud_") as tmp:
            base = Path(tmp)
            rules_svc = RulesService(base_dir=base)
            rich = _rich_rules()
            rules_svc.save(rich)
            prof_svc = ProfileService(rules_service=rules_svc, base_dir=base)
            prof_svc.load()

            created = prof_svc.create_profile("Office Workflow", description="Main work setup")
            self.assertEqual(created.rules_config, rich)
            self.assertIsNone(prof_svc.active_profile_id)
            self.assertEqual(len(prof_svc.list_profiles()), 1)

            # Duplicate name (case-insensitive) rejected.
            with self.assertRaises(DuplicateProfileNameError):
                prof_svc.create_profile("office workflow")

            # Rename & update description.
            renamed = prof_svc.rename_profile(created.profile_id, "Office Primary")
            self.assertEqual(renamed.name, "Office Primary")
            edited = prof_svc.update_description(created.profile_id, "Updated description")
            self.assertEqual(edited.description, "Updated description")

            # Explicit config creation.
            alt_cfg = RulesConfig(
                custom_categories=("Reading",),
                rules=(
                    RuleConfig(
                        rule_id="r_epub",
                        name="Ebooks",
                        action=RuleAction.INCLUDE,
                        rule_type=RuleType.EXTENSION,
                        pattern=".epub",
                        target_category="Reading",
                    ),
                ),
            )
            p2 = prof_svc.create_profile("Reading Setup", rules_config=alt_cfg)
            self.assertEqual(
                [p.name for p in prof_svc.list_profiles()], ["Office Primary", "Reading Setup"]
            )

            # Apply Reading Setup -> replaces active rules through RulesService.
            prof_svc.apply_profile(p2.profile_id)
            self.assertEqual(rules_svc.current, alt_cfg)
            self.assertEqual(prof_svc.active_profile_id, p2.profile_id)

            # Update Office Primary from current rules (alt_cfg).
            updated = prof_svc.update_profile_from_rules(created.profile_id)
            self.assertEqual(updated.rules_config, alt_cfg)

            # Reload from disk preserves everything.
            reloaded_rules = RulesService(base_dir=base)
            reloaded_rules.load()
            reloaded_prof = ProfileService(rules_service=reloaded_rules, base_dir=base)
            reloaded_prof.load()
            self.assertEqual(reloaded_rules.current, alt_cfg)
            self.assertEqual(reloaded_prof.active_profile_id, p2.profile_id)
            self.assertEqual(len(reloaded_prof.list_profiles()), 2)

            # Deleting active profile clears active pointer but keeps current active rules intact.
            reloaded_prof.delete_profile(p2.profile_id)
            self.assertIsNone(reloaded_prof.active_profile_id)
            self.assertEqual(reloaded_rules.current, alt_cfg)
            with self.assertRaises(ProfileNotFoundError):
                reloaded_prof.get_profile(p2.profile_id)

    def test_starter_profiles_valid_idempotent_and_never_auto_active(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_b3_starters_") as tmp:
            base = Path(tmp)
            rules_svc = RulesService(base_dir=base)
            prof_svc = ProfileService(rules_service=rules_svc, base_dir=base)
            starters = build_starter_profiles()
            self.assertEqual(len(starters), 3)
            self.assertTrue(all(p.is_starter for p in starters))

            # User creates a profile first; installing starters must never overwrite it.
            user_prof = prof_svc.create_profile("Work Custom", description="Mine")
            all_profs, added = prof_svc.install_starter_profiles()
            self.assertEqual(added, 3)
            self.assertEqual(len(all_profs), 4)
            self.assertIsNone(prof_svc.active_profile_id)
            self.assertEqual(prof_svc.get_profile(user_prof.profile_id).description, "Mine")

            # Idempotent second install adds 0.
            _all2, added2 = prof_svc.install_starter_profiles()
            self.assertEqual(added2, 0)

    def test_import_export_round_trip_and_collision_handling(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_b3_io_") as tmp:
            base = Path(tmp)
            rules_svc = RulesService(base_dir=base / "app")
            rules_svc.save(_rich_rules())
            prof_svc = ProfileService(rules_service=rules_svc, base_dir=base / "app")
            original = prof_svc.create_profile("Portable Profile", description="Shareable")

            export_file = base / "exports" / "portable.json"
            prof_svc.export_profile(original.profile_id, export_file)
            raw_text = export_file.read_text("utf-8")
            parsed = json.loads(raw_text)
            self.assertEqual(parsed["schema_version"], PROFILE_SCHEMA_VERSION)
            self.assertNotIn(str(base), raw_text)  # no machine-specific absolute paths

            # Importing into the same service with duplicate_strategy="error" rejects.
            with self.assertRaises(DuplicateProfileNameError):
                prof_svc.import_profile(export_file, duplicate_strategy="error")

            # Importing with duplicate_strategy="rename" generates fresh ID & does not auto-activate.
            imported = prof_svc.import_profile(export_file, duplicate_strategy="rename")
            self.assertNotEqual(imported.profile_id, original.profile_id)
            self.assertNotEqual(imported.name, original.name)
            self.assertEqual(imported.rules_config, original.rules_config)
            self.assertIsNone(prof_svc.active_profile_id)

            # Explicit rename_to works cleanly.
            imported_named = prof_svc.import_profile(
                export_file, duplicate_strategy="rename", rename_to="Imported Custom Name"
            )
            self.assertEqual(imported_named.name, "Imported Custom Name")

            # Importing into a fresh service preserves complete config without activating.
            other_rules = RulesService(base_dir=base / "other")
            other_profs = ProfileService(rules_service=other_rules, base_dir=base / "other")
            other_imp = other_profs.import_profile(export_file)
            self.assertEqual(other_imp.rules_config, _rich_rules())
            self.assertIsNone(other_profs.active_profile_id)
            self.assertEqual(other_rules.current, RulesConfig())

    def test_malformed_future_schema_invalid_ids_and_persistence_failures(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_b3_bad_") as tmp:
            base = Path(tmp)
            rules_svc = RulesService(base_dir=base)
            initial_rules = _rich_rules()
            rules_svc.save(initial_rules)
            prof_svc = ProfileService(rules_service=rules_svc, base_dir=base)
            p1 = prof_svc.create_profile("Baseline")

            # Malformed JSON import.
            bad_json = base / "bad.json"
            bad_json.write_text("{broken", encoding="utf-8")
            with self.assertRaises(ProfileValidationError):
                prof_svc.import_profile(bad_json)

            # Invalid UTF-8 import.
            bad_utf8 = base / "utf8.json"
            bad_utf8.write_bytes(b"\xff\xfe\x00\x00")
            with self.assertRaises(ProfileValidationError):
                prof_svc.import_profile(bad_utf8)

            # Unsupported future schema import leaves stored profiles unchanged.
            future_file = base / "future.json"
            future_file.write_text(
                json.dumps({"schema_version": PROFILE_SCHEMA_VERSION + 9, "profile": {}}),
                encoding="utf-8",
            )
            with self.assertRaises(UnsupportedSchemaVersionError):
                prof_svc.import_profile(future_file)
            self.assertEqual(len(prof_svc.list_profiles()), 1)

            # Invalid rule/category inside imported profile rejected completely.
            bad_rule_file = base / "bad_rule.json"
            bad_rule_file.write_text(
                json.dumps(
                    {
                        "schema_version": PROFILE_SCHEMA_VERSION,
                        "profile": {
                            "profile_id": "abc_123",
                            "name": "Bad",
                            "rules_config": {"custom_categories": ["../escape"], "rules": []},
                        },
                    }
                ),
                encoding="utf-8",
            )
            with self.assertRaises(ProfileValidationError):
                prof_svc.import_profile(bad_rule_file)
            self.assertEqual(len(prof_svc.list_profiles()), 1)

            # Path-traversal profile_id rejected.
            with self.assertRaises(ProfileValidationError):
                OrganizationProfile(
                    profile_id="../evil",
                    name="Evil",
                    rules_config=RulesConfig(),
                )

            # Duplicate ID rejected in ProfilesStoreData.
            dup_a = OrganizationProfile(profile_id="same_id", name="A", rules_config=RulesConfig())
            dup_b = OrganizationProfile(profile_id="same_id", name="B", rules_config=RulesConfig())
            with self.assertRaises(DuplicateProfileIdError):
                ProfilesStoreData(profiles=(dup_a, dup_b))

            # Unsupported future schema in profiles.json is NEVER overwritten.
            future_store_dir = base / "future_store"
            future_svc = ProfileService(base_dir=future_store_dir)
            future_svc.path.parent.mkdir(parents=True, exist_ok=True)
            future_text = json.dumps(
                {"schema_version": PROFILE_SCHEMA_VERSION + 5, "data": {"profiles": []}}
            )
            future_svc.path.write_text(future_text, encoding="utf-8")
            with self.assertRaises(UnsupportedSchemaVersionError):
                future_svc.load()
            self.assertEqual(future_svc.path.read_text("utf-8"), future_text)
            _assert_lock_unlocked(self, future_svc.lock, "after future schema load")

            # Corrupt profiles.json quarantined safely.
            corrupt_dir = base / "corrupt_store"
            corrupt_svc = ProfileService(base_dir=corrupt_dir)
            corrupt_svc.path.parent.mkdir(parents=True, exist_ok=True)
            corrupt_svc.path.write_bytes(b"{not json")
            recovered = corrupt_svc.load()
            self.assertEqual(recovered.profiles, ())
            self.assertTrue(corrupt_svc.last_load_result.recovered_from_corruption)
            self.assertIsNotNone(corrupt_svc.last_load_result.backup_path)

            # Failed save during apply leaves BOTH active rules and active_profile_id intact.
            with (
                mock.patch.object(rules_svc._store, "save", side_effect=StorageError("disk full")),
                self.assertRaises(StorageError),
            ):
                prof_svc.apply_profile(p1.profile_id)
            self.assertEqual(rules_svc.current, initial_rules)
            self.assertIsNone(prof_svc.active_profile_id)
            _assert_lock_unlocked(self, prof_svc.lock, "after failed apply")

            # Failed rename preserves previous name and releases lock.
            with (
                mock.patch.object(prof_svc._store, "save", side_effect=StorageError("disk full")),
                self.assertRaises(StorageError),
            ):
                prof_svc.rename_profile(p1.profile_id, "Should Not Stick")
            self.assertEqual(prof_svc.get_profile(p1.profile_id).name, "Baseline")
            _assert_lock_unlocked(self, prof_svc.lock, "after failed rename")

    def test_concurrent_profile_mutations_and_load_vs_create(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_b3_conc_") as tmp:
            base = Path(tmp)
            rules_svc = RulesService(base_dir=base)
            prof_svc = ProfileService(rules_service=rules_svc, base_dir=base)
            barrier = threading.Barrier(6)
            errors: list[BaseException] = []

            def creator(idx: int) -> None:
                try:
                    barrier.wait(timeout=5.0)
                    prof_svc.create_profile(f"Profile {idx}", rules_config=RulesConfig())
                except BaseException as exc:
                    errors.append(exc)

            threads = [threading.Thread(target=creator, args=(i,)) for i in range(6)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=5.0)
            self.assertEqual(errors, [])
            self.assertEqual(len(prof_svc.list_profiles()), 6)

            reloaded = ProfileService(rules_service=rules_svc, base_dir=base)
            reloaded.load()
            self.assertEqual(len(reloaded.list_profiles()), 6)

            # Older load blocks concurrent create so create wins.
            load_entered = threading.Event()
            release_load = threading.Event()
            orig_load = prof_svc._store.load

            def gated_load():
                raw = orig_load()
                load_entered.set()
                self.assertTrue(release_load.wait(timeout=5.0))
                return raw

            with mock.patch.object(prof_svc._store, "load", side_effect=gated_load):
                t_load = threading.Thread(target=prof_svc.load)
                t_create = threading.Thread(
                    target=lambda: prof_svc.create_profile(
                        "Newest Profile", rules_config=RulesConfig()
                    )
                )
                t_load.start()
                self.assertTrue(load_entered.wait(timeout=5.0))
                t_create.start()
                release_load.set()
                t_load.join(timeout=5.0)
                t_create.join(timeout=5.0)

            names = {p.name for p in prof_svc.list_profiles()}
            self.assertIn("Newest Profile", names)
            _assert_lock_unlocked(self, prof_svc.lock, "after load vs create")


class TestWP6B3GuiIntegration(unittest.TestCase):
    def _create_app(self, data_dir: str) -> tuple[tk.Tk, FileOrganizerV2App]:
        try:
            root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(f"Tk display unavailable: {error}")
        root.withdraw()
        ctx = build_startup_context(base_dir=data_dir)
        return (root, FileOrganizerV2App(root, ctx))

    @staticmethod
    def _cleanup(root: tk.Tk, app: FileOrganizerV2App) -> None:
        try:
            root.destroy()
        finally:
            for handler in list(app.logger.handlers):
                app.logger.removeHandler(handler)
                handler.close()

    def test_profiles_view_sizes_themes_apply_invalidates_stale_plan(self) -> None:
        with (
            tempfile.TemporaryDirectory(prefix="wp6_b3_gui_") as data_dir,
            tempfile.TemporaryDirectory(prefix="wp6_b3_work_") as work_dir,
        ):
            root, app = self._create_app(data_dir)
            try:
                assert app.profile_service is not None
                assert app.rules_service is not None
                app.show_view("profiles")
                app.install_starter_profiles()
                self.assertEqual(len(app.profiles_view.tree.get_children()), 3)

                # Long name & description inspectable unwrapped in details_text.
                long_desc = "Detailed portable workflow explanation. " * 6
                long_prof = app.profile_service.create_profile(
                    "Long Profile Name For Small Windows Check",
                    description=long_desc,
                    rules_config=_rich_rules(),
                )
                app.refresh_profiles()
                self.assertTrue(app.profiles_view.select_profile(long_prof.profile_id))
                details = app.profiles_view.details_text.get("1.0", "end")
                self.assertIn("Detailed portable workflow explanation.", details)

                # Check all 3 window sizes and Light/Dark themes.
                for w, h in ((900, 620), (1140, 760), (1440, 900)):
                    root.geometry(f"{w}x{h}")
                    root.update_idletasks()
                    self.assertTrue(app.profiles_view.new_button.winfo_exists())
                    self.assertTrue(app.profiles_view.apply_button.winfo_exists())
                    self.assertTrue(app.profiles_view.import_button.winfo_exists())
                    self.assertTrue(app.profiles_view.export_button.winfo_exists())
                    self.assertTrue(app.profiles_view.details_text.winfo_exists())

                app.apply_palette(DARK_PALETTE)
                self.assertEqual(app.profiles_view.details_text.cget("bg"), DARK_PALETTE.surface)
                app.apply_palette(LIGHT_PALETTE)
                self.assertEqual(app.profiles_view.details_text.cget("bg"), LIGHT_PALETTE.surface)

                # Create an old plan, apply profile, verify stale plan is rejected!
                work = Path(work_dir)
                (work / "invoice_1.txt").write_bytes(b"inv")
                old_plan = create_organization_plan(
                    work, rule_set=app.rules_service.compile_rules()
                )
                app.current_plan = old_plan

                with mock.patch("src.presentation.app.confirm_apply_profile", return_value=True):
                    app.apply_profile(long_prof.profile_id)
                self.assertIsNone(app.current_plan)
                self.assertEqual(app.profile_service.active_profile_id, long_prof.profile_id)
                org_svc = OrganizerService(rules_service=app.rules_service)
                with self.assertRaises(StalePlanError):
                    org_svc.execute_plan(old_plan)

                # Formatter sanity check.
                rows = format_profile_rows(
                    app.profile_service.list_profiles(),
                    active_profile_id=app.profile_service.active_profile_id,
                )
                active_rows = [r for r in rows if r.is_active]
                self.assertEqual(len(active_rows), 1)
                self.assertEqual(active_rows[0].active_display, "★ Active")
                self.assertIn(
                    "Active (matches current rules)",
                    format_profile_details(long_prof, is_active=True),
                )

                # ProfileEditorDialog validation check.
                dlg = ProfileEditorDialog(root, LIGHT_PALETTE, title="New Profile")
                try:
                    dlg.name_var.set("   ")
                    dlg._handle_submit()
                    self.assertIn("empty", dlg.error_var.get().lower())
                finally:
                    dlg.destroy()
            finally:
                self._cleanup(root, app)


if __name__ == "__main__":
    unittest.main()
