"""Widget 05 - Market Graphs & Portfolio (Pepperstone + TradingView) plugin entry point."""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from core.daemon.plugin_api import WidgetPlugin
from widgets.w05_market_pepperstone.service import MarketWidgetService

if TYPE_CHECKING:
    from core.daemon.daemon import CoreDaemon


async def _create_service(daemon: "CoreDaemon") -> MarketWidgetService:
    return MarketWidgetService(daemon)


def register_widget(daemon: "CoreDaemon") -> WidgetPlugin:  # noqa: ARG001
    """Register Widget 05 with CoreDaemon."""
    return WidgetPlugin(
        widget_id="05_market_portfolio",
        display_name="Market Graphs & Portfolio",
        anchor="top_right",
        slot_group=None,
        default_keybind="Meta+F5",
        qml_entry=Path(__file__).resolve().parent / "MarketWidget.qml",
        create_service=_create_service,
        expanded_size=(480, 310),
        compact_size=(454, 96),
        surface_size=(1356, 930),
        extra_meta={
            "clicked_graph_expanded_size": (960, 930),
            "mitosis_direction": "left",
            "mitosis_gap_px": 16,
            "mitosis_child_size": (380, 420),
            "mitosis_trigger": "click_graph",
            "candle_colors": {"bullish_green": "#16A34A", "bearish_red": "#DC2626"},
        },
    )
