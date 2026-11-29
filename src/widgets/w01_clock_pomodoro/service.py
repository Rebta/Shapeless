"""Backend service and PySide6 QObject bridge for Widget 01 (Clock + Pomodoro)."""
from __future__ import annotations

import asyncio
import contextlib
import logging
import shutil
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QCoreApplication, QObject, QTimer, Property, Signal, Slot

from core.daemon.plugin_api import BaseWidgetService
from widgets.w01_clock_pomodoro.db import PomodoroDatabase

if TYPE_CHECKING:
    from core.daemon.daemon import CoreDaemon

logger = logging.getLogger(__name__)

ChimePlayer = Callable[[str], Awaitable[None] | None]


class PomodoroPhase(str, Enum):
    """States of the Pomodoro state machine."""

    IDLE = "IDLE"
    FOCUS = "FOCUS"
    SHORT_BREAK = "SHORT_BREAK"
    LONG_BREAK = "LONG_BREAK"


_PHASE_LABELS: dict[PomodoroPhase, str] = {
    PomodoroPhase.IDLE: "READY",
    PomodoroPhase.FOCUS: "FOCUS PHASE",
    PomodoroPhase.SHORT_BREAK: "SHORT BREAK",
    PomodoroPhase.LONG_BREAK: "LONG BREAK",
}

_CANDIDATE_CHIME_FILES: tuple[Path, ...] = (
    Path("/usr/share/sounds/freedesktop/stereo/complete.oga"),
    Path("/usr/share/sounds/freedesktop/stereo/bell.oga"),
    Path("/usr/share/sounds/freedesktop/stereo/message.oga"),
)


async def _default_chime_player(_phase: str) -> None:
    """Play a subtle non-blocking PipeWire/Pulse completion chime if available."""
    sound_file = next((p for p in _CANDIDATE_CHIME_FILES if p.exists()), None)
    if sound_file is None:
        return
    player = shutil.which("pw-play") or shutil.which("paplay")
    if not player:
        return
    try:
        proc = await asyncio.create_subprocess_exec(
            player,
            str(sound_file),
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        await asyncio.wait_for(proc.wait(), timeout=2.5)
    except Exception:
        logger.debug("Completion chime playback skipped/failed (non-fatal)", exc_info=True)


class ClockServiceBridge(QObject):
    """PySide6 QObject bridge exposed to ClockWidget.qml as ``ClockService``."""

    clockChanged = Signal()
    pomodoroChanged = Signal()
    tasksChanged = Signal()
    compactModeChanged = Signal()

    def __init__(self, service: "ClockPomodoroService", parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._service = service
        self._hours_minutes: str = "00:00"
        self._seconds_text: str = ":00"
        self._full_time_text: str = "00:00:00"
        self._date_subtitle: str = ""
        self._is_compact: bool = False
        self._clock_timer: QTimer | None = None
        self.refresh_clock()

    def start_rtc_timer(self) -> None:
        """Start the 1s native Qt QTimer synced to system RTC when a Qt app exists."""
        if QCoreApplication.instance() is None:
            return
        if self._clock_timer is None:
            self._clock_timer = QTimer(self)
            self._clock_timer.setInterval(1000)
            self._clock_timer.timeout.connect(self.refresh_clock)
        if not self._clock_timer.isActive():
            self._clock_timer.start()
        self.refresh_clock()

    def stop_rtc_timer(self) -> None:
        if self._clock_timer is not None and self._clock_timer.isActive():
            self._clock_timer.stop()

    @Slot()
    def refresh_clock(self) -> None:
        now = datetime.now().astimezone()
        hm = now.strftime("%H:%M")
        sec = f":{now.strftime('%S')}"
        full = now.strftime("%H:%M:%S")
        subtitle = now.strftime("%a, %d %b %Y").upper()

        if (
            hm != self._hours_minutes
            or sec != self._seconds_text
            or subtitle != self._date_subtitle
        ):
            self._hours_minutes = hm
            self._seconds_text = sec
            self._full_time_text = full
            self._date_subtitle = subtitle
            self.clockChanged.emit()

    # -- Clock properties --------------------------------------------------

    @Property(str, notify=clockChanged)
    def hoursMinutes(self) -> str:  # noqa: N802
        return self._hours_minutes

    @Property(str, notify=clockChanged)
    def secondsText(self) -> str:  # noqa: N802
        return self._seconds_text

    @Property(str, notify=clockChanged)
    def fullTimeText(self) -> str:  # noqa: N802
        return self._full_time_text

    @Property(str, notify=clockChanged)
    def dateSubtitle(self) -> str:  # noqa: N802
        return self._date_subtitle

    # -- Pomodoro properties -----------------------------------------------

    @Property(str, notify=pomodoroChanged)
    def phase(self) -> str:
        return self._service.phase.value

    @Property(str, notify=pomodoroChanged)
    def phaseLabel(self) -> str:  # noqa: N802
        return _PHASE_LABELS[self._service.phase]

    @Property(bool, notify=pomodoroChanged)
    def isRunning(self) -> bool:  # noqa: N802
        return self._service.is_running

    @Property(int, notify=pomodoroChanged)
    def remainingSeconds(self) -> int:  # noqa: N802
        return self._service.remaining_seconds

    @Property(int, notify=pomodoroChanged)
    def totalSeconds(self) -> int:  # noqa: N802
        return self._service.total_seconds

    @Property(str, notify=pomodoroChanged)
    def countdownText(self) -> str:  # noqa: N802
        mins, secs = divmod(max(0, self._service.remaining_seconds), 60)
        return f"{mins:02d}:{secs:02d}"

    @Property(float, notify=pomodoroChanged)
    def progress(self) -> float:
        total = max(1, self._service.total_seconds)
        elapsed = total - max(0, self._service.remaining_seconds)
        return max(0.0, min(1.0, elapsed / float(total)))

    @Property(int, notify=pomodoroChanged)
    def streakCount(self) -> int:  # noqa: N802
        return self._service.streak_count

    @Property(int, notify=pomodoroChanged)
    def currentCycle(self) -> int:  # noqa: N802
        return self._service.current_cycle

    @Property(int, notify=pomodoroChanged)
    def dailyCompletedCount(self) -> int:  # noqa: N802
        return self._service.daily_completed_count

    @Property(int, notify=tasksChanged)
    def dailyTasksCompletedCount(self) -> int:  # noqa: N802
        return self._service.daily_tasks_completed_count

    @Property(str, notify=tasksChanged)
    def activeTaskTitle(self) -> str:  # noqa: N802
        return self._service.active_task_title

    @Property("QVariantList", notify=tasksChanged)
    def tasks(self) -> list[dict[str, Any]]:
        return self._service.get_tasks_dicts()

    @Property(bool, notify=compactModeChanged)
    def isCompact(self) -> bool:  # noqa: N802
        return self._is_compact

    # -- Slots invoked by QML ----------------------------------------------

    def set_compact_internal(self, compact: bool) -> None:
        val = bool(compact)
        if val != self._is_compact:
            self._is_compact = val
            self.compactModeChanged.emit()

    @Slot(bool)
    def setCompactMode(self, compact: bool) -> None:  # noqa: N802
        self.set_compact_internal(compact)

    @Slot()
    def togglePlayPause(self) -> None:  # noqa: N802
        self._service._schedule_or_run(self._service.toggle_play_pause())

    @Slot()
    def resetTimer(self) -> None:  # noqa: N802
        self._service._schedule_or_run(self._service.reset())

    @Slot()
    def skipPhase(self) -> None:  # noqa: N802
        self._service._schedule_or_run(self._service.skip())

    @Slot(str, int)
    def addTask(self, title: str, est_cycles: int = 1) -> None:  # noqa: N802
        clean = title.strip()
        if not clean:
            return
        self._service.create_task(clean, est_cycles=est_cycles)

    @Slot(int)
    def toggleTask(self, task_id: int) -> None:  # noqa: N802
        self._service.toggle_task(task_id)

    @Slot(int)
    def deleteTask(self, task_id: int) -> None:  # noqa: N802
        self._service.delete_task(task_id)


class ClockPomodoroService(BaseWidgetService):
    """Widget 01 service managing RTC clock, Pomodoro state machine, DND IPC, and SQLite tasks."""

    def __init__(
        self,
        widget_id: str,
        daemon: "CoreDaemon",
        *,
        db_path: Path | str | None = None,
        focus_duration_s: int = 25 * 60,
        short_break_duration_s: int = 5 * 60,
        long_break_duration_s: int = 15 * 60,
        cycles_before_long_break: int = 4,
        auto_start_breaks: bool = True,
        chime_player: ChimePlayer | None = None,
    ) -> None:
        super().__init__(widget_id=widget_id, daemon=daemon)
        self.db = PomodoroDatabase(db_path=db_path)
        self.focus_duration_s = max(1, int(focus_duration_s))
        self.short_break_duration_s = max(1, int(short_break_duration_s))
        self.long_break_duration_s = max(1, int(long_break_duration_s))
        self.cycles_before_long_break = max(1, int(cycles_before_long_break))
        self.auto_start_breaks = bool(auto_start_breaks)
        self._chime_player: ChimePlayer = chime_player or _default_chime_player

        self._phase: PomodoroPhase = PomodoroPhase.IDLE
        self._is_running: bool = False
        self._remaining_seconds: int = self.focus_duration_s
        self._total_seconds: int = self.focus_duration_s
        self._streak_count: int = 0
        self._daily_completed_count: int = self.db.get_daily_focus_count()
        self._phase_started_at: str | None = None
        self._completing_phase: bool = False
        self._dnd_active: bool = False

        self._ticker_task: asyncio.Task[None] | None = None
        self._unsub_layout: Callable[[], None] | None = None
        self._pending_tasks: set[asyncio.Task[Any]] = set()
        self.bridge = ClockServiceBridge(self)

    # -- Read-only state accessors -----------------------------------------

    @property
    def phase(self) -> PomodoroPhase:
        return self._phase

    @property
    def is_running(self) -> bool:
        return self._is_running

    @property
    def remaining_seconds(self) -> int:
        return self._remaining_seconds

    @property
    def total_seconds(self) -> int:
        return self._total_seconds

    @property
    def streak_count(self) -> int:
        return self._streak_count

    @property
    def current_cycle(self) -> int:
        if self._phase in (PomodoroPhase.SHORT_BREAK, PomodoroPhase.LONG_BREAK):
            return max(1, min(self.cycles_before_long_break, self._streak_count))
        return min(self.cycles_before_long_break, (self._streak_count % self.cycles_before_long_break) + 1)

    @property
    def daily_completed_count(self) -> int:
        return self._daily_completed_count

    @property
    def daily_tasks_completed_count(self) -> int:
        return self.db.get_daily_completed_tasks_count()

    @property
    def active_task_id(self) -> int | None:
        for task in self.db.list_tasks(include_completed=False):
            return task.id
        return None

    @property
    def active_task_title(self) -> str:
        for task in self.db.list_tasks(include_completed=False):
            return task.title
        return "No active task"

    # -- BaseWidgetService lifecycle ---------------------------------------

    async def start(self) -> None:
        self._daily_completed_count = self.db.get_daily_focus_count()
        self.bridge.start_rtc_timer()
        self._unsub_layout = self.daemon.ipc_bus.subscribe("layout_cmd", self._on_layout_cmd)
        if self._ticker_task is None or self._ticker_task.done():
            self._ticker_task = asyncio.create_task(self._ticker_loop())
        self.bridge.pomodoroChanged.emit()
        self.bridge.tasksChanged.emit()
        await self._push_state()

    async def stop(self) -> None:
        self.bridge.stop_rtc_timer()
        if self._unsub_layout is not None:
            self._unsub_layout()
            self._unsub_layout = None
        if self._ticker_task is not None and not self._ticker_task.done():
            self._ticker_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._ticker_task
            self._ticker_task = None
        for t in list(self._pending_tasks):
            if not t.done():
                t.cancel()
        self._pending_tasks.clear()
        if self._dnd_active:
            await self._set_focus_dnd(False)
        self.db.close()

    def get_qml_context_objects(self) -> dict[str, Any]:
        return {"ClockService": self.bridge}

    # -- IPC & Action Routing ----------------------------------------------

    async def _on_layout_cmd(self, _topic: str, cmd: dict[str, Any]) -> None:
        if cmd.get("widget_id") != self.widget_id:
            return
        mode = str(cmd.get("mode", ""))
        if mode == "mini_tucked":
            self.bridge.set_compact_internal(True)
        elif mode in ("expanded", "visible"):
            self.bridge.set_compact_internal(False)

    async def handle_action(self, action: str, args: dict[str, Any]) -> dict[str, Any]:
        if action == "toggle_play_pause":
            await self.toggle_play_pause()
            return {"ok": True, "state": self.get_state_dict()}
        if action == "start":
            await self.start_focus()
            return {"ok": True, "state": self.get_state_dict()}
        if action == "pause":
            await self.pause()
            return {"ok": True, "state": self.get_state_dict()}
        if action == "reset":
            await self.reset()
            return {"ok": True, "state": self.get_state_dict()}
        if action == "skip":
            await self.skip()
            return {"ok": True, "state": self.get_state_dict()}
        if action == "add_task":
            task = self.create_task(
                title=str(args.get("title", "")),
                est_cycles=int(args.get("est_cycles", 1)),
            )
            return {"ok": True, "task": task.to_dict()}
        if action == "update_task":
            updated = self.update_task(
                task_id=int(args["task_id"]),
                title=args.get("title"),
                completed=args.get("completed"),
                est_cycles=args.get("est_cycles"),
                done_cycles=args.get("done_cycles"),
            )
            if updated is None:
                return {"ok": False, "error": "task_not_found"}
            return {"ok": True, "task": updated.to_dict()}
        if action == "toggle_task":
            updated = self.toggle_task(int(args["task_id"]))
            if updated is None:
                return {"ok": False, "error": "task_not_found"}
            return {"ok": True, "task": updated.to_dict()}
        if action == "delete_task":
            deleted = self.delete_task(int(args["task_id"]))
            return {"ok": deleted, "deleted": deleted}
        if action == "list_tasks":
            return {"ok": True, "tasks": self.get_tasks_dicts()}
        if action == "get_state":
            return {"ok": True, "state": self.get_state_dict()}
        return await super().handle_action(action, args)

    # -- Pomodoro State Machine --------------------------------------------

    async def start_focus(self) -> None:
        """Enter or resume the FOCUS phase and assert ``focus_dnd`` active=True."""
        if self._phase == PomodoroPhase.IDLE:
            self._phase = PomodoroPhase.FOCUS
            self._total_seconds = self.focus_duration_s
            self._remaining_seconds = self.focus_duration_s
            self._phase_started_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        elif self._phase in (PomodoroPhase.SHORT_BREAK, PomodoroPhase.LONG_BREAK):
            # Starting focus explicitly from a paused/active break begins a fresh FOCUS cycle
            self._phase = PomodoroPhase.FOCUS
            self._total_seconds = self.focus_duration_s
            self._remaining_seconds = self.focus_duration_s
            self._phase_started_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        self._is_running = True
        await self._set_focus_dnd(True)
        self.bridge.pomodoroChanged.emit()
        await self._push_state()

    async def pause(self) -> None:
        """Pause the active countdown; clears ``focus_dnd`` while paused."""
        if not self._is_running:
            return
        self._is_running = False
        if self._phase == PomodoroPhase.FOCUS:
            await self._set_focus_dnd(False)
        self.bridge.pomodoroChanged.emit()
        await self._push_state()

    async def toggle_play_pause(self) -> None:
        if self._is_running:
            await self.pause()
        elif self._phase in (PomodoroPhase.SHORT_BREAK, PomodoroPhase.LONG_BREAK):
            self._is_running = True
            self.bridge.pomodoroChanged.emit()
            await self._push_state()
        else:
            await self.start_focus()

    async def reset(self) -> None:
        """Reset back to IDLE and clear ``focus_dnd``."""
        self._phase = PomodoroPhase.IDLE
        self._is_running = False
        self._total_seconds = self.focus_duration_s
        self._remaining_seconds = self.focus_duration_s
        self._phase_started_at = None
        await self._set_focus_dnd(False)
        self.bridge.pomodoroChanged.emit()
        await self._push_state()

    async def skip(self) -> None:
        """Skip the current phase and transition cleanly to the next state."""
        if self._phase == PomodoroPhase.IDLE:
            await self.start_focus()
            return
        if self._phase == PomodoroPhase.FOCUS:
            await self._set_focus_dnd(False)
            next_phase = (
                PomodoroPhase.LONG_BREAK
                if (self._streak_count + 1) >= self.cycles_before_long_break
                else PomodoroPhase.SHORT_BREAK
            )
            dur = (
                self.long_break_duration_s
                if next_phase == PomodoroPhase.LONG_BREAK
                else self.short_break_duration_s
            )
            self._phase = next_phase
            self._total_seconds = dur
            self._remaining_seconds = dur
            self._is_running = self.auto_start_breaks
            self._phase_started_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        else:
            # Leaving SHORT_BREAK or LONG_BREAK
            if self._phase == PomodoroPhase.LONG_BREAK:
                self._streak_count = 0
            self._phase = PomodoroPhase.IDLE
            self._total_seconds = self.focus_duration_s
            self._remaining_seconds = self.focus_duration_s
            self._is_running = False
            self._phase_started_at = None
        self.bridge.pomodoroChanged.emit()
        await self._push_state()

    async def tick(self, seconds: int = 1) -> None:
        """Advance the active Pomodoro timer by ``seconds`` (deterministic for tests)."""
        self.bridge.refresh_clock()
        if not self._is_running or self._phase == PomodoroPhase.IDLE or self._completing_phase:
            return
        self._remaining_seconds = max(0, self._remaining_seconds - max(1, int(seconds)))
        if self._remaining_seconds == 0:
            await self._complete_current_phase()
        else:
            self.bridge.pomodoroChanged.emit()

    async def _complete_current_phase(self) -> None:
        if self._completing_phase:
            return
        self._completing_phase = True
        try:
            ended_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
            started_at = self._phase_started_at or ended_at
            finished_phase = self._phase

            if finished_phase == PomodoroPhase.FOCUS:
                active_tid = self.active_task_id
                self.db.record_session(
                    phase=PomodoroPhase.FOCUS.value,
                    duration_sec=self._total_seconds,
                    completed=True,
                    task_id=active_tid,
                    started_at=started_at,
                    ended_at=ended_at,
                )
                if active_tid is not None:
                    self.db.increment_task_done_cycles(active_tid, delta=1)
                    self.bridge.tasksChanged.emit()

                self._streak_count += 1
                self._daily_completed_count = self.db.get_daily_focus_count()
                if self._streak_count >= self.cycles_before_long_break:
                    self._phase = PomodoroPhase.LONG_BREAK
                    self._total_seconds = self.long_break_duration_s
                    self._remaining_seconds = self.long_break_duration_s
                else:
                    self._phase = PomodoroPhase.SHORT_BREAK
                    self._total_seconds = self.short_break_duration_s
                    self._remaining_seconds = self.short_break_duration_s
                self._is_running = self.auto_start_breaks
                self._phase_started_at = ended_at
                await self._set_focus_dnd(False)
                await self._play_completion_chime(finished_phase.value)

            elif finished_phase in (PomodoroPhase.SHORT_BREAK, PomodoroPhase.LONG_BREAK):
                self.db.record_session(
                    phase=finished_phase.value,
                    duration_sec=self._total_seconds,
                    completed=True,
                    task_id=None,
                    started_at=started_at,
                    ended_at=ended_at,
                )
                if finished_phase == PomodoroPhase.LONG_BREAK:
                    self._streak_count = 0
                self._phase = PomodoroPhase.IDLE
                self._total_seconds = self.focus_duration_s
                self._remaining_seconds = self.focus_duration_s
                self._is_running = False
                self._phase_started_at = None
                await self._play_completion_chime(finished_phase.value)

            self.bridge.pomodoroChanged.emit()
            await self._push_state()
        finally:
            self._completing_phase = False

    async def _ticker_loop(self) -> None:
        try:
            while True:
                await asyncio.sleep(1.0)
                await self.tick(1)
        except asyncio.CancelledError:
            raise

    async def _set_focus_dnd(self, active: bool) -> None:
        desired = bool(active)
        if desired == self._dnd_active:
            return
        self._dnd_active = desired
        await self.daemon.ipc_bus.publish(
            "focus_dnd",
            {
                "event": "focus_dnd",
                "active": desired,
                "phase": self._phase.value,
                "source": self.widget_id,
            },
        )

    async def _play_completion_chime(self, finished_phase: str) -> None:
        await self.daemon.audio_coordinator.request_duck(
            "pomodoro_chime", target_gain=0.55, fade_ms=120
        )
        try:
            res = self._chime_player(finished_phase)
            if asyncio.iscoroutine(res) or isinstance(res, Awaitable):
                await res
        except Exception:
            logger.debug("Chime player raised non-fatal error", exc_info=True)
        finally:
            await self.daemon.audio_coordinator.release_duck("pomodoro_chime")

    async def _push_state(self) -> None:
        await self.daemon.ipc_bus.push_state_update(self.widget_id, self.get_state_dict())

    def get_state_dict(self) -> dict[str, Any]:
        return {
            "phase": self._phase.value,
            "is_running": self._is_running,
            "remaining_seconds": self._remaining_seconds,
            "total_seconds": self._total_seconds,
            "streak_count": self._streak_count,
            "current_cycle": self.current_cycle,
            "daily_completed_count": self._daily_completed_count,
            "daily_tasks_completed_count": self.daily_tasks_completed_count,
            "focus_dnd": self._dnd_active,
            "active_task_title": self.active_task_title,
        }

    # -- Task CRUD proxies -------------------------------------------------

    def create_task(self, title: str, est_cycles: int = 1) -> Any:
        task = self.db.create_task(title=title, est_cycles=est_cycles)
        self.bridge.tasksChanged.emit()
        self._schedule_or_run(self._push_state())
        return task

    def update_task(
        self,
        task_id: int,
        *,
        title: str | None = None,
        completed: bool | None = None,
        est_cycles: int | None = None,
        done_cycles: int | None = None,
    ) -> Any:
        task = self.db.update_task(
            task_id,
            title=title,
            completed=completed,
            est_cycles=est_cycles,
            done_cycles=done_cycles,
        )
        self.bridge.tasksChanged.emit()
        self._schedule_or_run(self._push_state())
        return task

    def toggle_task(self, task_id: int) -> Any:
        task = self.db.toggle_task_completed(task_id)
        self.bridge.tasksChanged.emit()
        self._schedule_or_run(self._push_state())
        return task

    def delete_task(self, task_id: int) -> bool:
        deleted = self.db.delete_task(task_id)
        if deleted:
            self.bridge.tasksChanged.emit()
            self._schedule_or_run(self._push_state())
        return deleted

    def get_tasks_dicts(self) -> list[dict[str, Any]]:
        return [t.to_dict() for t in self.db.list_tasks()]

    def _schedule_or_run(self, coro: Awaitable[Any]) -> None:
        try:
            loop = asyncio.get_running_loop()
            task = loop.create_task(coro)  # type: ignore[arg-type]
            self._pending_tasks.add(task)
            task.add_done_callback(self._pending_tasks.discard)
        except RuntimeError:
            # No running event loop (e.g. synchronous Qt-only unit test); close unused coroutine.
            if asyncio.iscoroutine(coro):
                coro.close()
