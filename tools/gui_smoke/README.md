# Isolated Windows GUI Smoke Test (`pywinauto`, PID-Owned)

Runs a non-destructive Windows GUI smoke test against **Python File Organizer** (either from source or a packaged `FileOrganizer.exe`).

## Safety Guarantees

- Creates a fresh disposable `%TEMP%\pfo_gui_smoke_<random>\` folder with synthetic sample files.
- Sets `LOCALAPPDATA` exclusively for the child process so real user settings, history, logs, Undo journals, and the production single-instance mutex are untouched.
- Snapshots all pre-existing HWNDs before launch and walks the launched PID tree (`CreateToolhelp32Snapshot`). **Never** falls back to matching unrelated windows by title.
- Fails fast if the launched process exits before opening a window.
- Never opens or modifies user folders and never performs permanent deletion.
- Cleans up only its own `pfo_gui_smoke_*` directory inside `%TEMP%`.

## Usage (PowerShell 5.1)

```powershell
# From source (using project .venv)
.\.venv\Scripts\python.exe tools\gui_smoke\smoke_test.py --source --json-out "$env:TEMP\pfo-gui-smoke-source.json"

# Against an isolated PyInstaller validation build
.\.venv\Scripts\python.exe tools\gui_smoke\smoke_test.py --exe "$env:TEMP\pfo-pyi\dist\FileOrganizer\FileOrganizer.exe" --json-out "$env:TEMP\pfo-gui-smoke-exe.json"
```

## Checks Performed

1. Process launches (records launched PID and pre-existing HWND count).
2. Main window (`File Organizer v...`) is newly created, visible, and strictly owned by the launched PID tree (`title_only_fallback_used: false`).
3. Keyboard navigation (`Ctrl+1`..`Ctrl+9`, back to `Ctrl+2` Organize) executes without error.
4. UIA/Win32 tree descendant count and exposed button names are recorded honestly.
5. `Ctrl+D` Dry Run shortcut executes safely without mutating synthetic files (no folder picked via OS dialog).
6. Graceful shutdown via `WM_CLOSE` exits cleanly.
7. No unexpected modal dialog remains on the owned PID tree before exit.
8. Isolated `%LOCALAPPDATA%\FileOrganizer\logs\` is inspected for path redaction and zero `ERROR`/`CRITICAL`/`Traceback` entries.
9. Single-instance isolation verifies a second launch against the same disposable `LOCALAPPDATA` shows `"File Organizer Already Running"` or exits without opening a duplicate main window.

## Known Tkinter UIA Limitation

Tkinter/ttk `8.6` exposes limited native Microsoft UIA `Name` / `AutomationId` metadata compared to WinUI/WPF, and headless/sandboxed sessions may return 0 UIA windows (falling back to PID-verified Win32). Native OS folder-picker automation for interactive Dry Run is not automated here; end-to-end Dry Run workflow execution is covered by the pytest GUI suite.
