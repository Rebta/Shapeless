"""Beatmap MP3 audio preview controller with AudioCoordinator duck/release."""
from __future__ import annotations

import asyncio
import logging
import math
from collections.abc import Callable
from typing import Any, Protocol

from core.daemon.audio_coordinator import AudioCoordinator

logger = logging.getLogger(__name__)

OSU_PREVIEW_SOURCE = "osu_preview"
OSU_PREVIEW_DUCK_GAIN = 0.25
OSU_PREVIEW_URL_TEMPLATE = "https://b.ppy.sh/preview/{beatmapset_id}.mp3"
DEFAULT_PREVIEW_VOLUME = 0.45
_LOG_VOLUME_DYNAMIC_RANGE_DB = 40.0
_LOG_VOLUME_BASE = 10.0 ** (_LOG_VOLUME_DYNAMIC_RANGE_DB / 20.0)  # 100.0 for 40 dB


def clamp_volume(volume: float, default: float = DEFAULT_PREVIEW_VOLUME) -> float:
    try:
        val = float(volume)
    except (TypeError, ValueError):
        return default
    if val != val:
        return default
    return max(0.0, min(1.0, val))


def perceptual_to_linear_volume(slider_pos: float) -> float:
    """Convert a 0..1 perceptual volume slider position to linear audio gain (40 dB log taper)."""
    p = clamp_volume(slider_pos, default=0.0)
    if p <= 0.0:
        return 0.0
    if p >= 1.0:
        return 1.0
    return (math.pow(_LOG_VOLUME_BASE, p) - 1.0) / (_LOG_VOLUME_BASE - 1.0)


def linear_to_perceptual_volume(linear_gain: float) -> float:
    """Inverse of ``perceptual_to_linear_volume`` mapping linear gain 0..1 to slider position."""
    g = clamp_volume(linear_gain, default=0.0)
    if g <= 0.0:
        return 0.0
    if g >= 1.0:
        return 1.0
    return math.log(1.0 + g * (_LOG_VOLUME_BASE - 1.0)) / math.log(_LOG_VOLUME_BASE)


def build_preview_url(beatmapset_id: int) -> str:
    return OSU_PREVIEW_URL_TEMPLATE.format(beatmapset_id=int(beatmapset_id))


class PreviewBackend(Protocol):
    def set_volume(self, volume: float) -> None: ...
    def play_url(self, url: str) -> None: ...
    def stop(self) -> None: ...
    def is_playing(self) -> bool: ...
    def close(self) -> None: ...


class HeadlessPreviewBackend:
    """Deterministic in-memory preview backend for headless environments & tests."""

    def __init__(self) -> None:
        self.current_url: str = ""
        self.volume: float = DEFAULT_PREVIEW_VOLUME
        self.linear_gain: float = perceptual_to_linear_volume(DEFAULT_PREVIEW_VOLUME)
        self.playing: bool = False

    def set_volume(self, volume: float) -> None:
        self.volume = clamp_volume(volume)
        self.linear_gain = perceptual_to_linear_volume(self.volume)

    def play_url(self, url: str) -> None:
        self.current_url = url
        self.playing = True

    def stop(self) -> None:
        self.playing = False

    def is_playing(self) -> bool:
        return self.playing

    def close(self) -> None:
        self.playing = False
        self.current_url = ""


class QtPreviewBackend:
    """QtMultimedia QMediaPlayer + QAudioOutput streaming preview backend."""

    def __init__(self, on_end_of_media: Callable[[], None] | None = None) -> None:
        from PySide6.QtCore import QUrl
        from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer

        self._qurl_cls = QUrl
        self._player_cls = QMediaPlayer
        self._audio_output = QAudioOutput()
        self._audio_output.setVolume(perceptual_to_linear_volume(DEFAULT_PREVIEW_VOLUME))
        self._player = QMediaPlayer()
        self._player.setAudioOutput(self._audio_output)
        self._on_end_of_media = on_end_of_media
        self._player.mediaStatusChanged.connect(self._handle_media_status)

    def _handle_media_status(self, status: Any) -> None:
        if status == self._player_cls.MediaStatus.EndOfMedia and self._on_end_of_media is not None:
            self._on_end_of_media()

    def set_volume(self, volume: float) -> None:
        self._audio_output.setVolume(perceptual_to_linear_volume(clamp_volume(volume)))

    def play_url(self, url: str) -> None:
        self._player.setSource(self._qurl_cls(url))
        self._player.play()

    def stop(self) -> None:
        try:
            self._player.stop()
        except RuntimeError:
            pass

    def is_playing(self) -> bool:
        return self._player.playbackState() == self._player_cls.PlaybackState.PlayingState

    def close(self) -> None:
        try:
            self._player.stop()
            self._player.setAudioOutput(None)
            self._player.deleteLater()
            self._audio_output.deleteLater()
        except Exception:
            pass


def _create_default_backend(on_end_of_media: Callable[[], None] | None = None) -> PreviewBackend:
    try:
        from PySide6.QtGui import QGuiApplication

        if QGuiApplication.instance() is None:
            return HeadlessPreviewBackend()
        return QtPreviewBackend(on_end_of_media=on_end_of_media)
    except Exception:
        logger.debug("QtMultimedia unavailable; using headless preview backend", exc_info=True)
        return HeadlessPreviewBackend()


class BeatmapPreviewPlayer:
    """Coordinates beatmap MP3 preview playback with AudioCoordinator ducking."""

    def __init__(
        self,
        audio_coordinator: AudioCoordinator,
        backend: PreviewBackend | None = None,
        use_headless: bool = False,
        on_state_changed: Callable[[int, bool], None] | None = None,
        initial_volume: float = DEFAULT_PREVIEW_VOLUME,
    ) -> None:
        self._audio = audio_coordinator
        self._on_state_changed = on_state_changed
        self._backend: PreviewBackend = (
            backend
            if backend is not None
            else (
                HeadlessPreviewBackend()
                if use_headless
                else _create_default_backend(on_end_of_media=self._on_media_finished)
            )
        )
        self._current_beatmapset_id: int = 0
        self._is_playing: bool = False
        self._duck_active: bool = False
        self._volume: float = clamp_volume(initial_volume)
        self._backend.set_volume(self._volume)

    @property
    def volume(self) -> float:
        return self._volume

    @property
    def current_beatmapset_id(self) -> int:
        return self._current_beatmapset_id

    @property
    def is_playing(self) -> bool:
        return self._is_playing

    @property
    def backend(self) -> PreviewBackend:
        return self._backend

    def set_volume(self, volume: float) -> None:
        self._volume = clamp_volume(volume, default=self._volume)
        self._backend.set_volume(self._volume)

    def _emit_state(self) -> None:
        if self._on_state_changed is not None:
            self._on_state_changed(self._current_beatmapset_id, self._is_playing)

    def _on_media_finished(self) -> None:
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(self.stop())
        except RuntimeError:
            self._is_playing = False
            self._current_beatmapset_id = 0
            self._emit_state()

    async def play(self, beatmapset_id: int) -> bool:
        """Start streaming beatmap MP3 preview and duck background media."""
        bset_id = int(beatmapset_id)
        if bset_id <= 0:
            await self.stop()
            return False

        url = build_preview_url(bset_id)
        if self._is_playing and self._current_beatmapset_id != bset_id:
            self._backend.stop()

        await self._audio.request_duck(OSU_PREVIEW_SOURCE, OSU_PREVIEW_DUCK_GAIN)
        self._duck_active = True
        self._current_beatmapset_id = bset_id
        self._is_playing = True
        self._backend.set_volume(self._volume)
        self._backend.play_url(url)
        self._emit_state()
        return True

    async def toggle(self, beatmapset_id: int) -> bool:
        """Toggle preview playback for a beatmapset_id; returns True if now playing."""
        bset_id = int(beatmapset_id)
        if self._is_playing and self._current_beatmapset_id == bset_id:
            await self.stop()
            return False
        return await self.play(bset_id)

    async def stop(self) -> None:
        """Stop playback immediately and release audio_coordinator duck lease."""
        had_state = self._is_playing or self._current_beatmapset_id != 0
        self._backend.stop()
        self._is_playing = False
        self._current_beatmapset_id = 0
        if self._duck_active:
            self._duck_active = False
            await self._audio.release_duck(OSU_PREVIEW_SOURCE)
        if had_state:
            self._emit_state()

    async def on_hover_exit(self) -> None:
        """Immediately stop preview and release duck when hovering out of W1/W2."""
        await self.stop()

    def close(self) -> None:
        self._backend.close()
