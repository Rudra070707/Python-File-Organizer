# AGENTS.md — Python File Organizer

Project engineering guide for **Python File Organizer** (`v3.0.0` on `development/v3.0`, version-synchronized; pending final production build & publication), an offline-first Windows desktop application built with Python and Tkinter.

## 1. Non-Negotiable Constraints

- **Zero third-party runtime dependencies:** Code under `src/` MUST use Python `>=3.11` standard library and Tkinter/ttk `8.6` only. Zero network imports.
- **Python compatibility:** Target `>=3.11` (CI matrix: `3.11`, `3.12`, `3.13`). Keep `ruff` `target-version = "py311"`. Avoid Python 3.12+-only syntax/APIs without a 3.11 fallback (e.g. `_is_junction` in `src/core/safe_fs.py`).
- **Frozen Git references:** Never modify, reset, force-push, merge into, or delete `v2.0.0`, `main`, or `development/v2.0`. Work stays isolated on `development/v3.0`. Never commit, push, tag, or publish without explicit user authorization.
- **Preserve user work:** Never overwrite, restore, or stage pre-existing uncommitted changes you did not make.
- **PowerShell 5.1:** Default Windows shell is PowerShell 5.1 (`Desktop`). Never use `&&`, `||`, or `pwsh`-only syntax.
- **No feature creep:** Fix the scoped task with minimal diffs. Do not add third-party runtime libraries, telemetry, auto-update, or permanent file deletion.

## 2. Architecture & Module Map

Strict layering: `core` -> `infrastructure` -> `services` -> `presentation`. Keep GUI logic out of `core`/`services`.

- `src/main.py` — Entry point (`main()` delegates to `gui.start_app()`; zero GUI init on import).
- `src/version.py` — Single version constant (`__version__ = "3.0.0"`). Keep synchronized with `pyproject.toml`, `packaging/version_info.txt`, and `packaging/installer.iss`.
- `src/gui.py`, `src/organizer.py` — Backward-compatible launcher/facade modules.
- `src/core/` — Pure domain & safety layer: `constants.py`, `models.py`, `rules.py`, `safe_fs.py` (NTFS reparse/handle primitives), `planner.py`, `executor.py`, `analytics.py`, `duplicates.py`, `quarantine.py`, `profiles.py`.
- `src/infrastructure/` — `storage.py` (`AtomicJsonStore`, `%LOCALAPPDATA%\FileOrganizer`), `logging_setup.py` (rotating basename-redacted logs), `single_instance.py` (Windows per-user mutex with SDDL).
- `src/services/` — Orchestration: `organizer_service.py`, `history_service.py` (WAL Undo journal), `duplicate_service.py`, `quarantine_service.py`, `analytics_service.py`, `export_service.py`, `profile_service.py`, `rules_service.py`, `settings_service.py`.
- `src/presentation/` — Tkinter/ttk v3 shell: `app.py` (shell/router/workers), `theme.py` (Light/Dark/System tokens), `motion.py` (`AnimationManager`, reduced-motion), `icons.py`, `widgets.py`, `dialogs.py`, `viewmodels.py`, `help_content.py`, and 9 views in `views/` (`dashboard`, `organize`, `duplicates`, `analytics`, `history`, `profiles`, `rules`, `help`, `settings`).
- `packaging/` — `generate_icon.py` (stdlib SDF `.ico`), `version_info.txt` (PE metadata), `THIRD_PARTY_NOTICES.txt`.

## 3. Filesystem Safety Invariants

- **No-clobber always:** Never use `shutil.move()` or overwrite existing destination files in organize, quarantine, rollback, or Undo paths.
- **No-follow path rule:** Never replace `os.path.abspath()` or lexical normalization with `Path.resolve()` where symlinks or NTFS junctions could be followed (do NOT apply Ruff `PTH100` to safety paths).
- **Use `src/core/safe_fs.py`:** Verified-handle opens (`CreateFileW` with `FILE_FLAG_OPEN_REPARSE_POINT`, omitting `FILE_SHARE_DELETE`), handle-level reparse inspection, `SetFileInformationByHandle` (`ReplaceIfExists=False`), and cross-volume `O_CREAT | O_EXCL` + `os.fsync()`.
- **No safety-critical `assert`:** Runtime invariants must raise explicit exceptions so `python -O` remains fail-closed.
- **Fail-closed persistence:** Corrupt settings/history quarantine without silent loss; corrupt `history.undo_journal.json` blocks mutations until reconciled. Never tell users to delete journals.
- **No permanent deletion:** Duplicate Finder is read-only; Quarantine moves explicitly selected non-hard-link copies (leaving >=1 copy) into `<root>\.file_organizer_quarantine\<operation_id>\`.
- **Platform honesty:** Persistent Undo and Quarantine are Windows-only (`NOT_UNDOABLE` on POSIX).
- **Privacy-aware logging:** Redact full paths to basenames via `redact_path()`.

## 4. GUI & Threading Conventions

- All Tk widget calls run on the main event loop. Background workers communicate via `queue.Queue` and `root.after()` polling.
- Route animations through `AnimationManager` (`src/presentation/motion.py`): cancellable via `dispose()`, honor `reduced_motion`, zero animation threads.
- Keep views responsive across Light, Dark, and System themes using `ThemePalette` tokens (`src/presentation/theme.py`).
- v3 keyboard routes (`src/presentation/app.py`): `Ctrl+1` Home/Dashboard, `Ctrl+2` Organize, `Ctrl+3` Duplicates, `Ctrl+4` Analytics, `Ctrl+5` History, `Ctrl+6` Profiles, `Ctrl+7` Rules, `Ctrl+8` Help, `Ctrl+9` Settings, `F1` Context Help, `Ctrl+O` Browse, `Ctrl+R` Refresh, `Ctrl+D` Dry Run.
- Keep `DARK_PALETTE` and `LIGHT_PALETTE` active normal-text contrast >= 4.5:1 (decorative `border_strong` is non-text; manual AT/HC/DPI untested — do not claim full WCAG 2.2 AA certification). Use `ThemePalette` tokens rather than hardcoded hex colors. Note: `USER_GUIDE.md` documents the frozen `v2.0.0` release; `SECURITY.md` and `README.md` cover both `v2.0.0` (published stable) and `development/v3.0` (`3.0.0`, pending final build & publication), and `docs/USER_GUIDE_V3.md` / `docs/ARCHITECTURE_V3.md` document v3.

## 5. Development Environment & Standard Commands

Prefer the project-local `.venv` (`.\.venv\Scripts\python.exe`, pinned dev tools in `requirements-dev-toolkit.txt`):

```powershell
# Run app from source
.\.venv\Scripts\python.exe src\main.py

# Tests & branch coverage (Python 3.13 .venv; never target real user folders)
.\.venv\Scripts\python.exe -m pytest -ra
.\.venv\Scripts\python.exe -m pytest --cov=src --cov-branch --cov-report=term-missing -ra
# Python 3.11 / 3.12 compatibility (ALWAYS pass --no-project so .venv is not overwritten!)
uv run --no-project --python 3.11 --with pytest==9.1.1 --with hypothesis==6.179.0 python -m pytest -ra
uv run --no-project --python 3.12 --with pytest==9.1.1 --with hypothesis==6.179.0 python -m pytest -ra

# Lint, format & whitespace (pyproject.toml excludes .agents and report dirs)
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m ruff format --check .
.\.venv\Scripts\python.exe -m ruff check --config ruff-extended.toml src --statistics
git diff --check

# Type checking & security (dev-only tools; pip_audit requires network access to PyPI)
.\.venv\Scripts\python.exe -m pyrefly check --config pyrefly.toml
.\.venv\Scripts\python.exe -m bandit -c bandit.yaml -r src
.\.venv\Scripts\python.exe -m pip_audit

# Isolated PyInstaller validation build & PID-verified GUI smoke test
.\.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean --distpath "$env:TEMP\pfo-dist" --workpath "$env:TEMP\pfo-work" FileOrganizer.spec
.\.venv\Scripts\python.exe tools\gui_smoke\smoke_test.py --source
```

Note: `ruff-extended.toml` is advisory (`PTH100` conflicts with the no-follow rule; `RUF001-003` flag intentional UI glyphs). Pyrefly passes with 0 errors and documents 29 benign warnings (`unnecessary-type-conversion` / 1 flow-analysis warning). `bandit -c bandit.yaml -r src` exits 1 due to the single reviewed LOW `B606` (`os.startfile`) finding centralized in `app._open_verified_directory`; pass `-ll` to gate Medium/High.

## 6. Testing & Temporary Data Rules

- Never run tests or GUI smoke scripts against real user folders (`Desktop`, `Documents`, `Downloads`, `%LOCALAPPDATA%\FileOrganizer`).
- Always inject disposable temp dirs (`tmp_path` or `LOCALAPPDATA=<temp_dir>`) and clean up only test-created temp paths.
- Preserve existing tests unless asked to update them for an authorized behavioral change. Place new property-based tests (Hypothesis) and UIA smoke tests in separate files (`tests/test_hypothesis_*.py`, `tools/gui_smoke/`).
- Privileged Windows tests (symlinks `WinError 1314`, junctions/hard links `WinError 5`) legitimately skip without elevation; report skips honestly.

## 7. Local Skills & Context Discipline

Project-local skills live in `.agents/skills/` (do not load global/unrelated skill vaults):
- `pfo-filesystem-safety` — `src/core/safe_fs.py`, `executor.py`, `quarantine.py`, Undo/WAL, NTFS edge cases
- `pfo-tkinter-ui-ux` — `src/presentation/`, themes, motion, accessibility, threading
- `pfo-windows-packaging` — `FileOrganizer.spec`, `packaging/`, PyInstaller, PE version metadata
- `pfo-win-ps51-conventions` — PowerShell 5.1 diagnostics, secret redaction, safe Git checks
- Plus optional generic Skill Vault playbooks kept locally in `.agents/skills/` (ignored via `.gitignore`).

## 8. Security & Secrets

- Never commit or print API keys, tokens, credentials, or personal file listings.
- Validate exported CSV/JSON outputs against formula injection and path traversal (see `tests/test_wp6_b4_c2_export_security.py`).
- Keep `FileOrganizer.spec` clean of unused secrets or non-license local files. Do not sign or publish executables without separate authorization.
