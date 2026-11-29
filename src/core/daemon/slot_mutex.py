"""Top-Left 4-widget Mutual Exclusion (Mutex) & 4-dot Pager Controller."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

from core.daemon.ipc_bus import IpcBus

DEFAULT_TOP_LEFT_SLOTS: tuple[str, ...] = (
    "02_anime_planning",
    "03_osu_profile",
    "04_steam_releases",
    "08_mailbox_notifications",
)

# Normalize short aliases (w02 -> 02_anime_planning) so all workers interoperate cleanly.
_ALIAS_MAP: dict[str, str] = {
    "w02": "02_anime_planning",
    "w02_anime_planning": "02_anime_planning",
    "02": "02_anime_planning",
    "02_anime_planning": "02_anime_planning",
    "w03": "03_osu_profile",
    "w03_osu_profile": "03_osu_profile",
    "03": "03_osu_profile",
    "03_osu_profile": "03_osu_profile",
    "w04": "04_steam_releases",
    "w04_steam_library": "04_steam_releases",
    "w04_steam_releases": "04_steam_releases",
    "04": "04_steam_releases",
    "04_steam_releases": "04_steam_releases",
    "w08": "08_mailbox_notifications",
    "w08_mailbox_notifications": "08_mailbox_notifications",
    "08": "08_mailbox_notifications",
    "08_mailbox_notifications": "08_mailbox_notifications",
}


def canonicalize_slot_id(widget_id: str) -> str:
    return _ALIAS_MAP.get(widget_id, widget_id)


@dataclass
class SlotBadge:
    count: int = 0
    urgent: bool = False


class TopLeftSlotMutex:
    """Enforces that strictly ONE of the 4 Top-Left widgets is visible at a time."""

    def __init__(
        self,
        ipc_bus: IpcBus | None = None,
        slots: tuple[str, ...] = DEFAULT_TOP_LEFT_SLOTS,
        default_active: str = "02_anime_planning",
    ) -> None:
        self.slots: tuple[str, ...] = tuple(canonicalize_slot_id(s) for s in slots)
        self._ipc = ipc_bus
        default_norm = canonicalize_slot_id(default_active)
        self._active_slot_id: str = (
            default_norm if default_norm in self.slots else self.slots[0]
        )
        self._badges: dict[str, SlotBadge] = {s: SlotBadge() for s in self.slots}
        self._disabled_slots: set[str] = set()
        self._focus_dnd: bool = False
        self._pinned_by_interaction: bool = False
        self._preempt_return_slot: str | None = None
        self._preempt_task: asyncio.Task[None] | None = None

    @property
    def active_slot_id(self) -> str:
        return self._active_slot_id

    @property
    def enabled_slots(self) -> tuple[str, ...]:
        return tuple(s for s in self.slots if s not in self._disabled_slots)

    def set_disabled_slots(self, disabled: set[str] | list[str] | tuple[str, ...]) -> None:
        """Disable specific Top-Left slots so pager cycling skips them cleanly."""
        self._disabled_slots = {
            canonicalize_slot_id(s) for s in disabled if canonicalize_slot_id(s) in self.slots
        }
        if self._active_slot_id in self._disabled_slots:
            enabled = self.enabled_slots
            if enabled:
                self._active_slot_id = enabled[0]

    @property
    def visible_widgets(self) -> list[str]:
        return [self._active_slot_id]

    def set_focus_dnd(self, active: bool) -> None:
        self._focus_dnd = active

    def set_interaction_pin(self, pinned: bool) -> None:
        """Pause preemption revert while user is hovering or clicking the active card."""
        self._pinned_by_interaction = pinned
        if pinned and self._preempt_task and not self._preempt_task.done():
            self._preempt_task.cancel()
            self._preempt_task = None
            self._preempt_return_slot = None

    def set_badge(self, widget_id: str, count: int, urgent: bool = False) -> dict[str, Any]:
        slot = canonicalize_slot_id(widget_id)
        if slot not in self._badges:
            raise ValueError(f"Unknown Top-Left mutex slot: {widget_id}")
        self._badges[slot] = SlotBadge(count=max(0, count), urgent=urgent)
        return self.get_pager_state()

    async def activate(self, widget_id: str, reason: str = "manual") -> str:
        """Activate a specific Top-Left widget, deactivating all other 3."""
        slot = canonicalize_slot_id(widget_id)
        if slot not in self.slots:
            raise ValueError(f"Unknown Top-Left mutex slot: {widget_id}")

        if reason == "manual" and self._preempt_task and not self._preempt_task.done():
            self._preempt_task.cancel()
            self._preempt_task = None
            self._preempt_return_slot = None

        prev = self._active_slot_id
        self._active_slot_id = slot
        await self._emit_change(prev, slot, reason)
        return self._active_slot_id

    async def cycle(self, delta: int = 1) -> str:
        """Cycle forward (+1) or backward (-1) across enabled Top-Left slots."""
        enabled = self.enabled_slots
        if not enabled:
            return self._active_slot_id
        if self._active_slot_id not in enabled:
            return await self.activate(enabled[0], reason="pager_cycle")
        idx = enabled.index(self._active_slot_id)
        next_idx = (idx + delta) % len(enabled)
        return await self.activate(enabled[next_idx], reason="pager_cycle")

    async def preempt_temporarily(
        self, widget_id: str, duration_s: float = 8.0, urgent: bool = False
    ) -> bool:
        """Temporarily flip to a slot (e.g. urgent mail) for ``duration_s`` then revert."""
        slot = canonicalize_slot_id(widget_id)
        if slot not in self.slots:
            raise ValueError(f"Unknown Top-Left mutex slot: {widget_id}")
        if self._focus_dnd and not urgent:
            return False
        if self._pinned_by_interaction:
            return False
        if slot == self._active_slot_id:
            return True

        previous = self._preempt_return_slot or self._active_slot_id
        self._preempt_return_slot = previous
        if self._preempt_task and not self._preempt_task.done():
            self._preempt_task.cancel()

        await self.activate(slot, reason="event_preempt")

        async def _revert() -> None:
            try:
                await asyncio.sleep(duration_s)
                if not self._pinned_by_interaction and self._preempt_return_slot:
                    target = self._preempt_return_slot
                    self._preempt_return_slot = None
                    await self.activate(target, reason="preempt_revert")
            except asyncio.CancelledError:
                pass

        self._preempt_task = asyncio.create_task(_revert())
        return True

    def get_pager_state(self) -> dict[str, Any]:
        """Payload consumed by ``TopLeftSlotPager.qml``."""
        return {
            "active_slot_id": self._active_slot_id,
            "active_index": self.slots.index(self._active_slot_id),
            "slots": [
                {
                    "widget_id": slot,
                    "active": slot == self._active_slot_id,
                    "badge_count": self._badges[slot].count,
                    "has_pulse": (slot != self._active_slot_id) and (self._badges[slot].count > 0),
                    "urgent": self._badges[slot].urgent,
                }
                for slot in self.slots
            ],
        }

    async def _emit_change(self, previous: str, active: str, reason: str) -> None:
        if self._ipc is None:
            return
        await self._ipc.publish(
            "slot_changed",
            {
                "slot_group": "top_left_mutex",
                "previous_slot_id": previous,
                "active_slot_id": active,
                "reason": reason,
                "pager": self.get_pager_state(),
            },
        )
        for slot in self.slots:
            await self._ipc.push_layout_cmd(
                slot,
                mode="visible" if slot == active else "hidden_mutex",
                reason=f"top_left_mutex:{reason}",
            )

