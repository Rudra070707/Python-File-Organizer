# Python File Organizer v2.0.0 — User Guide

> New to Python File Organizer? You do **not** need any programming knowledge to use this app.
> Looking for the project overview or source-code documentation? Return to [`README.md`](README.md).

---

## Table of Contents

1. [Introduction](#1-introduction)
2. [Downloading](#2-downloading)
3. [Installation](#3-installation)
4. [First Launch](#4-first-launch)
5. [Organizing Files](#5-organizing-files)
6. [Storage Analytics](#6-storage-analytics)
7. [Duplicate Finder](#7-duplicate-finder)
8. [Safe Quarantine](#8-safe-quarantine)
9. [History and Undo](#9-history-and-undo)
10. [Profiles and Rules](#10-profiles-and-rules)
11. [Settings](#11-settings)
12. [Keyboard Shortcuts](#12-keyboard-shortcuts)
13. [Application Data](#13-application-data)
14. [Troubleshooting](#14-troubleshooting)
15. [Uninstallation](#15-uninstallation)
16. [Known Limitations](#16-known-limitations)

---

## 1. Introduction

**Python File Organizer** is a desktop tool that helps you tidy up messy folders (like `Downloads` or your Desktop), inspect what takes up space, find exact duplicate files, and undo changes safely.

- **Who it is for:** Everyday Windows users, students, office workers, and developers.
- **Completely offline:** Your files stay on your computer — nothing is uploaded anywhere.
- **Safe by default:** Existing files are **never** overwritten, and Duplicate Finder never permanently deletes files.
- **Supported platform:** Designed and tested as a standalone app on **Windows 11 x64**. The source version also runs on Linux and macOS, though persistent Undo and Duplicate Quarantine are Windows-only.

---

## 2. Downloading

Download the app **only** from the official GitHub release:

- **Release page:** https://github.com/Rudra070707/Python-File-Organizer/releases/tag/v2.0.0
- **Direct archive filename:** `FileOrganizer-v2.0.0-Windows.zip` (`11,624,266` bytes)
- **Checksum file:** `SHA256SUMS.txt` (`199` bytes)

### Verify Your Download (Recommended)

After downloading both files into the same folder, open **PowerShell** and run:

```powershell
Get-FileHash -Path .\FileOrganizer-v2.0.0-Windows.zip -Algorithm SHA256
```

The printed hash must match:

```text
a3bc8ed3a7c6f67f495268511e84abea1f383d7ab7c7e56f4acde30e96dbbf09
```

### About the Windows SmartScreen Warning

Because `FileOrganizer.exe` is currently **unsigned** (no commercial code-signing certificate), Windows Defender SmartScreen may show a blue **"Windows protected your PC" / "Unknown publisher"** warning the first time you run it. If you downloaded it from the official release page above and verified the SHA-256 checksum, click **More info** → **Run anyway**.

*(Always keep backups of important folders before organizing or quarantining files.)*

---

## 3. Installation

1. Right-click **`FileOrganizer-v2.0.0-Windows.zip`** and choose **Extract All...**.
2. Choose a convenient location (for example, `C:\Users\<YourName>\Apps\FileOrganizer\`).
3. Open the extracted **`FileOrganizer`** folder.
4. Keep the **`_internal`** folder right next to **`FileOrganizer.exe`** — the app needs the runtime files inside `_internal` to start.
5. Double-click **`FileOrganizer.exe`** to launch.

No Python installation or administrator rights are required.

---

## 4. First Launch

When the window opens (**`File Organizer v2.0.0`**), you will see:

- **Left sidebar** with 7 screens: **Organize**, **Analytics**, **Duplicates**, **History**, **Profiles**, **Rules**, and **Settings**.
- **Main content area** showing summary cards, action buttons, filters, and a table for the active screen.
- **Bottom status bar** with progress feedback and operation messages.

On first launch, Python File Organizer creates its data folder automatically when needed under:

```text
%LOCALAPPDATA%\FileOrganizer\
```

*(See [Chapter 13 — Application Data](#13-application-data) for the full folder layout.)*

---

## 5. Organizing Files

Open **Organize** (`Ctrl+1`) to sort loose files in a folder into category subfolders.

![Organize view in Light theme](assets/screenshots/v2/v2-organize-light.png)

> **Important:** Organizing only checks files **directly inside** the selected folder. Subfolders and files nested inside them are left untouched.

### Default Categories

| Folder | Common Extensions |
|---|---|
| `Images` | `.jpg`, `.jpeg`, `.png`, `.gif`, `.bmp`, `.webp`, `.svg`, `.ico`, `.tiff`, `.tif`, `.avif`, `.heic`, `.heif`, `.raw`, `.cr2`, `.cr3`, `.nef`, `.arw` |
| `Documents` | `.pdf`, `.doc`, `.docx`, `.txt`, `.rtf`, `.odt`, `.xls`, `.xlsx`, `.csv`, `.ppt`, `.pptx`, `.odp`, `.ods`, `.md`, `.markdown`, `.log` |
| `Videos` | `.mp4`, `.mkv`, `.avi`, `.mov`, `.wmv`, `.flv`, `.webm`, `.m4v`, `.3gp`, `.mpeg`, `.mpg`, `.mts`, `.m2ts` |
| `Music` | `.mp3`, `.wav`, `.aac`, `.flac`, `.ogg`, `.m4a`, `.wma`, `.opus`, `.aiff`, `.alac` |
| `Archives` | `.zip`, `.rar`, `.7z`, `.tar`, `.gz`, `.bz2`, `.xz`, `.tgz`, `.tbz2`, plus compound extensions (`.tar.gz`, `.tar.bz2`, `.tar.xz`, `.tar.zst`, `.tar.lz`, `.tar.lzma`) |
| `Programs` | `.exe`, `.msi`, `.bat`, `.cmd`, `.sh`, `.ps1`, `.py`, `.pyw`, `.c`, `.h`, `.cpp`, `.cc`, `.cxx`, `.hpp`, `.java`, `.jar`, `.js`, `.jsx`, `.ts`, `.tsx`, `.html`, `.htm`, `.css`, `.scss`, `.sass`, `.php`, `.go`, `.rs`, `.rb`, `.swift`, `.kt`, `.kts`, `.dart`, `.lua`, `.sql`, `.json`, `.xml`, `.yml`, `.yaml` |
| `Others` | Any unrecognized extension, or files without an extension |

### Step-by-Step Workflow

1. Click **Browse...** (`Ctrl+O`) and pick the folder you want to organize.
2. **Review the Preview:** The table lists every planned file move — its **File Name**, **Ext**, **Category**, **Destination**, **Rule / Source**, **Status**, **Size**, and **Details**.
   - Use **Search**, **Status**, and **Cat** dropdowns (or **Clear**) to filter rows.
   - Select any row and click **Explain...** (or press `Enter` / double-click) to see why it matched a rule, was excluded, renamed, or skipped.
   - Click **Export CSV** or **Export JSON** to save the preview report.
3. **Choose Duplicate Handling** using the **Duplicates** dropdown:
   - **rename** (default): If `photo.jpg` already exists in `Images\`, saves the incoming file as `photo_1.jpg`, `photo_2.jpg`, etc. (compound extensions like `backup_1.tar.gz` are preserved).
   - **skip**: Leaves the colliding file untouched in the source folder.
4. **Simulate with Dry Run (Recommended):** Click **Dry Run** (`Ctrl+D`). The app simulates the entire plan and reports what would happen **without moving any files**.
5. **Organize:** Click **Organize** and review the confirmation dialog before proceeding.
6. **Cancel if needed:** Click **Cancel** while an operation is running to stop cooperatively.
7. Click **Refresh** (`Ctrl+R`) if the folder contents changed outside the app.

---

## 6. Storage Analytics

Open **Storage Analytics** (`Ctrl+2`) for a **read-only** breakdown of disk usage (never moves or modifies files).

![Storage Analytics view in Light theme](assets/screenshots/v2/v2-analytics-light.png)

1. Select a folder with **Browse...**.
2. Click **Analyze** (click **Cancel** anytime on large folders).
3. Explore the five tabs:
   - **Overview** — Visual charts summarizing storage by category, file age distribution, and top extensions by logical size.
   - **Categories** — Breakdown of file counts and logical bytes per category.
   - **Extensions** — Size and count breakdown by file extension (filterable).
   - **Largest Files** — Largest top-level files, filterable by category and extension.
   - **Age Distribution** — How recently files were modified (e.g., under 7 days, 7–30 days, up to more than 365 days).
4. Click **Export CSV** or **Export JSON** to save your report.

*Note: Analytics measures **logical** file size (`st_size`) of top-level files directly inside the chosen folder.*

---

## 7. Duplicate Finder

Open **Duplicate Finder** (`Ctrl+3`) to locate **exact** content duplicates. Scanning is strictly **read-only** — it never deletes, moves, or modifies files.

![Duplicate Finder view in Dark theme](assets/screenshots/v2/v2-duplicates-dark.png)

### How Exact Matching Works

1. Files are grouped by exact byte length first (files with a unique size are skipped without reading their contents).
2. Remaining candidates are hashed in `1 MiB` chunks using **SHA-256** while verifying each file wasn't changed mid-scan.
3. Hard-link aliases (two directory entries pointing to the exact same physical file) are classified separately so they are not miscounted as extra reclaimable copies.

### Four Scan Modes

Non-recursive scanning is the default. Check **Include subfolders** only when you want nested folders included.

| Mode | Folders | `Include subfolders` | Quarantine Available? |
|---|---|---|---|
| **Single-folder, non-recursive** | 1 | Off (default) | **Yes** (Windows only) |
| **Single-folder, recursive** | 1 | On | No |
| **Multi-folder, non-recursive** | 2+ | Off (default) | No |
| **Multi-folder, recursive** | 2+ | On | No |

### Running a Scan

1. Click **Add Folder...** (or **Add Multiple...**, clicking **Cancel** when you are done adding folders). Press `Delete` or click **Remove** / **Clear Folders** to adjust the list.
2. Optionally check **Include subfolders**.
3. Click **Start Scan** (use **Cancel** to stop early).
4. Filter results using **Search**, **Min**, **Group**, or **Reset**.
5. Click **Details** (or double-click a row) to inspect a file, or **Diagnostics** to review skipped links, permission errors, and partial-result warnings.
6. Click **Export CSV** or **Export JSON** to save the report (exports are disabled if results become stale after changing folders or quarantining files).

> **Partial Results:** If a folder cannot be read, a link/junction is skipped, or a file changes mid-scan, the scan is marked **PARTIAL**. Check **Diagnostics** — do not assume no other duplicates exist in skipped folders.

For exact CSV/JSON column schemas and advanced diagnostics, see [`docs/DUPLICATE_FINDER.md`](docs/DUPLICATE_FINDER.md).

---

## 8. Safe Quarantine

Python File Organizer has **no permanent Delete button**. Instead, on **Windows**, eligible duplicates from a **single-folder, non-recursive** scan can be moved to a reversible quarantine folder.

- **Restrictions:** Disabled for multi-folder scans, recursive scans, POSIX systems, stale results, or when an unresolved recovery journal exists.
- **Safety guarantee:** Every scan starts with **zero** files checked. You must select copies explicitly using the **Pick** column (`☐` / `☑`), `Space`, or **Toggle Select**. At least **one physically distinct verified copy** must always remain unselected in every group. Hard-link aliases cannot be selected as duplicate copies.
- **How to quarantine:**
  1. Select the copies you want to move aside.
  2. Click **Quarantine Selected** and confirm the dialog.
  3. Selected files are moved to:
     ```text
     <your_folder>\.file_organizer_quarantine\<operation_id>\<filename>
     ```
  4. Click **Open Quarantine** to view the folder.
- **How to restore quarantined files:** Open **History** (`Ctrl+4`), select the Quarantine operation, and click **Undo Selected**.

---

## 9. History and Undo

Open **History** (`Ctrl+4`) to review completed organization and quarantine operations.

![History and Undo view in Light theme](assets/screenshots/v2/v2-history-light.png)

- **Persistent Undo (Windows only):** Completed operations are saved across restarts in `history.json` alongside file/folder identity metadata so you can close the app and undo later.
- **Filtering & exports:** Use **Search**, **Filter**, **Clear**, **View Details** (`Enter` or double-click), **Export CSV**, or **Export JSON**.
- **Undoing an operation:** Select an eligible row and click **Undo Selected**.
- **Conflicts:** If another file now occupies an original path, **Undo will NOT overwrite it**. That file is skipped and the operation is marked partially undone so no data is lost.
- **Recovery journal warnings:** Before restoring files, the app writes a safety journal (`history.undo_journal.json`). If a previous Undo was interrupted or the journal is corrupted, a warning banner appears and persistent Undo is disabled to protect your files. **Do not delete `history.undo_journal.json`** — review the warning and check the log file before taking action.
- **POSIX note:** Persistent Undo and Quarantine are intentionally disabled on Linux and macOS (`NOT_UNDOABLE`).

---

## 10. Profiles and Rules

### Custom Rules (`Ctrl+6`)

![Custom Rules view in Light theme](assets/screenshots/v2/v2-rules-light.png)

Customize how files are categorized or excluded without editing any code:

- **Evaluation order:** Exclusions (`E#`) run **first**, then custom Include rules (`I#`) ordered by priority (lower number runs first), then **Built-in Defaults (Fallback)**.
- **Six rule types:**
  1. `extension` — match a file extension (supports compound extensions)
  2. `filename_exact` — exact filename match
  3. `filename_contains` — substring match
  4. `filename_glob` — wildcard pattern (e.g., `invoice_*.pdf`)
  5. `hidden_file` — match hidden files
  6. `size_range` — inclusive min/max file size in bytes
- **Toolbar controls:** **Add Rule**, **Edit**, **Enable / Disable**, **Move Up**, **Move Down**, **Delete**, **+ Temp Exclusions** (adds common temporary file exclusions like `*.tmp`, `*.part`, `*.crdownload`, `*.download`), and **Categories...** (manage custom category folder names).
- **Test Rule tab:** Enter a sample **File**, **Size**, and optional **Hidden** flag and click **Test** (or press `Enter`) to preview which rule matches before organizing.

### Organization Profiles (`Ctrl+5`)

![Organization Profiles view in Light theme](assets/screenshots/v2/v2-profiles-light.png)

Save and reuse sets of rules and custom categories:

- **Controls:** **New Profile**, **Apply**, **Rename**, **Edit Desc.**, **Update Rules**, **Delete**, **Import...**, **Export...**, and **+ Starter Profiles**.
- **Safety note:** Importing a profile JSON file **never** auto-activates it — you explicitly choose when to click **Apply**.
- **Drift awareness:** If you edit rules after applying a profile, the active profile status reflects that it has been modified so you always know whether your live rules match the saved profile.

---

## 11. Settings

Open **Settings** (`Ctrl+7`) to configure preferences (saved automatically across restarts):

![Settings view in Light theme](assets/screenshots/v2/v2-settings-light.png)

- **Appearance:** **System** (reads Windows app theme; falls back to Light elsewhere), **Light**, or **Dark**.
- **Duplicate Handling:** Default strategy — **Rename (append `_1`, `_2`, preserving compound extensions)** or **Skip (leave colliding file untouched in source folder)**.
- **Last Folder:** Displays the saved last-used folder with a **Clear Saved Folder** button.
- **Application Logs:** Written automatically to `%LOCALAPPDATA%\FileOrganizer\logs\file-organizer.log` (rotates at `1 MiB`, keeping up to `3` backups; user file paths are redacted to basenames for privacy).

---

## 12. Keyboard Shortcuts

Global shortcuts work whenever your cursor is **not** inside a text-input box:

| Shortcut | Action |
|---|---|
| `Ctrl+O` | Browse for a folder to organize |
| `Ctrl+R` | Refresh / re-run the current view |
| `Ctrl+D` | Run **Dry Run** on the current Organize folder |
| `Ctrl+1` | Open **Organize** |
| `Ctrl+2` | Open **Storage Analytics** |
| `Ctrl+3` | Open **Duplicate Finder** |
| `Ctrl+4` | Open **History** |
| `Ctrl+5` | Open **Profiles** |
| `Ctrl+6` | Open **Rules** |
| `Ctrl+7` | Open **Settings** |

Context shortcuts inside lists and tables:

| Location | Key / Action | Effect |
|---|---|---|
| Duplicate Finder folder list | `Delete` | Remove selected folder |
| Duplicate Finder results table | `Space` | Toggle quarantine checkbox on selected row |
| Duplicate Finder results table | Double-click | Open selected file |
| Organize, History, Profiles, Rules tables | `Enter` / Double-click | Explain / view details / edit selected item |
| Rules → **Test Rule** inputs | `Enter` | Run the rule tester |

---

## 13. Application Data

On Windows, Python File Organizer stores its data separately from the program folder under:

```text
%LOCALAPPDATA%\FileOrganizer\
├── settings\
│   └── settings.json
├── history\
│   ├── history.json
│   └── history.undo_journal.json       (present during/after interrupted Undo)
├── rules\
│   └── rules.json
├── profiles\
│   ├── profiles.json
│   └── profiles.apply_journal.json     (present during interrupted profile apply)
└── logs\
    └── file-organizer.log              (rotating, max 1 MiB × 3 backups)
```

*(On Linux/macOS source runs: `$XDG_DATA_HOME/FileOrganizer`, defaulting to `~/.local/share/FileOrganizer`.)*

If a JSON file becomes corrupted, the app automatically preserves the broken copy as a `.corrupt.<timestamp>.bak` backup and recovers safely instead of crashing.

---

## 14. Troubleshooting

| Issue | Cause & What to Do |
|---|---|
| **App does not start** | Extract the entire ZIP and verify `_internal\` sits in the same folder as `FileOrganizer.exe`. Check `%LOCALAPPDATA%\FileOrganizer\logs\file-organizer.log`. |
| **SmartScreen warning** | `FileOrganizer.exe` is unsigned. Confirm you downloaded from the official GitHub release and verified `SHA256SUMS.txt`, then click **More info** → **Run anyway**. |
| **Missing application files / DLL error** | Re-extract `FileOrganizer-v2.0.0-Windows.zip` cleanly — do not copy `FileOrganizer.exe` alone. |
| **"Already Running" message** | Windows single-instance protection blocks a second window sharing `%LOCALAPPDATA%\FileOrganizer\`. Close the existing window and try again. |
| **Folder access denied** | Choose a folder your Windows user account can read/write (avoid protected system folders). |
| **Files skipped during scanning** | Symlinks, Windows NTFS junctions, and reparse points below the selected root are skipped for safety. In Duplicate Finder, click **Diagnostics** to see exact reasons. |
| **Incomplete / `PARTIAL` scan results** | One or more folders/files were unreadable or changed during scanning. Review **Diagnostics** before trusting completeness. |
| **Undo conflicts** | A file already exists at the original location. Undo refuses to overwrite it — move or rename the blocking file manually, then retry. |
| **Recovery journal warning** | Do **not** delete `history.undo_journal.json`. Inspect the banner and `file-organizer.log` first to avoid losing recovery state. |
| **Export problems** | Ensure the destination folder is writable and not a symlink/junction. Duplicate Finder disables export when results are stale — re-run the scan first. |

---

## 15. Uninstallation

1. Close Python File Organizer completely (confirm it is no longer running in Task Manager).
2. Delete the extracted **`FileOrganizer`** folder where you unpacked the ZIP.
3. *(Optional)* To remove all saved user data, delete:
   ```text
   %LOCALAPPDATA%\FileOrganizer\
   ```
   > **Warning:** Deleting `%LOCALAPPDATA%\FileOrganizer\` permanently removes your saved **settings, custom rules, profiles, operation history (and Undo records), and logs**. It does **not** delete your organized folders or files inside `.file_organizer_quarantine\`.

---

## 16. Known Limitations

- **Unsigned Windows executable:** SmartScreen may display an "Unknown publisher" warning; verify `SHA256SUMS.txt` before running.
- **Clean Windows VM testing:** Automated clean-VM verification on Windows 10 x64 and Windows 11 x64 without Python installed has not yet been completed; Windows 10 compatibility is not claimed from Windows 11 testing.
- **Privileged NTFS tests:** 14 real symlink (`WinError 1314`), NTFS junction (`WinError 5`), and hard-link (`WinError 5`) tests were skipped in unprivileged sandbox environments (mock/unit equivalents pass).
- **Frozen executable click-through testing:** Startup, rendering, single-instance protection, corruption/WAL recovery, logging, and clean shutdown were verified on the frozen binary, but an automated mouse-click walkthrough across all 7 views inside the frozen `.exe` was not performed.
- **POSIX platform restrictions:** Persistent Undo and Duplicate Quarantine are intentionally disabled (`NOT_UNDOABLE`) on Linux and macOS.
- **Scope limits:** File organization is non-recursive (top-level files only), does not watch folders in the background, and never permanently deletes duplicate files.

---

*Return to [`README.md`](README.md) · Advanced Duplicate Finder schemas: [`docs/DUPLICATE_FINDER.md`](docs/DUPLICATE_FINDER.md) · Security Policy: [`SECURITY.md`](SECURITY.md)*
