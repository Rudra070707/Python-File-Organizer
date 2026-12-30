"""Persistent Organization Profiles service with atomic storage and safe apply/import/export.

This module intentionally contains no Tkinter or GUI imports.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path

if __package__ and "." in __package__:
    from ..core import safe_fs
    from ..core.profiles import (
        MAX_PROFILE_NAME_LENGTH,
        PROFILE_SCHEMA_VERSION,
        ActiveProfileState,
        ActiveProfileStatus,
        ApplyRecoveryReport,
        DuplicateProfileNameError,
        OrganizationProfile,
        ProfileApplyError,
        ProfileApplyJournal,
        ProfileNotFoundError,
        ProfilesStoreData,
        ProfileValidationError,
        build_starter_profiles,
        compute_profile_rules_fingerprint,
        generate_profile_id,
        normalize_profile_description,
        normalize_profile_name,
        profile_name_key,
        utc_now_iso,
    )
    from ..core.rules import RulesConfig
    from ..infrastructure.logging_setup import redact_path, safe_log
    from ..infrastructure.storage import (
        DEFAULT_MAX_JSON_BYTES,
        AtomicJsonStore,
        CorruptDataError,
        PathLike,
        StorageError,
        UnsupportedSchemaVersionError,
        _ensure_safe_parent_dir,
        _validate_storage_file_path,
        get_app_data_paths,
    )
    from .rules_service import RulesService
else:
    from core import safe_fs
    from core.profiles import (
        MAX_PROFILE_NAME_LENGTH,
        PROFILE_SCHEMA_VERSION,
        ActiveProfileState,
        ActiveProfileStatus,
        ApplyRecoveryReport,
        DuplicateProfileNameError,
        OrganizationProfile,
        ProfileApplyError,
        ProfileApplyJournal,
        ProfileNotFoundError,
        ProfilesStoreData,
        ProfileValidationError,
        build_starter_profiles,
        compute_profile_rules_fingerprint,
        generate_profile_id,
        normalize_profile_description,
        normalize_profile_name,
        profile_name_key,
        utc_now_iso,
    )
    from core.rules import RulesConfig
    from infrastructure.logging_setup import redact_path, safe_log
    from infrastructure.storage import (
        DEFAULT_MAX_JSON_BYTES,
        AtomicJsonStore,
        CorruptDataError,
        PathLike,
        StorageError,
        UnsupportedSchemaVersionError,
        _ensure_safe_parent_dir,
        _validate_storage_file_path,
        get_app_data_paths,
    )
    from services.rules_service import RulesService


@dataclass(frozen=True)
class ProfileLoadResult:
    """Outcome details from loading persisted profiles."""

    data: ProfilesStoreData
    recovered_from_corruption: bool = False
    warning: str | None = None
    backup_path: Path | None = None


def _disambiguate_name(base_name: str, existing_keys: set[str]) -> str:
    """Return a unique name within ``MAX_PROFILE_NAME_LENGTH`` without silent overwrite."""
    if profile_name_key(base_name) not in existing_keys:
        return base_name
    counter = 2
    while True:
        suffix = f" ({counter})"
        trimmed = base_name[: MAX_PROFILE_NAME_LENGTH - len(suffix)].rstrip()
        candidate = f"{trimmed}{suffix}"
        if profile_name_key(candidate) not in existing_keys:
            return candidate
        counter += 1


def _write_json_atomic(target: Path, payload: dict[str, object]) -> None:
    """Write human-readable UTF-8 JSON atomically without clobbering on failure."""
    safe_target = _validate_storage_file_path(target)
    if safe_fs._is_link_or_junction(safe_target):
        raise StorageError(f"Refusing to overwrite symlink or junction: {safe_target}")
    _ensure_safe_parent_dir(safe_target.parent)

    encoded = (json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode(
        "utf-8"
    )
    tmp_path: Path | None = None
    try:
        fd, raw_tmp = tempfile.mkstemp(
            prefix=f".{safe_target.name}.",
            suffix=".tmp",
            dir=str(safe_target.parent),
        )
        tmp_path = Path(raw_tmp)
        try:
            with os.fdopen(fd, "wb") as handle:
                fd = -1
                handle.write(encoded)
                handle.flush()
                os.fsync(handle.fileno())
        finally:
            if fd != -1:
                with contextlib.suppress(OSError):
                    os.close(fd)
        os.replace(tmp_path, safe_target)
        tmp_path = None
    except OSError as error:
        raise StorageError(f"Could not export profile to {safe_target}: {error}") from error
    finally:
        if tmp_path is not None:
            with contextlib.suppress(OSError):
                tmp_path.unlink()


def _read_portable_profile_file(source: PathLike, *, max_bytes: int) -> OrganizationProfile:
    """Read and strictly validate a portable exported profile JSON file."""
    target = _validate_storage_file_path(source)
    if safe_fs._is_link_or_junction(target):
        raise StorageError(f"Refusing to import from symlink or junction: {target}")
    if not target.is_file():
        raise StorageError(f"Profile file does not exist or is not a file: {target}")

    try:
        size = target.stat().st_size
    except OSError as error:
        raise StorageError(f"Could not inspect profile file {target}: {error}") from error
    if size > max_bytes:
        raise ProfileValidationError(
            f"Profile file exceeds maximum allowed size ({max_bytes} bytes)."
        )

    try:
        raw_bytes = target.read_bytes()
    except OSError as error:
        raise StorageError(f"Could not read profile file {target}: {error}") from error

    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as error:
        raise ProfileValidationError("Imported profile file must be valid UTF-8.") from error

    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as error:
        raise ProfileValidationError(f"Imported profile contains invalid JSON: {error}") from error

    return OrganizationProfile.from_portable_dict(parsed)


class ProfileService:
    """
    Manages persistent Organization Profiles in ``profiles/profiles.json``.

    Locking strategy (strictly acyclic):
    1. ``self._apply_lock`` serializes ``apply_profile()`` and
       ``recover_pending_apply()`` (never held during filesystem scans).
    2. ``RulesService.lock`` guards rules persistence during two-phase apply.
    3. ``self._lock`` is ALWAYS a leaf lock protecting ``profiles.json`` and
       in-memory ``self._data`` — it never acquires ``self._apply_lock`` or
       ``RulesService.lock``.
    """

    def __init__(
        self,
        *,
        rules_service: RulesService | None = None,
        store: AtomicJsonStore | None = None,
        journal_path: PathLike | None = None,
        base_dir: PathLike | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        if store is not None:
            self._store = store
            default_journal = self._store.path.parent / "profiles.apply_journal.json"
        else:
            paths = get_app_data_paths(base_dir)
            if paths.profiles_file is None:
                raise StorageError("Profiles storage path is not configured.")
            self._store = AtomicJsonStore(
                paths.profiles_file,
                schema_version=PROFILE_SCHEMA_VERSION,
            )
            default_journal = paths.profiles_apply_journal_file or (
                self._store.path.parent / "profiles.apply_journal.json"
            )
        self._journal_path: Path = (
            Path(journal_path) if journal_path is not None else default_journal
        )
        self._rules_service = rules_service
        self._logger = logger
        self._apply_lock = threading.Lock()
        self._lock = threading.RLock()
        self._data: ProfilesStoreData = ProfilesStoreData()
        self._last_load_result: ProfileLoadResult = ProfileLoadResult(data=self._data)

    @property
    def path(self) -> Path:
        return self._store.path

    @property
    def journal_path(self) -> Path:
        return self._journal_path

    @property
    def lock(self) -> threading.RLock:
        return self._lock

    @property
    def last_load_result(self) -> ProfileLoadResult:
        with self._lock:
            return self._last_load_result

    @property
    def active_profile_id(self) -> str | None:
        with self._lock:
            return self._data.active_profile_id

    @property
    def active_profile(self) -> OrganizationProfile | None:
        with self._lock:
            aid = self._data.active_profile_id
            if aid is None:
                return None
            return next((p for p in self._data.profiles if p.profile_id == aid), None)

    def get_active_profile_state(
        self,
        *,
        rules_config: RulesConfig | None = None,
    ) -> ActiveProfileState:
        """
        Return the canonical drift-checked active-profile status.

        Reads ``RulesService.current`` before acquiring leaf ``self._lock``
        so lock order remains strictly acyclic.
        """
        current_cfg = rules_config
        if current_cfg is None and self._rules_service is not None:
            current_cfg = self._rules_service.current
        current_fp = (
            compute_profile_rules_fingerprint(current_cfg) if current_cfg is not None else None
        )

        with self._lock:
            aid = self._data.active_profile_id
            if aid is None:
                return ActiveProfileState(
                    status=ActiveProfileStatus.NONE,
                    current_rules_fingerprint=current_fp,
                )
            profile = next((p for p in self._data.profiles if p.profile_id == aid), None)
            if profile is None:
                return ActiveProfileState(
                    status=ActiveProfileStatus.NONE,
                    current_rules_fingerprint=current_fp,
                )
            prof_fp = compute_profile_rules_fingerprint(profile.rules_config)
            if current_fp is None or current_fp == prof_fp:
                return ActiveProfileState(
                    status=ActiveProfileStatus.ACTIVE,
                    profile_id=profile.profile_id,
                    profile_name=profile.name,
                    profile_fingerprint=prof_fp,
                    current_rules_fingerprint=current_fp,
                )
            return ActiveProfileState(
                status=ActiveProfileStatus.MODIFIED,
                profile_id=profile.profile_id,
                profile_name=profile.name,
                profile_fingerprint=prof_fp,
                current_rules_fingerprint=current_fp,
            )

    def _read_apply_journal(self) -> ProfileApplyJournal | None:
        if not safe_fs._entry_exists_strict(self._journal_path):
            return None
        if safe_fs._is_link_or_junction(self._journal_path):
            raise StorageError(
                f"Refusing to read symlink/junction apply journal: {self._journal_path}"
            )
        try:
            raw_bytes = self._journal_path.read_bytes()
        except OSError as error:
            raise StorageError(f"Could not read profile apply journal: {error}") from error
        try:
            parsed = json.loads(raw_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ProfileValidationError(
                f"Profile apply journal is corrupt (preserved for safety): {error}"
            ) from error
        return ProfileApplyJournal.from_dict(parsed)

    def _write_apply_journal(self, journal: ProfileApplyJournal) -> None:
        _write_json_atomic(self._journal_path, journal.to_dict())

    def _clear_apply_journal(self) -> bool:
        try:
            if safe_fs._entry_exists_strict(self._journal_path):
                self._journal_path.unlink()
            return True
        except OSError:
            safe_log(self._logger, logging.WARNING, "profile_journal_cleanup_failed", exc_info=True)
            return False

    def _recover_pending_apply_unlocked(
        self,
        target_rules: RulesService,
    ) -> ApplyRecoveryReport:
        """Reconcile an interrupted two-phase apply while caller holds ``_apply_lock``."""
        journal = self._read_apply_journal()
        if journal is None:
            return ApplyRecoveryReport(status="none")

        current_fp = target_rules.fingerprint()
        if current_fp == journal.target_rules_fingerprint:
            with self._lock:
                exists = any(p.profile_id == journal.target_profile_id for p in self._data.profiles)
                desired_active = journal.target_profile_id if exists else None
                if self._data.active_profile_id != desired_active:
                    updated = ProfilesStoreData(
                        active_profile_id=desired_active,
                        profiles=self._data.profiles,
                    )
                    self._persist_unlocked(updated)
            self._clear_apply_journal()
            status = "recovered_applied" if desired_active is not None else "recovered_cleared"
            return ApplyRecoveryReport(
                status=status,
                message=(
                    f"Recovered interrupted profile apply for '{desired_active}'."
                    if desired_active is not None
                    else "Recovered interrupted profile apply; target profile no longer exists."
                ),
                active_profile_id=desired_active,
            )

        if current_fp == journal.previous_rules_fingerprint:
            with self._lock:
                prev_id = journal.previous_active_profile_id
                valid_prev = (
                    prev_id
                    if (
                        prev_id is not None
                        and any(p.profile_id == prev_id for p in self._data.profiles)
                    )
                    else None
                )
                if self._data.active_profile_id != valid_prev:
                    updated = ProfilesStoreData(
                        active_profile_id=valid_prev,
                        profiles=self._data.profiles,
                    )
                    self._persist_unlocked(updated)
            self._clear_apply_journal()
            return ApplyRecoveryReport(
                status="recovered_rolled_back",
                message="Recovered interrupted profile apply; previous configuration retained.",
                active_profile_id=valid_prev,
            )

        # Rules were changed externally after interruption; do NOT overwrite them.
        with self._lock:
            matching = next(
                (
                    p.profile_id
                    for p in self._data.profiles
                    if compute_profile_rules_fingerprint(p.rules_config) == current_fp
                ),
                None,
            )
            if self._data.active_profile_id != matching:
                updated = ProfilesStoreData(
                    active_profile_id=matching,
                    profiles=self._data.profiles,
                )
                self._persist_unlocked(updated)
        self._clear_apply_journal()
        return ApplyRecoveryReport(
            status="recovered_external_change",
            message=(
                "Cleared stale profile apply journal while preserving newer external rule changes."
            ),
            active_profile_id=matching,
        )

    def recover_pending_apply(
        self,
        *,
        rules_service: RulesService | None = None,
    ) -> ApplyRecoveryReport:
        """Inspect and recover any interrupted two-phase profile application."""
        target_rules = rules_service or self._rules_service
        if target_rules is None:
            return ApplyRecoveryReport(status="none")
        with self._apply_lock:
            return self._recover_pending_apply_unlocked(target_rules)

    def _set_data(
        self,
        data: ProfilesStoreData,
        *,
        load_result: ProfileLoadResult | None = None,
    ) -> None:
        with self._lock:
            result = ProfileLoadResult(data=data) if load_result is None else load_result
            self._data = data
            self._last_load_result = result

    def _persist_unlocked(self, updated: ProfilesStoreData) -> ProfilesStoreData:
        self._store.save(updated.to_dict())
        self._set_data(updated)
        return updated

    def load(self) -> ProfilesStoreData:
        """Load and validate saved profiles from disk under ``self._lock``."""
        log_event: tuple[int, str, bool] | None = None
        with self._lock:
            try:
                raw = self._store.load()
            except UnsupportedSchemaVersionError:
                safe_log(self._logger, logging.ERROR, "profiles_unsupported_schema", exc_info=True)
                raise
            except CorruptDataError as error:
                empty = ProfilesStoreData()
                self._set_data(
                    empty,
                    load_result=ProfileLoadResult(
                        data=empty,
                        recovered_from_corruption=True,
                        warning=f"Recovered empty profiles after corruption: {error}",
                        backup_path=error.backup_path,
                    ),
                )
                log_event = (
                    logging.WARNING,
                    "profiles_corrupt_recovered",
                    error.backup_path is not None,
                )
                result = empty
            except StorageError:
                safe_log(self._logger, logging.ERROR, "profiles_load_failed", exc_info=True)
                raise
            else:
                if raw is None:
                    empty = ProfilesStoreData()
                    self._set_data(empty)
                    result = empty
                else:
                    try:
                        data = ProfilesStoreData.from_dict(raw)
                    except (ValueError, UnsupportedSchemaVersionError) as error:
                        if isinstance(error, UnsupportedSchemaVersionError):
                            raise
                        backup = self._store.quarantine_corrupt()
                        empty = ProfilesStoreData()
                        self._set_data(
                            empty,
                            load_result=ProfileLoadResult(
                                data=empty,
                                recovered_from_corruption=True,
                                warning=f"Invalid profiles data; recovered defaults: {error}",
                                backup_path=backup,
                            ),
                        )
                        log_event = (
                            logging.WARNING,
                            "profiles_invalid_values_recovered",
                            backup is not None,
                        )
                        result = empty
                    else:
                        self._set_data(data)
                        result = data

        if log_event is not None:
            level, event_name, backup_created = log_event
            safe_log(self._logger, level, event_name, backup_created=backup_created)
        return result

    def list_profiles(self) -> tuple[OrganizationProfile, ...]:
        """Return saved profiles ordered alphabetically by name."""
        with self._lock:
            return tuple(sorted(self._data.profiles, key=lambda p: profile_name_key(p.name)))

    def get_profile(self, profile_id: str) -> OrganizationProfile:
        """Retrieve a profile by ``profile_id`` or raise ``ProfileNotFoundError``."""
        with self._lock:
            for prof in self._data.profiles:
                if prof.profile_id == profile_id:
                    return prof
            raise ProfileNotFoundError(f"Profile not found: {profile_id!r}")

    def _resolve_rules_config(self, rules_config: RulesConfig | None) -> RulesConfig:
        if rules_config is not None:
            if not isinstance(rules_config, RulesConfig):
                raise ProfileValidationError("rules_config must be a RulesConfig instance.")
            return RulesConfig.from_dict(rules_config.to_dict())
        if self._rules_service is None:
            raise ProfileValidationError(
                "No rules_config provided and no RulesService is configured."
            )
        return self._rules_service.current

    def create_profile(
        self,
        name: str,
        *,
        description: str = "",
        rules_config: RulesConfig | None = None,
        is_starter: bool = False,
    ) -> OrganizationProfile:
        """Create and persist a new profile from ``rules_config`` or active rules."""
        valid_name = normalize_profile_name(name)
        valid_desc = normalize_profile_description(description)
        cfg = self._resolve_rules_config(rules_config)
        now = utc_now_iso()

        with self._lock:
            existing_keys = {profile_name_key(p.name) for p in self._data.profiles}
            if profile_name_key(valid_name) in existing_keys:
                raise DuplicateProfileNameError(f"A profile named {valid_name!r} already exists.")
            existing_ids = {p.profile_id for p in self._data.profiles}
            new_id = generate_profile_id()
            while new_id in existing_ids:
                new_id = generate_profile_id()
            profile = OrganizationProfile(
                profile_id=new_id,
                name=valid_name,
                description=valid_desc,
                created_at=now,
                updated_at=now,
                is_starter=is_starter,
                rules_config=cfg,
            )
            updated = ProfilesStoreData(
                active_profile_id=self._data.active_profile_id,
                profiles=(*self._data.profiles, profile),
            )
            self._persist_unlocked(updated)
        safe_log(self._logger, logging.INFO, "profile_created", profile_id=profile.profile_id)
        return profile

    def rename_profile(self, profile_id: str, new_name: str) -> OrganizationProfile:
        """Atomically rename an existing profile while rejecting duplicates."""
        valid_name = normalize_profile_name(new_name)
        with self._lock:
            target = next((p for p in self._data.profiles if p.profile_id == profile_id), None)
            if target is None:
                raise ProfileNotFoundError(f"Profile not found: {profile_id!r}")
            new_key = profile_name_key(valid_name)
            for other in self._data.profiles:
                if other.profile_id != profile_id and profile_name_key(other.name) == new_key:
                    raise DuplicateProfileNameError(
                        f"A profile named {valid_name!r} already exists."
                    )
            renamed = OrganizationProfile(
                profile_id=target.profile_id,
                name=valid_name,
                description=target.description,
                schema_version=target.schema_version,
                created_at=target.created_at,
                updated_at=utc_now_iso(),
                is_starter=target.is_starter,
                rules_config=target.rules_config,
            )
            new_profiles = tuple(
                renamed if p.profile_id == profile_id else p for p in self._data.profiles
            )
            updated = ProfilesStoreData(
                active_profile_id=self._data.active_profile_id,
                profiles=new_profiles,
            )
            self._persist_unlocked(updated)
        return renamed

    def update_description(self, profile_id: str, description: str) -> OrganizationProfile:
        """Atomically update a profile's description."""
        valid_desc = normalize_profile_description(description)
        with self._lock:
            target = next((p for p in self._data.profiles if p.profile_id == profile_id), None)
            if target is None:
                raise ProfileNotFoundError(f"Profile not found: {profile_id!r}")
            edited = OrganizationProfile(
                profile_id=target.profile_id,
                name=target.name,
                description=valid_desc,
                schema_version=target.schema_version,
                created_at=target.created_at,
                updated_at=utc_now_iso(),
                is_starter=target.is_starter,
                rules_config=target.rules_config,
            )
            new_profiles = tuple(
                edited if p.profile_id == profile_id else p for p in self._data.profiles
            )
            updated = ProfilesStoreData(
                active_profile_id=self._data.active_profile_id,
                profiles=new_profiles,
            )
            self._persist_unlocked(updated)
        return edited

    def update_profile_from_rules(
        self,
        profile_id: str,
        *,
        rules_config: RulesConfig | None = None,
    ) -> OrganizationProfile:
        """Replace a saved profile's rules with ``rules_config`` or current active rules."""
        cfg = self._resolve_rules_config(rules_config)
        with self._lock:
            target = next((p for p in self._data.profiles if p.profile_id == profile_id), None)
            if target is None:
                raise ProfileNotFoundError(f"Profile not found: {profile_id!r}")
            edited = OrganizationProfile(
                profile_id=target.profile_id,
                name=target.name,
                description=target.description,
                schema_version=target.schema_version,
                created_at=target.created_at,
                updated_at=utc_now_iso(),
                is_starter=False,
                rules_config=cfg,
            )
            new_profiles = tuple(
                edited if p.profile_id == profile_id else p for p in self._data.profiles
            )
            updated = ProfilesStoreData(
                active_profile_id=self._data.active_profile_id,
                profiles=new_profiles,
            )
            self._persist_unlocked(updated)
        return edited

    def delete_profile(self, profile_id: str) -> None:
        """Delete a profile atomically; clears active pointer if it was active."""
        with self._lock:
            remaining = tuple(p for p in self._data.profiles if p.profile_id != profile_id)
            if len(remaining) == len(self._data.profiles):
                raise ProfileNotFoundError(f"Profile not found: {profile_id!r}")
            new_active = (
                None if self._data.active_profile_id == profile_id else self._data.active_profile_id
            )
            updated = ProfilesStoreData(
                active_profile_id=new_active,
                profiles=remaining,
            )
            self._persist_unlocked(updated)
        safe_log(self._logger, logging.INFO, "profile_deleted", profile_id=profile_id)

    def apply_profile(
        self,
        profile_id: str,
        *,
        rules_service: RulesService | None = None,
    ) -> RulesConfig:
        """
        Validate and apply ``profile_id`` to ``RulesService`` using a serialized,
        journaled two-phase protocol.

        Lock order: ``self._apply_lock`` -> ``target_rules.lock`` -> ``self._lock``.

        Failure semantics:
        - Pre-existing corrupt or future-schema apply journal refuses the new
          apply without modifying rules, profiles, or the journal.
        - Phase 1 (``target_rules.save``) failure clears the journal and raises
          ``ProfileApplyError(rules_persisted=False, rolled_back=True)``.
        - Phase 2 (``profiles.json`` update) failure attempts compensation
          rollback via ``target_rules.save(previous_rules)``. If rollback
          succeeds, the journal is cleared and ``ProfileApplyError(...,
          rules_persisted=True, rolled_back=True)`` is raised. If rollback also
          fails, the journal is retained on disk for startup recovery.
        """
        target_rules = rules_service or self._rules_service
        if target_rules is None:
            raise ProfileValidationError("No RulesService is configured to apply profiles.")

        with self._apply_lock:
            # Refuse to overwrite any corrupt/unsupported pending apply journal.
            self._recover_pending_apply_unlocked(target_rules)

            with target_rules.lock:
                with self._lock:
                    profile = self.get_profile(profile_id)
                    validated_cfg = RulesConfig.from_dict(profile.rules_config.to_dict())
                    previous_active_id = self._data.active_profile_id

                previous_rules = target_rules.current
                previous_fp = target_rules.fingerprint()
                target_fp = compute_profile_rules_fingerprint(validated_cfg)

                journal = ProfileApplyJournal(
                    target_profile_id=profile_id,
                    target_rules_fingerprint=target_fp,
                    previous_rules_fingerprint=previous_fp,
                    previous_rules_config=previous_rules,
                    previous_active_profile_id=previous_active_id,
                )
                self._write_apply_journal(journal)

                # Phase 1: persist active rules via RulesService public API.
                try:
                    saved_cfg = target_rules.save(validated_cfg)
                except (StorageError, ValueError) as error:
                    cleared = self._clear_apply_journal()
                    raise ProfileApplyError(
                        f"Could not save active rules while applying profile: {error}",
                        rules_persisted=False,
                        metadata_persisted=False,
                        rolled_back=True,
                        journal_retained=not cleared,
                        active_profile_id=previous_active_id,
                    ) from error

                # Phase 2: persist active_profile_id in profiles.json (leaf lock).
                try:
                    with self._lock:
                        still_exists = any(p.profile_id == profile_id for p in self._data.profiles)
                        new_active_id = profile_id if still_exists else None
                        updated = ProfilesStoreData(
                            active_profile_id=new_active_id,
                            profiles=self._data.profiles,
                        )
                        self._persist_unlocked(updated)
                except (StorageError, ValueError) as meta_error:
                    # Attempt compensation rollback of rules.json to previous_rules.
                    try:
                        target_rules.save(previous_rules)
                    except (StorageError, ValueError) as rollback_error:
                        raise ProfileApplyError(
                            f"Profile metadata save failed ({meta_error}) and rolling back "
                            f"active rules also failed ({rollback_error}). "
                            "Recovery journal retained.",
                            rules_persisted=True,
                            metadata_persisted=False,
                            rolled_back=False,
                            journal_retained=True,
                            active_profile_id=previous_active_id,
                        ) from meta_error
                    cleared = self._clear_apply_journal()
                    raise ProfileApplyError(
                        f"Could not update active profile metadata ({meta_error}); "
                        "active rules were rolled back to the previous configuration.",
                        rules_persisted=True,
                        metadata_persisted=False,
                        rolled_back=True,
                        journal_retained=not cleared,
                        active_profile_id=previous_active_id,
                    ) from meta_error

                self._clear_apply_journal()

        safe_log(self._logger, logging.INFO, "profile_applied", profile_id=profile_id)
        return saved_cfg

    def install_starter_profiles(self) -> tuple[tuple[OrganizationProfile, ...], int]:
        """
        Add missing built-in starter profiles (Work, Study, Personal).

        Never overwrites existing user profiles and never auto-activates any
        starter profile.
        """
        starters = build_starter_profiles()
        added: list[OrganizationProfile] = []
        with self._lock:
            existing_ids = {p.profile_id for p in self._data.profiles}
            existing_names = {profile_name_key(p.name) for p in self._data.profiles}
            new_profiles = list(self._data.profiles)
            for starter in starters:
                if (
                    starter.profile_id in existing_ids
                    or profile_name_key(starter.name) in existing_names
                ):
                    continue
                new_profiles.append(starter)
                existing_ids.add(starter.profile_id)
                existing_names.add(profile_name_key(starter.name))
                added.append(starter)
            if not added:
                return (tuple(sorted(self._data.profiles, key=lambda p: p.name.casefold())), 0)
            updated = ProfilesStoreData(
                active_profile_id=self._data.active_profile_id,
                profiles=tuple(new_profiles),
            )
            self._persist_unlocked(updated)
            return (
                tuple(sorted(updated.profiles, key=lambda p: p.name.casefold())),
                len(added),
            )

    def export_profile(self, profile_id: str, target_path: PathLike) -> Path:
        """Export one profile as portable UTF-8 JSON without machine-specific paths."""
        with self._lock:
            profile = self.get_profile(profile_id)
            envelope = profile.to_portable_dict()
        out = Path(target_path)
        _write_json_atomic(out, envelope)
        safe_log(
            self._logger,
            logging.INFO,
            "profile_exported",
            profile_id=profile_id,
            target=redact_path(out),
        )
        return out

    def peek_import_profile(self, source_path: PathLike) -> OrganizationProfile:
        """Validate a portable profile JSON file without modifying stored profiles."""
        return _read_portable_profile_file(source_path, max_bytes=DEFAULT_MAX_JSON_BYTES)

    def import_profile(
        self,
        source_path: PathLike,
        *,
        duplicate_strategy: str = "error",
        rename_to: str | None = None,
    ) -> OrganizationProfile:
        """
        Validate and import a portable profile JSON file without activating it.

        ``duplicate_strategy``:
        - ``"error"`` (default): raises ``DuplicateProfileNameError`` on name collision.
        - ``"rename"``: uses ``rename_to`` (if supplied) or appends a numeric suffix.
        """
        if duplicate_strategy not in ("error", "rename"):
            raise ValueError("duplicate_strategy must be 'error' or 'rename'.")

        imported = _read_portable_profile_file(source_path, max_bytes=DEFAULT_MAX_JSON_BYTES)
        now = utc_now_iso()

        with self._lock:
            existing_names = {profile_name_key(p.name) for p in self._data.profiles}
            existing_ids = {p.profile_id for p in self._data.profiles}

            desired_name = imported.name
            if rename_to is not None:
                desired_name = normalize_profile_name(rename_to)
            if profile_name_key(desired_name) in existing_names:
                if duplicate_strategy == "error":
                    raise DuplicateProfileNameError(
                        f"A profile named {desired_name!r} already exists."
                    )
                desired_name = _disambiguate_name(desired_name, existing_names)

            # Never trust an imported ID to overwrite an existing local profile.
            new_id = generate_profile_id()
            while new_id in existing_ids:
                new_id = generate_profile_id()

            stored_profile = OrganizationProfile(
                profile_id=new_id,
                name=desired_name,
                description=imported.description,
                schema_version=PROFILE_SCHEMA_VERSION,
                created_at=imported.created_at or now,
                updated_at=now,
                is_starter=False,
                rules_config=imported.rules_config,
            )
            updated = ProfilesStoreData(
                active_profile_id=self._data.active_profile_id,
                profiles=(*self._data.profiles, stored_profile),
            )
            self._persist_unlocked(updated)

        safe_log(
            self._logger,
            logging.INFO,
            "profile_imported",
            profile_id=stored_profile.profile_id,
        )
        return stored_profile


__all__ = [
    "PROFILE_SCHEMA_VERSION",
    "ProfileLoadResult",
    "ProfileService",
]
