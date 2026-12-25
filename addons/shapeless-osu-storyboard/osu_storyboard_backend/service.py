"""Shapeless osu! Storyboard Wallpaper Addon — Core Daemon Service & QML Bridge."""
from __future__ import annotations

import asyncio
from collections import OrderedDict
from collections.abc import Callable
import contextlib
import logging
import os
from pathlib import Path
import shutil
import subprocess
import time
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import Property, QObject, Signal, Slot

from core.daemon.plugin_api import BaseWidgetService

from osu_storyboard_backend.audio_player import BeatmapAudioPlayer, StoryboardClock
from osu_storyboard_backend.library import BeatmapLibrary, StoryboardEntry, match_track_to_storyboard
from osu_storyboard_backend.media_interceptor import (
    ALLOWED_SOURCES,
    SOURCE_LABELS,
    MediaSnapshot,
    snapshot_from_music_service,
)
from osu_storyboard_backend.mpris_exporter import (
    STORYBOARD_MPRIS_BUS_NAME,
    ExportedTrackMetadata,
    StoryboardMprisExporter,
)
from osu_storyboard_backend.storyboard_parser import ParsedStoryboard
from osu_storyboard_backend.wallpaper_renderer import (
    RENDER_SCALES,
    create_wallpaper_renderer,
    format_render_scale_label,
    normalize_render_scale,
)
from osu_storyboard_backend.ytm_video_stream import (
    YtmVideoStreamDecoder,
    has_ytdlp_available,
    map_height_to_yt_quality,
    resolve_ytdlp_video_url,
)

if TYPE_CHECKING:
    from core.daemon.daemon import CoreDaemon

logger = logging.getLogger(__name__)

WIDGET_ID = "ext_osu_storyboard"
CONFIG_SECTION = "osu_storyboard"
_OFFSET_MIN_MS = -60000
_OFFSET_MAX_MS = 60000


def _format_ms(ms: int) -> str:
    s = max(0, int(ms) // 1000)
    m, sec = divmod(s, 60)
    return f"{m:02d}:{sec:02d}"


class StoryboardBridge(QObject):
    """PySide6 QObject bridge exposed to QML as ``StoryboardService``."""

    stateChanged = Signal()
    libraryChanged = Signal()
    settingsChanged = Signal()
    progressChanged = Signal()

    def __init__(self, svc: "OsuStoryboardService", parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._svc = svc

    # -- Master & Mode Properties -----------------------------------------
    @Property(bool, notify=settingsChanged)
    def enabled(self) -> bool:
        return self._svc.enabled

    @Property(str, notify=settingsChanged)
    def playbackMode(self) -> str:  # noqa: N802
        return self._svc.playback_mode  # "intercept" | "sync" | "manual"

    @Property(bool, notify=settingsChanged)
    def allowYoutubeMusic(self) -> bool:  # noqa: N802
        return self._svc.source_filters["youtube_music"]

    @Property(bool, notify=settingsChanged)
    def allowSpotify(self) -> bool:  # noqa: N802
        return self._svc.source_filters["spotify"]

    @Property(bool, notify=settingsChanged)
    def allowDeezer(self) -> bool:  # noqa: N802
        return self._svc.source_filters["deezer"]

    @Property(bool, notify=settingsChanged)
    def allowVideoOnly(self) -> bool:  # noqa: N802
        return self._svc.allow_video_only

    @Property(bool, notify=settingsChanged)
    def videoEnabled(self) -> bool:  # noqa: N802
        return self._svc.video_enabled

    @Property(bool, notify=settingsChanged)
    def ytmVideoWallpaper(self) -> bool:  # noqa: N802
        return self._svc.ytm_video_wallpaper

    @Property(str, notify=settingsChanged)
    def targetVideoResolutionLabel(self) -> str:  # noqa: N802
        return self._svc.target_video_resolution_label

    @Property(bool, notify=settingsChanged)
    def autoAdvancePlaylist(self) -> bool:  # noqa: N802
        return self._svc.auto_advance_playlist

    @Property(bool, notify=settingsChanged)
    def hideOnFullscreen(self) -> bool:  # noqa: N802
        return self._svc.hide_on_fullscreen

    @Property(bool, notify=settingsChanged)
    def pauseOnOccluded(self) -> bool:  # noqa: N802
        return self._svc.pause_on_occluded

    @Property(int, notify=settingsChanged)
    def fpsDivisor(self) -> int:  # noqa: N802
        return self._svc.fps_divisor

    @Property(str, notify=settingsChanged)
    def fpsLabel(self) -> str:  # noqa: N802
        return self._svc.fps_label

    @Property(float, notify=settingsChanged)
    def renderScale(self) -> float:  # noqa: N802
        return self._svc.render_scale

    @Property(str, notify=settingsChanged)
    def renderScaleLabel(self) -> str:  # noqa: N802
        return format_render_scale_label(self._svc.render_scale)

    @Property(bool, notify=settingsChanged)
    def useAtlas(self) -> bool:  # noqa: N802
        return self._svc.use_atlas

    @Property(bool, notify=settingsChanged)
    def useScissor(self) -> bool:  # noqa: N802
        return self._svc.use_scissor

    @Property(str, notify=settingsChanged)
    def layerMode(self) -> str:  # noqa: N802
        return self._svc.layer_mode  # "bottom" | "background"

    @Property(str, notify=settingsChanged)
    def screenMode(self) -> str:  # noqa: N802
        return self._svc.screen_mode

    @Property(str, notify=settingsChanged)
    def activeScreenLabel(self) -> str:  # noqa: N802
        return self._svc.active_screen_label

    @Property(float, notify=settingsChanged)
    def dimAmount(self) -> float:  # noqa: N802
        return self._svc.dim_amount

    @Property(int, notify=settingsChanged)
    def syncOffsetMs(self) -> int:  # noqa: N802
        return int(round(self._svc.current_sync_offset_ms))

    # -- Active Playback & Interception State -----------------------------
    @Property(bool, notify=stateChanged)
    def isActive(self) -> bool:  # noqa: N802
        return self._svc.active_entry is not None or self._svc.is_ytm_video_active

    @Property(bool, notify=stateChanged)
    def isYtmVideoActive(self) -> bool:  # noqa: N802
        return self._svc.is_ytm_video_active

    @Property(bool, notify=stateChanged)
    def isPlaying(self) -> bool:  # noqa: N802
        return self._svc.is_playing

    @Property(bool, notify=stateChanged)
    def isIntercepting(self) -> bool:  # noqa: N802
        return self._svc.is_intercepting

    @Property(str, notify=stateChanged)
    def activeStateBadge(self) -> str:  # noqa: N802
        return self._svc.active_state_badge

    @Property(str, notify=stateChanged)
    def activeTitle(self) -> str:  # noqa: N802
        e = self._svc.active_entry
        if e is not None:
            return e.display_title
        if self._svc.is_ytm_video_active:
            return self._svc.active_ytm_video_title or "YouTube Music Video"
        return "No Storyboard Active"

    @Property(str, notify=stateChanged)
    def activeArtist(self) -> str:  # noqa: N802
        e = self._svc.active_entry
        if e is not None:
            return e.display_artist
        if self._svc.is_ytm_video_active:
            art = self._svc.active_ytm_video_artist or "YouTube Music"
            return f"{art}  |  YTM Video ({self._svc.target_video_resolution_label})"
        return "Play a song on YTM / Spotify / Deezer or pick below"

    @Property(str, notify=stateChanged)
    def activeSource(self) -> str:  # noqa: N802
        e = self._svc.active_entry
        if e is not None:
            return e.source
        return "youtube_music" if self._svc.is_ytm_video_active else ""

    @Property(str, notify=stateChanged)
    def activeEntryId(self) -> str:  # noqa: N802
        e = self._svc.active_entry
        return e.entry_id if e is not None else ""

    @Property(str, notify=stateChanged)
    def activeBackgroundUrl(self) -> str:  # noqa: N802
        e = self._svc.active_entry
        if e is not None and e.background_path is not None and e.background_path.is_file():
            return e.background_path.as_uri()
        if self._svc.is_ytm_video_active:
            return self._svc.active_ytm_video_art_url
        return ""

    @Property(int, notify=stateChanged)
    def activeSpriteCount(self) -> int:  # noqa: N802
        sb = self._svc.active_storyboard
        return len(sb.sprites) if sb is not None else 0

    @Property(str, notify=stateChanged)
    def interceptedSourceLabel(self) -> str:  # noqa: N802
        return SOURCE_LABELS.get(self._svc.intercepted_source, "")

    @Property(str, notify=stateChanged)
    def detectedMediaSummary(self) -> str:  # noqa: N802
        return self._svc.detected_media_summary

    @Property(bool, notify=stateChanged)
    def canLinkCurrentMedia(self) -> bool:  # noqa: N802
        return self._svc.current_linkable_snapshot() is not None

    @Property(str, notify=stateChanged)
    def currentMediaTrackKey(self) -> str:  # noqa: N802
        snap = self._svc.current_linkable_snapshot()
        return snap.track_key if snap is not None else ""

    @Property(str, notify=stateChanged)
    def currentMediaLabel(self) -> str:  # noqa: N802
        return self._svc.current_media_label

    @Property(str, notify=stateChanged)
    def currentMediaLinkedEntryId(self) -> str:  # noqa: N802
        return self._svc.current_media_linked_entry_id

    @Property(str, notify=stateChanged)
    def statusMessage(self) -> str:  # noqa: N802
        return self._svc.status_message

    @Property(float, notify=progressChanged)
    def progress(self) -> float:
        dur = self._svc.active_duration_ms
        if dur <= 0:
            return 0.0
        return max(0.0, min(1.0, self._svc.current_position_ms() / float(dur)))

    @Property(str, notify=progressChanged)
    def elapsedText(self) -> str:  # noqa: N802
        return _format_ms(self._svc.current_position_ms())

    @Property(str, notify=progressChanged)
    def totalText(self) -> str:  # noqa: N802
        return _format_ms(self._svc.active_duration_ms)

    # -- Library Properties -----------------------------------------------
    @Property(str, notify=libraryChanged)
    def customFolderPath(self) -> str:  # noqa: N802
        return str(self._svc.library.custom_folder)

    @Property(str, notify=libraryChanged)
    def lazerStatus(self) -> str:  # noqa: N802
        return self._svc.library.lazer_status

    @Property(bool, notify=libraryChanged)
    def isScanning(self) -> bool:  # noqa: N802
        return self._svc.is_scanning

    @Property(int, notify=libraryChanged)
    def totalBeatmapCount(self) -> int:  # noqa: N802
        return len(self._svc.library.entries)

    @Property(int, notify=libraryChanged)
    def storyboardCount(self) -> int:  # noqa: N802
        return sum(1 for e in self._svc.library.entries if e.has_storyboard)

    @Property(str, notify=libraryChanged)
    def searchQuery(self) -> str:  # noqa: N802
        return self._svc.search_query

    @Property("QVariantList", notify=libraryChanged)
    def filteredBeatmaps(self) -> list[dict[str, Any]]:  # noqa: N802
        return self._svc.get_filtered_ui_entries()

    # -- QML Slots --------------------------------------------------------
    @Slot(bool)
    def setEnabled(self, value: bool) -> None:  # noqa: N802
        self._svc.schedule(self._svc.set_enabled(bool(value)))

    @Slot(str)
    def setPlaybackMode(self, mode: str) -> None:  # noqa: N802
        self._svc.schedule(self._svc.set_playback_mode(str(mode)))

    @Slot(str, bool)
    def setSourceAllowed(self, source: str, allowed: bool) -> None:  # noqa: N802
        self._svc.set_source_allowed(str(source), bool(allowed))

    @Slot(str)
    def setLayerMode(self, mode: str) -> None:  # noqa: N802
        self._svc.set_layer_mode(str(mode))

    @Slot()
    def cycleScreenMode(self) -> None:  # noqa: N802
        self._svc.cycle_screen_mode()

    @Slot(str)
    def setScreenMode(self, mode: str) -> None:  # noqa: N802
        self._svc.set_screen_mode(str(mode))

    @Slot()
    def cycleFpsDivisor(self) -> None:  # noqa: N802
        self._svc.cycle_fps_divisor()

    @Slot(int)
    def setFpsDivisor(self, divisor: int) -> None:  # noqa: N802
        self._svc.set_fps_divisor(int(divisor))

    @Slot()
    def cycleRenderScale(self) -> None:  # noqa: N802
        self._svc.cycle_render_scale()

    @Slot()
    def toggleRenderScale(self) -> None:  # noqa: N802
        self._svc.cycle_render_scale()

    @Slot(float)
    def setRenderScale(self, scale: float) -> None:  # noqa: N802
        self._svc.set_render_scale(float(scale))

    @Slot(bool)
    def setUseAtlas(self, enabled: bool) -> None:  # noqa: N802
        self._svc.set_use_atlas(bool(enabled))

    @Slot(bool)
    def setUseScissor(self, enabled: bool) -> None:  # noqa: N802
        self._svc.set_use_scissor(bool(enabled))

    @Slot(bool)
    def setPauseOnOccluded(self, enabled: bool) -> None:  # noqa: N802
        self._svc.set_pause_on_occluded(bool(enabled))

    @Slot(float)
    def setDimAmount(self, dim: float) -> None:  # noqa: N802
        self._svc.set_dim_amount(float(dim))

    @Slot(bool)
    def setVideoEnabled(self, enabled: bool) -> None:  # noqa: N802
        self._svc.set_video_enabled(bool(enabled))

    @Slot(bool)
    def setYtmVideoWallpaper(self, enabled: bool) -> None:  # noqa: N802
        self._svc.schedule(self._svc.set_ytm_video_wallpaper(bool(enabled)))

    @Slot(int)
    def nudgeSyncOffset(self, delta_ms: int) -> None:  # noqa: N802
        self._svc.nudge_sync_offset(int(delta_ms))

    @Slot()
    def resetSyncOffset(self) -> None:  # noqa: N802
        self._svc.set_sync_offset(0)

    @Slot(str)
    def setSearchQuery(self, query: str) -> None:  # noqa: N802
        self._svc.set_search_query(str(query))

    @Slot(str)
    def playEntry(self, entry_id: str) -> None:  # noqa: N802
        self._svc.schedule(self._svc.play_manual_by_id(str(entry_id)))

    @Slot(str, result="QVariantMap")
    def getEntryLinkInfo(self, entry_id: str) -> dict[str, Any]:  # noqa: N802
        return self._svc.get_entry_link_info(str(entry_id))

    @Slot(str, int)
    def linkEntryToCurrentMedia(self, entry_id: str, offset_ms: int) -> None:  # noqa: N802
        self._svc.schedule(self._svc.link_entry_to_current_media(str(entry_id), int(offset_ms)))

    @Slot(str, int)
    def setEntrySyncOffset(self, entry_id: str, offset_ms: int) -> None:  # noqa: N802
        self._svc.set_entry_sync_offset(str(entry_id), int(offset_ms))

    @Slot(str, bool)
    def unlinkEntry(self, entry_id: str, current_only: bool) -> None:  # noqa: N802
        self._svc.schedule(self._svc.unlink_entry(str(entry_id), current_only=bool(current_only)))

    @Slot()
    def unlinkCurrentMedia(self) -> None:  # noqa: N802
        self._svc.schedule(self._svc.unlink_current_media())

    @Slot()
    def playDemo(self) -> None:  # noqa: N802
        self._svc.schedule(self._svc.play_demo())

    @Slot()
    def togglePlayPause(self) -> None:  # noqa: N802
        self._svc.schedule(self._svc.toggle_play_pause())

    @Slot()
    def stopStoryboard(self) -> None:  # noqa: N802
        self._svc.schedule(self._svc.stop_playback(resume_stream=False))

    @Slot()
    def releaseToStream(self) -> None:  # noqa: N802
        self._svc.schedule(self._svc.release_interception_to_stream())

    @Slot(float)
    def seekToProgress(self, ratio: float) -> None:  # noqa: N802
        self._svc.schedule(self._svc.seek_ratio(float(ratio)))

    @Slot()
    def openStoryboardsFolder(self) -> None:  # noqa: N802
        self._svc.open_storyboards_folder()

    @Slot()
    def rescanLibrary(self) -> None:  # noqa: N802
        self._svc.schedule(self._svc.refresh_library(sync_lazer=False))

    @Slot()
    def syncOsuLazer(self) -> None:  # noqa: N802
        self._svc.schedule(self._svc.refresh_library(sync_lazer=True))


class OsuStoryboardService(BaseWidgetService):
    """Coordinates osu! library, GPU wallpaper, local audio, Music Widget, and selective interception."""

    def __init__(
        self,
        daemon: "CoreDaemon",
        *,
        custom_folder: Path | None = None,
        cache_dir: Path | None = None,
        force_headless: bool | None = None,
    ) -> None:
        super().__init__(WIDGET_ID, daemon)

        if force_headless is None:
            qpa = os.environ.get("QT_QPA_PLATFORM", "").strip().lower()
            force_headless = qpa in ("offscreen", "minimal")
        self._headless: bool = bool(force_headless)

        cfg = self._read_section_cfg()
        self.enabled: bool = bool(cfg.get("enabled", True))
        mode = str(cfg.get("playback_mode", "intercept")).strip().lower()
        self.playback_mode: str = mode if mode in ("intercept", "sync", "manual") else "intercept"
        raw_sources = cfg.get("sources") if isinstance(cfg.get("sources"), dict) else {}
        self.source_filters: dict[str, bool] = {
            src: bool(raw_sources.get(src, True)) for src in ALLOWED_SOURCES
        }
        self.allow_video_only: bool = bool(cfg.get("allow_video_only", True))
        self.video_enabled: bool = bool(cfg.get("video_enabled", True))
        self.ytm_video_wallpaper: bool = bool(cfg.get("ytm_video_wallpaper", True))
        self.auto_advance_playlist: bool = bool(cfg.get("auto_advance_playlist", True))
        self.hide_on_fullscreen: bool = bool(cfg.get("hide_on_fullscreen", True))
        self.pause_on_occluded: bool = bool(cfg.get("pause_on_occluded", True))
        raw_div = int(cfg.get("fps_divisor", 2) or 2)
        self.fps_divisor: int = raw_div if raw_div in (1, 2, 4) else 2
        self.render_scale: float = normalize_render_scale(float(cfg.get("render_scale", 1.0) or 1.0))
        self.use_atlas: bool = bool(cfg.get("use_atlas", True))
        self.use_scissor: bool = bool(cfg.get("use_scissor", False))
        self.layer_mode: str = (
            "background" if str(cfg.get("layer_mode", "bottom")).strip().lower() == "background" else "bottom"
        )
        self.screen_mode: str = str(cfg.get("screen_mode", "auto") or "auto").strip() or "auto"
        self.dim_amount: float = max(0.0, min(0.85, float(cfg.get("dim_amount", 0.22))))
        raw_offsets = cfg.get("offsets") if isinstance(cfg.get("offsets"), dict) else {}
        self._per_map_offsets: dict[str, int] = {
            str(k): max(_OFFSET_MIN_MS, min(_OFFSET_MAX_MS, int(v)))
            for k, v in raw_offsets.items()
            if isinstance(v, (int, float))
        }
        raw_links = cfg.get("manual_links") if isinstance(cfg.get("manual_links"), dict) else {}
        self._manual_links: dict[str, dict[str, Any]] = {}
        for tk, lv in raw_links.items():
            if not isinstance(lv, dict):
                continue
            eid = str(lv.get("entry_id", "") or "").strip()
            if not tk or not eid:
                continue
            raw_off = lv.get("offset_ms", 0)
            off = max(_OFFSET_MIN_MS, min(_OFFSET_MAX_MS, int(raw_off))) if isinstance(raw_off, (int, float)) else 0
            self._manual_links[str(tk)] = {
                "entry_id": eid,
                "offset_ms": off,
                "track_label": str(lv.get("track_label", "") or ""),
                "source": str(lv.get("source", "") or ""),
            }

        cfg_folder = str(cfg.get("custom_folder", "") or "").strip()
        resolved_folder = custom_folder or (Path(cfg_folder).expanduser() if cfg_folder else None)
        lazer_override = str(cfg.get("lazer_dir", "") or "").strip()

        self.library = BeatmapLibrary(
            custom_folder=resolved_folder,
            lazer_override=lazer_override,
            cache_dir=cache_dir,
        )
        self.sync_clock = StoryboardClock()
        self.audio = BeatmapAudioPlayer(
            on_end_of_media=self._on_audio_ended,
            on_state_changed=self._on_audio_state_changed,
            headless=self._headless,
        )
        self.renderer = create_wallpaper_renderer(
            screen_mode=self.screen_mode,
            fps_divisor=self.fps_divisor,
            render_scale=self.render_scale,
            use_atlas=self.use_atlas,
            use_scissor=self.use_scissor,
            hide_on_fullscreen=self.hide_on_fullscreen,
            pause_on_occluded=self.pause_on_occluded,
            auto_screen_resolver=self._resolve_auto_screen_name,
            force_headless=self._headless,
        )
        self.renderer.set_layer_mode(self.layer_mode)
        self.renderer.set_dim_amount(self.dim_amount)
        self.renderer.set_video_enabled(self.video_enabled)
        self.renderer.set_clock_providers(self._active_storyboard_time_ms, self._is_render_playing)

        self._sb_cache: OrderedDict[str, Any] = OrderedDict()
        self._stream_shuffle: bool = False
        self._stream_loop_status: str = "None"
        self._stream_video_id: str = ""
        self._volume_at_intercept: float = 0.85

        self.mpris_exporter = StoryboardMprisExporter(
            on_play=self._mpris_play,
            on_pause=self._mpris_pause,
            on_play_pause=self.toggle_play_pause,
            on_stop=lambda: self.stop_playback(resume_stream=False),
            on_next=self._mpris_next,
            on_previous=self._mpris_previous,
            on_seek=self._mpris_seek_offset,
            on_set_position=self._mpris_set_position,
            on_set_volume=self._mpris_set_volume,
            on_set_shuffle=self._mpris_set_shuffle,
            on_set_loop_status=self._mpris_set_loop_status,
            get_position_us=lambda: self.current_position_ms() * 1000,
            get_volume=lambda: self.audio.volume,
            get_shuffle=lambda: self._stream_shuffle,
            get_loop_status=lambda: self._stream_loop_status,
            headless=self._headless,
        )

        self.bridge = StoryboardBridge(self)

        # Runtime playback & interception state
        self.active_entry: StoryboardEntry | None = None
        self.active_storyboard: Any = None
        self._active_driver: str = "none"  # "none" | "local_audio" | "stream_sync" | "ytm_video"
        self._ytm_video_decoder: YtmVideoStreamDecoder | None = None
        self._ytm_video_id: str = ""
        self.active_ytm_video_title: str = ""
        self.active_ytm_video_artist: str = ""
        self.active_ytm_video_art_url: str = ""
        self._ytm_video_fallback_task: asyncio.Task[None] | None = None
        self._pending_ytm_video_id: str = ""
        self._pending_ytm_chunks: list[tuple[dict[str, Any], bytes]] = []
        self._pending_ytm_bytes: int = 0
        self._last_ext_video_cfg: tuple[bool, int, str] | None = None
        self.intercepted_bus_name: str = ""
        self.intercepted_source: str = ""
        self.intercepted_track_key: str = ""
        self._released_track_key: str = ""
        self._skip_cooldown_track_key: str = ""
        self._skip_cooldown_until: float = 0.0
        self._last_evaluated_track_key: str = ""
        self._last_snapshot: MediaSnapshot | None = None
        self._last_external_snapshot: MediaSnapshot | None = None
        self._last_synced_pos_ts: float = 0.0
        self._fullscreen_suppressed: bool = False
        self._occluded_suppressed: bool = False
        self.detected_media_summary: str = "Listening for YTM / Spotify / Deezer"
        self.status_message: str = "Ready"
        self.search_query: str = ""
        self.is_scanning: bool = False
        self._last_folder_sig: tuple[int, int] | None = None

        self._music_svc: Any = None
        self._music_hooked: bool = False
        self._unsubscribers: list[Callable[[], None]] = []
        self._poll_task: asyncio.Task[None] | None = None
        self._bg_tasks: set[asyncio.Task[Any]] = set()
        self._running: bool = False

    def _resolve_auto_screen_name(self) -> str:
        """Pick the display hosting this addon (or Music Widget) instead of a secondary laptop panel."""
        cfg = self.daemon.config if isinstance(self.daemon.config, dict) else {}
        ws = cfg.get("widget_screens") if isinstance(cfg.get("widget_screens"), dict) else {}
        for wid in (WIDGET_ID, "06_music_player"):
            name = str(ws.get(wid, "") or "").strip()
            if name:
                return name
        app_cfg = cfg.get("appearance") if isinstance(cfg.get("appearance"), dict) else {}
        tm = str(app_cfg.get("target_monitor", "") or "").strip()
        if tm:
            return tm
        return ""

    @property
    def active_screen_label(self) -> str:
        if hasattr(self.renderer, "active_screen_label"):
            return str(self.renderer.active_screen_label())
        return self.screen_mode

    @property
    def fps_label(self) -> str:
        if hasattr(self.renderer, "fps_label"):
            return str(self.renderer.fps_label())
        return f"1/{self.fps_divisor}" if self.fps_divisor > 1 else "1:1"

    def _read_section_cfg(self) -> dict[str, Any]:
        cfg = self.daemon.config if isinstance(self.daemon.config, dict) else {}
        sec = cfg.get(CONFIG_SECTION)
        return dict(sec) if isinstance(sec, dict) else {}

    def _persist_config(self) -> None:
        cfg = dict(self.daemon.config) if isinstance(self.daemon.config, dict) else {}
        cfg[CONFIG_SECTION] = {
            "enabled": self.enabled,
            "playback_mode": self.playback_mode,
            "sources": dict(self.source_filters),
            "allow_video_only": self.allow_video_only,
            "video_enabled": self.video_enabled,
            "ytm_video_wallpaper": self.ytm_video_wallpaper,
            "auto_advance_playlist": self.auto_advance_playlist,
            "hide_on_fullscreen": self.hide_on_fullscreen,
            "pause_on_occluded": self.pause_on_occluded,
            "fps_divisor": self.fps_divisor,
            "render_scale": round(self.render_scale, 2),
            "use_atlas": self.use_atlas,
            "use_scissor": self.use_scissor,
            "layer_mode": self.layer_mode,
            "screen_mode": self.screen_mode,
            "dim_amount": round(self.dim_amount, 3),
            "custom_folder": str(self.library.custom_folder),
            "lazer_dir": self.library.lazer_override,
            "offsets": dict(self._per_map_offsets),
            "manual_links": {k: dict(v) for k, v in self._manual_links.items()},
        }
        try:
            self.daemon.save_config_atomic(cfg)
        except Exception:
            logger.debug("Could not persist osu_storyboard config", exc_info=True)

    def schedule(self, coro: Any) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            if asyncio.iscoroutine(coro):
                coro.close()
            return
        task = loop.create_task(coro)
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)

    def get_qml_context_objects(self) -> dict[str, Any]:
        return {"StoryboardService": self.bridge}

    # -- Properties -------------------------------------------------------
    @property
    def is_ytm_video_active(self) -> bool:
        return bool(self._active_driver == "ytm_video" and self._ytm_video_decoder is not None)

    def target_video_height_px(self) -> int:
        if hasattr(self.renderer, "target_video_height"):
            try:
                return max(144, int(self.renderer.target_video_height()))
            except Exception:
                pass
        return max(144, int(round(1080 * self.render_scale)))

    @property
    def target_video_resolution_label(self) -> str:
        th = self.target_video_height_px()
        _q, rung_h = map_height_to_yt_quality(th)
        return f"{rung_h}p"

    @property
    def is_intercepting(self) -> bool:
        return bool(self._active_driver == "local_audio" and self.intercepted_bus_name)

    @property
    def is_playing(self) -> bool:
        if self._active_driver == "local_audio":
            return self.audio.is_playing
        if self._active_driver in ("stream_sync", "ytm_video"):
            return self.sync_clock.is_playing
        return False

    @property
    def active_duration_ms(self) -> int:
        if self._active_driver == "local_audio":
            if self.audio.duration_ms > 0:
                return self.audio.duration_ms
        if self._active_driver in ("stream_sync", "ytm_video") and self._last_snapshot is not None:
            if self._last_snapshot.duration_ms > 0:
                return self._last_snapshot.duration_ms
        if self.active_storyboard is not None and self.active_storyboard.duration_ms > 0:
            return int(round(self.active_storyboard.duration_ms))
        return 0

    @property
    def current_sync_offset_ms(self) -> float:
        if self.active_entry is not None:
            if self.intercepted_track_key:
                link = self._manual_links.get(self.intercepted_track_key)
                if link is not None and link.get("entry_id") == self.active_entry.entry_id:
                    return float(link.get("offset_ms", 0))
            return float(self._per_map_offsets.get(self.active_entry.entry_id, 0))
        if self._active_driver == "ytm_video" and self._ytm_video_id:
            return float(self._per_map_offsets.get(f"ytm:{self._ytm_video_id}", 0))
        return 0.0

    @staticmethod
    def _format_snapshot_label(snap: MediaSnapshot) -> str:
        src = SOURCE_LABELS.get(snap.source, snap.player_name or snap.source or "Media")
        body = f"{snap.artist} - {snap.title}" if snap.artist else snap.title
        return f"{src}: {body}" if body else src

    def current_linkable_snapshot(self) -> MediaSnapshot | None:
        """Return the active external media snapshot that can be manually linked to a storyboard."""
        live = snapshot_from_music_service(self._music_svc) if self._music_svc is not None else None
        if live is not None and live.source != "self" and live.track_key:
            self._last_external_snapshot = live
            return live
        if self._last_external_snapshot is not None and self._last_external_snapshot.track_key:
            return self._last_external_snapshot
        return None

    @property
    def current_media_label(self) -> str:
        snap = self.current_linkable_snapshot()
        if snap is None:
            return "No active media detected"
        return self._format_snapshot_label(snap)

    @property
    def current_media_linked_entry_id(self) -> str:
        snap = self.current_linkable_snapshot()
        if snap is None:
            return ""
        link = self._manual_links.get(snap.track_key)
        return str(link.get("entry_id", "")) if link is not None else ""

    def _resolve_entry_for_snapshot(self, snap: MediaSnapshot) -> tuple[StoryboardEntry | None, float, bool]:
        """Resolve storyboard for ``snap``: explicit manual link ALWAYS overrides fuzzy matching."""
        if snap.track_key:
            link = self._manual_links.get(snap.track_key)
            if link is not None:
                linked_entry = self.library.get_by_id(str(link.get("entry_id", "")))
                if linked_entry is not None:
                    return (linked_entry, 1.0, True)
        if not snap.is_allowed_music_source:
            return (None, 0.0, False)
        if not self.source_filters.get(snap.source, True):
            return (None, 0.0, False)
        matched, score = match_track_to_storyboard(
            snap.artist,
            snap.title,
            self.library.entries,
            require_storyboard=True,
            allow_video_only=self.allow_video_only,
        )
        return (matched, score, False)

    @property
    def active_state_badge(self) -> str:
        short_src = {
            "youtube_music": "YTM",
            "spotify": "SPOTIFY",
            "deezer": "DEEZER",
        }
        has_active = self.active_entry is not None or self.is_ytm_video_active
        if not self.enabled:
            return "OFF"
        if self._fullscreen_suppressed and has_active:
            return "FS PAUSED"
        if self._occluded_suppressed and has_active:
            return "OCCLUDED"
        if self.is_intercepting:
            src = short_src.get(self.intercepted_source, "MEDIA")
            return f"INTERCEPT: {src}" if self.is_playing else f"PAUSED ({src})"
        if self._active_driver == "stream_sync":
            src = short_src.get(self.intercepted_source, "STREAM")
            return f"SYNC: {src}" if self.is_playing else f"PAUSED ({src})"
        if self._active_driver == "ytm_video":
            return f"YTM VID {self.target_video_resolution_label}" if self.is_playing else "PAUSED (YTM)"
        if self.active_entry is not None:
            return "PLAYING" if self.is_playing else "PAUSED"
        return "STANDBY"

    def current_position_ms(self) -> int:
        if self._active_driver == "local_audio":
            return self.audio.position_ms()
        if self._active_driver in ("stream_sync", "ytm_video"):
            return int(round(self.sync_clock.raw_time_ms()))
        return 0

    def _active_storyboard_time_ms(self) -> float:
        if self._active_driver == "local_audio":
            return float(self.audio.position_ms()) + self.current_sync_offset_ms
        if self._active_driver in ("stream_sync", "ytm_video"):
            return self.sync_clock.storyboard_time_ms()
        return 0.0

    def _is_render_playing(self) -> bool:
        return self.is_playing

    async def _load_storyboard_cached(self, entry: StoryboardEntry) -> Any:
        cached = self._sb_cache.get(entry.entry_id)
        if cached is not None:
            self._sb_cache.move_to_end(entry.entry_id)
            return cached
        t0 = time.perf_counter()
        sb = await asyncio.to_thread(entry.load_storyboard, cache_dir=self.library.cache_dir)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        logger.info(
            "Loaded storyboard '%s' (%d sprites, native=%s) in %.1f ms",
            entry.display_title,
            len(sb.sprites),
            bool(getattr(sb, "is_native", False)),
            elapsed_ms,
        )
        self._sb_cache[entry.entry_id] = sb
        while len(self._sb_cache) > 3:
            old_id, old_sb = self._sb_cache.popitem(last=False)
            if old_sb is not self.active_storyboard and hasattr(old_sb, "close"):
                with contextlib.suppress(Exception):
                    old_sb.close()
            _ = old_id
        return sb

    # -- Lifecycle --------------------------------------------------------
    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        self.library.ensure_custom_folder()

        self._unsubscribers.append(
            self.daemon.ipc_bus.subscribe("fullscreen_changed", self._on_fullscreen_changed)
        )
        self._unsubscribers.append(
            self.daemon.ipc_bus.subscribe("kwin_windows_updated", self._on_kwin_windows_updated)
        )
        self._unsubscribers.append(
            self.daemon.ipc_bus.subscribe("audio_duck_changed", self._on_audio_duck_changed)
        )
        self._unsubscribers.append(
            self.daemon.ipc_bus.subscribe("config_updated", self._on_config_updated)
        )

        self.audio.set_duck_gain(float(self.daemon.audio_coordinator.current_gain))
        self._try_attach_music_service()
        if hasattr(self.renderer, "refresh_screens"):
            self.renderer.refresh_screens()
        self._sync_window_occlusion(
            list(getattr(self.daemon, "_window_entries", []) or []),
            list(getattr(self.daemon, "_fullscreen_rects", []) or []),
            global_fullscreen=bool(getattr(self.daemon, "_fullscreen_active", False)),
        )
        await self.refresh_library(sync_lazer=False)
        self._poll_task = asyncio.create_task(self._monitor_loop())

    async def stop(self) -> None:
        self._running = False
        if self._poll_task is not None and not self._poll_task.done():
            self._poll_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._poll_task
        self._poll_task = None

        for unsub in self._unsubscribers:
            unsub()
        self._unsubscribers.clear()

        for t in list(self._bg_tasks):
            if not t.done():
                t.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await t
        self._bg_tasks.clear()

        await self.stop_playback(resume_stream=False)
        for sb in self._sb_cache.values():
            if hasattr(sb, "close"):
                with contextlib.suppress(Exception):
                    sb.close()
        self._sb_cache.clear()
        self.audio.close()
        self.renderer.close()

    def _try_attach_music_service(self) -> None:
        if self._music_hooked:
            return
        svc = self.daemon.services.get("06_music_player")
        if svc is None:
            return
        self._music_svc = svc
        qml_b = getattr(svc, "qml_bridge", None)
        if qml_b is not None:
            try:
                qml_b.stateChanged.connect(self._on_music_widget_state_signal)
                qml_b.volumeChanged.connect(self._on_music_widget_volume_signal)
                self._music_hooked = True
                self.audio.set_volume(float(getattr(svc, "user_volume", 0.75)))
                bridge = getattr(svc, "browser_bridge", None)
                if bridge is not None:
                    if hasattr(bridge, "subscribe_video_chunks"):
                        self._unsubscribers.append(bridge.subscribe_video_chunks(self._on_ytm_video_chunk))
                    if hasattr(bridge, "subscribe_tab_state"):
                        self._unsubscribers.append(bridge.subscribe_tab_state(self._on_browser_tab_state))
                    self.schedule(self._sync_extension_video_config(force=True))
                logger.info("osu! Storyboard addon hooked into Shapeless Music Player (06)")
            except Exception:
                logger.debug("Could not attach Qt signals to MusicService", exc_info=True)

    def _notify_music_widget_badge(self) -> None:
        if self._music_svc is not None:
            qb = getattr(self._music_svc, "qml_bridge", None)
            if qb is not None and hasattr(qb, "stateChanged"):
                try:
                    qb.stateChanged.emit()
                except Exception:
                    pass

    def _on_music_widget_state_signal(self) -> None:
        if self._running:
            self.schedule(self.process_music_state())

    def _on_browser_tab_state(self, _tab: Any) -> None:
        if self._running:
            self.schedule(self.process_music_state())

    def _on_ytm_video_chunk(self, meta: dict[str, Any], payload: bytes) -> None:
        if not payload or not self.enabled or not self.ytm_video_wallpaper:
            return
        vid = str(meta.get("videoId") or "").strip()
        mime = str(meta.get("mimeType") or "").strip()
        try:
            sb_id = int(meta.get("sbId") or 0)
        except (TypeError, ValueError):
            sb_id = 0

        # Always keep small pre-buffer for incoming videoId so track switches have frame 1 ready
        if vid and vid != self._pending_ytm_video_id:
            self._pending_ytm_video_id = vid
            self._pending_ytm_chunks.clear()
            self._pending_ytm_bytes = 0
        if self._ytm_video_decoder is not None and (not vid or not self._ytm_video_id or vid == self._ytm_video_id):
            self._ytm_video_decoder.ingest_chunk(payload, video_id=vid, mime_type=mime, sb_id=sb_id)
            return

        # Pre-buffer up to 10 MB when chunk arrives just ahead of state switch
        max_pre = 10 * 1024 * 1024
        if len(payload) <= max_pre:
            self._pending_ytm_chunks.append((dict(meta), payload))
            self._pending_ytm_bytes += len(payload)
            while self._pending_ytm_bytes > max_pre and len(self._pending_ytm_chunks) > 1:
                _m, dropped = self._pending_ytm_chunks.pop(0)
                self._pending_ytm_bytes = max(0, self._pending_ytm_bytes - len(dropped))

    def _should_stream_ytm_video_from_extension(self) -> bool:
        return bool(
            self.enabled
            and self.ytm_video_wallpaper
            and self.playback_mode != "manual"
            and self.source_filters.get("youtube_music", True)
            and self.active_entry is None
        )

    async def _sync_extension_video_config(self, *, force: bool = False) -> None:
        if self._music_svc is None:
            return
        bridge = getattr(self._music_svc, "browser_bridge", None)
        if bridge is None or not hasattr(bridge, "broadcast_video_wallpaper_config"):
            return
        enabled = self._should_stream_ytm_video_from_extension()
        target_h = self.target_video_height_px()
        target_q, _rung_h = map_height_to_yt_quality(target_h)
        key = (enabled, target_h, target_q)
        if not force and key == self._last_ext_video_cfg:
            return
        self._last_ext_video_cfg = key
        with contextlib.suppress(Exception):
            await bridge.broadcast_video_wallpaper_config(
                enabled=enabled,
                target_height=target_h,
                target_quality=target_q,
            )

    def _teardown_ytm_video(self, *, hide_if_empty: bool = False) -> None:
        if self._ytm_video_fallback_task is not None and not self._ytm_video_fallback_task.done():
            self._ytm_video_fallback_task.cancel()
        self._ytm_video_fallback_task = None
        dec = self._ytm_video_decoder
        self._ytm_video_decoder = None
        self._ytm_video_id = ""
        self.active_ytm_video_title = ""
        self.active_ytm_video_artist = ""
        self.active_ytm_video_art_url = ""
        if hasattr(self.renderer, "clear_video_stream"):
            self.renderer.clear_video_stream()
        if dec is not None:
            dec.close()
        if self._active_driver == "ytm_video":
            self._active_driver = "none"
            self.intercepted_bus_name = ""
            self.intercepted_source = ""
            self.intercepted_track_key = ""
        if hide_if_empty and self.active_entry is None:
            self.renderer.hide_wallpaper(immediate=False)

    def _has_pending_chunks_for(self, video_id: str) -> bool:
        return bool(video_id and self._pending_ytm_video_id == video_id and self._pending_ytm_chunks)

    def _can_activate_ytm_video(self, snap: MediaSnapshot) -> bool:
        if not self.ytm_video_wallpaper or not self.enabled or self.playback_mode == "manual":
            return False
        if snap.source != "youtube_music" or not self.source_filters.get("youtube_music", True):
            return False
        if not snap.video_id:
            return False
        # Audio-only ATV tracks (Song mode static square art) have no music video stream
        if snap.music_video_type == "MUSIC_VIDEO_TYPE_ATV" and not snap.has_video:
            return False
        if snap.ytm_av_mode == "song" and not snap.has_video and not self._has_pending_chunks_for(snap.video_id):
            return False
        return bool(
            snap.has_video
            or snap.ytm_av_mode == "video"
            or snap.music_video_type in ("MUSIC_VIDEO_TYPE_OMV", "MUSIC_VIDEO_TYPE_UGC")
            or self._has_pending_chunks_for(snap.video_id)
            or (not snap.mse_hooked and has_ytdlp_available())
        )

    async def _ytm_video_fallback_watchdog(self, video_id: str, decoder: YtmVideoStreamDecoder) -> None:
        """If MSE chunks don't arrive within 2.5s, fall back to optional yt-dlp or guide the user."""
        try:
            await asyncio.sleep(2.5)
        except asyncio.CancelledError:
            return
        if not self._running or self._ytm_video_decoder is not decoder or self._ytm_video_id != video_id:
            return
        if decoder.segment_count > 0 or decoder.has_frames:
            return
        if has_ytdlp_available():
            target_h = self.target_video_height_px()
            direct_url = await resolve_ytdlp_video_url(video_id, target_h)
            if direct_url and self._ytm_video_decoder is decoder and self._ytm_video_id == video_id:
                decoder.set_direct_url(direct_url)
                self.status_message = f"YTM Video via yt-dlp ({self.target_video_resolution_label})"
                self.bridge.stateChanged.emit()
                return
        snap = self._last_snapshot
        if snap is not None and not snap.mse_hooked:
            self.status_message = "Reload YouTube Music tab to activate YTM video wallpaper"
            self.bridge.stateChanged.emit()

    def _target_video_frame_interval_ms(self) -> float:
        hz = 60
        wins = getattr(self.renderer, "_windows", None)
        if isinstance(wins, dict) and wins:
            for w in wins.values():
                hz = max(hz, int(getattr(w, "native_hz", 60)))
        else:
            hz = int(getattr(self.renderer, "native_hz", 144) or 144)
        eff_fps = max(15.0, float(hz) / float(max(1, self.fps_divisor)))
        return max(12.0, min(66.0, 1000.0 / eff_fps))

    async def _handle_ytm_video_sync(self, snap: MediaSnapshot) -> None:
        if (
            self._active_driver == "ytm_video"
            and self._ytm_video_decoder is not None
            and self._ytm_video_id
            and (snap.video_id == self._ytm_video_id or (not snap.video_id and snap.track_key == self.intercepted_track_key))
        ):
            self.sync_clock.set_offset_ms(self.current_sync_offset_ms)
            sample_ts = float(getattr(snap, "position_updated_at", 0.0) or 0.0)
            playing_changed = bool(snap.is_playing) != self.sync_clock.is_playing
            if playing_changed or sample_ts <= 0.0 or sample_ts != self._last_synced_pos_ts:
                self._last_synced_pos_ts = sample_ts
                self.sync_clock.sync_external(
                    snap.position_ms,
                    playing=snap.is_playing,
                    reject_single_zero_glitch=not snap.mse_hooked,
                )
            self._ytm_video_decoder.set_paused(not snap.is_playing)
            meta_changed = False
            if snap.title and snap.title != self.active_ytm_video_title:
                self.active_ytm_video_title = snap.title
                meta_changed = True
            if snap.artist and snap.artist != self.active_ytm_video_artist:
                self.active_ytm_video_artist = snap.artist
                meta_changed = True
            if snap.art_url and snap.art_url != self.active_ytm_video_art_url:
                self.active_ytm_video_art_url = snap.art_url
                meta_changed = True
            if snap.is_playing and not getattr(self.renderer, "_want_visible", False):
                self.renderer.show_wallpaper()
            if playing_changed or meta_changed:
                self.bridge.stateChanged.emit()
            self.bridge.progressChanged.emit()
            return

        if not self._can_activate_ytm_video(snap):
            if self._active_driver == "ytm_video":
                self._teardown_ytm_video(hide_if_empty=True)
            if snap.source == "youtube_music" and self.ytm_video_wallpaper and snap.ytm_av_mode == "song":
                self.status_message = "YTM in Song mode (switch to Video in YTM for video wallpaper)"
            self.bridge.stateChanged.emit()
            return

        await self._start_ytm_video_wallpaper(snap)

    async def _start_ytm_video_wallpaper(self, snap: MediaSnapshot) -> None:
        if self._active_driver == "local_audio":
            self.audio.stop()
            await self.mpris_exporter.deactivate()
        self.active_entry = None
        self.active_storyboard = None
        self._teardown_ytm_video(hide_if_empty=False)

        target_h = self.target_video_height_px()
        decoder = YtmVideoStreamDecoder(
            video_id=snap.video_id,
            max_output_height=target_h,
            min_frame_interval_ms=self._target_video_frame_interval_ms(),
        )
        self._ytm_video_decoder = decoder
        self._ytm_video_id = snap.video_id
        self.active_ytm_video_title = snap.title or "YouTube Music Video"
        self.active_ytm_video_artist = snap.artist or "YouTube Music"
        self.active_ytm_video_art_url = snap.art_url or ""
        self._active_driver = "ytm_video"
        self.intercepted_bus_name = snap.bus_name
        self.intercepted_source = "youtube_music"
        self.intercepted_track_key = snap.track_key

        # Replay any early pre-buffered MSE chunks for this exact videoId
        if self._pending_ytm_video_id == snap.video_id and self._pending_ytm_chunks:
            for meta, raw in self._pending_ytm_chunks:
                decoder.ingest_chunk(
                    raw,
                    video_id=str(meta.get("videoId") or snap.video_id),
                    mime_type=str(meta.get("mimeType") or ""),
                    sb_id=int(meta.get("sbId") or 0),
                )
            self._pending_ytm_chunks.clear()
            self._pending_ytm_bytes = 0

        self.sync_clock.set_offset_ms(self.current_sync_offset_ms)
        self.sync_clock.reset(snap.position_ms, playing=snap.is_playing)
        self._last_synced_pos_ts = float(getattr(snap, "position_updated_at", 0.0) or 0.0)
        if hasattr(self.renderer, "load_video_stream"):
            self.renderer.load_video_stream(decoder)
        if snap.is_playing:
            self.renderer.show_wallpaper()

        await self._sync_extension_video_config(force=False)
        # Ask extension to replay any already-buffered init + media chunks for this videoId
        if decoder.segment_count == 0 and self._music_svc is not None:
            bridge = getattr(self._music_svc, "browser_bridge", None)
            if bridge is not None and hasattr(bridge, "request_ytm_video_replay"):
                with contextlib.suppress(Exception):
                    await bridge.request_ytm_video_replay(preferred_video_id=snap.video_id)

        self._ytm_video_fallback_task = asyncio.create_task(
            self._ytm_video_fallback_watchdog(snap.video_id, decoder)
        )
        self.status_message = f"YouTube Music Video Wallpaper ({self.target_video_resolution_label})"
        self.bridge.stateChanged.emit()
        self.bridge.progressChanged.emit()

    def _on_music_widget_volume_signal(self) -> None:
        if self._music_svc is not None:
            self.audio.set_volume(float(getattr(self._music_svc, "user_volume", self.audio.volume)))

    async def _on_audio_duck_changed(self, _topic: str, payload: dict[str, Any]) -> None:
        gain = max(0.0, min(1.0, float(payload.get("gain", 1.0))))
        self.audio.set_duck_gain(gain)

    async def _on_config_updated(self, _topic: str, _payload: dict[str, Any]) -> None:
        if self.screen_mode.lower() == "auto" and hasattr(self.renderer, "refresh_screens"):
            self.renderer.refresh_screens()
            self.bridge.settingsChanged.emit()

    def _sync_window_occlusion(
        self,
        window_entries: list[dict[str, Any]],
        fs_rects: list[dict[str, Any]],
        *,
        global_fullscreen: bool = False,
    ) -> None:
        if hasattr(self.renderer, "update_window_occlusion"):
            self.renderer.update_window_occlusion(
                window_entries,
                fs_rects,
                global_fullscreen=global_fullscreen,
            )
            new_fs = bool(getattr(self.renderer, "is_fullscreen_suppressed", False))
            new_occ = bool(getattr(self.renderer, "is_occluded", False))
        else:
            new_fs = bool(global_fullscreen and self.hide_on_fullscreen)
            new_occ = False
            if new_fs:
                self.renderer.hide_wallpaper(immediate=True)
            elif self.enabled and self.active_entry is not None:
                self.renderer.show_wallpaper()

        if new_fs != self._fullscreen_suppressed or new_occ != self._occluded_suppressed:
            self._fullscreen_suppressed = new_fs
            self._occluded_suppressed = new_occ
            self.bridge.stateChanged.emit()

    async def _on_fullscreen_changed(self, _topic: str, payload: dict[str, Any]) -> None:
        window_entries = list(getattr(self.daemon, "_window_entries", []) or [])
        fs_rects = (
            payload.get("fullscreen_rects")
            if isinstance(payload.get("fullscreen_rects"), list)
            else list(getattr(self.daemon, "_fullscreen_rects", []) or [])
        )
        self._sync_window_occlusion(
            window_entries,
            fs_rects,
            global_fullscreen=bool(payload.get("is_fullscreen", False)),
        )

    async def _on_kwin_windows_updated(self, _topic: str, payload: dict[str, Any]) -> None:
        window_entries = list(getattr(self.daemon, "_window_entries", []) or [])
        fs_rects = (
            payload.get("fullscreen_rects")
            if isinstance(payload.get("fullscreen_rects"), list)
            else list(getattr(self.daemon, "_fullscreen_rects", []) or [])
        )
        self._sync_window_occlusion(
            window_entries,
            fs_rects,
            global_fullscreen=bool(payload.get("is_fullscreen", False)),
        )

    async def _monitor_loop(self) -> None:
        """Periodic 500ms progress tick + track-end watchdog + external stream unpause/skip watchdog."""
        tick = 0
        while self._running:
            try:
                await asyncio.sleep(0.5)
                tick += 1
                if not self._music_hooked:
                    self._try_attach_music_service()
                if (self.active_entry is not None or self.is_ytm_video_active) and self.is_playing:
                    self.bridge.progressChanged.emit()
                if self._active_driver == "local_audio":
                    self.audio.check_ended_watchdog()
                if tick % 2 == 0:
                    await self.process_music_state()
                    await self._check_intercepted_stream_resumed()
                if tick % 8 == 0 and not self.is_scanning:
                    sig = self._custom_folder_signature()
                    if self._last_folder_sig is not None and sig != self._last_folder_sig:
                        self._last_folder_sig = sig
                        await self.refresh_library(sync_lazer=False)
                    elif self._last_folder_sig is None:
                        self._last_folder_sig = sig
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.debug("Storyboard monitor tick error", exc_info=True)

    # -- Direct D-Bus Control of the Intercepted Streaming Player ---------
    async def _send_mpris_command_to_bus(self, bus_name: str, method_name: str) -> bool:
        """Send Play / Pause / Next / Previous directly to a specific MPRIS2 bus name."""
        if not bus_name or self._headless:
            return False
        try:
            from dbus_next import BusType, introspection as dbus_intro
            from dbus_next.aio import MessageBus

            from widgets.w06_music_player.mpris_client import (
                MPRIS_OBJECT_PATH,
                MPRIS_PLAYER_IFACE,
                STATIC_MPRIS2_XML,
            )

            bus = await MessageBus(bus_type=BusType.SESSION).connect()
            try:
                node = dbus_intro.Node.parse(STATIC_MPRIS2_XML)
                proxy = bus.get_proxy_object(bus_name, MPRIS_OBJECT_PATH, node)
                iface = proxy.get_interface(MPRIS_PLAYER_IFACE)
                fn = getattr(iface, f"call_{method_name}", None)
                if callable(fn):
                    await fn()
                    return True
                return False
            finally:
                bus.disconnect()
        except Exception:
            logger.debug("Direct MPRIS %s(%s) failed", method_name, bus_name, exc_info=True)
            return False

    async def _set_mpris_prop_on_bus(self, bus_name: str, prop_name: str, signature: str, value: Any) -> bool:
        """Set Shuffle / LoopStatus / Volume directly on the intercepted MPRIS2 bus."""
        if not bus_name or self._headless:
            return False
        try:
            from dbus_next import BusType, Variant, introspection as dbus_intro
            from dbus_next.aio import MessageBus

            from widgets.w06_music_player.mpris_client import (
                DBUS_PROPS_IFACE,
                MPRIS_OBJECT_PATH,
                MPRIS_PLAYER_IFACE,
                STATIC_MPRIS2_XML,
            )

            bus = await MessageBus(bus_type=BusType.SESSION).connect()
            try:
                node = dbus_intro.Node.parse(STATIC_MPRIS2_XML)
                proxy = bus.get_proxy_object(bus_name, MPRIS_OBJECT_PATH, node)
                props = proxy.get_interface(DBUS_PROPS_IFACE)
                await props.call_set(MPRIS_PLAYER_IFACE, prop_name, Variant(signature, value))
                return True
            finally:
                bus.disconnect()
        except Exception:
            logger.debug("Direct MPRIS Set %s(%s) failed", prop_name, bus_name, exc_info=True)
            return False

    async def _read_bus_playback_status(self, bus_name: str) -> str:
        """Read current PlaybackStatus directly from an MPRIS2 bus."""
        if not bus_name or self._headless:
            return ""
        try:
            from dbus_next import BusType, introspection as dbus_intro
            from dbus_next.aio import MessageBus

            from widgets.w06_music_player.mpris_client import (
                DBUS_PROPS_IFACE,
                MPRIS_OBJECT_PATH,
                MPRIS_PLAYER_IFACE,
                STATIC_MPRIS2_XML,
                _unwrap,
            )

            bus = await MessageBus(bus_type=BusType.SESSION).connect()
            try:
                node = dbus_intro.Node.parse(STATIC_MPRIS2_XML)
                proxy = bus.get_proxy_object(bus_name, MPRIS_OBJECT_PATH, node)
                props = proxy.get_interface(DBUS_PROPS_IFACE)
                val = _unwrap(await props.call_get(MPRIS_PLAYER_IFACE, "PlaybackStatus"))
                return str(val or "")
            finally:
                bus.disconnect()
        except Exception:
            return ""

    async def _sync_volume_back_to_stream(self, orig_bus: str, orig_source: str) -> None:
        """Mirror any volume adjustment made while intercepted back to YTM/Spotify/Deezer."""
        vol = max(0.0, min(1.0, float(self.audio.volume)))
        if abs(vol - self._volume_at_intercept) <= 0.005:
            return
        if orig_source == "youtube_music" and self._music_svc is not None:
            bridge = getattr(self._music_svc, "browser_bridge", None)
            if bridge is not None and getattr(bridge, "has_connected_tab", False):
                with contextlib.suppress(Exception):
                    await bridge.send_command(
                        "set_volume",
                        {"volume": round(vol, 4)},
                        preferred_video_id=self._stream_video_id,
                    )
                    return
        if orig_bus:
            await self._set_mpris_prop_on_bus(orig_bus, "Volume", "d", vol)

    async def _advance_intercepted_stream(
        self,
        orig_bus: str,
        orig_source: str,
        prev_track_key: str,
        direction: str = "next",
    ) -> None:
        """Cleanly hand back to YTM/Spotify/Deezer and advance to the next/previous song."""
        self._last_evaluated_track_key = ""
        if prev_track_key:
            self._skip_cooldown_track_key = prev_track_key
            self._skip_cooldown_until = time.monotonic() + 3.0

        await self.stop_playback(resume_stream=False)
        await self._sync_volume_back_to_stream(orig_bus, orig_source)

        if not orig_bus:
            return

        await asyncio.sleep(0.08)
        mpris_ok = await self._send_mpris_command_to_bus(orig_bus, direction)

        # Give Chromium/YTM/Spotify a moment to switch tracks & start playing
        await asyncio.sleep(0.42)

        # Fallback via browser companion extension if YouTube Music didn't advance over MPRIS
        if orig_source == "youtube_music" and self._music_svc is not None:
            bridge = getattr(self._music_svc, "browser_bridge", None)
            if bridge is not None and getattr(bridge, "has_connected_tab", False):
                tab = bridge.get_active_tab()
                tab_same = bool(
                    tab is not None
                    and self._stream_video_id
                    and getattr(tab, "video_id", "") == self._stream_video_id
                )
                if not mpris_ok or tab_same:
                    cmd = "next_track" if direction == "next" else "previous_track"
                    with contextlib.suppress(Exception):
                        await bridge.send_command(cmd, preferred_video_id=self._stream_video_id)
                    await asyncio.sleep(0.30)

        # Ensure the newly queued track actually starts playing if the player stayed Paused
        bus_status = await self._read_bus_playback_status(orig_bus)
        if bus_status != "Playing":
            await self._send_mpris_command_to_bus(orig_bus, "play")
            if orig_source == "youtube_music" and self._music_svc is not None:
                bridge = getattr(self._music_svc, "browser_bridge", None)
                if bridge is not None and getattr(bridge, "has_connected_tab", False):
                    with contextlib.suppress(Exception):
                        await bridge.send_command("play", preferred_video_id="")

        logger.info("Auto-advanced intercepted %s (%s) -> next track", orig_source or orig_bus, direction)

    async def _check_intercepted_stream_resumed(self) -> None:
        """Detect if user manually resumed or changed tracks in YouTube Music while intercepted."""
        if not self.is_intercepting or self._music_svc is None:
            return
        if self.intercepted_source == "youtube_music":
            bridge = getattr(self._music_svc, "browser_bridge", None)
            if bridge is not None and getattr(bridge, "has_connected_tab", False):
                tab = bridge.get_active_tab()
                if tab is not None and getattr(tab, "site", "") == "youtube_music" and getattr(tab, "is_playing", False):
                    # User clicked Play directly in YouTube Music! Yield gracefully without fighting.
                    await self.release_interception_to_stream(call_play=False)

    # -- Media Inspection & Selective Interception ------------------------
    async def process_music_state(self, snapshot_override: MediaSnapshot | None = None) -> None:
        """Inspect Shapeless Music Player state and trigger/sync storyboard when allowed."""
        snap = snapshot_override if snapshot_override is not None else snapshot_from_music_service(self._music_svc)
        if snap is None:
            self.detected_media_summary = "No media player active"
            self.bridge.stateChanged.emit()
            return

        # Ignore our own exported MPRIS2 player signals so we never self-trigger
        if snap.source == "self":
            return

        self._last_snapshot = snap
        prev_ext_key = self._last_external_snapshot.track_key if self._last_external_snapshot is not None else ""
        if snap.track_key:
            self._last_external_snapshot = snap
            if snap.track_key != prev_ext_key:
                self.bridge.libraryChanged.emit()

        has_manual_link = bool(snap.track_key and snap.track_key in self._manual_links)

        if not snap.is_allowed_music_source and not has_manual_link:
            if snap.title:
                self.detected_media_summary = f"Ignored ({snap.player_name} - video/non-music)"
            else:
                self.detected_media_summary = "Listening for YTM / Spotify / Deezer"
            # If we were sync-following an allowed stream and user switched to a YouTube video, fade out!
            if self._active_driver in ("stream_sync", "ytm_video"):
                await self.stop_playback(resume_stream=False)
            self.bridge.stateChanged.emit()
            return

        src_label = SOURCE_LABELS.get(snap.source, snap.player_name or snap.source)
        self.detected_media_summary = f"{src_label}: {snap.artist} - {snap.title}" if snap.artist else f"{src_label}: {snap.title}"

        if not self.enabled or self.playback_mode == "manual":
            self.bridge.stateChanged.emit()
            return

        if snap.is_allowed_music_source and not self.source_filters.get(snap.source, True) and not has_manual_link:
            self.detected_media_summary = f"Filtered ({src_label} disabled)"
            self.bridge.stateChanged.emit()
            return

        # Reset release-suppression once the user moves on to a new track
        if snap.track_key and snap.track_key != self._released_track_key:
            self._released_track_key = ""

        # Sync-Along Mode: drive storyboard clock directly from stream MPRIS state
        if self.playback_mode == "sync":
            await self._handle_stream_sync(snap)
            return

        # Intercept & Replace Mode:
        # Keep active YTM Video Wallpaper synced even on Pause/Resume or paused-scrubbing!
        if self._active_driver == "ytm_video" and snap.source == "youtube_music" and snap.track_key:
            matched_check, _score_check, _is_manual_check = self._resolve_entry_for_snapshot(snap)
            if matched_check is None:
                await self._handle_ytm_video_sync(snap)
                return
            # A storyboard now matches/was linked -> promote to storyboard below when playing!
            self._last_evaluated_track_key = ""

        if not snap.is_playing or not snap.track_key:
            self.bridge.stateChanged.emit()
            return

        if snap.track_key == self._released_track_key:
            # User explicitly released this track back to the stream
            self.bridge.stateChanged.emit()
            return

        if (
            self._skip_cooldown_track_key
            and snap.track_key == self._skip_cooldown_track_key
            and time.monotonic() < self._skip_cooldown_until
        ):
            # Track is actively advancing to the next song; do not re-intercept the finishing song
            self.bridge.stateChanged.emit()
            return
        if self._skip_cooldown_track_key and snap.track_key != self._skip_cooldown_track_key:
            self._skip_cooldown_track_key = ""

        if self.is_intercepting and snap.track_key == self.intercepted_track_key:
            return

        # Avoid re-running fuzzy matching repeatedly for the same unmatched song
        if snap.track_key == self._last_evaluated_track_key and not self.is_intercepting:
            if snap.source == "youtube_music" and self.ytm_video_wallpaper:
                await self._handle_ytm_video_sync(snap)
                return
            self.bridge.stateChanged.emit()
            return
        self._last_evaluated_track_key = snap.track_key

        matched, score, is_manual = self._resolve_entry_for_snapshot(snap)
        if matched is None:
            if snap.source == "youtube_music" and self.ytm_video_wallpaper:
                await self._handle_ytm_video_sync(snap)
                return
            if self._active_driver == "ytm_video":
                await self.stop_playback(resume_stream=False)
            self.status_message = f"No local storyboard match for {snap.title}"
            self.bridge.stateChanged.emit()
            return

        if (not snap.is_allowed_music_source) or matched.audio_path is None or not matched.audio_path.is_file():
            # Beatmap has no audio file (or manually linked external track) -> fall back cleanly to Sync-Along!
            prefix = "Linked" if is_manual else "Matched"
            self.status_message = f"{prefix} {matched.display_title} (syncing to {src_label})"
            await self._start_stream_sync_entry(matched, snap)
            return

        await self._intercept_with_entry(matched, snap, score)

    async def _intercept_with_entry(
        self,
        entry: StoryboardEntry,
        snap: MediaSnapshot,
        score: float,
    ) -> None:
        """Pause YTM/Spotify/Deezer and take over with sample-accurate osu! audio + storyboard."""
        logger.info(
            "Intercepting %s (%s - %s) -> osu! storyboard '%s' (score=%.2f)",
            snap.source,
            snap.artist,
            snap.title,
            entry.display_title,
            score,
        )
        # Capture current streaming player volume/shuffle/loop BEFORE switching players
        if self._music_svc is not None:
            m_st = getattr(getattr(self._music_svc, "mpris", None), "state", None)
            if m_st is not None:
                self._stream_shuffle = bool(getattr(m_st, "shuffle", False))
                self._stream_loop_status = str(getattr(m_st, "loop_status", "None") or "None")
                self._stream_video_id = str(getattr(m_st, "youtube_video_id", "") or "")
            cur_vol = float(getattr(self._music_svc, "user_volume", self.audio.volume))
            self._volume_at_intercept = cur_vol
            self.audio.set_volume(cur_vol)
        self.audio.set_duck_gain(float(self.daemon.audio_coordinator.current_gain))

        # 1. Pause original streaming player & immediately mark cached state as Paused
        if self._music_svc is not None and getattr(self._music_svc, "mpris", None) is not None:
            mpris = self._music_svc.mpris
            try:
                await mpris.pause()
            except Exception:
                await self._send_mpris_command_to_bus(snap.bus_name, "pause")
            players_map = getattr(mpris, "_players", None)
            if isinstance(players_map, dict) and snap.bus_name in players_map:
                players_map[snap.bus_name]["playback_status"] = "Paused"
        else:
            await self._send_mpris_command_to_bus(snap.bus_name, "pause")

        # 2. Load & compile storyboard off-thread (native C++17 + LRU cache)
        self._teardown_ytm_video(hide_if_empty=False)
        sb = await self._load_storyboard_cached(entry)
        self.active_entry = entry
        self.active_storyboard = sb
        self._active_driver = "local_audio"
        self.intercepted_bus_name = snap.bus_name
        self.intercepted_source = snap.source
        self.intercepted_track_key = snap.track_key
        self.schedule(self._sync_extension_video_config())

        # 3. Start local audio + wallpaper synced to current stream position if mid-song (< duration)
        start_pos = snap.position_ms if (0 < snap.position_ms < max(1, int(sb.duration_ms) - 4000)) else 0
        self.renderer.load_storyboard(entry, sb)
        self.audio.load_and_play(
            entry.audio_path,
            start_ms=start_pos,
            fallback_duration_ms=int(round(sb.duration_ms)),
        )
        self.renderer.show_wallpaper()

        # 4. Export MPRIS2 player so Shapeless Music Widget & KDE media keys control our storyboard!
        bg_uri = entry.background_path.as_uri() if (entry.background_path and entry.background_path.is_file()) else ""
        meta = ExportedTrackMetadata(
            track_id=f"/org/shapeless/storyboard/{entry.entry_id}",
            title=entry.display_title,
            artist=entry.display_artist,
            album=f"osu! Storyboard ({SOURCE_LABELS.get(snap.source, snap.source)})",
            art_url=bg_uri,
            length_us=max(0, self.active_duration_ms) * 1000,
        )
        exported = await self.mpris_exporter.activate(meta, status="Playing")

        # Immediately bind Shapeless's MusicPlayerService to our Playing MPRIS2 exporter!
        if exported and self._music_svc is not None and getattr(self._music_svc, "mpris", None) is not None:
            mpris = self._music_svc.mpris
            if hasattr(mpris, "_on_player_appeared") and getattr(mpris, "dbus_available", False):
                with contextlib.suppress(Exception):
                    await mpris._on_player_appeared(STORYBOARD_MPRIS_BUS_NAME)

        self.status_message = f"Intercepted {SOURCE_LABELS.get(snap.source, snap.source)} ({len(sb.sprites)} sprites)"
        self._notify_music_widget_badge()
        self.bridge.stateChanged.emit()
        self.bridge.progressChanged.emit()

    async def _handle_stream_sync(self, snap: MediaSnapshot) -> None:
        if not snap.track_key:
            if self._active_driver in ("stream_sync", "ytm_video"):
                await self.stop_playback(resume_stream=False)
            return

        matched, _score, _is_manual = self._resolve_entry_for_snapshot(snap)
        if matched is None:
            if self._active_driver == "stream_sync":
                await self.stop_playback(resume_stream=False)
            if snap.source == "youtube_music" and self.ytm_video_wallpaper:
                await self._handle_ytm_video_sync(snap)
                return
            if self._active_driver == "ytm_video":
                await self.stop_playback(resume_stream=False)
            self.bridge.stateChanged.emit()
            return

        if (
            self._active_driver == "stream_sync"
            and self.intercepted_track_key == snap.track_key
            and self.active_entry is not None
            and self.active_entry.entry_id == matched.entry_id
        ):
            self.sync_clock.set_offset_ms(self.current_sync_offset_ms)
            # Only phase-lock when MPRIS delivered a fresh sample (or play/pause changed),
            # never re-feeding a stale cached position on the 1s monitor watchdog!
            sample_ts = float(getattr(snap, "position_updated_at", 0.0) or 0.0)
            playing_changed = bool(snap.is_playing) != self.sync_clock.is_playing
            if playing_changed or sample_ts <= 0.0 or sample_ts != self._last_synced_pos_ts:
                self._last_synced_pos_ts = sample_ts
                self.sync_clock.sync_external(snap.position_ms, playing=snap.is_playing)
            if snap.is_playing and not getattr(self.renderer, "_want_visible", False):
                self.renderer.show_wallpaper()
            self.bridge.stateChanged.emit()
            self.bridge.progressChanged.emit()
            return

        await self._start_stream_sync_entry(matched, snap)

    async def _start_stream_sync_entry(self, entry: StoryboardEntry, snap: MediaSnapshot) -> None:
        self._teardown_ytm_video(hide_if_empty=False)
        sb = await self._load_storyboard_cached(entry)
        if self._active_driver == "local_audio":
            self.audio.stop()
            await self.mpris_exporter.deactivate()
        self.active_entry = entry
        self.active_storyboard = sb
        self._active_driver = "stream_sync"
        self.schedule(self._sync_extension_video_config())
        self.intercepted_bus_name = snap.bus_name
        self.intercepted_source = snap.source
        self.intercepted_track_key = snap.track_key
        self.sync_clock.set_offset_ms(self.current_sync_offset_ms)
        self.sync_clock.reset(snap.position_ms, playing=snap.is_playing)
        self._last_synced_pos_ts = float(getattr(snap, "position_updated_at", 0.0) or 0.0)
        self.renderer.load_storyboard(entry, sb)
        if snap.is_playing:
            self.renderer.show_wallpaper()
        self.status_message = f"Synced to {SOURCE_LABELS.get(snap.source, snap.source)} ({len(sb.sprites)} sprites)"
        self.bridge.stateChanged.emit()
        self.bridge.progressChanged.emit()

    # -- Manual Playback & Controls ---------------------------------------
    async def play_manual_by_id(self, entry_id: str) -> bool:
        entry = self.library.get_by_id(entry_id)
        if entry is None:
            return False
        await self._play_manual_entry(entry)
        return True

    async def play_demo(self) -> None:
        entry = await asyncio.to_thread(self.library.ensure_demo_entry)
        if self.library.get_by_id(entry.entry_id) is None:
            self.library.entries.insert(0, entry)
            self.bridge.libraryChanged.emit()
        await self._play_manual_entry(entry)

    async def _play_manual_entry(self, entry: StoryboardEntry) -> None:
        if not self.enabled:
            self.enabled = True
            self._persist_config()
            self.bridge.settingsChanged.emit()
        self._teardown_ytm_video(hide_if_empty=False)
        sb = await self._load_storyboard_cached(entry)
        self.active_entry = entry
        self.active_storyboard = sb
        self._active_driver = "local_audio"
        self.schedule(self._sync_extension_video_config())
        self.intercepted_bus_name = ""
        self.intercepted_source = ""
        self.intercepted_track_key = ""

        self.renderer.load_storyboard(entry, sb)
        self.audio.load_and_play(
            entry.audio_path,
            start_ms=0,
            fallback_duration_ms=int(round(sb.duration_ms)),
        )
        self.renderer.show_wallpaper()

        bg_uri = entry.background_path.as_uri() if (entry.background_path and entry.background_path.is_file()) else ""
        meta = ExportedTrackMetadata(
            track_id=f"/org/shapeless/storyboard/{entry.entry_id}",
            title=entry.display_title,
            artist=entry.display_artist,
            album="osu! Storyboard",
            art_url=bg_uri,
            length_us=max(0, self.active_duration_ms) * 1000,
        )
        if self._music_svc is not None:
            self.audio.set_volume(float(getattr(self._music_svc, "user_volume", self.audio.volume)))
        exported = await self.mpris_exporter.activate(meta, status="Playing")
        if exported and self._music_svc is not None and getattr(self._music_svc, "mpris", None) is not None:
            mpris = self._music_svc.mpris
            if hasattr(mpris, "_on_player_appeared") and getattr(mpris, "dbus_available", False):
                with contextlib.suppress(Exception):
                    await mpris._on_player_appeared(STORYBOARD_MPRIS_BUS_NAME)
        self.status_message = f"Playing {entry.display_title} ({len(sb.sprites)} sprites)"
        self._notify_music_widget_badge()
        self.bridge.stateChanged.emit()
        self.bridge.progressChanged.emit()

    async def toggle_play_pause(self) -> None:
        if self._active_driver == "local_audio":
            if self.audio.is_playing:
                self.audio.pause()
                self.mpris_exporter.update_state(status="Paused")
            else:
                self.audio.play()
                self.mpris_exporter.update_state(status="Playing")
            self.bridge.stateChanged.emit()
        elif self._active_driver in ("stream_sync", "ytm_video") and self._music_svc is not None:
            await self._music_svc.mpris.play_pause()

    async def seek_ratio(self, ratio: float) -> None:
        r = max(0.0, min(1.0, float(ratio)))
        dur = self.active_duration_ms
        if dur <= 0:
            return
        pos_ms = int(round(r * dur))
        if self._active_driver == "local_audio":
            self.audio.seek_ms(pos_ms)
            self.mpris_exporter.emit_seeked(pos_ms * 1000)
            self.bridge.progressChanged.emit()
        elif self._active_driver in ("stream_sync", "ytm_video") and self._music_svc is not None:
            await self._music_svc.mpris.set_position(pos_ms * 1000)

    async def stop_playback(self, *, resume_stream: bool = False) -> None:
        orig_bus = self.intercepted_bus_name
        self.audio.stop()
        self.sync_clock.reset(0.0, playing=False)
        self._teardown_ytm_video(hide_if_empty=False)
        self.renderer.hide_wallpaper(immediate=False)
        await self.mpris_exporter.deactivate()
        self.active_entry = None
        self.active_storyboard = None
        self._active_driver = "none"
        self.intercepted_bus_name = ""
        self.intercepted_source = ""
        self.intercepted_track_key = ""
        self.schedule(self._sync_extension_video_config())
        if resume_stream and orig_bus:
            await self._send_mpris_command_to_bus(orig_bus, "play")
        self._notify_music_widget_badge()
        self.bridge.stateChanged.emit()
        self.bridge.progressChanged.emit()

    async def release_interception_to_stream(self, *, call_play: bool = True) -> None:
        """Hand control back to YouTube Music / Spotify / Deezer without re-intercepting this track."""
        if self.intercepted_track_key:
            self._released_track_key = self.intercepted_track_key
        orig_bus = self.intercepted_bus_name
        orig_source = self.intercepted_source
        await self.stop_playback(resume_stream=False)
        await self._sync_volume_back_to_stream(orig_bus, orig_source)
        if call_play and orig_bus:
            await asyncio.sleep(0.08)
            await self._send_mpris_command_to_bus(orig_bus, "play")
        self.status_message = "Returned control to streaming player"
        self.bridge.stateChanged.emit()

    # -- MPRIS2 Exporter Callbacks ----------------------------------------
    async def _mpris_play(self) -> None:
        if self._active_driver == "local_audio":
            self.audio.play()
            self.mpris_exporter.update_state(status="Playing")
            self.bridge.stateChanged.emit()

    async def _mpris_pause(self) -> None:
        if self._active_driver == "local_audio":
            self.audio.pause()
            self.mpris_exporter.update_state(status="Paused")
            self.bridge.stateChanged.emit()

    async def _mpris_next(self) -> None:
        orig_bus = self.intercepted_bus_name
        orig_source = self.intercepted_source
        prev_key = self.intercepted_track_key
        if orig_bus:
            await self._advance_intercepted_stream(orig_bus, orig_source, prev_key, direction="next")
            return
        # Manual mode -> advance to next storyboarded beatmap in library
        sb_entries = [e for e in self.library.entries if e.has_storyboard]
        if sb_entries and self.active_entry is not None:
            ids = [e.entry_id for e in sb_entries]
            idx = (ids.index(self.active_entry.entry_id) + 1) % len(sb_entries) if self.active_entry.entry_id in ids else 0
            await self._play_manual_entry(sb_entries[idx])

    async def _mpris_previous(self) -> None:
        if self.current_position_ms() > 3000 and self._active_driver == "local_audio":
            self.audio.seek_ms(0)
            self.mpris_exporter.emit_seeked(0)
            self.bridge.progressChanged.emit()
            return
        orig_bus = self.intercepted_bus_name
        orig_source = self.intercepted_source
        prev_key = self.intercepted_track_key
        if orig_bus:
            await self._advance_intercepted_stream(orig_bus, orig_source, prev_key, direction="previous")
            return
        sb_entries = [e for e in self.library.entries if e.has_storyboard]
        if sb_entries and self.active_entry is not None:
            ids = [e.entry_id for e in sb_entries]
            idx = (ids.index(self.active_entry.entry_id) - 1) % len(sb_entries) if self.active_entry.entry_id in ids else 0
            await self._play_manual_entry(sb_entries[idx])

    async def _mpris_seek_offset(self, offset_us: int) -> None:
        if self._active_driver == "local_audio":
            target = max(0, self.current_position_ms() + int(offset_us // 1000))
            self.audio.seek_ms(target)
            self.mpris_exporter.emit_seeked(target * 1000)
            self.bridge.progressChanged.emit()

    async def _mpris_set_position(self, position_us: int) -> None:
        if self._active_driver == "local_audio":
            target = max(0, int(position_us // 1000))
            self.audio.seek_ms(target)
            self.mpris_exporter.emit_seeked(target * 1000)
            self.bridge.progressChanged.emit()

    async def _mpris_set_volume(self, volume: float) -> None:
        clamped = max(0.0, min(1.0, float(volume)))
        # Avoid double-attenuation if MusicPlayerService is currently ducked
        user_vol = clamped
        if self._music_svc is not None:
            duck = float(getattr(self._music_svc, "duck_gain", 1.0))
            if duck < 0.999:
                user_vol = float(getattr(self._music_svc, "user_volume", clamped))
        self.audio.set_volume(user_vol)
        self.mpris_exporter.update_state(volume=clamped)

    async def _mpris_set_shuffle(self, enabled: bool) -> None:
        self._stream_shuffle = bool(enabled)
        self.mpris_exporter.update_state(shuffle=self._stream_shuffle)
        if self.intercepted_source == "youtube_music" and self._music_svc is not None:
            bridge = getattr(self._music_svc, "browser_bridge", None)
            if bridge is not None and getattr(bridge, "has_connected_tab", False):
                with contextlib.suppress(Exception):
                    await bridge.send_command("toggle_shuffle", preferred_video_id=self._stream_video_id)
                return
        if self.intercepted_bus_name:
            await self._set_mpris_prop_on_bus(self.intercepted_bus_name, "Shuffle", "b", self._stream_shuffle)

    async def _mpris_set_loop_status(self, status: str) -> None:
        self._stream_loop_status = str(status or "None")
        self.mpris_exporter.update_state(loop_status=self._stream_loop_status)
        if self.intercepted_source == "youtube_music" and self._music_svc is not None:
            bridge = getattr(self._music_svc, "browser_bridge", None)
            if bridge is not None and getattr(bridge, "has_connected_tab", False):
                with contextlib.suppress(Exception):
                    await bridge.send_command("cycle_loop", preferred_video_id=self._stream_video_id)
                return
        if self.intercepted_bus_name:
            await self._set_mpris_prop_on_bus(self.intercepted_bus_name, "LoopStatus", "s", self._stream_loop_status)

    def _on_audio_state_changed(self) -> None:
        if self._active_driver == "local_audio":
            dur_us = max(0, self.active_duration_ms) * 1000
            if dur_us > 0 and self.mpris_exporter.metadata.length_us != dur_us:
                m = self.mpris_exporter.metadata
                m.length_us = dur_us
                self.mpris_exporter.update_state(metadata=m)
            self.mpris_exporter.update_state(status=self.audio.playback_status)
        self.bridge.stateChanged.emit()
        self.bridge.progressChanged.emit()

    def _on_audio_ended(self) -> None:
        self.schedule(self._handle_audio_ended_async())

    async def _handle_audio_ended_async(self) -> None:
        orig_bus = self.intercepted_bus_name
        orig_source = self.intercepted_source
        prev_key = self.intercepted_track_key
        if orig_bus and self.auto_advance_playlist:
            await self._advance_intercepted_stream(orig_bus, orig_source, prev_key, direction="next")
        else:
            await self.stop_playback(resume_stream=False)

    # -- Settings & Library Controls --------------------------------------
    async def set_enabled(self, enabled: bool) -> None:
        self.enabled = bool(enabled)
        self._persist_config()
        if not self.enabled:
            await self.stop_playback(resume_stream=False)
        else:
            self._last_evaluated_track_key = ""
            await self._sync_extension_video_config(force=True)
            await self.process_music_state()
        self.bridge.settingsChanged.emit()
        self.bridge.stateChanged.emit()

    async def set_playback_mode(self, mode: str) -> None:
        norm = str(mode or "intercept").strip().lower()
        if norm not in ("intercept", "sync", "manual") or norm == self.playback_mode:
            return
        was_intercepting = self.is_intercepting
        self.playback_mode = norm
        self._last_evaluated_track_key = ""
        self._persist_config()
        if was_intercepting and norm != "intercept":
            await self.release_interception_to_stream(call_play=(norm == "sync"))
        elif norm == "manual" and self._active_driver in ("stream_sync", "ytm_video"):
            await self.stop_playback(resume_stream=False)
        await self._sync_extension_video_config(force=True)
        self.bridge.settingsChanged.emit()
        if norm in ("intercept", "sync"):
            await self.process_music_state()

    def set_source_allowed(self, source: str, allowed: bool) -> None:
        if source in self.source_filters:
            self.source_filters[source] = bool(allowed)
            self._last_evaluated_track_key = ""
            self._persist_config()
            if source == "youtube_music":
                if not self.source_filters["youtube_music"] and self._active_driver == "ytm_video":
                    self.schedule(self.stop_playback(resume_stream=False))
                else:
                    self.schedule(self._sync_extension_video_config(force=True))
            self.bridge.settingsChanged.emit()

    async def set_ytm_video_wallpaper(self, enabled: bool) -> None:
        flag = bool(enabled)
        if flag == self.ytm_video_wallpaper:
            return
        self.ytm_video_wallpaper = flag
        self._last_evaluated_track_key = ""
        self._persist_config()
        if not flag and self._active_driver == "ytm_video":
            await self.stop_playback(resume_stream=False)
        await self._sync_extension_video_config(force=True)
        self.status_message = (
            f"YouTube Music Video Wallpaper: ON (target {self.target_video_resolution_label})"
            if flag
            else "YouTube Music Video Wallpaper: OFF"
        )
        self.bridge.settingsChanged.emit()
        self.bridge.stateChanged.emit()
        if flag and self.enabled and self.playback_mode != "manual":
            await self.process_music_state()

    def set_layer_mode(self, mode: str) -> None:
        norm = "background" if str(mode).strip().lower() == "background" else "bottom"
        self.layer_mode = norm
        self.renderer.set_layer_mode(norm)
        self._persist_config()
        self.bridge.settingsChanged.emit()

    def set_screen_mode(self, mode: str) -> None:
        norm = str(mode or "auto").strip() or "auto"
        self.screen_mode = norm
        if hasattr(self.renderer, "set_screen_mode"):
            self.renderer.set_screen_mode(norm)
        if self._ytm_video_decoder is not None:
            self._ytm_video_decoder.set_max_output_height(self.target_video_height_px())
        self.schedule(self._sync_extension_video_config(force=True))
        self._persist_config()
        self.status_message = f"Wallpaper display: {self.active_screen_label}"
        self.bridge.settingsChanged.emit()
        self.bridge.stateChanged.emit()

    def cycle_screen_mode(self) -> None:
        modes = (
            self.renderer.available_screen_modes()
            if hasattr(self.renderer, "available_screen_modes")
            else ["auto", "all"]
        )
        if not modes:
            return
        try:
            idx = modes.index(self.screen_mode)
            nxt = modes[(idx + 1) % len(modes)]
        except ValueError:
            nxt = modes[0]
        self.set_screen_mode(nxt)

    def set_fps_divisor(self, divisor: int) -> None:
        d = int(divisor)
        if d not in (1, 2, 4):
            d = 2
        self.fps_divisor = d
        if hasattr(self.renderer, "set_fps_divisor"):
            self.renderer.set_fps_divisor(d)
        if self._ytm_video_decoder is not None:
            self._ytm_video_decoder.set_min_frame_interval_ms(self._target_video_frame_interval_ms())
        self._persist_config()
        self.status_message = f"Wallpaper framerate: {self.fps_label}"
        self.bridge.settingsChanged.emit()
        self.bridge.stateChanged.emit()

    def cycle_fps_divisor(self) -> None:
        order = (4, 2, 1)  # 1/4 -> 1/2 -> 1:1
        try:
            idx = order.index(self.fps_divisor)
            nxt = order[(idx + 1) % len(order)]
        except ValueError:
            nxt = 2
        self.set_fps_divisor(nxt)

    def set_render_scale(self, scale: float) -> None:
        self.render_scale = normalize_render_scale(scale)
        if hasattr(self.renderer, "set_render_scale"):
            self.renderer.set_render_scale(self.render_scale)
        if self._ytm_video_decoder is not None:
            self._ytm_video_decoder.set_max_output_height(self.target_video_height_px())
        self.schedule(self._sync_extension_video_config(force=True))
        self._persist_config()
        self.status_message = (
            f"Render scale: {format_render_scale_label(self.render_scale)} "
            f"(YTM target {self.target_video_resolution_label})"
        )
        self.bridge.settingsChanged.emit()
        self.bridge.stateChanged.emit()

    def cycle_render_scale(self) -> None:
        cur = normalize_render_scale(self.render_scale)
        try:
            idx = RENDER_SCALES.index(cur)
            nxt = RENDER_SCALES[(idx + 1) % len(RENDER_SCALES)]
        except ValueError:
            nxt = RENDER_SCALES[0]
        self.set_render_scale(nxt)

    def toggle_render_scale(self) -> None:
        self.cycle_render_scale()

    def set_use_atlas(self, enabled: bool) -> None:
        self.use_atlas = bool(enabled)
        if hasattr(self.renderer, "set_use_atlas"):
            self.renderer.set_use_atlas(self.use_atlas)
        self._persist_config()
        self.status_message = f"GPU Sprite Atlas: {'ON' if self.use_atlas else 'OFF'}"
        self.bridge.settingsChanged.emit()
        self.bridge.stateChanged.emit()

    def set_use_scissor(self, enabled: bool) -> None:
        self.use_scissor = bool(enabled)
        if hasattr(self.renderer, "set_use_scissor"):
            self.renderer.set_use_scissor(self.use_scissor)
        self._persist_config()
        self.status_message = f"Partial-Occlusion Scissor: {'ON' if self.use_scissor else 'OFF'}"
        self.bridge.settingsChanged.emit()
        self.bridge.stateChanged.emit()

    def set_pause_on_occluded(self, enabled: bool) -> None:
        self.pause_on_occluded = bool(enabled)
        if hasattr(self.renderer, "set_occlusion_policy"):
            self.renderer.set_occlusion_policy(
                hide_on_fullscreen=self.hide_on_fullscreen,
                pause_on_occluded=self.pause_on_occluded,
            )
        self._persist_config()
        self.bridge.settingsChanged.emit()

    def set_dim_amount(self, dim: float) -> None:
        self.dim_amount = max(0.0, min(0.85, float(dim)))
        self.renderer.set_dim_amount(self.dim_amount)
        self._persist_config()
        self.bridge.settingsChanged.emit()

    def set_video_enabled(self, enabled: bool) -> None:
        self.video_enabled = bool(enabled)
        self.renderer.set_video_enabled(self.video_enabled)
        self._persist_config()
        self.bridge.settingsChanged.emit()

    def set_sync_offset(self, offset_ms: int) -> None:
        if self.active_entry is not None:
            self.set_entry_sync_offset(self.active_entry.entry_id, offset_ms)
            return
        if self._active_driver == "ytm_video" and self._ytm_video_id:
            clamped = max(_OFFSET_MIN_MS, min(_OFFSET_MAX_MS, int(offset_ms)))
            self._per_map_offsets[f"ytm:{self._ytm_video_id}"] = clamped
            self.sync_clock.set_offset_ms(clamped)
            self._persist_config()
            self.bridge.settingsChanged.emit()

    def nudge_sync_offset(self, delta_ms: int) -> None:
        self.set_sync_offset(int(round(self.current_sync_offset_ms)) + int(delta_ms))

    def set_entry_sync_offset(self, entry_id: str, offset_ms: int) -> None:
        eid = str(entry_id or "").strip()
        if not eid:
            return
        clamped = max(_OFFSET_MIN_MS, min(_OFFSET_MAX_MS, int(offset_ms)))
        self._per_map_offsets[eid] = clamped
        snap = self.current_linkable_snapshot()
        active_key = self.intercepted_track_key or (snap.track_key if snap is not None else "")
        if active_key:
            link = self._manual_links.get(active_key)
            if link is not None and link.get("entry_id") == eid:
                link["offset_ms"] = clamped
        if self.active_entry is not None and self.active_entry.entry_id == eid:
            self.sync_clock.set_offset_ms(clamped)
        self._persist_config()
        self.bridge.settingsChanged.emit()
        self.bridge.libraryChanged.emit()

    def get_entry_link_info(self, entry_id: str) -> dict[str, Any]:
        eid = str(entry_id or "").strip()
        entry = self.library.get_by_id(eid)
        snap = self.current_linkable_snapshot()
        cur_key = snap.track_key if snap is not None else ""
        cur_link = self._manual_links.get(cur_key) if cur_key else None
        is_linked_to_current = bool(cur_link is not None and cur_link.get("entry_id") == eid)

        matching_links = [
            (tk, lv) for tk, lv in self._manual_links.items() if lv.get("entry_id") == eid
        ]
        linked_label = ""
        if is_linked_to_current and cur_link is not None:
            linked_label = str(cur_link.get("track_label") or self._format_snapshot_label(snap)) if snap is not None else str(cur_link.get("track_label") or "")
        elif matching_links:
            linked_label = str(matching_links[0][1].get("track_label") or matching_links[0][0])

        if is_linked_to_current and cur_link is not None:
            offset_ms = int(cur_link.get("offset_ms", 0))
        elif matching_links and not cur_key:
            offset_ms = int(matching_links[0][1].get("offset_ms", 0))
        else:
            offset_ms = int(self._per_map_offsets.get(eid, 0))

        return {
            "entryId": eid,
            "title": entry.display_title if entry is not None else "",
            "artist": entry.display_artist if entry is not None else "",
            "creator": entry.creator if entry is not None else "",
            "canLink": snap is not None,
            "currentTrackKey": cur_key,
            "currentMediaLabel": self._format_snapshot_label(snap) if snap is not None else "No active media detected",
            "isLinkedToCurrent": is_linked_to_current,
            "linkedTracksCount": len(matching_links),
            "linkedTrackLabel": linked_label,
            "offsetMs": offset_ms,
            "isActive": bool(self.active_entry is not None and self.active_entry.entry_id == eid),
        }

    async def link_entry_to_current_media(self, entry_id: str, offset_ms: int = 0) -> bool:
        entry = self.library.get_by_id(str(entry_id or "").strip())
        snap = self.current_linkable_snapshot()
        if entry is None:
            self.status_message = "Storyboard entry not found"
            self.bridge.stateChanged.emit()
            return False
        if snap is None or not snap.track_key:
            self.status_message = "No active media to link right now"
            self.bridge.stateChanged.emit()
            return False

        clamped = max(_OFFSET_MIN_MS, min(_OFFSET_MAX_MS, int(offset_ms)))
        label = self._format_snapshot_label(snap)
        self._manual_links[snap.track_key] = {
            "entry_id": entry.entry_id,
            "offset_ms": clamped,
            "track_label": label,
            "source": snap.source,
        }
        self._per_map_offsets[entry.entry_id] = clamped
        self._released_track_key = ""
        self._last_evaluated_track_key = ""
        self._skip_cooldown_track_key = ""
        self._persist_config()

        if not self.enabled:
            self.enabled = True
            self._persist_config()

        # Activate immediately so the user can watch & fine-tune timing live!
        if (
            self.active_entry is not None
            and self.active_entry.entry_id == entry.entry_id
            and self.intercepted_track_key == snap.track_key
        ):
            self.sync_clock.set_offset_ms(clamped)
            self.renderer.show_wallpaper()
        elif (
            self.playback_mode == "intercept"
            and (snap.is_playing or (self.is_intercepting and self.intercepted_track_key == snap.track_key))
            and snap.is_allowed_music_source
            and entry.audio_path is not None
            and entry.audio_path.is_file()
        ):
            await self._intercept_with_entry(entry, snap, 1.0)
        else:
            await self._start_stream_sync_entry(entry, snap)
            self.renderer.show_wallpaper()

        self.status_message = f"Linked '{entry.display_title}' ({clamped:+d}ms)"
        self.bridge.settingsChanged.emit()
        self.bridge.stateChanged.emit()
        self.bridge.libraryChanged.emit()
        return True

    async def unlink_entry(self, entry_id: str, *, current_only: bool = True) -> bool:
        eid = str(entry_id or "").strip()
        if not eid:
            return False
        snap = self.current_linkable_snapshot()
        removed = False
        if current_only and snap is not None and snap.track_key:
            cur = self._manual_links.get(snap.track_key)
            if cur is not None and cur.get("entry_id") == eid:
                self._manual_links.pop(snap.track_key, None)
                removed = True
        if not removed and not current_only:
            for tk in [k for k, v in self._manual_links.items() if v.get("entry_id") == eid]:
                self._manual_links.pop(tk, None)
                removed = True
        if not removed:
            return False

        self._last_evaluated_track_key = ""
        self._persist_config()
        self.status_message = "Removed manual media link"
        self.bridge.settingsChanged.emit()
        self.bridge.libraryChanged.emit()
        if (
            self._active_driver == "stream_sync"
            and self.active_entry is not None
            and self.active_entry.entry_id == eid
            and snap is not None
            and self.intercepted_track_key == snap.track_key
        ):
            await self.process_music_state(snapshot_override=snap)
        else:
            self.bridge.stateChanged.emit()
        return True

    async def unlink_current_media(self) -> bool:
        snap = self.current_linkable_snapshot()
        if snap is None or not snap.track_key:
            return False
        link = self._manual_links.get(snap.track_key)
        if link is None:
            return False
        return await self.unlink_entry(str(link.get("entry_id", "")), current_only=True)

    def set_search_query(self, query: str) -> None:
        self.search_query = str(query or "")
        self.bridge.libraryChanged.emit()

    def get_filtered_ui_entries(self) -> list[dict[str, Any]]:
        q = self.search_query.strip().lower()
        snap = self.current_linkable_snapshot()
        cur_key = snap.track_key if snap is not None else ""
        cur_link = self._manual_links.get(cur_key) if cur_key else None
        cur_linked_eid = str(cur_link.get("entry_id", "")) if cur_link is not None else ""

        links_by_eid: dict[str, dict[str, Any]] = {}
        for lv in self._manual_links.values():
            eid_l = str(lv.get("entry_id", ""))
            if eid_l and eid_l not in links_by_eid:
                links_by_eid[eid_l] = lv

        out: list[dict[str, Any]] = []
        for entry in self.library.entries:
            if not entry.has_storyboard and not (self.allow_video_only and entry.has_video):
                continue
            if q:
                hay = f"{entry.title} {entry.title_unicode} {entry.artist} {entry.artist_unicode} {entry.creator}".lower()
                if q not in hay:
                    continue
            row = entry.to_ui_dict()
            is_cur_linked = bool(cur_linked_eid and entry.entry_id == cur_linked_eid)
            any_link = links_by_eid.get(entry.entry_id)
            if is_cur_linked and cur_link is not None:
                saved_off = int(cur_link.get("offset_ms", 0))
                link_lbl = str(cur_link.get("track_label", "") or "")
            elif any_link is not None:
                saved_off = int(any_link.get("offset_ms", 0))
                link_lbl = str(any_link.get("track_label", "") or "")
            else:
                saved_off = int(self._per_map_offsets.get(entry.entry_id, 0))
                link_lbl = ""
            row["isLinkedToCurrent"] = is_cur_linked
            row["hasAnyLink"] = any_link is not None
            row["linkedTrackLabel"] = link_lbl
            row["savedOffsetMs"] = saved_off
            out.append(row)
            if len(out) >= 120:
                break
        return out

    def _custom_folder_signature(self) -> tuple[int, int]:
        folder = self.library.custom_folder
        try:
            st = folder.stat()
            count = sum(1 for _ in folder.iterdir())
            return (int(st.st_mtime_ns), count)
        except OSError:
            return (0, 0)

    def open_storyboards_folder(self) -> bool:
        folder = self.library.ensure_custom_folder()
        opener = shutil.which("xdg-open")
        if opener:
            try:
                subprocess.Popen(
                    [opener, str(folder)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
                self.status_message = f"Opened {folder}"
                self.bridge.stateChanged.emit()
                return True
            except Exception:
                logger.debug("xdg-open failed for %s", folder, exc_info=True)
        self.status_message = f"Folder: {folder}"
        self.bridge.stateChanged.emit()
        return False

    async def refresh_library(self, *, sync_lazer: bool = False) -> int:
        if self.is_scanning:
            return len(self.library.entries)
        self.is_scanning = True
        self.status_message = "Syncing osu!lazer client.realm..." if sync_lazer else "Scanning storyboards..."
        self.bridge.libraryChanged.emit()
        self.bridge.stateChanged.emit()
        try:
            entries = await self.library.refresh(sync_lazer=sync_lazer)
            sb_cnt = sum(1 for e in entries if e.has_storyboard)
            self.status_message = f"Indexed {sb_cnt} storyboard(s) across {len(entries)} beatmap(s)"
            self._last_evaluated_track_key = ""
            return len(entries)
        finally:
            self.is_scanning = False
            self.bridge.libraryChanged.emit()
            self.bridge.stateChanged.emit()

    async def handle_action(self, action: str, args: dict[str, Any]) -> Any:
        if action == "play_demo":
            await self.play_demo()
            return {"ok": True}
        if action == "stop":
            await self.stop_playback(resume_stream=False)
            return {"ok": True}
        if action == "sync_lazer":
            cnt = await self.refresh_library(sync_lazer=True)
            return {"ok": True, "count": cnt}
        if action == "rescan":
            cnt = await self.refresh_library(sync_lazer=False)
            return {"ok": True, "count": cnt}
        if action == "open_folder":
            return {"ok": self.open_storyboards_folder()}
        return await super().handle_action(action, args)
