"""Final acceptance regression tests: WCAG AA contrast, version parity, Dashboard keyboard & KPIs."""

from __future__ import annotations

import contextlib
import tempfile
import tkinter as tk
import tomllib
import unittest
from pathlib import Path

from src.presentation.app import FileOrganizerV2App, build_startup_context
from src.presentation.theme import DARK_PALETTE, LIGHT_PALETTE
from src.presentation.views.dashboard_view import DashboardStats, RecentActivityItem
from src.version import __version__


def _channel(c: float) -> float:
    return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4


def _contrast_ratio(fg: str, bg: str) -> float:
    def _lum(hex_color: str) -> float:
        raw = hex_color.lstrip("#")
        return (
            0.2126 * _channel(int(raw[0:2], 16) / 255.0)
            + 0.7152 * _channel(int(raw[2:4], 16) / 255.0)
            + 0.0722 * _channel(int(raw[4:6], 16) / 255.0)
        )

    la, lb = _lum(fg), _lum(bg)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


class TestReleaseMetadataAndContrast(unittest.TestCase):
    """Ensure version metadata stays synchronized and active theme text meets WCAG 2.2 AA."""

    def test_version_parity_across_source_pyproject_and_pe_info(self) -> None:
        pyproject = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))
        self.assertEqual(pyproject["project"]["version"], __version__)
        vi_text = Path("packaging/version_info.txt").read_text(encoding="utf-8")
        self.assertIn(f'StringStruct("FileVersion", "{__version__}")', vi_text)
        self.assertIn(f'StringStruct("ProductVersion", "{__version__}")', vi_text)
        installer_text = Path("packaging/installer.iss").read_text(encoding="utf-8")
        self.assertIn(f'#define AppVersion "{__version__}"', installer_text)
        installer_active = "\n".join(
            line for line in installer_text.splitlines() if not line.lstrip().startswith(";")
        )
        self.assertNotIn("[UninstallDelete]", installer_active)

    def test_active_normal_text_contrast_meets_wcag_aa(self) -> None:
        active_pairs = (
            ("text", "bg"),
            ("text", "surface"),
            ("text", "surface_alt"),
            ("text_secondary", "surface"),
            ("text_secondary", "surface_alt"),
            ("text_muted", "surface"),
            ("text_muted", "surface_alt"),
            ("text_secondary", "sidebar_bg"),
            ("text_muted", "sidebar_bg"),
            ("accent", "surface"),
            ("accent", "sidebar_active"),
            ("accent", "accent_soft"),
            ("accent_text", "accent"),
            ("accent_text", "success"),
            ("success", "surface"),
            ("success", "success_bg"),
            ("warning", "surface"),
            ("warning", "warning_bg"),
            ("error", "surface"),
            ("error", "error_bg"),
            ("text", "info_bg"),
            ("text", "success_bg"),
            ("text", "warning_bg"),
            ("text", "error_bg"),
            ("tooltip_fg", "tooltip_bg"),
            ("tree_select_fg", "tree_select_bg"),
        )
        for palette in (LIGHT_PALETTE, DARK_PALETTE):
            for fg, bg in active_pairs:
                ratio = _contrast_ratio(getattr(palette, fg), getattr(palette, bg))
                self.assertGreaterEqual(
                    ratio,
                    4.5,
                    f"{palette.name} {fg}/{bg} contrast {ratio:.2f}:1 below WCAG AA 4.5:1",
                )


class TestDashboardAndRulesPolish(unittest.TestCase):
    """Verify Dashboard keyboard navigation, honest quarantine caption, and Rules footer."""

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

    def test_dashboard_cards_tiles_rows_are_keyboard_focusable_and_quarantine_label_accurate(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as data_dir:
            root, ctx, app = self._create_tk_app(data_dir)
            try:
                dv = app.dashboard_view
                self.assertEqual(str(dv.kpi_organized.cget("takefocus")), "1")
                self.assertEqual(str(dv.kpi_duplicates.cget("takefocus")), "1")
                for tile, *_rest in dv._feature_tiles:
                    self.assertEqual(str(tile.cget("takefocus")), "1")
                for chip in dv._cl_items_frame.winfo_children():
                    self.assertEqual(str(chip.cget("takefocus")), "1")

                # Quarantine KPI distinguishes quarantined bytes from reclaimed disk space.
                dv.update_stats(
                    DashboardStats(
                        quarantined_bytes=4096,
                        operations_count=1,
                        recent_activities=(
                            RecentActivityItem(
                                operation_id="q-1",
                                kind_label="Quarantine",
                                folder_name="Demo",
                                timestamp="2026-12-30T00:00:00+00:00",
                                file_count=1,
                                status_label="Undo Ready",
                            ),
                        ),
                    )
                )
                self.assertEqual(dv.kpi_space._label_var.get(), "Quarantined (logical)")
                self.assertEqual(dv.kpi_space._hint_var.get(), "Moved to quarantine")
                recent_rows = dv._recent_body.winfo_children()
                self.assertEqual(len(recent_rows), 1)
                self.assertEqual(str(recent_rows[0].cget("takefocus")), "1")

                # Duplicate scan result restores "Space reclaimable" caption.
                dv.update_stats(DashboardStats(duplicates_identified=2, reclaimable_bytes=2048))
                self.assertEqual(dv.kpi_space._label_var.get(), "Space reclaimable")

                # Rules Built-in tab footer reflects v3 shortcuts (Ctrl+1–9, F1).
                shortcuts_text = str(
                    app.rules_view._shortcuts_card.body.winfo_children()[0].cget("text")
                )
                self.assertIn("Ctrl+1–9", shortcuts_text)
                self.assertIn("F1", shortcuts_text)
                self.assertNotIn("Ctrl+1–5", shortcuts_text)
            finally:
                self._teardown_app(root, ctx, app)


if __name__ == "__main__":
    unittest.main()
