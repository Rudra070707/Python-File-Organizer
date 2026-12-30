"""Application data directory resolution and atomic JSON storage.

Concurrency note:
    ``AtomicJsonStore`` serializes access with a per-instance
    ``threading.RLock`` for safe concurrent use within a single process.
    It does NOT implement cross-process file locking.
"""

from __future__ import annotations

import contextlib
import copy
import json
import os
import secrets
import tempfile
import threading
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

if __package__ and "." in __package__:
    from ..brand import APP_DATA_DIR_NAME as APP_DIR_NAME
    from ..brand import LOG_FILE_NAME
    from ..core import safe_fs
else:
    from brand import APP_DATA_DIR_NAME as APP_DIR_NAME
    from brand import LOG_FILE_NAME
    from core import safe_fs

PathLike = str | Path

DEFAULT_MAX_JSON_BYTES = 5 * 1024 * 1024  # 5 MiB


class StorageError(OSError):
    """Base error raised for storage path, size, encoding, or I/O failures."""


class CorruptDataError(StorageError):
    """Raised when persisted JSON data is unreadable or structurally invalid."""

    def __init__(self, message: str, *, backup_path: Path | None = None) -> None:
        super().__init__(message)
        self.backup_path = backup_path


class UnsupportedSchemaVersionError(StorageError):
    """Raised when persisted data carries an unsupported schema version."""

    def __init__(
        self,
        message: str,
        *,
        found_version: object,
        supported_version: int,
    ) -> None:
        super().__init__(message)
        self.found_version = found_version
        self.supported_version = supported_version


@dataclass(frozen=True)
class AppDataPaths:
    """Resolved per-application storage locations (created lazily on use)."""

    root: Path
    settings_dir: Path
    history_dir: Path
    logs_dir: Path
    settings_file: Path
    history_file: Path
    log_file: Path
    rules_dir: Path | None = None
    rules_file: Path | None = None
    profiles_dir: Path | None = None
    profiles_file: Path | None = None
    profiles_apply_journal_file: Path | None = None


def _validate_env_dir(raw: str | None, env_name: str) -> Path:
    if not raw or not raw.strip() or "\x00" in raw:
        raise StorageError(f"Environment variable {env_name} is missing or invalid.")
    candidate = Path(raw)
    if not candidate.is_absolute():
        raise StorageError(f"Environment variable {env_name} must be an absolute path.")
    return candidate


def resolve_app_data_dir(base_dir: PathLike | None = None) -> Path:
    """
    Resolve the File Organizer application data root without creating it.

    - If ``base_dir`` is supplied (e.g. dependency injection in tests), it is
      validated and returned directly without falling back elsewhere.
    - Windows: ``%LOCALAPPDATA%\\FileOrganizer`` (fails explicitly if missing
      or invalid).
    - POSIX: ``$XDG_DATA_HOME/FileOrganizer`` when valid, otherwise
      ``~/.local/share/FileOrganizer``.
    """
    if base_dir is not None:
        if isinstance(base_dir, str) and (not base_dir.strip() or "\x00" in base_dir):
            raise StorageError("Application data directory must be a non-empty valid path.")
        path = Path(base_dir)
        if "\x00" in str(path):
            raise StorageError("Application data directory must not contain NUL bytes.")
        return path

    if os.name == "nt":
        local_app_data = _validate_env_dir(os.environ.get("LOCALAPPDATA"), "LOCALAPPDATA")
        return local_app_data / APP_DIR_NAME

    xdg_data_home = os.environ.get("XDG_DATA_HOME")
    if xdg_data_home and xdg_data_home.strip():
        return _validate_env_dir(xdg_data_home, "XDG_DATA_HOME") / APP_DIR_NAME

    try:
        home = Path.home()
    except RuntimeError as error:
        raise StorageError("Could not resolve user home directory for app data.") from error
    else:
        if not home.is_absolute() or "\x00" in str(home):
            raise StorageError("Resolved user home directory is invalid.")
        return home / ".local" / "share" / APP_DIR_NAME


def get_app_data_paths(base_dir: PathLike | None = None) -> AppDataPaths:
    """Return structured settings, history, and log paths without creating them."""
    root = resolve_app_data_dir(base_dir)
    settings_dir = root / "settings"
    history_dir = root / "history"
    logs_dir = root / "logs"
    rules_dir = root / "rules"
    profiles_dir = root / "profiles"
    return AppDataPaths(
        root=root,
        settings_dir=settings_dir,
        history_dir=history_dir,
        logs_dir=logs_dir,
        settings_file=settings_dir / "settings.json",
        history_file=history_dir / "history.json",
        log_file=logs_dir / LOG_FILE_NAME,
        rules_dir=rules_dir,
        rules_file=rules_dir / "rules.json",
        profiles_dir=profiles_dir,
        profiles_file=profiles_dir / "profiles.json",
        profiles_apply_journal_file=profiles_dir / "profiles.apply_journal.json",
    )


def _validate_storage_file_path(path: PathLike) -> Path:
    if isinstance(path, str) and (not path.strip() or "\x00" in path):
        raise StorageError("Storage filename must be a non-empty valid path.")
    target = Path(path)
    raw = str(target)
    if "\x00" in raw:
        raise StorageError("Storage filename must not contain NUL bytes.")
    if ".." in target.parts:
        raise StorageError(f"Refusing path traversal in storage path: {target}")
    if not target.name or target.name in (".", ".."):
        raise StorageError(f"Invalid storage filename: {target}")
    return target


def _ensure_safe_parent_dir(parent: Path) -> None:
    if safe_fs._is_link_or_junction(parent):
        raise StorageError(f"Refusing to use symbolic-link or junction storage directory: {parent}")
    parent.mkdir(parents=True, exist_ok=True)
    if safe_fs._is_link_or_junction(parent):
        raise StorageError(f"Refusing to use symbolic-link or junction storage directory: {parent}")
    if not parent.is_dir():
        raise StorageError(f"Storage parent path is not a directory: {parent}")


def _write_exclusive_bytes(target: Path, payload: bytes) -> None:
    flags = (
        os.O_WRONLY
        | os.O_CREAT
        | os.O_EXCL
        | getattr(os, "O_BINARY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
    )
    fd = os.open(target, flags, 0o600)
    try:
        with os.fdopen(fd, "wb") as handle:
            fd = -1
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
    finally:
        if fd != -1:
            with contextlib.suppress(OSError):
                os.close(fd)


class AtomicJsonStore:
    """
    Reusable UTF-8 atomic JSON document store with schema-version envelopes.

    Document format:
        ``{"schema_version": <int>, "data": <dict>}``

    Guarantees:
        - Writes go to a same-directory temporary file, flush + ``fsync()``,
          then atomically replace the target via ``os.replace()``.
        - Existing valid files are never truncated before replacement is ready.
        - Temporary files are cleaned up on write failures.
        - Corrupt payloads are never silently overwritten; they can be copied
          to a unique sibling ``.corrupt.*.bak`` file via ``quarantine_corrupt()``.
        - Unsupported schema versions raise ``UnsupportedSchemaVersionError``
          without modifying the stored file.
        - Thread-safe within a single process via ``threading.RLock``
          (cross-process locking is not claimed or implemented).
    """

    def __init__(
        self,
        path: PathLike,
        *,
        schema_version: int,
        max_bytes: int = DEFAULT_MAX_JSON_BYTES,
    ) -> None:
        if isinstance(schema_version, bool) or not isinstance(schema_version, int):
            raise ValueError("schema_version must be an integer.")
        if schema_version < 1:
            raise ValueError("schema_version must be >= 1.")
        if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes <= 0:
            raise ValueError("max_bytes must be a positive integer.")

        self.path = _validate_storage_file_path(path)
        self.schema_version = schema_version
        self.max_bytes = max_bytes
        self._lock = threading.RLock()

    def _quarantine_unlocked(self) -> Path | None:
        """Preserve the current file as a unique non-clobber sibling backup."""
        if not safe_fs._entry_exists_strict(self.path):
            return None
        if safe_fs._is_link_or_junction(self.path):
            return None

        raw_bytes = self.path.read_bytes()
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        for _attempt in range(10):
            token = secrets.token_hex(4)
            backup = self.path.parent / f"{self.path.name}.corrupt.{stamp}.{token}.bak"
            try:
                _write_exclusive_bytes(backup, raw_bytes)
                return backup
            except FileExistsError:
                continue
        return None

    def quarantine_corrupt(self) -> Path | None:
        """
        Save a non-clobber backup copy of the current file for diagnostics.

        Returns the backup path if created, or ``None`` if the file does not
        exist or cannot safely be backed up. Never deletes the original file.
        """
        with self._lock:
            try:
                return self._quarantine_unlocked()
            except OSError:
                return None

    def load(self) -> dict[str, object] | None:
        """
        Load and validate the JSON envelope from disk.

        Returns:
            ``None`` if the file does not exist yet, or a deep copy of the
            stored ``data`` dict when valid.

        Raises:
            CorruptDataError: Invalid UTF-8, invalid JSON, or malformed envelope
                (original file preserved and backed up when possible).
            UnsupportedSchemaVersionError: Unsupported ``schema_version``
                (original file left untouched).
            StorageError: Permission, symlink, oversized-file, or I/O error.
        """
        with self._lock:
            try:
                if safe_fs._is_link_or_junction(self.path):
                    raise StorageError(f"Refusing to read symbolic-link storage file: {self.path}")
            except StorageError:
                raise
            except OSError as error:
                raise StorageError(
                    f"Could not inspect storage file {self.path}: {error}"
                ) from error

            try:
                if safe_fs._is_link_or_junction(self.path.parent):
                    raise StorageError(
                        f"Refusing to read from symbolic-link storage directory: {self.path.parent}"
                    )
            except StorageError:
                raise
            except OSError as error:
                raise StorageError(
                    f"Could not inspect storage directory {self.path.parent}: {error}"
                ) from error

            try:
                file_stat = os.lstat(self.path)
            except FileNotFoundError:
                return None
            except OSError as error:
                raise StorageError(
                    f"Could not inspect storage file {self.path}: {error}"
                ) from error

            if file_stat.st_size > self.max_bytes:
                raise StorageError(
                    f"Storage file exceeds maximum size of {self.max_bytes} bytes: {self.path}"
                )

            try:
                raw_bytes = self.path.read_bytes()
            except OSError as error:
                raise StorageError(f"Could not read storage file {self.path}: {error}") from error

            if len(raw_bytes) > self.max_bytes:
                raise StorageError(
                    f"Storage file exceeds maximum size of {self.max_bytes} bytes: {self.path}"
                )

            try:
                text = raw_bytes.decode("utf-8")
            except UnicodeDecodeError as error:
                backup = self._safe_quarantine_unlocked()
                raise CorruptDataError(
                    f"Storage file is not valid UTF-8: {self.path}",
                    backup_path=backup,
                ) from error

            try:
                parsed = json.loads(text)
            except json.JSONDecodeError as error:
                backup = self._safe_quarantine_unlocked()
                raise CorruptDataError(
                    f"Storage file contains invalid JSON: {self.path}",
                    backup_path=backup,
                ) from error

            if not isinstance(parsed, dict):
                backup = self._safe_quarantine_unlocked()
                raise CorruptDataError(
                    f"Storage file root must be a JSON object: {self.path}",
                    backup_path=backup,
                )

            if "schema_version" not in parsed or "data" not in parsed:
                backup = self._safe_quarantine_unlocked()
                raise CorruptDataError(
                    f"Storage file is missing required envelope fields: {self.path}",
                    backup_path=backup,
                )

            found_version = parsed["schema_version"]
            if isinstance(found_version, bool) or not isinstance(found_version, int):
                backup = self._safe_quarantine_unlocked()
                raise CorruptDataError(
                    f"Storage file schema_version must be an integer: {self.path}",
                    backup_path=backup,
                )

            if found_version != self.schema_version:
                raise UnsupportedSchemaVersionError(
                    f"Unsupported schema version {found_version} in {self.path} "
                    f"(expected {self.schema_version}).",
                    found_version=found_version,
                    supported_version=self.schema_version,
                )

            data = parsed["data"]
            if not isinstance(data, dict):
                backup = self._safe_quarantine_unlocked()
                raise CorruptDataError(
                    f"Storage file data field must be a JSON object: {self.path}",
                    backup_path=backup,
                )

            return copy.deepcopy(data)

    def _safe_quarantine_unlocked(self) -> Path | None:
        try:
            return self._quarantine_unlocked()
        except OSError:
            return None

    def save(self, data: Mapping[str, object]) -> None:
        """
        Atomically write ``data`` wrapped in the schema-version envelope.

        Raises:
            StorageError: On invalid payload, oversized output, symlinked paths,
                permission failure, or I/O error. Existing valid data remains
                intact on failure.
        """
        if not isinstance(data, Mapping):
            raise StorageError("Storage payload must be a mapping.")

        envelope = {
            "schema_version": self.schema_version,
            "data": dict(data),
        }
        try:
            encoded = json.dumps(
                envelope,
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            ).encode("utf-8")
        except (TypeError, ValueError) as error:
            raise StorageError(f"Could not serialize JSON payload: {error}") from error

        if len(encoded) > self.max_bytes:
            raise StorageError(
                f"Serialized storage payload exceeds maximum size of {self.max_bytes} bytes."
            )

        with self._lock:
            try:
                _ensure_safe_parent_dir(self.path.parent)
                if safe_fs._is_link_or_junction(self.path):
                    raise StorageError(
                        f"Refusing to overwrite symbolic-link storage file: {self.path}"
                    )
            except StorageError:
                raise
            except OSError as error:
                raise StorageError(
                    f"Could not prepare storage directory {self.path.parent}: {error}"
                ) from error

            temp_path: Path | None = None
            fd = -1
            try:
                fd, raw_temp = tempfile.mkstemp(
                    prefix=f".{self.path.name}.",
                    suffix=".tmp",
                    dir=self.path.parent,
                )
                temp_path = Path(raw_temp)
                with os.fdopen(fd, "wb") as handle:
                    fd = -1
                    handle.write(encoded)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temp_path, self.path)
                temp_path = None
            except OSError as error:
                raise StorageError(f"Could not write storage file {self.path}: {error}") from error
            finally:
                if fd != -1:
                    with contextlib.suppress(OSError):
                        os.close(fd)
                if temp_path is not None:
                    with contextlib.suppress(OSError):
                        os.unlink(temp_path)


__all__ = [
    "APP_DIR_NAME",
    "AppDataPaths",
    "AtomicJsonStore",
    "CorruptDataError",
    "DEFAULT_MAX_JSON_BYTES",
    "StorageError",
    "UnsupportedSchemaVersionError",
    "get_app_data_paths",
    "resolve_app_data_dir",
]
