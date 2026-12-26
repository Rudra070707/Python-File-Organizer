"""WP6-B3-C1 tests: active-profile drift, two-phase apply recovery, and concurrency."""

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
    ActiveProfileStatus,
    ProfileApplyError,
    ProfileApplyJournal,
    ProfileValidationError,
    compute_profile_rules_fingerprint,
)
from src.core.rules import RuleAction, RuleConfig, RulesConfig, RuleType
from src.infrastructure.storage import StorageError, UnsupportedSchemaVersionError
from src.presentation.app import FileOrganizerV2App, build_startup_context
from src.presentation.viewmodels import format_profile_details, format_profile_rows
from src.services.organizer_service import OrganizerService, StalePlanError
from src.services.profile_service import ProfileService
from src.services.rules_service import RulesService


def _make_cfg(tag: str, ext: str, category: str) -> RulesConfig:
    return RulesConfig(
        custom_categories=(category,),
        rules=(
            RuleConfig(
                rule_id=f"{tag}_r1",
                name=f"Rule {tag} 1",
                action=RuleAction.INCLUDE,
                rule_type=RuleType.EXTENSION,
                priority=10,
                pattern=ext,
                target_category=category,
            ),
            RuleConfig(
                rule_id=f"{tag}_r2",
                name=f"Rule {tag} 2",
                action=RuleAction.INCLUDE,
                rule_type=RuleType.FILENAME_CONTAINS,
                priority=20,
                pattern=tag,
                target_category=category,
            ),
        ),
    )


def _assert_unlocked(
    test: unittest.TestCase, lock: threading.RLock | threading.Lock, label: str
) -> None:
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


class TestWP6B3C1ActiveProfileDrift(unittest.TestCase):
    def test_manual_rule_mutations_detect_drift_and_exact_restore(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_c1_drift_") as tmp:
            base = Path(tmp)
            rules_svc = RulesService(base_dir=base)
            prof_svc = ProfileService(rules_service=rules_svc, base_dir=base)
            cfg = _make_cfg("alpha", ".alp", "Alpha")
            prof = prof_svc.create_profile("Alpha Profile", rules_config=cfg)

            observed_changes: list[str] = []
            rules_svc.register_change_listener(
                lambda c: observed_changes.append(compute_profile_rules_fingerprint(c))
            )

            prof_svc.apply_profile(prof.profile_id)
            st = prof_svc.get_active_profile_state()
            self.assertEqual(st.status, ActiveProfileStatus.ACTIVE)
            self.assertEqual(st.profile_name, "Alpha Profile")

            # Rename preserves active association.
            prof_svc.rename_profile(prof.profile_id, "Alpha Renamed")
            st = prof_svc.get_active_profile_state()
            self.assertEqual(st.status, ActiveProfileStatus.ACTIVE)
            self.assertEqual(st.profile_name, "Alpha Renamed")

            # 1. Toggle rule -> MODIFIED; toggle back -> ACTIVE restored!
            rules_svc.set_rule_enabled("alpha_r1", False)
            self.assertEqual(
                prof_svc.get_active_profile_state().status, ActiveProfileStatus.MODIFIED
            )
            # Saved profile must NOT be silently modified.
            self.assertTrue(prof_svc.get_profile(prof.profile_id).rules_config.rules[0].enabled)
            rules_svc.set_rule_enabled("alpha_r1", True)
            self.assertEqual(prof_svc.get_active_profile_state().status, ActiveProfileStatus.ACTIVE)

            # 2. Add rule -> MODIFIED; delete rule -> ACTIVE restored!
            extra = RuleConfig(
                rule_id="extra_1",
                name="Extra",
                action=RuleAction.INCLUDE,
                rule_type=RuleType.EXTENSION,
                pattern=".ext",
                target_category="Documents",
            )
            rules_svc.add_rule(extra)
            self.assertEqual(
                prof_svc.get_active_profile_state().status, ActiveProfileStatus.MODIFIED
            )
            rules_svc.delete_rule("extra_1")
            self.assertEqual(prof_svc.get_active_profile_state().status, ActiveProfileStatus.ACTIVE)

            # 3. Update rule -> MODIFIED.
            updated_r2 = RuleConfig(
                rule_id="alpha_r2",
                name="Rule alpha 2 edited",
                action=RuleAction.INCLUDE,
                rule_type=RuleType.FILENAME_CONTAINS,
                priority=20,
                pattern="alpha",
                target_category="Alpha",
            )
            rules_svc.update_rule(updated_r2)
            self.assertEqual(
                prof_svc.get_active_profile_state().status, ActiveProfileStatus.MODIFIED
            )

            # 4. Update profile from current rules -> back to ACTIVE!
            prof_svc.update_profile_from_rules(prof.profile_id)
            self.assertEqual(prof_svc.get_active_profile_state().status, ActiveProfileStatus.ACTIVE)

            # 5. Category add/remove, temp exclusions, reorder -> MODIFIED.
            rules_svc.add_custom_category("TempCat")
            self.assertEqual(
                prof_svc.get_active_profile_state().status, ActiveProfileStatus.MODIFIED
            )
            rules_svc.remove_custom_category("TempCat")
            self.assertEqual(prof_svc.get_active_profile_state().status, ActiveProfileStatus.ACTIVE)

            rules_svc.add_default_temp_exclusions()
            self.assertEqual(
                prof_svc.get_active_profile_state().status, ActiveProfileStatus.MODIFIED
            )
            prof_svc.apply_profile(prof.profile_id)
            self.assertEqual(prof_svc.get_active_profile_state().status, ActiveProfileStatus.ACTIVE)

            rules_svc.move_rule_order("alpha_r2", -1)
            self.assertEqual(
                prof_svc.get_active_profile_state().status, ActiveProfileStatus.MODIFIED
            )

            # Delete active profile -> NONE.
            prof_svc.delete_profile(prof.profile_id)
            self.assertEqual(prof_svc.get_active_profile_state().status, ActiveProfileStatus.NONE)
            self.assertGreaterEqual(len(observed_changes), 8)

    def test_change_listener_exception_does_not_break_rules_persistence(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_c1_listener_") as tmp:
            rules_svc = RulesService(base_dir=Path(tmp))
            rules_svc.register_change_listener(
                lambda _c: (_ for _ in ()).throw(RuntimeError("boom"))
            )
            cfg = _make_cfg("safe", ".sfe", "SafeCat")
            rules_svc.save(cfg)
            self.assertEqual(rules_svc.current, cfg)


class TestWP6B3C1TwoPhaseApplyAndRecovery(unittest.TestCase):
    def test_phase1_failure_preserves_rules_and_active_profile(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_c1_p1_") as tmp:
            base = Path(tmp)
            rules_svc = RulesService(base_dir=base)
            prof_svc = ProfileService(rules_service=rules_svc, base_dir=base)
            pa = prof_svc.create_profile("A", rules_config=_make_cfg("a", ".aaa", "CatA"))
            pb = prof_svc.create_profile("B", rules_config=_make_cfg("b", ".bbb", "CatB"))
            prof_svc.apply_profile(pa.profile_id)

            with (
                mock.patch.object(
                    rules_svc._store, "save", side_effect=StorageError("rules disk full")
                ),
                self.assertRaises(ProfileApplyError) as ctx,
            ):
                prof_svc.apply_profile(pb.profile_id)

            err = ctx.exception
            self.assertFalse(err.rules_persisted)
            self.assertFalse(err.metadata_persisted)
            self.assertTrue(err.rolled_back)
            self.assertFalse(err.journal_retained)
            self.assertEqual(err.active_profile_id, pa.profile_id)
            self.assertEqual(rules_svc.current, pa.rules_config)
            self.assertEqual(prof_svc.active_profile_id, pa.profile_id)
            self.assertFalse(prof_svc.journal_path.exists())
            _assert_unlocked(self, prof_svc.lock, "after phase1 fail")
            _assert_unlocked(self, rules_svc.lock, "after phase1 fail rules")

    def test_phase2_failure_rolls_back_rules_cleanly(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_c1_p2_rb_") as tmp:
            base = Path(tmp)
            rules_svc = RulesService(base_dir=base)
            prof_svc = ProfileService(rules_service=rules_svc, base_dir=base)
            pa = prof_svc.create_profile("A", rules_config=_make_cfg("a", ".aaa", "CatA"))
            pb = prof_svc.create_profile("B", rules_config=_make_cfg("b", ".bbb", "CatB"))
            prof_svc.apply_profile(pa.profile_id)

            with (
                mock.patch.object(
                    prof_svc._store, "save", side_effect=StorageError("prof disk full")
                ),
                self.assertRaises(ProfileApplyError) as ctx,
            ):
                prof_svc.apply_profile(pb.profile_id)

            err = ctx.exception
            self.assertTrue(err.rules_persisted)
            self.assertFalse(err.metadata_persisted)
            self.assertTrue(err.rolled_back)
            self.assertFalse(err.journal_retained)
            self.assertEqual(rules_svc.current, pa.rules_config)
            self.assertEqual(prof_svc.active_profile_id, pa.profile_id)
            self.assertFalse(prof_svc.journal_path.exists())

            reloaded_rules = RulesService(base_dir=base)
            reloaded_rules.load()
            self.assertEqual(reloaded_rules.current, pa.rules_config)

    def test_phase2_failure_with_rollback_failure_retains_journal_and_recovers(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_c1_p2_ret_") as tmp:
            base = Path(tmp)
            rules_svc = RulesService(base_dir=base)
            prof_svc = ProfileService(rules_service=rules_svc, base_dir=base)
            pa = prof_svc.create_profile("A", rules_config=_make_cfg("a", ".aaa", "CatA"))
            pb = prof_svc.create_profile("B", rules_config=_make_cfg("b", ".bbb", "CatB"))
            prof_svc.apply_profile(pa.profile_id)

            orig_rules_save = rules_svc._store.save
            save_calls = 0

            def fail_on_rollback(payload):
                nonlocal save_calls
                save_calls += 1
                if save_calls == 2:
                    raise StorageError("rollback failed")
                return orig_rules_save(payload)

            with (
                mock.patch.object(rules_svc._store, "save", side_effect=fail_on_rollback),
                mock.patch.object(prof_svc._store, "save", side_effect=StorageError("meta failed")),
                self.assertRaises(ProfileApplyError) as ctx,
            ):
                prof_svc.apply_profile(pb.profile_id)

            err = ctx.exception
            self.assertTrue(err.rules_persisted)
            self.assertFalse(err.rolled_back)
            self.assertTrue(err.journal_retained)
            self.assertTrue(prof_svc.journal_path.exists())

            # Simulate restart recovery: rules match pb -> active_profile_id finalized to pb!
            r2 = RulesService(base_dir=base)
            r2.load()
            p2 = ProfileService(rules_service=r2, base_dir=base)
            p2.load()
            report = p2.recover_pending_apply()
            self.assertEqual(report.status, "recovered_applied")
            self.assertEqual(p2.active_profile_id, pb.profile_id)
            self.assertEqual(p2.get_active_profile_state().status, ActiveProfileStatus.ACTIVE)
            self.assertFalse(p2.journal_path.exists())

    def test_recovery_previous_external_corrupt_and_future_journal(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_c1_rec_") as tmp:
            base = Path(tmp)
            rules_svc = RulesService(base_dir=base)
            prof_svc = ProfileService(rules_service=rules_svc, base_dir=base)
            pa = prof_svc.create_profile("A", rules_config=_make_cfg("a", ".aaa", "CatA"))
            pb = prof_svc.create_profile("B", rules_config=_make_cfg("b", ".bbb", "CatB"))
            prof_svc.apply_profile(pa.profile_id)

            # 1. Interrupted before Phase 1 (current rules still match previous).
            j_prev = ProfileApplyJournal(
                target_profile_id=pb.profile_id,
                target_rules_fingerprint=compute_profile_rules_fingerprint(pb.rules_config),
                previous_rules_fingerprint=compute_profile_rules_fingerprint(pa.rules_config),
                previous_rules_config=pa.rules_config,
                previous_active_profile_id=pa.profile_id,
            )
            prof_svc._write_apply_journal(j_prev)
            rep = prof_svc.recover_pending_apply()
            self.assertEqual(rep.status, "recovered_rolled_back")
            self.assertEqual(prof_svc.active_profile_id, pa.profile_id)
            self.assertFalse(prof_svc.journal_path.exists())

            # 2. External rule change after crash -> keeps newer rules without overwriting.
            ext_cfg = _make_cfg("ext", ".ext", "ExtCat")
            rules_svc.save(ext_cfg)
            prof_svc._write_apply_journal(j_prev)
            rep_ext = prof_svc.recover_pending_apply()
            self.assertEqual(rep_ext.status, "recovered_external_change")
            self.assertEqual(rules_svc.current, ext_cfg)
            self.assertIsNone(prof_svc.active_profile_id)

            # 3. Corrupt journal preserved and blocks apply_profile.
            corrupt_text = "{corrupt journal"
            prof_svc.journal_path.write_text(corrupt_text, encoding="utf-8")
            with self.assertRaises(ProfileValidationError):
                prof_svc.recover_pending_apply()
            self.assertEqual(prof_svc.journal_path.read_text("utf-8"), corrupt_text)
            with self.assertRaises(ProfileValidationError):
                prof_svc.apply_profile(pa.profile_id)
            self.assertEqual(prof_svc.journal_path.read_text("utf-8"), corrupt_text)

            # 4. Unsupported future schema journal preserved and blocks startup.
            future_text = json.dumps({"schema_version": PROFILE_SCHEMA_VERSION + 7})
            prof_svc.journal_path.write_text(future_text, encoding="utf-8")
            with self.assertRaises(UnsupportedSchemaVersionError):
                prof_svc.recover_pending_apply()
            self.assertEqual(prof_svc.journal_path.read_text("utf-8"), future_text)
            ctx = build_startup_context(base_dir=base)
            try:
                self.assertTrue(ctx.profiles_blocked)
                self.assertEqual(prof_svc.journal_path.read_text("utf-8"), future_text)
            finally:
                for h in list(ctx.logger.handlers):
                    ctx.logger.removeHandler(h)
                    h.close()


class TestWP6B3C1Concurrency(unittest.TestCase):
    def test_concurrent_apply_different_profiles_always_agrees(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_c1_conc_apply_") as tmp:
            base = Path(tmp)
            rules_svc = RulesService(base_dir=base)
            prof_svc = ProfileService(rules_service=rules_svc, base_dir=base)
            pa = prof_svc.create_profile("A", rules_config=_make_cfg("a", ".aaa", "CatA"))
            pb = prof_svc.create_profile("B", rules_config=_make_cfg("b", ".bbb", "CatB"))
            barrier = threading.Barrier(2)
            errors: list[BaseException] = []

            def run_apply(pid: str) -> None:
                try:
                    barrier.wait(timeout=5.0)
                    prof_svc.apply_profile(pid)
                except BaseException as exc:
                    errors.append(exc)

            t1 = threading.Thread(target=run_apply, args=(pa.profile_id,))
            t2 = threading.Thread(target=run_apply, args=(pb.profile_id,))
            t1.start()
            t2.start()
            t1.join(timeout=5.0)
            t2.join(timeout=5.0)

            self.assertEqual(errors, [])
            st = prof_svc.get_active_profile_state()
            self.assertEqual(st.status, ActiveProfileStatus.ACTIVE)
            self.assertIn(st.profile_id, {pa.profile_id, pb.profile_id})
            active_prof = prof_svc.get_profile(st.profile_id)  # type: ignore[arg-type]
            self.assertEqual(rules_svc.current, active_prof.rules_config)
            self.assertFalse(prof_svc.journal_path.exists())

    def test_concurrent_apply_and_manual_rule_edit_consistent(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_c1_conc_mix_") as tmp:
            base = Path(tmp)
            rules_svc = RulesService(base_dir=base)
            prof_svc = ProfileService(rules_service=rules_svc, base_dir=base)
            pa = prof_svc.create_profile("A", rules_config=_make_cfg("a", ".aaa", "CatA"))
            extra = RuleConfig(
                rule_id="manual_extra",
                name="Manual",
                action=RuleAction.INCLUDE,
                rule_type=RuleType.EXTENSION,
                pattern=".man",
                target_category="Documents",
            )
            barrier = threading.Barrier(2)
            errors: list[BaseException] = []

            def do_apply() -> None:
                try:
                    barrier.wait(timeout=5.0)
                    prof_svc.apply_profile(pa.profile_id)
                except BaseException as exc:
                    errors.append(exc)

            def do_edit() -> None:
                try:
                    barrier.wait(timeout=5.0)
                    rules_svc.add_rule(extra)
                except BaseException as exc:
                    errors.append(exc)

            t1 = threading.Thread(target=do_apply)
            t2 = threading.Thread(target=do_edit)
            t1.start()
            t2.start()
            t1.join(timeout=5.0)
            t2.join(timeout=5.0)
            self.assertEqual(errors, [])

            st = prof_svc.get_active_profile_state()
            has_manual = any(r.rule_id == "manual_extra" for r in rules_svc.current.rules)
            if has_manual:
                self.assertEqual(st.status, ActiveProfileStatus.MODIFIED)
            else:
                self.assertEqual(st.status, ActiveProfileStatus.ACTIVE)

    def test_concurrent_apply_with_rename_and_delete(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_c1_conc_rd_") as tmp:
            base = Path(tmp)
            rules_svc = RulesService(base_dir=base)
            prof_svc = ProfileService(rules_service=rules_svc, base_dir=base)
            pa = prof_svc.create_profile("A", rules_config=_make_cfg("a", ".aaa", "CatA"))
            pb = prof_svc.create_profile("B", rules_config=_make_cfg("b", ".bbb", "CatB"))

            # Rename pb concurrently while applying pa.
            barrier = threading.Barrier(2)
            errors: list[BaseException] = []

            def do_apply() -> None:
                try:
                    barrier.wait(timeout=5.0)
                    prof_svc.apply_profile(pa.profile_id)
                except BaseException as exc:
                    errors.append(exc)

            def do_rename() -> None:
                try:
                    barrier.wait(timeout=5.0)
                    prof_svc.rename_profile(pb.profile_id, "B Renamed")
                except BaseException as exc:
                    errors.append(exc)

            t1 = threading.Thread(target=do_apply)
            t2 = threading.Thread(target=do_rename)
            t1.start()
            t2.start()
            t1.join(timeout=5.0)
            t2.join(timeout=5.0)
            self.assertEqual(errors, [])
            self.assertEqual(prof_svc.get_profile(pb.profile_id).name, "B Renamed")
            self.assertEqual(prof_svc.get_active_profile_state().status, ActiveProfileStatus.ACTIVE)

            # Delete pa concurrently with applying pa (synchronized inside RulesService.save).
            in_save = threading.Event()
            release_save = threading.Event()
            orig_save = rules_svc._store.save

            def gated_save(payload):
                in_save.set()
                self.assertTrue(release_save.wait(timeout=5.0))
                return orig_save(payload)

            with mock.patch.object(rules_svc._store, "save", side_effect=gated_save):
                ta = threading.Thread(target=prof_svc.apply_profile, args=(pa.profile_id,))
                td = threading.Thread(target=prof_svc.delete_profile, args=(pa.profile_id,))
                ta.start()
                self.assertTrue(in_save.wait(timeout=5.0))
                td.start()
                # delete_profile acquires leaf self._lock directly (not blocked by apply_lock!).
                td.join(timeout=5.0)
                self.assertFalse(td.is_alive())
                release_save.set()
                ta.join(timeout=5.0)
                self.assertFalse(ta.is_alive())

            # Must have NO dangling active_profile_id pointing to deleted pa!
            self.assertIsNone(prof_svc.active_profile_id)
            self.assertEqual(prof_svc.get_active_profile_state().status, ActiveProfileStatus.NONE)


class TestWP6B3C1GuiDriftAndStalePlan(unittest.TestCase):
    def test_gui_shows_active_modified_and_restored_states(self) -> None:
        with (
            tempfile.TemporaryDirectory(prefix="wp6_c1_gui_") as data_dir,
            tempfile.TemporaryDirectory(prefix="wp6_c1_work_") as work_dir,
        ):
            try:
                root = tk.Tk()
            except tk.TclError as error:
                self.skipTest(f"Tk display unavailable: {error}")
            root.withdraw()
            ctx = build_startup_context(base_dir=data_dir)
            app = FileOrganizerV2App(root, ctx)
            try:
                assert app.profile_service is not None and app.rules_service is not None
                prof = app.profile_service.create_profile(
                    "Studio",
                    rules_config=_make_cfg("studio", ".stu", "Studio"),
                )
                with mock.patch("src.presentation.app.confirm_apply_profile", return_value=True):
                    app.apply_profile(prof.profile_id)

                state = app.profile_service.get_active_profile_state()
                self.assertEqual(state.status, ActiveProfileStatus.ACTIVE)
                rows = format_profile_rows(
                    app.profile_service.list_profiles(),
                    active_profile_id=app.profile_service.active_profile_id,
                    active_state=state,
                )
                self.assertEqual(rows[0].active_display, "★ Active")

                work = Path(work_dir)
                (work / "shot.stu").write_bytes(b"data")
                old_plan = create_organization_plan(
                    work, rule_set=app.rules_service.compile_rules()
                )
                app.current_plan = old_plan

                # Manual toggle -> MODIFIED + stale plan rejected!
                app.toggle_rule("studio_r1")
                self.assertIsNone(app.current_plan)
                mod_state = app.profile_service.get_active_profile_state()
                self.assertEqual(mod_state.status, ActiveProfileStatus.MODIFIED)
                mod_rows = format_profile_rows(
                    app.profile_service.list_profiles(),
                    active_profile_id=app.profile_service.active_profile_id,
                    active_state=mod_state,
                )
                self.assertEqual(mod_rows[0].active_display, "● Modified")
                self.assertIn(
                    "Modified",
                    format_profile_details(prof, is_active=False, is_modified=True),
                )
                with self.assertRaises(StalePlanError):
                    OrganizerService(rules_service=app.rules_service).execute_plan(old_plan)

                # Toggle back -> deterministically restored to ACTIVE!
                app.toggle_rule("studio_r1")
                restored_state = app.profile_service.get_active_profile_state()
                self.assertEqual(restored_state.status, ActiveProfileStatus.ACTIVE)
            finally:
                try:
                    root.destroy()
                finally:
                    for h in list(app.logger.handlers):
                        app.logger.removeHandler(h)
                        h.close()


if __name__ == "__main__":
    unittest.main()
