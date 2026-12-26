"""Deterministic concurrency and load-safety tests for WP6-B1-C4."""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from src.core import planner as _planner
from src.core.rules import (
    DEFAULT_TEMP_EXCLUSION_PATTERNS,
    RULES_SCHEMA_VERSION,
    RuleAction,
    RuleConfig,
    RulesConfig,
    RuleType,
    compute_rules_fingerprint,
)
from src.infrastructure.storage import (
    AtomicJsonStore,
    StorageError,
    UnsupportedSchemaVersionError,
)
from src.services.organizer_service import OrganizerService, StalePlanError
from src.services.rules_service import RulesService


def _make_rule(
    rule_id: str,
    pattern: str,
    *,
    category: str = "Documents",
    name: str | None = None,
    enabled: bool = True,
    priority: int = 10,
) -> RuleConfig:
    return RuleConfig(
        rule_id=rule_id,
        name=name or f"Rule {rule_id}",
        action=RuleAction.INCLUDE,
        rule_type=RuleType.EXTENSION,
        enabled=enabled,
        priority=priority,
        pattern=pattern,
        target_category=category,
    )


def _assert_lock_unlocked(test: unittest.TestCase, lock: threading.RLock, label: str) -> None:
    """Confirm ``lock`` is not held by another thread."""
    acquired: list[bool] = []
    done = threading.Event()

    def probe() -> None:
        ok = lock.acquire(blocking=False)
        acquired.append(ok)
        if ok:
            lock.release()
        done.set()

    thread = threading.Thread(target=probe)
    thread.start()
    test.assertTrue(done.wait(timeout=5.0), f"{label}: probe thread hung")
    thread.join(timeout=5.0)
    test.assertEqual(acquired, [True], f"{label}: rules_service.lock remained held")


def _assert_lock_held_by_other(test: unittest.TestCase, lock: threading.RLock, label: str) -> None:
    """Confirm ``lock`` IS currently held by another thread."""
    acquired: list[bool] = []
    done = threading.Event()

    def probe() -> None:
        ok = lock.acquire(blocking=False)
        acquired.append(ok)
        if ok:
            lock.release()
        done.set()

    thread = threading.Thread(target=probe)
    thread.start()
    test.assertTrue(done.wait(timeout=5.0), f"{label}: probe thread hung")
    thread.join(timeout=5.0)
    test.assertEqual(acquired, [False], f"{label}: expected lock to be held")


def _run_threads(
    targets: list[tuple[object, tuple[object, ...]]],
    *,
    timeout: float = 5.0,
) -> list[BaseException]:
    """Run callables on separate threads and return any raised exceptions."""
    errors: list[BaseException] = []
    err_lock = threading.Lock()
    threads: list[threading.Thread] = []

    def wrap(fn: object, args: tuple[object, ...]) -> None:
        try:
            fn(*args)  # type: ignore[operator]
        except BaseException as exc:  # pragma: no cover - captured for assertion
            with err_lock:
                errors.append(exc)

    for fn, args in targets:
        threads.append(threading.Thread(target=wrap, args=(fn, args)))
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=timeout)
        if thread.is_alive():
            raise AssertionError("Worker thread did not finish within timeout.")
    return errors


class TestRulesServiceConcurrentMutations(unittest.TestCase):
    """Deterministic tests proving read-modify-write mutations cannot lose updates."""

    def test_concurrent_add_rule_preserves_both_rules_in_memory_and_disk(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_c4_add_") as tmp:
            data_dir = Path(tmp)
            svc = RulesService(base_dir=data_dir)
            r1 = _make_rule("r1", ".r1", category="Documents")
            r2 = _make_rule("r2", ".r2", category="Images")

            first_in_save = threading.Event()
            release_first = threading.Event()
            orig_save = svc._store.save
            call_count = 0

            def gated_save(payload: dict[str, object]) -> None:
                nonlocal call_count
                call_count += 1
                if call_count == 1:
                    first_in_save.set()
                    self.assertTrue(release_first.wait(timeout=5.0))
                orig_save(payload)

            errors: list[BaseException] = []
            with mock.patch.object(svc._store, "save", side_effect=gated_save):
                t1 = threading.Thread(target=lambda: svc.add_rule(r1))
                t2 = threading.Thread(target=lambda: svc.add_rule(r2))
                t1.start()
                self.assertTrue(first_in_save.wait(timeout=5.0))
                t2.start()
                # Thread 2 must block on self._lock before reading self._current.
                _assert_lock_held_by_other(self, svc.lock, "add_rule holding lock during save")
                release_first.set()
                t1.join(timeout=5.0)
                t2.join(timeout=5.0)
                self.assertFalse(t1.is_alive() or t2.is_alive())

            self.assertEqual(errors, [])
            self.assertEqual({r.rule_id for r in svc.current.rules}, {"r1", "r2"})
            reloaded = RulesService(base_dir=data_dir)
            reloaded.load()
            self.assertEqual({r.rule_id for r in reloaded.current.rules}, {"r1", "r2"})
            self.assertEqual(svc.fingerprint(), reloaded.fingerprint())
            _assert_lock_unlocked(self, svc.lock, "after concurrent add_rule")

    def test_many_concurrent_add_rules_with_barrier_no_lost_updates(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_c4_add_many_") as tmp:
            data_dir = Path(tmp)
            svc = RulesService(base_dir=data_dir)
            count = 8
            barrier = threading.Barrier(count)

            def worker(idx: int) -> None:
                barrier.wait(timeout=5.0)
                svc.add_rule(_make_rule(f"rule_{idx}", f".x{idx}"))

            errors = _run_threads([(worker, (i,)) for i in range(count)])
            self.assertEqual(errors, [])
            expected_ids = {f"rule_{i}" for i in range(count)}
            self.assertEqual({r.rule_id for r in svc.current.rules}, expected_ids)
            reloaded = RulesService(base_dir=data_dir)
            reloaded.load()
            self.assertEqual({r.rule_id for r in reloaded.current.rules}, expected_ids)

    def test_concurrent_add_custom_category_preserves_both_categories(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_c4_cats_") as tmp:
            data_dir = Path(tmp)
            svc = RulesService(base_dir=data_dir)
            first_in_save = threading.Event()
            release_first = threading.Event()
            orig_save = svc._store.save
            call_count = 0

            def gated_save(payload: dict[str, object]) -> None:
                nonlocal call_count
                call_count += 1
                if call_count == 1:
                    first_in_save.set()
                    self.assertTrue(release_first.wait(timeout=5.0))
                orig_save(payload)

            with mock.patch.object(svc._store, "save", side_effect=gated_save):
                t1 = threading.Thread(target=svc.add_custom_category, args=("Invoices",))
                t2 = threading.Thread(target=svc.add_custom_category, args=("Receipts",))
                t1.start()
                self.assertTrue(first_in_save.wait(timeout=5.0))
                t2.start()
                _assert_lock_held_by_other(self, svc.lock, "add_custom_category holding lock")
                release_first.set()
                t1.join(timeout=5.0)
                t2.join(timeout=5.0)
                self.assertFalse(t1.is_alive() or t2.is_alive())

            self.assertEqual(set(svc.current.custom_categories), {"Invoices", "Receipts"})
            reloaded = RulesService(base_dir=data_dir)
            reloaded.load()
            self.assertEqual(set(reloaded.current.custom_categories), {"Invoices", "Receipts"})
            _assert_lock_unlocked(self, svc.lock, "after concurrent add_custom_category")

    def test_concurrent_update_and_delete_distinct_rules_preserves_both(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_c4_upddel_distinct_") as tmp:
            data_dir = Path(tmp)
            svc = RulesService(base_dir=data_dir)
            ra = _make_rule("ra", ".a", name="Original A")
            rb = _make_rule("rb", ".b", name="To Delete B")
            svc.save(RulesConfig(rules=(ra, rb)))

            updated_a = _make_rule("ra", ".a", name="Updated A", priority=5)
            barrier = threading.Barrier(2)

            def do_update() -> None:
                barrier.wait(timeout=5.0)
                svc.update_rule(updated_a)

            def do_delete() -> None:
                barrier.wait(timeout=5.0)
                svc.delete_rule("rb")

            errors = _run_threads([(do_update, ()), (do_delete, ())])
            self.assertEqual(errors, [])
            self.assertEqual(len(svc.current.rules), 1)
            self.assertEqual(svc.current.rules[0].rule_id, "ra")
            self.assertEqual(svc.current.rules[0].name, "Updated A")
            self.assertEqual(svc.current.rules[0].priority, 5)

            reloaded = RulesService(base_dir=data_dir)
            reloaded.load()
            self.assertEqual(reloaded.current, svc.current)

    def test_concurrent_update_and_delete_same_rule_serializes_cleanly(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_c4_upddel_same_") as tmp:
            data_dir = Path(tmp)
            svc = RulesService(base_dir=data_dir)
            r = _make_rule("target", ".t", name="Original")
            svc.save(RulesConfig(rules=(r,)))
            updated = _make_rule("target", ".t", name="Updated", priority=1)

            barrier = threading.Barrier(2)
            outcomes: dict[str, str] = {}
            out_lock = threading.Lock()

            def do_update() -> None:
                barrier.wait(timeout=5.0)
                try:
                    svc.update_rule(updated)
                    status = "ok"
                except KeyError:
                    status = "missing"
                with out_lock:
                    outcomes["update"] = status

            def do_delete() -> None:
                barrier.wait(timeout=5.0)
                svc.delete_rule("target")
                with out_lock:
                    outcomes["delete"] = "ok"

            errors = _run_threads([(do_update, ()), (do_delete, ())])
            self.assertEqual(errors, [])
            self.assertEqual(outcomes["delete"], "ok")
            # Valid serialized orders:
            # 1) update ran first, then delete -> update="ok", final rules=()
            # 2) delete ran first, then update -> update="missing", final rules=()
            self.assertIn(outcomes["update"], {"ok", "missing"})
            self.assertEqual(svc.current.rules, ())
            reloaded = RulesService(base_dir=data_dir)
            reloaded.load()
            self.assertEqual(reloaded.current.rules, ())
            _assert_lock_unlocked(self, svc.lock, "after update/delete same rule")

    def test_concurrent_set_rule_enabled_and_remove_category(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_c4_toggle_rmcat_") as tmp:
            data_dir = Path(tmp)
            svc = RulesService(base_dir=data_dir)
            r1 = _make_rule("r1", ".r1", enabled=True)
            r2 = _make_rule("r2", ".r2", enabled=True)
            svc.save(RulesConfig(custom_categories=("UnusedCat",), rules=(r1, r2)))

            barrier = threading.Barrier(3)

            def toggle_1() -> None:
                barrier.wait(timeout=5.0)
                svc.set_rule_enabled("r1", False)

            def toggle_2() -> None:
                barrier.wait(timeout=5.0)
                svc.set_rule_enabled("r2", False)

            def drop_cat() -> None:
                barrier.wait(timeout=5.0)
                svc.remove_custom_category("UnusedCat")

            errors = _run_threads([(toggle_1, ()), (toggle_2, ()), (drop_cat, ())])
            self.assertEqual(errors, [])
            by_id = {r.rule_id: r for r in svc.current.rules}
            self.assertFalse(by_id["r1"].enabled)
            self.assertFalse(by_id["r2"].enabled)
            self.assertEqual(svc.current.custom_categories, ())

            reloaded = RulesService(base_dir=data_dir)
            reloaded.load()
            self.assertEqual(reloaded.current, svc.current)

    def test_concurrent_add_default_temp_exclusions_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_c4_temp_excl_") as tmp:
            data_dir = Path(tmp)
            svc = RulesService(base_dir=data_dir)
            barrier = threading.Barrier(2)
            added_counts: list[int] = []
            lock = threading.Lock()

            def worker() -> None:
                barrier.wait(timeout=5.0)
                _cfg, added = svc.add_default_temp_exclusions()
                with lock:
                    added_counts.append(added)

            errors = _run_threads([(worker, ()), (worker, ())])
            self.assertEqual(errors, [])
            self.assertEqual(sorted(added_counts), [0, len(DEFAULT_TEMP_EXCLUSION_PATTERNS)])
            self.assertEqual(len(svc.current.rules), len(DEFAULT_TEMP_EXCLUSION_PATTERNS))


class TestRulesServiceLoadAndSaveSynchronization(unittest.TestCase):
    """Deterministic tests proving load/recovery cannot overwrite a newer save."""

    def test_older_load_blocks_concurrent_save_so_save_wins(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_c4_load_vs_save_1_") as tmp:
            data_dir = Path(tmp)
            svc = RulesService(base_dir=data_dir)
            cfg_old = RulesConfig(custom_categories=("OldCat",), rules=(_make_rule("old", ".old"),))
            cfg_new = RulesConfig(custom_categories=("NewCat",), rules=(_make_rule("new", ".new"),))
            svc.save(cfg_old)

            # Force load() to hold self._lock after reading old disk state.
            load_read_old = threading.Event()
            release_load = threading.Event()
            save_started = threading.Event()
            save_finished = threading.Event()
            orig_load = svc._store.load

            def gated_load() -> dict[str, object] | None:
                raw = orig_load()
                load_read_old.set()
                self.assertTrue(release_load.wait(timeout=5.0))
                return raw

            errors: list[BaseException] = []

            def run_load() -> None:
                try:
                    svc.load()
                except BaseException as exc:
                    errors.append(exc)

            def run_save() -> None:
                try:
                    save_started.set()
                    svc.save(cfg_new)
                    save_finished.set()
                except BaseException as exc:
                    errors.append(exc)

            with mock.patch.object(svc._store, "load", side_effect=gated_load):
                t_load = threading.Thread(target=run_load)
                t_save = threading.Thread(target=run_save)
                t_load.start()
                self.assertTrue(load_read_old.wait(timeout=5.0))
                t_save.start()
                self.assertTrue(save_started.wait(timeout=5.0))
                _assert_lock_held_by_other(self, svc.lock, "load holding lock during store.load")
                self.assertFalse(save_finished.is_set())
                release_load.set()
                t_load.join(timeout=5.0)
                t_save.join(timeout=5.0)
                self.assertFalse(t_load.is_alive() or t_save.is_alive())

            self.assertEqual(errors, [])
            self.assertTrue(save_finished.is_set())
            # Newer save MUST win in both memory and on disk.
            self.assertEqual(svc.current, cfg_new)
            self.assertEqual(svc.fingerprint(), compute_rules_fingerprint(cfg_new))
            self.assertEqual(svc.last_load_result.config, cfg_new)
            self.assertFalse(svc.last_load_result.recovered_from_corruption)
            reloaded = RulesService(base_dir=data_dir)
            reloaded.load()
            self.assertEqual(reloaded.current, cfg_new)
            _assert_lock_unlocked(self, svc.lock, "after load vs save")

    def test_load_waits_for_in_flight_save_and_reads_new_config(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_c4_load_vs_save_2_") as tmp:
            data_dir = Path(tmp)
            svc = RulesService(base_dir=data_dir)
            cfg_old = RulesConfig(rules=(_make_rule("old", ".old"),))
            cfg_new = RulesConfig(rules=(_make_rule("new", ".new"),))
            svc.save(cfg_old)

            save_in_store = threading.Event()
            release_save = threading.Event()
            load_finished = threading.Event()
            orig_save = svc._store.save

            def gated_save(payload: dict[str, object]) -> None:
                save_in_store.set()
                self.assertTrue(release_save.wait(timeout=5.0))
                orig_save(payload)

            loaded_result: list[RulesConfig] = []

            def run_load() -> None:
                loaded_result.append(svc.load())
                load_finished.set()

            with mock.patch.object(svc._store, "save", side_effect=gated_save):
                t_save = threading.Thread(target=svc.save, args=(cfg_new,))
                t_load = threading.Thread(target=run_load)
                t_save.start()
                self.assertTrue(save_in_store.wait(timeout=5.0))
                t_load.start()
                _assert_lock_held_by_other(self, svc.lock, "save holding lock during store.save")
                self.assertFalse(load_finished.is_set())
                release_save.set()
                t_save.join(timeout=5.0)
                t_load.join(timeout=5.0)
                self.assertFalse(t_save.is_alive() or t_load.is_alive())

            self.assertEqual(loaded_result, [cfg_new])
            self.assertEqual(svc.current, cfg_new)
            reloaded = RulesService(base_dir=data_dir)
            reloaded.load()
            self.assertEqual(reloaded.current, cfg_new)

    def test_corrupt_load_recovery_updates_last_load_result_atomically(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_c4_corrupt_lock_") as tmp:
            data_dir = Path(tmp)
            svc = RulesService(base_dir=data_dir)
            raw_bad = b"{not valid json"
            svc.path.parent.mkdir(parents=True, exist_ok=True)
            svc.path.write_bytes(raw_bad)

            in_set_current = threading.Event()
            release_recovery = threading.Event()
            orig_set_current = svc._set_current

            def gated_set_current(config: RulesConfig, **kwargs: object) -> None:
                orig_set_current(config, **kwargs)  # type: ignore[arg-type]
                if kwargs.get("load_result") is not None:
                    in_set_current.set()
                    self.assertTrue(release_recovery.wait(timeout=5.0))

            with mock.patch.object(svc, "_set_current", side_effect=gated_set_current):
                t_load = threading.Thread(target=svc.load)
                t_load.start()
                self.assertTrue(in_set_current.wait(timeout=5.0))
                # Lock must still be held through recovery publication.
                _assert_lock_held_by_other(self, svc.lock, "corrupt recovery holding lock")
                release_recovery.set()
                t_load.join(timeout=5.0)
                self.assertFalse(t_load.is_alive())

            self.assertTrue(svc.last_load_result.recovered_from_corruption)
            self.assertIsNotNone(svc.last_load_result.backup_path)
            assert svc.last_load_result.backup_path is not None
            self.assertEqual(svc.last_load_result.backup_path.read_bytes(), raw_bad)
            self.assertEqual(svc.current, RulesConfig())
            _assert_lock_unlocked(self, svc.lock, "after corrupt recovery")

    def test_invalid_values_recovery_quarantines_under_lock(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_c4_invalid_values_") as tmp:
            data_dir = Path(tmp)
            svc = RulesService(base_dir=data_dir)
            svc.path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "schema_version": RULES_SCHEMA_VERSION,
                "data": {"custom_categories": ["../escape"], "rules": []},
            }
            svc.path.write_text(json.dumps(payload), encoding="utf-8")

            in_quarantine = threading.Event()
            release_quarantine = threading.Event()
            orig_quarantine = svc._store.quarantine_corrupt

            def gated_quarantine() -> Path | None:
                in_quarantine.set()
                self.assertTrue(release_quarantine.wait(timeout=5.0))
                return orig_quarantine()

            with mock.patch.object(svc._store, "quarantine_corrupt", side_effect=gated_quarantine):
                t_load = threading.Thread(target=svc.load)
                t_load.start()
                self.assertTrue(in_quarantine.wait(timeout=5.0))
                _assert_lock_held_by_other(self, svc.lock, "quarantine holding lock")
                release_quarantine.set()
                t_load.join(timeout=5.0)
                self.assertFalse(t_load.is_alive())

            self.assertTrue(svc.last_load_result.recovered_from_corruption)
            self.assertIsNotNone(svc.last_load_result.backup_path)
            self.assertEqual(svc.current, RulesConfig())
            _assert_lock_unlocked(self, svc.lock, "after invalid values recovery")


class TestRulesServiceFailureAndOrganizerIntegration(unittest.TestCase):
    """Exception-safety, lock release, and OrganizerService interaction checks."""

    def test_persistence_failure_preserves_state_and_releases_lock(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_c4_fail_save_") as tmp:
            data_dir = Path(tmp)
            svc = RulesService(base_dir=data_dir)
            initial = RulesConfig(custom_categories=("Keep",), rules=(_make_rule("keep", ".keep"),))
            svc.save(initial)
            initial_fp = svc.fingerprint()

            with mock.patch.object(svc._store, "save", side_effect=StorageError("disk full")):
                with self.assertRaises(StorageError):
                    svc.add_rule(_make_rule("fail", ".fail"))
                _assert_lock_unlocked(self, svc.lock, "after add_rule StorageError")
                with self.assertRaises(StorageError):
                    svc.add_custom_category("FailCat")
                _assert_lock_unlocked(self, svc.lock, "after add_custom_category StorageError")
                with self.assertRaises(StorageError):
                    svc.delete_rule("keep")
                _assert_lock_unlocked(self, svc.lock, "after delete_rule StorageError")

            self.assertEqual(svc.current, initial)
            self.assertEqual(svc.fingerprint(), initial_fp)
            self.assertEqual(svc.compile_rules().config, initial)
            reloaded = RulesService(base_dir=data_dir)
            reloaded.load()
            self.assertEqual(reloaded.current, initial)

    def test_validation_and_lookup_errors_preserve_state_and_release_lock(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_c4_fail_val_") as tmp:
            svc = RulesService(base_dir=Path(tmp))
            initial = RulesConfig(rules=(_make_rule("r1", ".r1"),))
            svc.save(initial)

            with self.assertRaises(ValueError):
                svc.add_rule(_make_rule("r1", ".dup"))
            _assert_lock_unlocked(self, svc.lock, "after duplicate add_rule")

            with self.assertRaises(KeyError):
                svc.update_rule(_make_rule("missing", ".m"))
            _assert_lock_unlocked(self, svc.lock, "after missing update_rule")

            with self.assertRaises(KeyError):
                svc.delete_rule("missing")
            _assert_lock_unlocked(self, svc.lock, "after missing delete_rule")

            with self.assertRaises(KeyError):
                svc.set_rule_enabled("missing", False)
            _assert_lock_unlocked(self, svc.lock, "after missing set_rule_enabled")

            with self.assertRaises(KeyError):
                svc.remove_custom_category("MissingCat")
            _assert_lock_unlocked(self, svc.lock, "after missing remove_custom_category")

            self.assertEqual(svc.current, initial)

    def test_load_unsupported_schema_and_storage_errors_preserve_disk_and_release_lock(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_c4_fail_load_") as tmp:
            data_dir = Path(tmp)
            svc = RulesService(base_dir=data_dir)
            initial = RulesConfig(rules=(_make_rule("r1", ".r1"),))
            svc.save(initial)

            future_path = data_dir / "future_rules.json"
            future_payload = json.dumps(
                {"schema_version": RULES_SCHEMA_VERSION + 5, "data": {"rules": []}}
            )
            future_path.write_text(future_payload, encoding="utf-8")
            future_svc = RulesService(
                store=AtomicJsonStore(future_path, schema_version=RULES_SCHEMA_VERSION)
            )
            with self.assertRaises(UnsupportedSchemaVersionError):
                future_svc.load()
            self.assertEqual(future_path.read_text(encoding="utf-8"), future_payload)
            _assert_lock_unlocked(self, future_svc.lock, "after UnsupportedSchemaVersionError")

            with (
                mock.patch.object(svc._store, "load", side_effect=StorageError("read denied")),
                self.assertRaises(StorageError),
            ):
                svc.load()
            self.assertEqual(svc.current, initial)
            _assert_lock_unlocked(self, svc.lock, "after load StorageError")

            # Quarantine failure must not corrupt in-memory state or leak the lock.
            invalid_raw = {
                "schema_version": RULES_SCHEMA_VERSION,
                "data": {"custom_categories": ["../bad"], "rules": []},
            }
            with (
                mock.patch.object(svc._store, "load", return_value=invalid_raw["data"]),
                mock.patch.object(
                    svc._store,
                    "quarantine_corrupt",
                    side_effect=StorageError("cannot quarantine"),
                ),
                self.assertRaises(StorageError),
            ):
                svc.load()
            self.assertEqual(svc.current, initial)
            _assert_lock_unlocked(self, svc.lock, "after quarantine StorageError")

    def test_compile_rules_and_fingerprint_stay_consistent_with_organizer_service(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_c4_org_") as tmp:
            tmp_path = Path(tmp)
            target = tmp_path / "folder"
            target.mkdir()
            (target / "doc.custom").write_bytes(b"abc")

            data_dir = tmp_path / "appdata"
            rules_svc = RulesService(base_dir=data_dir)
            rules_svc.add_custom_category("Alpha")
            rules_svc.add_rule(_make_rule("r_alpha", ".custom", category="Alpha"))
            fp_before = rules_svc.fingerprint()
            org_svc = OrganizerService(rules_service=rules_svc)

            entered_planner = threading.Event()
            mutation_done = threading.Event()
            orig_create = _planner.create_organization_plan
            plan_holder: list[object] = []

            def intercepted_create(*args: object, **kwargs: object) -> object:
                # Rules lock must NOT be held during scanning/planning.
                _assert_lock_unlocked(self, rules_svc.lock, "during create_organization_plan")
                entered_planner.set()
                self.assertTrue(mutation_done.wait(timeout=5.0))
                return orig_create(*args, **kwargs)  # type: ignore[arg-type]

            def mutator() -> None:
                self.assertTrue(entered_planner.wait(timeout=5.0))
                rules_svc.add_rule(_make_rule("r_extra", ".extra", category="Documents"))
                mutation_done.set()

            with mock.patch.object(
                _planner, "create_organization_plan", side_effect=intercepted_create
            ):
                t_plan = threading.Thread(
                    target=lambda: plan_holder.append(org_svc.create_plan(target))
                )
                t_mut = threading.Thread(target=mutator)
                t_plan.start()
                t_mut.start()
                t_plan.join(timeout=5.0)
                t_mut.join(timeout=5.0)
                self.assertFalse(t_plan.is_alive() or t_mut.is_alive())

            plan = plan_holder[0]
            self.assertEqual(plan.rules_fingerprint, fp_before)  # type: ignore[attr-defined]
            self.assertNotEqual(rules_svc.fingerprint(), fp_before)
            with self.assertRaises(StalePlanError):
                org_svc.execute_plan(plan)  # type: ignore[arg-type]
            self.assertTrue((target / "doc.custom").exists())
            self.assertFalse((target / "Alpha").exists())
            _assert_lock_unlocked(self, rules_svc.lock, "after StalePlanError")


if __name__ == "__main__":
    unittest.main()
