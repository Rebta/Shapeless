"""Widget 06 — Music Player plugin registration."""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from core.daemon.plugin_api import WidgetPlugin
from widgets.w06_music_player.service import MusicPlayerService

if TYPE_CHECKING:
    from core.daemon.daemon import CoreDaemon


async def _create_service(daemon: "CoreDaemon") -> MusicPlayerService:
    return MusicPlayerService(daemon)


def register_widget(daemon: "CoreDaemon") -> WidgetPlugin:  # noqa: ARG001
    """Register Widget 06 (Music Player) with CoreDaemon."""
    return WidgetPlugin(
        widget_id="06_music_player",
        display_name="Music Player",
        anchor="bottom_left",
        slot_group=None,
        default_keybind="Meta+F6",
        qml_entry=Path(__file__).resolve().parent / "MusicWidget.qml",
        create_service=_create_service,
        expanded_size=(520, 240),
        compact_size=(368, 112),
        surface_size=(876, 240),
    )
