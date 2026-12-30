"""Persistent application settings service backed by atomic JSON storage.

This module intentionally contains no Tkinter or GUI imports.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

if __package__ and "." in __package__:
    from ..core.models import DuplicateStrategy
    from ..infrastructure.logging_setup import safe_log
    from ..infrastructure.storage import (
        AtomicJsonStore,
        CorruptDataError,
        PathLike,
        StorageError,
        UnsupportedSchemaVersionError,
        get_app_data_paths,
    )
else:
    from core.models import DuplicateStrategy
    from infrastructure.logging_setup import safe_log
    from infrastructure.storage import (
        AtomicJsonStore,
        CorruptDataError,
        PathLike,
        StorageError,
        UnsupportedSchemaVersionError,
        get_app_data_paths,
    )

SETTINGS_SCHEMA_VERSION = 1


class _UnsetType:
    """Unique sentinel type distinguishing omitted update parameters from ``None``."""


_UNSET = _UnsetType()


class ThemePreference(StrEnum):
    """User-selectable application theme preference."""

    SYSTEM = "system"
    LIGHT = "light"
    DARK = "dark"


def _validate_last_folder(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        raise ValueError("last_folder must be a non-empty string without NUL bytes, or None.")
    return value


def _validate_onboarding_steps(value: object) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, (list, tuple)):
        raise ValueError("onboarding_steps must be a list of strings.")
    cleaned: list[str] = []
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, str) or not item.strip() or "\x00" in item:
            raise ValueError("onboarding_steps entries must be non-empty strings.")
        key = item.strip()
        if key not in seen:
            seen.add(key)
            cleaned.append(key)
    return tuple(cleaned)


@dataclass(frozen=True)
class AppSettings:
    """Immutable validated application settings."""

    schema_version: int = SETTINGS_SCHEMA_VERSION
    last_folder: str | None = None
    duplicate_strategy: DuplicateStrategy = DuplicateStrategy.RENAME
    theme: ThemePreference = ThemePreference.SYSTEM
    reduced_motion: bool = False
    onboarding_completed: bool = False
    onboarding_steps: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if (
            isinstance(self.schema_version, bool)
            or not isinstance(self.schema_version, int)
            or self.schema_version != SETTINGS_SCHEMA_VERSION
        ):
            raise ValueError(f"schema_version must be {SETTINGS_SCHEMA_VERSION}.")
        _validate_last_folder(self.last_folder)
        if not isinstance(self.duplicate_strategy, DuplicateStrategy):
            raise ValueError("duplicate_strategy must be a DuplicateStrategy value.")
        if not isinstance(self.theme, ThemePreference):
            raise ValueError("theme must be a ThemePreference value.")
        if not isinstance(self.reduced_motion, bool):
            raise ValueError("reduced_motion must be a boolean.")
        if not isinstance(self.onboarding_completed, bool):
            raise ValueError("onboarding_completed must be a boolean.")
        object.__setattr__(
            self, "onboarding_steps", _validate_onboarding_steps(self.onboarding_steps)
        )

    def to_dict(self) -> dict[str, object]:
        """Serialize settings into a JSON-compatible dictionary."""
        return {
            "last_folder": self.last_folder,
            "duplicate_strategy": self.duplicate_strategy.value,
            "theme": self.theme.value,
            "reduced_motion": self.reduced_motion,
            "onboarding_completed": self.onboarding_completed,
            "onboarding_steps": list(self.onboarding_steps),
        }

    @classmethod
    def from_dict(cls, raw: dict[str, object]) -> AppSettings:
        """Strictly parse and validate settings loaded from JSON storage."""
        if not isinstance(raw, dict):
            raise ValueError("Settings data must be a JSON object.")

        last_folder = _validate_last_folder(raw.get("last_folder"))

        raw_strategy = raw.get("duplicate_strategy", DuplicateStrategy.RENAME.value)
        if not isinstance(raw_strategy, str):
            raise ValueError("duplicate_strategy must be a string.")
        try:
            duplicate_strategy = DuplicateStrategy(raw_strategy)
        except ValueError as error:
            raise ValueError(f"Invalid duplicate_strategy: {raw_strategy!r}.") from error

        raw_theme = raw.get("theme", ThemePreference.SYSTEM.value)
        if not isinstance(raw_theme, str):
            raise ValueError("theme must be a string.")
        try:
            theme = ThemePreference(raw_theme)
        except ValueError as error:
            raise ValueError(f"Invalid theme preference: {raw_theme!r}.") from error

        raw_reduced = raw.get("reduced_motion", False)
        if not isinstance(raw_reduced, bool):
            raise ValueError("reduced_motion must be a boolean.")

        raw_onboarded = raw.get("onboarding_completed", False)
        if not isinstance(raw_onboarded, bool):
            raise ValueError("onboarding_completed must be a boolean.")

        onboarding_steps = _validate_onboarding_steps(raw.get("onboarding_steps"))

        return cls(
            schema_version=SETTINGS_SCHEMA_VERSION,
            last_folder=last_folder,
            duplicate_strategy=duplicate_strategy,
            theme=theme,
            reduced_motion=raw_reduced,
            onboarding_completed=raw_onboarded,
            onboarding_steps=onboarding_steps,
        )


@dataclass(frozen=True)
class SettingsLoadResult:
    """Outcome details from loading persisted settings."""

    settings: AppSettings
    recovered_from_corruption: bool = False
    warning: str | None = None
    backup_path: Path | None = None


class SettingsService:
    """
    Loads, validates, and atomically persists ``AppSettings``.

    - Missing files yield documented default ``AppSettings()``.
    - Corrupt JSON, invalid encodings, or invalid setting values preserve the
      corrupt original via ``AtomicJsonStore.quarantine_corrupt()``, record
      the recovery details on ``last_load_result``, and return defaults.
    - Unsupported future schema versions raise ``UnsupportedSchemaVersionError``
      so newer settings files are never silently overwritten.
    - Write failures raise ``StorageError`` and never claim success.
    """

    def __init__(
        self,
        *,
        store: AtomicJsonStore | None = None,
        base_dir: PathLike | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        if store is not None:
            self._store = store
        else:
            paths = get_app_data_paths(base_dir)
            self._store = AtomicJsonStore(
                paths.settings_file,
                schema_version=SETTINGS_SCHEMA_VERSION,
            )
        self._logger = logger
        self._current: AppSettings = AppSettings()
        self.last_load_result: SettingsLoadResult = SettingsLoadResult(settings=self._current)

    @property
    def current(self) -> AppSettings:
        """Return the latest immutable ``AppSettings`` snapshot."""
        return self._current

    @property
    def path(self) -> Path:
        """Return the backing settings JSON file path."""
        return self._store.path

    def load(self) -> AppSettings:
        """Load and validate settings from disk, recovering safely from corruption."""
        try:
            raw = self._store.load()
        except UnsupportedSchemaVersionError:
            safe_log(
                self._logger,
                logging.ERROR,
                "settings_unsupported_schema",
                exc_info=True,
            )
            raise
        except CorruptDataError as error:
            defaults = AppSettings()
            self._current = defaults
            warning = f"Recovered default settings after corruption: {error}"
            self.last_load_result = SettingsLoadResult(
                settings=defaults,
                recovered_from_corruption=True,
                warning=warning,
                backup_path=error.backup_path,
            )
            safe_log(
                self._logger,
                logging.WARNING,
                "settings_corrupt_recovered",
                backup_created=error.backup_path is not None,
            )
            return defaults
        except StorageError:
            safe_log(
                self._logger,
                logging.ERROR,
                "settings_load_failed",
                exc_info=True,
            )
            raise

        if raw is None:
            defaults = AppSettings()
            self._current = defaults
            self.last_load_result = SettingsLoadResult(settings=defaults)
            return defaults

        try:
            settings = AppSettings.from_dict(raw)
        except ValueError as error:
            backup = self._store.quarantine_corrupt()
            defaults = AppSettings()
            self._current = defaults
            warning = f"Invalid settings values; recovered defaults: {error}"
            self.last_load_result = SettingsLoadResult(
                settings=defaults,
                recovered_from_corruption=True,
                warning=warning,
                backup_path=backup,
            )
            safe_log(
                self._logger,
                logging.WARNING,
                "settings_invalid_values_recovered",
                backup_created=backup is not None,
            )
            return defaults

        self._current = settings
        self.last_load_result = SettingsLoadResult(settings=settings)
        return settings

    def save(self, settings: AppSettings) -> AppSettings:
        """Atomically persist validated ``settings``."""
        if not isinstance(settings, AppSettings):
            raise TypeError("settings must be an AppSettings instance.")
        try:
            self._store.save(settings.to_dict())
        except StorageError:
            safe_log(
                self._logger,
                logging.ERROR,
                "settings_save_failed",
                exc_info=True,
            )
            raise
        self._current = settings
        self.last_load_result = SettingsLoadResult(settings=settings)
        return settings

    def update(
        self,
        *,
        last_folder: str | _UnsetType | None = _UNSET,
        duplicate_strategy: DuplicateStrategy | _UnsetType = _UNSET,
        theme: ThemePreference | _UnsetType = _UNSET,
        reduced_motion: bool | _UnsetType = _UNSET,
        onboarding_completed: bool | _UnsetType = _UNSET,
        onboarding_steps: tuple[str, ...] | list[str] | _UnsetType = _UNSET,
    ) -> AppSettings:
        """Create, validate, and atomically save an updated ``AppSettings``."""
        new_last_folder = (
            self._current.last_folder if isinstance(last_folder, _UnsetType) else last_folder
        )
        new_strategy = (
            self._current.duplicate_strategy
            if isinstance(duplicate_strategy, _UnsetType)
            else duplicate_strategy
        )
        new_theme = self._current.theme if isinstance(theme, _UnsetType) else theme
        new_reduced_motion = (
            self._current.reduced_motion
            if isinstance(reduced_motion, _UnsetType)
            else reduced_motion
        )
        new_onboarding_completed = (
            self._current.onboarding_completed
            if isinstance(onboarding_completed, _UnsetType)
            else onboarding_completed
        )
        new_onboarding_steps = (
            self._current.onboarding_steps
            if isinstance(onboarding_steps, _UnsetType)
            else (
                tuple(onboarding_steps) if isinstance(onboarding_steps, list) else onboarding_steps
            )
        )
        updated = AppSettings(
            schema_version=SETTINGS_SCHEMA_VERSION,
            last_folder=new_last_folder,
            duplicate_strategy=new_strategy,
            theme=new_theme,
            reduced_motion=new_reduced_motion,
            onboarding_completed=new_onboarding_completed,
            onboarding_steps=new_onboarding_steps,
        )
        return self.save(updated)


__all__ = [
    "SETTINGS_SCHEMA_VERSION",
    "AppSettings",
    "SettingsLoadResult",
    "SettingsService",
    "ThemePreference",
]
