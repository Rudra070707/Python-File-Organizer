# Python File Organizer

A free, offline Windows desktop application that safely organizes cluttered folders, finds exact duplicate files, analyzes storage usage, and lets you undo changes without ever overwriting existing files.

**Version `2.0.0`** (latest published stable release) · **Windows Standalone App (No Python Needed)** · **Standard-Library-Only Source** · **MIT License**

> **Development Branch Notice:** `development/v3.0` (version-synchronized to **`3.0.0`**, **pending final production build and publication — not yet released**) adds a redesigned 9-view UI, Help & Learn center, onboarding tour, keyboard shortcut reference, guided empty states, and enhanced History/Undo/Quarantine workflows. Under approved **Scope A (`OD-P26-01`)**, the initial `v3.0.0` release is planned as a **portable Windows x64 ZIP only** (Windows installer excluded). See [`docs/USER_GUIDE_V3.md`](docs/USER_GUIDE_V3.md) and [`CHANGELOG.md`](CHANGELOG.md). Published downloads below are still for stable **`v2.0.0`**.

---

## Download v2.0.0

**[Download Python File Organizer v2.0.0 for Windows](https://github.com/Rudra070707/Python-File-Organizer/releases/tag/v2.0.0)**

| File | Size | SHA-256 Checksum |
|---|---:|---|
| [`FileOrganizer-v2.0.0-Windows.zip`](https://github.com/Rudra070707/Python-File-Organizer/releases/download/v2.0.0/FileOrganizer-v2.0.0-Windows.zip) | `11,624,266` bytes (~11.1 MB) | `a3bc8ed3a7c6f67f495268511e84abea1f383d7ab7c7e56f4acde30e96dbbf09` |
| [`SHA256SUMS.txt`](https://github.com/Rudra070707/Python-File-Organizer/releases/download/v2.0.0/SHA256SUMS.txt) | `199` bytes | `42794332e30b944fe323b6cc770d05bd94d84cd7b638baab2c83fbada4e2e234` |

*(Looking for the earlier release? See [v1.0.0 on GitHub Releases](https://github.com/Rudra070707/Python-File-Organizer/releases/tag/v1.0.0).)*

---

## Screenshots (`v2.0.0`)

Genuine captures from the **v2.0.0** desktop application across Light and Dark themes (using isolated synthetic demo data).

| Organize (Light) | Storage Analytics (Light) |
|---|---|
| ![v2.0.0 Organize Light](assets/screenshots/v2/v2-organize-light.png) | ![v2.0.0 Storage Analytics Light](assets/screenshots/v2/v2-analytics-light.png) |

| Duplicate Finder (Dark) | Organize (Dark) |
|---|---|
| ![v2.0.0 Duplicate Finder Dark](assets/screenshots/v2/v2-duplicates-dark.png) | ![v2.0.0 Organize Dark](assets/screenshots/v2/v2-organize-dark.png) |

| History & Undo (Light) | Organization Profiles (Light) |
|---|---|
| ![v2.0.0 History Light](assets/screenshots/v2/v2-history-light.png) | ![v2.0.0 Profiles Light](assets/screenshots/v2/v2-profiles-light.png) |

| Custom Rules (Light) | Settings (Light) |
|---|---|
| ![v2.0.0 Rules Light](assets/screenshots/v2/v2-rules-light.png) | ![v2.0.0 Settings Light](assets/screenshots/v2/v2-settings-light.png) |

*(Historical `v1.0.0` baseline screenshots remain preserved in `assets/screenshots/`.)*

---

## Key Features

- **Safe File Organization** — Sorts files into `Images`, `Documents`, `Videos`, `Music`, `Archives`, `Programs`, and `Others` (preserving compound extensions such as `.tar.gz`). Includes a live **Preview**, zero-change **Dry Run**, cooperative **Cancel**, and **Rename** / **Skip** duplicate handling.
- **Exact Duplicate Finder** — Read-only streamed **SHA-256** duplicate detection supporting single-folder, multi-folder, and optional recursive scans, hard-link alias detection, diagnostics, CSV/JSON exports, and reversible single-folder **Quarantine** on Windows (no permanent deletion).
- **Storage Analytics** — Read-only overview of top-level logical file sizes across **Overview**, **Categories**, **Extensions**, **Largest Files**, and **Age Distribution** tabs with CSV/JSON exports.
- **History & Persistent Undo (Windows)** — Operation history persists across restarts with search, filtering, exports, crash-recovery journaling, and identity-verified **Undo**.
- **Custom Rules & Profiles** — Add include/exclude rules (extension, exact/contains/glob filename, hidden flag, size range) with priority ordering, a built-in **Test Rule** tool, custom categories, and importable/exportable **Organization Profiles**.
- **Themes & Privacy** — **System**, **Light**, and **Dark** themes; 100% offline processing; rotating path-redacted logs; zero third-party runtime dependencies.

---

## Installation (Windows)

1. Download **`FileOrganizer-v2.0.0-Windows.zip`** (and optionally `SHA256SUMS.txt`) from the [v2.0.0 Release page](https://github.com/Rudra070707/Python-File-Organizer/releases/tag/v2.0.0).
2. *(Recommended)* Verify the downloaded file's SHA-256 checksum in PowerShell:
   ```powershell
   Get-FileHash -LiteralPath "PATH_TO_FILE" -Algorithm SHA256
   ```
   Replace `PATH_TO_FILE` with the full path to your downloaded ZIP (for example, `.\FileOrganizer-v2.0.0-Windows.zip`) and compare the returned hash against the matching entry in `SHA256SUMS.txt` on the official GitHub Release page (for `v2.0.0`: `a3bc8ed3a7c6f67f495268511e84abea1f383d7ab7c7e56f4acde30e96dbbf09`).
3. Extract the **entire** ZIP archive. Keep the **`_internal`** folder right next to **`FileOrganizer.exe`**.
4. Open the extracted `FileOrganizer` folder and double-click **`FileOrganizer.exe`**.

No Python installation is required for the standalone Windows release.

---

## Quick Start

1. Open **Organize** (`Ctrl+1`) and click **Browse...** to choose a folder.
2. Inspect the live preview table (use **Search**, **Status**, **Cat**, or **Explain...** to understand any row).
3. Optionally click **Dry Run** (`Ctrl+D`) to simulate the operation without moving anything.
4. Click **Organize** and confirm.
5. Need to revert? Open **History** (`Ctrl+4`), select the operation, and click **Undo Selected**.

For step-by-step instructions covering every screen, read the **[Complete User Guide (`USER_GUIDE.md`)](USER_GUIDE.md)**.

---

## Safety & Data Protection

- **Existing files are never overwritten** — file moves, rollbacks, and Undo use atomic no-clobber operations rather than `shutil.move()`.
- **Symlink & junction protection** — unexpected symbolic links and Windows NTFS junctions below your selected folder are rejected.
- **No permanent deletion** — Duplicate Finder is read-only; Quarantine only moves explicitly selected copies into `.file_organizer_quarantine\<operation_id>\` so they can be restored.
- **Crash-safe recovery (Windows)** — Persistent Undo uses write-ahead journaling (`history.undo_journal.json`) and refuses to overwrite unresolved recovery state.
- **Unsigned executable notice** — `FileOrganizer.exe` is **not digitally signed**. Windows may display an **"Unknown publisher"** prompt and Windows Defender SmartScreen reputation warnings on first launch. **SHA-256 verifies file integrity (that bytes match the published file), not publisher identity.** Antivirus detection and code-signing status are separate matters. Only download release files from the official GitHub repository (`https://github.com/Rudra070707/Python-File-Organizer/releases`) and compare against the published `SHA256SUMS.txt`. Zero-cost signing via **SignPath Foundation** remains a future investigation (subject to eligibility and approval; not applied or configured).
- **Backup recommendation** — Always keep backups of irreplaceable files before organizing or quarantining folders.

Read [`SECURITY.md`](SECURITY.md) for full details and vulnerability reporting.

---

## System Requirements

| Mode | Requirements |
|---|---|
| **Standalone Windows ZIP** | Windows 11 x64 host tested (`26H2`, build `26300.10075`); GitHub Actions CI runs on `windows-2025-vs2026` (Windows Server 2025 x64). Clean Windows 10/11 VM qualification deferred (see Known Limitations). No Python required. |
| **Running from source** | Python `3.11+` and Tkinter `8.6` (standard library only at runtime). Works on Windows, Linux, and macOS (persistent Undo & Quarantine are Windows-only). |

---

## Troubleshooting

- **SmartScreen "Unknown publisher" warning:** Expected for unsigned open-source builds; SmartScreen reputation warnings may also appear on new releases. Download only from the official GitHub Releases page and verify the SHA-256 checksum (note: SHA-256 confirms file integrity, not publisher identity).
- **App won't start / missing DLL or Tcl error:** Make sure you extracted the entire ZIP and did not move `FileOrganizer.exe` away from `_internal\`.
- **"Already Running" message:** Windows single-instance protection stops a second window from corrupting `%LOCALAPPDATA%\FileOrganizer\`. Close the open instance first.
- **Recovery warning banner on startup:** Do **not** delete `history.undo_journal.json`. See [Troubleshooting in `USER_GUIDE.md`](USER_GUIDE.md#14-troubleshooting).

---

## Documentation

| Guide | Purpose |
|---|---|
| **[`USER_GUIDE.md`](USER_GUIDE.md)** | Complete beginner-friendly guide for stable `v2.0.0` (all 7 views, shortcuts, Undo, troubleshooting, uninstallation) |
| **[`docs/USER_GUIDE_V3.md`](docs/USER_GUIDE_V3.md)** | Beginner-friendly guide for **`v3.0.0` on `development/v3.0`** (pending production build & publication; all 9 views, shortcuts, guided states, Undo/Quarantine) |
| **[`docs/ARCHITECTURE_V3.md`](docs/ARCHITECTURE_V3.md)** | Layered architecture, safety invariants, threading, accessibility, and dev/build commands for `v3.0.0` |
| **[`src/brand.py`](src/brand.py)** | Centralized public display identity and compatibility-locked storage, log, quarantine, IPC, and export IDs |
| **[`docs/DUPLICATE_FINDER.md`](docs/DUPLICATE_FINDER.md)** | Detailed Duplicate Finder modes, diagnostics, quarantine rules, and CSV/JSON schemas |
| **[`CHANGELOG.md`](CHANGELOG.md)** | Release history for `v1.0.0`, `v2.0.0`, and pending `v3.0.0` |
| **[`SECURITY.md`](SECURITY.md)** | Security guarantees, residual risks, and reporting guidance |
| **[`docs/PROJECT_HANDOVER.md`](docs/PROJECT_HANDOVER.md)** | Developer setup, test commands, icon generator, and PyInstaller build guide |
| **[`docs/PORTFOLIO_SHOWCASE.md`](docs/PORTFOLIO_SHOWCASE.md)** | Concise technical overview and verified metrics |
| **[`docs/RESUME_PROJECT_ENTRY.md`](docs/RESUME_PROJECT_ENTRY.md)** | Ready-to-use resume project summary |
| **[`docs/DEMO_AND_LAUNCH.md`](docs/DEMO_AND_LAUNCH.md)** | 2–3 minute demo video script, LinkedIn post draft, and portfolio snippet |
| **[`CONTRIBUTING.md`](CONTRIBUTING.md)** | Setup, test commands, linting rules, and PR guidelines |
| **[`packaging/THIRD_PARTY_NOTICES.txt`](packaging/THIRD_PARTY_NOTICES.txt)** | License inventory for bundled runtime and packaging components |

---

## Technologies & Running From Source

- **Runtime:** Python `3.11+` standard library, Tkinter / ttk `8.6` (zero external runtime dependencies)
- **Dev / QA / Build:** `pytest`, `pytest-cov`, `ruff` (`py311`), `PyInstaller 6.22.2`, GitHub Actions CI (`3.11`–`3.13`)
- **Icon:** Original 7-frame icon generated programmatically by [`packaging/generate_icon.py`](packaging/generate_icon.py) (pure Python stdlib)

```powershell
python src\main.py
```

Verified test baseline for `v2.0.0`: `482 passed, 14 skipped, 524 subtests passed` (`79%` branch coverage across `src/`; clean `ruff check`, `ruff format --check`, and `git diff --check`).

---

## Known Limitations

- **Unsigned Windows binary** — `FileOrganizer.exe` is not digitally signed; Windows may display "Unknown publisher" and SmartScreen reputation warnings. Free signing via SignPath Foundation is a future investigation only.
- **Clean Windows 10 & Windows 11 VMs** — Clean-VM testing without Python installed has been deferred (`B-2`); Windows 10 compatibility is not claimed from Windows 11 host or Windows Server 2025 CI testing.
- **v3.0.0 Scope & Pending Release** — `v3.0.0` is version-synchronized on `development/v3.0` only; no production `v3.0.0` ZIP has been built or published yet. Under approved Scope A (`OD-P26-01`), the Windows installer (`packaging/installer.iss`, `B-3` `PARTIAL` / Scope B `NO-GO`) is excluded from initial `v3.0.0`.
- **Manual accessibility testing (`B-5`)** — Live `NVDA`, `Narrator`, `Accessibility Insights`, Windows High Contrast, `Magnifier`, and physical `125%–200%` / mixed-DPI checks remain untested; Tkinter/ttk `8.6` exposes limited native UIA metadata.
- **Local native crash caveat (`B-1`)** — Historical intermittent `0xC0000008` (`STATUS_INVALID_HANDLE`) during `tk.Tk()` test teardown remains uncaptured without WinDbg/PDB native dumps (no production crash confirmed; not claimed eliminated).
- **Privileged NTFS tests** — 14 real symlink (`WinError 1314`), NTFS junction (`WinError 5`), and hard-link (`WinError 5`) tests remain skipped in unprivileged environments (unit/mock equivalents pass).
- **Frozen `.exe` click-through automation** — Startup, rendering, single-instance blocking, recovery banners, logging, and shutdown were verified on the frozen `.exe`; automated mouse-click walkthrough across all 7 views inside the frozen `.exe` remains a manual check.
- **POSIX persistent Undo & Quarantine** — Intentionally disabled (`NOT_UNDOABLE`) on Linux/macOS until directory-descriptor-relative restoration exists.

---

## License, Publisher & Trademark Notice

- **Publisher:** Rudra Bandekar
- **License:** Licensed under the **MIT License** — see [`LICENSE`](LICENSE). Third-party runtime notices are included in [`packaging/THIRD_PARTY_NOTICES.txt`](packaging/THIRD_PARTY_NOTICES.txt) and bundled inside `_internal\` of the Windows release.
- **Trademark attribution:** "Python" is a trademark or registered trademark of the Python Software Foundation. **Python File Organizer** (short name: **File Organizer**) is an independent open-source project by **Rudra Bandekar** and is not affiliated with, sponsored by, endorsed by, or certified by the Python Software Foundation. See the [Python Software Foundation Trademark Usage Policy](https://www.python.org/psf/trademarks/). No trademark registration or legal clearance is claimed for the project name.
