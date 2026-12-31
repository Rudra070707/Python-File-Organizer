---
name: pfo-tkinter-ui-ux
description: Guide Tkinter and ttk desktop UI/UX, theming, typography, keyboard navigation, accessibility, reduced motion, animation lifecycle, and worker-thread safety for Python File Organizer. Use only when reading, reviewing, or modifying src/presentation/ views, widgets, dialogs, theme.py, motion.py, icons.py, or GUI tests.
---

# PFO Tkinter UI/UX

Preserve Python File Organizer's existing Tkinter/ttk `8.6` architecture, zero-dependency policy, and v3 visual system.

## Use this skill when
- Modifying or reviewing `src/presentation/app.py`, `theme.py`, `motion.py`, `icons.py`, `widgets.py`, `dialogs.py`, `viewmodels.py`, `help_content.py`, or `src/presentation/views/*.py`.
- Auditing Light/Dark/System themes, keyboard shortcuts, focus order, reduced motion, empty/error states, or GUI regressions.

## Do not use this skill when
- Working on pure filesystem logic in `src/core/`, PyInstaller specs, or CLI/PowerShell diagnostics.

## Architecture & UX Checklist

1. **Main-thread rule:** Never touch Tkinter widgets from worker threads. Push progress/results over `queue.Queue` and consume via cancellable `root.after()` polling.
2. **Design tokens only:** Use `ThemePalette` fields from `src/presentation/theme.py` (`LIGHT_PALETTE`, `DARK_PALETTE`, `detect_system_theme`, `resolve_palette`). Do not hardcode hex colors inside views unless derived from a token. Verify active normal-text contrast >= 4.5:1 (WCAG 2.2 AA) in both themes.
3. **Typography & layout:** Use `get_ui_font()` / `get_mono_font()`, respect `enable_windows_dpi_awareness()`, avoid clipped labels at smaller window sizes, and use responsive `grid` weights rather than brittle pixel positioning.
4. **Animations & cleanup:** Route transitions/tooltips/toasts through `AnimationManager` (`src/presentation/motion.py`). Cancel scheduled `after()` IDs on view teardown/window close (`dispose()`); honor `reduced_motion` with instant single-frame fallback. Zero animation threads.
5. **Keyboard & accessibility:** Keep `Tab` / `Shift+Tab` focus order logical, preserve visible focus indicators, and keep v3 shortcuts accurate (`Ctrl+1` Dashboard, `Ctrl+2` Organize, `Ctrl+3` Duplicates, `Ctrl+4` Analytics, `Ctrl+5` History, `Ctrl+6` Profiles, `Ctrl+7` Rules, `Ctrl+8` Help, `Ctrl+9` Settings, `F1` Context Help, `Ctrl+O`, `Ctrl+R`, `Ctrl+D`).
6. **Workflow clarity & honesty:** Provide clear empty states, disabled-action explanations (e.g., why Quarantine is disabled in multi-folder/recursive mode), actionable error messages without raw stack traces, and accurate recovery/partial-scan banners.
7. **Beginner-friendly defaults:** Dry Run must remain easy to reach and strictly non-mutating. Duplicate Finder starts with zero rows selected.
8. **GUI regression checks:** Preserve existing `tests/test_gui.py`, `tests/test_wp4_presentation.py`, and `tests/test_v3_ui_redesign.py` contracts. Isolate `LOCALAPPDATA` to temp dirs during visual/UIA checks.

## Verification

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_gui.py tests\test_wp4_presentation.py tests\test_v3_ui_redesign.py -ra
```

Note Tkinter 8.6 exposes limited native Windows UIA `AutomationId` metadata; report UIA widget-discovery limitations honestly rather than assuming web-ARIA parity.
