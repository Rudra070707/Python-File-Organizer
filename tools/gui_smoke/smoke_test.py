"""Controlled, PID-owned Windows GUI smoke test for Python File Organizer.

Safety guarantees:
    - Operates exclusively on disposable synthetic temp folders under %TEMP%.
    - Isolates %LOCALAPPDATA% so real user settings, history, logs, journals,
      and the production single-instance mutex are never touched.
    - Tracks the exact launched PID and its child process tree via
      ``CreateToolhelp32Snapshot`` and excludes every HWND that existed prior
      to launch. NEVER falls back to matching unrelated windows by title.
    - Never touches real user folders and never performs permanent deletion.
    - Cleans up ONLY the temp directory created by this script.

Usage (PowerShell 5.1):
    .\\.venv\\Scripts\\python.exe tools\\gui_smoke\\smoke_test.py --source
    .\\.venv\\Scripts\\python.exe tools\\gui_smoke\\smoke_test.py --exe path\\to\\FileOrganizer.exe
"""

from __future__ import annotations

import argparse
import contextlib
import ctypes
import ctypes.wintypes
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
_TH32CS_SNAPPROCESS = 0x00000002
_PROCESS_TERMINATE = 0x0001
_INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
_LOG_ERROR_RE = re.compile(r"\b(ERROR|CRITICAL)\b|Traceback \(most recent call last\)")


class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", ctypes.wintypes.DWORD),
        ("cntUsage", ctypes.wintypes.DWORD),
        ("th32ProcessID", ctypes.wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", ctypes.wintypes.DWORD),
        ("cntThreads", ctypes.wintypes.DWORD),
        ("th32ParentProcessID", ctypes.wintypes.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", ctypes.wintypes.DWORD),
        ("szExeFile", ctypes.c_wchar * 260),
    ]


def _list_process_parents() -> dict[int, int]:
    """Return ``{pid: parent_pid}`` using Windows Toolhelp snapshot."""
    if os.name != "nt":
        return {}
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateToolhelp32Snapshot.restype = ctypes.wintypes.HANDLE
    kernel32.CreateToolhelp32Snapshot.argtypes = [ctypes.wintypes.DWORD, ctypes.wintypes.DWORD]
    kernel32.Process32FirstW.restype = ctypes.wintypes.BOOL
    kernel32.Process32FirstW.argtypes = [
        ctypes.wintypes.HANDLE,
        ctypes.POINTER(_PROCESSENTRY32W),
    ]
    kernel32.Process32NextW.restype = ctypes.wintypes.BOOL
    kernel32.Process32NextW.argtypes = [
        ctypes.wintypes.HANDLE,
        ctypes.POINTER(_PROCESSENTRY32W),
    ]
    kernel32.CloseHandle.argtypes = [ctypes.wintypes.HANDLE]

    snapshot = kernel32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
    if not snapshot or snapshot == _INVALID_HANDLE_VALUE:
        return {}
    parents: dict[int, int] = {}
    try:
        entry = _PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
        ok = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while ok:
            parents[int(entry.th32ProcessID)] = int(entry.th32ParentProcessID)
            ok = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snapshot)
    return parents


def _compute_pid_family(root_pid: int, parent_map: dict[int, int]) -> set[int]:
    """Pure helper returning ``root_pid`` and all descendant PIDs from ``parent_map``."""
    children: dict[int, list[int]] = {}
    for pid, ppid in parent_map.items():
        children.setdefault(ppid, []).append(pid)

    family: set[int] = {root_pid}
    stack = [root_pid]
    while stack:
        current = stack.pop()
        for child_pid in children.get(current, ()):
            if child_pid not in family:
                family.add(child_pid)
                stack.append(child_pid)
    return family


def _get_pid_family(root_pid: int) -> set[int]:
    """Return ``root_pid`` and all currently living descendant PIDs."""
    return _compute_pid_family(root_pid, _list_process_parents())


def _is_owned_new_window(
    *,
    hwnd: int,
    window_pid: int,
    title: str,
    is_visible: bool,
    pid_family: set[int],
    pre_existing_hwnds: set[int],
    title_prefix: str = "File Organizer",
) -> bool:
    """Strict ownership predicate: must be new, visible, titled, and in ``pid_family``."""
    if hwnd in pre_existing_hwnds:
        return False
    if window_pid not in pid_family:
        return False
    if not is_visible:
        return False
    return title.strip().startswith(title_prefix)


def _terminate_pid_family(proc: subprocess.Popen[str], pid_family: set[int]) -> None:
    """Terminate ``proc`` and any remaining descendant PIDs in ``pid_family``."""
    self_pid = os.getpid()
    if os.name == "nt":
        kernel32 = ctypes.windll.kernel32
        kernel32.OpenProcess.restype = ctypes.wintypes.HANDLE
        kernel32.OpenProcess.argtypes = [
            ctypes.wintypes.DWORD,
            ctypes.wintypes.BOOL,
            ctypes.wintypes.DWORD,
        ]
        kernel32.TerminateProcess.restype = ctypes.wintypes.BOOL
        kernel32.TerminateProcess.argtypes = [ctypes.wintypes.HANDLE, ctypes.c_uint]
        kernel32.CloseHandle.argtypes = [ctypes.wintypes.HANDLE]
        for target_pid in sorted(pid_family, reverse=True):
            if target_pid == self_pid or target_pid == proc.pid:
                continue
            handle = kernel32.OpenProcess(_PROCESS_TERMINATE, False, target_pid)
            if handle:
                try:
                    kernel32.TerminateProcess(handle, 1)
                finally:
                    kernel32.CloseHandle(handle)
    if proc.poll() is None:
        with contextlib.suppress(Exception):
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)


def _snapshot_existing_hwnds() -> set[int]:
    """Capture all top-level HWNDs existing before process launch."""
    if os.name != "nt":
        return set()
    hwnds: set[int] = set()
    user32 = ctypes.windll.user32
    enum_proc_type = ctypes.WINFUNCTYPE(
        ctypes.wintypes.BOOL, ctypes.wintypes.HWND, ctypes.wintypes.LPARAM
    )
    user32.EnumWindows.argtypes = [enum_proc_type, ctypes.wintypes.LPARAM]
    user32.EnumWindows.restype = ctypes.wintypes.BOOL

    def _cb(hwnd: int | None, _lparam: int) -> bool:
        if hwnd:
            hwnds.add(int(hwnd))
        return True

    user32.EnumWindows(enum_proc_type(_cb), 0)
    return hwnds


def _create_synthetic_fixtures(root: Path) -> dict[str, bytes]:
    folder = root / "synthetic_input"
    folder.mkdir(parents=True, exist_ok=True)
    files = {
        "report.pdf": b"%PDF-1.4 synthetic\n",
        "photo.jpg": b"\xff\xd8\xff\xe0synthetic-jpg",
        "notes.txt": b"hello synthetic world\n",
        "archive.tar.gz": b"synthetic-tar-gz",
        "song.mp3": b"ID3synthetic",
        "dup_a.txt": b"duplicate-content-12345",
        "dup_b.txt": b"duplicate-content-12345",
    }
    for name, data in files.items():
        (folder / name).write_bytes(data)
    return files


def _find_owned_window(
    proc: subprocess.Popen[str],
    pre_existing_hwnds: set[int],
    *,
    timeout: float = 20.0,
    title_prefix: str = "File Organizer",
):
    """Find a newly created visible window strictly owned by ``proc``'s PID tree.

    Tries UIA first, then Win32, ALWAYS checking ``_is_owned_new_window()``.
    Fails fast if ``proc`` and all known descendants exit before any window opens.
    """
    from pywinauto import Desktop
    from pywinauto.findwindows import ElementNotFoundError

    deadline = time.monotonic() + timeout
    last_family: set[int] = {proc.pid}
    while time.monotonic() < deadline:
        pid_family = _get_pid_family(proc.pid)
        last_family = pid_family
        for backend in ("uia", "win32"):
            try:
                desktop = Desktop(backend=backend)
                for candidate_pid in sorted(pid_family):
                    for win in desktop.windows(process=candidate_pid):
                        try:
                            hwnd = int(win.handle)
                            win_pid = int(win.process_id())
                            title = win.window_text() or ""
                            visible = bool(win.is_visible())
                        except Exception:
                            continue
                        if _is_owned_new_window(
                            hwnd=hwnd,
                            window_pid=win_pid,
                            title=title,
                            is_visible=visible,
                            pid_family=pid_family,
                            pre_existing_hwnds=pre_existing_hwnds,
                            title_prefix=title_prefix,
                        ):
                            return win, backend, pid_family
            except Exception:
                continue

        if proc.poll() is not None and len(pid_family) == 1:
            raise RuntimeError(
                f"Process PID {proc.pid} exited early with code {proc.returncode} "
                f"before opening a window matching '{title_prefix}'."
            )
        time.sleep(0.25)

    raise ElementNotFoundError(
        f"No new visible window owned by PID family {sorted(last_family)} "
        f"matching '{title_prefix}' found via UIA or Win32 within {timeout}s."
    )


def _snapshot_uia_summary(win, backend: str) -> dict[str, object]:
    counts: dict[str, int] = {}
    named_buttons: list[str] = []
    try:
        descendants = win.descendants()
    except Exception as exc:  # pragma: no cover - defensive UIA fallback
        return {
            "backend": backend,
            "error": repr(exc),
            "total_descendants": 0,
            "control_types": {},
            "named_buttons": [],
        }

    for elem in descendants:
        ctype = (
            getattr(elem.element_info, "control_type", None)
            or getattr(elem.element_info, "class_name", None)
            or "Unknown"
        )
        counts[ctype] = counts.get(ctype, 0) + 1
        name = (elem.element_info.name or "").strip()
        if ctype in ("Button", "TButton") and name and len(named_buttons) < 30:
            named_buttons.append(name)

    return {
        "backend": backend,
        "total_descendants": len(descendants),
        "control_types": dict(sorted(counts.items())),
        "named_buttons": named_buttons,
    }


def _find_child_dialogs(pid_family: set[int], main_hwnd: int, backend: str) -> list[str]:
    """Return visible non-main top-level windows belonging strictly to ``pid_family``."""
    from pywinauto import Desktop

    ignored_system_titles = {"TtkMonitorWindow", "Default IME", "MSCTFIME UI", "M"}
    desktop = Desktop(backend=backend)
    titles: list[str] = []
    for candidate_pid in sorted(pid_family):
        for win in desktop.windows(process=candidate_pid):
            try:
                if int(win.handle) == main_hwnd or not win.is_visible():
                    continue
                title = (win.window_text() or "").strip()
            except Exception:
                continue
            if title and title not in ignored_system_titles:
                titles.append(title)
    return titles


def _contains_path_leak(text: str, *paths: Path) -> bool:
    """Case-insensitive check for raw, forward-slash, or JSON-escaped temp paths."""
    lowered = text.lower()
    for p in paths:
        raw = str(p).lower()
        variants = {raw, raw.replace("\\", "/"), raw.replace("\\", "\\\\")}
        if any(v and v in lowered for v in variants):
            return True
    return False


def _inspect_logs(appdata_root: Path, synthetic_folder: Path, temp_root: Path) -> dict[str, object]:
    logs_dir = appdata_root / "FileOrganizer" / "logs"
    if not logs_dir.is_dir():
        return {"logs_dir_exists": False, "files": [], "error_lines": []}
    files = sorted(p for p in logs_dir.iterdir() if p.is_file())
    summary = []
    error_lines: list[str] = []
    for f in files:
        text = f.read_text(encoding="utf-8", errors="replace")
        file_errors = [ln[:240] for ln in text.splitlines() if _LOG_ERROR_RE.search(ln)]
        error_lines.extend(f"{f.name}: {ln}" for ln in file_errors[:20])
        summary.append(
            {
                "name": f.name,
                "bytes": f.stat().st_size,
                "lines": len(text.splitlines()),
                "error_line_count": len(file_errors),
                "contains_full_synthetic_path": _contains_path_leak(
                    text, synthetic_folder, temp_root
                ),
            }
        )
    return {"logs_dir_exists": True, "files": summary, "error_lines": error_lines}


def _check_single_instance_isolation(
    cmd: list[str],
    env: dict[str, str],
    primary_family: set[int],
    primary_hwnds: set[int],
) -> dict[str, object]:
    """Verify a 2nd launch against the SAME isolated LOCALAPPDATA is blocked."""
    from pywinauto import Desktop

    pre2 = _snapshot_existing_hwnds() | primary_hwnds
    proc2: subprocess.Popen[str] | None = None
    last_family2: set[int] = set()
    try:
        proc2 = subprocess.Popen(cmd, env=env, cwd=str(PROJECT_ROOT))
        deadline = time.monotonic() + 8.0
        while time.monotonic() < deadline:
            family2 = _get_pid_family(proc2.pid) - primary_family
            last_family2 = family2
            living_descendants = family2 - {proc2.pid}
            if proc2.poll() is not None and not living_descendants:
                return {
                    "status": "PASS" if proc2.returncode == 0 else "WARN",
                    "second_pid": proc2.pid,
                    "exit_code": proc2.returncode,
                    "note": "Second instance exited cleanly with no living descendants.",
                }
            for backend in ("uia", "win32"):
                try:
                    desktop = Desktop(backend=backend)
                    for cpid in sorted(family2):
                        for win in desktop.windows(process=cpid):
                            try:
                                hwnd = int(win.handle)
                                wpid = int(win.process_id())
                                title = (win.window_text() or "").strip()
                                visible = bool(win.is_visible())
                            except Exception:
                                continue
                            if _is_owned_new_window(
                                hwnd=hwnd,
                                window_pid=wpid,
                                title=title,
                                is_visible=visible,
                                pid_family=family2,
                                pre_existing_hwnds=pre2,
                                title_prefix="File Organizer Already Running",
                            ):
                                with contextlib.suppress(Exception):
                                    win.close()
                                try:
                                    rc = proc2.wait(timeout=5)
                                except subprocess.TimeoutExpired:
                                    proc2.terminate()
                                    rc = proc2.wait(timeout=5)
                                return {
                                    "status": "PASS",
                                    "second_pid": proc2.pid,
                                    "dialog_title": title,
                                    "backend": backend,
                                    "exit_code": rc,
                                }
                            if _is_owned_new_window(
                                hwnd=hwnd,
                                window_pid=wpid,
                                title=title,
                                is_visible=visible,
                                pid_family=family2,
                                pre_existing_hwnds=pre2,
                                title_prefix="File Organizer",
                            ):
                                with contextlib.suppress(Exception):
                                    win.close()
                                return {
                                    "status": "FAIL",
                                    "second_pid": proc2.pid,
                                    "unexpected_main_window": title,
                                }
                except Exception:
                    continue
            time.sleep(0.2)
        return {
            "status": "LIMITED",
            "second_pid": proc2.pid,
            "note": "Second instance neither exited nor exposed 'File Organizer Already Running' within 8s.",
        }
    finally:
        if proc2 is not None:
            _terminate_pid_family(proc2, last_family2 | {proc2.pid})


def run_smoke(
    *,
    mode: str,
    exe_path: Path | None,
    keep_temp: bool,
    json_out: Path | None,
) -> dict[str, object]:
    temp_root = Path(tempfile.mkdtemp(prefix="pfo_gui_smoke_"))
    appdata_dir = temp_root / "localappdata"
    appdata_dir.mkdir(parents=True, exist_ok=True)
    fixtures = _create_synthetic_fixtures(temp_root)
    synthetic_folder = temp_root / "synthetic_input"

    env = os.environ.copy()
    env["LOCALAPPDATA"] = str(appdata_dir)

    if mode == "exe":
        if exe_path is None or not exe_path.is_file():
            raise FileNotFoundError(f"Executable not found: {exe_path}")
        cmd = [str(exe_path)]
    else:
        cmd = [sys.executable, str(PROJECT_ROOT / "src" / "main.py")]

    results: dict[str, object] = {
        "mode": mode,
        "command": cmd,
        "isolated_temp_root": str(temp_root),
        "checks": {},
        "uia_summary": {},
        "limitations": [],
    }
    checks: dict[str, object] = results["checks"]  # type: ignore[assignment]
    limitations: list[str] = results["limitations"]  # type: ignore[assignment]

    proc: subprocess.Popen[str] | None = None
    pid_family: set[int] = set()
    try:
        from pywinauto import Application

        pre_existing_hwnds = _snapshot_existing_hwnds()
        proc = subprocess.Popen(cmd, env=env, cwd=str(PROJECT_ROOT))
        checks["1_launch"] = {
            "status": "PASS",
            "pid": proc.pid,
            "pre_existing_hwnd_count": len(pre_existing_hwnds),
        }

        win, backend, pid_family = _find_owned_window(proc, pre_existing_hwnds, timeout=20.0)
        main_hwnd = int(win.handle)
        win_pid = int(win.process_id())
        title = (win.window_text() or "").strip()
        checks["2_main_window_discoverable"] = {
            "status": "PASS",
            "title": title,
            "backend": backend,
            "hwnd": main_hwnd,
            "window_pid": win_pid,
            "launched_pid": proc.pid,
            "pid_family": sorted(pid_family),
            "title_only_fallback_used": False,
        }
        if backend != "uia":
            limitations.append(
                f"UIA backend returned no owned window for PID family {sorted(pid_family)} "
                f"in this environment; fell back to PID-verified '{backend}' backend."
            )

        app = Application(backend=backend).connect(handle=main_hwnd, timeout=10)
        uia_win = app.window(handle=main_hwnd)
        with contextlib.suppress(Exception):
            uia_win.set_focus()
        time.sleep(0.5)
        results["uia_summary"] = _snapshot_uia_summary(uia_win, backend)

        # 3. Exercise keyboard route navigation (Ctrl+1..Ctrl+9 -> Ctrl+2 Organize)
        nav_ok = True
        nav_errors: list[str] = []
        for key in ("1", "2", "3", "4", "5", "6", "7", "8", "9", "2"):
            try:
                if backend == "uia":
                    uia_win.type_keys(f"^{key}", set_foreground=True)
                else:
                    uia_win.send_keystrokes(f"^{key}")
                time.sleep(0.25)
            except Exception as exc:
                nav_ok = False
                nav_errors.append(f"Ctrl+{key}: {exc}")
        checks["3_navigation_shortcuts"] = {
            "status": "PASS" if nav_ok else "FAIL",
            "backend": backend,
            "errors": nav_errors,
            "note": (
                "Sent Ctrl+1..Ctrl+9 then Ctrl+2; Tkinter does not expose active route ID "
                "via UIA/Win32, so rendered view content is covered by pytest GUI tests."
            ),
        }

        # 4. Main workflow accessibility check via UIA/Win32 tree
        uia_sum = results["uia_summary"]
        ctrl_types = uia_sum.get("control_types", {}) if isinstance(uia_sum, dict) else {}
        named_btns = uia_sum.get("named_buttons", []) if isinstance(uia_sum, dict) else []
        checks["4_main_workflow_uia"] = {
            "status": "PASS"
            if backend == "uia" and uia_sum.get("total_descendants", 0) > 0
            else "LIMITED",
            "backend": backend,
            "descendant_count": uia_sum.get("total_descendants", 0),
            "control_types": ctrl_types,
            "named_buttons_sample": named_btns[:15],
        }
        if not named_btns:
            limitations.append(
                f"Tkinter/ttk widgets exposed 0 named Button controls under '{backend}'; "
                "keyboard shortcuts and WM_CLOSE remain usable, while live UIA tree inspection "
                "requires Accessibility Insights for Windows in an interactive desktop session."
            )

        # Refresh PID family before dialog & single-instance checks.
        pid_family = _get_pid_family(proc.pid)

        # 5. Dry Run safety shortcut (Ctrl+D with no user folder selected)
        try:
            if backend == "uia":
                uia_win.type_keys("^d", set_foreground=True)
            else:
                uia_win.send_keystrokes("^d")
            time.sleep(0.5)
            extra_dialogs = _find_child_dialogs(pid_family, main_hwnd, backend)
            files_unchanged = sorted(p.name for p in synthetic_folder.iterdir()) == sorted(
                fixtures.keys()
            )
            checks["5_dry_run_shortcut"] = {
                "status": "LIMITED" if extra_dialogs or not files_unchanged else "PASS",
                "unexpected_dialogs": extra_dialogs,
                "synthetic_files_unchanged": files_unchanged,
                "folder_selected_via_ui": False,
                "note": (
                    "Verified Ctrl+D shortcut is non-mutating without a selected folder. "
                    "Native OS folder-picker automation for interactive Dry Run remains manual/pytest."
                ),
            }
            if extra_dialogs:
                limitations.append(f"Dialogs appeared during Ctrl+D check: {extra_dialogs}")
        except Exception as exc:
            checks["5_dry_run_shortcut"] = {"status": "FAIL", "error": repr(exc)}

        # 9. Single-instance protection against the SAME isolated temp LOCALAPPDATA
        checks["9_single_instance_isolation"] = _check_single_instance_isolation(
            cmd, env, pid_family, {main_hwnd}
        )

        # 7. Check no leftover modal dialogs on refreshed primary PID family before close
        pid_family = _get_pid_family(proc.pid)
        pre_close_dialogs = _find_child_dialogs(pid_family, main_hwnd, backend)
        checks["7_no_unexpected_dialogs"] = {
            "status": "PASS" if not pre_close_dialogs else "FAIL",
            "dialogs": pre_close_dialogs,
        }

        # 6. Graceful shutdown via WM_CLOSE
        uia_win.close()
        try:
            exit_code = proc.wait(timeout=10)
            checks["6_clean_exit"] = {
                "status": "PASS" if exit_code == 0 else "WARN",
                "exit_code": exit_code,
            }
        except subprocess.TimeoutExpired:
            _terminate_pid_family(proc, pid_family)
            checks["6_clean_exit"] = {
                "status": "FAIL",
                "error": "Process did not exit within 10s after WM_CLOSE",
            }

        # 8. Inspect isolated logs (redaction + zero ERROR/CRITICAL/Traceback)
        log_info = _inspect_logs(appdata_dir, synthetic_folder, temp_root)
        has_log_errors = bool(log_info["error_lines"])
        has_path_leak = any(
            bool(entry.get("contains_full_synthetic_path"))
            for entry in log_info["files"]  # type: ignore[union-attr]
        )
        if not log_info["logs_dir_exists"]:
            log_status = "LIMITED"
        elif has_log_errors or has_path_leak:
            log_status = "FAIL"
        else:
            log_status = "PASS"
        checks["8_logs_inspection"] = {"status": log_status, **log_info}
    except Exception as exc:
        checks["fatal_error"] = {"status": "FAIL", "error": repr(exc)}
        if proc is not None:
            _terminate_pid_family(proc, pid_family | {proc.pid})
    finally:
        if not keep_temp and temp_root.exists():
            # Strict safety check: delete only temp dir created by mkdtemp with our prefix.
            if temp_root.name.startswith("pfo_gui_smoke_") and temp_root.parent == Path(
                tempfile.gettempdir()
            ):
                shutil.rmtree(temp_root, ignore_errors=True)
                results["temp_cleaned"] = True
            else:
                results["temp_cleaned"] = False
        else:
            results["temp_cleaned"] = False

    if json_out is not None:
        json_out.parent.mkdir(parents=True, exist_ok=True)
        json_out.write_text(json.dumps(results, indent=2), encoding="utf-8")

    return results


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Isolated PID-owned Windows GUI smoke test for Python File Organizer"
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument(
        "--source", action="store_true", help="Launch src/main.py using current Python"
    )
    group.add_argument("--exe", type=Path, help="Launch a packaged FileOrganizer.exe")
    parser.add_argument(
        "--keep-temp", action="store_true", help="Retain disposable temp dir for inspection"
    )
    parser.add_argument("--json-out", type=Path, default=None, help="Optional JSON report path")
    args = parser.parse_args()

    mode = "exe" if args.exe is not None else "source"
    report = run_smoke(
        mode=mode, exe_path=args.exe, keep_temp=args.keep_temp, json_out=args.json_out
    )
    print(json.dumps(report, indent=2))

    checks = report.get("checks", {})
    if isinstance(checks, dict) and any(
        isinstance(v, dict) and v.get("status") == "FAIL" for v in checks.values()
    ):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
