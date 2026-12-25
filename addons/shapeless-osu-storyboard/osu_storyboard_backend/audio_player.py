"""Sample-smooth local beatmap audio player & drift-free storyboard clock."""
from __future__ import annotations

from collections.abc import Callable
import logging
import math
import os
from pathlib import Path
import time
from typing import Any

logger = logging.getLogger(__name__)

# Mild perceptual taper matching YouTube Music / Chromium loudness on PipeWire QAudioOutput
# (avoids the steep 40 dB double-attenuation that made beatmaps much quieter than YTM).
_VOLUME_EXPONENT = 1.35


def perceptual_gain(volume: float) -> float:
    v = max(0.0, min(1.0, float(volume)))
    if v <= 0.0:
        return 0.0
    if v >= 1.0:
        return 1.0
    return math.pow(v, _VOLUME_EXPONENT)


class StoryboardClock:
    """High-precision monotonic clock that phase-locks smoothly to either local audio or MPRIS."""

    def __init__(self) -> None:
        self._playing: bool = False
        self._anchor_pos_ms: float = 0.0
        self._anchor_mono: float = time.monotonic()
        self._offset_ms: float = 0.0
        self._pending_jump_ms: float | None = None
        self._pending_jump_mono: float = 0.0

    @property
    def is_playing(self) -> bool:
        return self._playing

    @property
    def offset_ms(self) -> float:
        return self._offset_ms

    def set_offset_ms(self, offset_ms: float) -> None:
        self._offset_ms = max(-60000.0, min(60000.0, float(offset_ms)))

    def reset(self, pos_ms: float = 0.0, *, playing: bool = False) -> None:
        self._anchor_pos_ms = max(0.0, float(pos_ms))
        self._anchor_mono = time.monotonic()
        self._playing = bool(playing)
        self._pending_jump_ms = None
        self._pending_jump_mono = 0.0

    def set_playing(self, playing: bool) -> None:
        now_pos = self.raw_time_ms()
        self._anchor_pos_ms = now_pos
        self._anchor_mono = time.monotonic()
        self._playing = bool(playing)
        self._pending_jump_ms = None

    def sync_external(
        self,
        reported_pos_ms: float,
        *,
        playing: bool,
        hard_snap_ms: float = 650.0,
        deadband_ms: float = 28.0,
        pull_factor: float = 0.14,
        reject_single_zero_glitch: bool = True,
    ) -> None:
        """Smoothly phase-lock to an external clock (MPRIS / QMediaPlayer) without micro-jitter."""
        now = time.monotonic()
        rep = max(0.0, float(reported_pos_ms))
        est = self.raw_time_ms(now)
        err = rep - est

        if not playing or self._playing != playing:
            self._anchor_pos_ms = rep
            self._anchor_mono = now
            self._playing = bool(playing)
            self._pending_jump_ms = None
            return

        # Guard against single-poll MPRIS glitches (e.g. browser briefly reporting Position=0)
        if reject_single_zero_glitch and rep <= 5.0 and est > 1500.0:
            if (
                self._pending_jump_ms is not None
                and self._pending_jump_ms <= 5.0
                and (now - self._pending_jump_mono) <= 2.5
            ):
                # Confirmed by a second consecutive poll -> genuine restart to 0
                self._anchor_pos_ms = rep
                self._anchor_mono = now
                self._pending_jump_ms = None
            else:
                self._pending_jump_ms = rep
                self._pending_jump_mono = now
            return

        self._pending_jump_ms = None

        if abs(err) >= hard_snap_ms:
            self._anchor_pos_ms = rep
            self._anchor_mono = now
        elif abs(err) > deadband_ms:
            # Gentle phase-lock pull outside deadband avoids 1-second micro-jumps
            self._anchor_pos_ms = max(0.0, est + err * pull_factor)
            self._anchor_mono = now
        self._playing = True

    def raw_time_ms(self, now: float | None = None) -> float:
        if not self._playing:
            return self._anchor_pos_ms
        t = time.monotonic() if now is None else now
        return max(0.0, self._anchor_pos_ms + (t - self._anchor_mono) * 1000.0)

    def storyboard_time_ms(self, now: float | None = None) -> float:
        return self.raw_time_ms(now) + self._offset_ms


class BeatmapAudioPlayer:
    """Plays local osu! beatmap audio via QtMultimedia with headless fallback for tests."""

    def __init__(
        self,
        *,
        on_end_of_media: Callable[[], None] | None = None,
        on_state_changed: Callable[[], None] | None = None,
        headless: bool | None = None,
    ) -> None:
        self._on_end_of_media = on_end_of_media
        self._on_state_changed = on_state_changed
        self.clock = StoryboardClock()

        if headless is None:
            qpa = os.environ.get("QT_QPA_PLATFORM", "").strip().lower()
            headless = qpa in ("offscreen", "minimal")

        self._headless: bool = bool(headless)
        self._player: Any = None
        self._audio_out: Any = None
        self._current_path: Path | None = None
        self._duration_ms: int = 0
        self._user_volume: float = 0.85
        self._duck_gain: float = 1.0
        self._manual_stop: bool = False
        self._manual_pause: bool = False
        self._ended_dispatched: bool = False
        self._last_qplayer_pos: int = -1

        if not self._headless:
            try:
                from PySide6.QtGui import QGuiApplication
                from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer

                if QGuiApplication.instance() is not None:
                    self._qplayer_cls = QMediaPlayer
                    self._audio_out = QAudioOutput()
                    self._player = QMediaPlayer()
                    self._player.setAudioOutput(self._audio_out)
                    self._apply_volume()
                    self._player.mediaStatusChanged.connect(self._handle_media_status)
                    self._player.durationChanged.connect(self._handle_duration)
                    self._player.playbackStateChanged.connect(self._handle_playback_state)
                else:
                    self._headless = True
            except Exception:
                logger.debug("QtMultimedia unavailable; BeatmapAudioPlayer using headless clock", exc_info=True)
                self._headless = True

    def _apply_volume(self) -> None:
        eff = max(0.0, min(1.0, self._user_volume * self._duck_gain))
        if self._audio_out is not None:
            self._audio_out.setVolume(perceptual_gain(eff))

    def _dispatch_end_of_media(self) -> None:
        if self._ended_dispatched or self._manual_stop:
            return
        self._ended_dispatched = True
        self.clock.set_playing(False)
        if self._on_end_of_media:
            self._on_end_of_media()

    def _handle_duration(self, dur_ms: int) -> None:
        if dur_ms > 0:
            self._duration_ms = int(dur_ms)
            if self._on_state_changed:
                self._on_state_changed()

    def _handle_playback_state(self, state: Any) -> None:
        playing = state == self._qplayer_cls.PlaybackState.PlayingState
        stopped = state == self._qplayer_cls.PlaybackState.StoppedState
        pos = int(self._player.position()) if self._player is not None else 0
        self.clock.sync_external(pos, playing=playing, hard_snap_ms=60.0)
        if (
            stopped
            and not self._manual_stop
            and not self._manual_pause
            and self._current_path is not None
            and self.duration_ms > 1500
            and pos >= self.duration_ms - 900
        ):
            self._dispatch_end_of_media()
        if self._on_state_changed:
            self._on_state_changed()

    def _handle_media_status(self, status: Any) -> None:
        if status == self._qplayer_cls.MediaStatus.EndOfMedia:
            self._dispatch_end_of_media()

    def check_ended_watchdog(self) -> bool:
        """Fallback track-end detector for containers that stop without emitting EndOfMedia."""
        if self._ended_dispatched or self._manual_stop or self._manual_pause:
            return False
        if self._current_path is None:
            return False
        dur = self.duration_ms
        if dur <= 1500:
            return False
        pos = self.position_ms()
        if self._player is None:
            if self.clock.is_playing and pos >= dur + 250:
                self._dispatch_end_of_media()
                return True
            return False
        if not self.is_playing and pos >= dur - 800:
            self._dispatch_end_of_media()
            return True
        return False

    @property
    def is_playing(self) -> bool:
        if self._player is not None:
            return self._player.playbackState() == self._qplayer_cls.PlaybackState.PlayingState
        return self.clock.is_playing

    @property
    def playback_status(self) -> str:
        if self._current_path is None:
            return "Stopped"
        if self.is_playing:
            return "Playing"
        return "Paused"

    @property
    def duration_ms(self) -> int:
        if self._player is not None and self._player.duration() > 0:
            return int(self._player.duration())
        return self._duration_ms

    @property
    def volume(self) -> float:
        return self._user_volume

    def position_ms(self) -> int:
        if self._player is not None and self.is_playing:
            reported = int(self._player.position())
            if reported != self._last_qplayer_pos:
                self._last_qplayer_pos = reported
                self.clock.sync_external(
                    reported,
                    playing=True,
                    hard_snap_ms=250.0,
                    deadband_ms=20.0,
                    pull_factor=0.18,
                )
            return int(round(self.clock.raw_time_ms()))
        return int(round(self.clock.raw_time_ms()))

    def load_and_play(
        self,
        audio_path: Path | None,
        *,
        start_ms: int = 0,
        fallback_duration_ms: int = 0,
    ) -> None:
        self._manual_stop = True
        self._manual_pause = False
        self._ended_dispatched = False
        self._last_qplayer_pos = -1
        self._current_path = audio_path
        self._duration_ms = max(0, int(fallback_duration_ms))
        self.clock.reset(start_ms, playing=True)

        if self._player is not None and audio_path is not None and audio_path.is_file():
            from PySide6.QtCore import QUrl

            self._player.stop()
            self._manual_stop = False
            self._player.setSource(QUrl.fromLocalFile(str(audio_path)))
            self._apply_volume()
            if start_ms > 0:
                self._player.setPosition(int(start_ms))
            self._player.play()
        else:
            self._manual_stop = False
        if self._on_state_changed:
            self._on_state_changed()

    def play(self) -> None:
        self._manual_stop = False
        self._manual_pause = False
        if self._player is not None:
            self._player.play()
        self.clock.set_playing(True)
        if self._on_state_changed:
            self._on_state_changed()

    def pause(self) -> None:
        self._manual_pause = True
        if self._player is not None:
            self._player.pause()
        self.clock.set_playing(False)
        if self._on_state_changed:
            self._on_state_changed()

    def stop(self) -> None:
        self._manual_stop = True
        self._manual_pause = False
        self._ended_dispatched = False
        if self._player is not None:
            try:
                self._player.stop()
            except RuntimeError:
                pass
        self._current_path = None
        self.clock.reset(0.0, playing=False)
        if self._on_state_changed:
            self._on_state_changed()

    def seek_ms(self, position_ms: int) -> None:
        pos = max(0, int(position_ms))
        if self._duration_ms > 0:
            pos = min(pos, self._duration_ms)
        self._ended_dispatched = False
        was_playing = self.is_playing
        self.clock.reset(pos, playing=was_playing)
        if self._player is not None:
            self._player.setPosition(pos)
        if self._on_state_changed:
            self._on_state_changed()

    def set_volume(self, volume: float) -> None:
        self._user_volume = max(0.0, min(1.0, float(volume)))
        self._apply_volume()

    def set_duck_gain(self, gain: float) -> None:
        self._duck_gain = max(0.0, min(1.0, float(gain)))
        self._apply_volume()

    def close(self) -> None:
        self.stop()
        if self._player is not None:
            try:
                self._player.setAudioOutput(None)
                self._player.deleteLater()
                self._audio_out.deleteLater()
            except Exception:
                pass
            self._player = None
            self._audio_out = None
