"""Infrastructure helpers for persistent storage and structured logging."""

from .logging_setup import (
    DEFAULT_BACKUP_COUNT,
    DEFAULT_MAX_LOG_BYTES,
    LOGGER_NAME,
    configure_logging,
    format_event,
    redact_path,
    safe_log,
)
from .single_instance import (
    NoOpSingleInstanceGuard,
    SingleInstanceAcquisitionResult,
    SingleInstanceError,
    SingleInstanceGuard,
    SingleInstanceStatus,
    acquire_single_instance,
    build_mutex_name,
    build_user_mutex_sddl,
    normalize_data_dir_key,
)
from .storage import (
    DEFAULT_MAX_JSON_BYTES,
    AppDataPaths,
    AtomicJsonStore,
    CorruptDataError,
    StorageError,
    UnsupportedSchemaVersionError,
    get_app_data_paths,
    resolve_app_data_dir,
)

__all__ = [
    "AppDataPaths",
    "AtomicJsonStore",
    "CorruptDataError",
    "DEFAULT_BACKUP_COUNT",
    "DEFAULT_MAX_JSON_BYTES",
    "DEFAULT_MAX_LOG_BYTES",
    "LOGGER_NAME",
    "NoOpSingleInstanceGuard",
    "SingleInstanceAcquisitionResult",
    "SingleInstanceError",
    "SingleInstanceGuard",
    "SingleInstanceStatus",
    "StorageError",
    "UnsupportedSchemaVersionError",
    "acquire_single_instance",
    "build_mutex_name",
    "build_user_mutex_sddl",
    "configure_logging",
    "format_event",
    "get_app_data_paths",
    "normalize_data_dir_key",
    "redact_path",
    "resolve_app_data_dir",
    "safe_log",
]
