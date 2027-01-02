"""Main v2.0 desktop application shell, startup recovery, and worker coordination."""

from __future__ import annotations

import contextlib
import logging
import os
import queue
import stat
import threading
import tkinter as tk
from dataclasses import dataclass
from pathlib import Path
from tkinter import filedialog, ttk

if __package__ and "." in __package__:
    from ..brand import (
        LOG_FILE_NAME,
        PRODUCT_NAME,
    )
    from ..core import planner as _planner
    from ..core import safe_fs
    from ..core.analytics import AnalyticsResult
    from ..core.constants import CATEGORY_ORDER
    from ..core.duplicates import DuplicateScanResult
    from ..core.executor import PlanExecutionError
    from ..core.models import (
        DryRunResult,
        DuplicateStrategy,
        OperationCancelledError,
        OrganizationPlan,
        ProgressEvent,
    )
    from ..core.profiles import (
        ActiveProfileStatus,
        DuplicateProfileNameError,
        ProfileApplyError,
        ProfileError,
        profile_name_key,
    )
    from ..core.quarantine import (
        QUARANTINE_DIR_NAME,
        QUARANTINE_OPERATION_TYPE,
        QuarantineError,
        QuarantineExecutionError,
        QuarantineResult,
        QuarantineValidationError,
    )
    from ..core.rules import RuleConfig, RulesConfig
    from ..infrastructure.logging_setup import configure_logging, redact_path, safe_log
    from ..infrastructure.single_instance import (
        SingleInstanceStatus,
        acquire_single_instance,
    )
    from ..infrastructure.storage import (
        PathLike,
        StorageError,
        UnsupportedSchemaVersionError,
        resolve_app_data_dir,
    )
    from ..services.analytics_service import AnalyticsService
    from ..services.duplicate_service import DuplicateService, normalize_duplicate_roots
    from ..services.export_service import (
        DestinationIdentity,
        build_history_export_snapshot,
        build_preview_export_snapshot,
        capture_export_target_identity,
        export_analytics_csv,
        export_analytics_json,
        export_duplicates_csv,
        export_duplicates_json,
        export_history_csv,
        export_history_json,
        export_preview_csv,
        export_preview_json,
    )
    from ..services.history_service import (
        HistoryService,
        OperationRecord,
        UndoPersistenceError,
        UndoResult,
        UndoStatus,
        UnresolvedUndoJournalError,
    )
    from ..services.organizer_service import OrganizerService
    from ..services.profile_service import ProfileService
    from ..services.quarantine_service import QuarantineService
    from ..services.rules_service import RulesService
    from ..services.settings_service import AppSettings, SettingsService, ThemePreference
    from ..version import __version__
else:
    from brand import (
        LOG_FILE_NAME,
        PRODUCT_NAME,
    )
    from core import planner as _planner
    from core import safe_fs
    from core.analytics import AnalyticsResult
    from core.constants import CATEGORY_ORDER
    from core.duplicates import DuplicateScanResult
    from core.executor import PlanExecutionError
    from core.models import (
        DryRunResult,
        DuplicateStrategy,
        OperationCancelledError,
        OrganizationPlan,
        ProgressEvent,
    )
    from core.profiles import (
        ActiveProfileStatus,
        DuplicateProfileNameError,
        ProfileApplyError,
        ProfileError,
        profile_name_key,
    )
    from core.quarantine import (
        QUARANTINE_DIR_NAME,
        QUARANTINE_OPERATION_TYPE,
        QuarantineError,
        QuarantineExecutionError,
        QuarantineResult,
        QuarantineValidationError,
    )
    from core.rules import RuleConfig, RulesConfig
    from infrastructure.logging_setup import configure_logging, redact_path, safe_log
    from infrastructure.single_instance import (
        SingleInstanceStatus,
        acquire_single_instance,
    )
    from infrastructure.storage import (
        PathLike,
        StorageError,
        UnsupportedSchemaVersionError,
        resolve_app_data_dir,
    )
    from services.analytics_service import AnalyticsService
    from services.duplicate_service import DuplicateService, normalize_duplicate_roots
    from services.export_service import (
        DestinationIdentity,
        build_history_export_snapshot,
        build_preview_export_snapshot,
        capture_export_target_identity,
        export_analytics_csv,
        export_analytics_json,
        export_duplicates_csv,
        export_duplicates_json,
        export_history_csv,
        export_history_json,
        export_preview_csv,
        export_preview_json,
    )
    from services.history_service import (
        HistoryService,
        OperationRecord,
        UndoPersistenceError,
        UndoResult,
        UndoStatus,
        UnresolvedUndoJournalError,
    )
    from services.organizer_service import OrganizerService
    from services.profile_service import ProfileService
    from services.quarantine_service import QuarantineService
    from services.rules_service import RulesService
    from services.settings_service import AppSettings, SettingsService, ThemePreference
    from version import __version__

from .dialogs import (
    CustomCategoriesDialog,
    DetailDialog,
    ProfileEditorDialog,
    RuleEditorDialog,
    confirm_apply_profile,
    confirm_delete_profile,
    confirm_organize,
    confirm_overwrite_export,
    confirm_quarantine_duplicates,
    confirm_undo,
    confirm_update_profile,
    show_about,
    show_context_help,
    show_error,
    show_info,
    show_onboarding,
    show_warning,
)
from .help_content import CONTEXT_HELP
from .icons import NAV_ICONS, create_app_icon, draw_vector_icon
from .motion import AnimationManager, ToastManager, Tooltip
from .theme import (
    ThemePalette,
    apply_ttk_theme,
    enable_windows_dpi_awareness,
    get_ui_font,
    resolve_palette,
)
from .viewmodels import (
    StartupRecoveryState,
    format_error_recovery_hint,
    format_operation_details,
    format_progress_text,
    format_rule_test_trace,
    format_undo_result,
    resolve_history_destination_folder,
)
from .views import (
    AnalyticsView,
    DashboardStats,
    DashboardView,
    DuplicatesView,
    HelpView,
    HistoryView,
    OrganizeView,
    ProfilesView,
    RecentActivityItem,
    RulesView,
    SettingsView,
)
from .widgets import NavButton, StatusBanner

_POLL_INTERVAL_MS = 50
_TEXT_INPUT_CLASSES = frozenset({"Entry", "TEntry", "Text", "TCombobox"})


@dataclass(frozen=True)
class StartupContext:
    """Initialized services and explicit startup recovery outcome."""

    logger: logging.Logger
    settings_service: SettingsService
    settings: AppSettings
    history_service: HistoryService
    organizer_service: OrganizerService
    recovery_state: StartupRecoveryState
    settings_warning: str | None = None
    rules_service: RulesService | None = None
    rules_warning: str | None = None
    rules_blocked: bool = False
    profile_service: ProfileService | None = None
    profiles_warning: str | None = None
    profiles_blocked: bool = False
    analytics_service: AnalyticsService | None = None
    duplicate_service: DuplicateService | None = None
    quarantine_service: QuarantineService | None = None


def build_startup_context(*, base_dir: PathLike | None = None) -> StartupContext:
    """
    Execute the mandatory v2.0 startup sequence BEFORE constructing the GUI:
        1. Configure rotating logging (dedicated ``file_organizer`` logger).
        2. Initialize ``SettingsService`` and load persisted settings.
        3. Initialize ``HistoryService``.
        4. Run ``recover_pending_undo()`` and capture explicit status/errors.
        5. Initialize ``OrganizerService`` with injected services and logger.
    """
    logger = configure_logging(base_dir=base_dir)
    safe_log(logger, logging.INFO, "app_startup_begin", version=__version__)

    settings_warning: str | None = None
    settings_service = SettingsService(base_dir=base_dir, logger=logger)
    try:
        settings = settings_service.load()
        if settings_service.last_load_result.recovered_from_corruption:
            settings_warning = settings_service.last_load_result.warning
    except (UnsupportedSchemaVersionError, StorageError) as error:
        settings = AppSettings()
        settings_warning = f"Could not load saved settings (using defaults): {error}"
        safe_log(logger, logging.ERROR, "app_startup_settings_failed", exc_info=True)

    history_service = HistoryService(base_dir=base_dir, logger=logger)

    try:
        report = history_service.recover_pending_undo()
    except (UnsupportedSchemaVersionError, UnresolvedUndoJournalError, StorageError) as error:
        recovery_state = StartupRecoveryState(
            status="error",
            message=(
                f"Startup Undo recovery failed: {error} "
                "History and Undo are disabled until resolved; the journal file was preserved."
            ),
            error=error,
        )
        safe_log(logger, logging.ERROR, "app_startup_recovery_error", exc_info=True)
    except Exception as error:
        recovery_state = StartupRecoveryState(
            status="error",
            message=(
                f"Unexpected startup Undo recovery error: {error} "
                "History and Undo are disabled for safety; the journal file was preserved."
            ),
            error=error,
        )
        safe_log(logger, logging.ERROR, "app_startup_recovery_unexpected", exc_info=True)
    else:
        if report.unresolved_operations:
            unresolved = ", ".join(report.unresolved_operations)
            recovery_state = StartupRecoveryState(
                status="unresolved",
                message=(
                    f"Unresolved Undo recovery detected ({unresolved}). "
                    "The recovery journal has been preserved and persistent Undo is disabled "
                    "to prevent data loss or overwriting recovery state."
                ),
                report=report,
            )
            safe_log(
                logger,
                logging.WARNING,
                "app_startup_recovery_unresolved",
                count=len(report.unresolved_operations),
            )
        elif report.recovered_operations:
            recovery_state = StartupRecoveryState(
                status="recovered",
                message=(
                    f"Recovered interrupted Undo journal "
                    f"({report.reconciled_moves} move(s) reconciled from disk identity)."
                ),
                report=report,
            )
            safe_log(
                logger,
                logging.INFO,
                "app_startup_recovery_completed",
                reconciled=report.reconciled_moves,
            )
        else:
            recovery_state = StartupRecoveryState(status="ok", message="Ready")

    rules_warning: str | None = None
    rules_blocked = False
    rules_service = RulesService(base_dir=base_dir, logger=logger)
    try:
        rules_service.load()
        if rules_service.last_load_result.recovered_from_corruption:
            rules_warning = rules_service.last_load_result.warning
    except (UnsupportedSchemaVersionError, StorageError) as error:
        rules_blocked = True
        rules_warning = f"Could not load custom rules (file preserved; editing disabled): {error}"
        safe_log(logger, logging.ERROR, "app_startup_rules_failed", exc_info=True)

    profiles_warning: str | None = None
    profiles_blocked = False
    profile_service = ProfileService(
        rules_service=rules_service,
        base_dir=base_dir,
        logger=logger,
    )
    try:
        profile_service.load()
        if profile_service.last_load_result.recovered_from_corruption:
            profiles_warning = profile_service.last_load_result.warning
        if not rules_blocked:
            recovery = profile_service.recover_pending_apply()
            if recovery.status != "none" and recovery.message:
                profiles_warning = (
                    f"{profiles_warning} {recovery.message}"
                    if profiles_warning
                    else recovery.message
                )
    except (UnsupportedSchemaVersionError, StorageError, ProfileError) as error:
        profiles_blocked = True
        profiles_warning = (
            f"Could not load saved profiles (file preserved; editing disabled): {error}"
        )
        safe_log(logger, logging.ERROR, "app_startup_profiles_failed", exc_info=True)

    organizer_service = OrganizerService(
        settings_service=settings_service,
        history_service=history_service,
        rules_service=rules_service,
        logger=logger,
    )
    analytics_service = AnalyticsService(
        rules_service=rules_service,
        logger=logger,
    )
    duplicate_service = DuplicateService(logger=logger)
    quarantine_service = QuarantineService(history_service=history_service, logger=logger)
    return StartupContext(
        logger=logger,
        settings_service=settings_service,
        settings=settings,
        history_service=history_service,
        organizer_service=organizer_service,
        recovery_state=recovery_state,
        settings_warning=settings_warning,
        rules_service=rules_service,
        rules_warning=rules_warning,
        rules_blocked=rules_blocked,
        profile_service=profile_service,
        profiles_warning=profiles_warning,
        profiles_blocked=profiles_blocked,
        analytics_service=analytics_service,
        duplicate_service=duplicate_service,
        quarantine_service=quarantine_service,
    )


class FileOrganizerV2App:
    """Modular desktop GUI integrating core, infrastructure, and services."""

    WINDOW_WIDTH = 1200
    WINDOW_HEIGHT = 790
    MIN_WIDTH = 940
    MIN_HEIGHT = 640

    def __init__(self, root: tk.Tk, context: StartupContext) -> None:
        self.root = root
        self.context = context
        self.logger = context.logger
        self.settings_service = context.settings_service
        self.history_service = context.history_service
        self.rules_service = context.rules_service
        self.profile_service = context.profile_service
        self.organizer_service = context.organizer_service
        self.analytics_service = context.analytics_service or AnalyticsService(
            rules_service=self.rules_service,
            logger=self.logger,
        )
        self.duplicate_service = context.duplicate_service or DuplicateService(
            logger=self.logger,
        )
        self.quarantine_service = context.quarantine_service or QuarantineService(
            history_service=self.history_service,
            logger=self.logger,
        )
        self.recovery_state = context.recovery_state
        self.rules_blocked = context.rules_blocked
        self.profiles_blocked = context.profiles_blocked
        self.settings = context.settings
        self.platform_undo_supported = safe_fs.is_persistent_undo_supported()

        self.palette: ThemePalette = resolve_palette(self.settings.theme)
        self.selected_folder: str | None = (
            self.settings.last_folder
            if self.settings.last_folder and Path(self.settings.last_folder).is_dir()
            else None
        )
        self.current_plan: OrganizationPlan | None = None
        self.analytics_folder: str | None = self.selected_folder
        self._analytics_generation: int = 0
        self._active_analytics_generation: int | None = None
        self.duplicates_folders: list[str] = [self.selected_folder] if self.selected_folder else []
        self._duplicates_generation: int = 0
        self._active_duplicates_generation: int | None = None
        self._last_duplicate_scan: DuplicateScanResult | None = None
        self.current_view_name: str = "dashboard"
        self.animation = AnimationManager(self.root, reduced_motion=self.settings.reduced_motion)

        self._event_queue: queue.Queue[tuple[object, ...]] = queue.Queue()
        self._active_worker: threading.Thread | None = None
        self._active_op: str | None = None
        self._cancel_event: threading.Event | None = None
        self._poll_job: str | None = None
        self._closing = False
        self._pending_history_refresh = False
        self._post_organize_banner: str | None = None
        self._history_cache: dict[str, OperationRecord] = {}

        self._configure_window()
        self._style = apply_ttk_theme(self.root, self.palette)
        self._app_icon = create_app_icon(self.root, self.palette.tree_select_bg)
        if self._app_icon is not None:
            with contextlib.suppress(tk.TclError):
                self.root.iconphoto(True, self._app_icon)

        self._build_layout()
        self._bind_shortcuts()
        self.show_view("dashboard")
        self._apply_startup_state()

        self.root.protocol("WM_DELETE_WINDOW", self.close_application)
        self._schedule_poll()

        if self.selected_folder:
            self.refresh_preview()

    @property
    def duplicates_folder(self) -> str | None:
        """Primary selected folder for Duplicate Finder (backward-compatible property)."""
        return self.duplicates_folders[0] if self.duplicates_folders else None

    @duplicates_folder.setter
    def duplicates_folder(self, value: str | None) -> None:
        self.duplicates_folders = [value] if value else []

    def _configure_window(self) -> None:
        self.root.title(f"{PRODUCT_NAME} v{__version__}")
        self.root.geometry(f"{self.WINDOW_WIDTH}x{self.WINDOW_HEIGHT}")
        self.root.minsize(self.MIN_WIDTH, self.MIN_HEIGHT)

    def _build_layout(self) -> None:
        self.shell = ttk.Frame(self.root, style="TFrame")
        self.shell.pack(fill="both", expand=True)
        self.shell.columnconfigure(1, weight=1)
        self.shell.rowconfigure(0, weight=1)

        # Sidebar (Fluent-inspired grouped navigation)
        self.sidebar = ttk.Frame(self.shell, style="Sidebar.TFrame", width=232)
        self.sidebar.grid(row=0, column=0, rowspan=2, sticky="ns")
        self.sidebar.grid_propagate(False)

        brand_frame = tk.Frame(self.sidebar, bg=self.palette.sidebar_bg, padx=16, pady=16)
        brand_frame.pack(fill="x")
        self._brand_frame = brand_frame

        self._brand_logo = tk.Canvas(
            brand_frame, width=32, height=32, bg=self.palette.sidebar_bg, bd=0, highlightthickness=0
        )
        self._brand_logo.pack(side="left", padx=(0, 10))
        self._brand_inner_icon = tk.Canvas(
            self._brand_logo,
            width=16,
            height=16,
            bg=self.palette.accent,
            bd=0,
            highlightthickness=0,
        )
        self._draw_brand_logo(self.palette)

        brand_text = tk.Frame(brand_frame, bg=self.palette.sidebar_bg)
        brand_text.pack(side="left", fill="x")
        self._brand_text = brand_text
        ttk.Label(brand_text, text=PRODUCT_NAME, style="SidebarBrand.TLabel").pack(anchor="w")
        ttk.Label(brand_text, text=f"v{__version__}", style="SidebarVersion.TLabel").pack(
            anchor="w"
        )

        self.nav_buttons: dict[str, NavButton] = {}
        self._sidebar_sections: list[ttk.Label] = []
        nav_groups: tuple[tuple[str, tuple[tuple[str, str, str], ...]], ...] = (
            (
                "MAIN",
                (
                    ("dashboard", "Home", "Ctrl+1"),
                    ("organize", "Organize", "Ctrl+2"),
                    ("duplicates", "Duplicates", "Ctrl+3"),
                    ("analytics", "Analytics", "Ctrl+4"),
                ),
            ),
            (
                "MANAGE",
                (
                    ("history", "History", "Ctrl+5"),
                    ("profiles", "Profiles", "Ctrl+6"),
                    ("rules", "Rules", "Ctrl+7"),
                ),
            ),
            (
                "SUPPORT",
                (
                    ("help", "Help & Learn", "Ctrl+8"),
                    ("settings", "Settings", "Ctrl+9"),
                ),
            ),
        )
        for group_idx, (group_title, items) in enumerate(nav_groups):
            sec_lbl = ttk.Label(self.sidebar, text=group_title, style="SidebarSection.TLabel")
            sec_lbl.pack(anchor="w", padx=18, pady=(8 if group_idx == 0 else 14, 4))
            self._sidebar_sections.append(sec_lbl)
            for key, label, shortcut in items:
                btn = NavButton(
                    self.sidebar,
                    self.palette,
                    text=label,
                    icon=NAV_ICONS[key],
                    shortcut=shortcut,
                    animation=self.animation,
                    command=lambda k=key: self.show_view(k),
                )
                btn.pack(fill="x", padx=8, pady=1)
                self.nav_buttons[key] = btn

        # Sidebar footer utility bar (Offline badge + Theme toggle + Tour + About)
        footer = tk.Frame(self.sidebar, bg=self.palette.sidebar_bg, padx=12, pady=12)
        footer.pack(side="bottom", fill="x")
        self._sidebar_footer = footer

        self._offline_pill = tk.Label(
            footer,
            text="\u25cf  100% Offline",
            bg=self.palette.success_bg,
            fg=self.palette.success,
            font=(get_ui_font(), 8, "bold"),
            padx=8,
            pady=3,
        )
        self._offline_pill.pack(fill="x", pady=(0, 8))

        util_row = tk.Frame(footer, bg=self.palette.sidebar_bg)
        util_row.pack(fill="x")
        self._sidebar_util_row = util_row

        self.theme_toggle_btn = tk.Button(
            util_row,
            text="Dark" if self.palette.name == "light" else "Light",
            command=self.toggle_theme_quick,
            relief="flat",
            bd=0,
            padx=8,
            pady=4,
            cursor="hand2",
            font=(get_ui_font(), 8, "bold"),
            highlightthickness=1,
        )
        self.theme_toggle_btn.pack(side="left", fill="x", expand=True, padx=(0, 4))
        Tooltip(
            self.theme_toggle_btn,
            "Toggle Light / Dark theme",
            palette_provider=lambda: self.palette,
        )

        self.tour_footer_btn = tk.Button(
            util_row,
            text="Tour",
            command=self.open_onboarding,
            relief="flat",
            bd=0,
            padx=8,
            pady=4,
            cursor="hand2",
            font=(get_ui_font(), 8, "bold"),
            highlightthickness=1,
        )
        self.tour_footer_btn.pack(side="left", fill="x", expand=True, padx=2)
        Tooltip(
            self.tour_footer_btn,
            "Open the 5-step welcome tour",
            palette_provider=lambda: self.palette,
        )

        self.about_footer_btn = tk.Button(
            util_row,
            text="About",
            command=self.open_about,
            relief="flat",
            bd=0,
            padx=8,
            pady=4,
            cursor="hand2",
            font=(get_ui_font(), 8, "bold"),
            highlightthickness=1,
        )
        self.about_footer_btn.pack(side="left", fill="x", expand=True, padx=(4, 0))
        Tooltip(
            self.about_footer_btn,
            "App info, privacy, and logs",
            palette_provider=lambda: self.palette,
        )
        self._style_sidebar_footer(self.palette)

        # Right column: global warning banner + content views + floating toasts
        self.right_pane = ttk.Frame(self.shell, style="TFrame", padding=(22, 18, 22, 12))
        self.right_pane.grid(row=0, column=1, sticky="nsew")
        self.right_pane.rowconfigure(1, weight=1)
        self.right_pane.columnconfigure(0, weight=1)

        self.global_banner = StatusBanner(self.right_pane, self.palette, message="", kind="warning")
        # Only packed when a startup recovery / settings warning exists.

        self.content_container = ttk.Frame(self.right_pane, style="TFrame")
        self.content_container.grid(row=1, column=0, sticky="nsew")
        self.content_container.rowconfigure(0, weight=1)
        self.content_container.columnconfigure(0, weight=1)

        self.toast = ToastManager(self.right_pane, self.palette, self.animation)

        self.dashboard_view = DashboardView(
            self.content_container,
            self.palette,
            on_navigate=self.show_view,
            on_start_tour=self.open_onboarding,
            on_context_help=lambda: self.open_context_help("dashboard"),
            on_dismiss_onboarding=self.dismiss_onboarding_checklist,
        )
        self.organize_view = OrganizeView(
            self.content_container,
            self.palette,
            initial_folder=self.selected_folder,
            initial_strategy=self.settings.duplicate_strategy,
            on_browse=self.browse_folder,
            on_refresh=self.refresh_preview,
            on_dry_run=self.run_dry_run,
            on_organize=self.run_organize,
            on_cancel=self.cancel_active_operation,
            on_strategy_change=self.set_duplicate_strategy,
            on_open_folder=self.open_selected_folder,
            on_export_csv=lambda: self.export_preview("csv"),
            on_export_json=lambda: self.export_preview("json"),
            on_context_help=lambda: self.open_context_help("organize"),
        )
        self.analytics_view = AnalyticsView(
            self.content_container,
            self.palette,
            initial_folder=self.analytics_folder,
            on_browse=self.browse_analytics_folder,
            on_analyze=self.run_analytics,
            on_cancel=self.cancel_active_operation,
            on_export_csv=lambda: self.export_analytics("csv"),
            on_export_json=lambda: self.export_analytics("json"),
            on_open_folder=self.open_analytics_folder,
            on_context_help=lambda: self.open_context_help("analytics"),
        )
        self.analytics_view.set_animation_manager(self.animation)
        self.duplicates_view = DuplicatesView(
            self.content_container,
            self.palette,
            initial_folders=self.duplicates_folders,
            platform_undo_supported=self.platform_undo_supported,
            on_browse=self.browse_duplicates_folder,
            on_add_multiple=self.browse_multiple_duplicates_folders,
            on_remove_folder=self.remove_duplicates_folder,
            on_clear_folders=self.clear_duplicates_folders,
            on_recursive_change=self.set_duplicates_recursive,
            on_scan=self.run_duplicates_scan,
            on_cancel=self.cancel_active_operation,
            on_clear=self.clear_duplicates_results,
            on_export_csv=lambda: self.export_duplicates("csv"),
            on_export_json=lambda: self.export_duplicates("json"),
            on_quarantine=self.run_quarantine,
            on_open_quarantine=self.open_quarantine_folder,
            on_context_help=lambda: self.open_context_help("duplicates"),
        )
        self.history_view = HistoryView(
            self.content_container,
            self.palette,
            platform_undo_supported=self.platform_undo_supported,
            on_refresh=self.refresh_history,
            on_details=self.show_operation_details,
            on_undo=self.run_undo,
            on_open_source=self.open_history_source_folder,
            on_open_destination=self.open_history_destination_folder,
            on_export_csv=lambda: self.export_history("csv"),
            on_export_json=lambda: self.export_history("json"),
            on_context_help=lambda: self.open_context_help("history"),
        )
        self.profiles_view = ProfilesView(
            self.content_container,
            self.palette,
            on_create=self.open_create_profile_dialog,
            on_apply=self.apply_profile,
            on_rename=self.open_rename_profile_dialog,
            on_edit_description=self.open_edit_profile_description_dialog,
            on_update_from_rules=self.update_profile_from_current_rules,
            on_delete=self.delete_profile,
            on_import=self.import_profile_dialog,
            on_export=self.export_profile_dialog,
            on_install_starters=self.install_starter_profiles,
            on_context_help=lambda: self.open_context_help("profiles"),
        )
        self.rules_view = RulesView(
            self.content_container,
            self.palette,
            on_add_rule=self.open_add_rule_dialog,
            on_edit_rule=self.open_edit_rule_dialog,
            on_delete_rule=self.delete_rule,
            on_toggle_rule=self.toggle_rule,
            on_move_priority=self.adjust_rule_priority,
            on_move_order=self.move_rule_order,
            on_test_rule=self.test_rule_sample,
            on_add_temp_exclusions=self.add_temp_exclusions,
            on_manage_categories=self.open_categories_dialog,
            on_context_help=lambda: self.open_context_help("rules"),
        )
        self.help_view = HelpView(
            self.content_container,
            self.palette,
            on_navigate=self.show_view,
            on_context_help=lambda: self.open_context_help("help"),
        )
        self.settings_view = SettingsView(
            self.content_container,
            self.palette,
            settings=self.settings,
            settings_path=str(self.settings_service.path),
            on_theme_change=self.set_theme_preference,
            on_strategy_change=self.set_duplicate_strategy,
            on_clear_last_folder=self.clear_last_folder,
            on_reduced_motion_change=self.set_reduced_motion,
            on_replay_tour=self.open_onboarding,
            on_reset_onboarding=self.reset_onboarding_checklist,
            on_open_about=self.open_about,
            on_open_data_folder=self.open_data_folder,
            on_open_shortcuts=lambda: self.open_help_article("gs-shortcuts"),
            on_context_help=lambda: self.open_context_help("settings"),
        )

        self.views: dict[str, ttk.Frame] = {
            "dashboard": self.dashboard_view,
            "organize": self.organize_view,
            "analytics": self.analytics_view,
            "duplicates": self.duplicates_view,
            "history": self.history_view,
            "profiles": self.profiles_view,
            "rules": self.rules_view,
            "help": self.help_view,
            "settings": self.settings_view,
        }
        for view in self.views.values():
            view.grid(row=0, column=0, sticky="nsew")

        # Bottom status bar
        self.status_bar = ttk.Frame(self.shell, style="Surface.TFrame", padding=(22, 8))
        self.status_bar.grid(row=1, column=1, sticky="ew")
        self.status_var = tk.StringVar(value="Ready")
        self.status_label = ttk.Label(
            self.status_bar, textvariable=self.status_var, style="CardMuted.TLabel"
        )
        self.status_label.pack(side="left", fill="x", expand=True)

        self.progress_bar = ttk.Progressbar(
            self.status_bar,
            orient="horizontal",
            mode="determinate",
            length=220,
            maximum=100,
        )
        self.progress_bar.pack(side="right", padx=(12, 0))

    def _draw_brand_logo(self, palette: ThemePalette) -> None:
        self._brand_logo.configure(bg=palette.sidebar_bg)
        self._brand_logo.delete("all")
        self._brand_logo.create_oval(1, 1, 31, 31, fill=palette.accent, outline="")
        draw_vector_icon(
            self._brand_inner_icon,
            "folder",
            palette.accent_text,
            size=16,
            stroke=1.6,
            bg=palette.accent,
        )
        self._brand_logo.create_window(16, 16, window=self._brand_inner_icon, anchor="center")

    def _style_sidebar_footer(self, palette: ThemePalette) -> None:
        self._sidebar_footer.configure(bg=palette.sidebar_bg)
        self._sidebar_util_row.configure(bg=palette.sidebar_bg)
        self._offline_pill.configure(bg=palette.success_bg, fg=palette.success)
        self.theme_toggle_btn.configure(text="Dark" if palette.name == "light" else "Light")
        for btn in (self.theme_toggle_btn, self.tour_footer_btn, self.about_footer_btn):
            btn.configure(
                bg=palette.surface,
                fg=palette.text_secondary,
                activebackground=palette.sidebar_active,
                activeforeground=palette.accent,
                highlightbackground=palette.border,
                highlightcolor=palette.accent,
            )

    def _bind_shortcuts(self) -> None:
        self.root.bind("<Control-o>", self._shortcut_guard(self.browse_folder))
        self.root.bind("<Control-r>", self._shortcut_guard(self._refresh_current_view))
        self.root.bind("<Control-d>", self._shortcut_guard(self.run_dry_run))
        self.root.bind("<F1>", lambda _e: self.open_context_help(self.current_view_name))
        self.root.bind("<Control-Key-1>", self._shortcut_guard(lambda: self.show_view("dashboard")))
        self.root.bind("<Control-Key-2>", self._shortcut_guard(lambda: self.show_view("organize")))
        self.root.bind(
            "<Control-Key-3>", self._shortcut_guard(lambda: self.show_view("duplicates"))
        )
        self.root.bind("<Control-Key-4>", self._shortcut_guard(lambda: self.show_view("analytics")))
        self.root.bind("<Control-Key-5>", self._shortcut_guard(lambda: self.show_view("history")))
        self.root.bind("<Control-Key-6>", self._shortcut_guard(lambda: self.show_view("profiles")))
        self.root.bind("<Control-Key-7>", self._shortcut_guard(lambda: self.show_view("rules")))
        self.root.bind("<Control-Key-8>", self._shortcut_guard(lambda: self.show_view("help")))
        self.root.bind("<Control-Key-9>", self._shortcut_guard(lambda: self.show_view("settings")))

    def _shortcut_guard(self, callback):
        def handler(event: tk.Event) -> str | None:
            widget = event.widget
            if widget is not None and widget.winfo_class() in _TEXT_INPUT_CLASSES:
                return None
            callback()
            return "break"

        return handler

    def _refresh_current_view(self) -> None:
        if self.current_view_name == "history":
            self.refresh_history()
        elif self.current_view_name == "organize":
            self.refresh_preview()
        elif self.current_view_name == "analytics":
            self.run_analytics()
        elif self.current_view_name == "duplicates":
            self.run_duplicates_scan()

    def _show_global_banner(self, message: str, *, kind: str) -> None:
        self.global_banner.set_message(message, kind=kind)
        self.global_banner.grid(row=0, column=0, sticky="ew", pady=(0, 10))

    def _apply_startup_state(self) -> None:
        self.refresh_rules(
            feedback=self.context.rules_warning,
            kind="warning" if self.context.rules_warning else "info",
        )
        self.refresh_profiles(
            feedback=self.context.profiles_warning,
            kind="warning" if self.context.profiles_warning else "info",
        )
        if self.recovery_state.is_blocked:
            kind = "error" if self.recovery_state.status == "error" else "warning"
            self._show_global_banner(self.recovery_state.message, kind=kind)
            self.history_view.show_unavailable(self.recovery_state.message)
            self.duplicates_view.set_recovery_blocked(True)
            self.refresh_dashboard()
            self.status_var.set("Recovery attention required")
            return

        if self.recovery_state.status == "recovered":
            self._show_global_banner(self.recovery_state.message, kind="success")
        elif self.context.settings_warning:
            self._show_global_banner(self.context.settings_warning, kind="warning")

        self.refresh_history()
        self.refresh_dashboard()

    # ================================================================
    # NAVIGATION, DASHBOARD, HELP, ONBOARDING & THEME
    # ================================================================

    def _compute_dashboard_stats(self) -> DashboardStats:
        blocked = self.recovery_state.is_blocked
        records = [] if blocked else list(self._history_cache.values())
        files_organized = 0
        quarantined_bytes = 0
        undo_ready = 0
        activities: list[RecentActivityItem] = []

        for rec in records:
            is_quarantine = rec.operation_type == QUARANTINE_OPERATION_TYPE
            if is_quarantine:
                for m in rec.moves:
                    if not m.undone and m.size_bytes is not None:
                        quarantined_bytes += m.size_bytes
            else:
                files_organized += sum(1 for m in rec.moves if not m.undone)
            if self.platform_undo_supported and not blocked and rec.can_undo:
                undo_ready += 1

        for rec in records[:6]:
            is_quarantine = rec.operation_type == QUARANTINE_OPERATION_TYPE
            if blocked:
                status_label = "Blocked"
            elif not self.platform_undo_supported:
                status_label = "POSIX (No Undo)"
            elif rec.can_undo:
                status_label = "Undo Ready"
            else:
                status_label = rec.undo_status.value.replace("_", " ").title()
            activities.append(
                RecentActivityItem(
                    operation_id=rec.operation_id,
                    kind_label="Quarantine" if is_quarantine else "Organized",
                    folder_name=Path(rec.root_folder).name or rec.root_folder,
                    timestamp=rec.timestamp,
                    file_count=len(rec.moves),
                    status_label=status_label,
                )
            )

        dup_count = (
            self._last_duplicate_scan.duplicate_file_count
            if self._last_duplicate_scan is not None
            else None
        )
        reclaimable = (
            self._last_duplicate_scan.potentially_reclaimable_bytes
            if self._last_duplicate_scan is not None
            else None
        )
        return DashboardStats(
            files_organized=files_organized,
            quarantined_bytes=quarantined_bytes,
            operations_count=len(records),
            undo_available_count=undo_ready,
            duplicates_identified=dup_count,
            reclaimable_bytes=reclaimable,
            recent_activities=tuple(activities),
            completed_steps=frozenset(self.settings.onboarding_steps),
            onboarding_completed=self.settings.onboarding_completed,
            recovery_blocked=blocked,
        )

    def refresh_dashboard(self) -> None:
        self.dashboard_view.update_stats(self._compute_dashboard_stats())

    def _mark_onboarding_step(self, step_key: str) -> None:
        if step_key in self.settings.onboarding_steps:
            return
        updated_steps = (*self.settings.onboarding_steps, step_key)
        try:
            self.settings = self.settings_service.update(onboarding_steps=updated_steps)
        except StorageError:
            safe_log(self.logger, logging.DEBUG, "settings_onboarding_step_save_failed")
            return
        self.refresh_dashboard()

    def dismiss_onboarding_checklist(self) -> None:
        try:
            self.settings = self.settings_service.update(onboarding_completed=True)
        except StorageError as error:
            show_error(self.root, "Settings Error", f"Could not save preference:\n{error}")
            return
        self.refresh_dashboard()
        self.toast.show("Checklist hidden — reset anytime in Settings.", kind="info")

    def reset_onboarding_checklist(self) -> None:
        try:
            self.settings = self.settings_service.update(
                onboarding_completed=False, onboarding_steps=()
            )
        except StorageError as error:
            show_error(self.root, "Settings Error", f"Could not reset checklist:\n{error}")
            return
        self.refresh_dashboard()
        self.toast.show("Getting Started checklist reset.", kind="success")

    def open_context_help(self, view_name: str | None = None) -> None:
        key = view_name or self.current_view_name
        entry = CONTEXT_HELP.get(key) or CONTEXT_HELP["dashboard"]
        show_context_help(
            self.root,
            self.palette,
            entry,
            on_open_article=self.open_help_article,
        )

    def open_help_article(self, article_id: str) -> None:
        self.show_view("help")
        self.help_view.show_article(article_id)

    def open_onboarding(self) -> None:
        def _finish(target: str | None) -> None:
            if target:
                self.show_view(target)

        show_onboarding(self.root, self.palette, on_finish=_finish)

    def _open_verified_directory(
        self,
        target: Path,
        *,
        title: str,
        missing_message: str,
        non_windows_message: str,
        check_parent: bool = False,
    ) -> None:
        """Open a directory in File Explorer only after rejecting links/junctions.

        Note: ``os.startfile`` accepts a path string rather than a directory handle,
        so pre-flight ``lstat`` / reparse checks narrow (without eliminating at the
        OS kernel level) the TOCTOU window between validation and Explorer launch.
        """
        raw = str(target)
        if not raw.strip() or "\x00" in raw:
            show_error(self.root, f"Open {title} Error", f"Invalid {title.lower()} path.")
            return
        try:
            if check_parent and safe_fs._is_link_or_junction(target.parent):
                show_error(
                    self.root,
                    f"Open {title} Error",
                    f"Refusing to open {title.lower()} inside a symbolic link or junction:\n{target}",
                )
                return
            if safe_fs._is_link_or_junction(target):
                show_error(
                    self.root,
                    f"Open {title} Error",
                    f"Refusing to open symbolic link or junction:\n{target}",
                )
                return
            st = os.lstat(target)
        except FileNotFoundError:
            show_info(self.root, title, missing_message)
            return
        except OSError as error:
            show_error(
                self.root,
                f"Open {title} Error",
                f"Could not inspect {title.lower()}:\n{error}",
            )
            return
        if not stat.S_ISDIR(st.st_mode):
            show_error(
                self.root,
                f"Open {title} Error",
                f"Expected a directory, but found a non-directory entry:\n{target}",
            )
            return
        if not target.is_dir():
            show_info(self.root, title, missing_message)
            return
        if hasattr(os, "startfile"):
            try:
                os.startfile(raw)  # type: ignore[attr-defined]
            except OSError as error:
                show_error(
                    self.root,
                    f"Open {title} Error",
                    f"Could not open {title.lower()} ({target}):\n{error}",
                )
        else:
            show_info(self.root, title, non_windows_message)

    def open_data_folder(self) -> None:
        data_dir = self.settings_service.path.parent.parent
        self._open_verified_directory(
            data_dir,
            title="Data Folder",
            missing_message=f"Application data folder has not been created yet:\n{data_dir}",
            non_windows_message=f"Application data folder:\n{data_dir}",
        )

    def open_about(self) -> None:
        data_dir = self.settings_service.path.parent.parent
        log_file = data_dir / "logs" / LOG_FILE_NAME

        def _open_logs() -> None:
            logs_dir = data_dir / "logs"
            self._open_verified_directory(
                logs_dir,
                title="Logs Folder",
                missing_message=(f"Logs folder is not available yet.\nExpected path:\n{logs_dir}"),
                non_windows_message=f"Logs folder:\n{logs_dir}\nLog file:\n{log_file}",
                check_parent=True,
            )

        show_about(
            self.root,
            self.palette,
            version=__version__,
            data_dir=str(data_dir),
            log_file=str(log_file),
            platform_undo_supported=self.platform_undo_supported,
            on_open_logs=_open_logs,
        )

    def toggle_theme_quick(self) -> None:
        target = ThemePreference.DARK if self.palette.name == "light" else ThemePreference.LIGHT
        self.set_theme_preference(target)

    def set_reduced_motion(self, enabled: bool) -> None:
        try:
            self.settings = self.settings_service.update(reduced_motion=bool(enabled))
        except StorageError as error:
            show_error(self.root, "Settings Error", f"Could not save motion preference:\n{error}")
            self.settings_view.sync_settings(self.settings)
            return
        self.animation.set_reduced_motion(self.settings.reduced_motion)
        self.settings_view.sync_settings(self.settings)
        msg = "Reduced motion enabled." if enabled else "Smooth animations enabled."
        self.settings_view.show_feedback(msg, kind="success")
        self.toast.show(msg, kind="success")

    def show_view(self, view_name: str) -> None:
        if view_name not in self.views:
            return
        self.current_view_name = view_name
        focused: tk.Misc | None = None
        with contextlib.suppress(tk.TclError, KeyError):
            focused = self.root.focus_get()
        focused_hidden = False
        for key, view in self.views.items():
            if key == view_name:
                view.grid()
                view.tkraise()
            else:
                if focused is not None and not focused_hidden:
                    focused_path = str(focused)
                    view_path = str(view)
                    if focused_path == view_path or focused_path.startswith(f"{view_path}."):
                        focused_hidden = True
                view.grid_remove()
        if focused_hidden and view_name in self.nav_buttons:
            with contextlib.suppress(tk.TclError):
                self.nav_buttons[view_name].focus_set()
        for key, button in self.nav_buttons.items():
            button.set_active(key == view_name)
        if view_name == "history":
            self.refresh_history()
        elif view_name == "dashboard":
            self.refresh_dashboard()
        elif view_name == "help":
            self._mark_onboarding_step("visit_help")

    def apply_palette(self, palette: ThemePalette) -> None:
        self.palette = palette
        self._style = apply_ttk_theme(self.root, palette)
        self._brand_frame.configure(bg=palette.sidebar_bg)
        self._brand_text.configure(bg=palette.sidebar_bg)
        self._draw_brand_logo(palette)
        self._style_sidebar_footer(palette)
        for button in self.nav_buttons.values():
            button.apply_palette(palette)
        self.global_banner.apply_palette(palette)
        self.toast.apply_palette(palette)
        self.dashboard_view.apply_palette(palette)
        self.organize_view.apply_palette(palette)
        self.analytics_view.apply_palette(palette)
        self.duplicates_view.apply_palette(palette)
        self.history_view.apply_palette(palette)
        self.profiles_view.apply_palette(palette)
        self.rules_view.apply_palette(palette)
        self.help_view.apply_palette(palette)
        self.settings_view.apply_palette(palette)

    # ================================================================
    # SETTINGS ACTIONS
    # ================================================================

    def set_theme_preference(self, preference: ThemePreference) -> None:
        try:
            self.settings = self.settings_service.update(theme=preference)
        except StorageError as error:
            safe_log(self.logger, logging.ERROR, "settings_theme_save_failed", exc_info=True)
            show_error(self.root, "Settings Error", f"Could not save theme preference:\n{error}")
            self.settings_view.sync_settings(self.settings)
            return
        self.apply_palette(resolve_palette(preference))
        self.settings_view.sync_settings(self.settings)
        self.settings_view.show_feedback(
            f"Theme saved: {preference.value.capitalize()}.", kind="success"
        )
        self.toast.show(f"Switched to {preference.value.capitalize()} theme.", kind="success")

    def set_duplicate_strategy(self, strategy: DuplicateStrategy) -> None:
        try:
            self.settings = self.settings_service.update(duplicate_strategy=strategy)
        except StorageError as error:
            safe_log(self.logger, logging.ERROR, "settings_strategy_save_failed", exc_info=True)
            show_error(self.root, "Settings Error", f"Could not save duplicate strategy:\n{error}")
            self.organize_view.set_strategy(self.settings.duplicate_strategy)
            self.settings_view.sync_settings(self.settings)
            return
        self.organize_view.set_strategy(strategy)
        self.settings_view.sync_settings(self.settings)
        self.settings_view.show_feedback(
            f"Duplicate policy saved: {strategy.value.capitalize()}.", kind="success"
        )
        if self.selected_folder and self._active_op is None:
            self.refresh_preview()

    def refresh_rules(self, *, feedback: str | None = None, kind: str = "info") -> None:
        if self.rules_service is None:
            self.rules_view.show_blocked("Custom rules service is unavailable.")
            return
        if self.rules_blocked:
            self.rules_view.show_blocked(
                self.context.rules_warning
                or "Custom rules are disabled because the rules file could not be loaded safely."
            )
            return
        cfg = self.rules_service.current
        if feedback is None and self.profile_service is not None and not self.profiles_blocked:
            state = self.profile_service.get_active_profile_state(rules_config=cfg)
            if state.status is ActiveProfileStatus.MODIFIED:
                feedback = (
                    f"Rules modified since profile '{state.profile_name}' was applied "
                    f"({len(cfg.rules)} rule(s))."
                )
                kind = "warning"
            elif state.status is ActiveProfileStatus.ACTIVE:
                feedback = f"Active profile: {state.profile_name}  •  {len(cfg.rules)} rule(s)."
        self.rules_view.show_custom_rules(
            cfg.rules,
            custom_categories=cfg.custom_categories,
            feedback=feedback,
            kind=kind,
        )

    def _after_rules_changed(self, feedback: str, *, kind: str = "success") -> None:
        self.current_plan = None
        self.organize_view.clear_plan(
            "Rules changed. Refreshing preview..."
            if self.selected_folder
            else "Select a folder to preview files.",
            kind="info",
        )
        self._sync_controls()
        self.refresh_rules(feedback=feedback, kind=kind)
        if self.profile_service is not None and not self.profiles_blocked:
            self.refresh_profiles()
        if self.selected_folder and self._active_op is None:
            self.refresh_preview()

    def _available_categories(self) -> list[str]:
        if self.rules_service is None:
            return list(CATEGORY_ORDER)
        return [*CATEGORY_ORDER, *self.rules_service.current.custom_categories]

    def _validate_candidate_rule(
        self, rule: RuleConfig, *, replacing_id: str | None = None
    ) -> str | None:
        if self.rules_service is None:
            return "Rules service unavailable."
        cfg = self.rules_service.current
        updated_rules = (
            tuple(rule if r.rule_id == replacing_id else r for r in cfg.rules)
            if replacing_id is not None
            else (*cfg.rules, rule)
        )
        try:
            RulesConfig(custom_categories=cfg.custom_categories, rules=updated_rules)
        except ValueError as error:
            return str(error)
        return None

    def open_add_rule_dialog(self) -> None:
        if self._active_op is not None or self.rules_blocked or self.rules_service is None:
            return
        dialog = RuleEditorDialog(
            self.root,
            self.palette,
            categories=self._available_categories(),
            validate_callback=lambda rule: self._validate_candidate_rule(rule),
        )
        self.root.wait_window(dialog)
        if dialog.result is None:
            return
        try:
            self.rules_service.add_rule(dialog.result)
        except (StorageError, ValueError) as error:
            show_error(self.root, "Rule Save Error", f"Could not save rule:\n{error}")
            return
        self._after_rules_changed(f"Saved rule '{dialog.result.name}'.")

    def open_edit_rule_dialog(self, rule_id: str) -> None:
        if self._active_op is not None or self.rules_blocked or self.rules_service is None:
            return
        existing = next((r for r in self.rules_service.current.rules if r.rule_id == rule_id), None)
        if existing is None:
            return
        dialog = RuleEditorDialog(
            self.root,
            self.palette,
            categories=self._available_categories(),
            existing=existing,
            validate_callback=lambda rule: self._validate_candidate_rule(
                rule, replacing_id=existing.rule_id
            ),
        )
        self.root.wait_window(dialog)
        if dialog.result is None:
            return
        try:
            self.rules_service.update_rule(dialog.result)
        except (StorageError, ValueError, KeyError) as error:
            show_error(self.root, "Rule Update Error", f"Could not update rule:\n{error}")
            return
        self._after_rules_changed(f"Updated rule '{dialog.result.name}'.")

    def delete_rule(self, rule_id: str) -> None:
        if self._active_op is not None or self.rules_blocked or self.rules_service is None:
            return
        existing = next((r for r in self.rules_service.current.rules if r.rule_id == rule_id), None)
        if existing is None:
            return
        try:
            self.rules_service.delete_rule(rule_id)
        except (StorageError, KeyError) as error:
            show_error(self.root, "Rule Delete Error", f"Could not delete rule:\n{error}")
            return
        self._after_rules_changed(f"Deleted rule '{existing.name}'.", kind="info")

    def toggle_rule(self, rule_id: str) -> None:
        if self._active_op is not None or self.rules_blocked or self.rules_service is None:
            return
        existing = next((r for r in self.rules_service.current.rules if r.rule_id == rule_id), None)
        if existing is None:
            return
        try:
            self.rules_service.set_rule_enabled(rule_id, not existing.enabled)
        except (StorageError, ValueError, KeyError) as error:
            show_error(self.root, "Rule Update Error", f"Could not toggle rule:\n{error}")
            return
        state_word = "disabled" if existing.enabled else "enabled"
        self._after_rules_changed(f"Rule '{existing.name}' {state_word}.", kind="info")

    def adjust_rule_priority(self, rule_id: str, delta: int) -> None:
        if self._active_op is not None or self.rules_blocked or self.rules_service is None:
            return
        existing = next((r for r in self.rules_service.current.rules if r.rule_id == rule_id), None)
        if existing is None:
            return
        updated = RuleConfig(
            rule_id=existing.rule_id,
            name=existing.name,
            action=existing.action,
            rule_type=existing.rule_type,
            enabled=existing.enabled,
            priority=existing.priority + delta,
            pattern=existing.pattern,
            case_sensitive=existing.case_sensitive,
            target_category=existing.target_category,
            min_size_bytes=existing.min_size_bytes,
            max_size_bytes=existing.max_size_bytes,
            description=existing.description,
        )
        try:
            self.rules_service.update_rule(updated)
        except (StorageError, ValueError, KeyError) as error:
            show_error(self.root, "Priority Error", f"Could not change priority:\n{error}")
            return
        self._after_rules_changed(
            f"Rule '{existing.name}' priority set to {updated.priority}.", kind="info"
        )

    def move_rule_order(self, rule_id: str, direction: int) -> None:
        if self._active_op is not None or self.rules_blocked or self.rules_service is None:
            return
        existing = next((r for r in self.rules_service.current.rules if r.rule_id == rule_id), None)
        if existing is None:
            return
        try:
            _cfg, changed = self.rules_service.move_rule_order(rule_id, direction)
        except (StorageError, ValueError, KeyError) as error:
            show_error(self.root, "Reorder Error", f"Could not reorder rule:\n{error}")
            return
        if not changed:
            return
        dir_word = "up" if direction < 0 else "down"
        self._after_rules_changed(f"Moved rule '{existing.name}' {dir_word}.", kind="info")

    def test_rule_sample(
        self,
        filename: str,
        size_bytes: int | None,
        is_hidden: bool,
        selected_rule_id: str | None,
    ) -> str:
        if self.rules_service is None:
            return "Rules service unavailable."
        compiled = self.rules_service.compile_rules()
        trace = compiled.explain(
            filename,
            size_bytes=size_bytes,
            is_hidden=is_hidden,
            selected_rule_id=selected_rule_id,
        )
        selected_rule = (
            next((r for r in compiled.config.rules if r.rule_id == selected_rule_id), None)
            if selected_rule_id is not None
            else None
        )
        return format_rule_test_trace(trace, selected_rule=selected_rule)

    # ================================================================
    # ORGANIZATION PROFILES
    # ================================================================

    def refresh_profiles(self, *, feedback: str | None = None, kind: str = "info") -> None:
        if self.profile_service is None:
            self.profiles_view.show_blocked("Profiles service is unavailable.")
            return
        if self.profiles_blocked:
            self.profiles_view.show_blocked(
                self.context.profiles_warning
                or "Profiles are disabled because the profiles file could not be loaded safely."
            )
            return
        active_state = self.profile_service.get_active_profile_state()
        self.profiles_view.show_profiles(
            self.profile_service.list_profiles(),
            active_profile_id=self.profile_service.active_profile_id,
            active_state=active_state,
            feedback=feedback,
            kind=kind,
        )

    def _validate_profile_name_unique(
        self,
        name: str,
        _description: str,
        *,
        excluding_id: str | None = None,
    ) -> str | None:
        if self.profile_service is None:
            return "Profiles service unavailable."
        target_key = profile_name_key(name)
        for existing in self.profile_service.list_profiles():
            if (
                existing.profile_id != excluding_id
                and profile_name_key(existing.name) == target_key
            ):
                return f"A profile named '{name}' already exists."
        return None

    def open_create_profile_dialog(self) -> None:
        if self._active_op is not None or self.profiles_blocked or self.profile_service is None:
            return
        if self.rules_blocked or self.rules_service is None:
            show_error(
                self.root,
                "Rules Unavailable",
                "Cannot create a profile from current rules while rules loading is blocked.",
            )
            return
        dialog = ProfileEditorDialog(
            self.root,
            self.palette,
            title="New Organization Profile",
            submit_label="Create Profile",
            validate_callback=lambda name, desc: self._validate_profile_name_unique(name, desc),
        )
        self.root.wait_window(dialog)
        if dialog.result is None:
            return
        name, description = dialog.result
        try:
            created = self.profile_service.create_profile(name, description=description)
        except (StorageError, ProfileError) as error:
            show_error(self.root, "Profile Save Error", f"Could not create profile:\n{error}")
            return
        self.refresh_profiles(feedback=f"Created profile '{created.name}'.", kind="success")
        self.profiles_view.select_profile(created.profile_id)

    def apply_profile(self, profile_id: str) -> None:
        if self._active_op is not None or self.profiles_blocked or self.profile_service is None:
            return
        if self.rules_blocked or self.rules_service is None:
            show_error(
                self.root,
                "Rules Unavailable",
                "Cannot apply a profile while the active rules file is blocked.",
            )
            return
        try:
            profile = self.profile_service.get_profile(profile_id)
        except ProfileError as error:
            show_error(self.root, "Profile Error", str(error))
            return
        if not confirm_apply_profile(
            self.root,
            profile_name=profile.name,
            rule_count=len(profile.rules_config.rules),
            category_count=len(profile.rules_config.custom_categories),
        ):
            return
        try:
            self.profile_service.apply_profile(profile_id)
        except ProfileApplyError as error:
            if error.rules_persisted and not error.rolled_back:
                state_msg = (
                    f"{error}\n\n"
                    "New rules were saved on disk, but profile metadata could not be updated "
                    "and rollback failed. The recovery journal was preserved for startup recovery."
                )
                self._after_rules_changed(
                    "Profile apply incomplete — see error details.", kind="warning"
                )
            else:
                state_msg = f"Could not apply profile:\n{error}"
            show_error(self.root, "Apply Profile Error", state_msg)
            self.refresh_profiles()
            return
        except (StorageError, ProfileError, ValueError) as error:
            show_error(self.root, "Apply Profile Error", f"Could not apply profile:\n{error}")
            self.refresh_profiles()
            return
        self.refresh_profiles(feedback=f"Applied profile '{profile.name}'.", kind="success")
        self._after_rules_changed(f"Active profile set to '{profile.name}'.", kind="success")

    def open_rename_profile_dialog(self, profile_id: str) -> None:
        if self._active_op is not None or self.profiles_blocked or self.profile_service is None:
            return
        try:
            profile = self.profile_service.get_profile(profile_id)
        except ProfileError as error:
            show_error(self.root, "Profile Error", str(error))
            return
        dialog = ProfileEditorDialog(
            self.root,
            self.palette,
            title="Rename Profile",
            initial_name=profile.name,
            show_description=False,
            submit_label="Rename",
            validate_callback=lambda name, desc: self._validate_profile_name_unique(
                name, desc, excluding_id=profile_id
            ),
        )
        self.root.wait_window(dialog)
        if dialog.result is None:
            return
        new_name, _ = dialog.result
        try:
            renamed = self.profile_service.rename_profile(profile_id, new_name)
        except (StorageError, ProfileError) as error:
            show_error(self.root, "Rename Error", f"Could not rename profile:\n{error}")
            return
        self.refresh_profiles(feedback=f"Renamed profile to '{renamed.name}'.", kind="success")

    def open_edit_profile_description_dialog(self, profile_id: str) -> None:
        if self._active_op is not None or self.profiles_blocked or self.profile_service is None:
            return
        try:
            profile = self.profile_service.get_profile(profile_id)
        except ProfileError as error:
            show_error(self.root, "Profile Error", str(error))
            return
        dialog = ProfileEditorDialog(
            self.root,
            self.palette,
            title="Edit Profile Description",
            initial_name=profile.name,
            initial_description=profile.description,
            allow_name_edit=False,
            submit_label="Save Description",
        )
        self.root.wait_window(dialog)
        if dialog.result is None:
            return
        _, new_desc = dialog.result
        try:
            self.profile_service.update_description(profile_id, new_desc)
        except (StorageError, ProfileError) as error:
            show_error(self.root, "Update Error", f"Could not save description:\n{error}")
            return
        self.refresh_profiles(feedback=f"Updated description for '{profile.name}'.", kind="success")

    def update_profile_from_current_rules(self, profile_id: str) -> None:
        if self._active_op is not None or self.profiles_blocked or self.profile_service is None:
            return
        if self.rules_blocked or self.rules_service is None:
            show_error(
                self.root,
                "Rules Unavailable",
                "Cannot update profile while the active rules file is blocked.",
            )
            return
        try:
            profile = self.profile_service.get_profile(profile_id)
        except ProfileError as error:
            show_error(self.root, "Profile Error", str(error))
            return
        if not confirm_update_profile(self.root, profile_name=profile.name):
            return
        try:
            self.profile_service.update_profile_from_rules(profile_id)
        except (StorageError, ProfileError) as error:
            show_error(self.root, "Update Error", f"Could not update profile:\n{error}")
            return
        self.refresh_profiles(
            feedback=f"Updated '{profile.name}' from current rules.", kind="success"
        )

    def delete_profile(self, profile_id: str) -> None:
        if self._active_op is not None or self.profiles_blocked or self.profile_service is None:
            return
        try:
            profile = self.profile_service.get_profile(profile_id)
        except ProfileError as error:
            show_error(self.root, "Profile Error", str(error))
            return
        is_active = self.profile_service.active_profile_id == profile_id
        if not confirm_delete_profile(self.root, profile_name=profile.name, is_active=is_active):
            return
        try:
            self.profile_service.delete_profile(profile_id)
        except (StorageError, ProfileError) as error:
            show_error(self.root, "Delete Error", f"Could not delete profile:\n{error}")
            return
        self.refresh_profiles(feedback=f"Deleted profile '{profile.name}'.", kind="info")

    def export_profile_dialog(self, profile_id: str) -> None:
        if self._active_op is not None or self.profiles_blocked or self.profile_service is None:
            return
        try:
            profile = self.profile_service.get_profile(profile_id)
        except ProfileError as error:
            show_error(self.root, "Profile Error", str(error))
            return
        safe_default = (
            "".join(ch if (ch.isalnum() or ch in ("-", "_")) else "_" for ch in profile.name).strip(
                "_"
            )
            or "profile"
        )
        target = filedialog.asksaveasfilename(
            title="Export Organization Profile",
            defaultextension=".json",
            initialfile=f"{safe_default}.json",
            filetypes=[("JSON Profile", "*.json"), ("All Files", "*.*")],
            parent=self.root,
        )
        if not target:
            return
        try:
            self.profile_service.export_profile(profile_id, target)
        except (StorageError, ProfileError) as error:
            show_error(self.root, "Export Error", f"Could not export profile:\n{error}")
            return
        self.refresh_profiles(
            feedback=f"Exported '{profile.name}' to {Path(target).name}.", kind="success"
        )

    def import_profile_dialog(self) -> None:
        if self._active_op is not None or self.profiles_blocked or self.profile_service is None:
            return
        source = filedialog.askopenfilename(
            title="Import Organization Profile",
            filetypes=[("JSON Profile", "*.json"), ("All Files", "*.*")],
            parent=self.root,
        )
        if not source:
            return
        try:
            preview = self.profile_service.peek_import_profile(source)
        except (UnsupportedSchemaVersionError, StorageError, ProfileError) as error:
            show_error(self.root, "Import Error", f"Could not import profile:\n{error}")
            return

        rename_to: str | None = None
        dup_strategy = "error"
        existing_keys = {profile_name_key(p.name) for p in self.profile_service.list_profiles()}
        if profile_name_key(preview.name) in existing_keys:
            dialog = ProfileEditorDialog(
                self.root,
                self.palette,
                title="Profile Name Already Exists",
                initial_name=f"{preview.name} (Imported)",
                show_description=False,
                submit_label="Import with Name",
                validate_callback=lambda name, desc: self._validate_profile_name_unique(name, desc),
            )
            self.root.wait_window(dialog)
            if dialog.result is None:
                return
            rename_to = dialog.result[0]
            dup_strategy = "rename"

        try:
            imported = self.profile_service.import_profile(
                source,
                duplicate_strategy=dup_strategy,
                rename_to=rename_to,
            )
        except (
            DuplicateProfileNameError,
            UnsupportedSchemaVersionError,
            StorageError,
            ProfileError,
        ) as error:
            show_error(self.root, "Import Error", f"Could not import profile:\n{error}")
            return
        self.refresh_profiles(
            feedback=(
                f"Imported profile '{imported.name}' (not activated — click Apply to use it)."
            ),
            kind="success",
        )
        self.profiles_view.select_profile(imported.profile_id)

    def install_starter_profiles(self) -> None:
        if self._active_op is not None or self.profiles_blocked or self.profile_service is None:
            return
        try:
            _profiles, added = self.profile_service.install_starter_profiles()
        except (StorageError, ProfileError) as error:
            show_error(self.root, "Starter Profiles Error", f"Could not add starters:\n{error}")
            return
        if added == 0:
            self.refresh_profiles(
                feedback="Starter profiles (Work, Study, Personal) are already installed.",
                kind="info",
            )
            return
        self.refresh_profiles(
            feedback=(f"Added {added} starter profile(s) (examples only — not auto-activated)."),
            kind="success",
        )

    def add_temp_exclusions(self) -> None:
        if self._active_op is not None or self.rules_blocked or self.rules_service is None:
            return
        try:
            _cfg, added = self.rules_service.add_default_temp_exclusions()
        except (StorageError, ValueError) as error:
            show_error(self.root, "Rules Error", f"Could not add temp exclusions:\n{error}")
            return
        if added == 0:
            self.refresh_rules(
                feedback="Standard temporary download exclusions are already present.",
                kind="info",
            )
            return
        self._after_rules_changed(f"Added {added} temporary download exclusion rule(s).")

    def open_categories_dialog(self) -> None:
        rules_service = self.rules_service
        if self._active_op is not None or self.rules_blocked or rules_service is None:
            return

        def on_add(cat_name: str) -> str | None:
            try:
                rules_service.add_custom_category(cat_name)
                return None
            except (StorageError, ValueError) as error:
                return str(error)

        def on_remove(cat_name: str) -> str | None:
            try:
                rules_service.remove_custom_category(cat_name)
                return None
            except (StorageError, ValueError, KeyError) as error:
                return str(error)

        dialog = CustomCategoriesDialog(
            self.root,
            self.palette,
            custom_categories=rules_service.current.custom_categories,
            on_add=on_add,
            on_remove=on_remove,
        )
        self.root.wait_window(dialog)
        self.refresh_rules()

    def clear_last_folder(self) -> None:
        try:
            self.settings = self.settings_service.update(last_folder=None)
        except StorageError as error:
            show_error(self.root, "Settings Error", f"Could not clear saved folder:\n{error}")
            return
        self.settings_view.sync_settings(self.settings)
        self.settings_view.show_feedback("Saved last folder cleared.", kind="info")

    # ================================================================
    # ORGANIZE WORKFLOW
    # ================================================================

    def browse_folder(self) -> None:
        if self._active_op is not None:
            return
        selected = filedialog.askdirectory(
            title="Select Folder to Organize",
            initialdir=self.selected_folder or None,
            parent=self.root,
        )
        if not selected:
            return
        if not Path(selected).is_dir():
            show_error(
                self.root,
                "Invalid Folder",
                "The selected path is not an accessible directory.",
            )
            return

        self.selected_folder = selected
        self.organize_view.set_folder(selected)
        self._mark_onboarding_step("select_folder")
        try:
            self.settings = self.settings_service.update(last_folder=selected)
            self.settings_view.sync_settings(self.settings)
        except StorageError:
            safe_log(
                self.logger, logging.WARNING, "settings_last_folder_save_failed", exc_info=True
            )
        self.refresh_preview()

    def open_selected_folder(self) -> None:
        if not self.selected_folder:
            show_info(
                self.root,
                "No Folder Selected",
                "Select a folder first using Browse... before opening it.",
            )
            return
        self._open_verified_directory(
            Path(self.selected_folder),
            title="Selected Folder",
            missing_message=f"Selected folder is not accessible:\n{self.selected_folder}",
            non_windows_message=f"Selected folder:\n{self.selected_folder}",
        )

    def refresh_preview(self, *, preserve_completion_banner: bool = False) -> None:
        if self._active_op is not None:
            return
        if not preserve_completion_banner:
            self._post_organize_banner = None
        if not self.selected_folder:
            self.current_plan = None
            self.organize_view.clear_plan()
            self._sync_controls()
            return

        folder = self.selected_folder
        strategy = self.settings.duplicate_strategy
        organizer_service = self.organizer_service
        event_queue = self._event_queue
        cancel_event = threading.Event()

        def worker() -> OrganizationPlan:
            return organizer_service.create_plan(
                folder,
                duplicate_strategy=strategy,
                cancel_event=cancel_event,
                progress_callback=lambda ev: event_queue.put(("progress", ev)),
            )

        self._start_worker("Preview", worker, cancel_event=cancel_event)

    def run_dry_run(self) -> None:
        if self._active_op is not None or not self.selected_folder:
            return
        self._post_organize_banner = None
        folder = self.selected_folder
        strategy = self.settings.duplicate_strategy
        organizer_service = self.organizer_service
        event_queue = self._event_queue
        cancel_event = threading.Event()

        def worker() -> DryRunResult:
            return organizer_service.dry_run(
                folder,
                duplicate_strategy=strategy,
                cancel_event=cancel_event,
                progress_callback=lambda ev: event_queue.put(("progress", ev)),
            )

        self._start_worker("Dry Run", worker, cancel_event=cancel_event)

    def run_organize(self) -> None:
        if self._active_op is not None or not self.selected_folder or self.current_plan is None:
            return
        plan = self.current_plan
        actionable_count = len(plan.actionable_entries)
        if actionable_count == 0:
            show_info(self.root, "Nothing to Organize", "No files are eligible to move.")
            return

        undo_available = self.platform_undo_supported and not self.recovery_state.is_blocked
        if not confirm_organize(
            self.root,
            file_count=actionable_count,
            strategy_label=plan.duplicate_strategy.value.capitalize(),
            folder_name=Path(plan.root).name or str(plan.root),
            renamed_count=plan.renamed_count,
            skipped_count=plan.skipped_count,
            undo_available=undo_available,
        ):
            return

        organizer_service = self.organizer_service
        event_queue = self._event_queue
        cancel_event = threading.Event()

        def worker():
            return organizer_service.execute_plan(
                plan,
                dry_run=False,
                cancel_event=cancel_event,
                progress_callback=lambda ev: event_queue.put(("progress", ev)),
            )

        self._start_worker("Organize", worker, cancel_event=cancel_event)

    def cancel_active_operation(self) -> None:
        if self._cancel_event is not None and self._active_op is not None:
            self._cancel_event.set()
            cancel_msg = "Cancelling safely after current operation..."
            self.status_var.set(cancel_msg)
            self._update_active_op_banner(cancel_msg, kind="warning")
            self.organize_view.cancel_button.configure(state="disabled")
            self.analytics_view.cancel_button.configure(state="disabled")
            self.duplicates_view.cancel_button.configure(state="disabled")

    def _update_active_op_banner(self, message: str, *, kind: str = "info") -> None:
        if self._active_op in ("Preview", "Dry Run", "Organize"):
            self.organize_view.show_banner(message, kind=kind)
        elif self._active_op == "Analytics":
            self.analytics_view.show_banner(message, kind=kind)
        elif self._active_op in ("Duplicates", "Quarantine"):
            self.duplicates_view.show_banner(message, kind=kind)

    # ================================================================
    # STORAGE ANALYTICS WORKFLOW (READ-ONLY)
    # ================================================================

    def browse_analytics_folder(self) -> None:
        if self._active_op is not None:
            return
        selected = filedialog.askdirectory(
            title="Select Folder to Analyze",
            initialdir=self.analytics_folder or self.selected_folder or None,
            parent=self.root,
        )
        if not selected:
            return
        if not Path(selected).is_dir():
            show_error(
                self.root,
                "Invalid Folder",
                "The selected path is not an accessible directory.",
            )
            return
        self._analytics_generation += 1
        self.analytics_folder = selected
        self.analytics_view.set_folder(selected)
        self.analytics_view.show_empty_state(
            "Folder selected. Click Analyze to inspect top-level files (read-only)."
        )

    def open_analytics_folder(self) -> None:
        if not self.analytics_folder:
            show_info(
                self.root,
                "No Folder Selected",
                "Select a folder first using Browse... before opening it.",
            )
            return
        raw = self.analytics_folder
        if not raw.strip() or "\x00" in raw:
            show_error(self.root, "Open Analytics Folder Error", "Invalid analytics folder path.")
            return
        target = Path(raw)
        if not target.is_absolute():
            show_error(
                self.root,
                "Open Analytics Folder Error",
                "Refusing to open a relative or ambiguous analytics folder path.",
            )
            return
        self._open_verified_directory(
            target,
            title="Analytics Folder",
            missing_message=f"Selected folder is not accessible:\n{raw}",
            non_windows_message=f"Selected folder:\n{raw}",
        )

    def run_analytics(self) -> None:
        if self._active_op is not None:
            return
        if not self.analytics_folder:
            self.analytics_view.show_empty_state("Select a folder and click Analyze to begin.")
            return
        folder = self.analytics_folder
        self._analytics_generation += 1
        generation = self._analytics_generation
        self._active_analytics_generation = generation
        analytics_service = self.analytics_service
        event_queue = self._event_queue
        cancel_event = threading.Event()

        def worker() -> tuple[int, AnalyticsResult]:
            result = analytics_service.analyze_folder(
                folder,
                cancel_event=cancel_event,
                progress_callback=lambda ev: event_queue.put(("progress", ev)),
            )
            return (generation, result)

        self.analytics_view.show_banner("Scanning top-level files (read-only)...", kind="info")
        self._start_worker("Analytics", worker, cancel_event=cancel_event)

    def export_analytics(self, fmt: str) -> None:
        """Export the current immutable Storage Analytics snapshot using hardened export."""
        if self._active_op is not None:
            return
        if fmt not in ("csv", "json"):
            return
        result_snapshot = self.analytics_view.current_result
        if result_snapshot is None:
            show_info(self.root, "Nothing to Export", "Run Storage Analytics before exporting.")
            return
        choice = self._choose_export_path(
            title=f"Export Storage Analytics as {fmt.upper()}",
            default_filename=f"file-organizer-analytics.{fmt}",
            fmt=fmt,
        )
        if choice is None:
            return
        target, allow_overwrite, expected_identity = choice
        try:
            result = (
                export_analytics_csv(
                    result_snapshot,
                    target,
                    allow_overwrite=allow_overwrite,
                    expected_destination_identity=expected_identity,
                )
                if fmt == "csv"
                else export_analytics_json(
                    result_snapshot,
                    target,
                    allow_overwrite=allow_overwrite,
                    expected_destination_identity=expected_identity,
                )
            )
        except (StorageError, FileExistsError, OSError) as error:
            show_error(self.root, "Export Error", f"Could not export analytics:\n{error}")
            return
        msg = f"Exported analytics ({result.record_count} file(s)) to {result.path.name}."
        self.status_var.set(msg)
        show_info(self.root, "Export Complete", msg)

    # ================================================================
    # EXACT DUPLICATE FINDER WORKFLOW (READ-ONLY)
    # ================================================================

    def _invalidate_duplicates_after_root_change(self, message: str) -> None:
        """Invalidate any previous duplicate result when scan roots change."""
        self._duplicates_generation += 1
        self.duplicates_view.set_folders(self.duplicates_folders)
        self.duplicates_view.show_empty_state(message)
        self.status_var.set("Scan folders updated — click Start Scan.")

    def _try_add_duplicate_folder(self, selected: str) -> tuple[bool, str | None]:
        """Validate and append one folder path without allowing duplicate or link roots."""
        raw_path = Path(selected)
        candidate = Path(os.path.abspath(selected.strip()))
        if safe_fs._is_link_or_junction(raw_path) or safe_fs._is_link_or_junction(candidate):
            return (False, "Symlinks and NTFS junctions cannot be added as scan roots.")
        try:
            lstat_res = os.lstat(candidate)
        except FileNotFoundError:
            return (False, "The selected path does not exist.")
        except PermissionError:
            return (False, "Permission denied while accessing the selected folder.")
        except OSError as error:
            return (False, f"Could not inspect the selected folder: {error}")
        if _planner._is_reparse_or_link_stat(lstat_res):
            return (False, "Reparse points and symlinks cannot be added as scan roots.")
        if not candidate.exists() or not candidate.is_dir():
            return (False, "The selected path is not an accessible directory.")
        unique, dup_warns = normalize_duplicate_roots([*self.duplicates_folders, str(candidate)])
        if dup_warns:
            return (False, f"Folder is already selected: {candidate}")
        self.duplicates_folders = [str(p) for p in unique]
        return (True, None)

    def browse_duplicates_folder(self) -> None:
        if self._active_op is not None:
            return
        initial = (
            self.duplicates_folders[-1]
            if self.duplicates_folders
            else (self.selected_folder or None)
        )
        selected = filedialog.askdirectory(
            title="Add Folder to Scan for Duplicates",
            initialdir=initial,
            parent=self.root,
        )
        if not selected:
            return
        ok, err = self._try_add_duplicate_folder(selected)
        if not ok:
            if err and "already selected" in err:
                show_info(self.root, "Folder Already Added", err)
            else:
                show_error(self.root, "Invalid Folder", err or "Could not add folder.")
            return
        count = len(self.duplicates_folders)
        self._invalidate_duplicates_after_root_change(
            f"{count} folder(s) selected for read-only duplicate detection. "
            "No files are deleted, moved, renamed, or modified. Click Start Scan to begin."
        )

    def browse_multiple_duplicates_folders(self) -> None:
        """Repeatedly open the native directory chooser (Tk 8.6 picks one folder per dialog)."""
        if self._active_op is not None:
            return
        added = 0
        skipped_dups = 0
        last_initial = (
            self.duplicates_folders[-1]
            if self.duplicates_folders
            else (self.selected_folder or None)
        )
        while True:
            selected = filedialog.askdirectory(
                title=(
                    f"Select Folder to Add ({len(self.duplicates_folders)} selected) "
                    "— Cancel When Done"
                ),
                initialdir=last_initial,
                parent=self.root,
            )
            if not selected:
                break
            last_initial = selected
            ok, err = self._try_add_duplicate_folder(selected)
            if ok:
                added += 1
                self.duplicates_view.set_folders(self.duplicates_folders)
            elif err and "already selected" in err:
                skipped_dups += 1
            else:
                show_error(self.root, "Invalid Folder", err or "Could not add folder.")
        if added > 0:
            dup_note = f" ({skipped_dups} duplicate skipped.)" if skipped_dups else ""
            self._invalidate_duplicates_after_root_change(
                f"Added {added} folder(s) ({len(self.duplicates_folders)} total){dup_note} "
                "Click Start Scan to search for exact duplicates."
            )
        elif skipped_dups > 0:
            self.duplicates_view.show_banner(
                f"No new folders added ({skipped_dups} already selected).", kind="info"
            )

    def remove_duplicates_folder(self, folder: str) -> None:
        if self._active_op is not None:
            return
        norm_target = os.path.normcase(folder)
        new_list = [p for p in self.duplicates_folders if os.path.normcase(p) != norm_target]
        if len(new_list) == len(self.duplicates_folders):
            return
        self.duplicates_folders = new_list
        if self.duplicates_folders:
            self._invalidate_duplicates_after_root_change(
                f"Folder list updated ({len(self.duplicates_folders)} selected). "
                "Previous results cleared — click Start Scan to refresh."
            )
        else:
            self._invalidate_duplicates_after_root_change(
                "No folders selected. Add one or more folders and click Start Scan."
            )

    def clear_duplicates_folders(self) -> None:
        if self._active_op is not None:
            return
        self.duplicates_folders = []
        self._invalidate_duplicates_after_root_change(
            "All scan folders cleared. Add one or more folders and click Start Scan."
        )

    def set_duplicates_recursive(self, enabled: bool) -> None:
        """Invalidate stale duplicate results whenever scan depth mode changes."""
        if self._active_op is not None:
            return
        self._duplicates_generation += 1
        mode_text = "Include subfolders (recursive)" if enabled else "Top-level only"
        self.duplicates_view.show_empty_state(
            f"Scan mode changed to {mode_text}. Previous results cleared — click Start Scan."
        )
        self.status_var.set(f"Scan mode updated: {mode_text}.")

    def run_duplicates_scan(self) -> None:
        if self._active_op is not None:
            return
        folders = list(self.duplicates_folders)
        if not folders:
            self.duplicates_view.show_empty_state(
                "Add one or more folders and click Start Scan to find exact duplicates (read-only)."
            )
            return
        self._duplicates_generation += 1
        generation = self._duplicates_generation
        self._active_duplicates_generation = generation
        duplicate_service = self.duplicate_service
        event_queue = self._event_queue
        cancel_event = threading.Event()
        is_multi = len(folders) > 1
        recursive = self.duplicates_view.recursive_enabled

        def worker() -> tuple[int, DuplicateScanResult]:
            if is_multi:
                result = duplicate_service.scan_folders(
                    folders,
                    recursive=recursive,
                    cancel_event=cancel_event,
                    progress_callback=lambda ev: event_queue.put(("progress", ev)),
                )
            else:
                result = duplicate_service.scan_folder(
                    folders[0],
                    recursive=recursive,
                    cancel_event=cancel_event,
                    progress_callback=lambda ev: event_queue.put(("progress", ev)),
                )
            return (generation, result)

        mode_desc = "including subfolders" if recursive else "top-level only"
        self.duplicates_view.show_banner(
            (
                f"Scanning {len(folders)} folders ({mode_desc}) for exact SHA-256 duplicates..."
                if is_multi
                else f"Scanning folder ({mode_desc}) for exact SHA-256 duplicates (read-only)..."
            ),
            kind="info",
        )
        self._start_worker("Duplicates", worker, cancel_event=cancel_event)

    def clear_duplicates_results(self) -> None:
        if self._active_op is not None:
            return
        self._duplicates_generation += 1
        self._last_duplicate_scan = None
        self.duplicates_view.show_empty_state(
            "This report identifies files with identical content. "
            "No files are deleted, moved, renamed, or modified. "
            "Add one or more folders and click Start Scan."
        )
        self.refresh_dashboard()

    def export_duplicates(self, fmt: str) -> None:
        """Export the current immutable duplicate report using the hardened export service."""
        if self._active_op is not None:
            return
        if fmt not in ("csv", "json"):
            return
        result_snapshot = self.duplicates_view.current_result
        if result_snapshot is None:
            show_info(self.root, "Nothing to Export", "Run Duplicate Finder before exporting.")
            return
        if self.duplicates_view.is_result_stale:
            show_warning(
                self.root,
                "Stale Results",
                "These duplicate results are outdated after a quarantine or configuration change. "
                "Re-scan before exporting.",
            )
            return
        choice = self._choose_export_path(
            title=f"Export Duplicate Report as {fmt.upper()}",
            default_filename=f"file-organizer-duplicates.{fmt}",
            fmt=fmt,
        )
        if choice is None:
            return
        target, allow_overwrite, expected_identity = choice
        try:
            result = (
                export_duplicates_csv(
                    result_snapshot,
                    target,
                    allow_overwrite=allow_overwrite,
                    expected_destination_identity=expected_identity,
                )
                if fmt == "csv"
                else export_duplicates_json(
                    result_snapshot,
                    target,
                    allow_overwrite=allow_overwrite,
                    expected_destination_identity=expected_identity,
                )
            )
        except (StorageError, FileExistsError, OSError) as error:
            show_error(self.root, "Export Error", f"Could not export duplicate report:\n{error}")
            return
        msg = f"Exported duplicate report ({result.record_count} file(s)) to {result.path.name}."
        self.status_var.set(msg)
        show_info(self.root, "Export Complete", msg)

    def run_quarantine(self) -> None:
        """Validate selection, prompt explicitly, and run reversible Quarantine in background."""
        if self._active_op is not None:
            show_warning(self.root, "Operation Active", "Wait for the current operation to finish.")
            return
        if self.recovery_state.is_blocked:
            show_error(self.root, "Quarantine Disabled", self.recovery_state.message)
            return
        if not self.platform_undo_supported:
            show_warning(
                self.root,
                "Quarantine Unsupported",
                "Persistent duplicate quarantine and Undo are supported only on Windows.",
            )
            return
        scan_result = self.duplicates_view.current_result
        selected = self.duplicates_view.selected_paths
        if scan_result is None or not selected:
            return
        if scan_result.is_multi_folder:
            show_warning(
                self.root,
                "Quarantine Unavailable",
                "Duplicate quarantine is disabled for multi-folder scan results to preserve "
                "same-volume Undo and rollback safety.\n\n"
                "Scan a single folder to quarantine selected copies.",
            )
            return
        if scan_result.recursive:
            show_warning(
                self.root,
                "Quarantine Unavailable",
                "Duplicate quarantine is disabled for recursive scan results.\n\n"
                "Turn off 'Include subfolders' and scan a single folder to quarantine copies.",
            )
            return
        try:
            plan = self.quarantine_service.build_plan(scan_result, selected)
        except (QuarantineValidationError, QuarantineError) as error:
            show_error(self.root, "Quarantine Validation Error", str(error))
            return
        if not confirm_quarantine_duplicates(self.root, self.palette, plan):
            return

        quarantine_service = self.quarantine_service
        event_queue = self._event_queue
        cancel_event = threading.Event()

        def worker() -> QuarantineResult:
            return quarantine_service.execute_quarantine(
                plan,
                scan_result=scan_result,
                cancel_event=cancel_event,
                progress_callback=lambda ev: event_queue.put(("progress", ev)),
            )

        self._start_worker("Quarantine", worker, cancel_event=cancel_event)

    def _open_verified_quarantine_dir(self, q_dir: str, *, missing_message: str) -> None:
        """Open a quarantine directory only after validating root, parent, and target."""
        if not q_dir.strip() or "\x00" in q_dir:
            show_error(
                self.root,
                "Open Quarantine Folder Error",
                "Invalid quarantine folder path.",
            )
            return
        q_path = Path(q_dir)
        if not q_path.is_absolute() or q_path.name in ("", ".", "..") or ".." in q_path.parts:
            show_error(
                self.root,
                "Open Quarantine Folder Error",
                f"Refusing to open unexpected quarantine directory path:\n{q_path}",
            )
            return
        q_parent = q_path.parent
        q_root = q_parent.parent
        if q_parent.name != QUARANTINE_DIR_NAME:
            show_error(
                self.root,
                "Open Quarantine Folder Error",
                f"Refusing to open unexpected quarantine directory structure:\n{q_path}",
            )
            return
        if q_root != q_parent:
            try:
                if safe_fs._is_link_or_junction(q_root):
                    show_error(
                        self.root,
                        "Open Quarantine Folder Error",
                        f"Refusing to open quarantine folder under a symbolic link or junction:\n{q_root}",
                    )
                    return
                root_st = os.lstat(q_root)
            except FileNotFoundError:
                show_info(self.root, "Quarantine Folder", missing_message)
                return
            except OSError as error:
                show_error(
                    self.root,
                    "Open Quarantine Folder Error",
                    f"Could not inspect quarantine root folder:\n{error}",
                )
                return
            if not stat.S_ISDIR(root_st.st_mode):
                show_error(
                    self.root,
                    "Open Quarantine Folder Error",
                    f"Quarantine root is not a directory:\n{q_root}",
                )
                return
        self._open_verified_directory(
            q_path,
            title="Quarantine Folder",
            missing_message=missing_message,
            non_windows_message=f"Quarantine folder:\n{q_dir}",
            check_parent=True,
        )

    def open_quarantine_folder(self) -> None:
        """Open the most recent quarantine directory after validating all 3 tiers."""
        q_dir = self.duplicates_view.last_quarantine_dir
        if not q_dir:
            show_info(
                self.root,
                "Quarantine Folder",
                "No quarantine folder from this session is currently available.",
            )
            return
        self._open_verified_quarantine_dir(
            q_dir,
            missing_message="No quarantine folder from this session is currently available.",
        )

    def open_history_source_folder(self, operation_id: str) -> None:
        """Open the recorded source directory for a History entry after safety validation."""
        record = self._history_cache.get(operation_id)
        if record is None:
            show_warning(self.root, "Folder Unavailable", "Operation record was not found.")
            return
        raw = record.root_folder
        if not raw.strip() or "\x00" in raw:
            show_error(self.root, "Open Source Folder Error", "Invalid source folder path.")
            return
        target = Path(raw)
        if not target.is_absolute():
            show_error(
                self.root,
                "Open Source Folder Error",
                "Refusing to open a relative or ambiguous source folder path.",
            )
            return
        self._open_verified_directory(
            target,
            title="Source Folder",
            missing_message=f"Recorded source folder is no longer accessible:\n{raw}",
            non_windows_message=f"Source folder:\n{raw}",
        )

    def open_history_destination_folder(self, operation_id: str) -> None:
        """Open the verified quarantine or shared destination folder for a History entry."""
        record = self._history_cache.get(operation_id)
        if record is None:
            show_warning(self.root, "Folder Unavailable", "Operation record was not found.")
            return
        dest = resolve_history_destination_folder(record)
        if dest is None:
            show_info(
                self.root,
                "Destination Folder",
                "This operation does not have a single unambiguous destination folder.",
            )
            return
        if record.operation_type == QUARANTINE_OPERATION_TYPE:
            self._open_verified_quarantine_dir(
                dest,
                missing_message=f"Recorded quarantine folder is no longer accessible:\n{dest}",
            )
            return
        if not dest.strip() or "\x00" in dest:
            show_error(
                self.root, "Open Destination Folder Error", "Invalid destination folder path."
            )
            return
        target = Path(dest)
        if not target.is_absolute():
            show_error(
                self.root,
                "Open Destination Folder Error",
                "Refusing to open a relative or ambiguous destination folder path.",
            )
            return
        self._open_verified_directory(
            target,
            title="Destination Folder",
            missing_message=f"Recorded destination folder is no longer accessible:\n{dest}",
            non_windows_message=f"Destination folder:\n{dest}",
            check_parent=True,
        )

    def _choose_export_path(
        self,
        *,
        title: str,
        default_filename: str,
        fmt: str,
    ) -> tuple[Path, bool, DestinationIdentity | None] | None:
        """Ask for an export destination, capture its identity, and confirm overwrite."""
        ext = ".csv" if fmt == "csv" else ".json"
        filetypes = (
            [("CSV Files", "*.csv"), ("All Files", "*.*")]
            if fmt == "csv"
            else [("JSON Files", "*.json"), ("All Files", "*.*")]
        )
        raw_path = filedialog.asksaveasfilename(
            title=title,
            defaultextension=ext,
            initialfile=default_filename,
            filetypes=filetypes,
            confirmoverwrite=False,
            parent=self.root,
        )
        if not raw_path:
            return None
        target = Path(raw_path)
        try:
            if safe_fs._is_link_or_junction(target):
                show_error(
                    self.root,
                    "Export Error",
                    f"Refusing to overwrite symlink or junction:\n{target}",
                )
                return None
            exists = safe_fs._entry_exists_strict(target)
        except OSError as error:
            show_error(self.root, "Export Error", f"Could not inspect destination:\n{error}")
            return None

        if not exists:
            return (target, False, None)

        if target.is_dir():
            show_error(
                self.root,
                "Export Error",
                f"Export destination is a directory:\n{target}",
            )
            return None

        try:
            expected_identity = capture_export_target_identity(target)
        except StorageError as error:
            show_error(self.root, "Export Error", f"Could not verify destination:\n{error}")
            return None

        if not confirm_overwrite_export(self.root, filename=target.name):
            return None
        return (target, True, expected_identity)

    def export_preview(self, fmt: str) -> None:
        """Export only the currently visible filtered and sorted preview entries."""
        if self._active_op is not None:
            return
        if fmt not in ("csv", "json"):
            return
        visible = self.organize_view.visible_entries()
        if not visible:
            show_info(self.root, "Nothing to Export", "No visible preview entries to export.")
            return
        snapshot = build_preview_export_snapshot(visible)
        choice = self._choose_export_path(
            title=f"Export Preview as {fmt.upper()}",
            default_filename=f"file-organizer-preview.{fmt}",
            fmt=fmt,
        )
        if choice is None:
            return
        target, allow_overwrite, expected_identity = choice
        try:
            result = (
                export_preview_csv(
                    snapshot,
                    target,
                    allow_overwrite=allow_overwrite,
                    expected_destination_identity=expected_identity,
                )
                if fmt == "csv"
                else export_preview_json(
                    snapshot,
                    target,
                    allow_overwrite=allow_overwrite,
                    expected_destination_identity=expected_identity,
                )
            )
        except (StorageError, FileExistsError, OSError) as error:
            show_error(self.root, "Export Error", f"Could not export preview:\n{error}")
            return
        msg = f"Exported {result.record_count} preview file(s) to {result.path.name}."
        self.status_var.set(msg)
        show_info(self.root, "Export Complete", msg)

    def export_history(self, fmt: str) -> None:
        """Export only the currently visible filtered and sorted history records."""
        if self._active_op is not None:
            return
        if fmt not in ("csv", "json"):
            return
        visible = self.history_view.visible_records()
        if not visible:
            show_info(self.root, "Nothing to Export", "No visible history records to export.")
            return
        snapshot = build_history_export_snapshot(
            visible, platform_undo_supported=self.platform_undo_supported
        )
        choice = self._choose_export_path(
            title=f"Export History as {fmt.upper()}",
            default_filename=f"file-organizer-history.{fmt}",
            fmt=fmt,
        )
        if choice is None:
            return
        target, allow_overwrite, expected_identity = choice
        try:
            result = (
                export_history_csv(
                    snapshot,
                    target,
                    allow_overwrite=allow_overwrite,
                    expected_destination_identity=expected_identity,
                )
                if fmt == "csv"
                else export_history_json(
                    snapshot,
                    target,
                    allow_overwrite=allow_overwrite,
                    expected_destination_identity=expected_identity,
                )
            )
        except (StorageError, FileExistsError, OSError) as error:
            show_error(self.root, "Export Error", f"Could not export history:\n{error}")
            return
        msg = f"Exported {result.record_count} history record(s) to {result.path.name}."
        self.status_var.set(msg)
        show_info(self.root, "Export Complete", msg)

    # ================================================================
    # HISTORY & PERSISTENT UNDO
    # ================================================================

    def refresh_history(self) -> None:
        if self.recovery_state.is_blocked:
            self._pending_history_refresh = False
            self.history_view.show_unavailable(self.recovery_state.message)
            return

        if self._active_op is not None:
            self._pending_history_refresh = True
            self.history_view.show_deferred_notice(
                f"{self._active_op} is in progress. "
                "History will refresh automatically when it finishes."
            )
            safe_log(
                self.logger,
                logging.DEBUG,
                "ui_history_refresh_deferred",
                active_op=self._active_op,
            )
            return

        self._pending_history_refresh = False
        try:
            records = self.history_service.load_operations()
        except (UnresolvedUndoJournalError, UnsupportedSchemaVersionError, StorageError) as error:
            self.recovery_state = StartupRecoveryState(
                status="unresolved" if isinstance(error, UnresolvedUndoJournalError) else "error",
                message=f"History unavailable: {error}",
                error=error,
            )
            self._show_global_banner(self.recovery_state.message, kind="error")
            self._history_cache.clear()
            self.history_view.show_unavailable(self.recovery_state.message)
            self.refresh_dashboard()
            return

        self._history_cache = {rec.operation_id: rec for rec in records}
        self.history_view.show_records(records, warning=self.history_service.last_load_warning)
        self.refresh_dashboard()

    def _flush_pending_history_refresh(self) -> None:
        if not self._pending_history_refresh:
            return
        if self.recovery_state.is_blocked:
            self._pending_history_refresh = False
            return
        if self._active_op is not None:
            return
        self.refresh_history()

    def show_operation_details(self, operation_id: str) -> None:
        record = self._history_cache.get(operation_id)
        if record is None:
            show_warning(self.root, "Details Unavailable", "Operation record was not found.")
            return
        DetailDialog(
            self.root,
            self.palette,
            title="Operation Details",
            body_text=format_operation_details(record),
        )

    def run_undo(self, operation_id: str) -> None:
        if self._active_op is not None:
            show_warning(self.root, "Operation Active", "Wait for the current operation to finish.")
            return
        if self.recovery_state.is_blocked:
            show_error(self.root, "Undo Disabled", self.recovery_state.message)
            return
        if not self.platform_undo_supported:
            show_warning(
                self.root,
                "Undo Unsupported",
                "Persistent Undo is disabled on POSIX platforms until directory-relative restore exists.",
            )
            return

        record = self._history_cache.get(operation_id)
        if record is None or not record.can_undo:
            show_warning(self.root, "Undo Unavailable", "This operation is not eligible for Undo.")
            return

        pending_count = sum(1 for move in record.moves if not move.undone)
        already_undone_count = sum(1 for move in record.moves if move.undone)
        if not confirm_undo(
            self.root,
            move_count=pending_count,
            operation_id=record.operation_id,
            operation_type=record.operation_type,
            folder_name=Path(record.root_folder).name or record.root_folder,
            already_undone_count=already_undone_count,
        ):
            return

        history_service = self.history_service

        def worker() -> UndoResult:
            return history_service.undo_operation(operation_id)

        self._start_worker("Undo", worker, cancel_event=None)

    # ================================================================
    # BACKGROUND WORKERS & THREAD-SAFE QUEUE
    # ================================================================

    def _start_worker(
        self,
        op_name: str,
        fn,
        *,
        cancel_event: threading.Event | None,
    ) -> bool:
        if self._active_op is not None:
            return False

        self._active_op = op_name
        self._cancel_event = cancel_event
        self.status_var.set(f"{op_name}...")
        self.progress_bar.configure(mode="indeterminate")
        with contextlib.suppress(tk.TclError):
            self.progress_bar.start(12)
        self._sync_controls()

        safe_log(self.logger, logging.INFO, "ui_worker_started", op=op_name)

        event_queue = self._event_queue

        def target() -> None:
            try:
                result = fn()
            except BaseException as error:
                event_queue.put(("error", op_name, error))
            else:
                event_queue.put(("success", op_name, result))

        # Non-daemon thread so rollback/journal writes are never truncated on exit.
        thread = threading.Thread(
            target=target,
            name=f"FileOrganizerV2-{op_name}",
            daemon=False,
        )
        self._active_worker = thread
        thread.start()
        return True

    def _sync_controls(self) -> None:
        busy = self._active_op is not None
        has_actionable = bool(self.current_plan and self.current_plan.actionable_entries)
        cancellable = self._cancel_event is not None and busy
        self.organize_view.update_controls(
            busy=busy,
            has_folder=bool(self.selected_folder),
            has_actionable=has_actionable,
            cancellable=cancellable,
        )
        self.analytics_view.update_controls(
            busy=busy,
            has_folder=bool(self.analytics_folder),
            cancellable=cancellable and self._active_op == "Analytics",
        )
        self.duplicates_view.update_controls(
            busy=busy,
            has_folder=bool(self.duplicates_folders),
            cancellable=cancellable and self._active_op in ("Duplicates", "Quarantine"),
        )
        self.history_view.set_busy(busy)
        self.profiles_view.set_busy(busy)
        self.settings_view.set_busy(busy)
        self.rules_view.set_busy(busy)

    def _schedule_poll(self) -> None:
        if self._closing:
            return
        try:
            if not self.root.winfo_exists():
                self._poll_job = None
                return
            self._poll_job = self.root.after(_POLL_INTERVAL_MS, self._poll_queue)
        except tk.TclError:
            self._poll_job = None

    def _poll_queue(self) -> None:
        self._poll_job = None
        if self._closing:
            return
        try:
            if not self.root.winfo_exists():
                return

            latest_progress: ProgressEvent | None = None
            completions: list[tuple[object, ...]] = []

            while True:
                try:
                    msg = self._event_queue.get_nowait()
                except queue.Empty:
                    break
                if msg[0] == "progress":
                    latest_progress = msg[1]  # type: ignore[assignment]
                else:
                    completions.append(msg)

            if latest_progress is not None:
                self._apply_progress(latest_progress)

            for msg in completions:
                kind, op_name, payload = msg[0], str(msg[1]), msg[2]
                self._finish_worker()
                if kind == "success":
                    self._handle_success(op_name, payload)
                else:
                    self._handle_error(op_name, payload)  # type: ignore[arg-type]
                self._flush_pending_history_refresh()

            self._schedule_poll()
        except tk.TclError:
            self._poll_job = None

    def _apply_progress(self, event: ProgressEvent) -> None:
        message, pct = format_progress_text(event)
        self.status_var.set(message)
        if not (self._active_op == "Preview" and self._post_organize_banner is not None):
            self._update_active_op_banner(message, kind="info")
        if pct is None:
            if str(self.progress_bar["mode"]) != "indeterminate":
                self.progress_bar.configure(mode="indeterminate")
                self.progress_bar.start(12)
        else:
            if str(self.progress_bar["mode"]) == "indeterminate":
                self.progress_bar.stop()
                self.progress_bar.configure(mode="determinate")
            self.progress_bar["value"] = pct

    def _finish_worker(self) -> None:
        self._active_worker = None
        self._active_op = None
        self._cancel_event = None
        with contextlib.suppress(tk.TclError):
            self.progress_bar.stop()
            self.progress_bar.configure(mode="determinate")
            self.progress_bar["value"] = 0
        self._sync_controls()

    def _handle_success(self, op_name: str, result: object) -> None:
        if op_name == "Preview" and isinstance(result, OrganizationPlan):
            self.current_plan = result
            self.organize_view.show_plan(result, dry_run=False)
            if self._post_organize_banner is not None:
                banner_msg = self._post_organize_banner
                self._post_organize_banner = None
                remaining = len(result.actionable_entries)
                suffix = (
                    f" ({remaining} file(s) remain eligible.)"
                    if remaining > 0
                    else " (Folder is up to date.)"
                )
                self.organize_view.set_workflow_step(4)
                self.organize_view.show_banner(
                    f"{banner_msg}{suffix}",
                    kind="success",
                    action_text="View in History",
                    on_action=lambda: self.show_view("history"),
                )
                self.status_var.set(banner_msg)
            else:
                self._mark_onboarding_step("preview_or_dry_run")
                self.status_var.set(
                    f"Preview ready: {len(result.actionable_entries)} file(s) to move."
                )
            self._sync_controls()
            return

        if op_name == "Analytics" and isinstance(result, tuple) and len(result) == 2:
            generation, analytics_result = result
            self._active_analytics_generation = None
            if generation != self._analytics_generation or not isinstance(
                analytics_result, AnalyticsResult
            ):
                safe_log(self.logger, logging.DEBUG, "ui_analytics_stale_result_dropped")
                return
            self.analytics_view.show_result(analytics_result)
            self._mark_onboarding_step("first_action")
            self.status_var.set(
                f"Analytics complete: {analytics_result.summary.total_files:,} file(s) analyzed "
                f"in {analytics_result.summary.scan_duration_seconds:.2f}s."
            )
            self.toast.show(
                f"Analyzed {analytics_result.summary.total_files:,} file(s).", kind="success"
            )
            self._sync_controls()
            return

        if op_name == "Duplicates" and isinstance(result, tuple) and len(result) == 2:
            generation, dup_result = result
            self._active_duplicates_generation = None
            if generation != self._duplicates_generation or not isinstance(
                dup_result, DuplicateScanResult
            ):
                safe_log(self.logger, logging.DEBUG, "ui_duplicates_stale_result_dropped")
                return
            self._last_duplicate_scan = dup_result
            self.duplicates_view.show_result(dup_result)
            self.refresh_dashboard()
            scope_note = (
                f" across {dup_result.roots_completed}/{len(dup_result.root_folders)} folders"
                if dup_result.is_multi_folder
                else ""
            )
            rec_note = " (recursive)" if dup_result.recursive else ""
            prefix = (
                "Duplicate scan partial"
                if dup_result.status.value == "partial"
                else "Duplicate scan complete"
            )
            self.status_var.set(
                f"{prefix}{rec_note}{scope_note}: {dup_result.group_count:,} group(s) found "
                f"in {dup_result.total_duration_seconds:.2f}s."
            )
            self.toast.show(f"Found {dup_result.group_count:,} duplicate group(s).", kind="info")
            self._sync_controls()
            return

        if op_name == "Quarantine" and isinstance(result, QuarantineResult):
            self.duplicates_view.set_last_quarantine_dir(result.quarantine_dir)
            self.duplicates_view.mark_result_stale()
            self.duplicates_view.show_banner(
                f"Moved {len(result.quarantined_files)} file(s) to reversible quarantine "
                "(NOT deleted). Re-scan to refresh duplicates, or restore anytime via "
                "History → Undo.",
                kind="success",
                action_text="View in History",
                on_action=lambda: self.show_view("history"),
            )
            self.status_var.set(f"Quarantined {len(result.quarantined_files)} duplicate file(s).")
            show_info(self.root, "Quarantine Complete", result.message)
            self.refresh_history()
            return

        if op_name == "Dry Run" and isinstance(result, DryRunResult):
            self.current_plan = result.plan
            self.organize_view.show_plan(result.plan, dry_run=True)
            self._mark_onboarding_step("preview_or_dry_run")
            self.status_var.set(
                f"Dry Run complete: {result.would_move_count} file(s) would move (no changes made)."
            )
            self.toast.show(
                f"Dry Run: {result.would_move_count} file(s) would move (no changes).",
                kind="success",
            )
            self._sync_controls()
            show_info(
                self.root,
                "Dry Run Complete",
                (
                    f"Simulated organization (no files were modified or moved):\n\n"
                    f"  Would move:   {result.would_move_count}\n"
                    f"  Would rename: {result.would_rename_count}\n"
                    f"  Skipped:      {result.skipped_count}\n"
                    f"  Invalid:      {result.invalid_count}"
                ),
            )
            return

        if op_name == "Organize":
            moved_count = len(result) if isinstance(result, list) else 0
            self.current_plan = None
            self.organize_view.set_workflow_step(4)
            self._mark_onboarding_step("first_action")
            undo_note = (
                "Undo available in History → Undo."
                if (self.platform_undo_supported and not self.recovery_state.is_blocked)
                else "Recorded in History."
            )
            summary = f"Organized {moved_count} file(s) — {undo_note}"
            self._post_organize_banner = summary
            self.organize_view.show_banner(
                summary,
                kind="success",
                action_text="View in History",
                on_action=lambda: self.show_view("history"),
            )
            self.status_var.set(f"Organized {moved_count} file(s).")
            self.toast.show(summary, kind="success")
            show_info(
                self.root,
                "Organization Complete",
                f"Successfully moved {moved_count} file(s).\n\n{undo_note}",
            )
            self.refresh_history()
            self.refresh_preview(preserve_completion_banner=True)
            return

        if op_name == "Undo" and isinstance(result, UndoResult):
            summary = format_undo_result(result)
            if result.undo_status is UndoStatus.UNDONE:
                self.status_var.set(
                    f"Undo complete: {len(result.restored_files)} file(s) restored."
                )
                show_info(self.root, "Undo Complete", summary)
            elif result.undo_status is UndoStatus.PARTIALLY_UNDONE:
                self.status_var.set(
                    f"Partial Undo: {len(result.restored_files)} restored, {len(result.failed_files)} skipped/failed."
                )
                show_warning(self.root, "Partial Undo", summary)
            else:
                self.status_var.set("Undo refused or no files restored.")
                show_warning(self.root, "Undo Not Completed", summary)
            self.refresh_history()
            if self.selected_folder:
                self.refresh_preview()

    def _handle_error(self, op_name: str, error: BaseException) -> None:
        safe_log(
            self.logger,
            logging.ERROR,
            "ui_worker_failed",
            exc_info=False,
            op=op_name,
            error_type=type(error).__name__,
            folder=redact_path(self.selected_folder),
        )

        if op_name == "Preview":
            self._post_organize_banner = None
        if isinstance(error, OperationCancelledError):
            if op_name == "Analytics":
                self._active_analytics_generation = None
                self.status_var.set("Analytics scan cancelled")
                self.analytics_view.show_empty_state(
                    "Scan cancelled. No files were modified.", kind="info"
                )
                return
            if op_name == "Duplicates":
                self._active_duplicates_generation = None
                self.status_var.set("Duplicate scan cancelled")
                self.duplicates_view.show_empty_state(
                    "Scan cancelled. No files were deleted, moved, renamed, or modified.",
                    kind="info",
                )
                return
            if op_name == "Quarantine":
                self.duplicates_view.mark_result_stale()
                if error.unrestored_files:
                    msg = (
                        f"Quarantine was cancelled, but rollback was incomplete "
                        f"({len(error.unrestored_files)} file(s) remain in quarantine).\n\n"
                        "Use History → Undo to restore remaining files."
                    )
                    self.status_var.set("Quarantine cancelled (partial rollback)")
                    self.duplicates_view.show_banner(msg, kind="warning")
                    show_warning(self.root, "Quarantine Cancellation Incomplete", msg)
                else:
                    msg = (
                        "Quarantine was cancelled safely. "
                        "All moved files were restored to their original paths."
                    )
                    self.status_var.set("Quarantine cancelled safely")
                    self.duplicates_view.show_banner(msg, kind="info")
                    show_info(self.root, "Quarantine Cancelled", msg)
                self.refresh_history()
                return
            if error.unrestored_files:
                msg = (
                    f"{op_name} was cancelled, but rollback was incomplete "
                    f"({len(error.unrestored_files)} file(s) could not be restored).\n\n"
                    "Check History for details."
                )
                self.status_var.set("Cancelled with incomplete rollback")
                show_warning(self.root, "Cancellation Incomplete", msg)
            else:
                self.status_var.set(f"{op_name} cancelled safely")
                show_info(
                    self.root,
                    "Operation Cancelled",
                    f"{op_name} was cancelled safely. All moved files were rolled back.",
                )
            self.refresh_history()
            return

        if isinstance(error, PlanExecutionError):
            msg = (
                f"Organization failed and rollback was incomplete:\n\n"
                f"  Moved:      {len(error.moved_files)}\n"
                f"  Restored:   {len(error.restored_files)}\n"
                f"  Unrestored: {len(error.unrestored_files)}\n\n"
                f"Cause: {error.__cause__}\n\n"
                "Next step: Check History and Logs (via About) before retrying. "
                "Do not delete any recovery journal file."
            )
            self.status_var.set("Organization failed (partial rollback)")
            show_error(self.root, "Partial Rollback Failure", msg)
            self.refresh_history()
            return

        if isinstance(error, UndoPersistenceError):
            msg = (
                f"{error}\n\n"
                f"  Restored on disk: {len(error.restored_files)}\n"
                f"  Not restored:     {len(error.unrestored_files)}\n"
                f"  Journal retained: {'Yes' if error.journal_retained else 'No'}\n\n"
                "Next step: Restart the app to run startup recovery or inspect Logs via About. "
                "Never delete the recovery journal."
            )
            self.recovery_state = StartupRecoveryState(
                status="error",
                message=str(error),
                error=error,
            )
            self._pending_history_refresh = False
            self._show_global_banner(str(error), kind="error")
            self.history_view.show_unavailable(str(error))
            self.duplicates_view.set_recovery_blocked(True)
            self.status_var.set("Undo history persistence error")
            show_error(self.root, "Undo Persistence Error", msg)
            return

        if isinstance(error, UnresolvedUndoJournalError):
            self.recovery_state = StartupRecoveryState(
                status="unresolved",
                message=str(error),
                report=error.report,
                error=error,
            )
            self._pending_history_refresh = False
            self._show_global_banner(str(error), kind="warning")
            self.history_view.show_unavailable(str(error))
            self.duplicates_view.set_recovery_blocked(True)
            self.status_var.set("Unresolved Undo journal")
            show_warning(self.root, "Unresolved Recovery Journal", str(error))
            return

        if isinstance(error, QuarantineExecutionError):
            self.duplicates_view.mark_result_stale()
            if error.journal_retained:
                self.recovery_state = StartupRecoveryState(
                    status="unresolved",
                    message=str(error),
                    error=error,
                )
                self._show_global_banner(str(error), kind="error")
                self.duplicates_view.set_recovery_blocked(True)
                self.history_view.show_unavailable(str(error))
            self.duplicates_view.show_banner(str(error), kind="error")
            self.status_var.set("Quarantine failed — inspect details")
            show_error(self.root, "Quarantine Error", str(error))
            if not error.journal_retained:
                self.refresh_history()
            return

        if op_name == "Analytics":
            self._active_analytics_generation = None
            self.analytics_view.show_empty_state(f"Analytics scan failed: {error}", kind="error")
        if op_name == "Duplicates":
            self._active_duplicates_generation = None
            self.duplicates_view.show_empty_state(f"Duplicate scan failed: {error}", kind="error")
        self.status_var.set(f"{op_name} failed")
        hint = format_error_recovery_hint(op_name, error)
        message = f"{error}\n\n{hint}" if hint else f"{error}"
        show_error(self.root, f"{op_name} Failed", message)
        if op_name in {"Organize", "Undo", "Quarantine"}:
            self.refresh_history()

    def close_application(self) -> None:
        if getattr(self, "_closing", False):
            return
        if getattr(self, "_active_op", None) is not None:
            show_warning(
                self.root,
                "Operation In Progress",
                "Please wait for the active operation (or rollback) to finish before closing.",
            )
            return
        self._closing = True
        toast = getattr(self, "toast", None)
        if toast is not None:
            toast.hide()
        animation = getattr(self, "animation", None)
        if animation is not None:
            animation.dispose()
        poll_job = getattr(self, "_poll_job", None)
        if poll_job is not None:
            with contextlib.suppress(tk.TclError):
                self.root.after_cancel(poll_job)
            self._poll_job = None
        logger = getattr(self, "logger", None)
        if logger is not None:
            safe_log(logger, logging.INFO, "app_shutdown")
        for view in list(getattr(self, "views", {}).values()):
            with contextlib.suppress(tk.TclError):
                view.destroy()
        with contextlib.suppress(tk.TclError):
            self.root.destroy()


def _show_startup_dialog(title: str, message: str, *, error: bool = False) -> None:
    """Display a standalone startup notice without touching persistent app state."""
    temp_root = tk.Tk()
    try:
        temp_root.withdraw()
        if error:
            show_error(temp_root, title, message)
        else:
            show_info(temp_root, title, message)
    finally:
        with contextlib.suppress(tk.TclError):
            temp_root.destroy()


def start_v2_app(*, base_dir: PathLike | None = None) -> int:
    """Launch Python File Organizer with single-instance protection and recovery."""
    enable_windows_dpi_awareness()

    try:
        data_dir = resolve_app_data_dir(base_dir)
    except StorageError as error:
        _show_startup_dialog(
            f"{PRODUCT_NAME} Startup Error",
            f"Could not resolve application data directory:\n{error}",
            error=True,
        )
        return 1

    acquisition = acquire_single_instance(data_dir)
    if acquisition.status is SingleInstanceStatus.ALREADY_RUNNING:
        _show_startup_dialog(
            f"{PRODUCT_NAME} Already Running",
            f"{PRODUCT_NAME} is already running for this application data directory.",
            error=False,
        )
        return 0

    if not acquisition.acquired or acquisition.guard is None:
        detail = acquisition.detail or "Single-instance protection could not be initialized."
        if acquisition.winerror is not None and f"WinError {acquisition.winerror}" not in detail:
            detail = f"{detail} (WinError {acquisition.winerror})"
        _show_startup_dialog(
            f"{PRODUCT_NAME} Startup Error",
            (
                f"{PRODUCT_NAME} could not start because single-instance protection failed.\n\n"
                f"{detail}"
            ),
            error=True,
        )
        return 1

    guard = acquisition.guard
    try:
        context = build_startup_context(base_dir=base_dir)
        if acquisition.recovered_from_abandonment:
            safe_log(
                context.logger,
                logging.WARNING,
                "app_single_instance_recovered_abandoned",
                mutex_name=acquisition.mutex_name,
            )
        root = tk.Tk()
        FileOrganizerV2App(root, context)
        root.mainloop()
        return 0
    finally:
        guard.release()


__all__ = [
    "FileOrganizerV2App",
    "StartupContext",
    "build_startup_context",
    "start_v2_app",
]
