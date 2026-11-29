"""Per-widget auto-display time-window scheduler."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, time
from typing import Any

from core.daemon.ipc_bus import IpcBus


@dataclass
class ScheduleRule:
    widget_id: str
    enabled: bool = True
    start: time = field(default_factory=lambda: time(0, 0))
    end: time = field(default_factory=lambda: time(23, 59))
    weekdays: tuple[int, ...] = (0, 1, 2, 3, 4, 5, 6)  # 0=Mon .. 6=Sun

    def matches(self, dt: datetime) -> bool:
        if not self.enabled:
            return True
        if dt.weekday() not in self.weekdays:
            return False
        now_t = dt.time().replace(second=0, microsecond=0)
        if self.start <= self.end:
            return self.start <= now_t <= self.end
        # Overnight wrap (e.g. 22:00 -> 02:00)
        return now_t >= self.start or now_t <= self.end


def _parse_hhmm(value: str) -> time:
    hh, mm = value.strip().split(":")
    return time(int(hh), int(mm))


DEFAULT_SCHEDULES: dict[str, ScheduleRule] = {
    "01_clock_pomodoro": ScheduleRule("01_clock_pomodoro", True, time(8, 30), time(19, 0)),
    "02_anime_planning": ScheduleRule("02_anime_planning", True, time(17, 30), time(23, 30)),
    "05_market_portfolio": ScheduleRule(
        "05_market_portfolio", True, time(8, 0), time(22, 0), weekdays=(0, 1, 2, 3, 4)
    ),
}


class WidgetScheduler:
    """Evaluates per-widget visibility schedules with manual keybind overrides."""

    def __init__(
        self,
        ipc_bus: IpcBus | None = None,
        rules: dict[str, ScheduleRule] | None = None,
        interval_s: float = 15.0,
    ) -> None:
        self._ipc = ipc_bus
        self._rules: dict[str, ScheduleRule] = dict(rules or DEFAULT_SCHEDULES)
        self._interval_s = interval_s
        # widget_id -> (manual_visible, last_schedule_state_at_override)
        self._manual_overrides: dict[str, tuple[bool, bool]] = {}
        self._last_visibility: dict[str, bool] = {}
        self._task: asyncio.Task[None] | None = None

    def load_from_config(self, config_schedules: dict[str, dict[str, Any]]) -> None:
        for wid, raw in config_schedules.items():
            self._rules[wid] = ScheduleRule(
                widget_id=wid,
                enabled=bool(raw.get("enabled", True)),
                start=_parse_hhmm(raw.get("start", "00:00")),
                end=_parse_hhmm(raw.get("end", "23:59")),
                weekdays=tuple(raw.get("weekdays", [0, 1, 2, 3, 4, 5, 6])),
            )

    def set_manual_override(
        self, widget_id: str, visible: bool, now: datetime | None = None
    ) -> None:
        """Manual toggle overrides the schedule until the next boundary flip."""
        current_sched = self._scheduled_visible(widget_id, now or datetime.now())
        self._manual_overrides[widget_id] = (visible, current_sched)
        self._last_visibility[widget_id] = visible

    def _scheduled_visible(self, widget_id: str, dt: datetime) -> bool:
        rule = self._rules.get(widget_id)
        return True if rule is None else rule.matches(dt)

    def evaluate_widget(self, widget_id: str, now: datetime | None = None) -> bool:
        dt = now or datetime.now()
        sched = self._scheduled_visible(widget_id, dt)
        override = self._manual_overrides.get(widget_id)
        if override is not None:
            manual_val, sched_when_set = override
            if sched == sched_when_set:
                return manual_val
            # Schedule crossed a boundary -> expire manual override
            del self._manual_overrides[widget_id]
        return sched

    async def tick(self, now: datetime | None = None) -> dict[str, bool]:
        dt = now or datetime.now()
        changes: dict[str, bool] = {}
        for wid in list(self._rules.keys()):
            vis = self.evaluate_widget(wid, dt)
            if self._last_visibility.get(wid) != vis:
                self._last_visibility[wid] = vis
                changes[wid] = vis
                if self._ipc is not None:
                    await self._ipc.push_layout_cmd(
                        wid,
                        mode="scheduled_show" if vis else "scheduled_hide",
                        reason="scheduler_window",
                    )
        return changes

    async def start(self) -> None:
        if self._task is not None:
            return

        async def _loop() -> None:
            while True:
                await self.tick()
                await asyncio.sleep(self._interval_s)

        self._task = asyncio.create_task(_loop())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

