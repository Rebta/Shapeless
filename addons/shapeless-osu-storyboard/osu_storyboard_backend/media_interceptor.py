"""Selective media source classifier (YouTube Music / Spotify / Deezer ONLY — ignores videos)."""
from __future__ import annotations

from dataclasses import dataclass
import time
from typing import Any

from osu_storyboard_backend.library import normalize_match_text
from osu_storyboard_backend.mpris_exporter import STORYBOARD_MPRIS_BUS_NAME

ALLOWED_SOURCES: tuple[str, ...] = ("youtube_music", "spotify", "deezer")

SOURCE_LABELS: dict[str, str] = {
    "youtube_music": "YouTube Music",
    "spotify": "Spotify",
    "deezer": "Deezer",
}

_BROWSER_TOKENS: tuple[str, ...] = (
    "chromium",
    "chrome",
    "helium",
    "firefox",
    "brave",
    "vivaldi",
    "edge",
    "opera",
    "zen",
    "librewolf",
    "waterfox",
)

_VIDEO_PLAYER_TOKENS: tuple[str, ...] = (
    "vlc",
    "mpv",
    "celluloid",
    "haruna",
    "kodi",
    "totem",
    "smplayer",
    "mplayer",
    "dragon",
    "obs",
    "stremio",
    "jellyfin",
    "plex",
)

_YTM_DESKTOP_TOKENS: tuple[str, ...] = (
    "youtube-music",
    "youtube_music",
    "youtubemusic",
    "ytmdesktop",
    "pear-desktop",
    "th-ch",
)

_VIDEO_SITE_TOKENS: tuple[str, ...] = (
    "www.youtube.com",
    "m.youtube.com",
    "youtu.be/",
    "twitch.tv",
    "netflix.com",
    "crunchyroll.com",
    "voiranime",
    "voembed",
    "vimeo.com",
    "dailymotion.com",
    "bilibili.com",
    "nicovideo.jp",
)


@dataclass(frozen=True)
class MediaSnapshot:
    """Normalized view of the currently active media from Shapeless Music Player (06)."""

    source: str  # "youtube_music" | "spotify" | "deezer" | "self" | "ignored"
    bus_name: str
    player_name: str
    playback_status: str
    title: str
    artist: str
    album: str
    position_ms: int
    duration_ms: int
    track_key: str
    position_updated_at: float = 0.0
    video_id: str = ""
    has_video: bool = False
    video_width: int = 0
    video_height: int = 0
    ytm_av_mode: str = ""
    music_video_type: str = ""
    linked_video_id: str = ""
    quality_label: str = ""
    art_url: str = ""
    mse_hooked: bool = False

    @property
    def is_playing(self) -> bool:
        return self.playback_status == "Playing"

    @property
    def is_allowed_music_source(self) -> bool:
        return self.source in ALLOWED_SOURCES


def classify_media_source(
    *,
    bus_name: str = "",
    player_name: str = "",
    track_url: str = "",
    art_url: str = "",
    track_id: str = "",
    title: str = "",
    artist: str = "",
    browser_site: str = "",
    browser_url: str = "",
    browser_title: str = "",
    browser_is_playing: bool = False,
) -> str:
    """Classify the active media source strictly into YTM, Spotify, Deezer, self, or ignored.

    Explicitly rejects regular YouTube videos (``www.youtube.com``), anime streams, VLC,
    mpv, Twitch, and other intentional video media.
    """
    bus_low = (bus_name or "").strip().lower()
    name_low = (player_name or "").strip().lower()
    combined_player = f"{bus_low} {name_low}"
    url_low = (track_url or "").strip().lower()
    art_low = (art_url or "").strip().lower()
    tid_low = (track_id or "").strip().lower()
    b_site = (browser_site or "").strip().lower()
    b_url = (browser_url or "").strip().lower()
    meta_low = f"{title} {artist}".lower()

    if bus_low == STORYBOARD_MPRIS_BUS_NAME.lower() or "shapeless_storyboard" in bus_low:
        return "self"

    # 1. Dedicated video players are ALWAYS ignored
    if any(tok in combined_player for tok in _VIDEO_PLAYER_TOKENS):
        return "ignored"

    # 2. Dedicated / web Spotify
    if any(tok in combined_player for tok in ("spotify", "ncspot", "spotifyd")):
        return "spotify"
    if (
        "open.spotify.com" in url_low
        or "i.scdn.co" in art_low
        or "/com/spotify/" in tid_low
        or tid_low.startswith("spotify:")
        or "open.spotify.com" in b_url
    ):
        return "spotify"

    # 3. Dedicated / web Deezer
    if "deezer" in combined_player:
        return "deezer"
    if (
        "deezer.com" in url_low
        or "dzcdn.net" in art_low
        or "deezer.com" in b_url
    ):
        return "deezer"

    # 4. Dedicated YouTube Music desktop apps (th-ch/youtube-music, ytmdesktop, pear-desktop)
    if any(tok in combined_player for tok in _YTM_DESKTOP_TOKENS):
        return "youtube_music"
    if "music.youtube.com" in url_low:
        return "youtube_music"

    # 5. Browser MPRIS players -> distinguish YouTube Music vs regular YouTube / video sites!
    is_browser = any(tok in combined_player for tok in _BROWSER_TOKENS)
    if is_browser:
        # Reject explicit video URLs / known video stream metadata immediately
        if any(tok in url_low for tok in _VIDEO_SITE_TOKENS) or any(
            tok in meta_low for tok in ("voembed", "voiranime")
        ):
            return "ignored"

        # Authoritative signal from Shapeless's YouTube companion browser extension:
        if b_site:
            nt = normalize_match_text(title)
            bt = normalize_match_text(browser_title)
            titles_match = bool(nt and bt and (nt == bt or nt in bt or bt in nt))
            titles_conflict = bool(nt and bt and not titles_match)
            if b_site == "youtube_music" or "music.youtube.com" in b_url:
                # Reject if MPRIS clearly reports a different track (e.g. a regular YT tab playing
                # while a YTM tab is also open in the same browser!).
                if titles_conflict:
                    return "ignored"
                if browser_is_playing or titles_match:
                    return "youtube_music"
                return "ignored"
            # Regular YouTube video (`site == "youtube"` on www.youtube.com) -> STRICTLY IGNORED!
            if b_site == "youtube" or "www.youtube.com" in b_url:
                return "ignored"

        # Heuristic fallback when browser extension is not connected:
        # YouTube Music serves square album art from lh3.googleusercontent.com (whereas
        # regular YouTube videos use i.ytimg.com / img.youtube.com thumbnails).
        if "lh3.googleusercontent.com" in art_low and "ytimg.com" not in art_low:
            return "youtube_music"

    return "ignored"


def snapshot_from_music_service(music_svc: Any) -> MediaSnapshot | None:
    """Build a :class:`MediaSnapshot` from Shapeless's ``MusicPlayerService`` (06)."""
    if music_svc is None:
        return None
    mpris = getattr(music_svc, "mpris", None)
    if mpris is None:
        return None
    st = getattr(mpris, "state", None)
    if st is None or not getattr(st, "has_player", False):
        return None

    browser_site = ""
    browser_url = ""
    browser_title = ""
    browser_playing = False
    browser_tab: Any = None
    mpris_title_norm = normalize_match_text(str(getattr(st, "title", "") or ""))
    bridge = getattr(music_svc, "browser_bridge", None)
    if bridge is not None and getattr(bridge, "has_connected_tab", False):
        # Match the browser tab whose title actually corresponds to MPRIS first (prevents
        # ping-ponging when both a regular www.youtube.com tab and music.youtube.com tab are open!)
        tabs_dict = getattr(bridge, "_tabs", None)
        if isinstance(tabs_dict, dict) and tabs_dict and mpris_title_norm:
            matching_tabs = []
            for cand in tabs_dict.values():
                ct = normalize_match_text(str(getattr(cand, "title", "") or ""))
                if ct and (ct == mpris_title_norm or ct in mpris_title_norm or mpris_title_norm in ct):
                    matching_tabs.append(cand)
            if matching_tabs:
                browser_tab = max(
                    matching_tabs,
                    key=lambda t: (
                        1 if bool(getattr(t, "is_playing", False)) else 0,
                        1 if str(getattr(t, "site", "")) == "youtube_music" else 0,
                        float(getattr(t, "updated_at", 0.0) or 0.0),
                    ),
                )
        if browser_tab is None:
            browser_tab = bridge.get_active_tab(preferred_video_id=getattr(st, "youtube_video_id", ""))
        if browser_tab is not None:
            browser_site = str(getattr(browser_tab, "site", "") or "")
            browser_url = str(getattr(browser_tab, "url", "") or "")
            browser_title = str(getattr(browser_tab, "title", "") or "")
            browser_playing = bool(getattr(browser_tab, "is_playing", False))

    source = classify_media_source(
        bus_name=str(getattr(st, "player_bus_name", "") or ""),
        player_name=str(getattr(st, "player_name", "") or ""),
        track_url=str(getattr(st, "track_url", "") or ""),
        art_url=str(getattr(st, "art_url", "") or ""),
        track_id=str(getattr(st, "track_id", "") or ""),
        title=str(getattr(st, "title", "") or ""),
        artist=str(getattr(st, "artist", "") or ""),
        browser_site=browser_site,
        browser_url=browser_url,
        browser_title=browser_title,
        browser_is_playing=browser_playing,
    )

    title = str(getattr(st, "title", "") or "")
    artist = str(getattr(st, "artist", "") or "")
    track_key = f"{normalize_match_text(artist)}::{normalize_match_text(title)}" if title else ""
    playback_status = str(getattr(st, "playback_status", "Stopped") or "Stopped")
    raw_pos_ms = max(0, int(getattr(st, "position_us", 0) or 0) // 1000)
    dur_ms = max(0, int(getattr(st, "length_us", 0) or 0) // 1000)
    updated_at = float(getattr(st, "updated_at", 0.0) or 0.0)
    video_id = str(getattr(st, "youtube_video_id", "") or "")
    has_video = False
    video_width = 0
    video_height = 0
    ytm_av_mode = ""
    music_video_type = ""
    linked_video_id = ""
    quality_label = ""
    mse_hooked = False
    art_url = str(getattr(st, "art_url", "") or "")

    # Prefer direct YouTube Music tab telemetry when playing YTM (exact HTML5 <video>.currentTime!)
    ytm_tab = (
        browser_tab
        if (source == "youtube_music" and browser_tab is not None and browser_site == "youtube_music")
        else None
    )
    if ytm_tab is not None:
        tab_vid = str(getattr(ytm_tab, "video_id", "") or "")
        if tab_vid:
            video_id = tab_vid
        has_video = bool(getattr(ytm_tab, "has_video", False))
        video_width = int(getattr(ytm_tab, "video_width", 0) or 0)
        video_height = int(getattr(ytm_tab, "video_height", 0) or 0)
        ytm_av_mode = str(getattr(ytm_tab, "ytm_av_mode", "") or "")
        music_video_type = str(getattr(ytm_tab, "music_video_type", "") or "")
        linked_video_id = str(getattr(ytm_tab, "linked_video_id", "") or "")
        quality_label = str(getattr(ytm_tab, "quality_label", "") or "")
        mse_hooked = bool(getattr(ytm_tab, "mse_hooked", False))
        tab_art = str(getattr(ytm_tab, "art_url", "") or "")
        if tab_art:
            art_url = tab_art
        tab_dur = int(getattr(ytm_tab, "duration_ms", 0) or 0)
        if tab_dur > 0:
            dur_ms = tab_dur
        tab_pos = int(getattr(ytm_tab, "current_time_ms", 0) or 0)
        tab_ts = float(getattr(ytm_tab, "updated_at", 0.0) or 0.0)
        tab_rate = float(getattr(ytm_tab, "playback_rate", 1.0) or 1.0)
        if tab_dur > 0 and tab_ts > 0.0 and (tab_pos > 0 or raw_pos_ms == 0 or tab_ts >= updated_at):
            raw_pos_ms = tab_pos
            updated_at = tab_ts
            if playback_status == "Playing":
                age_ms = max(0.0, min(2000.0, (time.monotonic() - updated_at) * 1000.0 * tab_rate))
                live_pos_ms = int(round(raw_pos_ms + age_ms))
                if dur_ms > 0:
                    live_pos_ms = min(dur_ms, live_pos_ms)
            else:
                live_pos_ms = raw_pos_ms
        elif playback_status == "Playing" and updated_at > 0.0:
            age_ms = max(0.0, min(2000.0, (time.monotonic() - updated_at) * 1000.0))
            live_pos_ms = int(round(raw_pos_ms + age_ms))
            if dur_ms > 0:
                live_pos_ms = min(dur_ms, live_pos_ms)
        else:
            live_pos_ms = raw_pos_ms
    elif playback_status == "Playing" and updated_at > 0.0:
        age_ms = max(0.0, min(2000.0, (time.monotonic() - updated_at) * 1000.0))
        live_pos_ms = int(round(raw_pos_ms + age_ms))
        if dur_ms > 0:
            live_pos_ms = min(dur_ms, live_pos_ms)
    else:
        live_pos_ms = raw_pos_ms
    return MediaSnapshot(
        source=source,
        bus_name=str(getattr(st, "player_bus_name", "") or ""),
        player_name=str(getattr(st, "player_name", "") or ""),
        playback_status=playback_status,
        title=title,
        artist=artist,
        album=str(getattr(st, "album", "") or ""),
        position_ms=live_pos_ms,
        duration_ms=dur_ms,
        track_key=track_key,
        position_updated_at=updated_at,
        video_id=video_id,
        has_video=has_video,
        video_width=video_width,
        video_height=video_height,
        ytm_av_mode=ytm_av_mode,
        music_video_type=music_video_type,
        linked_video_id=linked_video_id,
        quality_label=quality_label,
        art_url=art_url,
        mse_hooked=mse_hooked,
    )
