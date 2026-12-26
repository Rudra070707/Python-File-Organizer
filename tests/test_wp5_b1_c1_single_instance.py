"""Multiprocess and unit tests for Windows single-instance mutex protection (WP5-B1-C1)."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import hashlib
import logging
import multiprocessing
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from src.infrastructure.single_instance import (
    WAIT_ABANDONED,
    WAIT_FAILED,
    WAIT_OBJECT_0,
    WAIT_TIMEOUT,
    NoOpSingleInstanceGuard,
    SingleInstanceAcquisitionResult,
    SingleInstanceError,
    SingleInstanceGuard,
    SingleInstanceStatus,
    _Win32StepError,
    acquire_single_instance,
    build_mutex_name,
    build_user_mutex_sddl,
    normalize_data_dir_key,
)
from src.presentation import app as app_module

_TIMEOUT = 10.0


def _snapshot_tree(root: Path) -> dict[str, str]:
    """Return relative-path -> SHA-256 map (empty dir if root missing)."""
    if not root.exists():
        return {}
    snap: dict[str, str] = {}
    for entry in sorted(root.rglob("*")):
        rel = entry.relative_to(root).as_posix()
        if entry.is_dir():
            snap[rel] = "<dir>"
        else:
            snap[rel] = hashlib.sha256(entry.read_bytes()).hexdigest()
    return snap


def _child_hold_mutex(data_dir: str, ready_conn, stop_event) -> None:
    """Child process helper: acquire mutex, signal readiness, wait to release."""
    result = acquire_single_instance(data_dir)
    ready_conn.send(
        {
            "status": result.status.value,
            "acquired": result.acquired,
            "mutex_name": result.mutex_name,
            "winerror": result.winerror,
            "detail": result.detail,
        }
    )
    try:
        if result.guard is not None:
            stop_event.wait(timeout=_TIMEOUT)
    finally:
        if result.guard is not None:
            result.guard.release()
        ready_conn.close()


def _child_try_acquire_once(data_dir: str, out_conn) -> None:
    """Child process helper: attempt a single non-blocking acquire and exit."""
    result = acquire_single_instance(data_dir)
    try:
        out_conn.send(
            {
                "status": result.status.value,
                "acquired": result.acquired,
                "mutex_name": result.mutex_name,
                "winerror": result.winerror,
                "detail": result.detail,
            }
        )
    finally:
        if result.guard is not None:
            result.guard.release()
        out_conn.close()


def _child_acquire_and_crash(data_dir: str, ready_conn, crash_event) -> None:
    """Child process helper: acquire mutex, wait for observer handle, then crash."""
    result = acquire_single_instance(data_dir)
    ready_conn.send(
        {
            "status": result.status.value,
            "acquired": result.acquired,
            "mutex_name": result.mutex_name,
        }
    )
    ready_conn.close()
    crash_event.wait(timeout=_TIMEOUT)
    # Deliberate abrupt termination so the OS marks the mutex abandoned.
    os._exit(42)


class _FakeWin32Api:
    """Deterministic fake Win32 mutex API for fault-injection and unit tests."""

    def __init__(
        self,
        *,
        sid: str = "S-1-5-21-1000-2000-3000-1001",
        sid_error: _Win32StepError | None = None,
        sd_error: _Win32StepError | None = None,
        create_error: _Win32StepError | None = None,
        create_last_err: int = 0,
        wait_result: int = WAIT_OBJECT_0,
        last_error: int = 0,
        release_ok: bool = True,
        close_ok: bool = True,
    ) -> None:
        self.sid = sid
        self.sid_error = sid_error
        self.sd_error = sd_error
        self.create_error = create_error
        self.create_last_err = create_last_err
        self.wait_result = wait_result
        self.last_error = last_error
        self.release_ok = release_ok
        self.close_ok = close_ok

        self.sd_created = 0
        self.sd_freed = 0
        self.mutex_created = 0
        self.handles_closed: list[int] = []
        self.handles_released: list[int] = []
        self.sddl_seen: list[str] = []
        self.mutex_names_seen: list[str] = []
        self.fake_handle = 0x1234

    def get_last_error(self) -> int:
        return self.last_error

    def get_current_user_sid(self) -> str:
        if self.sid_error is not None:
            raise self.sid_error
        return self.sid

    def create_security_descriptor(self, sddl: str):
        self.sddl_seen.append(sddl)
        if self.sd_error is not None:
            raise self.sd_error
        self.sd_created += 1
        return ctypes.c_void_p(0x5678)

    def free_security_descriptor(self, _sd_ptr) -> None:
        self.sd_freed += 1

    def create_mutex(self, name: str, _sd_ptr) -> tuple[int, int]:
        self.mutex_names_seen.append(name)
        if self.create_error is not None:
            raise self.create_error
        self.mutex_created += 1
        return (self.fake_handle, self.create_last_err)

    def wait_for_single_object(self, _handle: int, _timeout_ms: int = 0) -> int:
        return self.wait_result

    def release_mutex(self, handle: int) -> bool:
        self.handles_released.append(handle)
        return self.release_ok

    def close_handle(self, handle: int) -> bool:
        self.handles_closed.append(handle)
        return self.close_ok


@unittest.skipUnless(os.name == "nt", "Windows named mutex tests require Windows.")
class TestWP5B1C1WindowsMultiprocess(unittest.TestCase):
    def setUp(self) -> None:
        self._ctx = multiprocessing.get_context("spawn")

    def test_a_normal_acquisition_and_idempotent_release(self):
        with tempfile.TemporaryDirectory() as data_dir:
            res = acquire_single_instance(data_dir)
            self.assertEqual(res.status, SingleInstanceStatus.ACQUIRED)
            self.assertTrue(res.acquired)
            self.assertFalse(res.recovered_from_abandonment)
            assert res.guard is not None
            self.assertFalse(res.guard.is_noop)
            self.assertIsNotNone(res.guard.handle)
            self.assertFalse(res.guard.is_released)
            assert res.mutex_name is not None
            self.assertTrue(res.mutex_name.startswith("Global\\PythonFileOrganizer-"))

            # Hold an unowned existing handle to verify ERROR_ALREADY_EXISTS alone
            # does NOT falsely report ALREADY_RUNNING.
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wt.BOOL, wt.LPCWSTR]
            kernel32.CreateMutexW.restype = wt.HANDLE
            kernel32.CloseHandle.argtypes = [wt.HANDLE]
            kernel32.CloseHandle.restype = wt.BOOL
            extra_handle = kernel32.CreateMutexW(None, False, res.mutex_name)
            self.assertTrue(extra_handle)
            try:
                res.guard.release()
                self.assertTrue(res.guard.is_released)
                self.assertIsNone(res.guard.handle)
                # Idempotent second release must succeed without error.
                res.guard.release()

                # Mutex still exists in kernel object table (ERROR_ALREADY_EXISTS),
                # yet unowned -> acquisition must SUCCEED with ACQUIRED.
                res2 = acquire_single_instance(data_dir)
                try:
                    self.assertEqual(res2.status, SingleInstanceStatus.ACQUIRED)
                    self.assertTrue(res2.acquired)
                finally:
                    if res2.guard is not None:
                        res2.guard.release()
            finally:
                kernel32.CloseHandle(extra_handle)

    def test_b_second_instance_rejected_without_touching_data_dir(self):
        with tempfile.TemporaryDirectory() as raw_dir:
            data_dir = Path(raw_dir)
            sentinel = data_dir / "settings" / "settings.json"
            sentinel.parent.mkdir(parents=True)
            sentinel.write_text('{"keep": true}', encoding="utf-8")
            before_snap = _snapshot_tree(data_dir)

            parent_a, child_a = self._ctx.Pipe()
            stop_a = self._ctx.Event()
            proc_a = self._ctx.Process(
                target=_child_hold_mutex, args=(str(data_dir), child_a, stop_a)
            )
            proc_b = None
            try:
                proc_a.start()
                child_a.close()
                self.assertTrue(parent_a.poll(_TIMEOUT))
                msg_a = parent_a.recv()
                self.assertEqual(msg_a["status"], SingleInstanceStatus.ACQUIRED.value)

                parent_b, child_b = self._ctx.Pipe()
                proc_b = self._ctx.Process(
                    target=_child_try_acquire_once, args=(str(data_dir), child_b)
                )
                proc_b.start()
                child_b.close()
                self.assertTrue(parent_b.poll(_TIMEOUT))
                msg_b = parent_b.recv()
                parent_b.close()
                proc_b.join(timeout=_TIMEOUT)
                self.assertEqual(proc_b.exitcode, 0)

                self.assertEqual(msg_b["status"], SingleInstanceStatus.ALREADY_RUNNING.value)
                self.assertFalse(msg_b["acquired"])
                self.assertEqual(msg_b["mutex_name"], msg_a["mutex_name"])
                self.assertEqual(_snapshot_tree(data_dir), before_snap)

                stop_a.set()
                proc_a.join(timeout=_TIMEOUT)
                self.assertEqual(proc_a.exitcode, 0)
            finally:
                stop_a.set()
                parent_a.close()
                if proc_b is not None and proc_b.is_alive():
                    proc_b.terminate()
                    proc_b.join(timeout=3.0)
                if proc_a.is_alive():
                    proc_a.terminate()
                    proc_a.join(timeout=3.0)

    def test_c_abandoned_mutex_after_abrupt_process_termination(self):
        with tempfile.TemporaryDirectory() as data_dir:
            parent_a, child_a = self._ctx.Pipe()
            crash_event = self._ctx.Event()
            proc_a = self._ctx.Process(
                target=_child_acquire_and_crash, args=(data_dir, child_a, crash_event)
            )
            proc_b = None
            observer_handle = None
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.OpenMutexW.argtypes = [wt.DWORD, wt.BOOL, wt.LPCWSTR]
            kernel32.OpenMutexW.restype = wt.HANDLE
            kernel32.CloseHandle.argtypes = [wt.HANDLE]
            kernel32.CloseHandle.restype = wt.BOOL
            try:
                proc_a.start()
                child_a.close()
                self.assertTrue(parent_a.poll(_TIMEOUT))
                msg_a = parent_a.recv()
                parent_a.close()
                self.assertEqual(msg_a["status"], SingleInstanceStatus.ACQUIRED.value)

                # Keep an unowned observer handle open so Windows preserves the
                # mutex object in the ABANDONED state when Process A exits abruptly
                # (otherwise closing the last handle destroys the named object).
                observer_handle = kernel32.OpenMutexW(0x00100000, False, msg_a["mutex_name"])
                self.assertTrue(observer_handle)

                crash_event.set()
                proc_a.join(timeout=_TIMEOUT)
                self.assertEqual(proc_a.exitcode, 42)

                parent_b, child_b = self._ctx.Pipe()
                proc_b = self._ctx.Process(target=_child_try_acquire_once, args=(data_dir, child_b))
                proc_b.start()
                child_b.close()
                self.assertTrue(parent_b.poll(_TIMEOUT))
                msg_b = parent_b.recv()
                parent_b.close()
                proc_b.join(timeout=_TIMEOUT)
                self.assertEqual(proc_b.exitcode, 0)

                self.assertEqual(msg_b["status"], SingleInstanceStatus.ABANDONED.value)
                self.assertTrue(msg_b["acquired"])
                self.assertEqual(msg_b["mutex_name"], msg_a["mutex_name"])

                # After B released cleanly, a subsequent acquire returns ACQUIRED.
                res_c = acquire_single_instance(data_dir)
                try:
                    self.assertEqual(res_c.status, SingleInstanceStatus.ACQUIRED)
                finally:
                    if res_c.guard is not None:
                        res_c.guard.release()
            finally:
                crash_event.set()
                if observer_handle:
                    kernel32.CloseHandle(observer_handle)
                if proc_b is not None and proc_b.is_alive():
                    proc_b.terminate()
                    proc_b.join(timeout=3.0)
                if proc_a.is_alive():
                    proc_a.terminate()
                    proc_a.join(timeout=3.0)

    def test_d_different_data_directories_acquire_independently(self):
        with tempfile.TemporaryDirectory() as dir_a, tempfile.TemporaryDirectory() as dir_b:
            parent_a, child_a = self._ctx.Pipe()
            stop_a = self._ctx.Event()
            proc_a = self._ctx.Process(target=_child_hold_mutex, args=(dir_a, child_a, stop_a))
            proc_b = None
            try:
                proc_a.start()
                child_a.close()
                self.assertTrue(parent_a.poll(_TIMEOUT))
                msg_a = parent_a.recv()
                self.assertEqual(msg_a["status"], SingleInstanceStatus.ACQUIRED.value)

                parent_b, child_b = self._ctx.Pipe()
                proc_b = self._ctx.Process(target=_child_try_acquire_once, args=(dir_b, child_b))
                proc_b.start()
                child_b.close()
                self.assertTrue(parent_b.poll(_TIMEOUT))
                msg_b = parent_b.recv()
                parent_b.close()
                proc_b.join(timeout=_TIMEOUT)

                self.assertEqual(msg_b["status"], SingleInstanceStatus.ACQUIRED.value)
                self.assertTrue(msg_b["acquired"])
                self.assertNotEqual(msg_a["mutex_name"], msg_b["mutex_name"])
            finally:
                stop_a.set()
                parent_a.close()
                if proc_b is not None and proc_b.is_alive():
                    proc_b.terminate()
                    proc_b.join(timeout=3.0)
                proc_a.join(timeout=_TIMEOUT)

    def test_e_normalized_equivalent_windows_paths_collide(self):
        with tempfile.TemporaryDirectory() as raw_dir:
            base = Path(raw_dir).resolve()
            variants = [
                str(base),
                str(base).upper() + "\\",
                str(base).lower().replace("\\", "/") + "/",
                str(base / "sub" / ".."),
            ]
            names = {build_mutex_name("S-1-5-21-1-2-3-1000", v) for v in variants}
            self.assertEqual(len(names), 1, f"Expected single normalized mutex name, got {names}")

            # Verify real cross-process collision across different spellings.
            first = acquire_single_instance(variants[0])
            self.assertEqual(first.status, SingleInstanceStatus.ACQUIRED)
            try:
                parent_b, child_b = self._ctx.Pipe()
                proc_b = self._ctx.Process(
                    target=_child_try_acquire_once, args=(variants[1], child_b)
                )
                proc_b.start()
                child_b.close()
                self.assertTrue(parent_b.poll(_TIMEOUT))
                msg_b = parent_b.recv()
                parent_b.close()
                proc_b.join(timeout=_TIMEOUT)
                self.assertEqual(msg_b["status"], SingleInstanceStatus.ALREADY_RUNNING.value)
                self.assertEqual(msg_b["mutex_name"], first.mutex_name)
            finally:
                if first.guard is not None:
                    first.guard.release()

    def test_g_thread_affinity_blocks_cross_thread_release(self):
        with tempfile.TemporaryDirectory() as data_dir:
            res = acquire_single_instance(data_dir)
            self.assertEqual(res.status, SingleInstanceStatus.ACQUIRED)
            assert res.guard is not None
            errors: list[BaseException] = []

            def try_wrong_thread_release() -> None:
                try:
                    res.guard.release()  # type: ignore[union-attr]
                except BaseException as exc:
                    errors.append(exc)

            worker = threading.Thread(target=try_wrong_thread_release)
            worker.start()
            worker.join(timeout=5.0)

            self.assertEqual(len(errors), 1)
            self.assertIsInstance(errors[0], SingleInstanceError)
            self.assertFalse(res.guard.is_released)
            self.assertIsNotNone(res.guard.handle)

            # Owner thread can still release cleanly afterward.
            res.guard.release()
            self.assertTrue(res.guard.is_released)

    def test_h_clean_app_shutdown_releases_mutex_for_next_process(self):
        with tempfile.TemporaryDirectory() as data_dir:
            mock_root = MagicMock()
            mock_context = MagicMock()
            mock_context.logger = logging.getLogger("test_single_instance_shutdown")
            mock_app = MagicMock()

            with (
                patch.object(app_module, "enable_windows_dpi_awareness"),
                patch.object(app_module, "build_startup_context", return_value=mock_context),
                patch.object(app_module.tk, "Tk", return_value=mock_root),
                patch.object(app_module, "FileOrganizerV2App", return_value=mock_app),
                patch.object(app_module, "_show_startup_dialog") as mock_dialog,
            ):
                exit_code = app_module.start_v2_app(base_dir=data_dir)

            self.assertEqual(exit_code, 0)
            mock_dialog.assert_not_called()
            mock_root.mainloop.assert_called_once()

            # A fresh subprocess must acquire the mutex cleanly after shutdown.
            parent_b, child_b = self._ctx.Pipe()
            proc_b = self._ctx.Process(target=_child_try_acquire_once, args=(data_dir, child_b))
            proc_b.start()
            child_b.close()
            self.assertTrue(parent_b.poll(_TIMEOUT))
            msg_b = parent_b.recv()
            parent_b.close()
            proc_b.join(timeout=_TIMEOUT)
            self.assertEqual(msg_b["status"], SingleInstanceStatus.ACQUIRED.value)
            self.assertTrue(msg_b["acquired"])


class TestWP5B1C1FaultsOrderingAndSecurity(unittest.TestCase):
    def test_f_fault_injection_cleans_resources_and_fails_closed(self):
        cases = [
            (
                "OpenProcessToken",
                _FakeWin32Api(sid_error=_Win32StepError("OpenProcessToken", "denied", winerror=5)),
                SingleInstanceStatus.INIT_FAILED,
                0,
                0,
            ),
            (
                "ConvertSidToStringSidW",
                _FakeWin32Api(
                    sid_error=_Win32StepError("ConvertSidToStringSidW", "bad sid", winerror=1337)
                ),
                SingleInstanceStatus.INIT_FAILED,
                0,
                0,
            ),
            (
                "SDDL",
                _FakeWin32Api(
                    sd_error=_Win32StepError(
                        "ConvertStringSecurityDescriptorToSecurityDescriptorW",
                        "invalid sddl",
                        winerror=87,
                    )
                ),
                SingleInstanceStatus.INIT_FAILED,
                0,
                0,
            ),
            (
                "CreateMutexW",
                _FakeWin32Api(
                    create_error=_Win32StepError("CreateMutexW", "access denied", winerror=5)
                ),
                SingleInstanceStatus.INIT_FAILED,
                1,  # SD must be freed even when CreateMutexW fails.
                0,
            ),
            (
                "WAIT_FAILED",
                _FakeWin32Api(wait_result=WAIT_FAILED, last_error=6),
                SingleInstanceStatus.WAIT_FAILED,
                1,
                1,  # Handle must be closed on WAIT_FAILED.
            ),
            (
                "WAIT_UNEXPECTED",
                _FakeWin32Api(wait_result=0x12345678),
                SingleInstanceStatus.WAIT_FAILED,
                1,
                1,  # Handle must be closed on unexpected wait code.
            ),
            (
                "WAIT_TIMEOUT",
                _FakeWin32Api(wait_result=WAIT_TIMEOUT),
                SingleInstanceStatus.ALREADY_RUNNING,
                1,
                1,  # Handle must be closed when already running.
            ),
        ]

        for label, api, expected_status, expected_sd_freed, expected_closed in cases:
            with (
                self.subTest(case=label),
                patch("src.infrastructure.single_instance.os.name", "nt"),
            ):
                res = acquire_single_instance(r"C:\Demo\AppData", _api=api)
                self.assertEqual(res.status, expected_status)
                self.assertFalse(res.acquired)
                self.assertIsNone(res.guard)
                self.assertEqual(api.sd_freed, expected_sd_freed)
                self.assertEqual(len(api.handles_closed), expected_closed)

    def test_f_release_and_close_failures_do_not_leak_handle(self):
        api = _FakeWin32Api(release_ok=False, last_error=288)
        guard = SingleInstanceGuard(mutex_name="Global\\Test", handle=0x9999, api=api)
        with self.assertRaises(SingleInstanceError) as ctx:
            guard.release()
        self.assertEqual(ctx.exception.winerror, 288)
        self.assertEqual(api.handles_closed, [0x9999])
        self.assertTrue(guard.is_released)

    def test_i_rejected_second_instance_skips_all_persistence_and_logging(self):
        with tempfile.TemporaryDirectory() as parent:
            data_dir = Path(parent) / "never_created"
            rejected = SingleInstanceAcquisitionResult(
                status=SingleInstanceStatus.ALREADY_RUNNING,
                mutex_name="Global\\PythonFileOrganizer-fake",
                guard=None,
                detail="Already running.",
            )
            with (
                patch.object(app_module, "enable_windows_dpi_awareness"),
                patch.object(app_module, "acquire_single_instance", return_value=rejected),
                patch.object(app_module, "_show_startup_dialog") as mock_dialog,
                patch.object(app_module, "build_startup_context") as mock_ctx,
                patch.object(app_module, "configure_logging") as mock_log,
                patch("src.services.settings_service.SettingsService.load") as mock_settings,
                patch("src.services.history_service.HistoryService.load_operations") as mock_hist,
                patch(
                    "src.services.history_service.HistoryService.recover_pending_undo"
                ) as mock_rec,
            ):
                code = app_module.start_v2_app(base_dir=data_dir)

            self.assertEqual(code, 0)
            mock_dialog.assert_called_once_with(
                "File Organizer Already Running",
                "File Organizer is already running for this application data directory.",
                error=False,
            )
            mock_ctx.assert_not_called()
            mock_log.assert_not_called()
            mock_settings.assert_not_called()
            mock_hist.assert_not_called()
            mock_rec.assert_not_called()
            self.assertFalse(data_dir.exists())

    def test_i_init_failure_fails_closed_and_abandoned_logs_event(self):
        failed = SingleInstanceAcquisitionResult(
            status=SingleInstanceStatus.INIT_FAILED,
            mutex_name=None,
            guard=None,
            winerror=5,
            detail="CreateMutexW: Access denied",
        )
        with (
            patch.object(app_module, "enable_windows_dpi_awareness"),
            patch.object(app_module, "acquire_single_instance", return_value=failed),
            patch.object(app_module, "_show_startup_dialog") as mock_dialog,
            patch.object(app_module, "build_startup_context") as mock_ctx,
        ):
            code = app_module.start_v2_app(base_dir=r"C:\Demo\FailClosed")
        self.assertEqual(code, 1)
        mock_ctx.assert_not_called()
        self.assertTrue(mock_dialog.call_args.kwargs["error"])
        self.assertIn("WinError 5", mock_dialog.call_args.args[1])

        # Abandoned mutex proceeds normally and logs structured recovery event.
        fake_api = _FakeWin32Api(wait_result=WAIT_ABANDONED)
        with patch("src.infrastructure.single_instance.os.name", "nt"):
            abandoned = acquire_single_instance(r"C:\Demo\Abandoned", _api=fake_api)
        self.assertEqual(abandoned.status, SingleInstanceStatus.ABANDONED)
        assert abandoned.guard is not None
        mock_context = MagicMock()
        mock_context.logger = logging.getLogger("test_abandoned_log")
        mock_root = MagicMock()
        with (
            patch.object(app_module, "enable_windows_dpi_awareness"),
            patch.object(app_module, "acquire_single_instance", return_value=abandoned),
            patch.object(app_module, "build_startup_context", return_value=mock_context),
            patch.object(app_module, "safe_log") as mock_safe_log,
            patch.object(app_module.tk, "Tk", return_value=mock_root),
            patch.object(app_module, "FileOrganizerV2App"),
        ):
            code = app_module.start_v2_app(base_dir=r"C:\Demo\Abandoned")
        self.assertEqual(code, 0)
        self.assertTrue(abandoned.guard.is_released)
        mock_safe_log.assert_called_once()
        self.assertEqual(mock_safe_log.call_args.args[2], "app_single_instance_recovered_abandoned")

    def test_j_non_windows_returns_noop_without_calling_win32(self):
        with (
            patch("src.infrastructure.single_instance.os.name", "posix"),
            patch("src.infrastructure.single_instance._Win32MutexApi") as mock_win32,
        ):
            res = acquire_single_instance("/tmp/demo-app-data")
        mock_win32.assert_not_called()
        self.assertEqual(res.status, SingleInstanceStatus.ACQUIRED)
        self.assertTrue(res.acquired)
        self.assertIsNone(res.mutex_name)
        self.assertIsInstance(res.guard, NoOpSingleInstanceGuard)
        assert res.guard is not None
        self.assertTrue(res.guard.is_noop)
        res.guard.release()
        self.assertTrue(res.guard.is_released)

    def test_k_sid_contributes_to_mutex_name_and_sddl_is_user_only(self):
        sid_a = "S-1-5-21-1000-2000-3000-1001"
        sid_b = "S-1-5-21-1000-2000-3000-1002"
        path = r"C:\Users\SyntheticUser\AppData\Local\FileOrganizer"
        name_a = build_mutex_name(sid_a, path)
        name_b = build_mutex_name(sid_b, path)
        self.assertNotEqual(name_a, name_b)
        self.assertTrue(name_a.startswith("Global\\PythonFileOrganizer-"))
        self.assertNotIn("SyntheticUser", name_a)
        self.assertNotIn("FileOrganizer\\", name_a)
        self.assertNotIn(sid_a, name_a)
        parts = name_a.split("-")
        self.assertEqual(len(parts), 3)
        self.assertEqual(len(parts[1]), 32)
        self.assertEqual(len(parts[2]), 32)

        sddl = build_user_mutex_sddl(sid_a)
        self.assertEqual(sddl, f"D:P(A;;GA;;;{sid_a})")
        self.assertNotIn("WD", sddl)  # No Everyone ACE
        self.assertNotIn("BU", sddl)  # No Builtin Users ACE
        self.assertNotIn("AU", sddl)  # No Authenticated Users ACE
        self.assertTrue(sddl.startswith("D:P("))  # Protected DACL blocks inheritance

        ac_sid = "S-1-15-2-100-200-300-400-500-600-700"
        sddl_ac = build_user_mutex_sddl(sid_a, app_container_sid=ac_sid)
        self.assertEqual(sddl_ac, f"D:P(A;;GA;;;{sid_a})(A;;GA;;;{ac_sid})")
        self.assertNotIn("WD", sddl_ac)
        self.assertNotIn("BU", sddl_ac)
        self.assertNotIn("AU", sddl_ac)
        with self.assertRaises(ValueError):
            build_user_mutex_sddl(sid_a, app_container_sid="S-1-1-0")

        with self.assertRaises(ValueError):
            build_user_mutex_sddl("INVALID-SID")
        with self.assertRaises(ValueError):
            normalize_data_dir_key("")
