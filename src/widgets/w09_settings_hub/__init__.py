"""Plugin registration for Widget 09 (Settings, Auto-Display Schedules & Keybinds Hub)."""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from core.daemon.plugin_api import WidgetPlugin
from widgets.w09_settings_hub.service import SettingsHubService

if TYPE_CHECKING:
    from core.daemon.daemon import CoreDaemon

WIDGET_ID = "09_settings_hub"
QML_ENTRY = Path(__file__).resolve().parent / "SettingsHub.qml"


def register_widget(daemon: "CoreDaemon") -> WidgetPlugin:  # noqa: ARG001
    """Register Widget 09 (Settings Hub) with CoreDaemon."""

    async def _create_service(core_daemon: "CoreDaemon") -> SettingsHubService:
        return SettingsHubService(widget_id=WIDGET_ID, daemon=core_daemon)

    return WidgetPlugin(
        widget_id=WIDGET_ID,
        display_name="Settings, Schedules & Keybinds Hub",
        anchor="center_overlay",
        slot_group=None,
        default_keybind="Meta+Comma",
        qml_entry=QML_ENTRY,
        create_service=_create_service,
        expanded_size=(980, 680),
        compact_size=(980, 680),
        surface_size=(980, 680),
        extra_meta={"modal_overlay": True},
    )
