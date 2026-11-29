"""Tests for Widget 06 — Music Player (MPRIS2, CAVA, LRCLIB, SpatialManager, AudioDucking, QML)."""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

SRC_DIR = Path(__file__).resolve().parents[2] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))
if "widgets" in sys.modules and "tests/widgets" in str(
    getattr(sys.modules["widgets"], "__file__", "")
):
    _widgets_pkg = sys.modules["widgets"]
    _src_widgets = str(SRC_DIR / "widgets")
    if hasattr(_widgets_pkg, "__path__") and _src_widgets not in _widgets_pkg.__path__:
        _widgets_pkg.__path__.append(_src_widgets)

from PySide6.QtCore import QObject, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlComponent, QQmlEngine

from core.daemon.daemon import CoreDaemon
from core.daemon.secrets_vault import InMemorySecretBackend, SecretsVault
from core.daemon.theme_watcher import ThemeTokens
from core.daemon.wallpaper_provider import WallpaperProvider
from core.paths import AppPaths
from core.ui.LayerShellWindow import AppPathsContext
from widgets.w06_music_player import register_widget
from widgets.w06_music_player.cava_bridge import CavaBridge, parse_cava_ascii_line
from widgets.w06_music_player.lyrics_client import (
    LRCLIB_API_URL,
    LRCLIB_SEARCH_URL,
    MUSIXMATCH_API_URL,
    MUSIXMATCH_PUBLIC_URL,
    LyricLine,
    LyricsCache,
    LyricsClient,
    LyricsResult,
    clean_track_title,
    parse_lrc,
    resolve_active_line,
    resolve_active_line_index,
)
from widgets.w06_music_player.mpris_client import (
    MprisClient,
    MprisTrackState,
    extract_youtube_video_id,
    parse_wpctl_sinks,
    parse_wpctl_volume,
    player_priority_rank,
)
from widgets.w06_music_player.service import MusicPlayerService


class TestLrcParserAndCache(unittest.TestCase):
    def test_lrc_parsing_and_active_line_resolution(self) -> None:
        sample_lrc = """
[ar:Nujabes]
[ti:Feather]
[00:05.50]Light as a feather when I'm floating through
[00:12.345]Reading through the daily news
[00:25.00][01:10.25]Chorus refrain line
[00:40.00]
"""
        lines = parse_lrc(sample_lrc)
        self.assertEqual(len(lines), 5)
        self.assertEqual(lines[0].timestamp_ms, 5500)
        self.assertEqual(lines[0].text, "Light as a feather when I'm floating through")
        self.assertEqual(lines[1].timestamp_ms, 12345)
        self.assertEqual(lines[2].timestamp_ms, 25000)
        self.assertEqual(lines[3].timestamp_ms, 40000)
        self.assertEqual(lines[3].text, "")
        self.assertEqual(lines[4].timestamp_ms, 70250)
        self.assertEqual(lines[4].text, "Chorus refrain line")

        # Before first lyric
        self.assertEqual(resolve_active_line_index(lines, 1200), -1)
        idx, line = resolve_active_line(lines, 1200)
        self.assertEqual(idx, -1)
        self.assertIsNone(line)

        # Exact boundary and mid-line offsets
        self.assertEqual(resolve_active_line_index(lines, 5500), 0)
        self.assertEqual(resolve_active_line_index(lines, 12344), 0)
        self.assertEqual(resolve_active_line_index(lines, 12345), 1)
        self.assertEqual(resolve_active_line_index(lines, 28000), 2)
        self.assertEqual(resolve_active_line_index(lines, 999999), 4)

    def test_sqlite_lyrics_cache_persistence(self) -> None:
        lrc = "[00:10.00]First line\n[00:20.00]Second line"
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "lyrics_cache.db"
            cache1 = LyricsCache(db_path=db_path)
            cache1.put("Nujabes", "Luv(sic)", duration_sec=240, synced_lrc=lrc)
            cache1.close()

            # Re-open from disk to confirm persistence
            cache2 = LyricsCache(db_path=db_path)
            hit = cache2.get(" nujabes ", "Luv(sic)")
            self.assertIsNotNone(hit)
            assert hit is not None
            self.assertTrue(hit.from_cache)
            self.assertTrue(hit.synced)
            self.assertEqual(len(hit.lines), 2)
            self.assertEqual(hit.lines[1].text, "Second line")
            cache2.close()


class TestCavaAndMprisHelpers(unittest.IsolatedAsyncioTestCase):
    def test_cava_ascii_line_parser(self) -> None:
        raw = ";".join(str(i * 7) for i in range(16)) + ";\n"
        parsed = parse_cava_ascii_line(raw)
        self.assertIsNotNone(parsed)
        assert parsed is not None
        self.assertEqual(len(parsed), 16)
        self.assertEqual(parsed[0], 0)
        self.assertEqual(parsed[15], 100)  # 15*7=105 clamped to 100

        # Short input pads to 16; invalid input returns None
        self.assertEqual(parse_cava_ascii_line("10;20;30;"), [10, 20, 30] + [0] * 13)
        self.assertIsNone(parse_cava_ascii_line("not;valid;numbers"))
        self.assertIsNone(parse_cava_ascii_line("   "))

    async def test_cava_bridge_fallback_when_absent_or_paused(self) -> None:
        bridge = CavaBridge(cava_bin="__nonexistent_cava_binary__")
        self.assertFalse(bridge.is_available())
        await bridge.set_playback_active(True)
        self.assertFalse(bridge.is_running)
        self.assertEqual(bridge.bars, [0] * 16)
        await bridge.set_playback_active(False)
        self.assertEqual(bridge.bars, [0] * 16)
        await bridge.stop()

    def test_mpris_priority_and_wpctl_parsers(self) -> None:
        players = [
            ("org.mpris.MediaPlayer2.mpv.instance1", "Playing"),
            ("org.mpris.MediaPlayer2.spotify", "Playing"),
            ("org.mpris.MediaPlayer2.firefox.instance2", "Playing"),
            ("org.mpris.MediaPlayer2.vlc", "Paused"),
        ]
        ordered = sorted(players, key=lambda p: player_priority_rank(p[0], p[1]))
        self.assertEqual(ordered[0][0], "org.mpris.MediaPlayer2.spotify")
        self.assertEqual(ordered[1][0], "org.mpris.MediaPlayer2.firefox.instance2")
        self.assertEqual(ordered[2][0], "org.mpris.MediaPlayer2.mpv.instance1")
        self.assertEqual(ordered[3][0], "org.mpris.MediaPlayer2.vlc")

        wpctl_sample = """
Audio
 \u251c\u2500 Devices:
 \u2502      44. Built-in Audio
 \u251c\u2500 Sinks:
 \u2502  *   47. Fiio K7 Pro [vol: 0.72]
 \u2502      52. HDMI Audio Output [vol: 0.50 MUTED]
 \u251c\u2500 Sources:
"""
        sinks = parse_wpctl_sinks(wpctl_sample)
        self.assertEqual(len(sinks), 2)
        self.assertTrue(sinks[0]["is_default"])
        self.assertEqual(sinks[0]["id"], 47)
        self.assertEqual(sinks[0]["name"], "Fiio K7 Pro")
        self.assertAlmostEqual(sinks[0]["volume"], 0.72)
        self.assertFalse(sinks[1]["is_default"])

        vol = parse_wpctl_volume("Volume: 0.65")
        self.assertEqual(vol, (0.65, False))
        muted_vol = parse_wpctl_volume("Volume: 0.40 [MUTED]")
        self.assertEqual(muted_vol, (0.40, True))

    async def test_mpris_headless_start_stop(self) -> None:
        old_dbus = os.environ.pop("DBUS_SESSION_BUS_ADDRESS", None)
        try:
            client = MprisClient()
            await client.start()
            self.assertFalse(await client.play_pause())
            await client.stop()
        finally:
            if old_dbus is not None:
                os.environ["DBUS_SESSION_BUS_ADDRESS"] = old_dbus


class TestMusicServiceIntegration(unittest.IsolatedAsyncioTestCase):
    async def test_spatial_mini_tuck_and_audio_ducking(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            daemon = CoreDaemon(
                socket_path=Path(td) / "daemon.sock",
                config_path=Path(td) / "config.json",
            )
            svc = MusicPlayerService(
                daemon,
                lyrics_cache_path=Path(td) / "lyrics.db",
                art_cache_dir=Path(td) / "art",
            )
            svc.mpris.set_volume = AsyncMock(return_value=True)  # type: ignore[method-assign]

            await svc.start()
            try:
                # Open lyrics drawer before SpatialManager tucks W1 -> W1c
                await svc.handle_action("toggle_lyrics", {})
                self.assertTrue(svc.lyrics_open)
                self.assertFalse(svc.is_compact)

                # Simulate 07 AI W3 expansion via SpatialManager
                await daemon.spatial_manager.notify_expand("07_ai_assistant:W3")
                self.assertTrue(svc.is_compact)
                self.assertTrue(svc.is_forced_tucked)
                self.assertEqual(svc.layout_mode, "mini_tucked")
                self.assertFalse(svc.lyrics_open)

                # Collapse 07 AI W3 -> restores expanded mode and lyrics drawer
                await daemon.spatial_manager.notify_collapse("07_ai_assistant:W3")
                self.assertFalse(svc.is_compact)
                self.assertFalse(svc.is_forced_tucked)
                self.assertEqual(svc.layout_mode, "expanded")
                self.assertTrue(svc.lyrics_open)

                # Set user base volume to 0.80, then trigger AudioCoordinator duck
                await svc.handle_action("set_volume", {"volume": 0.80})
                self.assertAlmostEqual(svc.user_volume, 0.80)

                await daemon.audio_coordinator.request_duck("ai_tts", target_gain=0.30)
                self.assertAlmostEqual(svc.duck_gain, 0.30)
                self.assertAlmostEqual(svc.effective_volume, 0.24, places=4)
                svc.mpris.set_volume.assert_awaited_with(0.24)  # type: ignore[attr-defined]

                # Release duck -> restores original user volume 0.80
                await daemon.audio_coordinator.release_duck("ai_tts")
                self.assertAlmostEqual(svc.duck_gain, 1.0)
                self.assertAlmostEqual(svc.effective_volume, 0.80, places=4)
                svc.mpris.set_volume.assert_awaited_with(0.80)  # type: ignore[attr-defined]
            finally:
                await svc.stop()

    async def test_core_daemon_plugin_registration_and_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            old_xdg_data = os.environ.get("XDG_DATA_HOME")
            old_xdg_cfg = os.environ.get("XDG_CONFIG_HOME")
            os.environ["XDG_DATA_HOME"] = str(Path(td) / "data")
            os.environ["XDG_CONFIG_HOME"] = str(Path(td) / "config")
            try:
                daemon = CoreDaemon(
                    socket_path=Path(td) / "daemon.sock",
                    config_path=Path(td) / "config.json",
                )
                plugins = daemon.discover_plugins()
                plugin_ids = {p.widget_id for p in plugins}
                self.assertIn("06_music_player", plugin_ids)

                plugin = daemon.plugins["06_music_player"]
                self.assertEqual(plugin.anchor, "bottom_left")
                self.assertIsNone(plugin.slot_group)
                self.assertEqual(plugin.default_keybind, "Meta+F6")
                self.assertEqual(plugin.expanded_size, (520, 240))
                self.assertEqual(plugin.compact_size, (368, 112))
                self.assertEqual(plugin.surface_size, (876, 240))
                self.assertTrue(plugin.qml_entry.exists())

                await daemon.start()
                svc = daemon.services.get("06_music_player")
                self.assertIsInstance(svc, MusicPlayerService)
                assert svc is not None
                ctx_objs = svc.get_qml_context_objects()
                self.assertIn("MusicService", ctx_objs)
                await daemon.stop()
            finally:
                if old_xdg_data is None:
                    os.environ.pop("XDG_DATA_HOME", None)
                else:
                    os.environ["XDG_DATA_HOME"] = old_xdg_data
                if old_xdg_cfg is None:
                    os.environ.pop("XDG_CONFIG_HOME", None)
                else:
                    os.environ["XDG_CONFIG_HOME"] = old_xdg_cfg

    async def test_lyrics_client_mock_fetch_and_cache(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            client = LyricsClient(cache_path=Path(td) / "lyrics.db")

            class _FakeResp:
                status = 200

                async def json(self) -> dict[str, str]:
                    return {
                        "syncedLyrics": "[00:02.00]Line one\n[00:06.50]Line two",
                        "plainLyrics": "Line one\nLine two",
                    }

                async def __aenter__(self) -> "_FakeResp":
                    return self

                async def __aexit__(self, *_exc: object) -> None:
                    return None

            class _FakeSession:
                def get(self, *_args: object, **_kwargs: object) -> _FakeResp:
                    return _FakeResp()

            res1 = await client.fetch_lyrics("Artist", "Song", duration_sec=120, session=_FakeSession())  # type: ignore[arg-type]
            self.assertFalse(res1.from_cache)
            self.assertTrue(res1.synced)
            self.assertEqual(len(res1.lines), 2)

            # Second fetch comes from SQLite cache without network session
            res2 = await client.fetch_lyrics("Artist", "Song")
            self.assertTrue(res2.from_cache)
            self.assertEqual(res2.lines[1].text, "Line two")
            self.assertEqual(res2.source, "lrclib")
            client.close()


class TestYouTubeAndLyricsWaterfall(unittest.IsolatedAsyncioTestCase):
    def test_extract_youtube_video_id_all_formats(self) -> None:
        self.assertEqual(
            extract_youtube_video_id("https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=12s", ""),
            "dQw4w9WgXcQ",
        )
        self.assertEqual(
            extract_youtube_video_id("https://music.youtube.com/watch?v=AbCdEf12345&list=RD", ""),
            "AbCdEf12345",
        )
        self.assertEqual(
            extract_youtube_video_id("https://youtu.be/XyZ_9876543?si=abc", ""),
            "XyZ_9876543",
        )
        self.assertEqual(
            extract_youtube_video_id("", "https://i.ytimg.com/vi/kJQP7kiw5Fk/hqdefault.jpg"),
            "kJQP7kiw5Fk",
        )
        self.assertEqual(
            extract_youtube_video_id("", "https://i9.ytimg.com/vi/9bZkp7q19f0/mqdefault.jpg"),
            "9bZkp7q19f0",
        )
        self.assertEqual(
            extract_youtube_video_id("", "https://img.youtube.com/vi/3JZ_D3ELwOQ/maxresdefault.jpg"),
            "3JZ_D3ELwOQ",
        )
        self.assertEqual(extract_youtube_video_id("https://open.spotify.com/track/123", ""), "")

        client = MprisClient()
        client._apply_mpris_props(
            "org.mpris.MediaPlayer2.chromium.instance123",
            {"Identity": "Helium"},
            {
                "PlaybackStatus": "Playing",
                "Metadata": {
                    "xesam:title": "Test Track",
                    "xesam:artist": ["Test Artist"],
                    "xesam:url": "https://music.youtube.com/watch?v=dQw4w9WgXcQ",
                    "mpris:artUrl": "https://i.ytimg.com/vi/dQw4w9WgXcQ/hqdefault.jpg",
                },
            },
        )
        self.assertEqual(client.state.track_url, "https://music.youtube.com/watch?v=dQw4w9WgXcQ")
        self.assertEqual(client.state.youtube_video_id, "dQw4w9WgXcQ")

    def test_clean_track_title(self) -> None:
        self.assertEqual(
            clean_track_title("Villain Virus [Official Audio]", "Kobaryo - Topic"),
            ("Villain Virus", "Kobaryo"),
        )
        self.assertEqual(
            clean_track_title("Nujabes - Feather (Official Video) ft. Cise Starr | Channel", "SomeChannel - Topic"),
            ("Feather", "Nujabes"),
        )
        self.assertEqual(
            clean_track_title("Nightglow (Lyrics) (MV)", "HoYoverse"),
            ("Nightglow", "HoYoverse"),
        )

    async def test_lyrics_three_tier_waterfall_and_cache(self) -> None:
        class _Resp:
            def __init__(self, status: int, json_data: object = None, text_data: str = "") -> None:
                self.status = status
                self._json_data = json_data
                self._text_data = text_data

            async def json(self, **_kwargs: object) -> object:
                return self._json_data

            async def text(self) -> str:
                return self._text_data

            async def __aenter__(self) -> "_Resp":
                return self

            async def __aexit__(self, *_exc: object) -> None:
                return None

        class _RouterSession:
            def __init__(self, handler: object) -> None:
                self._handler = handler
                self.calls: list[tuple[str, dict[str, str]]] = []

            def get(self, url: str, params: dict[str, str] | None = None, **_kwargs: object) -> _Resp:
                self.calls.append((url, dict(params or {})))
                return self._handler(url, params or {})  # type: ignore[operator]

        with tempfile.TemporaryDirectory() as td:
            vault = SecretsVault(backend=InMemorySecretBackend())
            await vault.set_secret("musixmatch", "api_key", "mxm-test-key")
            client = LyricsClient(cache_path=Path(td) / "lyrics.db", secrets_vault=vault)

            # Tier 1: Musixmatch synced via macro.subtitles.get
            def mxm_handler(url: str, _params: dict[str, str]) -> _Resp:
                if url == MUSIXMATCH_API_URL:
                    return _Resp(404, {})
                if url == MUSIXMATCH_PUBLIC_URL:
                    return _Resp(
                        200,
                        {
                            "message": {
                                "header": {"status_code": 200},
                                "body": {
                                    "macro_calls": {
                                        "track.subtitles.get": {
                                            "message": {
                                                "body": {
                                                    "subtitle_list": [
                                                        {
                                                            "subtitle": {
                                                                "subtitle_body": "[00:01.50]Mxm synced line"
                                                            }
                                                        }
                                                    ]
                                                }
                                            }
                                        }
                                    }
                                },
                            }
                        },
                    )
                return _Resp(404, {})

            res_mxm = await client.fetch_lyrics(
                "Artist1", "Song1", session=_RouterSession(mxm_handler)  # type: ignore[arg-type]
            )
            self.assertEqual(res_mxm.source, "musixmatch")
            self.assertTrue(res_mxm.synced)
            self.assertEqual(res_mxm.lines[0].text, "Mxm synced line")

            # Tier 2: Musixmatch misses -> LRCLIB exact 404 -> LRCLIB /api/search fuzzy hit
            def lrclib_fuzzy_handler(url: str, _params: dict[str, str]) -> _Resp:
                if url == LRCLIB_API_URL:
                    return _Resp(404, {})
                if url == LRCLIB_SEARCH_URL:
                    return _Resp(
                        200,
                        [
                            {
                                "duration": 210,
                                "syncedLyrics": "[00:04.00]Fuzzy synced lyric",
                                "plainLyrics": "Fuzzy synced lyric",
                            }
                        ],
                    )
                return _Resp(404, {})

            res_lrc = await client.fetch_lyrics(
                "Kobaryo - Topic",
                "Galaxy [Official Audio]",
                duration_sec=211,
                session=_RouterSession(lrclib_fuzzy_handler),  # type: ignore[arg-type]
            )
            self.assertEqual(res_lrc.source, "lrclib")
            self.assertTrue(res_lrc.synced)
            self.assertEqual(res_lrc.lines[0].text, "Fuzzy synced lyric")

            # Tier 3a: YouTube manual captions JSON3 (preferred over ASR)
            watch_html_manual = (
                '<script>var ytInitialPlayerResponse = {"captions":{"playerCaptionsTracklistRenderer":'
                '{"captionTracks":['
                '{"baseUrl":"https://www.youtube.com/api/timedtext?v=vidManual11&kind=asr","languageCode":"en","kind":"asr"},'
                '{"baseUrl":"https://www.youtube.com/api/timedtext?v=vidManual11","languageCode":"en"}'
                ']}}};</script>'
            )
            json3_manual = json.dumps(
                {
                    "events": [
                        {"tStartMs": 1200, "dDurationMs": 2000, "segs": [{"utf8": "Manual "}, {"utf8": "caption"}]},
                        {"tStartMs": 4500, "dDurationMs": 2000, "segs": [{"utf8": "Second line"}]},
                    ]
                }
            )

            def yt_manual_handler(url: str, _params: dict[str, str]) -> _Resp:
                if "youtube.com/watch" in url:
                    return _Resp(200, text_data=watch_html_manual)
                if "api/timedtext" in url:
                    self.assertIn("fmt=json3", url)
                    self.assertNotIn("kind=asr", url)
                    return _Resp(200, text_data=json3_manual)
                return _Resp(404, {})

            res_yt_manual = await client.fetch_lyrics(
                "ArtistYT",
                "ManualTrack",
                youtube_video_id="vidManual11",
                session=_RouterSession(yt_manual_handler),  # type: ignore[arg-type]
            )
            self.assertEqual(res_yt_manual.source, "youtube_captions")
            self.assertTrue(res_yt_manual.synced)
            self.assertEqual(len(res_yt_manual.lines), 2)
            self.assertEqual(res_yt_manual.lines[0].timestamp_ms, 1200)
            self.assertEqual(res_yt_manual.lines[0].text, "Manual caption")

            # Tier 3b: YouTube auto-generated ASR captions fallback
            watch_html_asr = (
                '<script>{"captionTracks":['
                '{"baseUrl":"https://www.youtube.com/api/timedtext?v=vidAsr22222&kind=asr","languageCode":"en","kind":"asr"}'
                ']}</script>'
            )
            json3_asr = json.dumps(
                {"events": [{"tStartMs": 3000, "segs": [{"utf8": "Auto generated line"}]}]}
            )

            def yt_asr_handler(url: str, _params: dict[str, str]) -> _Resp:
                if "youtube.com/watch" in url:
                    return _Resp(200, text_data=watch_html_asr)
                if "api/timedtext" in url:
                    return _Resp(200, text_data=json3_asr)
                return _Resp(404, {})

            res_yt_asr = await client.fetch_lyrics(
                "ArtistYT",
                "AutoTrack",
                youtube_video_id="vidAsr22222",
                session=_RouterSession(yt_asr_handler),  # type: ignore[arg-type]
            )
            self.assertEqual(res_yt_asr.source, "youtube_auto")
            self.assertTrue(res_yt_asr.synced)
            self.assertEqual(res_yt_asr.lines[0].timestamp_ms, 3000)
            self.assertEqual(res_yt_asr.lines[0].text, "Auto generated line")

            # Cached hit preserves source label
            cached_asr = await client.fetch_lyrics("ArtistYT", "AutoTrack")
            self.assertTrue(cached_asr.from_cache)
            self.assertEqual(cached_asr.source, "youtube_auto")
            client.close()

    async def test_like_button_youtube_rate_and_local_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            daemon = CoreDaemon(
                socket_path=Path(td) / "daemon.sock",
                config_path=Path(td) / "config.json",
            )
            daemon.secrets_vault = SecretsVault(backend=InMemorySecretBackend())
            svc = MusicPlayerService(
                daemon,
                lyrics_cache_path=Path(td) / "lyrics.db",
                art_cache_dir=Path(td) / "art",
            )

            svc.mpris.state.player_bus_name = "org.mpris.MediaPlayer2.chromium.instance1"
            svc.mpris.state.player_name = "Helium"
            svc.mpris.state.title = "Test Song"
            svc.mpris.state.artist = "Test Artist"
            svc.mpris.state.youtube_video_id = "dQw4w9WgXcQ"

            # Without Google token: saves locally and prompts sign-in
            res_local = await svc.handle_action("toggle_liked", {})
            self.assertTrue(res_local["liked"])
            self.assertTrue(svc.qml_bridge.isLiked)
            self.assertIn("Sign in with Google", svc.qml_bridge.likeStatusMessage)

            # Toggle off back to unliked before testing authenticated sync
            res_unlocal = await svc.handle_action("toggle_liked", {})
            self.assertFalse(res_unlocal["liked"])
            self.assertFalse(svc.qml_bridge.isLiked)

            # With Google token: POST videos/rate with rating=like then rating=none
            await daemon.secrets_vault.set_secret("google", "access_token", "ya29.test-token")
            post_calls: list[tuple[str, dict[str, str], dict[str, str]]] = []

            class _FakePostResp:
                status = 204

                async def __aenter__(self) -> "_FakePostResp":
                    return self

                async def __aexit__(self, *_exc: object) -> None:
                    return None

            class _FakeClientSession:
                def __init__(self, *_args: object, **_kwargs: object) -> None:
                    pass

                async def __aenter__(self) -> "_FakeClientSession":
                    return self

                async def __aexit__(self, *_exc: object) -> None:
                    return None

                def post(
                    self,
                    url: str,
                    params: dict[str, str] | None = None,
                    headers: dict[str, str] | None = None,
                    **_kwargs: object,
                ) -> _FakePostResp:
                    post_calls.append((url, dict(params or {}), dict(headers or {})))
                    return _FakePostResp()

            with patch("widgets.w06_music_player.service.aiohttp.ClientSession", _FakeClientSession):
                res_like = await svc.handle_action("toggle_like", {})
                self.assertTrue(res_like["liked"])
                self.assertTrue(res_like["youtube_synced"])
                self.assertTrue(svc.qml_bridge.isLiked)
                self.assertEqual(svc.qml_bridge.likeStatusMessage, "Liked on YouTube")

                res_unlike = await svc.handle_action("toggle_like", {})
                self.assertFalse(res_unlike["liked"])
                self.assertTrue(res_unlike["youtube_synced"])
                self.assertFalse(svc.qml_bridge.isLiked)
                self.assertEqual(svc.qml_bridge.likeStatusMessage, "Unliked")

            self.assertEqual(len(post_calls), 2)
            self.assertIn("googleapis.com/youtube/v3/videos/rate", post_calls[0][0])
            self.assertEqual(post_calls[0][1], {"id": "dQw4w9WgXcQ", "rating": "like"})
            self.assertEqual(post_calls[0][2]["Authorization"], "Bearer ya29.test-token")
            self.assertEqual(post_calls[1][1], {"id": "dQw4w9WgXcQ", "rating": "none"})
            await svc.stop()

    async def test_shuffle_and_loop_cycling_with_optimistic_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            daemon = CoreDaemon(
                socket_path=Path(td) / "daemon.sock",
                config_path=Path(td) / "config.json",
            )
            svc = MusicPlayerService(
                daemon,
                lyrics_cache_path=Path(td) / "lyrics.db",
                art_cache_dir=Path(td) / "art",
            )

            # Simulate browser MPRIS player rejecting Properties.Set
            class _RejectingProps:
                async def call_set(self, *_args: object) -> None:
                    raise RuntimeError("org.freedesktop.DBus.Error.NotSupported")

            svc.mpris._active_bus_name = "org.mpris.MediaPlayer2.chromium.instance99"
            svc.mpris._active_props_iface = _RejectingProps()

            res_shuf = await svc.handle_action("toggle_shuffle", {})
            self.assertTrue(res_shuf["shuffle"])
            self.assertTrue(svc.qml_bridge.shuffleEnabled)

            res_loop1 = await svc.handle_action("cycle_loop", {})
            self.assertEqual(res_loop1["loop_status"], "Playlist")
            self.assertEqual(svc.qml_bridge.loopStatus, "Playlist")

            res_loop2 = await svc.handle_action("cycle_loop", {})
            self.assertEqual(res_loop2["loop_status"], "Track")
            self.assertEqual(svc.qml_bridge.loopStatus, "Track")

            res_loop3 = await svc.handle_action("cycle_loop", {})
            self.assertEqual(res_loop3["loop_status"], "None")
            self.assertEqual(svc.qml_bridge.loopStatus, "None")

            # Also verify Properties.Set passes Variant('b', ...) / Variant('s', ...) when accepted
            recorded_sets: list[tuple[str, str, object]] = []

            class _AcceptingProps:
                async def call_set(self, iface: str, prop: str, variant: object) -> None:
                    recorded_sets.append((iface, prop, variant))

            svc.mpris._active_props_iface = _AcceptingProps()
            self.assertTrue(await svc.mpris.set_shuffle(False))
            self.assertEqual(await svc.mpris.cycle_loop_status(), "Playlist")
            self.assertEqual(recorded_sets[0][1], "Shuffle")
            self.assertEqual(getattr(recorded_sets[0][2], "value", None), False)
            self.assertEqual(recorded_sets[1][1], "LoopStatus")
            self.assertEqual(getattr(recorded_sets[1][2], "value", None), "Playlist")

            await svc.stop()

    async def test_track_change_clears_stale_lyrics_and_empty_not_found(self) -> None:
        import asyncio

        with tempfile.TemporaryDirectory() as td:
            daemon = CoreDaemon(
                socket_path=Path(td) / "daemon.sock",
                config_path=Path(td) / "config.json",
            )
            svc = MusicPlayerService(
                daemon,
                lyrics_cache_path=Path(td) / "lyrics.db",
                art_cache_dir=Path(td) / "art",
            )

            fetch_gate = asyncio.Event()

            async def fake_fetch_lyrics(
                artist: str,
                title: str,
                album: str = "",
                duration_sec: int = 0,
                youtube_video_id: str = "",
            ) -> LyricsResult:
                if title == "Song With Lyrics":
                    return LyricsResult(
                        cache_key="a::song with lyrics",
                        artist=artist,
                        title=title,
                        synced=True,
                        lines=[LyricLine(timestamp_ms=1000, text="Hello world")],
                        source="lrclib",
                    )
                await fetch_gate.wait()
                return LyricsResult(
                    cache_key="a::instrumental",
                    artist=artist,
                    title=title,
                    not_found=True,
                )

            svc.lyrics_client.fetch_lyrics = fake_fetch_lyrics  # type: ignore[method-assign]
            try:
                # 1. Track 1 loads lyrics
                await svc._on_mpris_state(
                    MprisTrackState(
                        player_bus_name="org.mpris.MediaPlayer2.spotify",
                        title="Song With Lyrics",
                        artist="Artist A",
                        playback_status="Playing",
                    )
                )
                await asyncio.sleep(0.02)
                self.assertEqual(len(svc.qml_bridge.lyricsLines), 1)
                self.assertFalse(svc.qml_bridge.lyricsLoading)

                # 2. Track 2 starts -> previous track's lyrics must clear IMMEDIATELY
                await svc._on_mpris_state(
                    MprisTrackState(
                        player_bus_name="org.mpris.MediaPlayer2.spotify",
                        title="Instrumental",
                        artist="Artist B",
                        playback_status="Playing",
                    )
                )
                self.assertEqual(svc.qml_bridge.lyricsLines, [])
                self.assertEqual(svc.qml_bridge.plainLyrics, "")
                self.assertEqual(svc.qml_bridge.activeLyricIndex, -1)
                self.assertTrue(svc.qml_bridge.lyricsLoading)

                # 3. Track 2 finishes with not_found=True -> remains empty, not loading
                fetch_gate.set()
                await asyncio.sleep(0.02)
                self.assertFalse(svc.qml_bridge.lyricsLoading)
                self.assertEqual(svc.qml_bridge.lyricsLines, [])
                self.assertEqual(svc.qml_bridge.plainLyrics, "")
            finally:
                await svc.stop()

    async def test_instrumental_and_mismatched_lyrics_return_not_found(self) -> None:
        class _Resp:
            def __init__(self, status: int, json_data: object = None, text_data: str = "") -> None:
                self.status = status
                self._json_data = json_data
                self._text_data = text_data

            async def json(self, **_kwargs: object) -> object:
                return self._json_data

            async def text(self) -> str:
                return self._text_data

            async def __aenter__(self) -> "_Resp":
                return self

            async def __aexit__(self, *_exc: object) -> None:
                return None

        class _Router:
            def __init__(self, fn: object) -> None:
                self._fn = fn

            def get(self, url: str, params: dict[str, str] | None = None, **_kwargs: object) -> _Resp:
                return self._fn(url, params or {})  # type: ignore[operator]

        with tempfile.TemporaryDirectory() as td:
            client = LyricsClient(cache_path=Path(td) / "lyrics.db")

            # 1. Explicit instrumental title short-circuits to not_found
            res_inst_title = await client.fetch_lyrics(
                "Composer", "Epic Boss Theme (Instrumental)", session=_Router(lambda _u, _p: _Resp(404, {}))  # type: ignore[arg-type]
            )
            self.assertTrue(res_inst_title.not_found)
            self.assertEqual(res_inst_title.lines, [])

            # 2. LRCLIB exact returns instrumental=True -> rejected
            def inst_flag_handler(url: str, _params: dict[str, str]) -> _Resp:
                if url == LRCLIB_API_URL:
                    return _Resp(200, {"instrumental": True, "plainLyrics": "should ignore"})
                return _Resp(404, {})

            res_inst_flag = await client.fetch_lyrics(
                "Camellia", "Ghost", duration_sec=300, session=_Router(inst_flag_handler)  # type: ignore[arg-type]
            )
            self.assertTrue(res_inst_flag.not_found)

            # 3. LRCLIB search returns unrelated song title/artist -> rejected
            def mismatch_handler(url: str, _params: dict[str, str]) -> _Resp:
                if url == LRCLIB_SEARCH_URL:
                    return _Resp(
                        200,
                        [
                            {
                                "trackName": "Completely Different Song",
                                "artistName": "Unrelated Pop Star",
                                "duration": 210,
                                "syncedLyrics": "[00:05.00]Wrong lyrics",
                            }
                        ],
                    )
                return _Resp(404, {})

            res_mismatch = await client.fetch_lyrics(
                "Xi", "Freedom Dive", duration_sec=210, session=_Router(mismatch_handler)  # type: ignore[arg-type]
            )
            self.assertTrue(res_mismatch.not_found)

            # 4. YouTube ASR with only [Music] / music notes noise -> rejected
            watch_html = (
                '<script>{"captionTracks":['
                '{"baseUrl":"https://www.youtube.com/api/timedtext?v=vidInst9999&kind=asr","languageCode":"en","kind":"asr"}'
                ']}</script>'
            )
            noisy_json3 = json.dumps(
                {
                    "events": [
                        {"tStartMs": 1000, "segs": [{"utf8": "[Music]"}]},
                        {"tStartMs": 5000, "segs": [{"utf8": "[Applause]"}]},
                    ]
                }
            )

            def noisy_yt_handler(url: str, _params: dict[str, str]) -> _Resp:
                if "youtube.com/watch" in url:
                    return _Resp(200, text_data=watch_html)
                if "api/timedtext" in url:
                    return _Resp(200, text_data=noisy_json3)
                return _Resp(404, {})

            res_noisy = await client.fetch_lyrics(
                "Piano Guy",
                "Moonlight Sonata",
                youtube_video_id="vidInst9999",
                session=_Router(noisy_yt_handler),  # type: ignore[arg-type]
            )
            self.assertTrue(res_noisy.not_found)
            client.close()

    async def test_album_color_extraction_and_live_mode_switching(self) -> None:
        from PySide6.QtGui import QColor, QImage, QPainter
        from widgets.w06_music_player.service import extract_art_colors

        with tempfile.TemporaryDirectory() as td:
            # Create a vibrant cyan/teal cover image with black letterbox bars
            art_path = Path(td) / "cover.png"
            img = QImage(64, 64, QImage.Format.Format_ARGB32)
            img.fill(QColor(0, 0, 0))
            painter = QPainter(img)
            painter.fillRect(0, 10, 64, 44, QColor(20, 210, 230))
            painter.end()
            self.assertTrue(img.save(str(art_path)))

            extracted = extract_art_colors(f"file://{art_path}")
            self.assertIsNotNone(extracted)
            assert extracted is not None
            accent, bg_tint = extracted
            # Cyan dominant hue (~186 deg) -> blue/green channels clearly exceed red
            self.assertGreater(accent.blue(), accent.red() + 60)
            self.assertGreater(bg_tint.blue(), bg_tint.red() + 10)
            self.assertGreater(bg_tint.alpha(), 0)
            self.assertLess(bg_tint.alpha(), 200)

            daemon = CoreDaemon(
                socket_path=Path(td) / "daemon.sock",
                config_path=Path(td) / "config.json",
            )
            svc = MusicPlayerService(
                daemon,
                lyrics_cache_path=Path(td) / "lyrics.db",
                art_cache_dir=Path(td) / "art",
            )
            await svc.start()
            try:
                # Default is KDE color mode -> useAlbumColors is False
                self.assertEqual(svc.qml_bridge.colorMode, "kde")
                self.assertFalse(svc.qml_bridge.useAlbumColors)

                # Track with artwork arrives
                svc.mpris.state.art_local_path = f"file://{art_path}"
                await svc._on_mpris_state(svc.mpris.state)
                self.assertFalse(svc.qml_bridge.useAlbumColors)

                # Settings Hub broadcasts config_updated switching to "album"
                await daemon.ipc_bus.publish(
                    "config_updated",
                    {"source": "09_settings_hub", "config": {"music": {"color_mode": "album"}}},
                )
                self.assertEqual(svc.qml_bridge.colorMode, "album")
                self.assertTrue(svc.qml_bridge.useAlbumColors)
                self.assertGreater(svc.qml_bridge.albumAccentColor.blue(), svc.qml_bridge.albumAccentColor.red() + 60)

                # Switch back to KDE colors live
                await daemon.ipc_bus.publish(
                    "config_updated",
                    {"source": "09_settings_hub", "config": {"music": {"color_mode": "kde"}}},
                )
                self.assertFalse(svc.qml_bridge.useAlbumColors)
            finally:
                await svc.stop()

    async def test_browser_extension_ws_bridge_two_way_sync(self) -> None:
        import asyncio
        import aiohttp

        with tempfile.TemporaryDirectory() as td:
            daemon = CoreDaemon(
                socket_path=Path(td) / "daemon.sock",
                config_path=Path(td) / "config.json",
            )
            svc = MusicPlayerService(
                daemon,
                lyrics_cache_path=Path(td) / "lyrics.db",
                art_cache_dir=Path(td) / "art",
                browser_bridge_port=0,
                enable_browser_bridge=True,
            )
            await svc.start()
            try:
                port = svc.browser_bridge.bound_port
                self.assertGreater(port, 0)

                # Mark active player as Helium (Chromium browser)
                svc.mpris.state.player_bus_name = "org.mpris.MediaPlayer2.chromium.instance42"
                svc.mpris.state.player_name = "Helium"
                svc.mpris.state.title = "Test YT Song"
                svc.mpris.state.artist = "Test Artist"
                svc.mpris.state.youtube_video_id = "dQw4w9WgXcQ"

                async with aiohttp.ClientSession() as session:
                    async with session.ws_connect(f"http://127.0.0.1:{port}/ws") as ws:
                        hello = await ws.receive_json()
                        self.assertEqual(hello["type"], "hello")

                        # 1. Extension sends initial YouTube tab state -> syncs into widget
                        await ws.send_json(
                            {
                                "type": "state",
                                "tabId": 77,
                                "site": "youtube_music",
                                "videoId": "dQw4w9WgXcQ",
                                "title": "Test YT Song",
                                "isPlaying": True,
                                "volume": 0.65,
                                "muted": False,
                                "liked": True,
                                "shuffle": True,
                                "loopStatus": "Playlist",
                            }
                        )
                        await asyncio.sleep(0.05)
                        self.assertAlmostEqual(svc.user_volume, 0.65, places=2)
                        self.assertTrue(svc.qml_bridge.isLiked)
                        self.assertTrue(svc.qml_bridge.shuffleEnabled)
                        self.assertEqual(svc.qml_bridge.loopStatus, "Playlist")

                        # 2. Widget sets volume to 50% -> extension receives set_volume 0.5
                        res_vol = await svc.handle_action("set_volume", {"volume": 0.50})
                        self.assertTrue(res_vol["via_extension"])
                        cmd_vol = await ws.receive_json()
                        self.assertEqual(cmd_vol["action"], "set_volume")
                        self.assertEqual(cmd_vol["tabId"], 77)
                        self.assertAlmostEqual(cmd_vol["volume"], 0.50, places=2)

                        # 3. Widget clicks Like, Shuffle, Loop -> extension receives each command
                        res_like = await svc.handle_action("toggle_liked", {})
                        self.assertEqual(res_like.get("via"), "browser_extension")
                        self.assertTrue(res_like["youtube_synced"])
                        cmd_like = await ws.receive_json()
                        self.assertEqual(cmd_like["action"], "toggle_like")

                        await svc.handle_action("toggle_shuffle", {})
                        cmd_shuf = await ws.receive_json()
                        self.assertEqual(cmd_shuf["action"], "toggle_shuffle")

                        await svc.handle_action("cycle_loop", {})
                        cmd_loop = await ws.receive_json()
                        self.assertEqual(cmd_loop["action"], "cycle_loop")

                        # 4. Audio ducking sends scaled volume to extension, then restores 0.50
                        await svc.apply_duck_gain(0.25)
                        cmd_duck = await ws.receive_json()
                        self.assertEqual(cmd_duck["action"], "set_volume")
                        self.assertAlmostEqual(cmd_duck["volume"], 0.125, places=3)

                        await svc.apply_duck_gain(1.0)
                        cmd_restore = await ws.receive_json()
                        self.assertEqual(cmd_restore["action"], "set_volume")
                        self.assertAlmostEqual(cmd_restore["volume"], 0.50, places=2)
            finally:
                await svc.stop()

    def test_multi_accent_album_palette_mono_linear_and_mesh_and_no_progress_bar_bug(self) -> None:
        from PySide6.QtGui import QColor, QImage, QPainter
        from widgets.w06_music_player.service import extract_art_palette

        # Guard: page_bridge.js must NEVER match generic tp-yt-paper-slider (which hits #progress-bar!)
        pb_path = Path(__file__).resolve().parents[2] / "extensions" / "youtube-media-bridge" / "page_bridge.js"
        pb_src = pb_path.read_text(encoding="utf-8")
        self.assertNotIn("ytmusic-player-bar tp-yt-paper-slider", pb_src)

        with tempfile.TemporaryDirectory() as td:
            # 1. Mono accent (single vibrant purple) -> mode == "mono", 1 accent
            p_mono = Path(td) / "mono.png"
            img1 = QImage(64, 64, QImage.Format.Format_ARGB32)
            img1.fill(QColor(150, 40, 230))
            img1.save(str(p_mono))
            pal1 = extract_art_palette(f"file://{p_mono}")
            self.assertIsNotNone(pal1)
            assert pal1 is not None
            self.assertEqual(pal1["mode"], "mono")
            self.assertEqual(len(pal1["accents"]), 1)

            # 2. Two distinct vertical accents (blue top, orange bottom) -> mode == "linear", sorted top->bottom
            p_lin = Path(td) / "linear.png"
            img2 = QImage(64, 64, QImage.Format.Format_ARGB32)
            pt2 = QPainter(img2)
            pt2.fillRect(0, 0, 64, 32, QColor(30, 120, 240))    # Blue top
            pt2.fillRect(0, 32, 64, 32, QColor(245, 130, 25))   # Orange bottom
            pt2.end()
            img2.save(str(p_lin))
            pal2 = extract_art_palette(f"file://{p_lin}")
            self.assertIsNotNone(pal2)
            assert pal2 is not None
            self.assertEqual(pal2["mode"], "linear")
            self.assertEqual(len(pal2["accents"]), 2)
            self.assertLess(pal2["accents"][0]["y"], pal2["accents"][1]["y"])
            top_col = QColor(pal2["accents"][0]["color"])
            bot_col = QColor(pal2["accents"][1]["color"])
            self.assertGreater(top_col.blue(), top_col.red())
            self.assertGreater(bot_col.red(), bot_col.blue())

            # 3. Three distinct spatial accents (red top-left, green top-right, blue bottom) -> mode == "mesh"
            p_mesh = Path(td) / "mesh.png"
            img3 = QImage(64, 64, QImage.Format.Format_ARGB32)
            pt3 = QPainter(img3)
            pt3.fillRect(0, 0, 32, 32, QColor(235, 35, 50))     # Red top-left
            pt3.fillRect(32, 0, 32, 32, QColor(30, 215, 85))    # Green top-right
            pt3.fillRect(0, 32, 64, 32, QColor(35, 95, 240))    # Blue bottom
            pt3.end()
            img3.save(str(p_mesh))
            pal3 = extract_art_palette(f"file://{p_mesh}")
            self.assertIsNotNone(pal3)
            assert pal3 is not None
            self.assertEqual(pal3["mode"], "mesh")
            self.assertEqual(len(pal3["accents"]), 3)
            # Verify spatial centroids actually reflect album quadrants
            for item in pal3["accents"]:
                c = QColor(item["color"])
                if c.red() > c.green() + 40 and c.red() > c.blue() + 40:
                    self.assertLess(item["x"], 0.45)
                    self.assertLess(item["y"], 0.45)
                elif c.green() > c.red() + 40 and c.green() > c.blue() + 40:
                    self.assertGreater(item["x"], 0.55)
                    self.assertLess(item["y"], 0.45)
                elif c.blue() > c.red() + 40 and c.blue() > c.green() + 40:
                    self.assertGreater(item["y"], 0.55)


class TestMusicQmlCompilation(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QGuiApplication.instance() or QGuiApplication([])

    def test_music_widget_qml_compiles_with_zero_errors(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            daemon = CoreDaemon(
                socket_path=Path(td) / "daemon.sock",
                config_path=Path(td) / "config.json",
            )
            plugin = register_widget(daemon)
            svc = MusicPlayerService(
                daemon,
                lyrics_cache_path=Path(td) / "lyrics.db",
                art_cache_dir=Path(td) / "art",
            )

            engine = QQmlEngine()
            engine.addImportPath(str(AppPaths.UI_DIR))
            engine.addImageProvider("wallpaper", WallpaperProvider())
            engine.rootContext().setContextProperty("AppPaths", AppPathsContext())
            engine.rootContext().setContextProperty("ThemeTokens", ThemeTokens())
            engine.rootContext().setContextProperty("WidgetId", plugin.widget_id)
            for k, v in svc.get_qml_context_objects().items():
                engine.rootContext().setContextProperty(k, v)

            comp = QQmlComponent(engine, QUrl.fromLocalFile(str(plugin.qml_entry)))
            errors = [e.toString() for e in comp.errors()]
            self.assertEqual(errors, [], f"MusicWidget.qml errors: {errors}")
            obj = comp.create()
            self.assertIsNotNone(obj, f"Failed to instantiate MusicWidget.qml: {comp.errorString()}")
            self.assertEqual(obj.property("width"), 876)
            self.assertEqual(obj.property("height"), 240)

            # Verify W2 empty-state displays "No lyrics" when lyricsLines is empty and not loading
            svc._lyrics_open = True
            svc.qml_bridge.lyricsChanged.emit()
            from PySide6.QtTest import QTest
            QTest.qWait(320)
            texts = [child for child in obj.findChildren(QObject) if child.property("text") is not None]
            no_lyrics_items = [t for t in texts if t.property("text") == "No lyrics"]
            self.assertEqual(len(no_lyrics_items), 1)
            self.assertTrue(bool(no_lyrics_items[0].property("visible")))

            obj.deleteLater()
            svc.lyrics_client.close()

    def test_zero_unicode_icons_and_svg_assets_exist(self) -> None:
        qml_path = (
            AppPaths.SRC_DIR / "widgets" / "w06_music_player" / "MusicWidget.qml"
        )
        text = qml_path.read_text(encoding="utf-8")
        # Verify pure ASCII (zero special Unicode glyphs)
        non_ascii = [ch for ch in text if ord(ch) > 127]
        self.assertEqual(non_ascii, [], f"Found non-ASCII chars in MusicWidget.qml: {non_ascii}")

        # Verify every SvgIcon name exists in assets/icons/*.svg
        icon_names = re.findall(r'name:\s*(?:root\.isPlaying\s*\?\s*"([^"]+)"\s*:\s*"([^"]+)"|"([^"]+)")', text)
        flat_names = {n for group in icon_names for n in group if n}
        self.assertGreaterEqual(len(flat_names), 10)
        for name in flat_names:
            svg_file = AppPaths.ICONS_DIR / f"{name}.svg"
            self.assertTrue(svg_file.exists(), f"Missing SVG icon: {svg_file}")


if __name__ == "__main__":
    unittest.main()
