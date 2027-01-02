# Python File Organizer v3.0.0 (`development/v3.0` — Pending Release Build) User Guide

> **Note:** This guide documents **`v3.0.0` on `development/v3.0`** (version-synchronized; **pending final production build and publication — not yet released**).
>
> Looking for the published stable **`v2.0.0`** release? See [`USER_GUIDE.md`](../USER_GUIDE.md).

You do **not** need programming knowledge to use Python File Organizer. Everything runs **100% offline** on your computer with zero accounts, telemetry, or cloud uploads.

---

## 1. First Launch & Quick Tour

When you open the app, you land on **Home (Dashboard)**:
- Displays real metrics from saved operation history (and duplicate scan metrics after you run a scan).
- When recovery attention is required, Home displays `—` instead of misleading counts and guides you to **History**.
- Click **Take Quick Tour** (or **Tour** in the sidebar footer) to step through the 5-slide welcome walkthrough anytime. Press **`Esc`** to skip or close dialogs.
- Every screen also includes a **`?`** button in the top-right corner (or press **`F1`**) explaining what the screen does, how to use it, and what precautions to keep in mind.

---

## 2. Organizing Files (`Ctrl+2`)

1. Click **Browse...** (`Ctrl+O`) and pick a folder. Only **loose top-level files** directly inside that folder are organized — existing subfolders are left untouched.
2. Click **Open Folder** next to **Browse...** anytime to open the verified folder in File Explorer.
3. Choose **Duplicates** handling:
   - **Rename** *(recommended default)*: appends `_1`, `_2`, preserving compound extensions like `.tar.gz`.
   - **Skip**: leaves colliding files untouched in the source folder.
4. Inspect the live **Preview** table:
   - Click any row and click **Explain...** (or press **`Enter`** / double-click) to see why it matched a rule, was excluded, renamed, or skipped.
   - Expand **Search, Filter & Export Preview** to search, filter by Status or Category, or export visible rows to **CSV / JSON**. When filters are active, the collapsed header displays **`(N active)`** so hidden rows are never surprising.
   - If no folder is selected, no loose files exist, or filters hide all rows, an inline empty state offers the single matching next action (**Browse...**, **Open Folder**, or **Clear Filters**).
5. *(Recommended)* Click **Dry Run** (`Ctrl+D`) to simulate the entire plan with **zero changes on disk**.
6. Click **Organize** and review the confirmation dialog (target folder, duplicate policy, rename/skip counts, and Undo availability).
7. Watch live progress in the status bar and banner. Clicking **Cancel** stops safely after the current unavoidable step and rolls back moved files.
8. When finished, the completion banner stays visible at step **5 (Results)** with a **View in History** button until you manually click **Refresh**, run **Dry Run**, or change folders/rules.

---

## 3. Custom Rules (`Ctrl+7`) & Profiles (`Ctrl+6`)

- **Rules evaluation order:** Exclude rules (`E#`) run first, then Include rules (`I#`) sorted by priority (lower number first), then built-in fallback categories (`Images`, `Documents`, `Videos`, `Music`, `Archives`, `Programs`, `Others`).
- Use **+ Temp Exclusions** to skip partial browser downloads (`*.tmp`, `*.part`, `*.crdownload`, etc.).
- Use **Categories...** to create custom destination folders.
- Use the **Test Rule** panel (press **`Enter`** inside the filename or size box) to inspect exactly which rule matches a sample file and why.
- **Profiles** let you save, rename, update, apply, import, or export portable JSON bundles of rules and categories. Importing never auto-activates a profile.

---

## 4. Duplicate Finder (`Ctrl+3`) & Reversible Quarantine

- **Read-only detection:** Uses streamed **SHA-256** content hashing (identical bytes, not just similar filenames). Zero files are automatically selected or deleted.
- **Scan modes:**
  - Single-folder, non-recursive *(Windows)*: **Quarantine Selected** available.
  - Multi-folder or **Include subfolders (recursive)**: read-only reporting and CSV/JSON export only (Quarantine disabled to preserve same-volume Undo safety).
- **Hard links:** Shown as aliases (`*`) and locked from selection because removing an alias does not create an independent backup.
- **Search & Filters:** Displays **`Search & Filters (N active)`** even if collapsed. Whitespace and default values (`All sizes`, `All`) are not counted.
- **Quarantine (NOT permanent deletion):**
  - Pick copies using the checkbox column (`☐`) or press **`Space`** on a focused row.
  - Click **Quarantine Selected** and review the confirmation summary showing remaining verified physical copies per group, exact `From:` / `To:` paths, and Windows recovery journal details.
  - Files **move** into `<folder>\.file_organizer_quarantine\<operation_id>\` on the same volume — **disk space is not freed** while files remain quarantined.
  - After completion, use **View in History** or **Open Quarantine** (3-tier link/junction validated).

---

## 5. Storage Analytics (`Ctrl+4`)

- Read-only top-level analysis across **Overview**, **Categories**, **Extensions**, **Largest Files**, and **Age Distribution** tabs.
- Click **Open Folder** next to **Browse...** to open the verified folder in File Explorer.
- Export results as **CSV** or **JSON** anytime while idle.

---

## 6. History & Persistent Undo (`Ctrl+5`)

- Select any recorded operation to view a compact summary strip below the table (type, timestamp, outcome, moved/undone counts, honest Undo eligibility, destination note, and any error/recovery note).
- Contextual toolbar actions:
  - **View Details** (or **`Enter`** / double-click): opens the complete file-by-file record.
  - **Open Source**: opens the verified recorded source folder.
  - **Open Quarantine** / **Open Destination**: enabled only for quarantine records or single-category organization records with one unambiguous destination folder.
  - **Undo Selected**: opens a confirmation dialog showing the operation ID, type, folder, files to attempt, already-restored count, no-clobber/Partial Undo behavior, and recovery-journal guidance.
- **Important:** Undo is **not** guaranteed if files were moved, modified, locked, or deleted externally. Existing files at the original location are **never overwritten** — conflicting files are skipped and reported as **Partial Undo**.
- **Platform honesty:** Persistent Undo and Quarantine are **Windows-only** (`NOT_UNDOABLE` on Linux/macOS).

---

## 7. Settings (`Ctrl+9`)

- **Appearance & Motion:** Choose **System** *(default)*, **Light**, or **Dark**. The live effective theme is displayed below the toggle (`Active now: Light/Dark`). **Reduce animations** applies immediately to hover transitions, progress, charts, and toasts.
- **Duplicate Handling:** Default Organize policy (**Rename** or **Skip**).
- **Last Folder:** Displays the saved starting Organize folder (or `(none)`) and **Clear Saved Folder**.
- **Guided Tour, Help & Diagnostics:** Quick links to **Keyboard Shortcuts**, **Replay Quick Tour**, **Reset Checklist**, **Open Data Folder**, and **About**.

---

## 8. Keyboard Shortcuts

All global shortcuts below are ignored while typing inside text inputs or dropdowns:

| Group | Shortcut | Scope | Action |
|---|---|---|---|
| Navigation | `Ctrl+1` .. `Ctrl+9` | App window* | Switch views (`1` Home, `2` Organize, `3` Duplicates, `4` Analytics, `5` History, `6` Profiles, `7` Rules, `8` Help, `9` Settings) |
| Operations | `Ctrl+O` | App window* | Browse folder to organize |
| Operations | `Ctrl+R` | App window* | Refresh active screen (`Organize`, `History`, `Analytics`, `Duplicates`) |
| Operations | `Ctrl+D` | App window* | Run non-mutating **Dry Run** (never executes real Organize) |
| Help | `F1` | App window | Open contextual help for active screen |
| Focused Views | `Tab` / `Shift+Tab` | Active view | Move keyboard focus |
| Focused Views | `Enter` / `Space` | Focused control | Activate sidebar item, button, clickable Dashboard card, or checkbox |
| Focused Views | `Enter` / Double-click | List rows | Inspect details / edit rule / apply profile / run rule test |
| Focused Views | `Space` | Duplicates row | Toggle quarantine checkbox (single-folder non-recursive only) |
| Focused Views | `Delete` | Duplicates folder list | Remove highlighted folder from scan list (**never** deletes files on disk) |
| Dialogs | `Escape` | Open dialog | Close dialog without applying changes |

This full reference is also available offline inside the app under **Help & Learn → Keyboard shortcuts**.

---

## 9. Troubleshooting & Recovery

- **File locked / Permission denied:** Close any program using the file and check folder permissions, then retry.
- **Name collision error:** Click **Refresh** to rebuild the preview safely without overwriting existing files.
- **Startup recovery warning banner:** **Never delete `history.undo_journal.json`.** Restart the app to let startup recovery reconcile interrupted operations, or open **About → Open Logs Folder** to inspect redacted logs (`%LOCALAPPDATA%\FileOrganizer\logs\file-organizer.log`).
- **"Already Running" dialog:** Windows single-instance protection prevents concurrent writes to your data folder. Close the open window first.
- **SmartScreen "Unknown publisher":** Releases are currently **not digitally signed**, so Windows may display "Unknown publisher" and SmartScreen reputation warnings. Download only from `https://github.com/Rudra070707/Python-File-Organizer/releases` and verify file integrity with `Get-FileHash -LiteralPath "PATH_TO_FILE" -Algorithm SHA256` against the release's `SHA256SUMS.txt` (SHA-256 verifies file integrity, not publisher identity; antivirus scanning is separate).

---

## 10. Uninstallation & Data Preservation

- **Portable ZIP:** Close the app and delete the extracted folder.
- **Installer (when released):** Uninstall via Windows *Installed apps*. By design, uninstall **never deletes** `%LOCALAPPDATA%\FileOrganizer\` so settings, rules, profiles, history, recovery journals, and logs stay intact unless you remove that folder manually.

---

## 11. Current Limitations (`3.0.0` — Pending Release Build)

- Version-synchronized on `development/v3.0` (`3.0.0`), but **no production `3.0.0` ZIP has been built or published yet**; `v2.0.0` remains the latest published stable release. Under approved Scope A (`OD-P26-01`), the initial `v3.0.0` release is planned as a **portable Windows x64 ZIP only** (Windows installer excluded) and unsigned with published SHA-256 checksums under `B-4` Option C (SignPath Foundation remains a future investigation, not yet applied).
- Owner approved retaining `Python File Organizer` / `File Organizer` published by `Rudra Bandekar` with PSF trademark attribution under `B-7` Option 3 (no legal trademark clearance claimed; commercial use of `"Python"` requires PSF approval).
- Clean Windows 10/11 VM testing (`B-2`, deferred), elevated local NTFS runs (on GitHub Actions `windows-2025-vs2026` — Windows Server 2025 x64 — pre-sync Run `53314498625` at `3bda1b8` passed `5/5` jobs across Python `3.11`–`3.13`: Python `3.11` `597 passed, 1 skipped` [transient `init.tcl`], `-O` `48 passed, 1 skipped, 1 warning` [transient `tk.tcl` skip, expected `PytestConfigWarning`]; Python `3.12` `598 passed`, `-O` `48 passed, 1 skipped, 1 warning` [transient `tcl_findLibrary` skip, expected `PytestConfigWarning`]; Python `3.13` `597 passed, 1 skipped` [transient `init.tcl`], `-O` `49 passed, 1 warning` [expected `PytestConfigWarning`]; prior baseline Run `52905114730` at `f03655c` ran `588/588` with all `14/14` NTFS link tests passing), live OS installer lifecycle testing (`B-3` — Inno Setup `6.7.4` compiles and passes a `37/37` compiled PascalScript harness, but live install/reinstall/upgrade/downgrade/silent/Restart Manager/uninstall remains untested; installer excluded from Scope A), manual accessibility testing (`B-5` — live `NVDA`, `Narrator`, `Accessibility Insights`, Windows High Contrast, `Magnifier`, and physical `125%–200%` / mixed-DPI testing; full WCAG 2.2 AA certification is not claimed), and the historical local WinDbg/PDB native crash-dump caveat (`B-1` — no production crash confirmed) remain open disclosures.
- Accessibility implementation limits: Tkinter/ttk `8.6` exposes limited native Windows UIA metadata, `theme.py` uses System DPI rather than Per-Monitor v2, and Windows High Contrast (`SPI_GETHIGHCONTRAST`) is not yet queried.
- Persistent Undo and Duplicate Quarantine are Windows-only.
