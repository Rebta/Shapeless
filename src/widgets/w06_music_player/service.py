"""Widget 06 (Music Player) Backend Service & PySide6 QML Bridge."""
from __future__ import annotations

import asyncio
import colorsys
import contextlib
import hashlib
import logging
import os
import re
import time
from collections.abc import Callable, Coroutine
from pathlib import Path
from typing import TYPE_CHECKING, Any

import aiohttp
from PySide6.QtCore import Property, QObject, Qt, QUrl, Signal, Slot
from PySide6.QtGui import QColor, QImage

from core.daemon.plugin_api import BaseWidgetService
from widgets.w06_music_player.browser_bridge import (
    DEFAULT_BRIDGE_PORT,
    BrowserBridgeServer,
    BrowserMediaState,
)
from widgets.w06_music_player.cava_bridge import CavaBridge
from widgets.w06_music_player.lyrics_client import (
    LyricsClient,
    LyricsResult,
    clean_track_title,
    make_cache_key,
    resolve_active_line_index,
)
from widgets.w06_music_player.mpris_client import MprisClient, MprisTrackState

if TYPE_CHECKING:
    from core.daemon.daemon import CoreDaemon

logger = logging.getLogger(__name__)

YOUTUBE_RATE_URL = "https://www.googleapis.com/youtube/v3/videos/rate"
YOUTUBE_SEARCH_API_URL = "https://www.googleapis.com/youtube/v3/search"
YOUTUBE_SEARCH_WEB_URL = "https://www.youtube.com/results"
GOOGLE_OAUTH_TOKEN_URL = "https://oauth2.googleapis.com/token"

_BROWSER_TOKENS = ("chromium", "chrome", "firefox", "helium", "brave", "vivaldi", "edge", "opera")
_YT_VIDEO_ID_JSON_RE = re.compile(r'"videoId"\s*:\s*"([A-Za-z0-9_-]{11})"')
_GOOGLE_ART_WH_RE = re.compile(r"=w\d+-h\d+[^&?]*", re.IGNORECASE)
_GOOGLE_ART_S_RE = re.compile(r"=s\d+[^&?]*", re.IGNORECASE)
_YTIMG_ID_RE = re.compile(
    r"https?://(?:i\d*\.ytimg\.com|img\.youtube\.com)/vi(?:_webp)?/([A-Za-z0-9_-]{11})/",
    re.IGNORECASE,
)


def upgrade_artwork_url(url: str) -> str:
    """Rewrite known CDN thumbnail URLs (YouTube Music / Google / YouTube) to high resolution."""
    raw = (url or "").strip()
    if not raw.startswith(("http://", "https://")):
        return ""
    low = raw.lower()
    if "googleusercontent.com" in low or "ggpht.com" in low:
        if _GOOGLE_ART_WH_RE.search(raw):
            return _GOOGLE_ART_WH_RE.sub("=w1080-h1080-l90-rj", raw)
        if _GOOGLE_ART_S_RE.search(raw):
            return _GOOGLE_ART_S_RE.sub("=s1080-l90-rj", raw)
        return raw
    m = _YTIMG_ID_RE.search(raw)
    if m:
        return f"https://i.ytimg.com/vi/{m.group(1)}/maxresdefault.jpg"
    return raw


def build_high_res_art_candidates(
    art_url: str = "",
    youtube_video_id: str = "",
    browser_art_url: str = "",
) -> list[str]:
    """Return prioritized HD artwork download candidates (square YTM art first, then YT HD)."""
    candidates: list[str] = []

    def _add(u: str) -> None:
        clean = (u or "").strip()
        if clean.startswith(("http://", "https://")) and clean not in candidates:
            candidates.append(clean)

    for src in (browser_art_url, art_url):
        if src and src.startswith(("http://", "https://")):
            upgraded = upgrade_artwork_url(src)
            _add(upgraded)
            _add(src)

    vid = (youtube_video_id or "").strip()
    if not vid:
        for src in (browser_art_url, art_url):
            m = _YTIMG_ID_RE.search(src or "")
            if m:
                vid = m.group(1)
                break
    if len(vid) == 11:
        _add(f"https://i.ytimg.com/vi/{vid}/maxresdefault.jpg")
        _add(f"https://i.ytimg.com/vi/{vid}/sddefault.jpg")
        _add(f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg")

    return candidates


def _format_ms(ms: int) -> str:
    total_sec = max(0, int(ms) // 1000)
    mins, secs = divmod(total_sec, 60)
    return f"{mins:02d}:{secs:02d}"


def _is_browser_player(bus_name: str, player_name: str = "") -> bool:
    combined = f"{bus_name} {player_name}".lower()
    return any(tok in combined for tok in _BROWSER_TOKENS)


def _read_music_color_mode(cfg: dict[str, Any] | None) -> str:
    if not isinstance(cfg, dict):
        return "kde"
    music_cfg = cfg.get("music")
    if not isinstance(music_cfg, dict):
        return "kde"
    mode = str(music_cfg.get("color_mode", "kde")).strip().lower()
    return mode if mode in ("kde", "album") else "kde"


def _read_media_tint_intensity(cfg: dict[str, Any] | None) -> float:
    if not isinstance(cfg, dict):
        return 0.42
    app_cfg = cfg.get("appearance")
    if not isinstance(app_cfg, dict):
        return 0.42
    try:
        val = float(app_cfg.get("media_tint_intensity", 0.42))
    except (TypeError, ValueError):
        return 0.42
    if val != val:
        return 0.42
    return max(0.0, min(1.0, val))


def _resolve_local_art_path(art_url: str) -> Path | None:
    raw = (art_url or "").strip()
    if not raw:
        return None
    if raw.startswith("file://"):
        local = QUrl(raw).toLocalFile()
        if local:
            p = Path(local)
            return p if p.is_file() else None
        raw = raw[7:]
    p = Path(raw)
    return p if p.is_file() else None


def _make_accent_and_tint(r: float, g: float, b: float) -> tuple[QColor, QColor]:
    h_hls, l_hls, s_hls = colorsys.rgb_to_hls(r, g, b)

    # Vivid UI accent readable against dark glass
    acc_s = max(0.58, min(0.98, s_hls * 1.28)) if s_hls >= 0.10 else min(0.20, s_hls)
    acc_l = max(0.55, min(0.74, l_hls if l_hls > 0.35 else 0.62))
    ar, ag, ab = colorsys.hls_to_rgb(h_hls, acc_l, acc_s)
    accent = QColor(round(ar * 255), round(ag * 255), round(ab * 255), 255)

    # Balanced jewel-toned glass tint scaled cleanly by the Settings Media Tint Intensity slider
    tint_s = max(0.38, min(0.88, s_hls * 1.12)) if s_hls >= 0.10 else min(0.16, s_hls)
    tint_l = max(0.20, min(0.40, 0.22 + 0.18 * min(1.0, l_hls)))
    tr, tg, tb = colorsys.hls_to_rgb(h_hls, tint_l, tint_s)
    bg_tint = QColor(round(tr * 255), round(tg * 255), round(tb * 255), round(0.56 * 255))
    return accent, bg_tint


def _hue_distance_deg(h1: float, h2: float) -> float:
    d = abs(h1 - h2) % 360.0
    return min(d, 360.0 - d)


def extract_art_palette(art_url: str) -> dict[str, Any] | None:
    """Detect distinct chromatic accents and their (x, y) spatial positions in an album cover.

    Returns:
      {
        "mode": "mono" | "linear" | "mesh",
        "accent": QColor,
        "bg_tint": QColor,
        "accents": [{"color": "#rrggbb", "tint": "#rrggbb", "x": 0..1, "y": 0..1, "weight": 0..1}, ...]
      }
      - 0-1 distinct accents -> "mono" (single mono accent)
      - 2 distinct accents   -> "linear" (vertical gradient sorted top-to-bottom by album y)
      - 3+ distinct accents  -> "mesh" (multi-point spatial gradient anchored at album (x, y) centroids)
    """
    path = _resolve_local_art_path(art_url)
    if path is None:
        return None

    img = QImage(str(path))
    if img.isNull() or img.width() <= 0 or img.height() <= 0:
        return None

    small = img.scaled(
        36,
        36,
        Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    ).convertToFormat(QImage.Format.Format_RGBA8888)

    w, h = small.width(), small.height()

    # 1. Detect content bounding box to ignore YouTube black letterbox bars
    min_x, max_x = w, -1
    min_y, max_y = h, -1
    pixels: list[tuple[int, int, float, float, float, float, float, float]] = []
    fallback_r = fallback_g = fallback_b = fallback_n = 0.0

    for y in range(h):
        for x in range(w):
            c = small.pixelColor(x, y)
            if c.alpha() < 128:
                continue
            r = c.red() / 255.0
            g = c.green() / 255.0
            b = c.blue() / 255.0
            hue, sat, val = colorsys.rgb_to_hsv(r, g, b)
            fallback_r += r
            fallback_g += g
            fallback_b += b
            fallback_n += 1.0
            if val < 0.07:
                continue
            if x < min_x:
                min_x = x
            if x > max_x:
                max_x = x
            if y < min_y:
                min_y = y
            if y > max_y:
                max_y = y
            pixels.append((x, y, r, g, b, hue, sat, val))

    if fallback_n <= 0.0:
        return None

    if max_x <= min_x or max_y <= min_y:
        min_x, max_x, min_y, max_y = 0, w - 1, 0, h - 1
    span_x = float(max(1, max_x - min_x))
    span_y = float(max(1, max_y - min_y))

    # 2. Quantize chromatic pixels into 18 hue bins (20 deg each) with spatial centroids
    num_bins = 18
    bin_w = [0.0] * num_bins
    bin_rgb = [[0.0, 0.0, 0.0] for _ in range(num_bins)]
    bin_xy = [[0.0, 0.0] for _ in range(num_bins)]
    bin_count = [0] * num_bins

    avg_r = avg_g = avg_b = avg_w = 0.0
    valid_count = 0

    for x, y, r, g, b, hue, sat, val in pixels:
        if val > 0.97 and sat < 0.08:
            continue
        valid_count += 1
        nx = max(0.0, min(1.0, (x - min_x) / span_x))
        ny = max(0.0, min(1.0, (y - min_y) / span_y))

        pw = 0.25 + 1.5 * sat
        avg_r += r * pw
        avg_g += g * pw
        avg_b += b * pw
        avg_w += pw

        if sat >= 0.24 and val >= 0.12:
            idx = int((hue % 1.0) * num_bins) % num_bins
            cw = (sat ** 1.5) * (0.35 + 0.65 * val)
            bin_w[idx] += cw
            bin_rgb[idx][0] += r * cw
            bin_rgb[idx][1] += g * cw
            bin_rgb[idx][2] += b * cw
            bin_xy[idx][0] += nx * cw
            bin_xy[idx][1] += ny * cw
            bin_count[idx] += 1

    # 3. Greedily form distinct hue clusters (merging bins within 34 deg of each cluster peak)
    remaining = set(i for i in range(num_bins) if bin_w[i] > 0.0)
    clusters: list[dict[str, float]] = []
    min_pixel_threshold = max(8, int(valid_count * 0.03))

    while remaining:
        peak = max(remaining, key=lambda i: bin_w[i])
        peak_deg = (peak + 0.5) * (360.0 / num_bins)
        members = [
            i for i in list(remaining)
            if _hue_distance_deg((i + 0.5) * (360.0 / num_bins), peak_deg) <= 34.0
        ]
        for m in members:
            remaining.discard(m)

        tw = sum(bin_w[m] for m in members)
        tc = sum(bin_count[m] for m in members)
        if tw <= 0.0 or tc < min_pixel_threshold:
            continue

        cr = sum(bin_rgb[m][0] for m in members) / tw
        cg = sum(bin_rgb[m][1] for m in members) / tw
        cb = sum(bin_rgb[m][2] for m in members) / tw
        cx = sum(bin_xy[m][0] for m in members) / tw
        cy = sum(bin_xy[m][1] for m in members) / tw
        ch, _cs, _cv = colorsys.rgb_to_hsv(cr, cg, cb)

        # Avoid keeping two clusters whose final average hues are nearly identical
        if any(_hue_distance_deg(ch * 360.0, c["hue_deg"]) < 36.0 for c in clusters):
            continue

        clusters.append(
            {
                "r": cr,
                "g": cg,
                "b": cb,
                "x": max(0.08, min(0.92, cx)),
                "y": max(0.08, min(0.92, cy)),
                "w": tw,
                "hue_deg": ch * 360.0,
            }
        )

    # Prune minor accent clusters (< 15% of strongest cluster weight)
    if clusters:
        clusters.sort(key=lambda c: c["w"], reverse=True)
        top_w = clusters[0]["w"]
        clusters = [c for c in clusters if c["w"] >= top_w * 0.15][:4]

    # Fallback when monochrome / grayscale artwork has no distinct chromatic cluster
    if not clusters:
        if avg_w > 0.0:
            br, bg, bb = avg_r / avg_w, avg_g / avg_w, avg_b / avg_w
        else:
            br = fallback_r / fallback_n
            bg = fallback_g / fallback_n
            bb = fallback_b / fallback_n
        accent, bg_tint = _make_accent_and_tint(br, bg, bb)
        return {
            "mode": "mono",
            "accent": accent,
            "bg_tint": bg_tint,
            "accents": [
                {
                    "color": accent.name(),
                    "tint": bg_tint.name(),
                    "x": 0.5,
                    "y": 0.5,
                    "weight": 1.0,
                }
            ],
        }

    total_cw = sum(c["w"] for c in clusters) or 1.0
    primary_accent, primary_tint = _make_accent_and_tint(
        clusters[0]["r"], clusters[0]["g"], clusters[0]["b"]
    )

    accent_items: list[dict[str, Any]] = []
    for c in clusters:
        ac, tc = _make_accent_and_tint(c["r"], c["g"], c["b"])
        accent_items.append(
            {
                "color": ac.name(),
                "tint": tc.name(),
                "x": round(c["x"], 3),
                "y": round(c["y"], 3),
                "weight": round(c["w"] / total_cw, 3),
            }
        )

    if len(accent_items) == 1:
        mode = "mono"
    elif len(accent_items) == 2:
        mode = "linear"
        # Order vertically (top color first, bottom color second) to match the album cover
        accent_items.sort(key=lambda item: float(item["y"]))
    else:
        mode = "mesh"

    return {
        "mode": mode,
        "accent": primary_accent,
        "bg_tint": primary_tint,
        "accents": accent_items,
    }


def extract_art_colors(art_url: str) -> tuple[QColor, QColor] | None:
    """Backward-compatible wrapper returning (primary_accent, primary_bg_tint)."""
    pal = extract_art_palette(art_url)
    if pal is None:
        return None
    return pal["accent"], pal["bg_tint"]


class MusicService(QObject):
    """PySide6 QObject bridge exposed to ``MusicWidget.qml`` as ``MusicService``."""

    stateChanged = Signal()
    cavaChanged = Signal()
    lyricsChanged = Signal()
    layoutChanged = Signal()
    volumeChanged = Signal()
    sinksChanged = Signal()
    themeChanged = Signal()
    fullscreenChanged = Signal()

    def __init__(self, service: "MusicPlayerService", parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._svc = service

    # ------------------------------------------------------------------
    # Playback & Metadata Properties
    # ------------------------------------------------------------------

    @Property(bool, notify=stateChanged)
    def hasPlayer(self) -> bool:
        return self._svc.mpris.state.has_player

    @Property(str, notify=stateChanged)
    def playerName(self) -> str:
        return self._svc.mpris.state.player_name or "No Player"

    @Property(str, notify=stateChanged)
    def playbackStatus(self) -> str:
        return self._svc.mpris.state.playback_status

    @Property(bool, notify=stateChanged)
    def isPlaying(self) -> bool:
        return self._svc.mpris.state.is_playing

    @Property(str, notify=stateChanged)
    def title(self) -> str:
        return self._svc.mpris.state.title or "Nothing Playing"

    @Property(str, notify=stateChanged)
    def artist(self) -> str:
        return self._svc.mpris.state.artist or "No media playing"

    @Property(str, notify=stateChanged)
    def album(self) -> str:
        return self._svc.mpris.state.album

    @Property(str, notify=stateChanged)
    def artUrl(self) -> str:
        st = self._svc.mpris.state
        return st.art_local_path or st.art_url

    @Property(str, notify=stateChanged)
    def highResArtUrl(self) -> str:  # noqa: N802
        return self._svc.high_res_art_url or self.artUrl

    @Property(str, notify=stateChanged)
    def youtubeVideoId(self) -> str:
        return self._svc.mpris.state.youtube_video_id

    @Property(str, notify=stateChanged)
    def codecInfo(self) -> str:
        return self._svc.mpris.state.codec_info or (
            "MPRIS2" if self._svc.mpris.state.has_player else "IDLE"
        )

    @Property(int, notify=stateChanged)
    def positionMs(self) -> int:
        return max(0, self._svc.mpris.state.position_us // 1000)

    @Property(int, notify=stateChanged)
    def durationMs(self) -> int:
        return max(0, self._svc.mpris.state.length_us // 1000)

    @Property(float, notify=stateChanged)
    def progress(self) -> float:
        dur = self._svc.mpris.state.length_us
        if dur <= 0:
            return 0.0
        return max(0.0, min(1.0, self._svc.mpris.state.position_us / dur))

    @Property(str, notify=stateChanged)
    def elapsedText(self) -> str:
        return _format_ms(self.positionMs)

    @Property(str, notify=stateChanged)
    def totalText(self) -> str:
        return _format_ms(self.durationMs)

    @Property(str, notify=stateChanged)
    def remainingText(self) -> str:
        rem = max(0, self.durationMs - self.positionMs)
        return f"-{_format_ms(rem)}"

    @Property(bool, notify=stateChanged)
    def shuffle(self) -> bool:
        return self._svc.mpris.state.shuffle

    @Property(bool, notify=stateChanged)
    def shuffleEnabled(self) -> bool:
        return self._svc.mpris.state.shuffle

    @Property(str, notify=stateChanged)
    def loopStatus(self) -> str:
        return self._svc.mpris.state.loop_status

    @Property(bool, notify=stateChanged)
    def liked(self) -> bool:
        return self._svc.is_current_track_liked()

    @Property(bool, notify=stateChanged)
    def isLiked(self) -> bool:
        return self._svc.is_current_track_liked()

    @Property(str, notify=stateChanged)
    def likeStatusMessage(self) -> str:
        return self._svc.like_status_message

    @Property(str, notify=themeChanged)
    def colorMode(self) -> str:  # noqa: N802
        return self._svc.color_mode

    @Property(bool, notify=themeChanged)
    def useAlbumColors(self) -> bool:  # noqa: N802
        return self._svc.use_album_colors

    @Property(QColor, notify=themeChanged)
    def albumAccentColor(self) -> QColor:  # noqa: N802
        return QColor(self._svc.album_accent_color)

    @Property(QColor, notify=themeChanged)
    def albumBgTint(self) -> QColor:  # noqa: N802
        return QColor(self._svc.album_bg_tint)

    @Property(str, notify=themeChanged)
    def albumAccentMode(self) -> str:  # noqa: N802
        return self._svc.album_accent_mode

    @Property(float, notify=themeChanged)
    def mediaTintIntensity(self) -> float:  # noqa: N802
        return float(self._svc.media_tint_intensity)

    @Property("QVariantList", notify=themeChanged)
    def albumAccents(self) -> list[dict[str, Any]]:  # noqa: N802
        return list(self._svc.album_accents)

    # ------------------------------------------------------------------
    # Volume & Ducking Properties
    # ------------------------------------------------------------------

    @Property(float, notify=volumeChanged)
    def volume(self) -> float:
        return self._svc.user_volume

    @Property(float, notify=volumeChanged)
    def effectiveVolume(self) -> float:
        return self._svc.effective_volume

    @Property(float, notify=volumeChanged)
    def duckGain(self) -> float:
        return self._svc.duck_gain

    @Property(bool, notify=volumeChanged)
    def isDucked(self) -> bool:
        return self._svc.duck_gain < 0.999

    # ------------------------------------------------------------------
    # CAVA Spectrum Properties
    # ------------------------------------------------------------------

    @Property("QVariantList", notify=cavaChanged)
    def cavaBars(self) -> list[int]:
        return self._svc.cava.bars

    # ------------------------------------------------------------------
    # Lyrics (Right Mitosis W2) Properties
    # ------------------------------------------------------------------

    @Property(bool, notify=lyricsChanged)
    def lyricsOpen(self) -> bool:
        return self._svc.lyrics_open

    @Property(bool, notify=lyricsChanged)
    def lyricsLoading(self) -> bool:
        return self._svc.lyrics_loading

    @Property(bool, notify=lyricsChanged)
    def lyricsSynced(self) -> bool:
        res = self._svc.current_lyrics
        return bool(res and res.synced)

    @Property(str, notify=lyricsChanged)
    def lyricsSource(self) -> str:
        res = self._svc.current_lyrics
        return res.source if res is not None else ""

    @Property("QVariantList", notify=lyricsChanged)
    def lyricsLines(self) -> list[dict[str, Any]]:
        res = self._svc.current_lyrics
        if res is None:
            return []
        return [
            {
                "timestampMs": line.timestamp_ms,
                "text": line.text if line.text else "...",
                "timeLabel": line.time_label,
            }
            for line in res.lines
        ]

    @Property(int, notify=lyricsChanged)
    def activeLyricIndex(self) -> int:
        return self._svc.active_lyric_index

    @Property(str, notify=lyricsChanged)
    def plainLyrics(self) -> str:
        res = self._svc.current_lyrics
        return res.plain_lyrics if res is not None else ""

    # ------------------------------------------------------------------
    # Spatial / Layout Properties
    # ------------------------------------------------------------------

    @Property(bool, notify=layoutChanged)
    def isCompact(self) -> bool:
        return self._svc.is_compact

    @Property(bool, notify=layoutChanged)
    def isForcedTucked(self) -> bool:
        return self._svc.is_forced_tucked

    @Property(str, notify=layoutChanged)
    def layoutMode(self) -> str:
        return self._svc.layout_mode

    @Property(str, notify=layoutChanged)
    def tuckReason(self) -> str:
        return self._svc.tuck_reason

    @Property(bool, notify=fullscreenChanged)
    def isFullscreen(self) -> bool:
        return self._svc.is_fullscreen

    @Property(bool, notify=stateChanged)
    def hasStoryboardAddon(self) -> bool:  # noqa: N802
        return "ext_osu_storyboard" in self._svc.daemon.plugins

    @Property(bool, notify=stateChanged)
    def storyboardActive(self) -> bool:  # noqa: N802
        sb = self._svc.daemon.services.get("ext_osu_storyboard")
        return bool(sb is not None and getattr(sb, "active_entry", None) is not None)

    # ------------------------------------------------------------------
    # PipeWire Sinks Properties
    # ------------------------------------------------------------------

    @Property(str, notify=sinksChanged)
    def activeSinkName(self) -> str:
        for sink in self._svc.sinks:
            if sink.get("is_default"):
                return str(sink.get("name", "Audio Output"))
        return "Audio Output"

    @Property("QVariantList", notify=sinksChanged)
    def sinks(self) -> list[dict[str, Any]]:
        return list(self._svc.sinks)

    # ------------------------------------------------------------------
    # QML Slots
    # ------------------------------------------------------------------

    @Slot()
    def playPause(self) -> None:
        self._svc.schedule_action("play_pause", {})

    @Slot()
    def nextTrack(self) -> None:
        self._svc.schedule_action("next", {})

    @Slot()
    def prevTrack(self) -> None:
        self._svc.schedule_action("prev", {})

    @Slot(float)
    def seekToProgress(self, ratio: float) -> None:
        self._svc.schedule_action("seek_progress", {"ratio": float(ratio)})

    @Slot(int)
    def seekMs(self, position_ms: int) -> None:
        self._svc.schedule_action("seek_ms", {"position_ms": int(position_ms)})

    @Slot(float)
    def setVolume(self, volume: float) -> None:
        self._svc.schedule_action("set_volume", {"volume": float(volume)})

    @Slot()
    def toggleShuffle(self) -> None:
        self._svc.schedule_action("toggle_shuffle", {})

    @Slot()
    def cycleLoop(self) -> None:
        self._svc.schedule_action("cycle_loop", {})

    @Slot()
    def toggleLiked(self) -> None:
        self._svc.schedule_action("toggle_liked", {})

    @Slot()
    def toggleLike(self) -> None:
        self._svc.schedule_action("toggle_liked", {})

    @Slot()
    def toggleLyrics(self) -> None:
        self._svc.schedule_action("toggle_lyrics", {})

    @Slot(bool)
    def setLyricsOpen(self, open_drawer: bool) -> None:
        self._svc.schedule_action("set_lyrics_open", {"open": bool(open_drawer)})

    @Slot()
    def toggleCompact(self) -> None:
        self._svc.schedule_action("toggle_compact", {})

    @Slot()
    def toggleFullscreen(self) -> None:
        self._svc.schedule_action("toggle_fullscreen", {})

    @Slot(bool)
    def setFullscreen(self, enabled: bool) -> None:
        self._svc.schedule_action("set_fullscreen", {"enabled": bool(enabled)})

    @Slot()
    def cycleOutputSink(self) -> None:
        self._svc.schedule_action("cycle_sink", {})

    @Slot(int)
    def selectOutputSink(self, sink_id: int) -> None:
        self._svc.schedule_action("select_sink", {"sink_id": int(sink_id)})

    @Slot()
    def toggleStoryboardWidget(self) -> None:  # noqa: N802
        self._svc.schedule_action("toggle_storyboard_widget", {})


class MusicPlayerService(BaseWidgetService):
    """Daemon service coordinating MPRIS2, CAVA, multi-source lyrics, SpatialManager, and AudioCoordinator."""

    def __init__(
        self,
        daemon: "CoreDaemon",
        lyrics_cache_path: Path | str | None = None,
        art_cache_dir: Path | None = None,
        browser_bridge_port: int | None = None,
        enable_browser_bridge: bool = True,
    ) -> None:
        super().__init__("06_music_player", daemon)
        self.mpris = MprisClient(
            on_state_changed=self._on_mpris_state,
            art_cache_dir=art_cache_dir,
        )
        self.cava = CavaBridge(on_bars=self._on_cava_bars)
        self.lyrics_client = LyricsClient(
            cache_path=lyrics_cache_path,
            secrets_vault=daemon.secrets_vault,
        )
        if browser_bridge_port is None:
            is_offscreen = os.environ.get("QT_QPA_PLATFORM", "").strip().lower() == "offscreen"
            bridge_port = 0 if is_offscreen else DEFAULT_BRIDGE_PORT
        else:
            bridge_port = int(browser_bridge_port)
        self._enable_browser_bridge = bool(enable_browser_bridge)
        self.browser_bridge = BrowserBridgeServer(
            port=bridge_port,
            on_state_changed=self._on_browser_bridge_state,
            on_gmail_state_changed=self._on_browser_gmail_state,
        )
        self._browser_liked: bool | None = None
        self.qml_bridge = MusicService(self)

        self._user_volume: float = 1.0
        self._duck_gain: float = 1.0
        self._is_compact: bool = False
        self._is_fullscreen: bool = False
        self._is_forced_tucked: bool = False
        self._layout_mode: str = "expanded"
        self._tuck_reason: str = ""
        self._lyrics_open: bool = False
        self._lyrics_open_before_tuck: bool = False
        self._lyrics_loading: bool = False
        self._current_lyrics: LyricsResult | None = None
        self._active_lyric_index: int = -1
        self._last_track_key: str = ""
        self._last_announced_track_key: str = ""
        self._mpris_boot_snapshot_seen: bool = False
        self._liked_tracks: set[str] = self.lyrics_client.cache.get_liked_keys()
        self._like_status_message: str = ""
        self._resolved_video_ids: dict[str, str] = {}
        self._sinks: list[dict[str, Any]] = []

        self._color_mode: str = _read_music_color_mode(daemon.config)
        self._media_tint_intensity: float = _read_media_tint_intensity(daemon.config)
        self._has_album_color: bool = False
        self._album_accent_color: QColor = QColor(daemon.theme_tokens.accentColor)
        self._album_bg_tint: QColor = QColor(20, 23, 36, 56)
        self._album_accent_mode: str = "mono"
        self._album_accents: list[dict[str, Any]] = []
        self._last_art_url: str = ""
        self._art_palette_cache: dict[str, dict[str, Any] | None] = {}
        self._browser_art_url: str = ""
        self._high_res_art_local_path: str = ""
        self._last_hd_art_key: str = ""
        self._hd_art_task: asyncio.Task[None] | None = None
        self._last_local_volume_set_ts: float = 0.0

        self._unsubscribers: list[Callable[[], None]] = []
        self._lyrics_task: asyncio.Task[None] | None = None
        self._background_tasks: set[asyncio.Task[Any]] = set()

    # ------------------------------------------------------------------
    # Accessors
    # ------------------------------------------------------------------

    @property
    def user_volume(self) -> float:
        return self._user_volume

    @property
    def duck_gain(self) -> float:
        return self._duck_gain

    @property
    def effective_volume(self) -> float:
        return max(0.0, min(1.0, self._user_volume * self._duck_gain))

    @property
    def is_compact(self) -> bool:
        return self._is_compact

    @property
    def is_fullscreen(self) -> bool:
        return self._is_fullscreen

    @property
    def is_forced_tucked(self) -> bool:
        return self._is_forced_tucked

    @property
    def layout_mode(self) -> str:
        return self._layout_mode

    @property
    def tuck_reason(self) -> str:
        return self._tuck_reason

    @property
    def lyrics_open(self) -> bool:
        return self._lyrics_open

    @property
    def lyrics_loading(self) -> bool:
        return self._lyrics_loading

    @property
    def current_lyrics(self) -> LyricsResult | None:
        return self._current_lyrics

    @property
    def active_lyric_index(self) -> int:
        return self._active_lyric_index

    @property
    def like_status_message(self) -> str:
        return self._like_status_message

    @property
    def sinks(self) -> list[dict[str, Any]]:
        return self._sinks

    @property
    def color_mode(self) -> str:
        return self._color_mode

    @property
    def media_tint_intensity(self) -> float:
        return self._media_tint_intensity

    def set_media_tint_intensity(self, intensity: float) -> float:
        clamped = max(0.0, min(1.0, float(intensity)))
        if abs(clamped - self._media_tint_intensity) > 1e-4:
            self._media_tint_intensity = clamped
            self.qml_bridge.themeChanged.emit()
        return self._media_tint_intensity

    @property
    def use_album_colors(self) -> bool:
        return self._color_mode == "album" and self._has_album_color

    @property
    def album_accent_color(self) -> QColor:
        return self._album_accent_color

    @property
    def album_bg_tint(self) -> QColor:
        return self._album_bg_tint

    @property
    def album_accent_mode(self) -> str:
        return self._album_accent_mode

    @property
    def album_accents(self) -> list[dict[str, Any]]:
        return self._album_accents

    @property
    def high_res_art_url(self) -> str:
        return self._high_res_art_local_path

    def _schedule_high_res_art_fetch(self, state: MprisTrackState | None = None) -> None:
        st = state or self.mpris.state
        base_art = (st.art_local_path or st.art_url or "").strip()
        browser_art = self._browser_art_url if self._should_use_browser_bridge() else ""
        track_key = self._current_track_key(st)
        vid = st.youtube_video_id or self._resolved_video_ids.get(track_key, "")
        hd_key = f"{base_art}|{browser_art}|{vid}"
        if hd_key == self._last_hd_art_key:
            return
        self._last_hd_art_key = hd_key

        if self._hd_art_task is not None and not self._hd_art_task.done():
            self._hd_art_task.cancel()
        self._high_res_art_local_path = ""

        # If current local art is already high-resolution (>= 600 px) and browser doesn't offer a better square YTM cover
        local_path = _resolve_local_art_path(base_art)
        if local_path is not None and not browser_art:
            img = QImage(str(local_path))
            if not img.isNull() and max(img.width(), img.height()) >= 600:
                self._high_res_art_local_path = base_art
                return

        candidates = build_high_res_art_candidates(
            art_url=st.art_url,
            youtube_video_id=vid,
            browser_art_url=browser_art,
        )
        if not candidates:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._hd_art_task = loop.create_task(self._download_high_res_art(hd_key, candidates))

    async def _download_high_res_art(self, expected_key: str, candidates: list[str]) -> None:
        cache_dir = getattr(self.mpris, "_art_cache_dir", Path.home() / ".cache" / "smart-widgets" / "music_art")
        cache_dir.mkdir(parents=True, exist_ok=True)
        timeout = aiohttp.ClientTimeout(total=6.0)
        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                for url in candidates:
                    digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:24]
                    target = cache_dir / f"hd_{digest}.img"
                    if target.is_file():
                        img = QImage(str(target))
                        if not img.isNull() and max(img.width(), img.height()) >= 480:
                            if self._last_hd_art_key == expected_key:
                                self._high_res_art_local_path = target.as_uri()
                                self.qml_bridge.stateChanged.emit()
                            return
                    try:
                        async with session.get(url) as resp:
                            if resp.status != 200:
                                continue
                            data = await resp.read()
                    except Exception:
                        continue
                    if not data or len(data) < 4096:
                        continue
                    img = QImage()
                    if not img.loadFromData(data):
                        continue
                    # Reject YouTube's 120x90 gray placeholder when maxresdefault does not exist
                    if max(img.width(), img.height()) < 480:
                        continue
                    target.write_bytes(data)
                    if self._last_hd_art_key == expected_key:
                        self._high_res_art_local_path = target.as_uri()
                        self.qml_bridge.stateChanged.emit()
                    return
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.debug("High-res album art download failed", exc_info=True)

    def set_color_mode(self, mode: str) -> str:
        norm = str(mode or "kde").strip().lower()
        if norm not in ("kde", "album"):
            norm = "kde"
        changed = norm != self._color_mode
        self._color_mode = norm
        if norm == "album":
            self._refresh_album_colors(self.mpris.state, force=True)
        if changed:
            self.qml_bridge.themeChanged.emit()
        return self._color_mode

    def _refresh_album_colors(self, state: MprisTrackState, *, force: bool = False) -> None:
        art_url = (state.art_local_path or state.art_url or "").strip()
        if not force and art_url == self._last_art_url:
            return
        self._last_art_url = art_url

        if not art_url:
            if self._has_album_color:
                self._has_album_color = False
                self._album_accent_mode = "mono"
                self._album_accents = []
                self.qml_bridge.themeChanged.emit()
            return

        if art_url in self._art_palette_cache:
            palette = self._art_palette_cache[art_url]
        else:
            palette = extract_art_palette(art_url)
            if palette is not None or _resolve_local_art_path(art_url) is not None:
                if len(self._art_palette_cache) >= 64:
                    self._art_palette_cache.clear()
                self._art_palette_cache[art_url] = palette

        if palette is None:
            if self._has_album_color:
                self._has_album_color = False
                self._album_accent_mode = "mono"
                self._album_accents = []
                self.qml_bridge.themeChanged.emit()
            return

        new_accent: QColor = palette["accent"]
        new_tint: QColor = palette["bg_tint"]
        new_mode: str = str(palette["mode"])
        new_accents: list[dict[str, Any]] = list(palette["accents"])
        changed = (
            not self._has_album_color
            or new_accent != self._album_accent_color
            or new_tint != self._album_bg_tint
            or new_mode != self._album_accent_mode
            or new_accents != self._album_accents
        )
        self._has_album_color = True
        self._album_accent_color = new_accent
        self._album_bg_tint = new_tint
        self._album_accent_mode = new_mode
        self._album_accents = new_accents
        if changed:
            self.qml_bridge.themeChanged.emit()

    def _current_track_key(self, state: MprisTrackState | None = None) -> str:
        st = state or self.mpris.state
        if st.title:
            return make_cache_key(st.artist, st.title)
        if st.youtube_video_id:
            return f"yt::{st.youtube_video_id}"
        return ""

    def is_current_track_liked(self) -> bool:
        if self._should_use_browser_bridge() and self._browser_liked is not None:
            return self._browser_liked
        st = self.mpris.state
        key = self._current_track_key(st)
        if not key and not st.youtube_video_id:
            return False
        if key in self._liked_tracks:
            return True
        return self.lyrics_client.cache.is_liked(key, st.youtube_video_id)

    def _should_use_browser_bridge(self) -> bool:
        if not self.browser_bridge.has_connected_tab:
            return False
        st = self.mpris.state
        if not st.has_player:
            return True
        return _is_browser_player(st.player_bus_name, st.player_name)

    async def _on_browser_bridge_state(self, tab: BrowserMediaState | None) -> None:
        if tab is None:
            self._browser_liked = None
            return
        if not self._should_use_browser_bridge():
            return

        vol_changed = False
        state_changed = False

        # Ignore stale echo polls right after the user dragged the widget slider
        in_echo_cooldown = (time.monotonic() - self._last_local_volume_set_ts) < 0.45
        if not in_echo_cooldown and self._duck_gain >= 0.999 and abs(tab.volume - self._user_volume) > 0.004:
            self._user_volume = tab.volume
            self.mpris.state.volume = tab.volume
            vol_changed = True

        if tab.liked is not None and tab.liked != self._browser_liked:
            self._browser_liked = tab.liked
            state_changed = True

        if tab.shuffle is not None and tab.shuffle != self.mpris.state.shuffle:
            self.mpris.state.shuffle = tab.shuffle
            state_changed = True

        if tab.loop_status is not None and tab.loop_status != self.mpris.state.loop_status:
            self.mpris.state.loop_status = tab.loop_status
            state_changed = True

        if tab.video_id and tab.video_id != self.mpris.state.youtube_video_id:
            self.mpris.state.youtube_video_id = tab.video_id
            state_changed = True

        if tab.art_url and tab.art_url != self._browser_art_url:
            self._browser_art_url = tab.art_url
            self._schedule_high_res_art_fetch(self.mpris.state)
            state_changed = True
        elif tab.video_id and not self._high_res_art_local_path:
            self._schedule_high_res_art_fetch(self.mpris.state)

        if vol_changed:
            self.qml_bridge.volumeChanged.emit()
        if state_changed:
            self.qml_bridge.stateChanged.emit()

    async def _on_browser_gmail_state(self, payload: dict[str, Any]) -> None:
        """Relay Gmail inbox updates from the browser companion extension to Widget 08."""
        await self.daemon.ipc_bus.publish("browser_mail_updated", dict(payload))

    async def _on_browser_mail_refresh(self, _topic: str, _payload: dict[str, Any]) -> None:
        cached = self.browser_bridge.gmail_state
        if cached is not None:
            await self.daemon.ipc_bus.publish("browser_mail_updated", cached)
        await self.browser_bridge.request_gmail_refresh()

    def get_qml_context_objects(self) -> dict[str, Any]:
        return {"MusicService": self.qml_bridge}

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def start(self) -> None:
        self._unsubscribers.append(
            self.daemon.ipc_bus.subscribe("layout_cmd", self._on_layout_cmd)
        )
        self._unsubscribers.append(
            self.daemon.ipc_bus.subscribe("audio_duck_changed", self._on_audio_duck_changed)
        )
        self._unsubscribers.append(
            self.daemon.ipc_bus.subscribe("config_updated", self._on_config_updated)
        )
        self._unsubscribers.append(
            self.daemon.ipc_bus.subscribe("browser_mail_refresh", self._on_browser_mail_refresh)
        )
        self._color_mode = _read_music_color_mode(self.daemon.config)
        self._media_tint_intensity = _read_media_tint_intensity(self.daemon.config)
        self._duck_gain = float(self.daemon.audio_coordinator.current_gain)
        if self._enable_browser_bridge:
            await self.browser_bridge.start()
        await self.mpris.start()
        await self.cava.start()
        await self.refresh_sinks()

    async def stop(self) -> None:
        for unsub in self._unsubscribers:
            unsub()
        self._unsubscribers.clear()

        if self._hd_art_task is not None and not self._hd_art_task.done():
            self._hd_art_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._hd_art_task
        self._hd_art_task = None

        if self._lyrics_task is not None and not self._lyrics_task.done():
            self._lyrics_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._lyrics_task
        self._lyrics_task = None

        for task in list(self._background_tasks):
            if not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
        self._background_tasks.clear()

        await self.browser_bridge.stop()
        await self.cava.stop()
        await self.mpris.stop()
        self.lyrics_client.close()

    # ------------------------------------------------------------------
    # IPC Handlers (SpatialManager + AudioCoordinator)
    # ------------------------------------------------------------------

    async def _on_layout_cmd(self, _topic: str, payload: dict[str, Any]) -> None:
        if payload.get("widget_id") != self.widget_id:
            return
        mode = str(payload.get("mode", "expanded"))
        reason = str(payload.get("reason", ""))
        await self.apply_layout_mode(mode, reason)

    async def apply_layout_mode(self, mode: str, reason: str = "") -> None:
        """Apply layout mode transitions (including SpatialManager ``mini_tucked``)."""
        self._tuck_reason = reason
        if mode == "mini_tucked":
            if not self._is_forced_tucked:
                self._lyrics_open_before_tuck = self._lyrics_open
            self._is_forced_tucked = True
            self._is_compact = True
            self._layout_mode = "mini_tucked"
            self._lyrics_open = False
        elif mode == "compact":
            self._is_forced_tucked = False
            self._is_compact = True
            self._layout_mode = "compact"
            self._lyrics_open = False
        else:
            was_tucked = self._is_forced_tucked
            self._is_forced_tucked = False
            self._is_compact = False
            self._layout_mode = "expanded"
            if was_tucked:
                self._lyrics_open = self._lyrics_open_before_tuck
                self._lyrics_open_before_tuck = False

        self.daemon.spatial_manager.set_widget_mode(self.widget_id, self._layout_mode)
        self.qml_bridge.layoutChanged.emit()
        self.qml_bridge.lyricsChanged.emit()

    async def set_fullscreen(self, enabled: bool) -> bool:
        """Toggle immersive fullscreen visualizer mode (publishes IPC event for shell host)."""
        target = bool(enabled)
        if target and self._is_compact and not self._is_forced_tucked:
            await self.apply_layout_mode("expanded", reason="fullscreen_enter")
        if target:
            self._schedule_high_res_art_fetch(self.mpris.state)
        changed = target != self._is_fullscreen
        self._is_fullscreen = target
        if changed:
            self.qml_bridge.fullscreenChanged.emit()
        await self.daemon.ipc_bus.publish(
            "music_fullscreen_changed",
            {"widget_id": self.widget_id, "enabled": self._is_fullscreen},
        )
        return self._is_fullscreen

    async def _on_audio_duck_changed(self, _topic: str, payload: dict[str, Any]) -> None:
        gain = max(0.0, min(1.0, float(payload.get("gain", 1.0))))
        await self.apply_duck_gain(gain)

    async def _on_config_updated(self, _topic: str, payload: dict[str, Any]) -> None:
        cfg = (
            payload.get("config")
            if isinstance(payload, dict) and isinstance(payload.get("config"), dict)
            else (
                payload
                if isinstance(payload, dict) and ("music" in payload or "appearance" in payload)
                else self.daemon.config
            )
        )
        self.set_color_mode(_read_music_color_mode(cfg))
        self.set_media_tint_intensity(_read_media_tint_intensity(cfg))

    async def apply_duck_gain(self, gain: float) -> float:
        """Scale active MPRIS / browser player volume by ``gain`` while preserving user base volume."""
        self._duck_gain = max(0.0, min(1.0, float(gain)))
        effective = self.effective_volume
        if self._should_use_browser_bridge():
            await self.browser_bridge.send_command(
                "set_volume",
                {"volume": round(effective, 4)},
                preferred_video_id=self.mpris.state.youtube_video_id,
            )
        await self.mpris.set_volume(effective)
        self.qml_bridge.volumeChanged.emit()
        return effective

    # ------------------------------------------------------------------
    # State Sync Callbacks
    # ------------------------------------------------------------------

    async def _on_mpris_state(self, state: MprisTrackState) -> None:
        await self.cava.set_playback_active(state.is_playing)

        in_echo_cooldown = (time.monotonic() - self._last_local_volume_set_ts) < 0.45
        if (
            not in_echo_cooldown
            and self._duck_gain >= 0.999
            and state.has_player
            and not self._should_use_browser_bridge()
        ):
            if abs(state.volume - self._user_volume) > 0.004:
                self._user_volume = state.volume
                self.qml_bridge.volumeChanged.emit()

        track_key = self._current_track_key(state)
        if track_key != self._last_track_key:
            self._last_track_key = track_key
            self._current_lyrics = None
            self._active_lyric_index = -1
            self._like_status_message = ""
            if track_key:
                self._schedule_lyrics_fetch(state)
            else:
                if self._lyrics_task is not None and not self._lyrics_task.done():
                    self._lyrics_task.cancel()
                self._lyrics_loading = False
                self.qml_bridge.lyricsChanged.emit()
        else:
            self._update_active_lyric_index(state.position_us // 1000)

        # Track-change peek announcement:
        # - Skip only the very first boot snapshot so startup does not flash an already-playing song.
        # - Keep _last_announced_track_key across empty metadata gaps & brief Paused/buffering transitions
        #   so Chromium / YouTube Music Media-Next skips always emit music_track_changed reliably.
        if not self._mpris_boot_snapshot_seen:
            self._mpris_boot_snapshot_seen = True
            if track_key:
                self._last_announced_track_key = track_key
        elif track_key and state.title and track_key != self._last_announced_track_key:
            self._last_announced_track_key = track_key
            await self.daemon.ipc_bus.publish(
                "music_track_changed",
                {
                    "widget_id": self.widget_id,
                    "title": state.title,
                    "artist": state.artist,
                    "album": state.album,
                    "is_playing": bool(state.is_playing),
                },
            )

        self._refresh_album_colors(state)
        self._schedule_high_res_art_fetch(state)
        self.qml_bridge.stateChanged.emit()

    async def _on_cava_bars(self, _bars: list[int]) -> None:
        self.qml_bridge.cavaChanged.emit()

    def _update_active_lyric_index(self, position_ms: int) -> None:
        if self._current_lyrics is None or not self._current_lyrics.lines:
            new_idx = -1
        else:
            new_idx = resolve_active_line_index(self._current_lyrics.lines, position_ms)
        if new_idx != self._active_lyric_index:
            self._active_lyric_index = new_idx
            self.qml_bridge.lyricsChanged.emit()

    def _schedule_lyrics_fetch(self, state: MprisTrackState) -> None:
        if self._lyrics_task is not None and not self._lyrics_task.done():
            self._lyrics_task.cancel()
        self._current_lyrics = None
        self._active_lyric_index = -1
        self._lyrics_loading = True
        self.qml_bridge.lyricsChanged.emit()
        duration_sec = max(0, state.length_us // 1_000_000)
        track_key = self._current_track_key(state)
        video_id = state.youtube_video_id or self._resolved_video_ids.get(track_key, "")
        self._lyrics_task = asyncio.create_task(
            self._fetch_lyrics_for_track(
                state.artist,
                state.title,
                state.album,
                duration_sec,
                youtube_video_id=video_id,
                track_key=track_key,
            )
        )

    async def _fetch_lyrics_for_track(
        self,
        artist: str,
        title: str,
        album: str,
        duration_sec: int,
        youtube_video_id: str = "",
        track_key: str = "",
    ) -> None:
        self._lyrics_loading = True
        self.qml_bridge.lyricsChanged.emit()
        expected_key = track_key or make_cache_key(artist, title)
        try:
            result = await self.lyrics_client.fetch_lyrics(
                artist=artist,
                title=title,
                album=album,
                duration_sec=duration_sec,
                youtube_video_id=youtube_video_id,
            )
            if expected_key == self._last_track_key:
                self._current_lyrics = result
                self._active_lyric_index = resolve_active_line_index(
                    result.lines, self.mpris.state.position_us // 1000
                )
        except asyncio.CancelledError:
            raise
        except Exception:
            if expected_key == self._last_track_key:
                self._current_lyrics = None
                self._active_lyric_index = -1
            logger.debug("Failed fetching lyrics", exc_info=True)
        finally:
            if expected_key == self._last_track_key:
                self._lyrics_loading = False
                self.qml_bridge.lyricsChanged.emit()

    async def refresh_sinks(self) -> list[dict[str, Any]]:
        self._sinks = await self.mpris.pipewire.list_sinks()
        self.qml_bridge.sinksChanged.emit()
        return self._sinks

    # ------------------------------------------------------------------
    # YouTube OAuth & Like Sync
    # ------------------------------------------------------------------

    async def _refresh_google_access_token(self, session: aiohttp.ClientSession) -> str:
        from widgets.w08_mailbox_notifications.google_oauth import (
            read_google_session,
            save_google_credentials,
        )

        vault = self.daemon.secrets_vault
        gsess = await read_google_session(vault, config=self.daemon.config)
        refresh_token = gsess.get("refresh_token", "").strip()
        if not refresh_token:
            return ""
        client_id = gsess.get("client_id", "").strip()
        client_secret = gsess.get("client_secret", "").strip()
        if not client_id:
            return ""

        payload: dict[str, str] = {
            "client_id": client_id,
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        }
        if client_secret:
            payload["client_secret"] = client_secret

        try:
            async with session.post(GOOGLE_OAUTH_TOKEN_URL, data=payload) as resp:
                if resp.status != 200:
                    return ""
                data = await resp.json(content_type=None)
                new_token = str(data.get("access_token") or "").strip()
                if new_token:
                    await save_google_credentials(vault, access_token=new_token)
                return new_token
        except Exception:
            logger.debug("Google OAuth token refresh failed", exc_info=True)
            return ""

    async def _resolve_youtube_video_id(
        self,
        artist: str,
        title: str,
        access_token: str,
        session: aiohttp.ClientSession,
    ) -> str:
        clean_t, clean_a = clean_track_title(title, artist)
        query = f"{clean_a} {clean_t}".strip()
        if not query:
            return ""

        if access_token:
            try:
                async with session.get(
                    YOUTUBE_SEARCH_API_URL,
                    params={
                        "part": "snippet",
                        "type": "video",
                        "maxResults": "1",
                        "q": query,
                    },
                    headers={"Authorization": f"Bearer {access_token}"},
                ) as resp:
                    if resp.status == 200:
                        data = await resp.json(content_type=None)
                        items = data.get("items") if isinstance(data, dict) else None
                        if isinstance(items, list) and items:
                            vid = str(items[0].get("id", {}).get("videoId") or "")
                            if vid:
                                return vid
            except Exception:
                logger.debug("YouTube Data API search failed", exc_info=True)

        try:
            async with session.get(
                YOUTUBE_SEARCH_WEB_URL,
                params={"search_query": query},
                headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64)"},
            ) as resp:
                if resp.status == 200:
                    html_text = await resp.text()
                    m = _YT_VIDEO_ID_JSON_RE.search(html_text)
                    if m:
                        return m.group(1)
        except Exception:
            logger.debug("YouTube HTML search fallback failed", exc_info=True)
        return ""

    async def _rate_youtube_video(
        self,
        video_id: str,
        rating: str,
        access_token: str,
        session: aiohttp.ClientSession,
    ) -> tuple[bool, int]:
        headers = {"Authorization": f"Bearer {access_token}"}
        params = {"id": video_id, "rating": rating}
        async with session.post(YOUTUBE_RATE_URL, params=params, headers=headers) as resp:
            if resp.status in (200, 204):
                return True, resp.status
            if resp.status == 401:
                new_token = await self._refresh_google_access_token(session)
                if new_token:
                    async with session.post(
                        YOUTUBE_RATE_URL,
                        params=params,
                        headers={"Authorization": f"Bearer {new_token}"},
                    ) as retry_resp:
                        return retry_resp.status in (200, 204), retry_resp.status
            return False, resp.status

    async def _toggle_like_impl(self) -> dict[str, Any]:
        state = self.mpris.state
        track_key = self._current_track_key(state)
        if not track_key:
            return {"ok": False, "liked": False}

        was_liked = self.is_current_track_liked()
        new_liked = not was_liked
        video_id = state.youtube_video_id or self._resolved_video_ids.get(track_key, "")

        if new_liked:
            self._liked_tracks.add(track_key)
        else:
            self._liked_tracks.discard(track_key)

        self.lyrics_client.cache.set_liked(
            track_key,
            new_liked,
            video_id=video_id,
            artist=state.artist,
            title=state.title,
        )
        # Immediate optimistic UI feedback
        self._like_status_message = (
            "Saved locally" if new_liked else "Unliked"
        )
        self.qml_bridge.stateChanged.emit()

        # If the YouTube companion extension is connected, click YouTube's native Like button directly!
        if self._should_use_browser_bridge():
            sent = await self.browser_bridge.send_command(
                "toggle_like",
                preferred_video_id=video_id,
            )
            if sent:
                self._browser_liked = new_liked
                self._like_status_message = (
                    "Liked on YouTube" if new_liked else "Unliked"
                )
                self.qml_bridge.stateChanged.emit()
                return {
                    "ok": True,
                    "liked": new_liked,
                    "video_id": video_id,
                    "youtube_synced": True,
                    "via": "browser_extension",
                    "status_message": self._like_status_message,
                }

        from widgets.w08_mailbox_notifications.google_oauth import read_google_session

        vault = self.daemon.secrets_vault
        gsess = await read_google_session(vault, config=self.daemon.config)
        access_token = gsess.get("access_token", "").strip()

        timeout = aiohttp.ClientTimeout(total=8.0)
        youtube_synced = False
        async with aiohttp.ClientSession(timeout=timeout) as session:
            if not access_token:
                access_token = await self._refresh_google_access_token(session)

            if (
                not video_id
                and access_token
                and _is_browser_player(state.player_bus_name, state.player_name)
            ):
                video_id = await self._resolve_youtube_video_id(
                    state.artist, state.title, access_token, session
                )
                if video_id:
                    self._resolved_video_ids[track_key] = video_id
                    self.lyrics_client.cache.set_liked(
                        track_key,
                        new_liked,
                        video_id=video_id,
                        artist=state.artist,
                        title=state.title,
                    )

            if video_id and access_token:
                rating = "like" if new_liked else "none"
                try:
                    ok, status_code = await self._rate_youtube_video(
                        video_id, rating, access_token, session
                    )
                    if ok:
                        youtube_synced = True
                        self._like_status_message = (
                            "Liked on YouTube" if new_liked else "Unliked"
                        )
                    else:
                        logger.debug("YouTube rate API returned HTTP %s", status_code)
                        self._like_status_message = (
                            "Saved locally (YouTube sync failed)"
                            if new_liked
                            else "Unliked"
                        )
                except Exception:
                    logger.debug("YouTube rate API error", exc_info=True)
                    self._like_status_message = (
                        "Saved locally (YouTube sync failed)" if new_liked else "Unliked"
                    )
            elif new_liked and not access_token:
                self._like_status_message = (
                    "Saved locally (Sign in with Google for YouTube sync)"
                )
            elif not new_liked:
                self._like_status_message = "Unliked"

        self.qml_bridge.stateChanged.emit()
        return {
            "ok": True,
            "liked": new_liked,
            "video_id": video_id,
            "youtube_synced": youtube_synced,
            "status_message": self._like_status_message,
        }

    # ------------------------------------------------------------------
    # Actions (IPC + QML)
    # ------------------------------------------------------------------

    def schedule_action(self, action: str, args: dict[str, Any]) -> None:
        self._spawn(self.handle_action(action, args))

    def _spawn(self, coro: Coroutine[Any, Any, Any]) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            coro.close()
            return
        task = loop.create_task(coro)
        self._background_tasks.add(task)
        task.add_done_callback(self._background_tasks.discard)

    async def handle_action(self, action: str, args: dict[str, Any]) -> Any:
        if action == "play_pause":
            ok = await self.mpris.play_pause()
            return {"ok": ok}
        if action == "play":
            return {"ok": await self.mpris.play()}
        if action == "pause":
            return {"ok": await self.mpris.pause()}
        if action == "next":
            return {"ok": await self.mpris.next_track()}
        if action == "prev":
            return {"ok": await self.mpris.previous_track()}
        if action == "seek_ms":
            pos_ms = max(0, int(args.get("position_ms", 0)))
            pos_us = pos_ms * 1000
            self.mpris.state.position_us = pos_us
            self._update_active_lyric_index(pos_ms)
            self.qml_bridge.stateChanged.emit()
            ok = await self.mpris.set_position(pos_us)
            return {"ok": ok, "position_ms": pos_ms}
        if action == "seek_progress":
            ratio = max(0.0, min(1.0, float(args.get("ratio", 0.0))))
            pos_us = int(self.mpris.state.length_us * ratio)
            self.mpris.state.position_us = pos_us
            self._update_active_lyric_index(pos_us // 1000)
            self.qml_bridge.stateChanged.emit()
            ok = await self.mpris.set_position(pos_us)
            return {"ok": ok, "position_ms": pos_us // 1000}
        if action == "set_volume":
            vol = max(0.0, min(1.0, float(args.get("volume", 1.0))))
            self._user_volume = vol
            self._last_local_volume_set_ts = time.monotonic()
            via_ext = False
            if self._should_use_browser_bridge():
                via_ext = await self.browser_bridge.send_command(
                    "set_volume",
                    {"volume": round(self.effective_volume, 4)},
                    preferred_video_id=self.mpris.state.youtube_video_id,
                )
            if via_ext:
                self.mpris.state.volume = self.effective_volume
            else:
                await self.mpris.set_volume(self.effective_volume)
            self.qml_bridge.volumeChanged.emit()
            return {
                "ok": True,
                "volume": self._user_volume,
                "effective": self.effective_volume,
                "via_extension": via_ext,
            }
        if action == "toggle_shuffle":
            new_val = not self.mpris.state.shuffle
            if self._should_use_browser_bridge():
                await self.browser_bridge.send_command(
                    "toggle_shuffle",
                    preferred_video_id=self.mpris.state.youtube_video_id,
                )
            await self.mpris.set_shuffle(new_val)
            self.qml_bridge.stateChanged.emit()
            return {"ok": True, "shuffle": self.mpris.state.shuffle}
        if action == "cycle_loop":
            if self._should_use_browser_bridge():
                await self.browser_bridge.send_command(
                    "cycle_loop",
                    preferred_video_id=self.mpris.state.youtube_video_id,
                )
            nxt = await self.mpris.cycle_loop_status()
            self.qml_bridge.stateChanged.emit()
            return {"ok": True, "loop_status": nxt}
        if action in ("toggle_liked", "toggle_like"):
            return await self._toggle_like_impl()
        if action == "toggle_lyrics":
            if not self._is_compact:
                self._lyrics_open = not self._lyrics_open
                self.qml_bridge.lyricsChanged.emit()
            return {"ok": True, "lyrics_open": self._lyrics_open}
        if action == "set_lyrics_open":
            self._lyrics_open = bool(args.get("open", False)) and (not self._is_compact)
            self.qml_bridge.lyricsChanged.emit()
            return {"ok": True, "lyrics_open": self._lyrics_open}
        if action == "toggle_compact":
            if self._is_forced_tucked:
                return {"ok": False, "error": "forced_tucked_by_spatial_manager"}
            if self._is_fullscreen:
                await self.set_fullscreen(False)
                return {"ok": True, "mode": "expanded", "fullscreen": False}
            new_mode = "expanded" if self._is_compact else "compact"
            await self.apply_layout_mode(new_mode, reason="user_toggle")
            return {"ok": True, "mode": new_mode}
        if action == "toggle_fullscreen":
            target = not self._is_fullscreen
            await self.set_fullscreen(target)
            return {"ok": True, "fullscreen": self._is_fullscreen}
        if action == "set_fullscreen":
            await self.set_fullscreen(bool(args.get("enabled", False)))
            return {"ok": True, "fullscreen": self._is_fullscreen}
        if action == "select_sink":
            sink_id = int(args.get("sink_id", 0))
            ok = await self.mpris.pipewire.set_default_sink(sink_id)
            if ok:
                await self.refresh_sinks()
            return {"ok": ok, "sink_id": sink_id}
        if action == "cycle_sink":
            sinks = await self.refresh_sinks()
            if not sinks:
                return {"ok": False, "error": "no_sinks"}
            cur_idx = next((i for i, s in enumerate(sinks) if s.get("is_default")), 0)
            nxt = sinks[(cur_idx + 1) % len(sinks)]
            ok = await self.mpris.pipewire.set_default_sink(int(nxt["id"]))
            if ok:
                await self.refresh_sinks()
            return {"ok": ok, "sink_id": nxt["id"], "sink_name": nxt["name"]}

        if action == "toggle_storyboard_widget":
            await self.daemon.ipc_bus.publish(
                "toggle_widget",
                {"widget_id": "ext_osu_storyboard", "source": "music_widget"},
            )
            return {"ok": True}

        return await super().handle_action(action, args)
