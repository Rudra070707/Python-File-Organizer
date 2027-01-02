# Python File Organizer v3.0 — Architecture & Engineering Reference

**Status:** Development branch `development/v3.0` (`3.0.0`, version-synchronized; pending final production build & publication — `v2.0.0` remains the latest published stable release)

## 1. Layering & Module Boundaries

Strict one-way dependency flow:

```text
core  →  infrastructure  →  services  →  presentation
```

| Layer | Modules | Responsibility |
|---|---|---|
| Entry & metadata | `src/main.py`, `src/version.py`, `src/brand.py`, `src/gui.py`, `src/organizer.py` | Lazy entry point, single version constant, centralized public display vs compatibility-locked IDs, backward-compatible facades |
| Domain & safety (`src/core/`) | `constants.py`, `models.py`, `rules.py`, `safe_fs.py`, `planner.py`, `executor.py`, `analytics.py`, `duplicates.py`, `quarantine.py`, `profiles.py` | Pure immutable models, rule engine, Win32 verified-handle/no-follow NTFS primitives, no-clobber execution, streamed SHA-256 hashing, quarantine planning |
| Persistence & OS (`src/infrastructure/`) | `storage.py`, `logging_setup.py`, `single_instance.py` | `AtomicJsonStore` (`%LOCALAPPDATA%\FileOrganizer`), corruption quarantine, rotating basename-redacted logs, SDDL Windows per-user mutex |
| Orchestration (`src/services/`) | `organizer_service.py`, `history_service.py`, `duplicate_service.py`, `quarantine_service.py`, `analytics_service.py`, `export_service.py`, `profile_service.py`, `rules_service.py`, `settings_service.py` | Background-friendly workflows, write-ahead Undo journal (`history.undo_journal.json`), atomic CSV/JSON exports with formula mitigation |
| Desktop UI (`src/presentation/`) | `app.py`, `theme.py`, `motion.py`, `icons.py`, `widgets.py`, `dialogs.py`, `viewmodels.py`, `help_content.py`, `views/*.py` | Tkinter/ttk `8.6` shell, 9 views, Light/Dark/System `ThemePalette` tokens, `AnimationManager` (`after()` only), keyboard routing |

**Runtime invariant:** Zero third-party runtime dependencies, zero network imports, zero `subprocess` imports, zero `assert` statements in `src/` (enforced by AST gate in CI).

## 2. Filesystem Safety Invariants

- **No-clobber moves everywhere:** Never use `shutil.move()`. Moves use `SetFileInformationByHandle` (`ReplaceIfExists=False`) on Windows or `O_CREAT | O_EXCL` + `os.fsync()` across volumes.
- **No-follow path rule:** Never replace `os.path.abspath()` / lexical checks with `Path.resolve()` in safety-critical paths. Verify handles via `CreateFileW(..., FILE_FLAG_OPEN_REPARSE_POINT)` omitting `FILE_SHARE_DELETE`.
- **Fail-closed persistence:** Corrupt settings/rules/profiles/history quarantine without silent loss; corrupt/unresolved `history.undo_journal.json` blocks mutations and Undo until reconciled.
- **Verified directory opening:** Centralized in `app._open_verified_directory()` (single reviewed Bandit `B606` `os.startfile` site) plus 3-tier `_open_verified_quarantine_dir()` checking root, parent (`.file_organizer_quarantine`), and target.
- **Platform honesty:** Persistent Undo and Duplicate Quarantine are Windows-only (`NOT_UNDOABLE` on POSIX).

## 3. UI Threading, Accessibility & Motion

- **Single UI thread:** Background workers are non-daemon `threading.Thread`s communicating strictly via `queue.Queue`; `_poll_queue()` drains and coalesces `ProgressEvent`s every 50 ms via cancellable `root.after()`.
- **Hidden-view focus isolation:** `show_view()` calls `grid_remove()` on inactive views and rescues keyboard focus back to the active sidebar `NavButton`. Inactive `EmptyState` overlays use `grid_remove()`; inactive `StatusBanner` actions use `pack_forget()`.
- **Keyboard-operable cards:** Interactive `CardFrame` / `StatCard` widgets, Dashboard checklist chips, feature tiles, and recent-activity rows support `Tab`, `<Return>`, `<space>`, and visible focus borders.
- **Reduced motion:** All transitions, tooltips, toasts, and chart animations route through `AnimationManager` and snap immediately when `reduced_motion=True`.
- **Active-text contrast:** All active foreground/background text pairs in `LIGHT_PALETTE` and `DARK_PALETTE` are automatically tested to remain `>= 4.5:1`. Decorative `border_strong` is non-text (`1.48:1` / `1.77:1`), and manual assistive-technology (`NVDA`/`Narrator`/`Accessibility Insights`), High Contrast, `Magnifier`, and physical DPI qualification remain untested (`B-5`); full WCAG 2.2 AA certification is not claimed.

## 4. Branding Separation (`src/brand.py`)

Public display strings (`PRODUCT_NAME = "File Organizer"`, `PRODUCT_FULL_NAME = "Python File Organizer"`, `PRODUCT_AUTHOR = "Rudra Bandekar"`, `PRODUCT_TAGLINE`, `TRADEMARK_NOTICE`) are isolated from compatibility-locked identifiers (`APP_DATA_DIR_NAME = "FileOrganizer"`, `LOG_FILE_NAME = "file-organizer.log"`, `QUARANTINE_DIR_NAME = ".file_organizer_quarantine"`, `MUTEX_PREFIX = "Global\\PythonFileOrganizer"`, `EXPORT_FORMAT = "python-file-organizer-export"`).

- **Approved v3 decisions:** `B-7` Option 3 (retain existing product name with explicit publisher `Rudra Bandekar` and PSF trademark/non-endorsement notice; no legal clearance claimed) and `B-4` Option C (unsigned initial release with published `SHA256SUMS.txt` and transparent SmartScreen guidance; SignPath Foundation deferred as a future investigation).

## 5. Development, QA & Packaging Commands

```powershell
# Run from source
.\.venv\Scripts\python.exe src\main.py

# Full test suite & branch coverage (Python 3.13)
.\.venv\Scripts\python.exe -m pytest --cov=src --cov-branch --cov-report=term -ra

# Optimized safety check (-O)
.\.venv\Scripts\python.exe -O -m pytest tests\test_phase3_remediation.py tests\test_wp3_c1_safety.py tests\test_wp3_c3_safety.py tests\test_wp6_c3_quarantine.py tests\test_wp6_c6_hardening.py -ra

# Python 3.11 / 3.12 compatibility (ALWAYS pass --no-project!)
uv run --no-project --python 3.11 --with pytest==9.1.1 --with hypothesis==6.179.0 python -m pytest -ra
uv run --no-project --python 3.12 --with pytest==9.1.1 --with hypothesis==6.179.0 python -m pytest -ra

# Lint, format, type check, security, whitespace
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m ruff format --check .
.\.venv\Scripts\python.exe -m pyrefly check --config pyrefly.toml
.\.venv\Scripts\python.exe -m bandit -c bandit.yaml -r src -ll
.\.venv\Scripts\python.exe -m pip_audit
git diff --check

# Isolated PyInstaller build & smoke test
.\.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean --distpath "$env:TEMP\pfo-dist" --workpath "$env:TEMP\pfo-work" FileOrganizer.spec
.\.venv\Scripts\python.exe tools\gui_smoke\smoke_test.py --exe "$env:TEMP\pfo-dist\FileOrganizer\FileOrganizer.exe"
```
