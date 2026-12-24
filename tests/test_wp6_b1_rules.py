"""Comprehensive tests for WP6-B1 custom organization rules, exclusions, and GUI."""

from __future__ import annotations

import contextlib
import json
import logging
import tempfile
import threading
import time
import tkinter as tk
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from src.core.constants import CATEGORY_ORDER
from src.core.executor import execute_plan
from src.core.models import (
    FileItem,
    OperationCancelledError,
    OrganizationPlan,
    PlanEntry,
    PlanStatus,
    SourceIdentity,
)
from src.core.planner import create_organization_plan
from src.core.rules import (
    DEFAULT_TEMP_EXCLUSION_PATTERNS,
    RULES_SCHEMA_VERSION,
    RuleAction,
    RuleConfig,
    RulesConfig,
    RuleType,
    compile_rules,
    generate_rule_id,
    get_category,
    is_hidden_entry,
    normalize_extension,
    validate_category_name,
    validate_custom_category_name,
)
from src.infrastructure.storage import UnsupportedSchemaVersionError
from src.presentation import DARK_PALETTE, LIGHT_PALETTE, FileOrganizerV2App, build_startup_context
from src.presentation.dialogs import CustomCategoriesDialog, RuleEditorDialog
from src.presentation.viewmodels import format_custom_rules_rows, format_plan_rows
from src.services import HistoryService, OrganizerService, RulesService, UndoStatus


def _create_file(folder: Path, name: str, content: str = "sample") -> Path:
    path = folder / name
    path.write_text(content, encoding="utf-8")
    return path


def _close_logger(logger: logging.Logger) -> None:
    for handler in list(logger.handlers):
        handler.close()
        logger.removeHandler(handler)


class TestWP6B1RuleModelsAndValidation(unittest.TestCase):
    def test_extension_normalization_and_invalid_inputs(self):
        self.assertEqual(normalize_extension("JPG"), ".jpg")
        self.assertEqual(normalize_extension(".Pdf"), ".pdf")
        self.assertEqual(normalize_extension("*.tar.gz"), ".tar.gz")
        for bad in ("", "   ", ".", "a/b.txt", r"a\b.txt", "bad\x00.ext", "x" * 40, "*.<bad>"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                normalize_extension(bad)

    def test_custom_category_validation_blocks_windows_hazards(self):
        self.assertIsNone(validate_custom_category_name("Invoices"))
        self.assertIsNone(validate_custom_category_name("Tax 2026"))
        for bad in (
            "",
            "..",
            "a/b",
            r"a\b",
            "CON",
            "nul.txt",
            "COM1",
            "LPT9",
            "Trailing.",
            "Trailing ",
            "Bad:Name",
            "Bad*Name",
            "x" * 101,
        ):
            with self.subTest(bad=bad):
                self.assertIsNotNone(validate_custom_category_name(bad))
        # Default validate_category_name still restricts to CATEGORY_ORDER.
        self.assertIsNotNone(validate_category_name("Invoices"))
        self.assertIsNone(
            validate_category_name("Invoices", allowed_categories={"Invoices", *CATEGORY_ORDER})
        )

    def test_duplicate_extension_conflict_and_duplicate_id_rejected(self):
        r1 = RuleConfig(
            rule_id="r1",
            name="Log to Docs",
            action=RuleAction.INCLUDE,
            rule_type=RuleType.EXTENSION,
            pattern=".dat",
            target_category="Documents",
        )
        r2 = RuleConfig(
            rule_id="r2",
            name="Log to Archives",
            action=RuleAction.INCLUDE,
            rule_type=RuleType.EXTENSION,
            pattern="dat",
            target_category="Archives",
        )
        with self.assertRaises(ValueError):
            RulesConfig(rules=(r1, r2))

        r_dup_id = RuleConfig(
            rule_id="r1",
            name="Other",
            action=RuleAction.EXCLUDE,
            rule_type=RuleType.FILENAME_GLOB,
            pattern="*.tmp",
        )
        with self.assertRaises(ValueError):
            RulesConfig(rules=(r1, r_dup_id))

        # Disabled conflicting rule is allowed.
        r2_disabled = RuleConfig(
            rule_id="r2",
            name="Disabled",
            action=RuleAction.INCLUDE,
            rule_type=RuleType.EXTENSION,
            pattern=".dat",
            target_category="Archives",
            enabled=False,
        )
        cfg = RulesConfig(rules=(r1, r2_disabled))
        self.assertEqual(len(cfg.rules), 2)

    def test_size_bounds_and_hidden_helper(self):
        with self.assertRaises(ValueError):
            RuleConfig(
                rule_id="r_bad",
                name="Bad range",
                action=RuleAction.EXCLUDE,
                rule_type=RuleType.SIZE_RANGE,
                min_size_bytes=200,
                max_size_bytes=100,
            )
        with self.assertRaises(ValueError):
            RuleConfig(
                rule_id="r_empty",
                name="Empty range",
                action=RuleAction.EXCLUDE,
                rule_type=RuleType.SIZE_RANGE,
            )

        self.assertTrue(is_hidden_entry(".gitignore"))
        self.assertFalse(is_hidden_entry("notes.txt"))
        with patch("src.core.rules.os.name", "nt"):
            self.assertTrue(
                is_hidden_entry("visible.txt", SimpleNamespace(st_file_attributes=0x2))  # type: ignore[arg-type]
            )
            self.assertFalse(
                is_hidden_entry("visible.txt", SimpleNamespace(st_file_attributes=0x20))  # type: ignore[arg-type]
            )


class TestWP6B1RuleEvaluationAndPrecedence(unittest.TestCase):
    def test_default_compatibility_with_empty_rules(self):
        evaluator = compile_rules(RulesConfig())
        for fname in ("photo.JPG", "report.pdf", "backup.tar.gz", "clip.mp4", "noext", "x.zzz"):
            res = evaluator.evaluate(fname, size_bytes=10)
            self.assertEqual(res.outcome, "default_category")
            self.assertEqual(res.category, get_category(fname))
            self.assertFalse(res.is_excluded)
            self.assertFalse(res.is_conflict)
            self.assertTrue(res.reason)

    def test_exact_contains_glob_hidden_size_and_case_sensitivity(self):
        cfg = RulesConfig(
            custom_categories=("Invoices", "LargeMedia"),
            rules=(
                RuleConfig(
                    rule_id="r_exact",
                    name="Exact README",
                    action=RuleAction.INCLUDE,
                    rule_type=RuleType.FILENAME_EXACT,
                    pattern="README.md",
                    case_sensitive=True,
                    priority=10,
                    target_category="Documents",
                ),
                RuleConfig(
                    rule_id="r_contains",
                    name="Invoice Match",
                    action=RuleAction.INCLUDE,
                    rule_type=RuleType.FILENAME_CONTAINS,
                    pattern="invoice",
                    case_sensitive=False,
                    priority=20,
                    target_category="Invoices",
                ),
                RuleConfig(
                    rule_id="r_glob",
                    name="Exclude Temp",
                    action=RuleAction.EXCLUDE,
                    rule_type=RuleType.FILENAME_GLOB,
                    pattern="*.tmp",
                    priority=50,
                ),
                RuleConfig(
                    rule_id="r_hidden",
                    name="Exclude Hidden",
                    action=RuleAction.EXCLUDE,
                    rule_type=RuleType.HIDDEN_FILE,
                    priority=60,
                ),
                RuleConfig(
                    rule_id="r_size",
                    name="Large Files",
                    action=RuleAction.INCLUDE,
                    rule_type=RuleType.SIZE_RANGE,
                    min_size_bytes=100,
                    max_size_bytes=200,
                    priority=30,
                    target_category="LargeMedia",
                ),
            ),
        )
        ev = compile_rules(cfg)

        # Case-sensitive exact match
        self.assertEqual(ev.evaluate("README.md").matched_rule_id, "r_exact")
        self.assertIsNone(ev.evaluate("readme.md").matched_rule_id)

        # Contains match overrides default .pdf category
        inv = ev.evaluate("2026_INVOICE_01.pdf", size_bytes=50)
        self.assertEqual(inv.category, "Invoices")
        self.assertEqual(inv.outcome, "custom_include")

        # Exclusion always wins even over higher-priority include
        excl = ev.evaluate("invoice.tmp", size_bytes=150)
        self.assertTrue(excl.is_excluded)
        self.assertEqual(excl.matched_rule_id, "r_glob")

        # Hidden exclusion
        hid = ev.evaluate(".secret_invoice.pdf", is_hidden=True)
        self.assertTrue(hid.is_excluded)
        self.assertEqual(hid.matched_rule_id, "r_hidden")

        # Inclusive size boundaries
        self.assertEqual(ev.evaluate("a.bin", size_bytes=99).outcome, "default_category")
        self.assertEqual(ev.evaluate("a.bin", size_bytes=100).category, "LargeMedia")
        self.assertEqual(ev.evaluate("a.bin", size_bytes=200).category, "LargeMedia")
        self.assertEqual(ev.evaluate("a.bin", size_bytes=201).outcome, "default_category")
        self.assertEqual(ev.evaluate("a.bin", size_bytes=None).outcome, "default_category")

    def test_priority_disabled_and_conflicting_destination_detection(self):
        cfg = RulesConfig(
            custom_categories=("CatA", "CatB"),
            rules=(
                RuleConfig(
                    rule_id="r_a",
                    name="Rule A",
                    action=RuleAction.INCLUDE,
                    rule_type=RuleType.FILENAME_CONTAINS,
                    pattern="proj",
                    priority=20,
                    target_category="CatA",
                ),
                RuleConfig(
                    rule_id="r_b",
                    name="Rule B",
                    action=RuleAction.INCLUDE,
                    rule_type=RuleType.FILENAME_GLOB,
                    pattern="proj_*.txt",
                    priority=20,
                    target_category="CatB",
                ),
                RuleConfig(
                    rule_id="r_disabled",
                    name="Higher Disabled",
                    action=RuleAction.EXCLUDE,
                    rule_type=RuleType.FILENAME_CONTAINS,
                    pattern="proj",
                    priority=1,
                    enabled=False,
                ),
            ),
        )
        ev = compile_rules(cfg)
        conflict = ev.evaluate("proj_notes.txt")
        self.assertTrue(conflict.is_conflict)
        self.assertEqual(conflict.outcome, "conflict")
        self.assertIn("Conflicting custom rules", conflict.reason)

        # Lower-priority integer wins deterministically without conflict.
        cfg_resolved = RulesConfig(
            custom_categories=("CatA", "CatB"),
            rules=(
                cfg.rules[0],
                RuleConfig(
                    rule_id="r_b",
                    name="Rule B",
                    action=RuleAction.INCLUDE,
                    rule_type=RuleType.FILENAME_GLOB,
                    pattern="proj_*.txt",
                    priority=10,
                    target_category="CatB",
                ),
            ),
        )
        self.assertEqual(compile_rules(cfg_resolved).evaluate("proj_notes.txt").category, "CatB")

    def test_10000_file_evaluation_performance(self):
        rules = (
            RuleConfig(
                rule_id="ex1",
                name="Tmp",
                action=RuleAction.EXCLUDE,
                rule_type=RuleType.FILENAME_GLOB,
                pattern="*.tmp",
                priority=10,
            ),
            RuleConfig(
                rule_id="ex2",
                name="Part",
                action=RuleAction.EXCLUDE,
                rule_type=RuleType.FILENAME_GLOB,
                pattern="*.part",
                priority=10,
            ),
            RuleConfig(
                rule_id="inc1",
                name="Invoices",
                action=RuleAction.INCLUDE,
                rule_type=RuleType.FILENAME_CONTAINS,
                pattern="invoice",
                priority=20,
                target_category="Invoices",
            ),
            RuleConfig(
                rule_id="inc2",
                name="WebP",
                action=RuleAction.INCLUDE,
                rule_type=RuleType.EXTENSION,
                pattern=".xyz",
                priority=30,
                target_category="Documents",
            ),
        )
        ev = compile_rules(RulesConfig(custom_categories=("Invoices",), rules=rules))
        filenames = [f"file_{i}.{'tmp' if i % 10 == 0 else 'pdf'}" for i in range(10_000)]

        start = time.perf_counter()
        excluded = 0
        for i, name in enumerate(filenames):
            if ev.evaluate(name, size_bytes=i * 10).is_excluded:
                excluded += 1
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        self.assertEqual(excluded, 1000)
        # Generous bound so slow CI runners never flake.
        self.assertLess(elapsed_ms, 5000.0, f"10k evaluation took {elapsed_ms:.1f}ms")


class TestWP6B1PersistenceAndPipeline(unittest.TestCase):
    def test_atomic_persistence_reload_corruption_and_unknown_schema(self):
        with tempfile.TemporaryDirectory() as data_dir:
            svc = RulesService(base_dir=data_dir)
            svc.load()
            self.assertEqual(svc.current.rules, ())
            self.assertTrue(svc.path.name == "rules.json")
            self.assertEqual(svc.path.parent.name, "rules")

            svc.add_custom_category("Invoices")
            rule = RuleConfig(
                rule_id="r_inv",
                name="Invoices Rule",
                action=RuleAction.INCLUDE,
                rule_type=RuleType.FILENAME_CONTAINS,
                pattern="inv_",
                priority=15,
                target_category="Invoices",
            )
            svc.add_rule(rule)
            _cfg, added = svc.add_default_temp_exclusions()
            self.assertEqual(added, len(DEFAULT_TEMP_EXCLUSION_PATTERNS))
            _cfg, added_again = svc.add_default_temp_exclusions()
            self.assertEqual(added_again, 0)

            # In-use custom category cannot be removed.
            with self.assertRaises(ValueError):
                svc.remove_custom_category("Invoices")

            # Reload from fresh service instance.
            svc2 = RulesService(base_dir=data_dir)
            loaded = svc2.load()
            self.assertEqual(loaded.custom_categories, ("Invoices",))
            self.assertEqual(len(loaded.rules), 1 + len(DEFAULT_TEMP_EXCLUSION_PATTERNS))

            # Corrupt file is quarantined and replaced in memory with safe defaults.
            raw_bad = b"{corrupt-rules-json"
            svc.path.write_bytes(raw_bad)
            svc3 = RulesService(base_dir=data_dir)
            recovered = svc3.load()
            self.assertEqual(recovered.rules, ())
            self.assertTrue(svc3.last_load_result.recovered_from_corruption)
            assert svc3.last_load_result.backup_path is not None
            self.assertEqual(svc3.last_load_result.backup_path.read_bytes(), raw_bad)

            # Unsupported future schema raises without altering the file.
            future_payload = json.dumps(
                {"schema_version": RULES_SCHEMA_VERSION + 99, "data": {}}
            ).encode("utf-8")
            svc.path.write_bytes(future_payload)
            svc4 = RulesService(base_dir=data_dir)
            with self.assertRaises(UnsupportedSchemaVersionError):
                svc4.load()
            self.assertEqual(svc.path.read_bytes(), future_payload)

    def test_preview_dry_run_execute_undo_and_tamper_rejection(self):
        with tempfile.TemporaryDirectory() as data_dir, tempfile.TemporaryDirectory() as work_dir:
            work = Path(work_dir)
            inv = _create_file(work, "inv_2026.pdf", "INV")
            tmp_file = _create_file(work, "download.tmp", "TMP")
            photo = _create_file(work, "pic.jpg", "IMG")
            conflict_file = _create_file(work, "both_match.txt", "TIE")

            rules_svc = RulesService(base_dir=data_dir)
            rules_svc.add_custom_category("Invoices")
            rules_svc.add_custom_category("AltA")
            rules_svc.add_custom_category("AltB")
            rules_svc.add_rule(
                RuleConfig(
                    rule_id="r_inv",
                    name="Invoices",
                    action=RuleAction.INCLUDE,
                    rule_type=RuleType.FILENAME_CONTAINS,
                    pattern="inv_",
                    priority=10,
                    target_category="Invoices",
                )
            )
            rules_svc.add_rule(
                RuleConfig(
                    rule_id="r_tmp",
                    name="Exclude tmp",
                    action=RuleAction.EXCLUDE,
                    rule_type=RuleType.FILENAME_GLOB,
                    pattern="*.tmp",
                    priority=5,
                )
            )
            rules_svc.add_rule(
                RuleConfig(
                    rule_id="r_c1",
                    name="Tie A",
                    action=RuleAction.INCLUDE,
                    rule_type=RuleType.FILENAME_CONTAINS,
                    pattern="both_",
                    priority=20,
                    target_category="AltA",
                )
            )
            rules_svc.add_rule(
                RuleConfig(
                    rule_id="r_c2",
                    name="Tie B",
                    action=RuleAction.INCLUDE,
                    rule_type=RuleType.FILENAME_GLOB,
                    pattern="*_match.txt",
                    priority=20,
                    target_category="AltB",
                )
            )

            history_svc = HistoryService(base_dir=data_dir)
            org_svc = OrganizerService(history_service=history_svc, rules_service=rules_svc)

            # Dry Run changes nothing on disk and records no history.
            dry = org_svc.dry_run(work)
            self.assertFalse(dry.executed)
            self.assertEqual(dry.would_move_count, 2)  # inv_2026.pdf & pic.jpg
            self.assertEqual(dry.skipped_count, 2)  # download.tmp & both_match.txt
            self.assertFalse((work / "Invoices").exists())
            self.assertEqual(history_svc.load_operations(), ())

            # Preview rows carry clear rule explanations.
            rows_by_name = {r.source_name: r for r in format_plan_rows(dry.plan)}
            self.assertIn("Invoices", rows_by_name["inv_2026.pdf"].detail)
            self.assertIn("Excluded", rows_by_name["download.tmp"].detail)
            self.assertIn("Conflicting", rows_by_name["both_match.txt"].detail)
            self.assertIn("Default", rows_by_name["pic.jpg"].detail)

            # Tampered category not present in plan.allowed_categories is rejected by execute_plan.
            tampered_entry = PlanEntry(
                source=photo,
                destination=work / "Evil" / "pic.jpg",
                category="Evil",
                status=PlanStatus.READY,
                source_identity=SourceIdentity(dev=1, ino=1, size_bytes=3, mtime_ns=0),
            )
            tampered_plan = OrganizationPlan(
                root=work,
                scanned_files=(FileItem(path=photo, name="pic.jpg", category="Evil"),),
                entries=(tampered_entry,),
                allowed_categories=("Documents", "Images"),
            )
            with self.assertRaises(OSError):
                execute_plan(tampered_plan)

            # Execute real plan!
            moved = org_svc.execute_plan(dry.plan)
            self.assertEqual(len(moved), 2)
            self.assertEqual((work / "Invoices" / "inv_2026.pdf").read_text("utf-8"), "INV")
            self.assertEqual((work / "Images" / "pic.jpg").read_text("utf-8"), "IMG")
            self.assertTrue(tmp_file.exists())
            self.assertTrue(conflict_file.exists())

            # Persistent Windows Undo restores custom-category move cleanly.
            op_id = org_svc.last_operation_id
            assert op_id is not None
            undo_res = org_svc.undo_operation(op_id)
            self.assertEqual(undo_res.undo_status, UndoStatus.UNDONE)
            self.assertEqual(inv.read_text("utf-8"), "INV")
            self.assertEqual(photo.read_text("utf-8"), "IMG")

    def test_cancel_during_custom_rule_execution_rolls_back(self):
        with tempfile.TemporaryDirectory() as data_dir, tempfile.TemporaryDirectory() as work_dir:
            work = Path(work_dir)
            f1 = _create_file(work, "inv_1.txt", "1")
            f2 = _create_file(work, "inv_2.txt", "2")
            rules_svc = RulesService(base_dir=data_dir)
            rules_svc.add_custom_category("Invoices")
            rules_svc.add_rule(
                RuleConfig(
                    rule_id="r1",
                    name="Inv",
                    action=RuleAction.INCLUDE,
                    rule_type=RuleType.FILENAME_CONTAINS,
                    pattern="inv_",
                    target_category="Invoices",
                )
            )
            plan = create_organization_plan(work, rule_set=rules_svc.compile_rules())
            cancel = threading.Event()

            def on_progress(ev):
                if ev.status == "moved":
                    cancel.set()

            with self.assertRaises(OperationCancelledError) as ctx:
                execute_plan(plan, cancel_event=cancel, progress_callback=on_progress)
            self.assertEqual(len(ctx.exception.unrestored_files), 0)
            self.assertTrue(f1.exists())
            self.assertTrue(f2.exists())


class TestWP6B1RulesGui(unittest.TestCase):
    def test_rules_view_and_editor_dialog_round_trip(self):
        with tempfile.TemporaryDirectory() as data_dir:
            try:
                root = tk.Tk()
            except tk.TclError as error:
                self.skipTest(f"Tk display unavailable: {error}")
            root.withdraw()
            ctx = build_startup_context(base_dir=data_dir)
            app = FileOrganizerV2App(root, ctx)
            try:
                assert app.rules_service is not None
                app.show_view("rules")
                self.assertEqual(app.rules_view.custom_tree.get_children(), ())

                # Add temp exclusions through app controller.
                app.add_temp_exclusions()
                self.assertEqual(
                    len(app.rules_view.custom_tree.get_children()),
                    len(DEFAULT_TEMP_EXCLUSION_PATTERNS),
                )

                # Toggle first rule off and verify persistence + UI update.
                first_id = app.rules_view.custom_tree.get_children()[0]
                app.toggle_rule(first_id)
                reloaded = RulesService(base_dir=data_dir).load()
                toggled = next(r for r in reloaded.rules if r.rule_id == first_id)
                self.assertFalse(toggled.enabled)

                # Adjust priority.
                old_pri = toggled.priority
                app.adjust_rule_priority(first_id, 20)
                reloaded2 = RulesService(base_dir=data_dir).load()
                self.assertEqual(
                    next(r for r in reloaded2.rules if r.rule_id == first_id).priority,
                    old_pri + 20,
                )

                # RuleEditorDialog validation & build.
                dlg = RuleEditorDialog(
                    root,
                    LIGHT_PALETTE,
                    categories=("Documents", "Images"),
                )
                dlg.name_var.set("My Rule")
                dlg.action_var.set(RuleAction.INCLUDE.value)
                dlg.type_var.set(RuleType.EXTENSION.value)
                dlg.pattern_var.set("md")
                dlg.category_var.set("Documents")
                dlg.min_size_var.set("2")
                dlg.min_unit_var.set("KB")
                built = dlg.build_rule()
                self.assertEqual(built.pattern, ".md")
                self.assertEqual(built.min_size_bytes, 2048)
                dlg.destroy()

                # CustomCategoriesDialog renders cleanly in Dark theme.
                cdlg = CustomCategoriesDialog(
                    root,
                    DARK_PALETTE,
                    custom_categories=("Invoices",),
                    on_add=lambda _n: None,
                    on_remove=lambda _n: None,
                )
                self.assertEqual(cdlg.listbox.size(), 1)
                cdlg.destroy()

                # Delete rule through controller.
                app.delete_rule(first_id)
                self.assertFalse(app.rules_view.custom_tree.exists(first_id))

                # Blocked state disables all mutating buttons.
                app.rules_view.show_blocked("Unsupported schema version")
                self.assertEqual(str(app.rules_view.add_button.cget("state")), "disabled")
                self.assertEqual(
                    str(app.rules_view.temp_exclusions_button.cget("state")), "disabled"
                )
                self.assertEqual(str(app.rules_view.categories_button.cget("state")), "disabled")

                # Viewmodel formatter check.
                rows = format_custom_rules_rows(
                    (
                        RuleConfig(
                            rule_id=generate_rule_id(),
                            name="X",
                            action=RuleAction.INCLUDE,
                            rule_type=RuleType.EXTENSION,
                            pattern=".abc",
                            target_category="Documents",
                        ),
                    )
                )
                self.assertEqual(rows[0].condition_display, "ext == .abc")
            finally:
                if app._active_worker is not None:
                    app._active_worker.join(timeout=3.0)
                if app._poll_job is not None:
                    with contextlib.suppress(tk.TclError):
                        root.after_cancel(app._poll_job)
                root.destroy()
                _close_logger(ctx.logger)
