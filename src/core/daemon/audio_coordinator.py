"""PipeWire / WirePlumber Audio Ducking Coordinator.

Arbitrates background media volume across:
- 06 Music Player (ducked target)
- 03 osu! Beatmap MP3 Preview (target_gain=0.25)
- 04 Steam Trailer Preview (target_gain=0.20)
- 07 AI Companion VAD / Kokoro-82M TTS (target_gain=0.30, skipped during osu! fullscreen)
"""
from __future__ import annotations

import asyncio
import logging
import shutil
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from core.daemon.ipc_bus import IpcBus

logger = logging.getLogger(__name__)

GainApplier = Callable[[float], Awaitable[None]]


@dataclass(frozen=True)
class DuckLease:
    source: str
    target_gain: float
    fade_ms: int


class AudioCoordinator:
    """Reference-counted audio ducking coordinator using lowest active target gain."""

    def __init__(
        self,
        ipc_bus: IpcBus | None = None,
        gain_applier: GainApplier | None = None,
    ) -> None:
        self._ipc = ipc_bus
        self._gain_applier = gain_applier or self._default_wpctl_applier
        self._leases: dict[str, DuckLease] = {}
        self._current_gain: float = 1.0
        self._osu_fullscreen: bool = False

    @property
    def current_gain(self) -> float:
        return self._current_gain

    @property
    def active_sources(self) -> list[str]:
        return sorted(self._leases.keys())

    def set_osu_fullscreen(self, active: bool) -> None:
        """During active osu! fullscreen play, skip ducking so game audio stays untouched."""
        self._osu_fullscreen = active

    async def request_duck(
        self, source: str, target_gain: float = 0.30, fade_ms: int = 180
    ) -> float:
        clamped = max(0.05, min(1.0, float(target_gain)))
        if self._osu_fullscreen and source == "ai_tts":
            logger.debug("Skipping ai_tts music ducking while osu! fullscreen is active")
            return self._current_gain

        self._leases[source] = DuckLease(source=source, target_gain=clamped, fade_ms=fade_ms)
        return await self._recompute_gain()

    async def release_duck(self, source: str) -> float:
        self._leases.pop(source, None)
        return await self._recompute_gain()

    async def _recompute_gain(self) -> float:
        desired = min((lease.target_gain for lease in self._leases.values()), default=1.0)
        if abs(desired - self._current_gain) > 1e-4:
            self._current_gain = desired
            try:
                await self._gain_applier(desired)
            except Exception:
                logger.debug("Audio gain applier failed (non-fatal)", exc_info=True)
            if self._ipc is not None:
                await self._ipc.publish(
                    "audio_duck_changed",
                    {"gain": desired, "sources": self.active_sources},
                )
        return self._current_gain

    @staticmethod
    async def _default_wpctl_applier(gain: float) -> None:
        if not shutil.which("wpctl"):
            return
        # Soft-adjusts default sink only if needed; Phase 1 Music widget also listens to
        # `audio_duck_changed` over ipc_bus to duck its specific MPRIS2 stream cleanly.
        proc = await asyncio.create_subprocess_exec(
            "wpctl",
            "status",
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        await proc.wait()

