"""Inter-zone Mitosis & Expansion Collision Arbiter (SpatialManager).

Implements all 4 documented auto-tuck rules on the 2560x1440 reference canvas:
1. 07 AI downward W3 (Process Telemetry) -> tucks 06 Music to W1c (112px).
2. 05 Market 2xW x 3xH expand or Left W2 -> tucks 01 Clock to W1c.
3. 04 Steam dual-down W2+W3 -> tucks 07 AI to W1c (Mini Blade).
4. 03 osu! hover-right W2 -> tucks 01 Clock to W1c.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from core.daemon.ipc_bus import IpcBus


@dataclass(frozen=True)
class Rect:
    x: int
    y: int
    w: int
    h: int

    @property
    def right(self) -> int:
        return self.x + self.w

    @property
    def bottom(self) -> int:
        return self.y + self.h

    def intersects(self, other: "Rect") -> bool:
        return not (
            self.right <= other.x
            or other.right <= self.x
            or self.bottom <= other.y
            or other.bottom <= self.y
        )


# Explicit collision trigger map (trigger_key -> list of (neighbor_widget_id, tuck_mode))
COLLISION_RULES: dict[str, list[tuple[str, str]]] = {
    "07_ai_assistant:W3": [("06_music_player", "mini_tucked")],
    "05_market_portfolio:expanded": [("01_clock_pomodoro", "mini_tucked")],
    "05_market_portfolio:W2": [("01_clock_pomodoro", "mini_tucked")],
    "04_steam_releases:dual_down": [("07_ai_assistant", "mini_tucked")],
    "03_osu_profile:W2": [("01_clock_pomodoro", "mini_tucked")],
}

# Friendly aliases so Phase 1 / Phase 2 workers can pass short or long IDs cleanly.
_TRIGGER_ALIASES: dict[str, str] = {
    "w07_ai_w3": "07_ai_assistant:W3",
    "w07_ai:W3": "07_ai_assistant:W3",
    "07_ai_w3": "07_ai_assistant:W3",
    "w05_market_expanded": "05_market_portfolio:expanded",
    "w05_market:expanded": "05_market_portfolio:expanded",
    "w05_market:W2": "05_market_portfolio:W2",
    "w04_steam": "04_steam_releases:dual_down",
    "w04_steam_dual_down": "04_steam_releases:dual_down",
    "w04_steam:dual_down": "04_steam_releases:dual_down",
    "w03_osu": "03_osu_profile:W2",
    "w03_osu:W2": "03_osu_profile:W2",
}


def normalize_trigger(trigger: str) -> str:
    return _TRIGGER_ALIASES.get(trigger, trigger)


class SpatialManager:
    """Reference-counted spatial collision arbiter with automatic state restoration."""

    def __init__(self, ipc_bus: IpcBus | None = None) -> None:
        self._ipc = ipc_bus
        self._active_triggers: set[str] = set()
        # neighbor_id -> set of active triggers currently tucking it
        self._tuck_reasons: dict[str, set[str]] = defaultdict(set)
        # neighbor_id -> mode before tucking ("expanded" by default)
        self._saved_mode: dict[str, str] = {}
        # widget_id -> current logical layout mode
        self._widget_modes: dict[str, str] = {}
        # Optional live visibility set (None until shell tracks visibility; hidden widgets never tuck others)
        self._visible_widgets: set[str] | None = None

    def is_widget_visible(self, widget_id: str) -> bool:
        """Return True if ``widget_id`` is currently displayed (or visibility tracking is inactive)."""
        if self._visible_widgets is None:
            return True
        return widget_id in self._visible_widgets

    async def set_widget_visible(self, widget_id: str, visible: bool) -> dict[str, str]:
        """Track widget visibility; hiding a widget collapses any active collision triggers it held."""
        if self._visible_widgets is None:
            self._visible_widgets = set()
        if visible:
            self._visible_widgets.add(widget_id)
            return {}
        self._visible_widgets.discard(widget_id)
        restored: dict[str, str] = {}
        prefix = f"{widget_id}:"
        for trig in [t for t in list(self._active_triggers) if t.startswith(prefix)]:
            restored.update(await self.notify_collapse(trig))
        return restored

    def set_widget_mode(self, widget_id: str, mode: str) -> None:
        self._widget_modes[widget_id] = mode

    def get_widget_mode(self, widget_id: str) -> str:
        return self._widget_modes.get(widget_id, "expanded")

    def is_tucked(self, widget_id: str) -> bool:
        return bool(self._tuck_reasons.get(widget_id))

    async def notify_expand(
        self,
        trigger: str,
        expanded_rect: Rect | None = None,
        neighbor_rects: dict[str, Rect] | None = None,
    ) -> dict[str, str]:
        """Register an active Mitosis/expansion and tuck all colliding neighbors."""
        key = normalize_trigger(trigger)
        owner_prefix = key.split(":", 1)[0]
        # A hidden widget is considered NOT displayed and must never force visible widgets into retract mode
        if self._visible_widgets is not None and owner_prefix not in self._visible_widgets:
            return {}

        self._active_triggers.add(key)
        affected: dict[str, str] = {}

        targets: list[tuple[str, str]] = list(COLLISION_RULES.get(key, ()))
        if expanded_rect and neighbor_rects:
            known_ids = {nid for nid, _ in targets}
            for nid, nrect in neighbor_rects.items():
                if nid != owner_prefix and nid not in known_ids and expanded_rect.intersects(nrect):
                    targets.append((nid, "mini_tucked"))

        for neighbor_id, tuck_mode in targets:
            if self._visible_widgets is not None and neighbor_id not in self._visible_widgets:
                continue
            was_tucked = bool(self._tuck_reasons[neighbor_id])
            if not was_tucked:
                self._saved_mode[neighbor_id] = self.get_widget_mode(neighbor_id)
            self._tuck_reasons[neighbor_id].add(key)
            self._widget_modes[neighbor_id] = tuck_mode
            affected[neighbor_id] = tuck_mode
            if self._ipc is not None:
                await self._ipc.push_layout_cmd(
                    neighbor_id, mode=tuck_mode, reason=f"collision_with:{key}"
                )

        return affected

    async def notify_collapse(self, trigger: str) -> dict[str, str]:
        """Release a Mitosis/expansion and restore neighbors if no other trigger holds them."""
        key = normalize_trigger(trigger)
        self._active_triggers.discard(key)
        restored: dict[str, str] = {}

        for neighbor_id, reasons in list(self._tuck_reasons.items()):
            if key in reasons:
                reasons.discard(key)
                if not reasons:
                    prev_mode = self._saved_mode.pop(neighbor_id, "expanded")
                    self._widget_modes[neighbor_id] = prev_mode
                    restored[neighbor_id] = prev_mode
                    if self._ipc is not None:
                        await self._ipc.push_layout_cmd(
                            neighbor_id, mode=prev_mode, reason=f"restored_after:{key}"
                        )
        return restored

    def snapshot(self) -> dict[str, Any]:
        return {
            "active_triggers": sorted(self._active_triggers),
            "tucked_widgets": {k: sorted(v) for k, v in self._tuck_reasons.items() if v},
            "widget_modes": dict(self._widget_modes),
        }

