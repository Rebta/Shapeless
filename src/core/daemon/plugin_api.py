"""Frozen plugin registration contract consumed by Phase 1 & Phase 2 workers.

Phase 1 (standard widgets) and Phase 2 (07 AI Companion) implement a
``register_widget(daemon)`` function returning a :class:`WidgetPlugin` instance.
Do NOT break backwards compatibility of these fields after Phase 0 is frozen.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from core.daemon.daemon import CoreDaemon

AnchorZone = Literal[
    "top_left",
    "top_center",
    "top_right",
    "left_center",
    "center",
    "right_center",
    "bottom_left",
    "bottom_center",
    "bottom_right",
    "center_overlay",
    "fullscreen_overlay",
]


class BaseWidgetService(ABC):
    """Lifecycle interface implemented by each widget's backend service."""

    def __init__(self, widget_id: str, daemon: "CoreDaemon") -> None:
        self.widget_id = widget_id
        self.daemon = daemon

    @abstractmethod
    async def start(self) -> None:
        """Start background tasks, IPC subscriptions, and initial data fetch."""

    @abstractmethod
    async def stop(self) -> None:
        """Cancel background tasks and cleanly release open handles/sockets."""

    async def handle_action(self, action: str, args: dict[str, Any]) -> Any:
        """Handle a QML -> Daemon user action routed via ``ipc_bus``."""
        return {"ok": False, "error": f"Unhandled action '{action}' on {self.widget_id}"}

    def get_qml_context_objects(self) -> dict[str, Any]:
        """Optional Qt QObject bridges exposed directly to the widget's QML root."""
        return {}


@dataclass(frozen=True)
class WidgetPlugin:
    """Immutable metadata and factory registering a widget with CoreDaemon."""

    widget_id: str
    display_name: str
    anchor: AnchorZone
    slot_group: str | None
    default_keybind: str
    qml_entry: Path
    create_service: Callable[["CoreDaemon"], Awaitable[BaseWidgetService]]
    expanded_size: tuple[int, int] = (460, 340)
    compact_size: tuple[int, int] = (360, 112)
    surface_size: tuple[int, int] | None = None
    extra_meta: dict[str, Any] = field(default_factory=dict)

