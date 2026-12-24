# Python File Organizer

A lightweight desktop application built with **Python and Tkinter** that automatically organizes files into categorized folders based on their file extensions.

The application provides a clean graphical interface for selecting a folder, previewing its contents, organizing files safely, and undoing the most recent organization operation.

It is designed to be **simple, offline, dependency-free at runtime, and safe against accidental file overwrites**.

> **Latest stable release: `v2.0.0`** (`development/v2.0` branch — Windows standalone ZIP built with PyInstaller; unsigned binary, see SmartScreen note below)
>
> **Previous stable release:** `v1.0.0` (preserved as `FileOrganizer-v1.0.0-Windows.zip`)

---

## Features

### Core (v1.0.0 and v2.0)

* Clean desktop graphical interface built with Python and Tkinter (Light, Dark, and System themes in v2.0 dev)
* Select any local folder, preview planned moves, and confirm before moving files
* Automatic extension-based categorization (plus compound extensions like `.tar.gz`), with unknown types placed in `Others`
* Safe duplicate filename handling (`photo.jpg` → `photo_1.jpg`) and optional Skip strategy *(v2.0 dev)*
* No-clobber file movement with rollback protection on filesystem errors
* Offline, standard-library-only runtime (no third-party runtime dependencies)
* Windows standalone one-folder executable built with PyInstaller

### Additional Features on `development/v2.0` *(unreleased)*

* **Modular architecture:** `src/core/`, `src/services/`, `src/infrastructure/`, `src/presentation/`
* **Dry Run, progress reporting, and cooperative cancellation** for organization workflows
* **Custom Rules & Exclusions** (`Ctrl + 6`) and **Organization Profiles** (`Ctrl + 5`) with import/export
* **Storage Analytics** (`Ctrl + 2`): read-only breakdown by category, extension, and largest files with CSV/JSON export
* **Exact Duplicate Finder** (`Ctrl + 3`): read-only streamed SHA-256 detection supporting single-folder, multi-folder, and opt-in recursive scans, directory diagnostics, CSV/JSON export, and safe reversible single-folder quarantine on Windows — see [docs/DUPLICATE_FINDER.md](docs/DUPLICATE_FINDER.md)
* **Persistent History & Undo** (`Ctrl + 4`, Windows only): atomic JSON history, write-ahead recovery journal (`history.undo_journal.json`), search/filter/export, and cross-process single-instance protection
* **Settings** (`Ctrl + 7`): persisted theme and duplicate-handling preferences plus rotating logs

---

## Screenshots *(v1.0.0 UI Baseline)*

### Main Window

![Python File Organizer - Main Window](assets/screenshots/main-window.png)

### File Preview

![Python File Organizer - Preview](assets/screenshots/preview.png)

### Organized Files

![Python File Organizer - Organized Files](assets/screenshots/organized-files.png)

### Undo Operation

![Python File Organizer - Undo](assets/screenshots/undo.png)

---

## Download

### Windows (`v2.0.0` — Latest Release)

Download the standalone Windows package from the verified GitHub Releases page:

* **Repository:** https://github.com/Rudra070707/Python-File-Organizer
* **Release page:** https://github.com/Rudra070707/Python-File-Organizer/releases/tag/v2.0.0
* **Release archive:** `FileOrganizer-v2.0.0-Windows.zip` (`11,624,266` bytes)
* **Checksum manifest:** `SHA256SUMS.txt`
* **ZIP SHA-256:** `a3bc8ed3a7c6f67f495268511e84abea1f383d7ab7c7e56f4acde30e96dbbf09`
* **Executable SHA-256:** `f4951fd0b0dda0d1143d68394c84bec85d10eae0185816691c6fd69437fde575`

*(Historical release: `FileOrganizer-v1.0.0-Windows.zip` remains available on the [v1.0.0 release page](https://github.com/Rudra070707/Python-File-Organizer/releases/tag/v1.0.0).)*

### Installation & First Launch

1. Download `FileOrganizer-v2.0.0-Windows.zip` and `SHA256SUMS.txt` from the release page above.
2. Verify the archive checksum in PowerShell:

   ```powershell
   Get-FileHash -Path .\FileOrganizer-v2.0.0-Windows.zip -Algorithm SHA256
   ```

   Confirm it matches `a3bc8ed3a7c6f67f495268511e84abea1f383d7ab7c7e56f4acde30e96dbbf09`.
3. Extract the entire ZIP archive (keep `_internal\` alongside `FileOrganizer.exe`).
4. Open the extracted `FileOrganizer` folder and run:

   ```text
   FileOrganizer\FileOrganizer.exe
   ```

5. **SmartScreen notice:** `FileOrganizer.exe` is currently **unsigned**. Windows Defender SmartScreen may display an "Unknown publisher" warning on first launch — only proceed after verifying the download source and SHA-256 checksum above.
6. No global Python installation is required for the standalone Windows release. On first launch, user data (settings, rules, profiles, history, logs) is stored under `%LOCALAPPDATA%\FileOrganizer\`.

### Quick Troubleshooting

* **Missing DLL / Tcl error:** Ensure you extracted the complete ZIP and did not move `FileOrganizer.exe` outside its folder (it requires `_internal\`).
* **"Already Running" dialog:** Windows single-instance protection prevents two processes from modifying the same `%LOCALAPPDATA%\FileOrganizer\` data directory. Close the existing window first.
* **Recovery banner on startup:** Do not delete `history.undo_journal.json`; review the warning notice before retrying persistent Undo.

---

## Documentation & Handover Guides

* [Duplicate Finder Guide](docs/DUPLICATE_FINDER.md)
* [Portfolio Showcase](docs/PORTFOLIO_SHOWCASE.md)
* [Resume Project Entry](docs/RESUME_PROJECT_ENTRY.md)
* [Project Handover Guide](docs/PROJECT_HANDOVER.md)
* [Security Policy](SECURITY.md)
* [Third-Party Notices](packaging/THIRD_PARTY_NOTICES.txt)

---

## File Categories

| Category            | Extensions                                                                                                                                                                                                           |
| ------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Images**    | `.jpg`, `.jpeg`, `.png`, `.gif`, `.bmp`, `.webp`, `.svg`, `.ico`, `.tiff`, `.tif`, `.avif`, `.heic`, `.heif`, `.raw`, `.cr2`, `.cr3`, `.nef`, `.arw`                                                               |
| **Documents** | `.pdf`, `.doc`, `.docx`, `.txt`, `.rtf`, `.odt`, `.xls`, `.xlsx`, `.csv`, `.ppt`, `.pptx`, `.odp`, `.ods`, `.md`, `.markdown`, `.log`                                                                                |
| **Videos**    | `.mp4`, `.mkv`, `.avi`, `.mov`, `.wmv`, `.flv`, `.webm`, `.m4v`, `.3gp`, `.mpeg`, `.mpg`, `.mts`, `.m2ts`                                                                                                            |
| **Music**     | `.mp3`, `.wav`, `.aac`, `.flac`, `.ogg`, `.m4a`, `.wma`, `.opus`, `.aiff`, `.alac`                                                                                                                                   |
| **Archives**  | `.zip`, `.rar`, `.7z`, `.tar`, `.gz`, `.bz2`, `.xz`, `.tgz`, `.tbz2`, plus compound extensions (`.tar.gz`, `.tar.bz2`, `.tar.xz`, `.tar.zst`, `.tar.lz`, `.tar.lzma`)                                                |
| **Programs**  | `.exe`, `.msi`, `.bat`, `.cmd`, `.sh`, `.ps1`, `.py`, `.pyw`, `.c`, `.h`, `.cpp`, `.cc`, `.cxx`, `.hpp`, `.java`, `.jar`, `.js`, `.jsx`, `.ts`, `.tsx`, `.html`, `.htm`, `.css`, `.scss`, `.sass`, `.php`, `.go`, `.rs`, `.rb`, `.swift`, `.kt`, `.kts`, `.dart`, `.lua`, `.sql`, `.json`, `.xml`, `.yml`, `.yaml` |
| **Others**    | File types not recognized by the organizer (including files without extensions)                                                                                                                                      |

---

## Application Workflow

The application follows a simple workflow:

```text
Select Folder
     |
     v
Preview Files
     |
     v
Review Categories
     |
     v
Organize Files
     |
     v
Confirm Operation
     |
     v
Files Moved Safely
     |
     v
Undo if Required
```

---

## Preview

Before moving anything, the application can generate a preview showing:

* Total number of files
* Number of files in each category
* Individual filenames
* The category assigned to each file

Example:

```text
File Organization Preview
=========================

Total files: 5

Category Summary
----------------
Images       1
Documents    1
Music        1
Videos       1
Others       1

Files
-----

photo.jpg
    -> Images

document.pdf
    -> Documents

song.mp3
    -> Music
```

The preview does **not** modify any files.

---

## Duplicate Filename Handling

Existing files are never overwritten.

If a destination already contains:

```text
photo.jpg
```

the organizer automatically generates:

```text
photo_1.jpg
```

If that also exists:

```text
photo_2.jpg
```

and so on until an available filename is found.

This prevents accidental data loss and is covered by the automated test suite.

---

## Undo

The application records the most recent organization operation during the current application session.

After organizing files, **Undo** can restore the moved files to their original locations.

### Important *(v1.0.0 vs. `development/v2.0`)*

* **In `v2.0.0` (Windows only):** Organization and single-folder Duplicate Quarantine operations are **persistently** recorded in `%LOCALAPPDATA%\FileOrganizer\history\history.json` with a write-ahead recovery journal (`history.undo_journal.json`) and verified-handle restoration. Persistent Undo is intentionally disabled on POSIX.
* **In stable `v1.0.0`:** Only the most recent organization operation can be undone; Undo history exists only during the current application session and is not persisted after closing the application.
* Always keep backups of critical folders before organizing or quarantining files.
* Existing files at the original location are never overwritten.
* Transient `OSError` failures while checking remaining Undo items preserve retryable records; `undo_organization()` still fails closed on retry.
* If an undo conflict occurs, the application avoids overwriting the existing file.

---

## Safe File Operations

The organizer is designed to avoid destructive file operations.

### No-Clobber File Movement

File moves, rollback, and undo do not rely on `shutil.move()` (which can silently overwrite existing files on Windows/POSIX or move a file inside a directory created in a race window):

* **Windows (same volume):** uses `os.rename()`, which is atomic and fails with `FileExistsError` (WinError 183) if a file, directory, symlink, or junction already exists at the destination.
* **POSIX (same filesystem):** uses `os.link()` + identity-verified `os.unlink()`, which fails atomically with `FileExistsError` (`EEXIST`) without replacing an existing entry.
* **Cross-volume (`EXDEV` / WinError 17) or filesystems without hard links (`ENOTSUP`, `EOPNOTSUPP`, `EMLINK`):** opens the source without following symlinks/junctions (`O_NOFOLLOW` on POSIX; Win32 `CreateFileW` with `FILE_FLAG_OPEN_REPARSE_POINT`, omitting `FILE_SHARE_DELETE`, and checking handle reparse tags on Windows), creates the destination exclusively with `O_CREAT | O_EXCL`, copies in chunks, flushes and calls `os.fsync()`, verifies size, checks source identity/size/mtime before unlinking the source, deletes any partial destination only after verifying its `(st_dev, st_ino)` identity, and removes the newly created copy (identity-checked) if unlinking the source fails.

### Symbolic Links and Windows Junctions

The explicitly selected root directory is treated as a trusted boundary even if it is itself a symbolic link or Windows NTFS junction (such as a relocated Windows `Downloads` folder). Symbolic links and junctions (`Path.is_junction()` on Python 3.12+, with an `os.lstat()` reparse-tag fallback on older Windows Python versions) **below** that selected root are rejected for source files, category directories, and descendant parent directories in rollback/undo to guard against escaping the selected folder. Non-mount-point reparse points (such as OneDrive cloud placeholders) are not rejected.

### Fail-Closed Path Checks

Destination collision checks, post-move source verification, and undo/rollback checks fail closed if the filesystem raises an `OSError` while inspecting a path.

### Residual Filesystem Race Limitations

User-space path validation before a syscall cannot eliminate every concurrent race with another process that replaces a directory with a symlink/junction between validation and the OS operation. Identity-checked cleanup (`lstat()` followed by `unlink()`) is also not an atomic OS conditional-unlink syscall. Cross-volume moves rely on identity checks between copy and unlink rather than a single cross-device atomic syscall.

### Organization Failure

If a filesystem error occurs after some files have already been moved, the application attempts to roll back previously completed moves.

### Undo Conflicts

If a file already exists at its original location, the organizer does not overwrite it.

---

## Keyboard Shortcuts

### `development/v2.0` *(unreleased)*

| Shortcut     | Action                  |
| ------------ | ----------------------- |
| `Ctrl + O` | Select folder to organize |
| `Ctrl + R` | Refresh / re-run current view |
| `Ctrl + D` | Run Dry Run |
| `Ctrl + 1` | Organize view |
| `Ctrl + 2` | Storage Analytics view |
| `Ctrl + 3` | Duplicate Finder view |
| `Ctrl + 4` | History & Undo view |
| `Ctrl + 5` | Profiles view |
| `Ctrl + 6` | Rules view |
| `Ctrl + 7` | Settings view |

*(In the stable `v1.0.0` release: `Ctrl + O` select folder, `Ctrl + P` preview, `Ctrl + Z` undo, `Esc` clear selection.)*

---

## Application Data & Recovery (`development/v2.0`)

Persistent user data is stored outside the repository:

* **Windows:** `%LOCALAPPDATA%\FileOrganizer\`
* **POSIX:** `$XDG_DATA_HOME/FileOrganizer` (fallback `~/.local/share/FileOrganizer`)

Subdirectories include `settings/`, `history/` (`history.json` and `history.undo_journal.json`), `logs/` (rotating logs), `rules/`, and `profiles/`.

* **Single-instance protection (Windows):** A per-data-directory named mutex prevents two processes from modifying persistent history/journals simultaneously.
* **Persistent Undo (Windows only):** Verified-handle restoration uses write-ahead journaling and runs startup recovery automatically before enabling History/Undo.
* **POSIX Undo:** Persistent Undo and duplicate quarantine are intentionally disabled on POSIX until directory-descriptor-relative restore is implemented.

---

## Duplicate Finder (`development/v2.0`)

See the full guide in [docs/DUPLICATE_FINDER.md](docs/DUPLICATE_FINDER.md) covering all four scan modes (single/multi-folder × non-recursive/recursive), safe reversible single-folder quarantine, partial-result diagnostics, and exact CSV/JSON export schemas.

---

## Requirements

### Running from Source

* **Platforms:** Windows 11 x64 tested; Windows 10 x64 clean-VM check pending for `v2.0.0`. Source version also runs on Linux/macOS (with persistent Undo and Duplicate Quarantine intentionally disabled on POSIX).
* **Python:** `3.11+` declared (`requires-python = ">=3.11"`, CI matrix tests `3.11`, `3.12`, `3.13`; local validation on Python `3.13.15`).
* **GUI:** Tkinter (`8.6`)

The application uses Python's standard library for runtime functionality.

No third-party Python packages are required to run the source version.

### Development and Testing Requirements

The project uses:

* `pytest` for automated tests
* `pytest-cov` for branch and statement coverage
* `ruff` for linting and formatting
* `PyInstaller` for Windows executable builds

These packages are only required for development, testing, and packaging.

---

## Running from Source

Clone or download the repository and open a terminal in the project root.

Run:

```powershell
python src\main.py
```

The File Organizer window will open.

---

## Basic Usage

### `development/v2.0` *(unreleased)*

1. Launch the application (`python src\main.py` or standalone `FileOrganizer.exe`).
2. In **Organize** (`Ctrl + 1`), click **Browse...** to select a folder.
3. Review the live organization preview (or click **Refresh**).
4. Optionally click **Dry Run** to simulate without moving files.
5. Click **Organize** and confirm the operation (use **Cancel** to stop cooperatively).
6. Use **History** (`Ctrl + 4`) to inspect completed operations and safely **Undo** eligible Windows operations.
7. Explore **Storage Analytics** (`Ctrl + 2`), **Duplicate Finder** (`Ctrl + 3`), **Profiles** (`Ctrl + 5`), **Rules** (`Ctrl + 6`), and **Settings** (`Ctrl + 7`).

*(In stable `v1.0.0`: use **Browse Folder** → **Preview** → **Organize Files** → **Undo** / **Clear**.)*

### Backups, SmartScreen & Uninstallation

* **Backup recommendation:** Keep backups of important folders before organizing or quarantining files.
* **Windows SmartScreen:** Standalone executables are currently **unsigned** (`codesign_identity=None`). Windows Defender SmartScreen may display an "Unknown publisher" prompt on first launch; verify the published SHA-256 checksum before proceeding.
* **Uninstallation:** Close the application and delete the extracted `FileOrganizer` folder. To remove persisted v2.0 settings, rules, profiles, history, and logs, optionally delete `%LOCALAPPDATA%\FileOrganizer\` (or `$XDG_DATA_HOME/FileOrganizer` on POSIX).

---

## Windows Standalone EXE

A standalone Windows executable is generated using **PyInstaller**.

The release uses the **one-folder distribution** format:

```text
dist/
`-- FileOrganizer/
    |-- _internal/
    `-- FileOrganizer.exe
```

The complete `FileOrganizer` folder must remain intact because the executable depends on the files contained inside `_internal`.

The application can then be launched without manually running Python.

---

## Building the Windows EXE

### Install PyInstaller

```powershell
python -m pip install pyinstaller==6.22.2
```

### Build Using the Project Specification

From the project root (output kept outside the repository to avoid stale artifacts):

```powershell
python -m PyInstaller --clean --noconfirm --distpath "$env:TEMP\pfo-build\dist" --workpath "$env:TEMP\pfo-build\work" FileOrganizer.spec
```

The executable will be generated inside:

```text
%TEMP%\pfo-build\dist\FileOrganizer\FileOrganizer.exe
```

Bundled license notices (`LICENSE`, `THIRD_PARTY_NOTICES.txt`, `licenses/python/LICENSE.txt`, and `licenses/pyinstaller/COPYING.txt`) are placed inside `_internal\`.

### Build Configuration

The project uses:

```text
FileOrganizer.spec
```

to define the PyInstaller build configuration.

Generated build files (`build/`, `dist/`, `artifacts/`) are intentionally excluded from Git using `.gitignore`.

---

## Creating a Versioned Windows ZIP & Verifying SHA-256

Choose a new versioned filename (never overwrite `FileOrganizer-v1.0.0-Windows.zip`):

```powershell
$version = "2.0.0"
$zip = "FileOrganizer-v$version-Windows.zip"
if (Test-Path $zip) { throw "Refusing to overwrite existing archive: $zip" }
Compress-Archive -Path "$env:TEMP\pfo-build\dist\FileOrganizer" -DestinationPath $zip
Get-FileHash -Path $zip -Algorithm SHA256
```

End users can verify a downloaded archive against the published checksum:

```powershell
Get-FileHash -Path .\FileOrganizer-v<VERSION>-Windows.zip -Algorithm SHA256
```

---

## Testing

The project uses **pytest**, **pytest-cov**, and **Ruff** for automated testing and code quality checks.

Run the complete test suite:

```powershell
python -m pytest
```

Run tests with branch coverage on the core engine:

```powershell
python -m pytest --cov=src.organizer --cov-branch --cov-report=term-missing
```

Run Ruff lint and format checks:

```powershell
python -m ruff check .
python -m ruff format --check .
```

### Current Test Status (`v2.0.0`)

* **Full pytest suite (final closeout verification):** `482 passed, 14 skipped, 524 subtests passed` — **`79%`** overall branch coverage across `src/` (`11,919` statements, `3,498` branches)
  * 14 expected Windows privilege skips (file/dir symlinks return `WinError 1314`; NTFS junctions and hard links return `WinError 5` in restricted environments)
  * *(WP7 release-time run saw 2 transient `tcl_findLibrary` skips — `480 passed, 16 skipped` — both subsequently passed when re-run individually, `2 passed in 1.20s`.)*
* **Ruff:** `ruff check .` and `ruff format --check .` pass cleanly (`target-version = "py311"`, `73` files formatted)
* **PyInstaller:** `FileOrganizer.spec` (`onedir`, `console=False`, `upx=False`, original 7-frame `assets/icon.ico`, `packaging/version_info.txt` `flags=0x0`, bundled license/third-party notices)

*(The stable `v1.0.0` release passed 28 / 28 automated tests.)*

The test suite covers:

* File type categorization (including uppercase, unknown, hidden, and compound extensions)
* Folder scanning, non-recursive processing, and single-pass directory scanning
* Empty folders, invalid paths, permission errors, and filesystem errors
* Unique filename generation and duplicate filenames
* File organization, content preservation, and disappearing-file handling
* Symbolic-link and Windows NTFS junction protection
* Fail-closed destination, move-verification, rollback, and undo checks
* Undo operations, partial undo tracking, invalid history entries, and overwrite protection
* Non-display GUI helper methods, undo-history discard guard, lifecycle cleanup, and entry point

---

## Syntax and Compilation Check

Python source files can also be checked using:

```powershell
python -m compileall src tests
```

A successful compilation indicates that the Python source files compile without syntax errors.

---

## Release Validation

The v1.0.0 release was validated through multiple stages.

### Source Application

* GUI launched successfully
* Folder browsing tested
* File preview tested
* File organization tested
* Category handling tested
* Duplicate filename handling tested
* Undo tested
* Clear functionality tested
* Keyboard shortcuts tested
* Closing and reopening tested

### Automated Tests

```text
28 / 28 tests passed
```

### Standalone Executable

* PyInstaller build completed successfully
* Windows executable launched successfully
* Standalone application tested
* Clean-release ZIP tested outside the development project

### Clean Environment Test

The released ZIP was downloaded and tested as a normal user would use it:

```text
GitHub Release
      |
      v
Download ZIP
      |
      v
Extract ZIP
      |
      v
FileOrganizer\FileOrganizer.exe
      |
      v
Application launched successfully
```

This validates the distributed release rather than only the development environment.

---

## Project Structure (`development/v2.0`)

```text
Python-File-Organizer/
|
|-- .github/workflows/ci.yml
|-- assets/
|   |-- icon.ico                  # Multi-resolution icon (16..256 px)
|   `-- screenshots/
|-- docs/
|   `-- DUPLICATE_FINDER.md       # v2.0 Duplicate Finder user & schema guide
|-- packaging/
|   `-- version_info.txt          # Windows PE version resource (2.0.0)
|-- src/
|   |-- main.py                   # Executable entry point
|   |-- version.py                # Single version source (2.0.0)
|   |-- gui.py                    # Launcher wrapper delegating to presentation
|   |-- organizer.py              # Backward-compatible facade over core/services
|   |-- core/                     # Constants, models, rules, safe_fs, planner, executor, analytics, duplicates, quarantine, profiles
|   |-- services/                 # Organizer, history, settings, rules, profile, export, analytics, duplicate, quarantine
|   |-- infrastructure/           # Atomic JSON storage, rotating logging, Windows single-instance mutex
|   `-- presentation/             # Modular Tkinter UI, views, dialogs, viewmodels, theme
|-- tests/                        # Automated unit, safety, integration, and GUI tests
|-- .gitignore
|-- CHANGELOG.md
|-- FileOrganizer.spec
|-- LICENSE
|-- pyproject.toml
`-- README.md
```

---

## Source Files

### `src/main.py`

Application entry point.

Starts the graphical user interface.

### `src/gui.py`

Contains the Tkinter graphical interface.

Responsible for:

* Folder selection
* Preview generation
* Organization controls
* Undo controls
* Clear controls
* Status messages
* Results display
* User confirmations
* Keyboard shortcuts
* Application lifecycle

### `src/organizer.py`

Contains the core file-management logic:

* File categorization
* Extension lookup
* Folder scanning
* Unique filename generation
* File organization
* Rollback handling
* Undo operations

### `tests/test_organizer.py`

Contains automated tests for the core organizer engine and filesystem-safety helpers.

### `tests/test_gui.py`

Contains non-display unit tests for GUI helper logic, undo-tracking safeguards, lifecycle cleanup, and `src/main.py`.

---

## Technical Design

The project separates the graphical interface from the core file-management logic.

```text
                 +-----------------------+
                 |       main.py         |
                 |  Application Entry    |
                 |       Point           |
                 +-----------+-----------+
                             |
                             v
                 +-----------------------+
                 |        gui.py         |
                 |      Tkinter GUI      |
                 +-----------+-----------+
                             |
                             v
                 +-----------------------+
                 |     organizer.py      |
                 |    Core File Logic    |
                 +-----------+-----------+
                             |
                             v
                 +-----------------------+
                 |      File System      |
                 +-----------------------+
```

File categorization uses a precomputed extension lookup table so each file can be categorized directly without repeatedly scanning every category.

---

## Design Goals

The project intentionally focuses on being:

* **Simple**
* **Useful**
* **Offline**
* **Fast**
* **Safe**
* **Maintainable**
* **Easy to understand**
* **Easy to test**
* **Dependency-free at runtime**
* **Protected against accidental overwrites**

---

## Troubleshooting & Known Limitations (`development/v2.0`)

* **Application already running:** Windows single-instance protection blocks a second process using the same `%LOCALAPPDATA%\FileOrganizer\` data directory. Close the existing instance first.
* **Persistent Undo or Quarantine disabled:** Supported only on Windows, for single-folder non-recursive scans (for duplicate quarantine), when no unresolved recovery journal exists.
* **Unresolved recovery journal notice:** Do not manually delete `history.undo_journal.json`; review the warning banner and Diagnostics before retrying.
* **Symlinks, NTFS junctions, and reparse points:** Rejected below selected roots (and as Duplicate Finder roots/subdirs) to prevent escaping the selected scope.
* **Residual race limitations:** User-space checks cannot eliminate every concurrent OS-level TOCTOU race between inspection and handle open.
* **No permanent deletion:** Duplicate Finder and Quarantine never permanently delete files.
* **No recursive organization:** File organization operates only on files directly inside the selected folder.
* **Folder monitoring:** The application does not watch folders automatically in the background.
* **Stable v1.0.0 differences:** `v1.0.0` keeps single-session Undo only and does not include Duplicate Finder, Analytics, Rules, Profiles, or persistent History.

---

## Technologies

* **Python 3.13**
* **Tkinter**
* **pathlib**
* **shutil**
* **collections.Counter**
* **pytest**
* **PyInstaller**

### Runtime Dependencies

No external runtime dependencies are required.

The application uses Python's standard library for its core functionality.

---

## Project Status

* **Latest stable release:** `v2.0.0` (previous stable release: `v1.0.0`)
* **Distribution:** Windows standalone `onedir` ZIP (`FileOrganizer-v2.0.0-Windows.zip`) with `SHA256SUMS.txt`; executable is **unsigned** (Windows SmartScreen may display an unknown-publisher prompt). Obtain the archive only from a trusted distribution source.
* **Known verification limitations:** Clean Windows 10/11 VM smoke tests, elevated NTFS symlink/junction/hard-link tests (14 skipped tests), and interactive mouse-click walkthrough inside the frozen executable remain outstanding documented limitations.
* **Platform:** Windows 11 x64 tested (Windows 10 x64 clean-VM check pending); source version runs on Linux/macOS with persistent Undo intentionally disabled on POSIX.

---

## Changelog

Release history is documented in:

```text
CHANGELOG.md
```

---

## License & Third-Party Notices

This project is licensed under the **MIT License**.

You are free to use, copy, modify, merge, publish, distribute, sublicense, and sell copies of the software, subject to the conditions of the MIT License.

* Project license: [`LICENSE`](LICENSE)
* Bundled runtime/packaging notices: [`packaging/THIRD_PARTY_NOTICES.txt`](packaging/THIRD_PARTY_NOTICES.txt) (copied into `_internal/` of standalone builds)
* Security policy: [`SECURITY.md`](SECURITY.md)
* Icon provenance: `assets/icon.ico` is original project artwork generated programmatically with zero external dependencies by `packaging/generate_icon.py` (MIT License).
