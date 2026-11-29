"""Widget 08 - Mailbox & Desktop Notifications plugin entry point."""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from core.daemon.plugin_api import WidgetPlugin
from widgets.w08_mailbox_notifications.service import MailboxWidgetService

if TYPE_CHECKING:
    from core.daemon.daemon import CoreDaemon


async def _create_service(daemon: "CoreDaemon") -> MailboxWidgetService:
    return MailboxWidgetService(daemon)


def register_widget(daemon: "CoreDaemon") -> WidgetPlugin:  # noqa: ARG001
    """Register Widget 08 with CoreDaemon."""
    return WidgetPlugin(
        widget_id="08_mailbox_notifications",
        display_name="Mailbox & Notifications",
        anchor="top_left",
        slot_group="top_left_mutex",
        default_keybind="Meta+F8",
        qml_entry=Path(__file__).resolve().parent / "MailboxWidget.qml",
        create_service=_create_service,
        expanded_size=(520, 340),
        compact_size=(442, 100),
        surface_size=(916, 340),
        extra_meta={"mitosis_direction": "right", "mitosis_child_size": (380, 340)},
    )
