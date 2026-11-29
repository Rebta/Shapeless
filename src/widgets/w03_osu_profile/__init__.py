"""Widget 03 - Your osu! Profile plugin entry point."""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from core.daemon.plugin_api import WidgetPlugin
from widgets.w03_osu_profile.service import OsuWidgetService

if TYPE_CHECKING:
    from core.daemon.daemon import CoreDaemon


async def _create_service(daemon: "CoreDaemon") -> OsuWidgetService:
    return OsuWidgetService(daemon)


def register_widget(daemon: "CoreDaemon") -> WidgetPlugin:  # noqa: ARG001
    """Register Widget 03 with CoreDaemon."""
    return WidgetPlugin(
        widget_id="03_osu_profile",
        display_name="Your osu! Profile",
        anchor="top_left",
        slot_group="top_left_mutex",
        default_keybind="Meta+F3",
        qml_entry=Path(__file__).resolve().parent / "OsuWidget.qml",
        create_service=_create_service,
        expanded_size=(620, 360),
        compact_size=(418, 116),
        surface_size=(996, 360),
        extra_meta={
            "mitosis_direction": "right",
            "mitosis_trigger": "hover",
            "mitosis_child_size": (360, 360),
        },
    )
