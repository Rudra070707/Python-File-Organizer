"""Structured rotating file logging for Python File Organizer.

Configures only the dedicated ``file_organizer`` logger namespace (never the
global root logger), stays completely independent of Tkinter, and never allows
logging failures to interrupt filesystem operations or rollback.
"""

from __future__ import annotations

import logging
import os
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path

from .storage import PathLike, StorageError, get_app_data_paths

LOGGER_NAME = "file_organizer"
DEFAULT_MAX_LOG_BYTES = 1 * 1024 * 1024  # 1 MiB
DEFAULT_BACKUP_COUNT = 3
_LOG_FORMAT = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"
_DATE_FORMAT = "%Y-%m-%dT%H:%M:%S%z"

_LOGGING_LOCK = threading.Lock()


def redact_path(path: PathLike | None) -> str:
    """
    Return a privacy-safe label for logging without exposing full user paths.

    Examples:
        ``C:\\Users\\Alice\\Documents\\report.pdf`` -> ``report.pdf``
        ``None`` -> ``<none>``
    """
    if path is None:
        return "<none>"
    raw = str(path)
    if not raw.strip():
        return "<empty>"
    name = Path(raw).name
    return name if name else "<root>"


def format_event(event: str, **fields: object) -> str:
    """Format a structured log message as ``event=<name> key=value ...``."""
    parts = [f"event={event}"]
    for key in sorted(fields):
        value = fields[key]
        if value is None:
            continue
        rendered = str(value).replace("\r", " ").replace("\n", " ")
        parts.append(f"{key}={rendered}")
    return " ".join(parts)


def _norm_log_path(path: Path) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def configure_logging(
    *,
    log_file: PathLike | None = None,
    base_dir: PathLike | None = None,
    level: int = logging.INFO,
    max_bytes: int = DEFAULT_MAX_LOG_BYTES,
    backup_count: int = DEFAULT_BACKUP_COUNT,
    logger_name: str = LOGGER_NAME,
) -> logging.Logger:
    """
    Initialize rotating file logging idempotently on ``logger_name``.

    Guarantees:
        - Never modifies the global root logger.
        - Calling repeatedly with the same log file never adds duplicate handlers.
        - Failures creating the log directory or opening the log file degrade
          gracefully to a ``NullHandler`` so callers can continue safely.
    """
    if logger_name == "" or logger_name == "root":
        raise ValueError("Refusing to configure the global root logger.")
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes <= 0:
        raise ValueError("max_bytes must be a positive integer.")
    if isinstance(backup_count, bool) or not isinstance(backup_count, int) or backup_count < 0:
        raise ValueError("backup_count must be a non-negative integer.")

    with _LOGGING_LOCK:
        logger = logging.getLogger(logger_name)
        logger.propagate = False
        logger.setLevel(level)

        target_path: Path | None = None
        if log_file is not None:
            target_path = Path(log_file)
        else:
            try:
                target_path = get_app_data_paths(base_dir).log_file
            except StorageError:
                target_path = None

        if target_path is None:
            if not logger.handlers:
                logger.addHandler(logging.NullHandler())
            return logger

        target_key = _norm_log_path(target_path)
        for existing in logger.handlers:
            if isinstance(existing, RotatingFileHandler):
                existing_key = _norm_log_path(Path(existing.baseFilename))
                if existing_key == target_key:
                    existing.setLevel(level)
                    return logger

        try:
            target_path.parent.mkdir(parents=True, exist_ok=True)
            handler = RotatingFileHandler(
                target_path,
                maxBytes=max_bytes,
                backupCount=backup_count,
                encoding="utf-8",
            )
            handler.setLevel(level)
            handler.setFormatter(logging.Formatter(fmt=_LOG_FORMAT, datefmt=_DATE_FORMAT))
        except OSError:
            if not logger.handlers:
                logger.addHandler(logging.NullHandler())
            return logger

        # Drop placeholder NullHandlers once a real rotating handler attaches.
        for existing in list(logger.handlers):
            if isinstance(existing, logging.NullHandler):
                logger.removeHandler(existing)

        logger.addHandler(handler)
        return logger


def safe_log(
    logger: logging.Logger | None,
    level: int,
    event: str,
    *,
    exc_info: bool = False,
    **fields: object,
) -> None:
    """
    Emit a structured log record while suppressing any logging ``Exception``.

    Logging failures must never corrupt an organization operation or interfere
    with rollback.
    """
    if logger is None:
        return
    try:
        logger.log(level, format_event(event, **fields), exc_info=exc_info)
    except Exception:
        return


__all__ = [
    "DEFAULT_BACKUP_COUNT",
    "DEFAULT_MAX_LOG_BYTES",
    "LOGGER_NAME",
    "configure_logging",
    "format_event",
    "redact_path",
    "safe_log",
]
