
# Changelog

All notable changes to this project are documented in this file.

The project follows a simple version-based release history.

---

## [1.0.0] - 2026-08-20

### Added

* Desktop graphical interface built with Python and Tkinter
* Folder selection and browsing
* File preview before organization
* Automatic file categorization based on file extensions
* Images category
* Documents category
* Videos category
* Music category
* Archives category
* Programs category
* Others category for unsupported or unknown file types
* Safe duplicate filename handling
* Automatic unique filename generation
* File organization functionality
* Undo for the most recent organization operation
* Rollback protection for organization failures
* Clear/reset functionality
* Keyboard shortcuts
* Organization statistics and status information
* Automated test suite using pytest
* Windows standalone executable built with PyInstaller
* Windows ZIP release package
* Project screenshots and documentation

### Safety

* Existing destination files are never overwritten.
* Duplicate filenames receive unique names automatically.
* Organization failures attempt to roll back completed file moves.
* Undo avoids overwriting files that already exist at the original location.

### Testing

* 28 automated tests implemented.
* 28 / 28 automated tests passed.
* GUI functionality manually tested.
* Standalone Windows executable tested.
* Released Windows ZIP downloaded and tested outside the development environment.

### Packaging

* Python: 3.13.15
* PyInstaller: 6.22.2
* Platform: Windows 11
* Release package:

```text
FileOrganizer-v1.0.0-Windows.zip
```

---

## [2.0.0] - 2026-12-24

### Added *(v2.0.0 release — WP1 through WP7)*

* Modularized architecture into `src/core/`, `src/services/`, `src/infrastructure/`, and `src/presentation/` with single version source (`src/version.py` = `2.0.0`), original programmatic multi-resolution icon (`packaging/generate_icon.py` → `assets/icon.ico`, 7 frames `16..256` px, MIT License), and Windows PE metadata (`packaging/version_info.txt`, `flags=0x0`).
* Added Dry Run, cooperative cancellation, structured progress reporting, and Rename/Skip duplicate handling strategies.
* Added persistent atomic JSON settings, operation history, rotating logs, Windows cross-process single-instance protection, and Windows-only write-ahead-journaled persistent Undo with startup recovery (POSIX persistent Undo intentionally disabled).
* Added Custom Organization Rules & Exclusions, Organization Profiles (import/export), explainable preview with search/filter/sort/export, and hardened CSV/JSON `ExportService` (atomic no-clobber writes, authorized overwrite identity verification, parent pinning, and CSV formula mitigation).
* Added read-only Storage Analytics & Insights Dashboard.
* Added Exact Duplicate Finder (WP6-C2..C6) with streamed SHA-256 hashing, 5-step identity continuity, hard-link alias classification, multi-folder scanning, opt-in iterative recursive traversal, directory diagnostics, stale-result guards, CSV/JSON export, and reversible Windows-only single-folder non-recursive Duplicate Quarantine integrated with persistent Undo.
* Added `docs/DUPLICATE_FINDER.md`, `SECURITY.md`, and `packaging/THIRD_PARTY_NOTICES.txt`; updated `README.md` to clearly document `v2.0.0` alongside historical `v1.0.0`.
* Added PEP 639 `[build-system]` (`setuptools>=77`), SPDX `license = "MIT"`, `license-files = ["LICENSE"]`, and setuptools `src/` discovery configuration to `pyproject.toml`, aligned Ruff `target-version` to `"py311"`, added `artifacts/` to `.gitignore`, and dynamically bundled `LICENSE`, `THIRD_PARTY_NOTICES.txt`, CPython `LICENSE.txt`, and PyInstaller `COPYING.txt` into the PyInstaller `onedir` bundle via `FileOrganizer.spec` (`_internal/`).

### Changed

* Replaced `shutil.move()` in `_move_file`, `_rollback_moves`, and `undo_organization` with a no-clobber `_no_clobber_move()` engine: `os.rename()` on Windows, `os.link()` + identity-verified `os.unlink()` on POSIX, and exclusive-creation (`O_CREAT | O_EXCL`) copy with Win32 `CreateFileW(..., FILE_FLAG_OPEN_REPARSE_POINT)` / POSIX `O_NOFOLLOW` source opening, `fsync`, size/identity verification, and `(st_dev, st_ino)`-checked cleanup (`_unlink_if_same_file()`) for cross-volume moves or filesystems without hard links.
* Standardized selected-root boundary validation (`_is_within_root()`, `_resolve_restore_boundary()`, `_directory_chain()`, `_validate_directory_chain()` with `include_stop=False`) so an explicitly selected linked root is trusted across organize, rollback, undo, and GUI Undo checks while descendant symlinks/junctions below it are rejected, and anchors (`/`, `C:\`) or unrelated `.` paths are never treated as trusted roots.
* Added explicit optional `root=` parameter to `_rollback_moves()` and `undo_organization()` (backward-compatible), tracked `last_operation_root` in `src/gui.py`, and preserved Undo records when root validation fails.
* Added `_is_junction()` compatibility helper using `Path.is_junction()` on Python 3.12+ with an `os.lstat()` reparse-tag fallback for older Windows Python versions.
* Updated `_entry_exists_strict()` to check links/junctions before calling `exists()`.
* Hardened filesystem-safety checks in `src/organizer.py` to fail closed on `OSError` during destination collision checks (`get_unique_path`, `_get_destination_path`), move checks (`_move_file`), rollback (`_rollback_moves`), and undo (`undo_organization`).
* Added Windows NTFS directory junction detection alongside symbolic-link rejection in regular-file checks, category-directory checks, rollback, and undo.
* Preserved explicit refusal error messages when rejecting symbolic-link or junction category directories.
* Eliminated redundant directory scans in `get_files` and `organize_folder` (single `iterdir()` pass per call).
* Rejected empty or whitespace-only string paths in `_record_paths` and checked `Mapping` types consistently in `_rollback_moves`.
* Updated `src/gui.py` to reuse `CATEGORY_ORDER` and validation helpers from `src/organizer.py`, bind uppercase keyboard shortcuts (`Ctrl+O`, `Ctrl+P`, `Ctrl+Z`) for Caps Lock compatibility, avoid redundant resize font reconfigurations, cancel the pending queue poll timer on close, handle `tk.TclError` across `process_operation_queue()` (including nested `handle_operation_result()`), preserve active Undo history when re-organizing a folder with no loose files, warn before discarding undo history when selecting a new folder, preserve retryable Undo records on transient `OSError` or root validation failure in `get_remaining_undo_items()`, and fix `update_button_states()` so `Browse Folder` and `Clear` restore their intended background colors after busy/idle transitions (adding `disabledforeground` to `Browse Folder`).
* Replaced `assets/screenshots/*.png` with sanitized captures generated from synthetic demonstration files (`C:\Demo\SampleFolder`) matching the current application appearance.
* Cleaned up `FileOrganizer.spec` indentation and formatted source and test files with Ruff.
* Expanded `.github/workflows/ci.yml` to run Ruff lint/format checks and branch coverage in CI.
* Updated `README.md` to match supported extensions, no-clobber and selected-root guarantees, residual race limitations, Python version compatibility, project structure, and current test/coverage metrics.

### Testing

* Fixed mojibake filename in `test_organize_preserves_unicode_filename` (`résumé.pdf`).
* Added targeted tests for real no-clobber move behavior, destination file/directory race conditions, Windows locked-file handling, simulated cross-volume and POSIX hardlink moves, partial-copy and source-unlink cleanup, identity-checked cleanup and replacement-file preservation, mid-copy source modification detection, Win32 `CreateFileW` no-follow source opening, linked selected-root organize/rollback/undo and descendant rejection, `_is_junction` fallback, empty re-organize Undo preservation, transient `OSError` and root-validation Undo preservation, `tk.TclError` shutdown safety, button state/color restoration across repeated busy/idle transitions (mocked and real Tk widgets), and non-display GUI/entry-point behavior (`tests/test_gui.py`).
* Verified `482 passed, 14 skipped, 524 subtests passed` with `79%` overall branch coverage across `src/` (`11,919` statements, `3,498` branches) in WP6-C9-R1 (14 expected Windows privilege skips: symlinks return `WinError 1314`; NTFS junctions and hard links return `WinError 5`), plus clean Ruff lint and format checks.
* Known `v2.0.0` limitations: unsigned Windows binary (SmartScreen prompt possible), interactive mouse-click walkthrough inside frozen `FileOrganizer.exe`, elevated NTFS symlink/junction/hard-link tests (14 skipped tests), clean-machine Windows 10/11 VM checks, and intentionally disabled POSIX persistent Undo.

---

## [3.0.0] - Pending Release Build (`development/v3.0`)

### Added

* Redesigned 9-view desktop shell (`Home`, `Organize`, `Duplicates`, `Analytics`, `History`, `Profiles`, `Rules`, `Help & Learn`, `Settings`) with `ThemePalette` Light/Dark/System tokens, `AnimationManager` reduced-motion support, contextual `?` / `F1` help, welcome tour, and `src/brand.py` separation between public display branding and compatibility-locked identifiers.
* Safer **Organize** workflow: enriched confirmation dialog (folder name, duplicate policy, rename/skip counts, Undo readiness), verified **Open Folder**, persistent post-Organize completion feedback at step **5 (Results)** with **View in History** action, live in-view progress and immediate cancellation banners, dynamic disabled-state tooltips, active-filter count badge, guided empty states (`no_folder`, `no_files`, `filtered_empty`, `loading`, `no_preview`), and plain-English error recovery hints.
* **Duplicate Finder** parity: collapsible **Search & Filters** section displaying `(N active)` even when collapsed, contextual **View in History** action on quarantine completion, and stricter `QuarantineConfirmDialog` wording distinguishing quarantine movement from permanent deletion and disk-space recovery (only claiming retained copies verified in `plan.affected_group_remaining`).
* **Storage Analytics**: verified **Open Folder** action delegating to `_open_verified_directory()`.
* **History & Undo**: contextual **Open Source** and **Open Destination** / **Open Quarantine** actions (3-tier link/junction validation), compact in-memory selected-operation summary strip, guided empty/loading/filtered/error states, and enriched `confirm_undo(...)` dialog with honest non-guarantee wording and journal-protection guidance.
* **Keyboard discoverability & accessibility**: `grid_remove()` hidden-view focus isolation, focusable/keyboard-operable Dashboard cards/tiles/chips/rows, accurate `Quarantined (logical)` KPI caption, single-source-of-truth `KEYBOARD_SHORTCUTS` and `gs-shortcuts` Help & Learn article, Settings **Keyboard Shortcuts** link, live effective theme status, and fixed `RulesView` shortcut footer (`Ctrl+1–9`, `F1`).
* **Packaging, branding, accessibility & developer docs**: `packaging/installer.iss` per-user Inno Setup `6.7.4` installer script with PEP 440-aware `InitializeSetup()` downgrade protection and fail-closed silent metadata handling (`37/37` compiled PascalScript harness; live OS install/upgrade/downgrade/uninstall remains untested), `packaging/THIRD_PARTY_NOTICES.txt` PSF trademark attribution (`Section 6`), `src/brand.py` `PRODUCT_AUTHOR` / `TRADEMARK_NOTICE` (`B-7` Option 3, no legal clearance claimed), unsigned `SHA256SUMS` / SmartScreen documentation (`B-4` Option C), keyboard focus rings & focus-triggered `Tooltip`, responsive high-DPI dialogs, scrollable `SettingsView` with `<FocusIn>` scroll-into-view, `docs/USER_GUIDE_V3.md`, `docs/ARCHITECTURE_V3.md`, `docs/V3_BRAND_APPROVAL_PACKAGE.md`, `AGENTS.md`, `.github/PULL_REQUEST_TEMPLATE.md`, `pyrefly.toml`, `bandit.yaml`, and PID-verified `tools/gui_smoke/smoke_test.py`.

* **Python 3.11 `-O` worker lifecycle stability fix (PR `#2`, merge `3bda1b8`):** Reduced `self`/Tkinter widget closure retention in `src/presentation/app.py` background workers and added deterministic `_wait_for_worker()` / shutdown / main-thread GC helpers in `tests/test_wp6_c3_quarantine.py`.

### Status & Pending External Release Gates

* **Version-synchronized (`3.0.0`) — NOT yet built or published:** Under approved Scope A (`OD-P26-01`), the initial `v3.0.0` release is planned as a **portable Windows x64 ZIP only** (Windows installer excluded; `B-3` `PARTIAL` / Scope B `NO-GO`). No production `3.0.0` ZIP exists yet, and **`v2.0.0` remains the latest published stable release**. Frozen pre-qualification `RC1` (`3.0.0.dev0`) remains preserved separately and is not promoted.
* **Hosted CI baselines (prior to `3.0.0` version sync):**
  * **Stability-patch merge baseline (`development/v3.0` @ `3bda1b8df3fc9dad0292411f2a00c62d3e5bf07f`):** GitHub Actions Run `53314498625` passed `5/5` jobs on `windows-2025-vs2026` (Windows Server 2025 x64, `20261213.340.1`): Python `3.11` `597 passed, 1 skipped` (`-O`: `48 passed, 1 skipped`), Python `3.12` `598 passed` (`-O`: `48 passed, 1 skipped`), Python `3.13` `597 passed, 1 skipped` with `81%` branch coverage (`14483/2370/4176/779`; `-O`: `49 passed`), `pip-audit` clean, and PyInstaller checks `PYWIN32=0`, `LEAKS=0`, `LICENSES=5/5` (`VERSION=3.0.0.dev0`).
  * **Earlier historical CI baseline (`development/v3.0` @ `f03655c7a7aee6270a715ed7eb8d2b6b0823d26c`):** GitHub Actions Run `52905114730` passed `5/5` jobs (`588/588` with `14/14` NTFS link tests passing, `-O` `47/47`, `81%` branch coverage).
  * Hosted CI for this `3.0.0` version-synchronization change runs on the `release/v3.0.0-version-sync` PR targeting `development/v3.0`.
* **Pending external / residual items:** `B-2` clean Windows 10/11 VM qualification (`DEFERRED`), `B-3` live OS installer lifecycle testing (`NOT TESTED`; installer excluded from Scope A), `B-4` code signing (`NOT SIGNED` under Option C; SignPath Foundation future investigation), `B-5` manual `NVDA`/`Narrator`/`Accessibility Insights`/High Contrast/`Magnifier`/physical `125%–200%` DPI testing (`NOT TESTED`; full WCAG 2.2 AA certification not claimed), `B-7` formal trademark clearance (not established; PSF approval required before commercial `"Python"` product-name use or Microsoft Store publication), and `B-1` local WinDbg/PDB native crash-dump caveat (no production crash confirmed; not claimed eliminated).
