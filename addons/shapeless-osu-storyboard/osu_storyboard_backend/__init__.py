"""Shapeless external widget plugin entry point for osu! Storyboard Wallpaper."""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from core.daemon.plugin_api import WidgetPlugin

from osu_storyboard_backend.service import WIDGET_ID, OsuStoryboardService

if TYPE_CHECKING:
    from core.daemon.daemon import CoreDaemon


def register_widget(daemon: "CoreDaemon") -> WidgetPlugin:
    pkg_root = Path(__file__).resolve().parents[1]

    async def _factory(d: "CoreDaemon") -> OsuStoryboardService:
        return OsuStoryboardService(d)

    return WidgetPlugin(
        widget_id=WIDGET_ID,
        display_name="osu! Storyboard Wallpaper",
        anchor="bottom_right",
        slot_group=None,
        default_keybind="Meta+Alt+B",
        qml_entry=pkg_root / "qml" / "Main.qml",
        create_service=_factory,
        expanded_size=(480, 440),
        compact_size=(368, 112),
        surface_size=(480, 440),
        extra_meta={
            "description": "Live GPU osu! storyboard desktop wallpaper with YouTube Music / Spotify / Deezer media interception.",
            "icon_name": "image",
        },
    )
