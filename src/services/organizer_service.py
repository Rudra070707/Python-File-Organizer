"""Service layer coordinating scanning, planning, dry-run, execution, and undo."""

from __future__ import annotations

import logging
import threading
from collections.abc import Iterable, Mapping

if __package__ and "." in __package__:
    from ..core import executor as _executor
    from ..core import planner as _planner
    from ..core import safe_fs as _safe_fs
    from ..core.constants import MoveRecord, PathLike
    from ..core.executor import PlanExecutionError
    from ..core.models import (
        DryRunResult,
        DuplicateStrategy,
        FileItem,
        FolderIdentity,
        OperationCancelledError,
        OperationPhase,
        OrganizationPlan,
        PlanStatus,
        ProgressCallback,
        ProgressEvent,
    )
    from ..infrastructure.logging_setup import redact_path, safe_log
    from .history_service import HistoryOperationStatus, HistoryService, UndoResult
    from .rules_service import RulesService
    from .settings_service import SettingsService
else:
    from core import executor as _executor
    from core import planner as _planner
    from core import safe_fs as _safe_fs
    from core.constants import MoveRecord, PathLike
    from core.executor import PlanExecutionError
    from core.models import (
        DryRunResult,
        DuplicateStrategy,
        FileItem,
        FolderIdentity,
        OperationCancelledError,
        OperationPhase,
        OrganizationPlan,
        PlanStatus,
        ProgressCallback,
        ProgressEvent,
    )
    from infrastructure.logging_setup import redact_path, safe_log
    from services.history_service import HistoryOperationStatus, HistoryService, UndoResult
    from services.rules_service import RulesService
    from services.settings_service import SettingsService


class StalePlanError(RuntimeError):
    """Raised when a plan's rules fingerprint no longer matches active rules."""

    def __init__(
        self,
        message: str,
        *,
        expected_fingerprint: str,
        current_fingerprint: str,
    ) -> None:
        super().__init__(message)
        self.expected_fingerprint = expected_fingerprint
        self.current_fingerprint = current_fingerprint


class OrganizerService:
    """
    Coordinates read-only planning, dry runs, and safely revalidated execution.

    Optional ``settings_service``, ``history_service``, and ``logger`` may be
    injected without altering legacy default ``OrganizerService()`` behavior.
    Execution consumes an ``OrganizationPlan`` without re-scanning the root
    directory, while delegating strict revalidation, no-clobber moves,
    cooperative cancellation, progress reporting, rollback tracking, and undo
    to ``core.executor``.
    """

    def __init__(
        self,
        *,
        settings_service: SettingsService | None = None,
        history_service: HistoryService | None = None,
        rules_service: RulesService | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        self._settings_service = settings_service
        self._history_service = history_service
        self._rules_service = rules_service
        self._logger = logger
        self.last_operation_id: str | None = None
        safe_log(
            self._logger,
            logging.DEBUG,
            "organizer_service_initialized",
            has_settings=settings_service is not None,
            has_history=history_service is not None,
            has_rules=rules_service is not None,
        )

    @property
    def rules_service(self) -> RulesService | None:
        return self._rules_service

    @property
    def settings_service(self) -> SettingsService | None:
        return self._settings_service

    @property
    def history_service(self) -> HistoryService | None:
        return self._history_service

    def scan(
        self,
        folder: PathLike,
        *,
        cancel_event: threading.Event | None = None,
        progress_callback: ProgressCallback | None = None,
    ) -> tuple[FileItem, ...]:
        """Scan ``folder`` once and return sorted FileItem metadata."""
        return _planner.scan_folder_items(
            folder,
            cancel_event=cancel_event,
            progress_callback=progress_callback,
        )

    def create_plan(
        self,
        folder: PathLike,
        *,
        scanned_files: Iterable[FileItem] | None = None,
        duplicate_strategy: DuplicateStrategy = DuplicateStrategy.RENAME,
        cancel_event: threading.Event | None = None,
        progress_callback: ProgressCallback | None = None,
    ) -> OrganizationPlan:
        """Build a deterministic OrganizationPlan without modifying disk."""
        rule_set = self._rules_service.compile_rules() if self._rules_service is not None else None
        return _planner.create_organization_plan(
            folder,
            scanned_files=scanned_files,
            duplicate_strategy=duplicate_strategy,
            rule_set=rule_set,
            cancel_event=cancel_event,
            progress_callback=progress_callback,
        )

    def dry_run(
        self,
        folder: PathLike,
        *,
        scanned_files: Iterable[FileItem] | None = None,
        duplicate_strategy: DuplicateStrategy = DuplicateStrategy.RENAME,
        cancel_event: threading.Event | None = None,
        progress_callback: ProgressCallback | None = None,
    ) -> DryRunResult:
        """Plan ``folder`` and return a simulated ``DryRunResult`` without disk mutation."""
        plan = self.create_plan(
            folder,
            scanned_files=scanned_files,
            duplicate_strategy=duplicate_strategy,
            cancel_event=cancel_event,
            progress_callback=progress_callback,
        )
        result = _executor.dry_run(plan, progress_callback=progress_callback)
        safe_log(
            self._logger,
            logging.INFO,
            "dry_run_completed",
            root=redact_path(plan.root),
            would_move=result.would_move_count,
            skipped=result.skipped_count,
        )
        return result

    def execute_plan(
        self,
        plan: OrganizationPlan,
        *,
        dry_run: bool = False,
        cancel_event: threading.Event | None = None,
        progress_callback: ProgressCallback | None = None,
        record_history: bool = True,
    ) -> list[MoveRecord] | DryRunResult:
        """
        Execute actionable entries from ``plan`` using safe no-clobber moves.

        When ``dry_run=True``, simulates the plan without modifying the
        filesystem or recording operation history, and returns a
        ``DryRunResult`` (``executed=False``).
        """
        if dry_run:
            result = _executor.dry_run(plan, progress_callback=progress_callback)
            safe_log(
                self._logger,
                logging.INFO,
                "dry_run_completed",
                root=redact_path(plan.root),
                would_move=result.would_move_count,
                skipped=result.skipped_count,
            )
            return result

        skipped = tuple(
            str(entry.source) for entry in plan.entries if entry.status is PlanStatus.SKIPPED
        )
        safe_log(
            self._logger,
            logging.INFO,
            "operation_started",
            root=redact_path(plan.root),
            planned=len(plan.actionable_entries),
            skipped=len(skipped),
            strategy=plan.duplicate_strategy.value,
        )
        self.last_operation_id = None
        # Capture root identity BEFORE execution begins (never after moves complete).
        if plan.root_identity is not None:
            execution_root_identity: FolderIdentity | None = plan.root_identity
        else:
            raw_root_id = _safe_fs._capture_directory_identity(plan.root)
            execution_root_identity = (
                FolderIdentity(dev=raw_root_id[0], ino=raw_root_id[1])
                if raw_root_id is not None
                else None
            )

        # Guard against stale plans and concurrent rule mutations during execution.
        rules_lock = (
            self._rules_service.lock
            if (self._rules_service is not None and plan.rules_fingerprint is not None)
            else None
        )
        if rules_lock is not None:
            rules_lock.acquire()

        try:
            if (
                rules_lock is not None
                and self._rules_service is not None
                and plan.rules_fingerprint is not None
            ):
                current_fp = self._rules_service.fingerprint()
                if current_fp != plan.rules_fingerprint:
                    safe_log(
                        self._logger,
                        logging.WARNING,
                        "operation_rejected_stale_plan",
                        root=redact_path(plan.root),
                    )
                    raise StalePlanError(
                        "Custom organization rules changed after this plan was created. "
                        "Refresh the preview before organizing.",
                        expected_fingerprint=plan.rules_fingerprint,
                        current_fingerprint=current_fp,
                    )

            moved_files = _executor.execute_plan(
                plan,
                cancel_event=cancel_event,
                progress_callback=progress_callback,
            )
        except StalePlanError:
            raise
        except OperationCancelledError as error:
            safe_log(
                self._logger,
                logging.INFO,
                "operation_cancelled",
                root=redact_path(plan.root),
                moved=len(error.moved_files),
                restored=len(error.restored_files),
                unrestored=len(error.unrestored_files),
            )
            if self._history_service is not None and record_history:
                record = self._history_service.record_from_execution(
                    root=plan.root,
                    status=HistoryOperationStatus.CANCELLED,
                    moved_files=error.moved_files,
                    restored_files=error.restored_files,
                    skipped_files=skipped,
                    failed_message=str(error),
                    root_identity=execution_root_identity,
                )
                self.last_operation_id = record.operation_id
            raise
        except PlanExecutionError as error:
            safe_log(
                self._logger,
                logging.ERROR,
                "operation_partial_rollback_failure",
                exc_info=True,
                root=redact_path(plan.root),
                moved=len(error.moved_files),
                restored=len(error.restored_files),
                unrestored=len(error.unrestored_files),
            )
            if self._history_service is not None and record_history:
                record = self._history_service.record_from_execution(
                    root=plan.root,
                    status=HistoryOperationStatus.PARTIAL,
                    moved_files=error.moved_files,
                    restored_files=error.restored_files,
                    skipped_files=skipped,
                    failed_message=str(error),
                    root_identity=execution_root_identity,
                )
                self.last_operation_id = record.operation_id
            raise
        except Exception as error:
            safe_log(
                self._logger,
                logging.ERROR,
                "operation_failed",
                exc_info=True,
                root=redact_path(plan.root),
            )
            if self._history_service is not None and record_history:
                record = self._history_service.record_from_execution(
                    root=plan.root,
                    status=HistoryOperationStatus.FAILED,
                    moved_files=(),
                    skipped_files=skipped,
                    failed_message=str(error),
                    root_identity=execution_root_identity,
                )
                self.last_operation_id = record.operation_id
            raise
        finally:
            if rules_lock is not None:
                rules_lock.release()

        safe_log(
            self._logger,
            logging.INFO,
            "operation_completed",
            root=redact_path(plan.root),
            moved=len(moved_files),
            skipped=len(skipped),
        )
        if self._history_service is not None and record_history:
            record = self._history_service.record_from_execution(
                root=plan.root,
                status=HistoryOperationStatus.COMPLETED,
                moved_files=moved_files,
                skipped_files=skipped,
                root_identity=execution_root_identity,
            )
            self.last_operation_id = record.operation_id

        return moved_files

    def undo(
        self,
        moved_files: Iterable[Mapping[str, object]] | None,
        *,
        root: PathLike | None = None,
    ) -> list[MoveRecord]:
        """Restore files from a completed operation through the safe undo API."""
        restored = _executor.undo_organization(moved_files, root=root)
        safe_log(
            self._logger,
            logging.INFO,
            "undo_completed",
            root=redact_path(root),
            restored=len(restored),
        )
        return restored

    def undo_operation(self, operation_id: str) -> UndoResult:
        """Undo a persisted operation through the configured ``HistoryService``."""
        if self._history_service is None:
            raise RuntimeError("No HistoryService is configured for persistent Undo.")
        return self._history_service.undo_operation(operation_id)


__all__ = [
    "DryRunResult",
    "DuplicateStrategy",
    "OperationCancelledError",
    "OperationPhase",
    "OrganizerService",
    "PlanExecutionError",
    "ProgressCallback",
    "ProgressEvent",
    "StalePlanError",
]
