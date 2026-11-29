"""Plugin registration for Widget 01 (Clock + Pomodoro)."""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from core.daemon.plugin_api import WidgetPlugin
from widgets.w01_clock_pomodoro.service import ClockPomodoroService

if TYPE_CHECKING:
    from core.daemon.daemon import CoreDaemon

WIDGET_ID = "01_clock_pomodoro"
QML_ENTRY = Path(__file__).resolve().parent / "ClockWidget.qml"


def register_widget(daemon: "CoreDaemon") -> WidgetPlugin:  # noqa: ARG001
    """Register Widget 01 (Clock + Pomodoro) with CoreDaemon."""

    async def _create_service(core_daemon: "CoreDaemon") -> ClockPomodoroService:
        return ClockPomodoroService(widget_id=WIDGET_ID, daemon=core_daemon)

    return WidgetPlugin(
        widget_id=WIDGET_ID,
        display_name="Clock + Pomodoro",
        anchor="top_center",
        slot_group=None,
        default_keybind="Meta+F1",
        qml_entry=QML_ENTRY,
        create_service=_create_service,
        expanded_size=(520, 260),
        compact_size=(392, 112),
        surface_size=(520, 576),
        extra_meta={
            "mitosis_direction": "down",
            "mitosis_gap_px": 16,
            "mitosis_child_size": (520, 300),
        },
    )
