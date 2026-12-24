"""WP6-B2 tests: responsive Rules UX, inspection, atomic reorder, tester, explainable preview."""

from __future__ import annotations

import tempfile
import threading
import tkinter as tk
import unittest
from pathlib import Path
from unittest import mock

from src.core.models import DuplicateStrategy
from src.core.planner import create_organization_plan
from src.core.rules import (
    RuleAction,
    RuleConfig,
    RulesConfig,
    RuleType,
    compile_rules,
)
from src.infrastructure.storage import StorageError
from src.presentation.app import FileOrganizerV2App, build_startup_context
from src.presentation.theme import DARK_PALETTE, LIGHT_PALETTE
from src.presentation.viewmodels import (
    format_custom_rules_rows,
    format_plan_entry_details,
    format_plan_rows,
    format_rule_details,
    format_rule_test_trace,
)
from src.services.history_service import HistoryService
from src.services.organizer_service import OrganizerService, StalePlanError
from src.services.rules_service import RulesService


def _write_file(root: Path, name: str, data: bytes = b"sample") -> Path:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def _make_sample_rules() -> RulesConfig:
    return RulesConfig(
        custom_categories=("Invoices", "LargeFiles"),
        rules=(
            RuleConfig(
                rule_id="ex_tmp",
                name="Skip Temp Downloads",
                action=RuleAction.EXCLUDE,
                rule_type=RuleType.FILENAME_GLOB,
                priority=10,
                pattern="*.tmp",
                description="Ignore incomplete temporary download files.",
            ),
            RuleConfig(
                rule_id="ex_hidden",
                name="Skip Hidden Files",
                action=RuleAction.EXCLUDE,
                rule_type=RuleType.HIDDEN_FILE,
                priority=20,
                description="Keep dotfiles and hidden files untouched.",
            ),
            RuleConfig(
                rule_id="in_inv",
                name="Invoices by Name",
                action=RuleAction.INCLUDE,
                rule_type=RuleType.FILENAME_CONTAINS,
                priority=10,
                pattern="invoice",
                target_category="Invoices",
                description="Route invoices into the flat Invoices folder.",
            ),
            RuleConfig(
                rule_id="in_exact",
                name="Exact README",
                action=RuleAction.INCLUDE,
                rule_type=RuleType.FILENAME_EXACT,
                priority=20,
                pattern="README.md",
                case_sensitive=True,
                target_category="Documents",
                description="Case-sensitive exact match for README.md.",
            ),
            RuleConfig(
                rule_id="in_ext",
                name="Custom Log Extension",
                action=RuleAction.INCLUDE,
                rule_type=RuleType.EXTENSION,
                priority=30,
                pattern=".applog",
                case_sensitive=False,
                target_category="Documents",
            ),
            RuleConfig(
                rule_id="in_big",
                name="Large Media Files",
                action=RuleAction.INCLUDE,
                rule_type=RuleType.SIZE_RANGE,
                priority=40,
                min_size_bytes=1024 * 1024,
                target_category="LargeFiles",
            ),
            RuleConfig(
                rule_id="in_disabled",
                name="Disabled Catch All",
                action=RuleAction.INCLUDE,
                rule_type=RuleType.FILENAME_GLOB,
                enabled=False,
                priority=5,
                pattern="invoice*",
                target_category="Archives",
            ),
        ),
    )


class TestWP6B2AtomicReorder(unittest.TestCase):
    def test_move_rule_order_swaps_distinct_priorities_and_persists(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_b2_reorder_") as tmp:
            svc = RulesService(base_dir=Path(tmp))
            r1 = RuleConfig(
                rule_id="r1",
                name="First",
                action=RuleAction.INCLUDE,
                rule_type=RuleType.EXTENSION,
                priority=10,
                pattern=".a",
                target_category="Documents",
            )
            r2 = RuleConfig(
                rule_id="r2",
                name="Second",
                action=RuleAction.INCLUDE,
                rule_type=RuleType.EXTENSION,
                priority=50,
                pattern=".b",
                target_category="Images",
            )
            ex = RuleConfig(
                rule_id="e1",
                name="Exclude Tmp",
                action=RuleAction.EXCLUDE,
                rule_type=RuleType.FILENAME_GLOB,
                priority=10,
                pattern="*.tmp",
            )
            svc.save(RulesConfig(rules=(r1, r2, ex)))

            # Boundaries are no-ops and do not touch disk.
            with mock.patch.object(svc._store, "save") as spy_save:
                _cfg, changed = svc.move_rule_order("r1", -1)
                self.assertFalse(changed)
                _cfg, changed = svc.move_rule_order("r2", 1)
                self.assertFalse(changed)
                _cfg, changed = svc.move_rule_order("e1", 1)
                self.assertFalse(changed)
                spy_save.assert_not_called()

            # Move r2 up -> swaps priorities with r1.
            cfg, changed = svc.move_rule_order("r2", -1)
            self.assertTrue(changed)
            by_id = {r.rule_id: r for r in cfg.rules}
            self.assertEqual(by_id["r2"].priority, 10)
            self.assertEqual(by_id["r1"].priority, 50)
            self.assertEqual(by_id["e1"].priority, 10)

            reloaded = RulesService(base_dir=Path(tmp))
            reloaded.load()
            self.assertEqual(reloaded.current, cfg)

    def test_move_rule_order_breaks_ties_without_reordering_unrelated_rules(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_b2_ties_") as tmp:
            svc = RulesService(base_dir=Path(tmp))
            svc.save(
                RulesConfig(
                    rules=(
                        RuleConfig(
                            rule_id="a",
                            name="A",
                            action=RuleAction.INCLUDE,
                            rule_type=RuleType.EXTENSION,
                            priority=10,
                            pattern=".a",
                            target_category="Documents",
                        ),
                        RuleConfig(
                            rule_id="b",
                            name="B",
                            action=RuleAction.INCLUDE,
                            rule_type=RuleType.EXTENSION,
                            priority=10,
                            pattern=".b",
                            target_category="Images",
                        ),
                        RuleConfig(
                            rule_id="c",
                            name="C",
                            action=RuleAction.INCLUDE,
                            rule_type=RuleType.EXTENSION,
                            priority=10,
                            pattern=".c",
                            target_category="Videos",
                        ),
                        RuleConfig(
                            rule_id="x",
                            name="X",
                            action=RuleAction.INCLUDE,
                            rule_type=RuleType.EXTENSION,
                            priority=9,
                            pattern=".x",
                            target_category="Music",
                        ),
                    )
                )
            )
            # Initial Include order: x(9), a(10), b(10), c(10).
            cfg, changed = svc.move_rule_order("b", -1)
            self.assertTrue(changed)
            ordered = [r.rule_id for r in sorted(cfg.rules, key=lambda r: (r.priority, r.rule_id))]
            self.assertEqual(ordered, ["x", "b", "a", "c"])

            cfg2, changed2 = svc.move_rule_order("b", 1)
            self.assertTrue(changed2)
            ordered2 = [
                r.rule_id for r in sorted(cfg2.rules, key=lambda r: (r.priority, r.rule_id))
            ]
            self.assertEqual(ordered2, ["x", "a", "b", "c"])

    def test_move_rule_order_failure_is_atomic_and_releases_lock(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_b2_fail_") as tmp:
            svc = RulesService(base_dir=Path(tmp))
            r1 = RuleConfig(
                rule_id="r1",
                name="One",
                action=RuleAction.INCLUDE,
                rule_type=RuleType.EXTENSION,
                priority=10,
                pattern=".a",
                target_category="Documents",
            )
            r2 = RuleConfig(
                rule_id="r2",
                name="Two",
                action=RuleAction.INCLUDE,
                rule_type=RuleType.EXTENSION,
                priority=20,
                pattern=".b",
                target_category="Images",
            )
            svc.save(RulesConfig(rules=(r1, r2)))
            before = svc.current

            with (
                mock.patch.object(svc._store, "save", side_effect=StorageError("disk full")),
                self.assertRaises(StorageError),
            ):
                svc.move_rule_order("r2", -1)
            self.assertEqual(svc.current, before)

            # Lock must be released.
            acquired: list[bool] = []
            done = threading.Event()

            def probe() -> None:
                ok = svc.lock.acquire(blocking=False)
                acquired.append(ok)
                if ok:
                    svc.lock.release()
                done.set()

            t = threading.Thread(target=probe)
            t.start()
            self.assertTrue(done.wait(timeout=5.0))
            t.join(timeout=5.0)
            self.assertEqual(acquired, [True])

    def test_concurrent_move_rule_order_and_add_rule_do_not_lose_rules(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_b2_conc_") as tmp:
            svc = RulesService(base_dir=Path(tmp))
            svc.save(
                RulesConfig(
                    rules=(
                        RuleConfig(
                            rule_id="r1",
                            name="One",
                            action=RuleAction.INCLUDE,
                            rule_type=RuleType.EXTENSION,
                            priority=10,
                            pattern=".a",
                            target_category="Documents",
                        ),
                        RuleConfig(
                            rule_id="r2",
                            name="Two",
                            action=RuleAction.INCLUDE,
                            rule_type=RuleType.EXTENSION,
                            priority=20,
                            pattern=".b",
                            target_category="Images",
                        ),
                    )
                )
            )
            r3 = RuleConfig(
                rule_id="r3",
                name="Three",
                action=RuleAction.INCLUDE,
                rule_type=RuleType.EXTENSION,
                priority=30,
                pattern=".c",
                target_category="Music",
            )
            barrier = threading.Barrier(2)
            errors: list[BaseException] = []

            def reorder() -> None:
                try:
                    barrier.wait(timeout=5.0)
                    svc.move_rule_order("r2", -1)
                except BaseException as exc:
                    errors.append(exc)

            def adder() -> None:
                try:
                    barrier.wait(timeout=5.0)
                    svc.add_rule(r3)
                except BaseException as exc:
                    errors.append(exc)

            t1 = threading.Thread(target=reorder)
            t2 = threading.Thread(target=adder)
            t1.start()
            t2.start()
            t1.join(timeout=5.0)
            t2.join(timeout=5.0)
            self.assertEqual(errors, [])
            self.assertEqual({r.rule_id for r in svc.current.rules}, {"r1", "r2", "r3"})
            reloaded = RulesService(base_dir=Path(tmp))
            reloaded.load()
            self.assertEqual(reloaded.current, svc.current)

    def test_move_rule_order_invalid_args(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_b2_args_") as tmp:
            svc = RulesService(base_dir=Path(tmp))
            with self.assertRaises(ValueError):
                svc.move_rule_order("r1", 2)
            with self.assertRaises(KeyError):
                svc.move_rule_order("nonexistent", -1)


class TestWP6B2RuleExplainAndInspection(unittest.TestCase):
    def test_explain_covers_all_rule_types_case_sensitivity_and_shadowing(self) -> None:
        cfg = _make_sample_rules()
        compiled = compile_rules(cfg)

        # 1. Glob exclude shadows matching include!
        trace_tmp = compiled.explain("invoice_draft.tmp", selected_rule_id="in_inv")
        self.assertEqual(trace_tmp.final_result.outcome, "excluded")
        assert trace_tmp.selected_rule_detail is not None
        self.assertTrue(trace_tmp.selected_rule_detail.matched)
        self.assertFalse(trace_tmp.selected_rule_detail.affects_final_result)
        self.assertIsNotNone(trace_tmp.selected_rule_detail.shadowed_by)
        rendered = format_rule_test_trace(
            trace_tmp, selected_rule=next(r for r in cfg.rules if r.rule_id == "in_inv")
        )
        self.assertIn("MATCHES", rendered)
        self.assertIn("EXCLUDED", rendered)
        self.assertIn("Overridden", rendered)

        # 2. Hidden file exclude.
        trace_hidden = compiled.explain(".env", is_hidden=True, selected_rule_id="ex_hidden")
        self.assertEqual(trace_hidden.final_result.outcome, "excluded")
        self.assertTrue(trace_hidden.selected_rule_detail.matched)  # type: ignore[union-attr]

        # 3. Case-sensitive exact filename match vs mismatch.
        trace_exact_ok = compiled.explain("README.md", selected_rule_id="in_exact")
        self.assertEqual(trace_exact_ok.final_result.outcome, "custom_include")
        self.assertEqual(trace_exact_ok.final_result.category, "Documents")
        trace_exact_no = compiled.explain("readme.md", selected_rule_id="in_exact")
        self.assertFalse(trace_exact_no.selected_rule_detail.matched)  # type: ignore[union-attr]
        self.assertIn("case-sensitive", trace_exact_no.selected_rule_detail.explanation)  # type: ignore[union-attr]

        # 4. Extension match (case-insensitive).
        trace_ext = compiled.explain("service.APPLOG", selected_rule_id="in_ext")
        self.assertEqual(trace_ext.final_result.outcome, "custom_include")
        self.assertEqual(trace_ext.final_result.matched_rule_id, "in_ext")

        # 5. Size range missing metadata vs matching vs too small.
        trace_size_missing = compiled.explain(
            "clip.bin", size_bytes=None, selected_rule_id="in_big"
        )
        self.assertFalse(trace_size_missing.selected_rule_detail.matched)  # type: ignore[union-attr]
        self.assertIn("not provided", trace_size_missing.selected_rule_detail.explanation)  # type: ignore[union-attr]
        trace_size_ok = compiled.explain(
            "clip.bin", size_bytes=2 * 1024 * 1024, selected_rule_id="in_big"
        )
        self.assertTrue(trace_size_ok.selected_rule_detail.matched)  # type: ignore[union-attr]
        self.assertEqual(trace_size_ok.final_result.category, "LargeFiles")

        # 6. Disabled rule clearly marked inactive while still evaluating condition.
        trace_dis = compiled.explain("invoice_final.pdf", selected_rule_id="in_disabled")
        assert trace_dis.selected_rule_detail is not None
        self.assertFalse(trace_dis.selected_rule_detail.enabled)
        self.assertTrue(trace_dis.selected_rule_detail.matched)
        self.assertFalse(trace_dis.selected_rule_detail.affects_final_result)
        self.assertEqual(trace_dis.final_result.matched_rule_id, "in_inv")
        self.assertIn(
            "DISABLED",
            format_rule_test_trace(
                trace_dis, selected_rule=next(r for r in cfg.rules if r.rule_id == "in_disabled")
            ),
        )

    def test_explain_conflict_and_format_rule_details(self) -> None:
        r1 = RuleConfig(
            rule_id="c1",
            name="Match Alpha",
            action=RuleAction.INCLUDE,
            rule_type=RuleType.FILENAME_CONTAINS,
            priority=10,
            pattern="report",
            target_category="Documents",
            description="A very long explanation " * 10,
        )
        r2 = RuleConfig(
            rule_id="c2",
            name="Match Beta",
            action=RuleAction.INCLUDE,
            rule_type=RuleType.FILENAME_CONTAINS,
            priority=10,
            pattern="report",
            target_category="Archives",
        )
        cfg = RulesConfig(rules=(r1, r2))
        trace = compile_rules(cfg).explain("q4_report.txt", selected_rule_id="c1")
        self.assertEqual(trace.final_result.outcome, "conflict")
        self.assertIn("CONFLICT", format_rule_test_trace(trace, selected_rule=r1))

        details = format_rule_details(r1, all_rules=cfg.rules)
        self.assertIn("A very long explanation", details)
        self.assertIn("same-priority include rule", details)
        self.assertIn("Case-insensitive", details)
        self.assertIn("#1 of 2 in Include group", details)

        rows = format_custom_rules_rows(cfg.rules)
        self.assertEqual(rows[0].order_display, "I1")
        self.assertFalse(rows[0].can_move_up)
        self.assertTrue(rows[0].can_move_down)
        self.assertEqual(rows[1].order_display, "I2")
        self.assertTrue(rows[1].can_move_up)
        self.assertFalse(rows[1].can_move_down)


class TestWP6B2ExplainablePreview(unittest.TestCase):
    def test_preview_rows_and_entry_details_cover_all_outcomes_non_mutating(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wp6_b2_prev_") as tmp:
            tmp_path = Path(tmp)
            work = tmp_path / "folder"
            work.mkdir()
            _write_file(work, "invoice_1.txt", b"inv")
            _write_file(work, "draft.tmp", b"tmp")
            _write_file(work, "photo.jpg", b"img")
            _write_file(work, "both_match.txt", b"both")
            _write_file(work, "dup.pdf", b"pdf")
            # Pre-existing file to trigger duplicate Rename / Skip.
            _write_file(work / "Documents", "dup.pdf", b"existing")

            rules_svc = RulesService(base_dir=tmp_path / "data")
            rules_svc.save(
                RulesConfig(
                    custom_categories=("Invoices",),
                    rules=(
                        RuleConfig(
                            rule_id="ex1",
                            name="Skip Tmp",
                            action=RuleAction.EXCLUDE,
                            rule_type=RuleType.FILENAME_GLOB,
                            priority=10,
                            pattern="*.tmp",
                        ),
                        RuleConfig(
                            rule_id="inc1",
                            name="Invoices Rule",
                            action=RuleAction.INCLUDE,
                            rule_type=RuleType.FILENAME_CONTAINS,
                            priority=10,
                            pattern="invoice",
                            target_category="Invoices",
                        ),
                        RuleConfig(
                            rule_id="cf1",
                            name="Conflict A",
                            action=RuleAction.INCLUDE,
                            rule_type=RuleType.FILENAME_CONTAINS,
                            priority=20,
                            pattern="both_",
                            target_category="Documents",
                        ),
                        RuleConfig(
                            rule_id="cf2",
                            name="Conflict B",
                            action=RuleAction.INCLUDE,
                            rule_type=RuleType.FILENAME_CONTAINS,
                            priority=20,
                            pattern="both_",
                            target_category="Archives",
                        ),
                    ),
                )
            )
            hist_svc = HistoryService(base_dir=tmp_path / "data")
            org_svc = OrganizerService(rules_service=rules_svc, history_service=hist_svc)

            dry_rename = org_svc.dry_run(work, duplicate_strategy=DuplicateStrategy.RENAME)
            self.assertFalse(dry_rename.executed)
            rows = {r.source_name: r for r in format_plan_rows(dry_rename.plan)}
            entries = {e.source.name: e for e in dry_rename.plan.entries}

            self.assertEqual(rows["invoice_1.txt"].outcome_key, "custom_include")
            self.assertEqual(rows["invoice_1.txt"].priority_display, "10")
            self.assertEqual(rows["draft.tmp"].outcome_key, "excluded")
            self.assertEqual(rows["draft.tmp"].status_label, "Excluded")
            self.assertEqual(rows["photo.jpg"].outcome_key, "default_category")
            self.assertEqual(rows["photo.jpg"].rule_display, "Built-in fallback")
            self.assertEqual(rows["both_match.txt"].outcome_key, "conflict")
            self.assertEqual(rows["both_match.txt"].status_label, "Conflict")
            self.assertEqual(rows["dup.pdf"].outcome_key, "duplicate_rename")

            inv_detail = format_plan_entry_details(entries["invoice_1.txt"], root=work)
            self.assertIn("Invoices Rule", inv_detail)
            self.assertIn("Priority:     10", inv_detail)
            self.assertIn("Contains", inv_detail)

            dup_detail = format_plan_entry_details(entries["dup.pdf"], root=work)
            self.assertIn("safe rename", dup_detail)

            dry_skip = org_svc.dry_run(work, duplicate_strategy=DuplicateStrategy.SKIP)
            skip_rows = {r.source_name: r for r in format_plan_rows(dry_skip.plan)}
            self.assertEqual(skip_rows["dup.pdf"].outcome_key, "duplicate_skip")

            # Verify zero filesystem mutation and zero history written.
            self.assertTrue((work / "invoice_1.txt").exists())
            self.assertFalse((work / "Invoices").exists())
            self.assertEqual((work / "Documents" / "dup.pdf").read_bytes(), b"existing")
            self.assertEqual(list(hist_svc.load_operations()), [])


class TestWP6B2GuiIntegration(unittest.TestCase):
    def _create_app(self, data_dir: str) -> tuple[tk.Tk, FileOrganizerV2App]:
        try:
            root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(f"Tk display unavailable: {error}")
        root.withdraw()
        ctx = build_startup_context(base_dir=data_dir)
        return (root, FileOrganizerV2App(root, ctx))

    @staticmethod
    def _cleanup_app(root: tk.Tk, app: FileOrganizerV2App) -> None:
        try:
            root.destroy()
        finally:
            for handler in list(app.logger.handlers):
                app.logger.removeHandler(handler)
                handler.close()

    def test_rules_view_sizes_themes_inspection_tester_and_reorder(self) -> None:
        with (
            tempfile.TemporaryDirectory(prefix="wp6_b2_gui_") as data_dir,
            tempfile.TemporaryDirectory(prefix="wp6_b2_work_") as work_dir,
        ):
            root, app = self._create_app(data_dir)
            try:
                assert app.rules_service is not None
                app.rules_service.save(_make_sample_rules())
                app.refresh_rules()
                app.show_view("rules")

                # Exercise all three required window sizes & both themes.
                for w, h in ((900, 620), (1140, 760), (1440, 900)):
                    root.geometry(f"{w}x{h}")
                    root.update_idletasks()
                    self.assertTrue(app.rules_view.add_button.winfo_exists())
                    self.assertTrue(app.rules_view.up_button.winfo_exists())
                    self.assertTrue(app.rules_view.down_button.winfo_exists())
                    self.assertTrue(app.rules_view.details_text.winfo_exists())
                    self.assertTrue(app.rules_view.test_result_text.winfo_exists())
                    self.assertTrue(app.rules_view.tree.winfo_exists())

                app.apply_palette(DARK_PALETTE)
                self.assertEqual(app.rules_view.details_text.cget("bg"), DARK_PALETTE.surface)
                self.assertEqual(app.rules_view.test_result_text.cget("fg"), DARK_PALETTE.text)
                app.apply_palette(LIGHT_PALETTE)
                self.assertEqual(app.rules_view.details_text.cget("bg"), LIGHT_PALETTE.surface)

                # Select first Include rule (in_disabled at pri 5? Wait: disabled is in Include group!).
                self.assertTrue(app.rules_view.select_rule("in_disabled"))
                self.assertEqual(str(app.rules_view.up_button.cget("state")), "disabled")
                self.assertEqual(str(app.rules_view.down_button.cget("state")), "normal")
                details_txt = app.rules_view.details_text.get("1.0", "end")
                self.assertIn("Disabled", details_txt)

                # Select ex_tmp and verify full description appears unwrapped.
                self.assertTrue(app.rules_view.select_rule("ex_tmp"))
                ex_details = app.rules_view.details_text.get("1.0", "end")
                self.assertIn("Ignore incomplete temporary download files.", ex_details)

                # Interactive rule tester validation + matching.
                app.rules_view.test_filename_var.set("bad/path.txt")
                self.assertIn("Invalid sample filename", app.rules_view.run_rule_test())
                app.rules_view.test_filename_var.set("clip.bin")
                app.rules_view.test_size_var.set("-5")
                self.assertIn("Invalid size", app.rules_view.run_rule_test())
                app.rules_view.test_size_var.set("abc")
                self.assertIn("Invalid size", app.rules_view.run_rule_test())

                app.rules_view.select_rule("in_inv")
                app.rules_view.test_filename_var.set("invoice_2026.tmp")
                app.rules_view.test_size_var.set("")
                out = app.rules_view.run_rule_test()
                self.assertIn("MATCHES", out)
                self.assertIn("EXCLUDED", out)

                # Stale-plan invalidation via move_rule_order.
                work = Path(work_dir)
                _write_file(work, "invoice_1.txt", b"hello")
                old_plan = create_organization_plan(
                    work, rule_set=app.rules_service.compile_rules()
                )
                app.current_plan = old_plan
                app.move_rule_order("in_ext", -1)
                self.assertIsNone(app.current_plan)
                with self.assertRaises(StalePlanError):
                    app.organizer_service.execute_plan(old_plan)
            finally:
                self._cleanup_app(root, app)

    def test_organize_view_filter_and_entry_details(self) -> None:
        with (
            tempfile.TemporaryDirectory(prefix="wp6_b2_orgui_") as data_dir,
            tempfile.TemporaryDirectory(prefix="wp6_b2_orgwork_") as work_dir,
        ):
            root, app = self._create_app(data_dir)
            try:
                assert app.rules_service is not None
                app.rules_service.save(_make_sample_rules())
                work = Path(work_dir)
                _write_file(work, "invoice_1.txt", b"inv")
                _write_file(work, "temp.tmp", b"tmp")
                _write_file(work, "pic.jpg", b"img")

                plan = create_organization_plan(work, rule_set=app.rules_service.compile_rules())
                app.organize_view.show_plan(plan, dry_run=True)
                self.assertEqual(len(app.organize_view.tree.get_children()), 3)

                app.organize_view.set_filter("excluded")
                kids = app.organize_view.tree.get_children()
                self.assertEqual(len(kids), 1)
                app.organize_view.tree.selection_set(kids[0])
                app.organize_view._on_selection_changed()
                self.assertEqual(str(app.organize_view.details_button.cget("state")), "normal")
                exp = app.organize_view.selected_entry_details()
                assert exp is not None
                self.assertIn("Skip Temp Downloads", exp)
                self.assertIn("Excluded by custom rule", exp)

                app.organize_view.set_filter("default_category")
                self.assertEqual(len(app.organize_view.tree.get_children()), 1)

                app.organize_view.set_filter("all")
                self.assertEqual(len(app.organize_view.tree.get_children()), 3)

                # Confirm Refresh button and Explain bar stay accessible at 900x620.
                root.geometry("900x620")
                app.show_view("organize")
                root.update_idletasks()
                self.assertGreaterEqual(app.organize_view.refresh_button.winfo_reqwidth(), 50)
                self.assertGreaterEqual(app.organize_view.details_button.winfo_reqwidth(), 50)
            finally:
                self._cleanup_app(root, app)


if __name__ == "__main__":
    unittest.main()
