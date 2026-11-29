"""Widget 04 - Steam Library & Dual-Mitosis Releases plugin entry point."""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from core.daemon.plugin_api import WidgetPlugin
from widgets.w04_steam_library.service import SteamWidgetService

if TYPE_CHECKING:
    from core.daemon.daemon import CoreDaemon


async def _create_service(daemon: "CoreDaemon") -> SteamWidgetService:
    return SteamWidgetService(daemon)


def register_widget(daemon: "CoreDaemon") -> WidgetPlugin:  # noqa: ARG001
    """Register Widget 04 with CoreDaemon."""
    return WidgetPlugin(
        widget_id="04_steam_releases",
        display_name="Steam Library & Releases",
        anchor="top_left",
        slot_group="top_left_mutex",
        default_keybind="Meta+F4",
        qml_entry=Path(__file__).resolve().parent / "SteamWidget.qml",
        create_service=_create_service,
        expanded_size=(560, 290),
        compact_size=(502, 108),
        surface_size=(560, 566),
        extra_meta={
            "mitosis_direction": "dual-down",
            "mitosis_children": [
                {"id": "W2_shop_releases", "size_px": [272, 260], "position": "below_left"},
                {"id": "W3_trailer_preview", "size_px": [272, 260], "position": "below_right"},
            ],
        },
    )
