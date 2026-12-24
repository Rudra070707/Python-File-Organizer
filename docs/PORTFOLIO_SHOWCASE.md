# Portfolio Showcase — Python File Organizer v2.0.0

**Repository:** https://github.com/Rudra070707/Python-File-Organizer  
**Release:** https://github.com/Rudra070707/Python-File-Organizer/releases/tag/v2.0.0  
**Version:** `2.0.0` (MIT License)

## Overview

**Python File Organizer** is an offline, zero-runtime-dependency Windows desktop application built with Python 3.11+ and Tkinter that safely organizes cluttered folders, detects exact SHA-256 duplicates, analyzes storage usage, and supports reversible persistent Undo with crash-recovery journaling.

## Problem Solved

Everyday folders (`Downloads`, desktops, project dumps) quickly accumulate mixed media, archives, documents, and duplicate copies. Most quick scripts silently overwrite colliding files, follow symlinks outside the target directory, or permanently delete duplicates without recovery. Python File Organizer prioritizes **data preservation, determinism, and zero external runtime dependencies**.

## Key Capabilities

- **Modular 7-View Desktop UI** (Light, Dark, and System themes; keyboard shortcuts `Ctrl+1`–`Ctrl+7`): Organize, Storage Analytics, Duplicate Finder, History & Undo, Profiles, Custom Rules, and Settings.
- **Deterministic Organization Engine:** Extension and compound-extension (`.tar.gz`, `.tar.xz`, etc.) classification, custom include/exclude rules and priorities, reusable import/export Profiles, live explainable Preview, Dry Run simulation, cooperative cancellation, and Rename/Skip duplicate strategies.
- **Exact Duplicate Finder:** Read-only, streamed SHA-256 hashing (`1 MiB` chunks) with size-bucketing pre-filter across single-folder, multi-folder, and opt-in iterative recursive scans; hard-link alias classification; directory diagnostics; hardened CSV/JSON exports; and reversible single-folder Quarantine integrated with persistent Undo on Windows.
- **Storage Analytics:** Read-only breakdown of logical bytes, categories, extensions, age distribution, and largest files with CSV/JSON exports.
- **Crash-Safe Persistence:** Atomic JSON storage, corrupt-file quarantine backups, rotating path-redacted logs (`file-organizer.log`), and Windows cross-process single-instance mutex locking.

## Technical Stack

- **Language & GUI:** Python `3.11+` (validated on `3.13.15`), Tkinter / ttk (`8.6`), **standard library only at runtime**
- **Architecture:** Clean separation across `src/core/`, `src/services/`, `src/infrastructure/`, and `src/presentation/`
- **Quality & Tooling:** `pytest`, `pytest-cov`, `ruff` (`py311`), GitHub Actions CI (`3.11`, `3.12`, `3.13`)
- **Packaging:** PyInstaller `6.22.2` (`onedir`, `upx=False`, PEP 639 SPDX `pyproject.toml`), custom pure-stdlib SDF icon generator (`packaging/generate_icon.py`, 7 resolutions `16..256` px)

## Key Engineering & Safety Decisions

- **No-clobber movement (no `shutil.move()`):** Windows same-volume atomic `os.rename()`, POSIX `os.link()` + identity-verified `os.unlink()`, and exclusive-creation (`O_CREAT | O_EXCL`) cross-volume copy with Win32 `CreateFileW(..., FILE_FLAG_OPEN_REPARSE_POINT)` / POSIX `O_NOFOLLOW`, `fsync`, and `(st_dev, st_ino)` identity-checked cleanup.
- **Write-ahead-journaled persistent Undo (Windows):** Captures pre-execution root and file identities, writes `history.undo_journal.json` before mutations, reconciles interrupted operations on startup, and fails closed on corrupt journals without deleting recovery evidence.
- **Consistent root-boundary policy:** Selected root is trusted while descendant symlinks and NTFS junctions below it are rejected across planning, execution, rollback, and Undo.
- **Intentional platform honesty:** Persistent Undo and Duplicate Quarantine are explicitly disabled (`NOT_UNDOABLE`) on POSIX until directory-descriptor-relative restoration exists.

## Verification & Release Metrics

- **Automated tests:** `482 passed, 14 skipped, 524 subtests passed` (`79%` overall branch coverage across `11,919` statements and `3,498` branches; 14 environmental Windows privilege skips).
- **Static checks:** `ruff check .` (`py311`), `ruff format --check .` (`73` files), and `git diff --check` clean.
- **Distribution:** `FileOrganizer-v2.0.0-Windows.zip` (`11,624,266` B, `954` files, `testzip()==None`, SHA-256 `a3bc8ed3a7c6f67f495268511e84abea1f383d7ab7c7e56f4acde30e96dbbf09`), zero dev/test/secret leaks, 5/5 bundled license/notice files verified, live smoke-tested with no Python in `PATH`.

## Screenshots (`v2.0.0`)

- [Organize (Light)](../assets/screenshots/v2/v2-organize-light.png)
- [Organize (Dark)](../assets/screenshots/v2/v2-organize-dark.png)
- [Storage Analytics (Light)](../assets/screenshots/v2/v2-analytics-light.png)
- [Duplicate Finder (Dark)](../assets/screenshots/v2/v2-duplicates-dark.png)
- [History & Undo (Light)](../assets/screenshots/v2/v2-history-light.png)
- [Organization Profiles (Light)](../assets/screenshots/v2/v2-profiles-light.png)
- [Custom Rules (Light)](../assets/screenshots/v2/v2-rules-light.png)
- [Settings (Light)](../assets/screenshots/v2/v2-settings-light.png)

*(Historical `v1.0.0` captures remain in `../assets/screenshots/`.)*

## Known Limitations

- Windows executable is unsigned (SmartScreen prompt possible; SHA-256 checksum provided).
- Interactive mouse-click walkthrough inside the frozen `.exe`, 14 privilege-gated NTFS link tests, and clean Windows 10/11 VM checks were not executed in the automated sandbox.
- POSIX persistent Undo/Quarantine are intentionally disabled.
