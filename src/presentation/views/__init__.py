"""Application screen views for Python File Organizer v3.0."""

from .analytics_view import AnalyticsView
from .dashboard_view import DashboardStats, DashboardView, RecentActivityItem
from .duplicates_view import DuplicatesView
from .help_view import HelpView
from .history_view import HistoryView
from .organize_view import OrganizeView
from .profiles_view import ProfilesView
from .rules_view import RulesView
from .settings_view import SettingsView

__all__ = [
    "AnalyticsView",
    "DashboardStats",
    "DashboardView",
    "DuplicatesView",
    "HelpView",
    "HistoryView",
    "OrganizeView",
    "ProfilesView",
    "RecentActivityItem",
    "RulesView",
    "SettingsView",
]
