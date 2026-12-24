"""Targeted regression tests for WP6-B1-C2 rules engine corrections."""

from __future__ import annotations

import contextlib
import logging
import tempfile
import tkinter as tk
import unicodedata
import unittest
from pathlib import Path

from src.core.planner import create_organization_plan
from src.core.rules import (
    RuleAction,
    RuleConfig,
    RulesConfig,
    RuleType,
    compile_rules,
    compute_rules_fingerprint,
    normalize_extension,
    validate_custom_category_name,
)
from src.presentation import FileOrganizerV2App, build_startup_context
from src.services import (
    HistoryService,
    OrganizerService,
    RulesService,
    StalePlanError,
)


def _close_logger(logger: logging.Logger) -> None:
    for handler in list(logger.handlers):
        handler.close()
        logger.removeHandler(handler)


class TestWP6B1C2FingerprintAndStalePlan(unittest.TestCase):
    def test_fingerprint_is_deterministic_across_ordering_and_sensitive_to_every_field(self):
        r1 = RuleConfig(
            rule_id="r1",
            name="Rule One",
            action=RuleAction.INCLUDE,
            rule_type=RuleType.EXTENSION,
            pattern=".abc",
            target_category="Alpha",
            priority=10,
            description="first",
        )
        r2 = RuleConfig(
            rule_id="r2",
            name="Rule Two",
            action=RuleAction.EXCLUDE,
            rule_type=RuleType.FILENAME_GLOB,
            pattern="*.tmp",
            priority=20,
            description="second",
        )
        cfg_a = RulesConfig(custom_categories=("Beta", "Alpha"), rules=(r1, r2))
        cfg_b = RulesConfig(custom_categories=("Alpha", "Beta"), rules=(r2, r1))
        self.assertEqual(compute_rules_fingerprint(cfg_a), compute_rules_fingerprint(cfg_b))

        # Changing any field changes the fingerprint.
        r1_desc = RuleConfig(
            **{
                **r1.to_dict(),
                "description": "changed",
                "action": r1.action,
                "rule_type": r1.rule_type,
            }
        )
        cfg_c = RulesConfig(custom_categories=("Alpha", "Beta"), rules=(r1_desc, r2))
        self.assertNotEqual(compute_rules_fingerprint(cfg_a), compute_rules_fingerprint(cfg_c))

        r1_disabled = RuleConfig(
            **{**r1.to_dict(), "enabled": False, "action": r1.action, "rule_type": r1.rule_type}
        )
        cfg_d = RulesConfig(custom_categories=("Alpha", "Beta"), rules=(r1_disabled, r2))
        self.assertNotEqual(compute_rules_fingerprint(cfg_a), compute_rules_fingerprint(cfg_d))

    def test_stale_plan_rejected_for_all_rule_mutations_with_zero_disk_or_history_changes(self):
        mutations = (
            "add_rule",
            "edit_rule",
            "disable_rule",
            "delete_rule",
            "remove_category",
        )
        for mutation in mutations:
            with (
                self.subTest(mutation=mutation),
                tempfile.TemporaryDirectory() as data_dir,
                tempfile.TemporaryDirectory() as work_dir,
            ):
                work = Path(work_dir)
                src = work / "inv_1.pdf"
                src.write_text("INV", encoding="utf-8")

                rules_svc = RulesService(base_dir=data_dir)
                rules_svc.add_custom_category("Invoices")
                rules_svc.add_custom_category("UnusedCat")
                rule = RuleConfig(
                    rule_id="r_inv",
                    name="Invoices",
                    action=RuleAction.INCLUDE,
                    rule_type=RuleType.FILENAME_CONTAINS,
                    pattern="inv_",
                    priority=10,
                    target_category="Invoices",
                )
                rules_svc.add_rule(rule)
                hist = HistoryService(base_dir=data_dir)
                org = OrganizerService(history_service=hist, rules_service=rules_svc)

                stale_plan = org.create_plan(work)
                self.assertIsNotNone(stale_plan.rules_fingerprint)

                if mutation == "add_rule":
                    rules_svc.add_rule(
                        RuleConfig(
                            rule_id="r_new",
                            name="New Exclusion",
                            action=RuleAction.EXCLUDE,
                            rule_type=RuleType.FILENAME_GLOB,
                            pattern="*.tmp",
                        )
                    )
                elif mutation == "edit_rule":
                    rules_svc.update_rule(
                        RuleConfig(
                            rule_id="r_inv",
                            name="Invoices Edited",
                            action=RuleAction.INCLUDE,
                            rule_type=RuleType.FILENAME_CONTAINS,
                            pattern="inv_",
                            priority=15,
                            target_category="Invoices",
                        )
                    )
                elif mutation == "disable_rule":
                    rules_svc.set_rule_enabled("r_inv", False)
                elif mutation == "delete_rule":
                    rules_svc.delete_rule("r_inv")
                elif mutation == "remove_category":
                    rules_svc.remove_custom_category("UnusedCat")

                with self.assertRaises(StalePlanError) as err_ctx:
                    org.execute_plan(stale_plan)
                self.assertEqual(
                    err_ctx.exception.expected_fingerprint, stale_plan.rules_fingerprint
                )
                self.assertEqual(err_ctx.exception.current_fingerprint, rules_svc.fingerprint())

                # Zero filesystem or history/journal mutation.
                self.assertTrue(src.exists())
                self.assertFalse((work / "Invoices").exists())
                self.assertEqual(hist.load_operations(), ())
                self.assertFalse(hist.journal_path.exists())

    def test_legacy_plan_without_fingerprint_still_executes(self):
        with tempfile.TemporaryDirectory() as data_dir, tempfile.TemporaryDirectory() as work_dir:
            work = Path(work_dir)
            src = work / "report.pdf"
            src.write_text("PDF", encoding="utf-8")

            legacy_plan = create_organization_plan(work, rule_set=None)
            self.assertIsNone(legacy_plan.rules_fingerprint)

            rules_svc = RulesService(base_dir=data_dir)
            rules_svc.add_rule(
                RuleConfig(
                    rule_id="r1",
                    name="Ignore PDF",
                    action=RuleAction.EXCLUDE,
                    rule_type=RuleType.EXTENSION,
                    pattern=".pdf",
                )
            )
            org = OrganizerService(rules_service=rules_svc)
            moved = org.execute_plan(legacy_plan)
            self.assertEqual(len(moved), 1)
            self.assertTrue((work / "Documents" / "report.pdf").exists())

    def test_gui_after_rules_changed_clears_current_plan_immediately(self):
        with tempfile.TemporaryDirectory() as data_dir, tempfile.TemporaryDirectory() as work_dir:
            work = Path(work_dir)
            (work / "doc.pdf").write_text("PDF", encoding="utf-8")
            try:
                root = tk.Tk()
            except tk.TclError as error:
                self.skipTest(f"Tk display unavailable: {error}")
            root.withdraw()
            ctx = build_startup_context(base_dir=data_dir)
            app = FileOrganizerV2App(root, ctx)
            try:
                app.selected_folder = str(work)
                app.current_plan = app.organizer_service.create_plan(work)
                # Prevent background preview from running so we observe immediate invalidation.
                app._active_op = "Dummy"
                app._after_rules_changed("Updated.")
                self.assertIsNone(app.current_plan)
                app._active_op = None
            finally:
                if app._active_worker is not None:
                    app._active_worker.join(timeout=3.0)
                if app._poll_job is not None:
                    with contextlib.suppress(tk.TclError):
                        root.after_cancel(app._poll_job)
                root.destroy()
                _close_logger(ctx.logger)


class TestWP6B1C2ExtensionsUnicodeAndReservedNames(unittest.TestCase):
    def test_case_sensitive_extension_matching_and_compound_extensions(self):
        cfg = RulesConfig(
            custom_categories=("UpperPhotos", "LowerPhotos", "UpperTar"),
            rules=(
                RuleConfig(
                    rule_id="r_up",
                    name="Upper JPG",
                    action=RuleAction.INCLUDE,
                    rule_type=RuleType.EXTENSION,
                    pattern=".JPG",
                    case_sensitive=True,
                    priority=10,
                    target_category="UpperPhotos",
                ),
                RuleConfig(
                    rule_id="r_lo",
                    name="Lower jpg",
                    action=RuleAction.INCLUDE,
                    rule_type=RuleType.EXTENSION,
                    pattern=".jpg",
                    case_sensitive=True,
                    priority=10,
                    target_category="LowerPhotos",
                ),
                RuleConfig(
                    rule_id="r_tar_up",
                    name="Upper TAR.GZ",
                    action=RuleAction.INCLUDE,
                    rule_type=RuleType.EXTENSION,
                    pattern=".TAR.GZ",
                    case_sensitive=True,
                    priority=10,
                    target_category="UpperTar",
                ),
                RuleConfig(
                    rule_id="r_ci",
                    name="CI PDF",
                    action=RuleAction.INCLUDE,
                    rule_type=RuleType.EXTENSION,
                    pattern=".PDF",
                    case_sensitive=False,
                    priority=20,
                    target_category="Documents",
                ),
            ),
        )
        ev = compile_rules(cfg)
        self.assertEqual(ev.evaluate("a.JPG").category, "UpperPhotos")
        self.assertEqual(ev.evaluate("a.jpg").category, "LowerPhotos")
        # Mixed case matches neither case-sensitive rule -> built-in default Images.
        mixed = ev.evaluate("a.Jpg")
        self.assertEqual(mixed.outcome, "default_category")
        self.assertEqual(mixed.category, "Images")
        # Compound extension case sensitivity
        self.assertEqual(ev.evaluate("b.TAR.GZ").category, "UpperTar")
        self.assertEqual(ev.evaluate("b.tar.gz").outcome, "default_category")
        self.assertEqual(ev.evaluate("b.tar.gz").category, "Archives")
        # Case-insensitive rule matches both cases.
        self.assertEqual(ev.evaluate("c.pdf").matched_rule_id, "r_ci")
        self.assertEqual(ev.evaluate("c.PDF").matched_rule_id, "r_ci")

    def test_unicode_nfc_normalization_and_round_trip(self):
        nfc = unicodedata.normalize("NFC", "Café")
        nfd = unicodedata.normalize("NFD", "Café")
        self.assertNotEqual(nfc, nfd)

        # Canonical duplicates rejected.
        with self.assertRaises(ValueError):
            RulesConfig(custom_categories=(nfc, nfd))
        with self.assertRaises(ValueError):
            RulesConfig(custom_categories=(nfc, nfd.upper()))

        # Stored category and target_category are normalized to NFC.
        cfg = RulesConfig(
            custom_categories=(nfd,),
            rules=(
                RuleConfig(
                    rule_id="r_cafe",
                    name="Cafe",
                    action=RuleAction.INCLUDE,
                    rule_type=RuleType.EXTENSION,
                    pattern=".caf",
                    target_category=nfd,
                ),
            ),
        )
        self.assertEqual(cfg.custom_categories, (nfc,))
        self.assertEqual(cfg.rules[0].target_category, nfc)

        # Built-in case-insensitive collision still rejected.
        with self.assertRaises(ValueError):
            RulesConfig(custom_categories=("documents",))

        with tempfile.TemporaryDirectory() as data_dir:
            svc = RulesService(base_dir=data_dir)
            svc.save(cfg)
            loaded = RulesService(base_dir=data_dir).load()
            self.assertEqual(loaded.custom_categories, (nfc,))
            self.assertEqual(loaded.rules[0].target_category, nfc)

    def test_malformed_extensions_rejected_and_valid_preserved(self):
        self.assertEqual(normalize_extension(".pdf"), ".pdf")
        self.assertEqual(normalize_extension("pdf"), ".pdf")
        self.assertEqual(normalize_extension(".tar.gz"), ".tar.gz")
        self.assertEqual(normalize_extension(".JPG", case_sensitive=True), ".JPG")
        for bad in ("..txt", "...", ".txt.", "a..b", ".a..b"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                normalize_extension(bad)

    def test_windows_reserved_names_include_superscripts_not_com0_lpt0(self):
        for reserved in (
            "CON",
            "CON.txt",
            "PRN",
            "AUX",
            "NUL",
            "COM1",
            "COM9",
            "LPT1",
            "LPT9",
            "COM\u00b9",
            "COM\u00b2",
            "COM\u00b3",
            "LPT\u00b9",
            "LPT\u00b2",
            "LPT\u00b3",
            "com\u00b9.txt",
            "lpt\u00b3.dat",
        ):
            with self.subTest(reserved=reserved):
                self.assertIsNotNone(validate_custom_category_name(reserved))

        # COM0 and LPT0 are not reserved per Microsoft Learn.
        self.assertIsNone(validate_custom_category_name("COM0"))
        self.assertIsNone(validate_custom_category_name("LPT0"))

    def test_category_whitespace_rejected_without_silent_stripping(self):
        for bad in (" Invoices", "Invoices ", "  Invoices  "):
            with self.subTest(bad=bad):
                self.assertIsNotNone(validate_custom_category_name(bad))
                with self.assertRaises(ValueError):
                    RulesConfig(custom_categories=(bad,))
                with self.assertRaises(ValueError):
                    RuleConfig(
                        rule_id="r_ws",
                        name="WS",
                        action=RuleAction.INCLUDE,
                        rule_type=RuleType.EXTENSION,
                        pattern=".abc",
                        target_category=bad,
                    )
