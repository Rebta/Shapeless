"""External widget package management, validation, scaffolding, and CLI."""
from __future__ import annotations

from core.packages.widget_manager import (
    CORE_WIDGET_IDS,
    OPTIONAL_OFFICIAL_WIDGETS,
    WIDGET_API_VERSION,
    InstalledWidgetPackage,
    PureQmlWidgetService,
    WidgetPackageError,
    WidgetPackageManager,
    WidgetPackageManifest,
)

__all__ = [
    "CORE_WIDGET_IDS",
    "OPTIONAL_OFFICIAL_WIDGETS",
    "WIDGET_API_VERSION",
    "InstalledWidgetPackage",
    "PureQmlWidgetService",
    "WidgetPackageError",
    "WidgetPackageManager",
    "WidgetPackageManifest",
]

