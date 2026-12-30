"""Windows cross-process single-instance protection via a user-scoped named mutex.

Scope & guarantees:
    - Windows (``os.name == "nt"``): creates/opens a ``Global\\`` named mutex
      keyed by SHA-256 digests of the current user SID and the normalized
      application data directory, protected by an explicit SDDL DACL granting
      access only to the current user's SID (``D:P(A;;GA;;;<USER_SID>)``).
    - Acquires ownership non-blockingly via ``WaitForSingleObject(handle, 0)``
      so ``WAIT_OBJECT_0``, ``WAIT_ABANDONED``, ``WAIT_TIMEOUT``, and
      ``WAIT_FAILED`` are distinguished accurately rather than inferring
      ownership solely from ``ERROR_ALREADY_EXISTS``.
    - Enforces Win32 mutex thread affinity: ownership may only be released
      from the thread that acquired it.
    - Non-Windows (POSIX): returns an explicit no-op guard so existing
      behavior is preserved (POSIX persistent Undo remains disabled).
"""

from __future__ import annotations

import ctypes
import hashlib
import os
import threading
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

if __package__ and "." in __package__:
    from ..brand import MUTEX_PREFIX as _MUTEX_PREFIX
else:
    from brand import MUTEX_PREFIX as _MUTEX_PREFIX

from .storage import PathLike

TOKEN_QUERY = 0x0008
TOKEN_USER_CLASS = 1
TOKEN_IS_APP_CONTAINER_CLASS = 29
TOKEN_APP_CONTAINER_SID_CLASS = 31
SDDL_REVISION_1 = 1

ERROR_INSUFFICIENT_BUFFER = 122
ERROR_ALREADY_EXISTS = 183

WAIT_OBJECT_0 = 0x00000000
WAIT_ABANDONED = 0x00000080
WAIT_TIMEOUT = 0x00000102
WAIT_FAILED = 0xFFFFFFFF

_DIGEST_HEX_LEN = 32


class SingleInstanceStatus(StrEnum):
    """Explicit outcome of attempting to acquire single-instance ownership."""

    ACQUIRED = "acquired"
    ABANDONED = "abandoned"
    ALREADY_RUNNING = "already_running"
    INIT_FAILED = "init_failed"
    WAIT_FAILED = "wait_failed"


class SingleInstanceError(RuntimeError):
    """Raised on invalid mutex release or single-instance guard misuse."""

    def __init__(
        self,
        message: str,
        *,
        status: SingleInstanceStatus = SingleInstanceStatus.INIT_FAILED,
        winerror: int | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.winerror = winerror


class _Win32StepError(Exception):
    """Internal helper carrying a concrete Win32 failure code."""

    def __init__(
        self,
        step: str,
        message: str,
        *,
        winerror: int | None = None,
        status: SingleInstanceStatus = SingleInstanceStatus.INIT_FAILED,
    ) -> None:
        super().__init__(f"{step}: {message}")
        self.step = step
        self.winerror = winerror
        self.status = status


class SingleInstanceGuard:
    """Owns a Windows mutex handle bound to its acquiring thread."""

    def __init__(
        self,
        *,
        mutex_name: str,
        handle: int,
        api: _Win32MutexApi,
        owner_thread_id: int | None = None,
        recovered_from_abandonment: bool = False,
    ) -> None:
        self._mutex_name = mutex_name
        self._handle: int | None = handle
        self._api = api
        self._owner_thread_id = (
            threading.get_ident() if owner_thread_id is None else owner_thread_id
        )
        self._recovered_from_abandonment = recovered_from_abandonment
        self._released = False

    @property
    def mutex_name(self) -> str:
        return self._mutex_name

    @property
    def handle(self) -> int | None:
        return self._handle

    @property
    def owner_thread_id(self) -> int:
        return self._owner_thread_id

    @property
    def recovered_from_abandonment(self) -> bool:
        return self._recovered_from_abandonment

    @property
    def is_released(self) -> bool:
        return self._released

    @property
    def is_noop(self) -> bool:
        return False

    def release(self) -> None:
        """Release mutex ownership and close the handle on the acquiring thread."""
        if self._released:
            return

        current_thread = threading.get_ident()
        if current_thread != self._owner_thread_id:
            raise SingleInstanceError(
                "Windows single-instance mutex must be released by its acquiring thread.",
                status=SingleInstanceStatus.INIT_FAILED,
            )

        handle = self._handle
        if handle is None:
            self._released = True
            return

        release_error: int | None = None
        close_error: int | None = None
        try:
            if not self._api.release_mutex(handle):
                release_error = self._api.get_last_error()
        finally:
            try:
                if not self._api.close_handle(handle):
                    close_error = self._api.get_last_error()
            finally:
                self._handle = None
                self._released = True

        if release_error is not None:
            raise SingleInstanceError(
                f"ReleaseMutex failed (WinError {release_error}).",
                status=SingleInstanceStatus.INIT_FAILED,
                winerror=release_error,
            )
        if close_error is not None:
            raise SingleInstanceError(
                f"CloseHandle failed (WinError {close_error}).",
                status=SingleInstanceStatus.INIT_FAILED,
                winerror=close_error,
            )

    def __enter__(self) -> SingleInstanceGuard:
        return self

    def __exit__(self, _exc_type: object, _exc: object, _tb: object) -> None:
        self.release()


class NoOpSingleInstanceGuard:
    """Explicit no-op guard used on non-Windows platforms."""

    def __init__(self) -> None:
        self._released = False

    @property
    def mutex_name(self) -> None:
        return None

    @property
    def handle(self) -> None:
        return None

    @property
    def recovered_from_abandonment(self) -> bool:
        return False

    @property
    def is_released(self) -> bool:
        return self._released

    @property
    def is_noop(self) -> bool:
        return True

    def release(self) -> None:
        self._released = True

    def __enter__(self) -> NoOpSingleInstanceGuard:
        return self

    def __exit__(self, _exc_type: object, _exc: object, _tb: object) -> None:
        self.release()


@dataclass(frozen=True)
class SingleInstanceAcquisitionResult:
    """Structured result returned by ``acquire_single_instance()``."""

    status: SingleInstanceStatus
    mutex_name: str | None
    guard: SingleInstanceGuard | NoOpSingleInstanceGuard | None = None
    winerror: int | None = None
    detail: str | None = None

    @property
    def acquired(self) -> bool:
        return self.status in (SingleInstanceStatus.ACQUIRED, SingleInstanceStatus.ABANDONED)

    @property
    def recovered_from_abandonment(self) -> bool:
        return self.status is SingleInstanceStatus.ABANDONED


def normalize_data_dir_key(data_dir: PathLike) -> str:
    """Return a canonical path string for hashing the app data directory."""
    raw = str(data_dir)
    if not raw or not raw.strip() or "\x00" in raw:
        raise ValueError("Application data directory must be a non-empty valid path.")

    if os.name == "nt":
        resolved = os.path.realpath(os.path.abspath(raw))
        normalized = os.path.normcase(os.path.normpath(resolved))
        # Preserve drive root trailing backslash (e.g. "c:\\"), strip others.
        drive, tail = os.path.splitdrive(normalized)
        if tail in ("", "\\", "/"):
            return f"{drive}\\"
        return normalized.rstrip("\\/").casefold()

    return os.path.normpath(os.path.abspath(raw))


def build_mutex_name(user_sid: str, data_dir: PathLike) -> str:
    """
    Build the global mutex name using SHA-256 digests only.

    Format:
        ``Global\\PythonFileOrganizer-<UserSIDHash32>-<DataDirHash32>``

    Never embeds raw usernames, SIDs, or filesystem paths.
    """
    if not user_sid or not user_sid.strip() or "\x00" in user_sid:
        raise ValueError("user_sid must be a non-empty string.")
    sid_digest = hashlib.sha256(user_sid.encode("utf-8")).hexdigest()[:_DIGEST_HEX_LEN]
    dir_key = normalize_data_dir_key(data_dir)
    dir_digest = hashlib.sha256(dir_key.encode("utf-8")).hexdigest()[:_DIGEST_HEX_LEN]
    return f"{_MUTEX_PREFIX}-{sid_digest}-{dir_digest}"


def build_user_mutex_sddl(user_sid: str, *, app_container_sid: str | None = None) -> str:
    """
    Build a protected DACL SDDL granting mutex access only to ``user_sid``
    (and ``app_container_sid`` when running inside a Windows AppContainer).

    ``D:P`` blocks inherited ACEs so unrelated users cannot inherit access.
    """
    if not user_sid or not user_sid.startswith("S-1-") or "\x00" in user_sid:
        raise ValueError(f"Invalid Windows SID format: {user_sid!r}")
    aces = f"(A;;GA;;;{user_sid})"
    if app_container_sid is not None:
        if not app_container_sid.startswith("S-1-15-2-") or "\x00" in app_container_sid:
            raise ValueError(f"Invalid Windows AppContainer SID format: {app_container_sid!r}")
        aces += f"(A;;GA;;;{app_container_sid})"
    return f"D:P{aces}"


class _Win32MutexApi:
    """Thin, explicitly typed Win32 API wrapper (no global mutable state)."""

    def __init__(self) -> None:
        import ctypes.wintypes as wt

        self._wt = wt
        self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)

        class _SidAndAttributes(ctypes.Structure):
            _fields_ = [("Sid", wt.LPVOID), ("Attributes", wt.DWORD)]

        class _TokenUser(ctypes.Structure):
            _fields_ = [("User", _SidAndAttributes)]

        class _SecurityAttributes(ctypes.Structure):
            _fields_ = [
                ("nLength", wt.DWORD),
                ("lpSecurityDescriptor", wt.LPVOID),
                ("bInheritHandle", wt.BOOL),
            ]

        self._token_user_cls = _TokenUser
        self._sec_attr_cls = _SecurityAttributes

        self._kernel32.GetCurrentProcess.argtypes = []
        self._kernel32.GetCurrentProcess.restype = wt.HANDLE

        self._kernel32.CreateMutexW.argtypes = [
            ctypes.POINTER(_SecurityAttributes),
            wt.BOOL,
            wt.LPCWSTR,
        ]
        self._kernel32.CreateMutexW.restype = wt.HANDLE

        self._kernel32.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
        self._kernel32.WaitForSingleObject.restype = wt.DWORD

        self._kernel32.ReleaseMutex.argtypes = [wt.HANDLE]
        self._kernel32.ReleaseMutex.restype = wt.BOOL

        self._kernel32.CloseHandle.argtypes = [wt.HANDLE]
        self._kernel32.CloseHandle.restype = wt.BOOL

        self._kernel32.LocalFree.argtypes = [wt.HLOCAL]
        self._kernel32.LocalFree.restype = wt.HLOCAL

        self._advapi32.OpenProcessToken.argtypes = [
            wt.HANDLE,
            wt.DWORD,
            ctypes.POINTER(wt.HANDLE),
        ]
        self._advapi32.OpenProcessToken.restype = wt.BOOL

        self._advapi32.GetTokenInformation.argtypes = [
            wt.HANDLE,
            wt.DWORD,
            wt.LPVOID,
            wt.DWORD,
            ctypes.POINTER(wt.DWORD),
        ]
        self._advapi32.GetTokenInformation.restype = wt.BOOL

        self._advapi32.ConvertSidToStringSidW.argtypes = [
            wt.LPVOID,
            ctypes.POINTER(wt.LPWSTR),
        ]
        self._advapi32.ConvertSidToStringSidW.restype = wt.BOOL

        self._advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
            wt.LPCWSTR,
            wt.DWORD,
            ctypes.POINTER(wt.LPVOID),
            ctypes.POINTER(wt.ULONG),
        ]
        self._advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = wt.BOOL

    def get_last_error(self) -> int:
        return int(ctypes.get_last_error())

    def _read_sid_from_token(self, token_handle: Any, info_class: int) -> str:
        wt = self._wt
        needed = wt.DWORD(0)
        ctypes.set_last_error(0)
        first_ok = self._advapi32.GetTokenInformation(
            token_handle,
            info_class,
            None,
            0,
            ctypes.byref(needed),
        )
        first_err = self.get_last_error()
        if first_ok or first_err != ERROR_INSUFFICIENT_BUFFER or needed.value == 0:
            raise _Win32StepError(
                "GetTokenInformation",
                f"Failed to query token SID buffer size (WinError {first_err}).",
                winerror=first_err,
            )
        if needed.value < ctypes.sizeof(ctypes.c_void_p):
            raise _Win32StepError(
                "GetTokenInformation",
                "Returned token SID buffer size is smaller than a pointer.",
                winerror=first_err,
            )

        token_buf = ctypes.create_string_buffer(needed.value)
        if not self._advapi32.GetTokenInformation(
            token_handle,
            info_class,
            token_buf,
            needed.value,
            ctypes.byref(needed),
        ):
            err = self.get_last_error()
            raise _Win32StepError(
                "GetTokenInformation",
                f"Failed to read token SID information (WinError {err}).",
                winerror=err,
            )

        sid_ptr = ctypes.c_void_p.from_buffer(token_buf).value
        if not sid_ptr:
            raise _Win32StepError(
                "GetTokenInformation",
                "Process token returned a null SID pointer.",
            )

        str_sid_ptr = wt.LPWSTR()
        if not self._advapi32.ConvertSidToStringSidW(
            ctypes.c_void_p(sid_ptr), ctypes.byref(str_sid_ptr)
        ):
            err = self.get_last_error()
            raise _Win32StepError(
                "ConvertSidToStringSidW",
                f"Failed to convert SID to string (WinError {err}).",
                winerror=err,
            )
        try:
            sid_value = str_sid_ptr.value
            if not sid_value or not sid_value.startswith("S-1-"):
                raise _Win32StepError(
                    "ConvertSidToStringSidW",
                    "Converted SID string is empty or malformed.",
                )
            return str(sid_value)
        finally:
            if str_sid_ptr:
                self._kernel32.LocalFree(ctypes.cast(str_sid_ptr, wt.HLOCAL))

    def get_current_token_sids(self) -> tuple[str, str | None]:
        """Return ``(user_sid, app_container_sid_or_none)`` from process token."""
        wt = self._wt
        token_handle = wt.HANDLE()
        if not self._advapi32.OpenProcessToken(
            self._kernel32.GetCurrentProcess(),
            TOKEN_QUERY,
            ctypes.byref(token_handle),
        ):
            err = self.get_last_error()
            raise _Win32StepError(
                "OpenProcessToken",
                f"Failed to open current process token (WinError {err}).",
                winerror=err,
            )

        try:
            user_sid = self._read_sid_from_token(token_handle, TOKEN_USER_CLASS)
            is_ac = wt.DWORD(0)
            ret_len = wt.DWORD(0)
            ctypes.set_last_error(0)
            ac_ok = self._advapi32.GetTokenInformation(
                token_handle,
                TOKEN_IS_APP_CONTAINER_CLASS,
                ctypes.byref(is_ac),
                ctypes.sizeof(is_ac),
                ctypes.byref(ret_len),
            )
            ac_sid: str | None = None
            if ac_ok and is_ac.value:
                ac_sid = self._read_sid_from_token(token_handle, TOKEN_APP_CONTAINER_SID_CLASS)
            return (user_sid, ac_sid)
        finally:
            if token_handle.value:
                self._kernel32.CloseHandle(token_handle)

    def get_current_user_sid(self) -> str:
        user_sid, _ac_sid = self.get_current_token_sids()
        return user_sid

    def create_security_descriptor(self, sddl: str) -> Any:
        wt = self._wt
        sd_ptr = wt.LPVOID()
        if not self._advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(
            sddl,
            SDDL_REVISION_1,
            ctypes.byref(sd_ptr),
            None,
        ):
            err = self.get_last_error()
            raise _Win32StepError(
                "ConvertStringSecurityDescriptorToSecurityDescriptorW",
                f"Failed to create mutex security descriptor (WinError {err}).",
                winerror=err,
            )
        if not sd_ptr.value:
            raise _Win32StepError(
                "ConvertStringSecurityDescriptorToSecurityDescriptorW",
                "Security descriptor pointer returned null.",
            )
        return sd_ptr

    def free_security_descriptor(self, sd_ptr: Any) -> None:
        if sd_ptr and getattr(sd_ptr, "value", sd_ptr):
            self._kernel32.LocalFree(
                self._wt.HLOCAL(sd_ptr.value if hasattr(sd_ptr, "value") else sd_ptr)
            )

    def create_mutex(self, name: str, sd_ptr: Any) -> tuple[int, int]:
        sec_attr = self._sec_attr_cls(
            ctypes.sizeof(self._sec_attr_cls),
            sd_ptr.value if hasattr(sd_ptr, "value") else sd_ptr,
            False,
        )
        ctypes.set_last_error(0)
        handle = self._kernel32.CreateMutexW(ctypes.byref(sec_attr), False, name)
        last_err = self.get_last_error()
        if not handle:
            raise _Win32StepError(
                "CreateMutexW",
                f"Failed to create or open single-instance mutex (WinError {last_err}).",
                winerror=last_err,
            )
        return (int(handle), last_err)

    def wait_for_single_object(self, handle: int, timeout_ms: int = 0) -> int:
        ctypes.set_last_error(0)
        return int(self._kernel32.WaitForSingleObject(handle, timeout_ms))

    def release_mutex(self, handle: int) -> bool:
        ctypes.set_last_error(0)
        return bool(self._kernel32.ReleaseMutex(handle))

    def close_handle(self, handle: int) -> bool:
        ctypes.set_last_error(0)
        return bool(self._kernel32.CloseHandle(handle))


def acquire_single_instance(
    data_dir: PathLike,
    *,
    _api: _Win32MutexApi | None = None,
) -> SingleInstanceAcquisitionResult:
    """
    Acquire cross-process single-instance ownership for ``data_dir``.

    On non-Windows platforms, returns an explicit no-op ``ACQUIRED`` result.
    On Windows, creates/opens a user-SID-restricted ``Global\\`` mutex and
    performs a non-blocking ``WaitForSingleObject(handle, 0)``.
    """
    if os.name != "nt":
        return SingleInstanceAcquisitionResult(
            status=SingleInstanceStatus.ACQUIRED,
            mutex_name=None,
            guard=NoOpSingleInstanceGuard(),
            detail="Single-instance mutex is not enforced on non-Windows platforms.",
        )

    api = _Win32MutexApi() if _api is None else _api
    mutex_name: str | None = None
    sd_ptr: Any = None
    handle: int | None = None
    ownership_handed_off = False

    try:
        if hasattr(api, "get_current_token_sids"):
            user_sid, app_container_sid = api.get_current_token_sids()
        else:
            user_sid, app_container_sid = api.get_current_user_sid(), None
        mutex_name = build_mutex_name(user_sid, data_dir)
        sddl = build_user_mutex_sddl(user_sid, app_container_sid=app_container_sid)
        sd_ptr = api.create_security_descriptor(sddl)
        handle, _create_err = api.create_mutex(mutex_name, sd_ptr)
    except _Win32StepError as error:
        return SingleInstanceAcquisitionResult(
            status=error.status,
            mutex_name=mutex_name,
            guard=None,
            winerror=error.winerror,
            detail=str(error),
        )
    except (OSError, ValueError) as error:
        return SingleInstanceAcquisitionResult(
            status=SingleInstanceStatus.INIT_FAILED,
            mutex_name=mutex_name,
            guard=None,
            winerror=getattr(error, "winerror", None),
            detail=str(error),
        )
    finally:
        if sd_ptr is not None:
            api.free_security_descriptor(sd_ptr)
            sd_ptr = None

    try:
        wait_result = api.wait_for_single_object(handle, 0)
        if wait_result == WAIT_OBJECT_0:
            guard = SingleInstanceGuard(
                mutex_name=mutex_name,
                handle=handle,
                api=api,
                recovered_from_abandonment=False,
            )
            ownership_handed_off = True
            return SingleInstanceAcquisitionResult(
                status=SingleInstanceStatus.ACQUIRED,
                mutex_name=mutex_name,
                guard=guard,
                detail="Primary instance ownership acquired.",
            )

        if wait_result == WAIT_ABANDONED:
            guard = SingleInstanceGuard(
                mutex_name=mutex_name,
                handle=handle,
                api=api,
                recovered_from_abandonment=True,
            )
            ownership_handed_off = True
            return SingleInstanceAcquisitionResult(
                status=SingleInstanceStatus.ABANDONED,
                mutex_name=mutex_name,
                guard=guard,
                detail="Acquired mutex previously abandoned by a terminated process.",
            )

        if wait_result == WAIT_TIMEOUT:
            return SingleInstanceAcquisitionResult(
                status=SingleInstanceStatus.ALREADY_RUNNING,
                mutex_name=mutex_name,
                guard=None,
                detail="Another instance is already running for this application data directory.",
            )

        if wait_result == WAIT_FAILED:
            err = api.get_last_error()
            return SingleInstanceAcquisitionResult(
                status=SingleInstanceStatus.WAIT_FAILED,
                mutex_name=mutex_name,
                guard=None,
                winerror=err,
                detail=f"WaitForSingleObject failed (WinError {err}).",
            )

        return SingleInstanceAcquisitionResult(
            status=SingleInstanceStatus.WAIT_FAILED,
            mutex_name=mutex_name,
            guard=None,
            detail=f"Unexpected WaitForSingleObject result: 0x{wait_result:08X}.",
        )
    finally:
        if handle is not None and not ownership_handed_off:
            api.close_handle(handle)


__all__ = [
    "ERROR_ALREADY_EXISTS",
    "ERROR_INSUFFICIENT_BUFFER",
    "NoOpSingleInstanceGuard",
    "SDDL_REVISION_1",
    "SingleInstanceAcquisitionResult",
    "SingleInstanceError",
    "SingleInstanceGuard",
    "SingleInstanceStatus",
    "TOKEN_QUERY",
    "TOKEN_USER_CLASS",
    "WAIT_ABANDONED",
    "WAIT_FAILED",
    "WAIT_OBJECT_0",
    "WAIT_TIMEOUT",
    "acquire_single_instance",
    "build_mutex_name",
    "build_user_mutex_sddl",
    "normalize_data_dir_key",
]
