"""Widget 02 - Anime Planning of Today plugin entry point."""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from core.daemon.plugin_api import WidgetPlugin
from widgets.w02_anime_planning.service import AnimeWidgetService

if TYPE_CHECKING:
    from core.daemon.daemon import CoreDaemon


async def _create_service(daemon: "CoreDaemon") -> AnimeWidgetService:
    return AnimeWidgetService(daemon)


def register_widget(daemon: "CoreDaemon") -> WidgetPlugin:  # noqa: ARG001
    """Register Widget 02 with CoreDaemon."""
    return WidgetPlugin(
        widget_id="02_anime_planning",
        display_name="Anime Planning of Today",
        anchor="top_left",
        slot_group="top_left_mutex",
        default_keybind="Meta+F2",
        qml_entry=Path(__file__).resolve().parent / "AnimeWidget.qml",
        create_service=_create_service,
        expanded_size=(540, 280),
        compact_size=(466, 150),
        surface_size=(896, 280),
        extra_meta={"mitosis_direction": "right", "mitosis_child_size": (340, 280)},
    )
