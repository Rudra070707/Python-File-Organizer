"""Typed immutable models, validation, and starter templates for Organization Profiles."""

from __future__ import annotations

import re
import secrets
import unicodedata
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum

if __package__ and "." in __package__:
    from ..infrastructure.storage import StorageError, UnsupportedSchemaVersionError
    from .rules import (
        RuleAction,
        RuleConfig,
        RulesConfig,
        RuleType,
        compute_rules_fingerprint,
    )
else:
    from core.rules import (
        RuleAction,
        RuleConfig,
        RulesConfig,
        RuleType,
        compute_rules_fingerprint,
    )
    from infrastructure.storage import StorageError, UnsupportedSchemaVersionError

PROFILE_SCHEMA_VERSION = 1
MAX_PROFILE_NAME_LENGTH = 80
MAX_PROFILE_DESCRIPTION_LENGTH = 400
MAX_PROFILE_ID_LENGTH = 64
MAX_PROFILES_COUNT = 200
_PROFILE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")


class ProfileError(ValueError):
    """Base error for organization profile domain failures."""


class ProfileValidationError(ProfileError):
    """Raised when a profile definition or imported JSON payload is invalid."""


class ProfileNotFoundError(ProfileError):
    """Raised when a requested profile ID does not exist."""


class DuplicateProfileNameError(ProfileError):
    """Raised when a profile name collides case-insensitively with an existing profile."""


class DuplicateProfileIdError(ProfileError):
    """Raised when a profile ID collides with an existing profile."""


class ActiveProfileStatus(StrEnum):
    """Explicit runtime relationship between active rules and saved profiles."""

    NONE = "none"
    ACTIVE = "active"
    MODIFIED = "modified"


@dataclass(frozen=True)
class ActiveProfileState:
    """Canonical drift-checked active-profile status snapshot."""

    status: ActiveProfileStatus
    profile_id: str | None = None
    profile_name: str | None = None
    profile_fingerprint: str | None = None
    current_rules_fingerprint: str | None = None


class ProfileApplyError(StorageError):
    """Raised when applying a profile fails, exposing exact resulting persistence state."""

    def __init__(
        self,
        message: str,
        *,
        rules_persisted: bool,
        metadata_persisted: bool,
        rolled_back: bool,
        journal_retained: bool,
        active_profile_id: str | None,
    ) -> None:
        super().__init__(message)
        self.rules_persisted = rules_persisted
        self.metadata_persisted = metadata_persisted
        self.rolled_back = rolled_back
        self.journal_retained = journal_retained
        self.active_profile_id = active_profile_id


@dataclass(frozen=True)
class ProfileApplyJournal:
    """Durable recovery journal written before two-phase profile application."""

    target_profile_id: str
    target_rules_fingerprint: str
    previous_rules_fingerprint: str
    previous_rules_config: RulesConfig
    previous_active_profile_id: str | None = None
    schema_version: int = PROFILE_SCHEMA_VERSION
    phase: str = "applying"
    created_at: str = ""

    def __post_init__(self) -> None:
        if (
            isinstance(self.schema_version, bool)
            or not isinstance(self.schema_version, int)
            or self.schema_version != PROFILE_SCHEMA_VERSION
        ):
            raise UnsupportedSchemaVersionError(
                f"Unsupported profile apply journal schema version {self.schema_version}.",
                found_version=self.schema_version,
                supported_version=PROFILE_SCHEMA_VERSION,
            )
        if self.phase != "applying":
            raise ProfileValidationError(f"Invalid apply journal phase: {self.phase!r}")
        valid_target = validate_profile_id(self.target_profile_id)
        object.__setattr__(self, "target_profile_id", valid_target)
        if self.previous_active_profile_id is not None:
            object.__setattr__(
                self,
                "previous_active_profile_id",
                validate_profile_id(self.previous_active_profile_id),
            )
        if not isinstance(self.target_rules_fingerprint, str) or not self.target_rules_fingerprint:
            raise ProfileValidationError("target_rules_fingerprint must be a non-empty string.")
        if (
            not isinstance(self.previous_rules_fingerprint, str)
            or not self.previous_rules_fingerprint
        ):
            raise ProfileValidationError("previous_rules_fingerprint must be a non-empty string.")
        if not isinstance(self.previous_rules_config, RulesConfig):
            raise ProfileValidationError("previous_rules_config must be a RulesConfig instance.")
        created = _validate_iso_timestamp(self.created_at or utc_now_iso(), "created_at")
        object.__setattr__(self, "created_at", created)

    def to_dict(self) -> dict[str, object]:
        return {
            "schema_version": self.schema_version,
            "phase": self.phase,
            "target_profile_id": self.target_profile_id,
            "target_rules_fingerprint": self.target_rules_fingerprint,
            "previous_active_profile_id": self.previous_active_profile_id,
            "previous_rules_fingerprint": self.previous_rules_fingerprint,
            "previous_rules_config": self.previous_rules_config.to_dict(),
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, raw: object) -> ProfileApplyJournal:
        if not isinstance(raw, dict):
            raise ProfileValidationError("Apply journal must be a JSON object.")
        if "schema_version" not in raw:
            raise ProfileValidationError("Apply journal missing required 'schema_version'.")
        found_ver = raw["schema_version"]
        if isinstance(found_ver, bool) or not isinstance(found_ver, int):
            raise ProfileValidationError("Apply journal 'schema_version' must be an integer.")
        if found_ver != PROFILE_SCHEMA_VERSION:
            raise UnsupportedSchemaVersionError(
                f"Unsupported profile apply journal schema version {found_ver} "
                f"(supported: {PROFILE_SCHEMA_VERSION}).",
                found_version=found_ver,
                supported_version=PROFILE_SCHEMA_VERSION,
            )
        prev_rules_raw = raw.get("previous_rules_config")
        if not isinstance(prev_rules_raw, dict):
            raise ProfileValidationError("Apply journal missing valid 'previous_rules_config'.")
        try:
            prev_cfg = RulesConfig.from_dict(prev_rules_raw)
        except ValueError as error:
            raise ProfileValidationError(
                f"Invalid previous_rules_config in apply journal: {error}"
            ) from error
        prev_active = raw.get("previous_active_profile_id")
        if prev_active is not None and not isinstance(prev_active, str):
            raise ProfileValidationError(
                "previous_active_profile_id in apply journal must be a string or null."
            )
        return cls(
            schema_version=found_ver,
            phase=raw.get("phase", ""),  # type: ignore[arg-type]
            target_profile_id=raw.get("target_profile_id"),  # type: ignore[arg-type]
            target_rules_fingerprint=raw.get("target_rules_fingerprint"),  # type: ignore[arg-type]
            previous_active_profile_id=prev_active,
            previous_rules_fingerprint=raw.get("previous_rules_fingerprint"),  # type: ignore[arg-type]
            previous_rules_config=prev_cfg,
            created_at=raw.get("created_at", ""),  # type: ignore[arg-type]
        )


@dataclass(frozen=True)
class ApplyRecoveryReport:
    """Result summary from inspecting/recovering ``profiles.apply_journal.json``."""

    status: str  # "none" | "recovered_applied" | "recovered_rolled_back" | "recovered_cleared" | "recovered_external_change"
    message: str = ""
    active_profile_id: str | None = None


def compute_profile_rules_fingerprint(config: RulesConfig) -> str:
    """Return the canonical SHA-256 fingerprint for a profile's ``RulesConfig``."""
    return compute_rules_fingerprint(config)


def utc_now_iso() -> str:
    """Return a stable UTC ISO-8601 timestamp string."""
    return datetime.now(UTC).isoformat(timespec="seconds")


def generate_profile_id() -> str:
    """Generate a unique opaque profile identifier (never derived from user paths)."""
    return f"prof_{secrets.token_hex(6)}"


def normalize_profile_name(raw: object) -> str:
    """Normalize and validate a user-facing profile display name."""
    if not isinstance(raw, str):
        raise ProfileValidationError("Profile name must be a string.")
    if "\x00" in raw:
        raise ProfileValidationError("Profile name must not contain NUL bytes.")
    cleaned = unicodedata.normalize("NFC", raw.strip())
    if not cleaned:
        raise ProfileValidationError("Profile name cannot be empty.")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        raise ProfileValidationError("Profile name must not contain control characters.")
    if len(cleaned) > MAX_PROFILE_NAME_LENGTH:
        raise ProfileValidationError(
            f"Profile name must be at most {MAX_PROFILE_NAME_LENGTH} characters."
        )
    return cleaned


def profile_name_key(name: str) -> str:
    """Return the canonical case-insensitive uniqueness key for a profile name."""
    return unicodedata.normalize("NFC", name.strip()).casefold()


def normalize_profile_description(raw: object) -> str:
    """Validate an optional profile description string."""
    if raw is None:
        return ""
    if not isinstance(raw, str):
        raise ProfileValidationError("Profile description must be a string.")
    if "\x00" in raw:
        raise ProfileValidationError("Profile description must not contain NUL bytes.")
    cleaned = raw.strip()
    if len(cleaned) > MAX_PROFILE_DESCRIPTION_LENGTH:
        raise ProfileValidationError(
            f"Profile description must be at most {MAX_PROFILE_DESCRIPTION_LENGTH} characters."
        )
    return cleaned


def validate_profile_id(raw: object) -> str:
    """Validate an opaque profile ID so it can never act as a path segment or traversal."""
    if not isinstance(raw, str):
        raise ProfileValidationError("profile_id must be a string.")
    cleaned = raw.strip()
    if not cleaned or len(cleaned) > MAX_PROFILE_ID_LENGTH or not _PROFILE_ID_RE.match(cleaned):
        raise ProfileValidationError(
            "profile_id must contain only letters, digits, '_' or '-' (1..64 chars)."
        )
    return cleaned


def _validate_iso_timestamp(raw: object, field_name: str) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise ProfileValidationError(f"{field_name} must be a non-empty ISO-8601 string.")
    cleaned = raw.strip()
    try:
        datetime.fromisoformat(cleaned)
    except ValueError as error:
        raise ProfileValidationError(f"{field_name} is not a valid ISO-8601 timestamp.") from error
    return cleaned


@dataclass(frozen=True)
class OrganizationProfile:
    """Immutable, portable saved organization configuration snapshot."""

    profile_id: str
    name: str
    rules_config: RulesConfig
    description: str = ""
    schema_version: int = PROFILE_SCHEMA_VERSION
    created_at: str = ""
    updated_at: str = ""
    is_starter: bool = False

    def __post_init__(self) -> None:
        if (
            isinstance(self.schema_version, bool)
            or not isinstance(self.schema_version, int)
            or self.schema_version != PROFILE_SCHEMA_VERSION
        ):
            raise ProfileValidationError(f"schema_version must be {PROFILE_SCHEMA_VERSION}.")
        valid_id = validate_profile_id(self.profile_id)
        valid_name = normalize_profile_name(self.name)
        valid_desc = normalize_profile_description(self.description)
        if not isinstance(self.rules_config, RulesConfig):
            raise ProfileValidationError("rules_config must be a RulesConfig instance.")
        if not isinstance(self.is_starter, bool):
            raise ProfileValidationError("is_starter must be a boolean.")

        now = utc_now_iso()
        created = _validate_iso_timestamp(self.created_at or now, "created_at")
        updated = _validate_iso_timestamp(self.updated_at or created, "updated_at")

        object.__setattr__(self, "profile_id", valid_id)
        object.__setattr__(self, "name", valid_name)
        object.__setattr__(self, "description", valid_desc)
        object.__setattr__(self, "created_at", created)
        object.__setattr__(self, "updated_at", updated)

    def to_dict(self) -> dict[str, object]:
        """Serialize this profile without machine-specific or absolute path data."""
        return {
            "profile_id": self.profile_id,
            "name": self.name,
            "description": self.description,
            "schema_version": self.schema_version,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "is_starter": self.is_starter,
            "rules_config": self.rules_config.to_dict(),
        }

    def to_portable_dict(self) -> dict[str, object]:
        """Return a standalone portable export JSON envelope."""
        return {
            "schema_version": PROFILE_SCHEMA_VERSION,
            "profile": self.to_dict(),
        }

    @classmethod
    def from_dict(cls, raw: object) -> OrganizationProfile:
        if not isinstance(raw, dict):
            raise ProfileValidationError("Profile entry must be a JSON object.")
        schema_ver = raw.get("schema_version", PROFILE_SCHEMA_VERSION)
        if isinstance(schema_ver, bool) or not isinstance(schema_ver, int):
            raise ProfileValidationError("Profile schema_version must be an integer.")
        if schema_ver != PROFILE_SCHEMA_VERSION:
            raise UnsupportedSchemaVersionError(
                f"Unsupported profile schema version {schema_ver} "
                f"(supported: {PROFILE_SCHEMA_VERSION}).",
                found_version=schema_ver,
                supported_version=PROFILE_SCHEMA_VERSION,
            )
        rules_raw = raw.get("rules_config")
        if not isinstance(rules_raw, dict):
            raise ProfileValidationError("Profile rules_config must be a JSON object.")
        try:
            rules_cfg = RulesConfig.from_dict(rules_raw)
        except ValueError as error:
            raise ProfileValidationError(f"Invalid rules_config in profile: {error}") from error

        is_starter = raw.get("is_starter", False)
        if not isinstance(is_starter, bool):
            raise ProfileValidationError("is_starter must be a boolean.")

        return cls(
            profile_id=raw.get("profile_id"),  # type: ignore[arg-type]
            name=raw.get("name"),  # type: ignore[arg-type]
            description=raw.get("description", ""),  # type: ignore[arg-type]
            schema_version=schema_ver,
            created_at=raw.get("created_at", ""),  # type: ignore[arg-type]
            updated_at=raw.get("updated_at", ""),  # type: ignore[arg-type]
            is_starter=is_starter,
            rules_config=rules_cfg,
        )

    @classmethod
    def from_portable_dict(cls, raw: object) -> OrganizationProfile:
        """Validate a standalone exported profile JSON envelope."""
        if not isinstance(raw, dict):
            raise ProfileValidationError("Imported profile file must contain a JSON object.")
        if "schema_version" not in raw:
            raise ProfileValidationError("Imported profile is missing required 'schema_version'.")
        found_version = raw["schema_version"]
        if isinstance(found_version, bool) or not isinstance(found_version, int):
            raise ProfileValidationError("Imported profile 'schema_version' must be an integer.")
        if found_version != PROFILE_SCHEMA_VERSION:
            raise UnsupportedSchemaVersionError(
                f"Unsupported profile schema version {found_version} "
                f"(supported: {PROFILE_SCHEMA_VERSION}).",
                found_version=found_version,
                supported_version=PROFILE_SCHEMA_VERSION,
            )
        profile_raw = raw.get("profile")
        if not isinstance(profile_raw, dict):
            raise ProfileValidationError("Imported profile is missing a valid 'profile' object.")
        return cls.from_dict(profile_raw)


@dataclass(frozen=True)
class ProfilesStoreData:
    """Immutable persisted collection of profiles and the active profile pointer."""

    schema_version: int = PROFILE_SCHEMA_VERSION
    active_profile_id: str | None = None
    profiles: tuple[OrganizationProfile, ...] = ()

    def __post_init__(self) -> None:
        if (
            isinstance(self.schema_version, bool)
            or not isinstance(self.schema_version, int)
            or self.schema_version != PROFILE_SCHEMA_VERSION
        ):
            raise ProfileValidationError(f"schema_version must be {PROFILE_SCHEMA_VERSION}.")

        profiles_tuple = tuple(self.profiles)
        if len(profiles_tuple) > MAX_PROFILES_COUNT:
            raise ProfileValidationError(f"Too many profiles (maximum: {MAX_PROFILES_COUNT}).")

        seen_ids: set[str] = set()
        seen_names: set[str] = set()
        for prof in profiles_tuple:
            if not isinstance(prof, OrganizationProfile):
                raise ProfileValidationError("Every entry must be an OrganizationProfile instance.")
            if prof.profile_id in seen_ids:
                raise DuplicateProfileIdError(f"Duplicate profile_id: {prof.profile_id!r}")
            name_key = profile_name_key(prof.name)
            if name_key in seen_names:
                raise DuplicateProfileNameError(
                    f"Duplicate profile name (case-insensitive): {prof.name!r}"
                )
            seen_ids.add(prof.profile_id)
            seen_names.add(name_key)

        if self.active_profile_id is not None:
            valid_active = validate_profile_id(self.active_profile_id)
            if valid_active not in seen_ids:
                raise ProfileNotFoundError(
                    f"active_profile_id {valid_active!r} does not match any saved profile."
                )
            object.__setattr__(self, "active_profile_id", valid_active)

        object.__setattr__(self, "profiles", profiles_tuple)

    def to_dict(self) -> dict[str, object]:
        return {
            "active_profile_id": self.active_profile_id,
            "profiles": [p.to_dict() for p in self.profiles],
        }

    @classmethod
    def from_dict(cls, raw: object) -> ProfilesStoreData:
        if not isinstance(raw, dict):
            raise ProfileValidationError("Profiles store data must be a JSON object.")
        raw_profiles = raw.get("profiles", [])
        if not isinstance(raw_profiles, list):
            raise ProfileValidationError("profiles must be a JSON array.")
        active_id = raw.get("active_profile_id")
        if active_id is not None and not isinstance(active_id, str):
            raise ProfileValidationError("active_profile_id must be a string or null.")
        return cls(
            schema_version=PROFILE_SCHEMA_VERSION,
            active_profile_id=active_id,
            profiles=tuple(OrganizationProfile.from_dict(item) for item in raw_profiles),
        )


def build_starter_profiles() -> tuple[OrganizationProfile, ...]:
    """
    Build optional example starter profiles (Work, Study, Personal).

    Starter profiles are clearly marked with ``is_starter=True``, are never
    auto-activated, and never overwrite user-created profiles.
    """
    stamp = utc_now_iso()
    work = OrganizationProfile(
        profile_id="starter_work",
        name="Work (Starter)",
        description=(
            "Example profile for office folders: skips incomplete downloads, routes "
            "invoices, contracts, and reports into flat subfolders, and groups spreadsheets "
            "and slide decks into Documents."
        ),
        created_at=stamp,
        updated_at=stamp,
        is_starter=True,
        rules_config=RulesConfig(
            custom_categories=("Invoices", "Contracts", "Reports"),
            rules=(
                RuleConfig(
                    rule_id="work_ex_tmp",
                    name="Exclude temp files",
                    action=RuleAction.EXCLUDE,
                    rule_type=RuleType.FILENAME_GLOB,
                    priority=10,
                    pattern="*.tmp",
                    description="Skip incomplete temporary files.",
                ),
                RuleConfig(
                    rule_id="work_ex_crdl",
                    name="Exclude partial Chrome downloads",
                    action=RuleAction.EXCLUDE,
                    rule_type=RuleType.FILENAME_GLOB,
                    priority=20,
                    pattern="*.crdownload",
                    description="Skip in-progress browser downloads.",
                ),
                RuleConfig(
                    rule_id="work_in_inv",
                    name="Invoices by name",
                    action=RuleAction.INCLUDE,
                    rule_type=RuleType.FILENAME_CONTAINS,
                    priority=10,
                    pattern="invoice",
                    target_category="Invoices",
                ),
                RuleConfig(
                    rule_id="work_in_contract",
                    name="Contracts by name",
                    action=RuleAction.INCLUDE,
                    rule_type=RuleType.FILENAME_CONTAINS,
                    priority=20,
                    pattern="contract",
                    target_category="Contracts",
                ),
                RuleConfig(
                    rule_id="work_in_report",
                    name="Reports by name",
                    action=RuleAction.INCLUDE,
                    rule_type=RuleType.FILENAME_CONTAINS,
                    priority=30,
                    pattern="report",
                    target_category="Reports",
                ),
                RuleConfig(
                    rule_id="work_in_xlsx",
                    name="Spreadsheets to Documents",
                    action=RuleAction.INCLUDE,
                    rule_type=RuleType.EXTENSION,
                    priority=40,
                    pattern=".xlsx",
                    target_category="Documents",
                ),
            ),
        ),
    )

    study = OrganizationProfile(
        profile_id="starter_study",
        name="Study (Starter)",
        description=(
            "Example profile for coursework: skips partial downloads and sorts lectures, "
            "assignments, and research papers into dedicated flat folders."
        ),
        created_at=stamp,
        updated_at=stamp,
        is_starter=True,
        rules_config=RulesConfig(
            custom_categories=("Lectures", "Assignments", "Research"),
            rules=(
                RuleConfig(
                    rule_id="study_ex_part",
                    name="Exclude partial downloads",
                    action=RuleAction.EXCLUDE,
                    rule_type=RuleType.FILENAME_GLOB,
                    priority=10,
                    pattern="*.part",
                    description="Skip incomplete downloads.",
                ),
                RuleConfig(
                    rule_id="study_in_lec",
                    name="Lecture files",
                    action=RuleAction.INCLUDE,
                    rule_type=RuleType.FILENAME_CONTAINS,
                    priority=10,
                    pattern="lecture",
                    target_category="Lectures",
                ),
                RuleConfig(
                    rule_id="study_in_asgn",
                    name="Assignment files",
                    action=RuleAction.INCLUDE,
                    rule_type=RuleType.FILENAME_CONTAINS,
                    priority=20,
                    pattern="assignment",
                    target_category="Assignments",
                ),
                RuleConfig(
                    rule_id="study_in_slides",
                    name="Slide decks",
                    action=RuleAction.INCLUDE,
                    rule_type=RuleType.EXTENSION,
                    priority=30,
                    pattern=".pptx",
                    target_category="Lectures",
                ),
                RuleConfig(
                    rule_id="study_in_paper",
                    name="Research papers by name",
                    action=RuleAction.INCLUDE,
                    rule_type=RuleType.FILENAME_CONTAINS,
                    priority=40,
                    pattern="paper",
                    target_category="Research",
                ),
            ),
        ),
    )

    personal = OrganizationProfile(
        profile_id="starter_personal",
        name="Personal (Starter)",
        description=(
            "Example profile for home folders: leaves hidden files and temporary downloads "
            "alone, routes receipts and travel documents, and separates large media (>= 50 MB)."
        ),
        created_at=stamp,
        updated_at=stamp,
        is_starter=True,
        rules_config=RulesConfig(
            custom_categories=("Receipts", "Travel", "LargeMedia"),
            rules=(
                RuleConfig(
                    rule_id="pers_ex_hidden",
                    name="Exclude hidden files",
                    action=RuleAction.EXCLUDE,
                    rule_type=RuleType.HIDDEN_FILE,
                    priority=10,
                    description="Leave dotfiles and hidden files untouched.",
                ),
                RuleConfig(
                    rule_id="pers_ex_tmp",
                    name="Exclude temp files",
                    action=RuleAction.EXCLUDE,
                    rule_type=RuleType.FILENAME_GLOB,
                    priority=20,
                    pattern="*.tmp",
                ),
                RuleConfig(
                    rule_id="pers_in_receipt",
                    name="Receipts by name",
                    action=RuleAction.INCLUDE,
                    rule_type=RuleType.FILENAME_CONTAINS,
                    priority=10,
                    pattern="receipt",
                    target_category="Receipts",
                ),
                RuleConfig(
                    rule_id="pers_in_travel",
                    name="Travel itineraries",
                    action=RuleAction.INCLUDE,
                    rule_type=RuleType.FILENAME_CONTAINS,
                    priority=20,
                    pattern="itinerary",
                    target_category="Travel",
                ),
                RuleConfig(
                    rule_id="pers_in_large",
                    name="Large media (>= 50 MB)",
                    action=RuleAction.INCLUDE,
                    rule_type=RuleType.SIZE_RANGE,
                    priority=30,
                    min_size_bytes=50 * 1024 * 1024,
                    target_category="LargeMedia",
                ),
            ),
        ),
    )

    return (work, study, personal)


__all__ = [
    "ActiveProfileState",
    "ActiveProfileStatus",
    "ApplyRecoveryReport",
    "DuplicateProfileIdError",
    "DuplicateProfileNameError",
    "MAX_PROFILES_COUNT",
    "MAX_PROFILE_DESCRIPTION_LENGTH",
    "MAX_PROFILE_ID_LENGTH",
    "MAX_PROFILE_NAME_LENGTH",
    "OrganizationProfile",
    "PROFILE_SCHEMA_VERSION",
    "ProfileApplyError",
    "ProfileApplyJournal",
    "ProfileError",
    "ProfileNotFoundError",
    "ProfileValidationError",
    "ProfilesStoreData",
    "build_starter_profiles",
    "compute_profile_rules_fingerprint",
    "generate_profile_id",
    "normalize_profile_description",
    "normalize_profile_name",
    "profile_name_key",
    "utc_now_iso",
    "validate_profile_id",
]
