"""Persistent custom organization rules service backed by atomic JSON storage.

This module intentionally contains no Tkinter or GUI imports.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

if __package__ and "." in __package__:
    from ..core.rules import (
        RULES_SCHEMA_VERSION,
        CompiledRuleSet,
        RuleConfig,
        RulesConfig,
        build_default_temp_exclusion_rules,
        compile_rules,
        compute_rules_fingerprint,
    )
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
    from core.rules import (
        RULES_SCHEMA_VERSION,
        CompiledRuleSet,
        RuleConfig,
        RulesConfig,
        build_default_temp_exclusion_rules,
        compile_rules,
        compute_rules_fingerprint,
    )
    from infrastructure.logging_setup import safe_log
    from infrastructure.storage import (
        AtomicJsonStore,
        CorruptDataError,
        PathLike,
        StorageError,
        UnsupportedSchemaVersionError,
        get_app_data_paths,
    )


@dataclass(frozen=True)
class RulesLoadResult:
    """Outcome details from loading persisted custom rules."""

    config: RulesConfig
    recovered_from_corruption: bool = False
    unsupported_schema: bool = False
    warning: str | None = None
    backup_path: Path | None = None


class RulesService:
    """
    Loads, validates, and atomically persists custom rules in ``rules/rules.json``.

    - Missing files yield empty default ``RulesConfig()`` (100% backward compatible).
    - Corrupt JSON, invalid encoding, or invalid rules preserve the original
      file via ``AtomicJsonStore.quarantine_corrupt()`` and return safe defaults.
    - Unsupported future schema versions raise ``UnsupportedSchemaVersionError``
      so newer rule files are never silently overwritten.
    - Write failures raise ``StorageError`` and never mutate in-memory state.

    Locking strategy:
    - A single reentrant lock (``self._lock``) guards all in-memory snapshot
      reads/publications (``current``, ``compile_rules``, ``fingerprint``,
      ``last_load_result``), every ``load()`` / corruption-recovery cycle,
      and every read-modify-write mutator (which re-enters ``self._lock``
      when calling ``save()``).
    - ``OrganizerService.execute_plan()`` reuses ``self.lock`` around
      fingerprint verification and execution; ``create_plan()`` snapshots
      ``compile_rules()`` once and releases ``self.lock`` before scanning.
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
            if paths.rules_file is None:
                raise StorageError("Rules storage path is not configured.")
            self._store = AtomicJsonStore(
                paths.rules_file,
                schema_version=RULES_SCHEMA_VERSION,
            )
        self._logger = logger
        self._lock = threading.RLock()
        self._current: RulesConfig = RulesConfig()
        self._compiled: CompiledRuleSet = compile_rules(self._current)
        self._fingerprint: str = compute_rules_fingerprint(self._current)
        self._last_load_result: RulesLoadResult = RulesLoadResult(config=self._current)
        self._change_listeners: list[Callable[[RulesConfig], None]] = []

    def register_change_listener(self, listener: Callable[[RulesConfig], None]) -> None:
        """Register a callback invoked after successful rule persistence (outside lock)."""
        with self._lock:
            if listener not in self._change_listeners:
                self._change_listeners.append(listener)

    @property
    def lock(self) -> threading.RLock:
        """Return the service lock used to coordinate fingerprint verification."""
        return self._lock

    @property
    def current(self) -> RulesConfig:
        """Return the latest immutable ``RulesConfig`` snapshot."""
        with self._lock:
            return self._current

    @property
    def last_load_result(self) -> RulesLoadResult:
        """Return the latest ``RulesLoadResult`` snapshot."""
        with self._lock:
            return self._last_load_result

    @property
    def path(self) -> Path:
        """Return the backing rules JSON file path."""
        return self._store.path

    def fingerprint(self) -> str:
        """Return the deterministic SHA-256 fingerprint of the active rules."""
        with self._lock:
            return self._fingerprint

    def compile_rules(self) -> CompiledRuleSet:
        """Return the precompiled ``CompiledRuleSet`` for the current configuration."""
        with self._lock:
            return self._compiled

    def _set_current(
        self,
        config: RulesConfig,
        *,
        load_result: RulesLoadResult | None = None,
    ) -> None:
        with self._lock:
            compiled = compile_rules(config)
            fingerprint = compute_rules_fingerprint(config)
            result = RulesLoadResult(config=config) if load_result is None else load_result
            self._current = config
            self._compiled = compiled
            self._fingerprint = fingerprint
            self._last_load_result = result

    def load(self) -> RulesConfig:
        """Load and validate custom rules from disk under ``self._lock``."""
        log_event: tuple[int, str, bool] | None = None
        with self._lock:
            try:
                raw = self._store.load()
            except UnsupportedSchemaVersionError:
                safe_log(self._logger, logging.ERROR, "rules_unsupported_schema", exc_info=True)
                raise
            except CorruptDataError as error:
                defaults = RulesConfig()
                warning = f"Recovered empty custom rules after corruption: {error}"
                self._set_current(
                    defaults,
                    load_result=RulesLoadResult(
                        config=defaults,
                        recovered_from_corruption=True,
                        warning=warning,
                        backup_path=error.backup_path,
                    ),
                )
                log_event = (
                    logging.WARNING,
                    "rules_corrupt_recovered",
                    error.backup_path is not None,
                )
                result = defaults
            except StorageError:
                safe_log(self._logger, logging.ERROR, "rules_load_failed", exc_info=True)
                raise
            else:
                if raw is None:
                    defaults = RulesConfig()
                    self._set_current(defaults)
                    result = defaults
                else:
                    try:
                        config = RulesConfig.from_dict(raw)
                    except ValueError as error:
                        backup = self._store.quarantine_corrupt()
                        defaults = RulesConfig()
                        warning = f"Invalid custom rules values; recovered defaults: {error}"
                        self._set_current(
                            defaults,
                            load_result=RulesLoadResult(
                                config=defaults,
                                recovered_from_corruption=True,
                                warning=warning,
                                backup_path=backup,
                            ),
                        )
                        log_event = (
                            logging.WARNING,
                            "rules_invalid_values_recovered",
                            backup is not None,
                        )
                        result = defaults
                    else:
                        self._set_current(config)
                        result = config

        if log_event is not None:
            level, event_name, backup_created = log_event
            safe_log(self._logger, level, event_name, backup_created=backup_created)
        return result

    def save(self, config: RulesConfig) -> RulesConfig:
        """Atomically persist validated ``config``."""
        if not isinstance(config, RulesConfig):
            raise TypeError("config must be a RulesConfig instance.")
        with self._lock:
            try:
                self._store.save(config.to_dict())
            except StorageError:
                safe_log(self._logger, logging.ERROR, "rules_save_failed", exc_info=True)
                raise
            self._set_current(config)
            listeners = tuple(self._change_listeners)
        safe_log(
            self._logger,
            logging.INFO,
            "rules_saved",
            rules_count=len(config.rules),
            custom_categories=len(config.custom_categories),
        )
        for listener in listeners:
            try:
                listener(config)
            except Exception:
                safe_log(
                    self._logger, logging.WARNING, "rules_change_listener_failed", exc_info=True
                )
        return config

    def add_rule(self, rule: RuleConfig) -> RulesConfig:
        """Validate and append a new custom rule, persisting atomically."""
        with self._lock:
            updated = RulesConfig(
                schema_version=RULES_SCHEMA_VERSION,
                custom_categories=self._current.custom_categories,
                rules=(*self._current.rules, rule),
            )
            return self.save(updated)

    def update_rule(self, rule: RuleConfig) -> RulesConfig:
        """Replace an existing rule matching ``rule.rule_id`` and persist atomically."""
        with self._lock:
            found = False
            new_rules: list[RuleConfig] = []
            for existing in self._current.rules:
                if existing.rule_id == rule.rule_id:
                    new_rules.append(rule)
                    found = True
                else:
                    new_rules.append(existing)
            if not found:
                raise KeyError(f"Rule not found: {rule.rule_id!r}")
            updated = RulesConfig(
                schema_version=RULES_SCHEMA_VERSION,
                custom_categories=self._current.custom_categories,
                rules=tuple(new_rules),
            )
            return self.save(updated)

    def delete_rule(self, rule_id: str) -> RulesConfig:
        """Remove the rule with ``rule_id`` and persist atomically."""
        with self._lock:
            new_rules = tuple(r for r in self._current.rules if r.rule_id != rule_id)
            if len(new_rules) == len(self._current.rules):
                raise KeyError(f"Rule not found: {rule_id!r}")
            updated = RulesConfig(
                schema_version=RULES_SCHEMA_VERSION,
                custom_categories=self._current.custom_categories,
                rules=new_rules,
            )
            return self.save(updated)

    def set_rule_enabled(self, rule_id: str, enabled: bool) -> RulesConfig:
        """Toggle ``enabled`` state for ``rule_id`` and persist atomically."""
        with self._lock:
            target = next((r for r in self._current.rules if r.rule_id == rule_id), None)
            if target is None:
                raise KeyError(f"Rule not found: {rule_id!r}")
            replaced = RuleConfig(
                rule_id=target.rule_id,
                name=target.name,
                action=target.action,
                rule_type=target.rule_type,
                enabled=enabled,
                priority=target.priority,
                pattern=target.pattern,
                case_sensitive=target.case_sensitive,
                target_category=target.target_category,
                min_size_bytes=target.min_size_bytes,
                max_size_bytes=target.max_size_bytes,
                description=target.description,
            )
            return self.update_rule(replaced)

    def add_custom_category(self, category_name: str) -> RulesConfig:
        """Validate and add a user-defined single-segment category directory name."""
        with self._lock:
            updated = RulesConfig(
                schema_version=RULES_SCHEMA_VERSION,
                custom_categories=(*self._current.custom_categories, category_name),
                rules=self._current.rules,
            )
            return self.save(updated)

    def remove_custom_category(self, category_name: str) -> RulesConfig:
        """Remove a custom category only if no rule currently targets it."""
        with self._lock:
            if category_name not in self._current.custom_categories:
                raise KeyError(f"Custom category not found: {category_name!r}")
            referencing = [
                r.name for r in self._current.rules if r.target_category == category_name
            ]
            if referencing:
                joined = ", ".join(referencing[:5])
                raise ValueError(
                    f"Cannot remove category {category_name!r}: referenced by rule(s): {joined}."
                )
            new_cats = tuple(c for c in self._current.custom_categories if c != category_name)
            updated = RulesConfig(
                schema_version=RULES_SCHEMA_VERSION,
                custom_categories=new_cats,
                rules=self._current.rules,
            )
            return self.save(updated)

    def add_default_temp_exclusions(self) -> tuple[RulesConfig, int]:
        """Add missing standard temporary download exclusion rules (idempotent)."""
        with self._lock:
            additions = build_default_temp_exclusion_rules(self._current.rules)
            if not additions:
                return (self._current, 0)
            updated = RulesConfig(
                schema_version=RULES_SCHEMA_VERSION,
                custom_categories=self._current.custom_categories,
                rules=(*self._current.rules, *additions),
            )
            return (self.save(updated), len(additions))

    def move_rule_order(self, rule_id: str, direction: int) -> tuple[RulesConfig, bool]:
        """
        Atomically reorder ``rule_id`` by ``direction`` (``-1`` up, ``+1`` down)
        within its own action group (Exclude or Include).

        Preserves existing backend ordering semantics (exclusions run before
        inclusions; within each group lower ``priority`` runs first, ties break
        by ``rule_id``). Returns ``(config, changed)``. If already at the group
        boundary, returns ``(current, False)`` without rewriting disk.
        """
        if direction not in (-1, 1):
            raise ValueError("direction must be -1 (up) or 1 (down).")

        with self._lock:
            target = next((r for r in self._current.rules if r.rule_id == rule_id), None)
            if target is None:
                raise KeyError(f"Rule not found: {rule_id!r}")

            group = sorted(
                (r for r in self._current.rules if r.action is target.action),
                key=lambda r: (r.priority, r.rule_id),
            )
            idx = next(i for i, r in enumerate(group) if r.rule_id == rule_id)
            swap_idx = idx + direction
            if swap_idx < 0 or swap_idx >= len(group):
                return (self._current, False)

            neighbor = group[swap_idx]
            new_priorities: dict[str, int] = {r.rule_id: r.priority for r in group}
            if target.priority != neighbor.priority:
                new_priorities[target.rule_id] = neighbor.priority
                new_priorities[neighbor.rule_id] = target.priority
            else:
                # Tied priorities break by rule_id; shift minimally so the new
                # order is strictly enforced without reordering unrelated rules.
                desired = list(group)
                desired[idx], desired[swap_idx] = desired[swap_idx], desired[idx]
                pri_list = [r.priority for r in desired]
                if direction < 0:
                    pri_list[swap_idx] = neighbor.priority - 1
                    for k in range(swap_idx - 1, -1, -1):
                        if pri_list[k] >= pri_list[k + 1]:
                            pri_list[k] = pri_list[k + 1] - 1
                else:
                    pri_list[swap_idx] = neighbor.priority + 1
                    for k in range(swap_idx + 1, len(pri_list)):
                        if pri_list[k] <= pri_list[k - 1]:
                            pri_list[k] = pri_list[k - 1] + 1
                for r, new_pri in zip(desired, pri_list, strict=True):
                    new_priorities[r.rule_id] = new_pri

            rebuilt_rules: list[RuleConfig] = []
            for existing in self._current.rules:
                if existing.rule_id in new_priorities:
                    new_pri = new_priorities[existing.rule_id]
                    if new_pri != existing.priority:
                        rebuilt_rules.append(
                            RuleConfig(
                                rule_id=existing.rule_id,
                                name=existing.name,
                                action=existing.action,
                                rule_type=existing.rule_type,
                                enabled=existing.enabled,
                                priority=new_pri,
                                pattern=existing.pattern,
                                case_sensitive=existing.case_sensitive,
                                target_category=existing.target_category,
                                min_size_bytes=existing.min_size_bytes,
                                max_size_bytes=existing.max_size_bytes,
                                description=existing.description,
                            )
                        )
                        continue
                rebuilt_rules.append(existing)

            updated = RulesConfig(
                schema_version=RULES_SCHEMA_VERSION,
                custom_categories=self._current.custom_categories,
                rules=tuple(rebuilt_rules),
            )
            return (self.save(updated), True)


__all__ = [
    "RULES_SCHEMA_VERSION",
    "RulesLoadResult",
    "RulesService",
]
