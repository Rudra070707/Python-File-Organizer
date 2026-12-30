"""File categorization, compound extension, validation, and custom rule engine."""

from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import unicodedata
import uuid
from collections.abc import Iterable
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from .constants import (
    _COMPOUND_EXTENSIONS_SORTED,
    CATEGORY_ORDER,
    EXTENSION_TO_CATEGORY,
    PathLike,
)

RULES_SCHEMA_VERSION = 1
MAX_PATTERN_LENGTH = 256
MAX_RULE_NAME_LENGTH = 80
MAX_DESCRIPTION_LENGTH = 240
MAX_CATEGORY_NAME_LENGTH = 100
_WINDOWS_INVALID_NAME_CHARS = frozenset('<>:"/\\|?*')
_WINDOWS_RESERVED_NAMES = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
        "COM\u00b9",
        "COM\u00b2",
        "COM\u00b3",
        "LPT\u00b9",
        "LPT\u00b2",
        "LPT\u00b3",
    }
)
_FILE_ATTRIBUTE_HIDDEN = 0x2

DEFAULT_TEMP_EXCLUSION_PATTERNS: tuple[str, ...] = (
    "*.tmp",
    "*.part",
    "*.crdownload",
    "*.download",
)


class RuleAction(StrEnum):
    """Whether a matching rule assigns a target category or excludes the file."""

    INCLUDE = "include"
    EXCLUDE = "exclude"


class RuleType(StrEnum):
    """Supported deterministic custom rule matching types (no arbitrary regex/code)."""

    EXTENSION = "extension"
    FILENAME_EXACT = "filename_exact"
    FILENAME_CONTAINS = "filename_contains"
    FILENAME_GLOB = "filename_glob"
    HIDDEN_FILE = "hidden_file"
    SIZE_RANGE = "size_range"


def _split_filename(filename: str) -> tuple[str, str]:
    """
    Split a filename into stem and suffix while preserving compound
    extensions.
    """
    lowered = filename.casefold()

    for extension in _COMPOUND_EXTENSIONS_SORTED:
        if lowered.endswith(extension):
            return (
                filename[: -len(extension)],
                filename[-len(extension) :],
            )

    path = Path(filename)

    return (
        path.stem,
        path.suffix,
    )


def get_extension_with_compound(filename: str, *, case_sensitive: bool = False) -> str:
    """
    Return the file extension, preserving compound suffixes (e.g. ``.tar.gz``).

    When ``case_sensitive`` is ``False`` (default), returns the casefolded
    extension. When ``True``, preserves the filename's original suffix casing.
    """
    lowered = filename.casefold()
    for extension in _COMPOUND_EXTENSIONS_SORTED:
        if lowered.endswith(extension):
            raw_ext = filename[-len(extension) :]
            return raw_ext if case_sensitive else raw_ext.casefold()
    raw_ext = Path(filename).suffix
    return raw_ext if case_sensitive else raw_ext.casefold()


def normalize_extension(raw: str, *, case_sensitive: bool = False) -> str:
    """
    Normalize a user-supplied extension string with a leading dot.

    Rejects traversal-like or malformed patterns such as ``..txt`` or trailing
    dots. Lowercases via ``casefold()`` only when ``case_sensitive`` is False.
    """
    if not isinstance(raw, str):
        raise ValueError("Extension must be a string.")
    cleaned = raw.strip()
    if not cleaned:
        raise ValueError("Extension must not be empty.")
    if "\x00" in cleaned or "/" in cleaned or "\\" in cleaned:
        raise ValueError(f"Invalid extension: {raw!r}")
    if cleaned.startswith("*."):
        cleaned = cleaned[1:]
    if not cleaned.startswith("."):
        cleaned = f".{cleaned}"
    if cleaned == "." or len(cleaned) > 32:
        raise ValueError(f"Invalid extension: {raw!r}")
    if ".." in cleaned or cleaned.endswith("."):
        raise ValueError(f"Malformed extension: {raw!r}")
    if any(ch in _WINDOWS_INVALID_NAME_CHARS or ord(ch) < 0x20 for ch in cleaned):
        raise ValueError(f"Extension contains invalid characters: {raw!r}")
    return cleaned if case_sensitive else cleaned.casefold()


def _normalize_category_nfc(name: str) -> str:
    return unicodedata.normalize("NFC", name)


def _category_identity_key(name: str) -> str:
    return _normalize_category_nfc(name).casefold()


def is_hidden_entry(name: str, file_stat: os.stat_result | None = None) -> bool:
    """Return True when a filename is a dotfile or has Windows HIDDEN attribute."""
    if name.startswith(".") and name not in (".", ".."):
        return True
    if file_stat is not None and os.name == "nt":
        attrs = getattr(file_stat, "st_file_attributes", 0)
        return bool(attrs & _FILE_ATTRIBUTE_HIDDEN)
    return False


def get_category(file_path: PathLike) -> str:
    """
    Return the built-in category for a file based on its extension.

    Matching is case-insensitive. Compound extensions are checked before
    normal extensions. Unknown extensions are classified as ``Others``.
    """
    path = file_path if isinstance(file_path, Path) else Path(file_path)
    filename = path.name.casefold()

    for extension in _COMPOUND_EXTENSIONS_SORTED:
        if filename.endswith(extension):
            return "Archives"

    extension = path.suffix.casefold()
    return EXTENSION_TO_CATEGORY.get(extension, "Others")


def is_single_name_component(name: str) -> bool:
    """Return True when ``name`` is a safe single filename or folder name."""
    if not isinstance(name, str) or not name.strip():
        return False
    if "\x00" in name or "/" in name or "\\" in name:
        return False
    if name in (".", ".."):
        return False
    path = Path(name)
    return not path.is_absolute() and path.name == name


def validate_custom_category_name(name: str) -> str | None:
    """
    Validate a user-defined category directory name as a safe single segment.

    Returns ``None`` when valid, or a descriptive error message otherwise.
    """
    if not is_single_name_component(name):
        return f"Invalid category name: {name!r}"
    if name != name.strip():
        return f"Category name must not have leading or trailing spaces: {name!r}"
    if len(name) > MAX_CATEGORY_NAME_LENGTH:
        return f"Category name exceeds {MAX_CATEGORY_NAME_LENGTH} characters."
    if name.endswith(".") or name.endswith(" "):
        return f"Category name must not end with a dot or space: {name!r}"
    if any(ch in _WINDOWS_INVALID_NAME_CHARS or ord(ch) < 0x20 for ch in name):
        return f"Category name contains invalid characters: {name!r}"
    stem = name.split(".", 1)[0].upper()
    if stem in _WINDOWS_RESERVED_NAMES:
        return f"Category name uses a reserved Windows device name: {name!r}"
    return None


def validate_category_name(
    category: str,
    *,
    allowed_categories: AbstractSet[str] | None = None,
) -> str | None:
    """
    Validate a category directory name against the flat-folder contract.

    When ``allowed_categories`` is ``None``, checks against built-in
    ``CATEGORY_ORDER`` (preserving legacy behavior). When supplied, checks
    against that explicit set with full Windows single-segment safety checks.
    """
    if not is_single_name_component(category):
        return f"Invalid category name: {category!r}"
    name_err = validate_custom_category_name(category)
    if name_err is not None:
        return name_err
    permitted = CATEGORY_ORDER if allowed_categories is None else allowed_categories
    if category not in permitted:
        return f"Unknown category name: {category!r}"
    return None


def _validate_optional_size(value: object, field_name: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{field_name} must be a non-negative integer or None.")
    return value


def _validate_size_bounds(min_bytes: int | None, max_bytes: int | None) -> None:
    if min_bytes is not None and max_bytes is not None and min_bytes > max_bytes:
        raise ValueError("min_size_bytes cannot be greater than max_size_bytes.")


def generate_rule_id() -> str:
    """Return a new stable unique rule identifier."""
    return f"rule_{uuid.uuid4().hex[:12]}"


@dataclass(frozen=True)
class RuleConfig:
    """
    Immutable, validated custom organization or exclusion rule.

    Size bounds (``min_size_bytes``, ``max_size_bytes``) are **inclusive**
    (``min_size_bytes <= file_size <= max_size_bytes``).
    """

    rule_id: str
    name: str
    action: RuleAction
    rule_type: RuleType
    enabled: bool = True
    priority: int = 100
    pattern: str | None = None
    case_sensitive: bool = False
    target_category: str | None = None
    min_size_bytes: int | None = None
    max_size_bytes: int | None = None
    description: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.rule_id, str) or not self.rule_id.strip() or "\x00" in self.rule_id:
            raise ValueError("rule_id must be a non-empty string without NUL bytes.")
        if not isinstance(self.name, str) or not self.name.strip() or "\x00" in self.name:
            raise ValueError("Rule name must be a non-empty string without NUL bytes.")
        if len(self.name.strip()) > MAX_RULE_NAME_LENGTH:
            raise ValueError(f"Rule name must be at most {MAX_RULE_NAME_LENGTH} characters.")
        if not isinstance(self.action, RuleAction):
            raise ValueError("action must be a RuleAction value.")
        if not isinstance(self.rule_type, RuleType):
            raise ValueError("rule_type must be a RuleType value.")
        if not isinstance(self.enabled, bool):
            raise ValueError("enabled must be a boolean.")
        if isinstance(self.priority, bool) or not isinstance(self.priority, int):
            raise ValueError("priority must be an integer.")
        if not isinstance(self.case_sensitive, bool):
            raise ValueError("case_sensitive must be a boolean.")
        if not isinstance(self.description, str) or "\x00" in self.description:
            raise ValueError("description must be a string without NUL bytes.")
        if len(self.description) > MAX_DESCRIPTION_LENGTH:
            raise ValueError(f"description must be at most {MAX_DESCRIPTION_LENGTH} characters.")

        min_b = _validate_optional_size(self.min_size_bytes, "min_size_bytes")
        max_b = _validate_optional_size(self.max_size_bytes, "max_size_bytes")
        _validate_size_bounds(min_b, max_b)

        # Normalize pattern per rule type.
        if self.rule_type in (RuleType.HIDDEN_FILE, RuleType.SIZE_RANGE):
            if self.pattern is not None and self.pattern.strip():
                raise ValueError(f"{self.rule_type.value} rules must not specify a text pattern.")
            object.__setattr__(self, "pattern", None)
        else:
            if not isinstance(self.pattern, str) or not self.pattern.strip():
                raise ValueError(f"{self.rule_type.value} rules require a non-empty pattern.")
            if "\x00" in self.pattern:
                raise ValueError("Pattern must not contain NUL bytes.")
            if len(self.pattern) > MAX_PATTERN_LENGTH:
                raise ValueError(f"Pattern must be at most {MAX_PATTERN_LENGTH} characters.")
            if self.rule_type is RuleType.EXTENSION:
                normalized_ext = normalize_extension(
                    self.pattern, case_sensitive=self.case_sensitive
                )
                object.__setattr__(self, "pattern", normalized_ext)
            elif self.rule_type in (RuleType.FILENAME_EXACT, RuleType.FILENAME_GLOB):
                if "/" in self.pattern or "\\" in self.pattern:
                    raise ValueError("Filename patterns must not contain path separators.")
                object.__setattr__(self, "pattern", self.pattern.strip())
            else:
                object.__setattr__(self, "pattern", self.pattern)

        if self.rule_type is RuleType.SIZE_RANGE and min_b is None and max_b is None:
            raise ValueError("size_range rules require at least one of min or max size.")

        if self.action is RuleAction.INCLUDE:
            if not isinstance(self.target_category, str) or not self.target_category:
                raise ValueError("Include rules require a target category.")
            cat_err = validate_custom_category_name(self.target_category)
            if cat_err is not None:
                raise ValueError(cat_err)
            object.__setattr__(
                self, "target_category", _normalize_category_nfc(self.target_category)
            )
        else:
            object.__setattr__(self, "target_category", None)

        object.__setattr__(self, "name", self.name.strip())
        object.__setattr__(self, "rule_id", self.rule_id.strip())
        object.__setattr__(self, "description", self.description.strip())

    def condition_summary(self) -> str:
        """Return a short human-readable summary of this rule's condition."""
        parts: list[str] = []
        if self.rule_type is RuleType.EXTENSION:
            parts.append(f"ext == {self.pattern}")
        elif self.rule_type is RuleType.FILENAME_EXACT:
            parts.append(f'name == "{self.pattern}"')
        elif self.rule_type is RuleType.FILENAME_CONTAINS:
            parts.append(f'name contains "{self.pattern}"')
        elif self.rule_type is RuleType.FILENAME_GLOB:
            parts.append(f'glob "{self.pattern}"')
        elif self.rule_type is RuleType.HIDDEN_FILE:
            parts.append("hidden file (dotfile / hidden attr)")
        elif self.rule_type is RuleType.SIZE_RANGE:
            pass

        if self.min_size_bytes is not None and self.max_size_bytes is not None:
            parts.append(f"{self.min_size_bytes}..{self.max_size_bytes} B")
        elif self.min_size_bytes is not None:
            parts.append(f">= {self.min_size_bytes} B")
        elif self.max_size_bytes is not None:
            parts.append(f"<= {self.max_size_bytes} B")

        if self.case_sensitive and self.pattern is not None:
            parts.append("(case-sensitive)")
        return " ".join(parts)

    def to_dict(self) -> dict[str, object]:
        return {
            "rule_id": self.rule_id,
            "name": self.name,
            "action": self.action.value,
            "rule_type": self.rule_type.value,
            "enabled": self.enabled,
            "priority": self.priority,
            "pattern": self.pattern,
            "case_sensitive": self.case_sensitive,
            "target_category": self.target_category,
            "min_size_bytes": self.min_size_bytes,
            "max_size_bytes": self.max_size_bytes,
            "description": self.description,
        }

    @classmethod
    def from_dict(cls, raw: object) -> RuleConfig:
        if not isinstance(raw, dict):
            raise ValueError("Rule entry must be a JSON object.")
        try:
            action = RuleAction(raw.get("action"))
        except ValueError as error:
            raise ValueError(f"Invalid rule action: {raw.get('action')!r}") from error
        try:
            rule_type = RuleType(raw.get("rule_type"))
        except ValueError as error:
            raise ValueError(f"Invalid rule_type: {raw.get('rule_type')!r}") from error
        return cls(
            rule_id=raw.get("rule_id"),  # type: ignore[arg-type]
            name=raw.get("name"),  # type: ignore[arg-type]
            action=action,
            rule_type=rule_type,
            enabled=raw.get("enabled", True),
            priority=raw.get("priority", 100),
            pattern=raw.get("pattern"),
            case_sensitive=raw.get("case_sensitive", False),
            target_category=raw.get("target_category"),
            min_size_bytes=raw.get("min_size_bytes"),
            max_size_bytes=raw.get("max_size_bytes"),
            description=raw.get("description", ""),
        )


@dataclass(frozen=True)
class RulesConfig:
    """Immutable persisted rules configuration (separate from ``settings.json``)."""

    schema_version: int = RULES_SCHEMA_VERSION
    rules: tuple[RuleConfig, ...] = ()
    custom_categories: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if (
            isinstance(self.schema_version, bool)
            or not isinstance(self.schema_version, int)
            or self.schema_version != RULES_SCHEMA_VERSION
        ):
            raise ValueError(f"schema_version must be {RULES_SCHEMA_VERSION}.")

        cats_raw = tuple(self.custom_categories)
        seen_cats_fold: set[str] = {_category_identity_key(c) for c in CATEGORY_ORDER}
        cleaned_cats: list[str] = []
        for cat in cats_raw:
            if not isinstance(cat, str):
                raise ValueError("Custom category name must be a string.")
            err = validate_custom_category_name(cat)
            if err is not None:
                raise ValueError(err)
            cat_nfc = _normalize_category_nfc(cat)
            key = cat_nfc.casefold()
            if key in seen_cats_fold:
                raise ValueError(f"Category already exists (case-insensitive): {cat!r}")
            seen_cats_fold.add(key)
            cleaned_cats.append(cat_nfc)
        object.__setattr__(self, "custom_categories", tuple(cleaned_cats))

        allowed = frozenset(CATEGORY_ORDER) | frozenset(cleaned_cats)
        rules_tuple = tuple(self.rules)
        seen_ids: set[str] = set()
        seen_ext_targets: dict[tuple[str, bool], str] = {}
        for rule in rules_tuple:
            if not isinstance(rule, RuleConfig):
                raise ValueError("Every rule must be a RuleConfig instance.")
            if rule.rule_id in seen_ids:
                raise ValueError(f"Duplicate rule_id: {rule.rule_id!r}")
            seen_ids.add(rule.rule_id)

            if rule.action is RuleAction.INCLUDE:
                if rule.target_category is None:
                    raise ValueError(f"Include rule {rule.name!r} requires target_category.")
                if rule.target_category not in allowed:
                    raise ValueError(
                        f"Rule {rule.name!r} references unknown category {rule.target_category!r}."
                    )
                # Prevent conflicting duplicate extension include mappings.
                if (
                    rule.enabled
                    and rule.rule_type is RuleType.EXTENSION
                    and rule.min_size_bytes is None
                    and rule.max_size_bytes is None
                ):
                    if rule.pattern is None:
                        raise ValueError(f"Extension rule {rule.name!r} requires a pattern.")
                    ext_key = (
                        rule.pattern if rule.case_sensitive else rule.pattern.casefold(),
                        rule.case_sensitive,
                    )
                    prev = seen_ext_targets.get(ext_key)
                    if prev is not None and prev != rule.target_category:
                        raise ValueError(
                            f"Conflicting extension mapping for {rule.pattern}: "
                            f"{prev!r} vs {rule.target_category!r}."
                        )
                    seen_ext_targets[ext_key] = rule.target_category

        object.__setattr__(self, "rules", rules_tuple)

    @property
    def allowed_categories(self) -> frozenset[str]:
        return frozenset(CATEGORY_ORDER) | frozenset(self.custom_categories)

    def to_dict(self) -> dict[str, object]:
        return {
            "custom_categories": list(self.custom_categories),
            "rules": [rule.to_dict() for rule in self.rules],
        }

    @classmethod
    def from_dict(cls, raw: dict[str, object]) -> RulesConfig:
        if not isinstance(raw, dict):
            raise ValueError("Rules data must be a JSON object.")
        raw_cats = raw.get("custom_categories", [])
        if not isinstance(raw_cats, list):
            raise ValueError("custom_categories must be a JSON array.")
        raw_rules = raw.get("rules", [])
        if not isinstance(raw_rules, list):
            raise ValueError("rules must be a JSON array.")
        return cls(
            schema_version=RULES_SCHEMA_VERSION,
            custom_categories=tuple(raw_cats),
            rules=tuple(RuleConfig.from_dict(item) for item in raw_rules),
        )


@dataclass(frozen=True)
class RuleMatchResult:
    """Explainable outcome of evaluating one file against a ``CompiledRuleSet``."""

    outcome: str  # "custom_include" | "excluded" | "default_category" | "conflict"
    category: str
    matched_rule_id: str | None = None
    matched_rule_name: str | None = None
    reason: str = ""
    is_excluded: bool = False
    is_conflict: bool = False
    matched_rule_type: str | None = None
    matched_rule_priority: int | None = None


@dataclass(frozen=True)
class RuleEvaluationDetail:
    """Detailed evaluation trace for one rule against a sample file."""

    rule_id: str
    rule_name: str
    action: RuleAction
    rule_type: RuleType
    enabled: bool
    priority: int
    target_category: str | None
    condition_summary: str
    size_matched: bool
    pattern_matched: bool
    matched: bool
    explanation: str
    affects_final_result: bool = False
    shadowed_by: str | None = None


@dataclass(frozen=True)
class RuleEvaluationTrace:
    """Complete read-only diagnostic trace for a sample file across all rules."""

    filename: str
    size_bytes: int | None
    is_hidden: bool
    final_result: RuleMatchResult
    selected_rule_detail: RuleEvaluationDetail | None
    evaluated_rules: tuple[RuleEvaluationDetail, ...]


def _matches_size_bounds(rule: RuleConfig, size_bytes: int | None) -> bool:
    if rule.min_size_bytes is None and rule.max_size_bytes is None:
        return True
    if size_bytes is None:
        return False
    if rule.min_size_bytes is not None and size_bytes < rule.min_size_bytes:
        return False
    return not (rule.max_size_bytes is not None and size_bytes > rule.max_size_bytes)


def _match_compiled_rule(
    rule: RuleConfig,
    folded_pattern: str | None,
    filename: str,
    folded_name: str,
    file_ext_folded: str,
    file_ext_raw: str,
    size_bytes: int | None,
    is_hidden: bool,
) -> bool:
    if not _matches_size_bounds(rule, size_bytes):
        return False

    rtype = rule.rule_type
    if rtype is RuleType.SIZE_RANGE:
        return True
    if rtype is RuleType.HIDDEN_FILE:
        return is_hidden
    if rtype is RuleType.EXTENSION:
        return (
            file_ext_raw == rule.pattern
            if rule.case_sensitive
            else file_ext_folded == folded_pattern
        )

    if rule.pattern is None or folded_pattern is None:
        raise ValueError(f"Rule {rule.name!r} ({rtype.value}) requires a non-empty pattern.")
    if rtype is RuleType.FILENAME_EXACT:
        return filename == rule.pattern if rule.case_sensitive else folded_name == folded_pattern
    if rtype is RuleType.FILENAME_CONTAINS:
        return rule.pattern in filename if rule.case_sensitive else folded_pattern in folded_name
    if rtype is RuleType.FILENAME_GLOB:
        if rule.case_sensitive:
            return fnmatch.fnmatchcase(filename, rule.pattern)
        return fnmatch.fnmatchcase(folded_name, folded_pattern)
    return False


def _explain_size_bounds(rule: RuleConfig, size_bytes: int | None) -> tuple[bool, str]:
    if rule.min_size_bytes is None and rule.max_size_bytes is None:
        return (True, "no size filter")
    if size_bytes is None:
        return (False, "size not provided (required by rule size bounds)")
    if rule.min_size_bytes is not None and size_bytes < rule.min_size_bytes:
        return (False, f"file size {size_bytes} B is below minimum {rule.min_size_bytes} B")
    if rule.max_size_bytes is not None and size_bytes > rule.max_size_bytes:
        return (False, f"file size {size_bytes} B exceeds maximum {rule.max_size_bytes} B")
    return (True, f"file size {size_bytes} B satisfies size bounds")


def _explain_single_rule(
    rule: RuleConfig,
    folded_pattern: str | None,
    filename: str,
    folded_name: str,
    file_ext_folded: str,
    file_ext_raw: str,
    size_bytes: int | None,
    is_hidden: bool,
) -> tuple[bool, bool, bool, str]:
    """Evaluate and explain one rule using the exact same matching helpers."""
    size_ok, size_reason = _explain_size_bounds(rule, size_bytes)
    rtype = rule.rule_type
    case_note = " (case-sensitive)" if rule.case_sensitive and rule.pattern is not None else ""

    if rtype is RuleType.SIZE_RANGE:
        pattern_ok = True
        cond_reason = size_reason
    elif rtype is RuleType.HIDDEN_FILE:
        pattern_ok = is_hidden
        cond_reason = "hidden-file flag is set" if is_hidden else "hidden-file flag is not set"
    elif rtype is RuleType.EXTENSION:
        actual = file_ext_raw if rule.case_sensitive else file_ext_folded
        expected = rule.pattern if rule.case_sensitive else folded_pattern
        pattern_ok = actual == expected
        display_actual = actual or "(no extension)"
        cond_reason = (
            f"extension {display_actual!r} matches {rule.pattern!r}{case_note}"
            if pattern_ok
            else f"extension {display_actual!r} does not match {rule.pattern!r}{case_note}"
        )
    elif rtype is RuleType.FILENAME_EXACT:
        pattern_ok = (
            filename == rule.pattern if rule.case_sensitive else folded_name == folded_pattern
        )
        cond_reason = (
            f"filename {filename!r} equals {rule.pattern!r}{case_note}"
            if pattern_ok
            else f"filename {filename!r} does not equal {rule.pattern!r}{case_note}"
        )
    elif rtype is RuleType.FILENAME_CONTAINS:
        pattern_ok = (
            rule.pattern in filename  # type: ignore[operator]
            if rule.case_sensitive
            else folded_pattern in folded_name  # type: ignore[operator]
        )
        cond_reason = (
            f"filename {filename!r} contains {rule.pattern!r}{case_note}"
            if pattern_ok
            else f"filename {filename!r} does not contain {rule.pattern!r}{case_note}"
        )
    elif rtype is RuleType.FILENAME_GLOB:
        pattern_ok = _match_compiled_rule(
            rule,
            folded_pattern,
            filename,
            folded_name,
            file_ext_folded,
            file_ext_raw,
            size_bytes if size_ok else None,
            is_hidden,
        )
        # Re-check pattern alone when size failed so the user sees both signals.
        if not size_ok:
            pattern_ok = (
                fnmatch.fnmatchcase(filename, rule.pattern)  # type: ignore[arg-type]
                if rule.case_sensitive
                else fnmatch.fnmatchcase(folded_name, folded_pattern)  # type: ignore[arg-type]
            )
        cond_reason = (
            f"filename {filename!r} matches glob {rule.pattern!r}{case_note}"
            if pattern_ok
            else f"filename {filename!r} does not match glob {rule.pattern!r}{case_note}"
        )
    else:  # pragma: no cover - defensive for future enum additions
        pattern_ok = False
        cond_reason = f"unsupported rule type {rtype.value!r}"

    matched = _match_compiled_rule(
        rule,
        folded_pattern,
        filename,
        folded_name,
        file_ext_folded,
        file_ext_raw,
        size_bytes,
        is_hidden,
    )
    if rtype is RuleType.SIZE_RANGE:
        explanation = size_reason
    elif rule.min_size_bytes is not None or rule.max_size_bytes is not None:
        explanation = f"{cond_reason}; {size_reason}"
    else:
        explanation = cond_reason
    return (size_ok, pattern_ok, matched, explanation)


class CompiledRuleSet:
    """
    Precompiled deterministic rule evaluator (no per-file regex or allocations).

    Precedence (documented & deterministic):
        1. Disabled rules are ignored.
        2. Enabled EXCLUDE rules are checked first, sorted by ``(priority, rule_id)``.
           First match excludes the file immediately.
        3. Enabled INCLUDE rules are checked in ``(priority, rule_id)`` order.
           If multiple matching INCLUDE rules share the winning priority with
           conflicting target categories, returns ``outcome="conflict"``.
        4. Files unmatched by custom rules fall back to built-in extension
           categorization (``get_category()``), or ``Others``.
    """

    def __init__(self, config: RulesConfig | None = None) -> None:
        cfg = RulesConfig() if config is None else config
        self._config = cfg
        self.allowed_categories: frozenset[str] = cfg.allowed_categories

        enabled = sorted(
            (r for r in cfg.rules if r.enabled),
            key=lambda r: (r.priority, r.rule_id),
        )
        self._exclude_rules: tuple[tuple[RuleConfig, str | None], ...] = tuple(
            (r, _fold_pattern(r)) for r in enabled if r.action is RuleAction.EXCLUDE
        )
        self._include_rules: tuple[tuple[RuleConfig, str | None], ...] = tuple(
            (r, _fold_pattern(r)) for r in enabled if r.action is RuleAction.INCLUDE
        )

    @property
    def config(self) -> RulesConfig:
        return self._config

    @property
    def has_custom_rules(self) -> bool:
        return bool(self._exclude_rules or self._include_rules)

    def evaluate(
        self,
        filename: str,
        *,
        size_bytes: int | None = None,
        is_hidden: bool = False,
    ) -> RuleMatchResult:
        """Evaluate ``filename`` deterministically and return an explainable result."""
        folded_name = filename.casefold()
        file_ext_raw = get_extension_with_compound(filename, case_sensitive=True)
        file_ext_folded = file_ext_raw.casefold()

        # 1. Exclusion rules always take precedence.
        for rule, folded_pat in self._exclude_rules:
            if _match_compiled_rule(
                rule,
                folded_pat,
                filename,
                folded_name,
                file_ext_folded,
                file_ext_raw,
                size_bytes,
                is_hidden,
            ):
                return RuleMatchResult(
                    outcome="excluded",
                    category="Others",
                    matched_rule_id=rule.rule_id,
                    matched_rule_name=rule.name,
                    reason=f"Excluded by rule '{rule.name}' ({rule.condition_summary()}).",
                    is_excluded=True,
                    matched_rule_type=rule.rule_type.value,
                    matched_rule_priority=rule.priority,
                )

        # 2. Custom include rules in priority order, checking ties for conflicts.
        winning_priority: int | None = None
        winning_matches: list[RuleConfig] = []
        for rule, folded_pat in self._include_rules:
            if winning_priority is not None and rule.priority > winning_priority:
                break
            if _match_compiled_rule(
                rule,
                folded_pat,
                filename,
                folded_name,
                file_ext_folded,
                file_ext_raw,
                size_bytes,
                is_hidden,
            ):
                winning_priority = rule.priority
                winning_matches.append(rule)

        if winning_matches:
            targets = {r.target_category for r in winning_matches}
            if len(targets) > 1:
                names = ", ".join(f"'{r.name}' -> {r.target_category}" for r in winning_matches)
                return RuleMatchResult(
                    outcome="conflict",
                    category="Others",
                    matched_rule_id=winning_matches[0].rule_id,
                    matched_rule_name=winning_matches[0].name,
                    reason=(f"Conflicting custom rules at priority {winning_priority}: {names}."),
                    is_conflict=True,
                    matched_rule_type=winning_matches[0].rule_type.value,
                    matched_rule_priority=winning_priority,
                )
            winner = winning_matches[0]
            if winner.target_category is None:
                raise ValueError(f"Winning include rule {winner.name!r} has no target_category.")
            return RuleMatchResult(
                outcome="custom_include",
                category=winner.target_category,
                matched_rule_id=winner.rule_id,
                matched_rule_name=winner.name,
                reason=f"Matched custom rule '{winner.name}' ({winner.condition_summary()}).",
                matched_rule_type=winner.rule_type.value,
                matched_rule_priority=winner.priority,
            )

        # 3. Built-in default category fallback.
        default_cat = get_category(filename)
        if default_cat == "Others":
            reason = (
                f"Default fallback (unrecognized extension {file_ext_folded})."
                if file_ext_folded
                else "Default fallback (no extension)."
            )
        else:
            reason = f"Default extension rule ({file_ext_folded})."
        return RuleMatchResult(
            outcome="default_category",
            category=default_cat,
            reason=reason,
        )

    def explain(
        self,
        filename: str,
        *,
        size_bytes: int | None = None,
        is_hidden: bool = False,
        selected_rule_id: str | None = None,
    ) -> RuleEvaluationTrace:
        """
        Return a complete read-only evaluation trace for ``filename``.

        Reuses the exact same matching helpers as ``evaluate()`` and clearly
        distinguishes an individual rule's match from the final outcome across
        all active rules.
        """
        folded_name = filename.casefold()
        file_ext_raw = get_extension_with_compound(filename, case_sensitive=True)
        file_ext_folded = file_ext_raw.casefold()
        final_result = self.evaluate(
            filename,
            size_bytes=size_bytes,
            is_hidden=is_hidden,
        )

        ordered_rules = sorted(
            self._config.rules,
            key=lambda r: (0 if r.action is RuleAction.EXCLUDE else 1, r.priority, r.rule_id),
        )
        details: list[RuleEvaluationDetail] = []
        selected_detail: RuleEvaluationDetail | None = None
        winning_rule_id = final_result.matched_rule_id

        for rule in ordered_rules:
            folded_pat = _fold_pattern(rule)
            size_ok, pattern_ok, matched, base_explanation = _explain_single_rule(
                rule,
                folded_pat,
                filename,
                folded_name,
                file_ext_folded,
                file_ext_raw,
                size_bytes,
                is_hidden,
            )
            affects = False
            shadowed_by: str | None = None
            explanation = base_explanation

            if not rule.enabled:
                explanation = (
                    f"Rule is disabled (ignored during organization). "
                    f"If enabled, condition check: {base_explanation}."
                )
            elif matched:
                if final_result.outcome == "excluded":
                    if rule.rule_id == winning_rule_id:
                        affects = True
                    else:
                        shadowed_by = (
                            f"exclusion rule '{final_result.matched_rule_name}' "
                            f"(priority {final_result.matched_rule_priority})"
                        )
                elif final_result.outcome == "conflict":
                    if (
                        rule.action is RuleAction.INCLUDE
                        and rule.priority == final_result.matched_rule_priority
                    ):
                        affects = True
                        shadowed_by = "priority tie conflict (multiple target categories)"
                    else:
                        shadowed_by = (
                            f"higher-priority include conflict at priority "
                            f"{final_result.matched_rule_priority}"
                        )
                elif final_result.outcome == "custom_include":
                    if rule.rule_id == winning_rule_id:
                        affects = True
                    elif (
                        rule.action is RuleAction.INCLUDE
                        and rule.priority == final_result.matched_rule_priority
                    ):
                        shadowed_by = (
                            f"earlier same-priority include rule '{final_result.matched_rule_name}' "
                            f"(same category '{final_result.category}')"
                        )
                    else:
                        shadowed_by = (
                            f"higher-priority include rule '{final_result.matched_rule_name}' "
                            f"(priority {final_result.matched_rule_priority})"
                        )

            detail = RuleEvaluationDetail(
                rule_id=rule.rule_id,
                rule_name=rule.name,
                action=rule.action,
                rule_type=rule.rule_type,
                enabled=rule.enabled,
                priority=rule.priority,
                target_category=rule.target_category,
                condition_summary=rule.condition_summary(),
                size_matched=size_ok,
                pattern_matched=pattern_ok,
                matched=matched,
                explanation=explanation,
                affects_final_result=affects,
                shadowed_by=shadowed_by,
            )
            details.append(detail)
            if selected_rule_id is not None and rule.rule_id == selected_rule_id:
                selected_detail = detail

        return RuleEvaluationTrace(
            filename=filename,
            size_bytes=size_bytes,
            is_hidden=is_hidden,
            final_result=final_result,
            selected_rule_detail=selected_detail,
            evaluated_rules=tuple(details),
        )


def _fold_pattern(rule: RuleConfig) -> str | None:
    if rule.pattern is None:
        return None
    return rule.pattern if rule.case_sensitive else rule.pattern.casefold()


def compute_rules_fingerprint(config: RulesConfig) -> str:
    """
    Return a deterministic SHA-256 fingerprint for a complete ``RulesConfig``.

    Canonicalizes JSON key ordering, custom-category ordering, and rule
    ordering (by ``rule_id``) so equivalent configurations produce identical
    digests.
    """
    canonical = {
        "schema_version": config.schema_version,
        "custom_categories": sorted(config.custom_categories),
        "rules": [r.to_dict() for r in sorted(config.rules, key=lambda r: r.rule_id)],
    }
    encoded = json.dumps(
        canonical,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def compile_rules(config: RulesConfig | None = None) -> CompiledRuleSet:
    """Compile a ``RulesConfig`` into a fast deterministic ``CompiledRuleSet``."""
    return CompiledRuleSet(config)


def build_default_temp_exclusion_rules(
    existing_rules: Iterable[RuleConfig] = (),
) -> list[RuleConfig]:
    """Build non-duplicate exclusion rules for common temporary download files."""
    existing_globs = {
        r.pattern.casefold()
        for r in existing_rules
        if r.action is RuleAction.EXCLUDE
        and r.rule_type is RuleType.FILENAME_GLOB
        and r.pattern is not None
    }
    created: list[RuleConfig] = []
    for pat in DEFAULT_TEMP_EXCLUSION_PATTERNS:
        if pat.casefold() in existing_globs:
            continue
        created.append(
            RuleConfig(
                rule_id=generate_rule_id(),
                name=f"Exclude {pat}",
                action=RuleAction.EXCLUDE,
                rule_type=RuleType.FILENAME_GLOB,
                enabled=True,
                priority=10,
                pattern=pat,
                case_sensitive=False,
                description=f"Skip temporary or incomplete download files matching {pat}.",
            )
        )
    return created


__all__ = [
    "CompiledRuleSet",
    "DEFAULT_TEMP_EXCLUSION_PATTERNS",
    "MAX_CATEGORY_NAME_LENGTH",
    "MAX_DESCRIPTION_LENGTH",
    "MAX_PATTERN_LENGTH",
    "MAX_RULE_NAME_LENGTH",
    "RULES_SCHEMA_VERSION",
    "RuleAction",
    "RuleConfig",
    "RuleEvaluationDetail",
    "RuleEvaluationTrace",
    "RuleMatchResult",
    "RuleType",
    "RulesConfig",
    "build_default_temp_exclusion_rules",
    "compile_rules",
    "compute_rules_fingerprint",
    "generate_rule_id",
    "get_category",
    "get_extension_with_compound",
    "is_hidden_entry",
    "is_single_name_component",
    "normalize_extension",
    "validate_category_name",
    "validate_custom_category_name",
]
