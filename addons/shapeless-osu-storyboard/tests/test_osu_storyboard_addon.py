"""Comprehensive unit & Shapeless integration tests for shapeless-osu-storyboard."""
from __future__ import annotations

import asyncio
import json
import math
from pathlib import Path
import sys
import zipfile
from typing import Any

import pytest

ADDON_ROOT = Path(__file__).resolve().parents[1]
SHAPELESS_SRC = Path("/home/rebta/.gemini/antigravity/scratch/smart-widget-project/src")

for p in (str(ADDON_ROOT), str(SHAPELESS_SRC)):
    if p not in sys.path:
        sys.path.insert(0, p)

from osu_storyboard_backend.easing import apply_easing
from osu_storyboard_backend.library import (
    BeatmapLibrary,
    lazer_hash_path,
    match_track_to_storyboard,
    parse_lazer_storage_ini,
)
from osu_storyboard_backend.media_interceptor import MediaSnapshot, classify_media_source
from osu_storyboard_backend.storyboard_parser import (
    create_demo_storyboard,
    parse_storyboard_texts,
)


@pytest.fixture(scope="module")
def qt_app() -> Any:
    from PySide6.QtGui import QGuiApplication

    app = QGuiApplication.instance()
    if app is None:
        app = QGuiApplication([])
    return app


def test_all_35_osu_easings_boundaries() -> None:
    for eid in range(35):
        assert apply_easing(eid, 0.0) == pytest.approx(0.0, abs=1e-6)
        assert apply_easing(eid, 1.0) == pytest.approx(1.0, abs=1e-6)
        mid = apply_easing(eid, 0.5)
        assert math.isfinite(mid)
    # OutQuad at 0.5 = 0.75, InQuad at 0.5 = 0.25
    assert apply_easing(1, 0.5) == pytest.approx(0.75, abs=1e-6)
    assert apply_easing(2, 0.5) == pytest.approx(0.25, abs=1e-6)
    assert apply_easing(4, 0.5) == pytest.approx(0.75, abs=1e-6)
    # OutBack overshoots 1.0 slightly before settling
    assert apply_easing(30, 0.6) > 1.0


def test_storyboard_parser_variables_chains_loops_animations_and_layers() -> None:
    osu_txt = """osu file format v14
[General]
AudioFilename: song.mp3
WidescreenStoryboard: 1

[Metadata]
Title:Fallen Symphony
Artist:Ludicin

[Events]
0,0,"bg.jpg",0,0
Video,500,"movie.mp4"
Sprite,Fail,Centre,"fail.png",320,240
 F,0,0,5000,1
"""
    osb_txt = """[Variables]
$glow="sb\\FX\\Glow.png"
$anim="sb/spark.png"

[Events]
Sprite,Foreground,Centre,$glow,320,240
 F,0,1000,2000,0,1,0.5
 M,0,1000,2000,100,200,300,400
 V,0,1000,2000,1,2,3,4
 R,0,1000,2000,0,1.5
 C,0,1000,2000,255,0,0,0,0,255
 P,0,1000,,A
 P,0,1200,1800,H

Animation,Overlay,TopLeft,$anim,0,0,4,100,LoopForever
 F,0,0,5000,1
 L,0,500
  S,0,0,10,1,2
"""
    sb = parse_storyboard_texts(osu_txt, osb_txt)
    assert sb.title == "Fallen Symphony"
    assert sb.artist == "Ludicin"
    assert sb.background_asset == "bg.jpg"
    assert sb.video_asset == "movie.mp4"
    assert sb.video_offset_ms == 500
    # Fail layer sprite must be filtered out; Foreground + Overlay remain in Z-order
    assert len(sb.sprites) == 2
    assert sb.sprites[0].layer == 3  # Foreground
    assert sb.sprites[1].layer == 4  # Overlay

    # Midpoint of first chain segment (t=1500ms)
    frame = sb.evaluate_frame(1500.0)
    assert len(frame) == 2
    glow = frame[0]
    assert glow.asset_key == "sb/fx/glow.png"
    assert glow.alpha == pytest.approx(0.5, abs=1e-4)
    assert glow.x == pytest.approx(200.0, abs=1e-4)
    assert glow.y == pytest.approx(300.0, abs=1e-4)
    assert glow.scale_x == pytest.approx(2.0, abs=1e-4)
    assert glow.scale_y == pytest.approx(3.0, abs=1e-4)
    assert glow.rotation == pytest.approx(0.75, abs=1e-4)
    assert glow.r == pytest.approx(0.5, abs=1e-4)
    assert glow.b == pytest.approx(0.5, abs=1e-4)
    assert glow.additive is True
    assert glow.flip_h is True

    # Second chain segment of F (t=2500ms -> midpoint from 1.0 to 0.5 = 0.75, H expired, A stays permanent!)
    frame2 = sb.evaluate_frame(2500.0)
    glow2 = frame2[0]
    assert glow2.alpha == pytest.approx(0.75, abs=1e-4)
    assert glow2.additive is True
    assert glow2.flip_h is False

    # Animation frame cycling + compact large loop (500 iterations!)
    anim_ev = frame[1]
    assert anim_ev.asset_key == "sb/spark3.png"  # (1500 // 100) % 4 == 3
    assert anim_ev.scale_x == pytest.approx(1.0, abs=1e-4)  # at rel_t = 0 of loop iter 150


def test_lazer_storage_ini_and_hash_and_osz_library(tmp_path: Path) -> None:
    ini = tmp_path / "storage.ini"
    ini.write_text("FullPath = /mnt/data/osu_lazer\n", encoding="utf-8")
    assert parse_lazer_storage_ini(ini) == Path("/mnt/data/osu_lazer")

    h = "a1b2c3d4e5f60000"
    assert lazer_hash_path(Path("/osu"), h) == Path("/osu/files/a/a1/a1b2c3d4e5f60000")

    # Build a fake .osz archive inside custom folder
    custom_dir = tmp_path / "storyboards"
    custom_dir.mkdir()
    osz = custom_dir / "123456 Ludicin - Fallen Symphony.osz"
    with zipfile.ZipFile(osz, "w") as zf:
        zf.writestr(
            "Ludicin - Fallen Symphony (Mapper) [Expert].osu",
            "osu file format v14\n[General]\nAudioFilename: audio.mp3\n"
            "[Metadata]\nTitle:Fallen Symphony\nArtist:Ludicin\nCreator:Mapper\n"
            "[Events]\n0,0,\"bg.jpg\",0,0\n",
        )
        zf.writestr(
            "Ludicin - Fallen Symphony (Mapper).osb",
            "[Events]\nSprite,Foreground,Centre,\"sb/dot.png\",320,240\n F,0,0,10000,1\n",
        )
        zf.writestr("audio.mp3", b"ID3dummy")
        zf.writestr("bg.jpg", b"JPGdummy")
        zf.writestr("sb/dot.png", b"PNGdummy")

    # Also build a fake cached osu!lazer index + hashed files
    lazer_root = tmp_path / "lazer"
    osu_hash = "1122334455667788"
    osb_hash = "aabbccddeeff0011"
    aud_hash = "9988776655443322"
    for h_val, content in (
        (
            osu_hash,
            b"osu file format v14\n[General]\nAudioFilename: track.mp3\n"
            b"[Metadata]\nTitle:Fracture Ray\nArtist:Sakuzyo\n[Events]\n",
        ),
        (osb_hash, b"[Events]\nSprite,Background,Centre,\"glow.png\",320,240\n F,0,0,5000,1\n"),
        (aud_hash, b"ID3lazer"),
    ):
        hp = lazer_hash_path(lazer_root, h_val)
        hp.parent.mkdir(parents=True, exist_ok=True)
        hp.write_bytes(content)
    (lazer_root / "client.realm").write_bytes(b"T-DB-placeholder")

    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    (cache_dir / "lazer_index.json").write_text(
        json.dumps(
            {
                "version": 1,
                "beatmapsets": [
                    {
                        "id": "set-1",
                        "online_id": 777777,
                        "title": "Fracture Ray",
                        "title_unicode": "Fracture Ray",
                        "artist": "Sakuzyo",
                        "artist_unicode": "削除",
                        "creator": "Kuro",
                        "audio_file": "track.mp3",
                        "background_file": "",
                        "has_osb": True,
                        "files": {
                            "Sakuzyo - Fracture Ray.osu": osu_hash,
                            "Sakuzyo - Fracture Ray.osb": osb_hash,
                            "track.mp3": aud_hash,
                        },
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    lib = BeatmapLibrary(
        custom_folder=custom_dir,
        lazer_override=str(lazer_root),
        cache_dir=cache_dir,
    )
    entries = asyncio.run(lib.refresh(sync_lazer=False))
    assert len(entries) == 2

    # Fuzzy matcher tests (streaming noise, Topic suffix, Unicode artist!)
    m1, sc1 = match_track_to_storyboard("Ludicin - Topic", "Fallen Symphony (Official Audio)", entries)
    assert m1 is not None and m1.title == "Fallen Symphony" and sc1 >= 0.85

    m2, sc2 = match_track_to_storyboard("削除", "Fracture Ray (Full Ver.)", entries)
    assert m2 is not None and m2.title == "Fracture Ray" and m2.source == "lazer" and sc2 >= 0.85

    m3, _ = match_track_to_storyboard("Totally Different Artist", "Unrelated Podcast Episode", entries)
    assert m3 is None


def test_selective_media_source_classifier() -> None:
    # 1. YouTube Music (via Shapeless browser bridge) -> ALLOWED
    assert (
        classify_media_source(
            bus_name="org.mpris.MediaPlayer2.chromium.instance123",
            player_name="Helium",
            title="Fallen Symphony",
            artist="Ludicin",
            browser_site="youtube_music",
            browser_url="https://music.youtube.com/watch?v=abc12345678",
            browser_title="Fallen Symphony",
            browser_is_playing=True,
        )
        == "youtube_music"
    )

    # 2. Regular YouTube video (www.youtube.com) -> STRICTLY IGNORED!
    assert (
        classify_media_source(
            bus_name="org.mpris.MediaPlayer2.chromium.instance123",
            player_name="Helium",
            title="Fallen Symphony osu! Autoplay",
            artist="SomeChannel",
            browser_site="youtube",
            browser_url="https://www.youtube.com/watch?v=abc12345678",
            browser_title="Fallen Symphony osu! Autoplay",
            browser_is_playing=True,
        )
        == "ignored"
    )

    # 3. Anime stream / video site in browser even if a YTM tab is paused in background -> IGNORED!
    assert (
        classify_media_source(
            bus_name="org.mpris.MediaPlayer2.chromium.instance123",
            player_name="Helium",
            title="Episode 12 VOSTFR - Voiranime",
            artist="voembed.net",
            browser_site="youtube_music",
            browser_url="https://music.youtube.com/watch?v=old",
            browser_title="Fallen Symphony",
            browser_is_playing=False,
        )
        == "ignored"
    )

    # 4. Spotify desktop & web -> ALLOWED
    assert (
        classify_media_source(
            bus_name="org.mpris.MediaPlayer2.spotify",
            player_name="Spotify",
            title="Fracture Ray",
            artist="Sakuzyo",
        )
        == "spotify"
    )
    assert (
        classify_media_source(
            bus_name="org.mpris.MediaPlayer2.firefox.instance99",
            player_name="Firefox",
            art_url="https://i.scdn.co/image/ab67616d0000b27312345",
            title="Fracture Ray",
            artist="Sakuzyo",
        )
        == "spotify"
    )

    # 5. Deezer desktop & web -> ALLOWED
    assert (
        classify_media_source(
            bus_name="org.mpris.MediaPlayer2.deezer",
            player_name="Deezer",
            title="Lost Requiem",
            artist="Ludicin",
        )
        == "deezer"
    )
    assert (
        classify_media_source(
            bus_name="org.mpris.MediaPlayer2.chromium.instance5",
            player_name="Chrome",
            art_url="https://e-cdns-images.dzcdn.net/images/cover/abc/500x500.jpg",
            title="Lost Requiem",
            artist="Ludicin",
        )
        == "deezer"
    )

    # 6. VLC / mpv -> IGNORED
    assert (
        classify_media_source(
            bus_name="org.mpris.MediaPlayer2.vlc",
            player_name="VLC media player",
            title="Fallen Symphony.mp4",
        )
        == "ignored"
    )
    assert (
        classify_media_source(
            bus_name="org.mpris.MediaPlayer2.mpv",
            player_name="mpv",
            title="anime.mkv",
        )
        == "ignored"
    )

    # 7. Self exported player -> "self"
    assert (
        classify_media_source(
            bus_name="org.mpris.MediaPlayer2.shapeless_storyboard",
            player_name="osu! Storyboard",
            title="Fallen Symphony",
        )
        == "self"
    )


def test_shapeless_package_validation_qml_compile_and_interception_flow(
    qt_app: Any, tmp_path: Path
) -> None:
    from core.daemon.daemon import CoreDaemon
    from core.packages.widget_manager import WidgetPackageManager

    # 1. Pack & install our real addon directory with full QML compile & pure-ASCII validation!
    wm = WidgetPackageManager(packages_root=tmp_path / "installed_widgets")
    archive = wm.pack_directory(ADDON_ROOT, tmp_path / "dist")
    assert archive.is_file() and archive.name.endswith(".shapeless-widget")

    installed = wm.install_from_archive(archive, validate_qml_compile=True)
    assert installed.manifest.package_id == "shapeless-osu-storyboard"
    assert installed.manifest.widget_id == "ext_osu_storyboard"

    # 2. Boot CoreDaemon, discover external plugin, and test full interception lifecycle
    daemon = CoreDaemon(
        socket_path=tmp_path / "test.sock",
        config_path=tmp_path / "config.json",
    )
    discovered = daemon.discover_plugins(external_packages_dir=tmp_path / "installed_widgets")
    assert "ext_osu_storyboard" in daemon.plugins
    assert any(p.widget_id == "ext_osu_storyboard" for p in discovered)

    async def _run_lifecycle() -> None:
        plugin = daemon.plugins["ext_osu_storyboard"]
        svc = await plugin.create_service(daemon)
        svc.library.custom_folder = tmp_path / "sb_folder"
        svc.library.cache_dir = tmp_path / "sb_cache"
        # Seed a real storyboard folder matching "Cosmic Storyboard Demo"
        create_demo_storyboard(tmp_path / "sb_folder" / "demo_map")
        await svc.start()
        try:
            assert len(svc.library.entries) >= 1
            assert svc.bridge.storyboardCount >= 1

            # A. Regular YouTube video must NOT trigger interception!
            yt_vid = MediaSnapshot(
                source="ignored",
                bus_name="org.mpris.MediaPlayer2.chromium.instance1",
                player_name="Helium",
                playback_status="Playing",
                title="Cosmic Storyboard Demo",
                artist="Shapeless",
                album="",
                position_ms=1000,
                duration_ms=24000,
                track_key="shapeless::cosmic storyboard demo",
            )
            await svc.process_music_state(yt_vid)
            assert svc.is_intercepting is False
            assert svc.active_entry is None

            # B. YouTube Music playing matched track -> INTERCEPTS & launches wallpaper + MPRIS!
            ytm_snap = MediaSnapshot(
                source="youtube_music",
                bus_name="org.mpris.MediaPlayer2.chromium.instance1",
                player_name="Helium",
                playback_status="Playing",
                title="Cosmic Storyboard Demo (Official Audio)",
                artist="Shapeless - Topic",
                album="",
                position_ms=2000,
                duration_ms=24000,
                track_key="shapeless::cosmic storyboard demo",
            )
            await svc.process_music_state(ytm_snap)
            assert svc.is_intercepting is True
            assert svc.active_entry is not None
            assert svc.renderer.visible is True
            assert svc.mpris_exporter.is_active is True
            assert svc.renderer.step_once() > 0

            # C. Fullscreen app (e.g. osu!) hides wallpaper; exiting fullscreen restores it
            await svc._on_fullscreen_changed("fullscreen_changed", {"is_fullscreen": True})
            assert svc.renderer.visible is False
            await svc._on_fullscreen_changed("fullscreen_changed", {"is_fullscreen": False})
            assert svc.renderer.visible is True

            # D. Releasing back to stream stops storyboard & suppresses re-interception for same track
            await svc.release_interception_to_stream(call_play=False)
            assert svc.is_intercepting is False
            assert svc.active_entry is None
            await svc.process_music_state(ytm_snap)
            assert svc.is_intercepting is False

            # E. Sync-Along mode follows Spotify stream clock + saves per-map offset
            await svc.set_playback_mode("sync")
            spot_snap = MediaSnapshot(
                source="spotify",
                bus_name="org.mpris.MediaPlayer2.spotify",
                player_name="Spotify",
                playback_status="Playing",
                title="Cosmic Storyboard Demo",
                artist="Shapeless",
                album="",
                position_ms=5000,
                duration_ms=24000,
                track_key="shapeless::cosmic storyboard demo",
            )
            await svc.process_music_state(spot_snap)
            assert svc.is_intercepting is False
            assert svc.active_entry is not None
            assert svc.renderer.visible is True
            svc.nudge_sync_offset(150)
            assert svc.bridge.syncOffsetMs == 150
            assert svc.renderer.step_once() > 0

            # F. Instantiate full Main.qml with live StoryboardService bridge -> zero QML warnings/errors
            from PySide6.QtCore import QUrl
            from PySide6.QtQml import QQmlComponent, QQmlEngine
            from core.paths import AppPaths
            from core.ui.LayerShellWindow import AppPathsContext, WallpaperProvider

            engine = QQmlEngine()
            engine.addImportPath(str(AppPaths.UI_DIR))
            engine.addImageProvider("wallpaper", WallpaperProvider())
            ctx = engine.rootContext()
            ctx.setContextProperty("AppPaths", AppPathsContext())
            ctx.setContextProperty("ThemeTokens", daemon.theme_tokens)
            ctx.setContextProperty("StoryboardService", svc.bridge)
            comp = QQmlComponent(engine, QUrl.fromLocalFile(str(installed.qml_path)))
            assert [e.toString() for e in comp.errors()] == []
            obj = comp.create()
            assert obj is not None
            assert obj.property("storyboardCount") >= 1
            obj.deleteLater()
        finally:
            await svc.stop()

    asyncio.run(_run_lifecycle())


def test_mpris_exporter_dbus_interface_introspection_and_priority() -> None:
    from osu_storyboard_backend.mpris_exporter import (
        STORYBOARD_MPRIS_BUS_NAME,
        ExportedTrackMetadata,
        StoryboardMprisExporter,
        build_mpris_interfaces,
        sanitize_dbus_object_path,
    )
    from widgets.w06_music_player.mpris_client import player_priority_rank

    exporter = StoryboardMprisExporter(headless=True)
    exporter._metadata = ExportedTrackMetadata(
        track_id="/org/shapeless/storyboard/lazer-set.123 (test)",
        title="Everlasting Eternity",
        artist="Ludicin",
        length_us=420_000_000,
    )
    import xml.etree.ElementTree as ET

    root_iface, player_iface = build_mpris_interfaces(exporter)
    root_xml = ET.tostring(root_iface.introspect().to_xml(), encoding="unicode")
    player_xml = ET.tostring(player_iface.introspect().to_xml(), encoding="unicode")
    assert "org.mpris.MediaPlayer2" in root_xml
    assert "org.mpris.MediaPlayer2.Player" in player_xml
    assert 'name="PlayPause"' in player_xml
    assert 'name="SetPosition"' in player_xml

    sanitized = sanitize_dbus_object_path("/org/shapeless/storyboard/lazer-set.123 (test)")
    assert sanitized.startswith("/")
    assert "-" not in sanitized and "." not in sanitized and " " not in sanitized
    meta = exporter._build_metadata_dict()
    assert meta["mpris:trackid"].value == sanitized

    # Storyboard MPRIS player must outrank both Spotify and Chromium when Playing or Paused
    assert player_priority_rank(STORYBOARD_MPRIS_BUS_NAME, "Playing") < player_priority_rank(
        "org.mpris.MediaPlayer2.spotify", "Playing"
    )
    assert player_priority_rank(STORYBOARD_MPRIS_BUS_NAME, "Paused") < player_priority_rank(
        "org.mpris.MediaPlayer2.chromium.instance1", "Paused"
    )


def test_audio_volume_curve_auto_skip_and_monitor_resolution(tmp_path: Path) -> None:
    from core.daemon.daemon import CoreDaemon
    from osu_storyboard_backend.audio_player import perceptual_gain
    from osu_storyboard_backend.service import OsuStoryboardService

    # YouTube Music-matched loudness curve (much fuller than old 40 dB 100^v curve)
    assert perceptual_gain(0.0) == 0.0
    assert perceptual_gain(1.0) == 1.0
    assert perceptual_gain(0.50) >= 0.35
    assert perceptual_gain(0.65) >= 0.50

    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(
        json.dumps(
            {
                "widget_screens": {
                    "ext_osu_storyboard": "HDMI-A-1",
                    "06_music_player": "HDMI-A-1",
                }
            }
        ),
        encoding="utf-8",
    )
    daemon = CoreDaemon(socket_path=tmp_path / "s.sock", config_path=cfg_path)
    svc = OsuStoryboardService(
        daemon,
        custom_folder=tmp_path / "sb",
        cache_dir=tmp_path / "cache",
        force_headless=True,
    )
    assert svc._resolve_auto_screen_name() == "HDMI-A-1"
    assert svc.active_screen_label == "Auto (HDMI-A-1)"
    svc.cycle_screen_mode()
    assert svc.screen_mode == "all"
    assert svc.active_screen_label == "All"

    # Verify track-end auto-skip sends 'next' to intercepted bus and blocks re-interception echo
    sent_cmds: list[tuple[str, str]] = []

    async def _fake_send(bus: str, method: str) -> bool:
        sent_cmds.append((bus, method))
        return True

    async def _fake_status(_bus: str) -> str:
        return "Playing"

    async def _run_autoskip() -> None:
        create_demo_storyboard(tmp_path / "sb" / "demo_map")
        await svc.start()
        try:
            svc._send_mpris_command_to_bus = _fake_send  # type: ignore[method-assign]
            svc._read_bus_playback_status = _fake_status  # type: ignore[method-assign]

            ytm_snap = MediaSnapshot(
                source="youtube_music",
                bus_name="org.mpris.MediaPlayer2.chromium.instance7",
                player_name="Helium",
                playback_status="Playing",
                title="Cosmic Storyboard Demo",
                artist="Shapeless",
                album="",
                position_ms=1000,
                duration_ms=24000,
                track_key="shapeless::cosmic storyboard demo",
            )
            await svc.process_music_state(ytm_snap)
            assert svc.is_intercepting is True
            assert svc.active_state_badge == "INTERCEPT: YTM"

            # Simulate song finishing -> auto-skip must send 'next' and deactivate storyboard
            await svc._handle_audio_ended_async()
            assert svc.is_intercepting is False
            assert ("org.mpris.MediaPlayer2.chromium.instance7", "next") in sent_cmds

            # Immediate Playing echo of the OLD track during skip transition must NOT re-intercept
            await svc.process_music_state(ytm_snap)
            assert svc.is_intercepting is False
        finally:
            await svc.stop()

    asyncio.run(_run_autoskip())


def test_native_cpp_engine_parity_culling_and_batching() -> None:
    import numpy as np
    from osu_storyboard_backend.native_engine import get_native_library, load_storyboard_native_texts

    lib = get_native_library()
    assert lib is not None

    for eid in range(35):
        for step in range(11):
            t = step / 10.0
            assert lib.sb_apply_easing_test(eid, t) == pytest.approx(apply_easing(eid, t), abs=1e-12)

    osb_txt = """[Events]
Sprite,Foreground,Centre,"sb/dot.png",320,240
 F,0,0,5000,1
Sprite,Foreground,Centre,"sb/dot.png",400,240
 F,0,0,5000,0.8
Sprite,Foreground,Centre,"sb/dot.png",2000,240
 F,0,0,5000,1
Sprite,Foreground,Centre,"sb/glow.png",320,240
 F,0,0,5000,0.5
 P,0,0,5000,A
Sprite,Foreground,Centre,"sb/hidden.png",320,240
 F,0,0,5000,0
"""
    sb = load_storyboard_native_texts("", osb_txt)
    assert sb is not None
    assert len(sb.sprites) == 5

    inst = np.empty((64, 12), dtype=np.float32)
    batches = np.empty((64, 4), dtype=np.int32)
    sizes = np.full((len(sb.asset_names), 2), 64.0, dtype=np.float32)

    ic, bc, culled = sb.evaluate_packed(1000.0, -107.0, 747.0, 1.0, sizes, inst, batches)
    # Two visible sb/dot.png sprites merge into 1 batch; off-screen (x=2000) is culled; alpha=0 skipped; sb/glow.png is batch #2
    assert ic == 3
    assert bc == 2
    assert culled == 1
    assert int(batches[0, 3]) == 2  # 2 coalesced instances of sb/dot.png
    assert int(batches[1, 1]) == 1  # additive batch for sb/glow.png
    sb.close()


def test_per_monitor_fullscreen_window_occlusion_and_fps_divisor(tmp_path: Path) -> None:
    from core.daemon.daemon import CoreDaemon
    from osu_storyboard_backend.service import OsuStoryboardService
    from osu_storyboard_backend.wallpaper_renderer import compute_rect_union_coverage_ratio

    # Exact 2D sweep-line coverage checks
    hdmi = (1920, 0, 2560, 1440)
    hdmi_avail = (1920, 0, 2560, 1396)
    edp1 = (0, 0, 1920, 1080)

    assert compute_rect_union_coverage_ratio(hdmi, [edp1]) == pytest.approx(0.0)
    assert compute_rect_union_coverage_ratio(hdmi, [hdmi]) == pytest.approx(1.0)
    # Side-by-side half-screen tiled windows covering 100% of HDMI-A-1 available area
    assert compute_rect_union_coverage_ratio(
        hdmi_avail, [(1920, 0, 1280, 1396), (3200, 0, 1280, 1396)]
    ) == pytest.approx(1.0)
    # Single half-screen floating window = 50% coverage (must NOT occlude!)
    assert compute_rect_union_coverage_ratio(hdmi_avail, [(1920, 0, 1280, 1396)]) == pytest.approx(0.5)

    daemon = CoreDaemon(socket_path=tmp_path / "occ.sock", config_path=tmp_path / "occ_cfg.json")
    svc = OsuStoryboardService(
        daemon,
        custom_folder=tmp_path / "sb",
        cache_dir=tmp_path / "cache",
        force_headless=True,
    )

    async def _run() -> None:
        create_demo_storyboard(tmp_path / "sb" / "demo_map")
        await svc.start()
        try:
            await svc.play_demo()
            assert svc.renderer.visible is True

            # 1. Fullscreen app on ANOTHER monitor (eDP-1) MUST keep HDMI-A-1 storyboard running!
            daemon._window_entries = [{"x": 0, "y": 0, "w": 1920, "h": 1080, "fullscreen": True, "app": "game"}]
            daemon._fullscreen_rects = [{"x": 0, "y": 0, "w": 1920, "h": 1080, "fullscreen": True}]
            await svc._on_fullscreen_changed(
                "fullscreen_changed",
                {"is_fullscreen": True, "fullscreen_rects": daemon._fullscreen_rects},
            )
            assert svc.renderer.is_fullscreen_suppressed is False
            assert svc.renderer.is_occluded is False
            assert svc.renderer.visible is True

            # 2. Maximized window covering HDMI-A-1 -> pauses rendering (OCCLUDED)
            daemon._window_entries = [{"x": 1920, "y": 0, "w": 2560, "h": 1396, "fullscreen": False, "app": "firefox"}]
            daemon._fullscreen_rects = []
            await svc._on_kwin_windows_updated("kwin_windows_updated", {"is_fullscreen": False, "fullscreen_rects": []})
            assert svc.renderer.is_occluded is True
            assert svc.active_state_badge == "OCCLUDED"

            # 3. Unmaximizing to half-screen resumes rendering immediately
            daemon._window_entries = [{"x": 1920, "y": 0, "w": 1280, "h": 1396, "fullscreen": False, "app": "firefox"}]
            await svc._on_kwin_windows_updated("kwin_windows_updated", {"is_fullscreen": False, "fullscreen_rects": []})
            assert svc.renderer.is_occluded is False
            assert svc.renderer.visible is True

            # 4. Fullscreen app on HDMI-A-1 itself hides & suppresses storyboard
            daemon._window_entries = [{"x": 1920, "y": 0, "w": 2560, "h": 1440, "fullscreen": True, "app": "osu"}]
            daemon._fullscreen_rects = [{"x": 1920, "y": 0, "w": 2560, "h": 1440, "fullscreen": True}]
            await svc._on_fullscreen_changed(
                "fullscreen_changed",
                {"is_fullscreen": True, "fullscreen_rects": daemon._fullscreen_rects},
            )
            assert svc.renderer.is_fullscreen_suppressed is True
            assert svc.renderer.visible is False
            assert svc.active_state_badge == "FS PAUSED"

            # 5. FPS divisor cycles 1/2 -> 1:1 -> 1/4 on 144 Hz virtual monitor + 4-step Render Scale + Tier 2 toggles
            assert svc.fps_divisor == 2
            assert svc.fps_label == "1/2 (72fps)"
            svc.cycle_fps_divisor()
            assert svc.fps_divisor == 1
            assert svc.fps_label == "1:1 (144fps)"
            svc.cycle_fps_divisor()
            assert svc.fps_divisor == 4
            assert svc.fps_label == "1/4 (36fps)"

            assert svc.render_scale == 1.0
            assert svc.bridge.renderScaleLabel == "100%"
            svc.cycle_render_scale()
            assert svc.render_scale == 0.75
            assert svc.bridge.renderScaleLabel == "75%"
            svc.cycle_render_scale()
            assert svc.render_scale == 0.66
            assert svc.bridge.renderScaleLabel == "66%"
            svc.cycle_render_scale()
            assert svc.render_scale == 0.50
            assert svc.bridge.renderScaleLabel == "50%"
            svc.cycle_render_scale()
            assert svc.render_scale == 1.0

            # 6. Tier 2 Atlas & Scissor toggles + live partial-occlusion scissor rect on half-covered monitor
            assert svc.use_atlas is True
            assert svc.use_scissor is False
            svc.set_use_atlas(False)
            assert svc.use_atlas is False
            assert svc.renderer.use_atlas is False
            svc.set_use_atlas(True)

            # Half-screen window on left half of HDMI-A-1 -> scissor clips to uncovered right half when enabled
            daemon._window_entries = [{"x": 1920, "y": 0, "w": 1280, "h": 1440, "fullscreen": False, "app": "firefox"}]
            daemon._fullscreen_rects = []
            await svc._on_kwin_windows_updated("kwin_windows_updated", {"is_fullscreen": False, "fullscreen_rects": []})
            assert svc.renderer.last_scissor_rect is None  # disabled by default
            svc.set_use_scissor(True)
            assert svc.renderer.last_scissor_rect == (1280, 0, 1280, 1440)
            svc.set_use_scissor(False)
            assert svc.renderer.last_scissor_rect is None
        finally:
            await svc.stop()

    asyncio.run(_run())


def test_tier1_tier2_gpu_optimizations(tmp_path: Path) -> None:
    import numpy as np
    from PIL import Image

    from osu_storyboard_backend.native_engine import load_storyboard_native_texts
    from osu_storyboard_backend.wallpaper_renderer import (
        TextureAtlasPacker,
        compute_uncovered_bounding_box,
        decode_image_asset,
    )

    # 1. Alpha-bbox trimming + compact GL_RG8 grayscale+alpha format + GL_RGB8 opaque format + GL_RGBA8 color alpha
    gray_png = tmp_path / "sparkle.png"
    arr = np.zeros((256, 256, 4), dtype=np.uint8)
    arr[100:120, 80:100] = [200, 200, 200, 255]  # 20x20 grayscale square inside 256x256 transparent canvas
    Image.fromarray(arr, mode="RGBA").save(gray_png)

    dec_gray = decode_image_asset(gray_png)
    assert dec_gray is not None
    assert (dec_gray.orig_w, dec_gray.orig_h) == (256, 256)
    assert (dec_gray.trim_x0, dec_gray.trim_y0, dec_gray.trim_w, dec_gray.trim_h) == (79, 99, 22, 22)
    assert dec_gray.is_opaque is False
    assert dec_gray.gl_format == "rg8"
    assert len(dec_gray.raw_bytes) == 22 * 22 * 2
    assert dec_gray.rgba_bytes_for_atlas is not None
    assert len(dec_gray.rgba_bytes_for_atlas) == 22 * 22 * 4

    opaque_jpg = tmp_path / "bg.jpg"
    Image.new("RGB", (320, 180), (40, 80, 120)).save(opaque_jpg)
    dec_bg = decode_image_asset(opaque_jpg)
    assert dec_bg is not None
    assert dec_bg.is_opaque is True
    assert dec_bg.gl_format == "rgb8"
    assert (dec_bg.trim_w, dec_bg.trim_h) == (320, 180)
    assert len(dec_bg.raw_bytes) == 320 * 180 * 3

    color_png = tmp_path / "tint.png"
    carr = np.zeros((64, 64, 4), dtype=np.uint8)
    carr[10:50, 10:50] = [255, 80, 40, 180]
    Image.fromarray(carr, mode="RGBA").save(color_png)
    dec_col = decode_image_asset(color_png)
    assert dec_col is not None
    assert dec_col.is_opaque is False
    assert dec_col.gl_format == "rgba8"

    # 2. 2048x2048 Shelf Texture Atlas packer
    packer = TextureAtlasPacker(size=512, pad=4)
    p1 = packer.allocate(128, 64)
    p2 = packer.allocate(128, 64)
    assert p1 == (4, 4)
    assert p2 == (136, 4)
    assert packer.count == 2
    assert packer.allocate(300, 300) is None  # exceeds 256px max sprite dimension

    # 3. Exact 2D uncovered bounding box for partial-occlusion glScissor
    mon = (1920, 0, 2560, 1440)
    assert compute_uncovered_bounding_box(mon, []) == (0, 0, 2560, 1440)
    assert compute_uncovered_bounding_box(mon, [(1920, 0, 2560, 1440)]) is None
    assert compute_uncovered_bounding_box(mon, [(1920, 0, 1280, 1440)]) == (1280, 0, 1280, 1440)

    # 4. Native C++17 evaluator v2: opaque full-screen cover culling, atlas batch coalescing, dim folding, frame hash
    osb_txt = """[Events]
Sprite,Background,Centre,"sb/hidden_under.png",320,240
 F,0,0,5000,1
Sprite,Background,Centre,"sb/full_cover.jpg",320,240
 F,0,0,5000,1
Sprite,Foreground,Centre,"sb/star_a.png",200,200
 F,0,0,5000,1
Sprite,Foreground,Centre,"sb/star_b.png",400,200
 F,0,0,5000,1
 M,0,1000,3000,400,200,450,250
"""
    sb = load_storyboard_native_texts("", osb_txt)
    assert sb is not None
    n_assets = len(sb.asset_names)
    asset_info = np.zeros((n_assets, 8), dtype=np.float32)
    asset_uvs = np.zeros((n_assets, 4), dtype=np.float32)

    for aid, nm in enumerate(sb.asset_names):
        if "full_cover" in nm:
            # 1280x720 opaque full-screen cover (standalone batch_group = aid)
            asset_info[aid] = [1280.0, 720.0, 0.0, 0.0, 1280.0, 720.0, 1.0, float(aid)]
            asset_uvs[aid] = [0.0, 0.0, 1.0, 1.0]
        elif "star_" in nm:
            # Both star_a.png and star_b.png live in the shared Texture Atlas (batch_group = -1)!
            asset_info[aid] = [64.0, 64.0, 16.0, 16.0, 32.0, 32.0, 0.0, -1.0]
            asset_uvs[aid] = [0.05 * aid, 0.05, 0.02, 0.02]
        else:
            asset_info[aid] = [200.0, 200.0, 0.0, 0.0, 200.0, 200.0, 0.0, float(aid)]
            asset_uvs[aid] = [0.0, 0.0, 1.0, 1.0]

    inst = np.empty((64, 16), dtype=np.float32)
    batches = np.empty((64, 4), dtype=np.int32)
    unloaded = np.empty(64, dtype=np.int32)

    ic1, bc1, culled1, unl1, bg_occ1, h1 = sb.evaluate_packed_v2(
        500.0, -107.0, 747.0, 1.0, 0.75, asset_info, asset_uvs, inst, batches, unloaded
    )
    # hidden_under.png is culled by full_cover.jpg; full_cover is batch 0 (1 inst); star_a + star_b coalesce into 1 atlas batch!
    assert bg_occ1 is True
    assert unl1 == 0
    assert culled1 >= 1
    assert ic1 == 3
    assert bc1 == 2
    assert int(batches[1, 0]) == -1  # shared atlas batch group
    assert int(batches[1, 3]) == 2   # star_a + star_b coalesced into ONE draw call!
    # Verify dim_scale (0.75) folded directly into RGB
    assert float(inst[0, 12]) == pytest.approx(0.75, abs=1e-5)

    # Identical static time (500ms vs 800ms before move begins) MUST produce identical 64-bit hash!
    _ic2, _bc2, _c2, _u2, _bo2, h2 = sb.evaluate_packed_v2(
        800.0, -107.0, 747.0, 1.0, 0.75, asset_info, asset_uvs, inst, batches, unloaded
    )
    assert h2 == h1

    # Moving star_b at t=2000ms MUST change the 64-bit frame hash!
    _ic3, _bc3, _c3, _u3, _bo3, h3 = sb.evaluate_packed_v2(
        2000.0, -107.0, 747.0, 1.0, 0.75, asset_info, asset_uvs, inst, batches, unloaded
    )
    assert h3 != h1
    sb.close()


def test_manual_media_link_retime_persistence_and_layer_shell_leave(tmp_path: Path) -> None:
    from PySide6.QtGui import QGuiApplication, QHideEvent
    from PySide6.QtQuick import QQuickView

    from core.daemon.daemon import CoreDaemon
    from core.ui.LayerShellWindow import LayerShellWindow
    from osu_storyboard_backend.media_interceptor import MediaSnapshot
    from osu_storyboard_backend.service import OsuStoryboardService

    # 1. Regression check: LayerShellWindow MUST NOT override QQuickView.event() (avoids QSGRenderThread <-> GIL deadlock)
    #    and hideEvent() must still reset stale _is_hovered cleanly.
    assert LayerShellWindow.event is QQuickView.event
    app = QGuiApplication.instance() or QGuiApplication([])
    _ = app
    daemon = CoreDaemon(socket_path=tmp_path / "link.sock", config_path=tmp_path / "link_cfg.json")
    win = LayerShellWindow(
        widget_id="ext_osu_storyboard",
        anchor="bottom_left",
        qml_entry=Path("/home/rebta/.gemini/antigravity/scratch/shapeless-osu-storyboard/qml/Main.qml"),
        surface_size=(480, 468),
        theme_tokens=daemon.theme_tokens,
    )
    win.setHovered(True)
    assert win._is_hovered is True
    win.hideEvent(QHideEvent())
    assert win._is_hovered is False
    win.close()

    # 2. Verify manual media linking, retiming (up to +-60s), persistence, override priority, and unlinking
    sb_dir = tmp_path / "sb"
    create_demo_storyboard(sb_dir / "cosmic_demo")
    svc = OsuStoryboardService(
        daemon,
        custom_folder=sb_dir,
        cache_dir=tmp_path / "cache",
        force_headless=True,
    )

    async def _run() -> None:
        await svc.start()
        try:
            await svc.set_playback_mode("sync")
            assert len(svc.library.entries) >= 1
            demo_entry = svc.library.entries[0]

            # Unrelated YouTube Music track that does NOT fuzzy-match the demo storyboard
            ytm_snap = MediaSnapshot(
                source="youtube_music",
                bus_name="org.mpris.MediaPlayer2.chromium.instance1",
                player_name="Helium",
                playback_status="Playing",
                title="Completely Different Song Name (Remix)",
                artist="Mystery Artist",
                album="Test Album",
                position_ms=12000,
                duration_ms=180000,
                track_key="mystery artist::completely different song name remix",
            )
            await svc.process_music_state(snapshot_override=ytm_snap)
            assert svc.active_entry is None
            assert svc.bridge.canLinkCurrentMedia is True
            assert "Mystery Artist" in svc.bridge.currentMediaLabel

            # Right-click Link & Retime (+1450ms offset)
            ok = await svc.link_entry_to_current_media(demo_entry.entry_id, 1450)
            assert ok is True
            assert svc.active_entry is not None
            assert svc.active_entry.entry_id == demo_entry.entry_id
            assert svc.current_sync_offset_ms == pytest.approx(1450.0)
            assert svc.renderer.visible is True

            # Verify get_entry_link_info and filtered UI row badge reflect the manual link
            info = svc.get_entry_link_info(demo_entry.entry_id)
            assert info["isLinkedToCurrent"] is True
            assert info["offsetMs"] == 1450
            rows = svc.get_filtered_ui_entries()
            linked_rows = [r for r in rows if r["entryId"] == demo_entry.entry_id]
            assert linked_rows and linked_rows[0]["isLinkedToCurrent"] is True
            assert linked_rows[0]["savedOffsetMs"] == 1450

            # Live retime to -8250ms (verifies expanded +-60s range & live sync_clock update)
            svc.set_entry_sync_offset(demo_entry.entry_id, -8250)
            assert svc.current_sync_offset_ms == pytest.approx(-8250.0)
            assert svc.sync_clock.offset_ms == pytest.approx(-8250.0)

            # Verify persisted in config.json and reloaded cleanly in a fresh service instance
            cfg_saved = daemon.config.get("osu_storyboard", {})
            assert ytm_snap.track_key in cfg_saved.get("manual_links", {})
            assert cfg_saved["manual_links"][ytm_snap.track_key]["offset_ms"] == -8250

            svc2 = OsuStoryboardService(
                daemon,
                custom_folder=sb_dir,
                cache_dir=tmp_path / "cache",
                force_headless=True,
            )
            await svc2.start()
            try:
                await svc2.process_music_state(snapshot_override=ytm_snap)
                assert svc2.active_entry is not None
                assert svc2.active_entry.entry_id == demo_entry.entry_id
                assert svc2.current_sync_offset_ms == pytest.approx(-8250.0)

                # Unlink cleanly stops the manually linked storyboard
                unlinked = await svc2.unlink_entry(demo_entry.entry_id, current_only=True)
                assert unlinked is True
                assert ytm_snap.track_key not in svc2._manual_links
                assert svc2.active_entry is None
            finally:
                await svc2.stop()
        finally:
            await svc.stop()

    asyncio.run(_run())


def test_sync_clock_glitch_rejection_and_live_mpris_extrapolation() -> None:
    import time
    from types import SimpleNamespace

    from osu_storyboard_backend.audio_player import StoryboardClock
    from osu_storyboard_backend.media_interceptor import snapshot_from_music_service

    # 1. StoryboardClock rejects a single-poll Chromium Position=0 glitch while playing,
    #    glides smoothly inside the deadband, and still snaps cleanly on genuine seeks.
    clk = StoryboardClock()
    clk.reset(42000.0, playing=True)
    clk.sync_external(0.0, playing=True)  # Single bogus GetAll Position=0 poll
    assert clk.raw_time_ms() >= 41950.0   # Must NOT jump to 0!

    # Second consecutive 0.0 poll confirms a genuine track restart
    clk.sync_external(0.0, playing=True)
    assert clk.raw_time_ms() < 500.0

    # Small jitter (+-20ms inside deadband) does not snap/disturb monotonic cadence
    clk.reset(30000.0, playing=True)
    clk.sync_external(30015.0, playing=True)
    assert abs(clk.raw_time_ms() - 30000.0) < 40.0

    # Genuine seek (>650ms) snaps immediately
    clk.sync_external(95000.0, playing=True)
    assert clk.raw_time_ms() >= 94950.0

    # 2. snapshot_from_music_service extrapolates stale updated_at so 1s polls never jump backward
    fake_state = SimpleNamespace(
        has_player=True,
        player_bus_name="org.mpris.MediaPlayer2.chromium.instance1",
        player_name="Helium",
        track_url="https://music.youtube.com/watch?v=abc",
        art_url="https://lh3.googleusercontent.com/art",
        track_id="/track/1",
        title="Echoes of Memoria",
        artist="Ludicin",
        album="Album",
        playback_status="Playing",
        position_us=10_000_000,  # 10,000 ms sampled 400ms ago
        length_us=180_000_000,
        youtube_video_id="abc",
        updated_at=time.monotonic() - 0.40,
    )
    fake_music = SimpleNamespace(mpris=SimpleNamespace(state=fake_state), browser_bridge=None)
    snap = snapshot_from_music_service(fake_music)
    assert snap is not None
    assert 10350 <= snap.position_ms <= 10550


def test_smart_window_transparency_classifier_configs_and_compositor(tmp_path: Path) -> None:
    from core.daemon.window_transparency import WindowTransparencyClassifier

    # Build a synthetic ~/.config + ~/.local/share mirroring KDE Plasma 6 setups
    cfg = tmp_path / ".config"
    data = tmp_path / ".local" / "share"
    (cfg / "kitty").mkdir(parents=True)
    (cfg / "kitty" / "kitty.conf").write_text("background_opacity 0.65\nbackground_blur 1\n", encoding="utf-8")
    (cfg / "konsolerc").write_text("[Desktop Entry]\nDefaultProfile=Glass.profile\n", encoding="utf-8")
    (data / "konsole").mkdir(parents=True)
    (data / "konsole" / "Glass.profile").write_text("[Appearance]\nColorScheme=Gilded\n", encoding="utf-8")
    (data / "konsole" / "Gilded.colorscheme").write_text("[General]\nBlur=true\nOpacity=0.6\n", encoding="utf-8")
    (cfg / "kdeglobals").write_text("[KDE]\nwidgetStyle=Darkly\n", encoding="utf-8")
    (cfg / "darklyrc").write_text("[Style]\nDolphinViewOpacity=70\nDolphinSidebarOpacity=60\n", encoding="utf-8")
    (cfg / "vesktop").mkdir(parents=True)
    (cfg / "vesktop" / "settings.json").write_text('{"transparencyOption": "none"}', encoding="utf-8")
    (cfg / "kwinrulesrc").write_text(
        "[rule1]\nEnabled=false\nopacityactiverule=2\nopacityactive=70\nwmclass=helium\n"
        "[rule2]\nEnabled=true\nopacityactiverule=2\nopacityactive=80\nwmclass=customglass\n",
        encoding="utf-8",
    )

    clf = WindowTransparencyClassifier(home_dir=tmp_path, refresh_interval_s=0.1)

    # Configured transparent apps -> True
    assert clf.classify_window({"resource_class": "kitty", "opacity": 1.0}) == (True, "app_config")
    assert clf.classify_window({"resource_class": "org.kde.konsole", "opacity": 1.0}) == (True, "app_config")
    assert clf.classify_window({"resource_class": "org.kde.dolphin", "opacity": 1.0}) == (True, "app_config")
    assert clf.classify_window({"resource_class": "customglass", "opacity": 1.0}) == (True, "app_config")

    # Solid apps (opaque browser, game, Vesktop with transparencyOption=none, disabled KWin rule) -> False
    assert clf.classify_window({"resource_class": "helium", "opacity": 1.0}) == (False, "opaque")
    assert clf.classify_window({"resource_class": "vesktop", "opacity": 1.0}) == (False, "opaque")
    assert clf.classify_window({"resource_class": "osu!", "opacity": 1.0}) == (False, "opaque")

    # Live KWin Alt+Scroll / rule opacity < 0.99 marks ANY window transparent immediately
    assert clf.classify_window({"resource_class": "helium", "opacity": 0.85}) == (True, "window_opacity")

    # Layer 2 Wayland compositor surface ground truth (shapeless_glass v1.3+)
    # 1) App with real Wayland blurRegion (>= 10%) -> transparent even if unknown class
    assert clf.classify_window(
        {"resource_class": "mystery-app", "opacity": 1.0},
        compositor_state={"opacity": 1.0, "alpha_multiplier": 1.0, "has_alpha": True, "opaque_ratio": 0.0, "blur_ratio": 0.95},
    ) == (True, "wayland_blur_region")
    # 2) Opaque CSD app (ARGB buffer for rounded corners, but opaque_ratio >= 85%) -> opaque!
    assert clf.classify_window(
        {"resource_class": "kitty", "opacity": 1.0},
        compositor_state={"opacity": 1.0, "alpha_multiplier": 1.0, "has_alpha": True, "opaque_ratio": 0.96, "blur_ratio": 0.0},
    ) == (False, "wayland_opaque_region")
    # 3) Buffer without alpha channel (e.g. XRGB8888 fullscreen game) -> opaque!
    assert clf.classify_window(
        {"resource_class": "kitty", "opacity": 1.0},
        compositor_state={"opacity": 1.0, "alpha_multiplier": 1.0, "has_alpha": False, "opaque_ratio": 0.0, "blur_ratio": 0.0},
    ) == (False, "buffer_no_alpha")

    # Changing Kitty config to opacity 1.0 flips Kitty back to opaque on refresh!
    (cfg / "kitty" / "kitty.conf").write_text("background_opacity 1.0\n", encoding="utf-8")
    (cfg / "vesktop" / "settings.json").write_text('{"transparencyOption": "acrylic"}', encoding="utf-8")
    clf.refresh_if_stale(force=True)
    assert clf.classify_window({"resource_class": "kitty", "opacity": 1.0}) == (False, "opaque")
    assert clf.classify_window({"resource_class": "vesktop", "opacity": 1.0}) == (True, "app_config")


def test_transparent_window_does_not_pause_or_hide_storyboard_wallpaper(tmp_path: Path) -> None:
    from osu_storyboard_backend.wallpaper_renderer import HeadlessWallpaperRenderer

    r = HeadlessWallpaperRenderer()
    r.virtual_screen_geom = (1920, 0, 2560, 1440)
    r.virtual_avail_geom = (1920, 0, 2560, 1396)
    r.set_use_scissor(True)
    r.storyboard = create_demo_storyboard(tmp_path / "demo")
    r.show_wallpaper()
    assert r.visible is True

    # 1. Maximized transparent Kitty covering 100% of screen -> MUST KEEP RUNNING!
    trans_max = {"x": 1920, "y": 0, "w": 2560, "h": 1396, "fullscreen": False, "app": "kitty", "is_transparent": True, "opacity": 1.0}
    running, reason = r.update_window_occlusion([trans_max], [], global_fullscreen=False)
    assert running is True and reason == ""
    assert r.is_occluded is False and r.visible is True
    assert r.last_scissor_rect is None

    # 2. Fullscreen transparent Kitty covering 100% of screen -> MUST KEEP RUNNING!
    trans_fs = {"x": 1920, "y": 0, "w": 2560, "h": 1440, "fullscreen": True, "app": "kitty", "is_transparent": True, "opacity": 1.0}
    running, reason = r.update_window_occlusion([trans_fs], [trans_fs], global_fullscreen=True)
    assert running is True and reason == ""
    assert r.is_fullscreen_suppressed is False and r.visible is True

    # 3. Transparent Kitty ON TOP of solid opaque maximized Helium -> MUST PAUSE (solid Helium blocks wallpaper!)
    opaque_max = {"x": 1920, "y": 0, "w": 2560, "h": 1396, "fullscreen": False, "app": "helium", "is_transparent": False, "opacity": 1.0}
    running, reason = r.update_window_occlusion([opaque_max, trans_max], [], global_fullscreen=False)
    assert reason == "occluded" and r.is_occluded is True

    # 4. Transparent window on left half + opaque window on right half -> scissor ONLY clips opaque right half!
    trans_left = {"x": 1920, "y": 0, "w": 1280, "h": 1440, "fullscreen": False, "app": "kitty", "is_transparent": True}
    opaque_right = {"x": 3200, "y": 0, "w": 1280, "h": 1440, "fullscreen": False, "app": "helium", "is_transparent": False}
    running, reason = r.update_window_occlusion([trans_left, opaque_right], [], global_fullscreen=False)
    assert running is True and reason == ""
    assert r.last_scissor_rect == (0, 0, 1280, 1440)

    # 5. Solid opaque fullscreen osu! -> MUST HIDE IMMEDIATELY!
    opaque_fs = {"x": 1920, "y": 0, "w": 2560, "h": 1440, "fullscreen": True, "app": "osu!", "is_transparent": False, "opacity": 1.0}
    running, reason = r.update_window_occlusion([opaque_fs], [opaque_fs], global_fullscreen=True)
    assert running is False and reason == "fullscreen"
    assert r.is_fullscreen_suppressed is True and r.visible is False


def test_ytm_video_target_resolution_mapping_and_mse_pyav_decoding() -> None:
    import subprocess
    import time

    from osu_storyboard_backend.ytm_video_stream import (
        MseSegmentParser,
        YtmVideoStreamDecoder,
        build_ytdlp_format_selector,
        compute_target_video_resolution,
    )

    # 1. Storyboard render_scale -> YouTube target resolution mapping (1440p & 1080p monitors)
    assert compute_target_video_resolution(1440, 1.00) == (1440, "hd1440", 1440)
    assert compute_target_video_resolution(1440, 0.75) == (1080, "hd1080", 1080)
    assert compute_target_video_resolution(1440, 0.66) == (950, "hd1080", 1080)
    assert compute_target_video_resolution(1440, 0.50) == (720, "hd720", 720)
    assert compute_target_video_resolution(1080, 1.00) == (1080, "hd1080", 1080)
    assert compute_target_video_resolution(1080, 0.75) == (810, "hd720", 720)
    assert compute_target_video_resolution(1080, 0.50) == (540, "large", 480)
    assert "height<=720" in build_ytdlp_format_selector(720)

    # 2. Generate real fMP4 MSE stream via ffmpeg and feed in split chunks into YtmVideoStreamDecoder
    proc = subprocess.run(
        [
            "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=24:duration=2",
            "-c:v", "libx264", "-g", "24", "-keyint_min", "24", "-pix_fmt", "yuv420p",
            "-movflags", "frag_keyframe+empty_moov+default_base_moof", "-f", "mp4", "pipe:1",
        ],
        capture_output=True,
        check=True,
    )
    mp4_bytes = proc.stdout

    # Feed in arbitrary 4096-byte split chunks to exercise box reassembly
    parser = MseSegmentParser()
    parsed_segs = []
    for off in range(0, len(mp4_bytes), 4096):
        parsed_segs.extend(parser.feed(mp4_bytes[off : off + 4096], mime_type='video/mp4; codecs="avc1.4d401e"'))
    assert len(parsed_segs) >= 2
    assert parsed_segs[0].start_ms is not None

    # Decode on background worker thread with target max_output_height=240 (verifying downscale cap!)
    dec = YtmVideoStreamDecoder(video_id="dQw4w9WgXcQ", max_output_height=240)
    try:
        for off in range(0, len(mp4_bytes), 8192):
            dec.ingest_chunk(mp4_bytes[off : off + 8192], video_id="dQw4w9WgXcQ", mime_type="video/mp4")
        frame = None
        deadline = time.monotonic() + 4.0
        while time.monotonic() < deadline:
            frame = dec.get_frame(500.0)
            if frame is not None:
                break
            time.sleep(0.03)
        assert frame is not None
        rgb, w, h = frame
        assert w > 0 and h <= 240
        assert len(rgb) == w * h * 3
        tok1 = dec.peek_frame_token(500.0)
        assert tok1 > 0

        # Continuous playback across segment boundary (500ms -> 1500ms) + backward seek (400ms)
        # must advance frames smoothly with ZERO None drops and bounded lookahead queue!
        deadline2 = time.monotonic() + 4.0
        tok2 = tok1
        while time.monotonic() < deadline2:
            f2 = dec.get_frame(1500.0)
            assert f2 is not None  # Holds last frame cleanly, never drops to None!
            tok2 = dec.peek_frame_token(1500.0)
            if tok2 > tok1:
                break
            time.sleep(0.03)
        assert tok2 > tok1
        assert len(dec._queue) <= 32

        # Backward seek into already-finished segment 0 must re-decode cleanly
        deadline3 = time.monotonic() + 4.0
        tok3 = tok2
        while time.monotonic() < deadline3:
            f3 = dec.get_frame(300.0)
            assert f3 is not None
            tok3 = dec.peek_frame_token(300.0)
            if tok3 > tok2:
                break
            time.sleep(0.03)
        assert tok3 > tok2
    finally:
        dec.close()

    # 3. Multi-tab safety: regular YouTube video in MPRIS MUST stay "ignored" even when YTM tab is open!
    assert (
        classify_media_source(
            bus_name="org.mpris.MediaPlayer2.chromium.instance123",
            player_name="Helium",
            title="La lyceenne: le fantasme le plus banalise du Japon",
            artist="Louis-San",
            browser_site="youtube_music",
            browser_url="https://music.youtube.com/watch?v=other123456",
            browser_title="Eternity [Official Music Video]",
            browser_is_playing=True,
        )
        == "ignored"
    )


def test_ytm_video_wallpaper_service_priority_and_resolution_retargeting(tmp_path: Path, qt_app: Any) -> None:
    _ = qt_app
    from core.daemon.daemon import CoreDaemon
    from osu_storyboard_backend.service import OsuStoryboardService

    async def _run() -> None:
        cfg_file = tmp_path / "config.json"
        cfg_file.write_text(
            json.dumps(
                {
                    "osu_storyboard": {
                        "enabled": True,
                        "playback_mode": "sync",
                        "render_scale": 0.5,
                        "ytm_video_wallpaper": True,
                    }
                }
            ),
            encoding="utf-8",
        )
        daemon = CoreDaemon(socket_path=tmp_path / "ipc.sock", config_path=cfg_file)
        sent_cfgs: list[tuple[bool, int, str]] = []

        class _FakeBridge:
            has_connected_tab = True

            def subscribe_video_chunks(self, _cb: Any) -> Any:
                return lambda: None

            def subscribe_tab_state(self, _cb: Any) -> Any:
                return lambda: None

            async def broadcast_video_wallpaper_config(
                self, *, enabled: bool, target_height: int, target_quality: str = ""
            ) -> bool:
                sent_cfgs.append((enabled, target_height, target_quality))
                return True

            async def request_ytm_video_replay(self, *, preferred_video_id: str = "") -> bool:
                _ = preferred_video_id
                return True

        class _FakeMusicSvc:
            browser_bridge = _FakeBridge()
            mpris = None
            user_volume = 0.8
            qml_bridge = None

        daemon.services["06_music_player"] = _FakeMusicSvc()  # type: ignore[assignment]

        sb_dir = tmp_path / "sb"
        sb_dir.mkdir()
        svc = OsuStoryboardService(
            daemon,
            custom_folder=sb_dir,
            cache_dir=tmp_path / "cache",
            force_headless=True,
        )
        svc._music_svc = daemon.services["06_music_player"]
        await svc.start()
        try:
            # Headless monitor defaults to 2560x1440; render_scale=0.5 -> target 720p (hd720)
            assert svc.target_video_height_px() == 720
            assert svc.target_video_resolution_label == "720p"

            # 1. Regular YouTube video (ignored) -> MUST NOT trigger YTM video wallpaper!
            regular_yt = MediaSnapshot(
                source="ignored",
                bus_name="org.mpris.MediaPlayer2.chromium.instance1",
                player_name="Helium",
                playback_status="Playing",
                title="Random YouTube Vlog",
                artist="Creator",
                album="",
                position_ms=10000,
                duration_ms=300000,
                track_key="creator::random youtube vlog",
                video_id="12345678901",
                has_video=True,
            )
            await svc.process_music_state(snapshot_override=regular_yt)
            assert svc.is_ytm_video_active is False

            # 2. YTM Song mode (ATV, no video) -> MUST NOT trigger blank video wallpaper
            ytm_song = MediaSnapshot(
                source="youtube_music",
                bus_name="org.mpris.MediaPlayer2.chromium.instance1",
                player_name="Helium",
                playback_status="Playing",
                title="Audio Only Track",
                artist="Artist",
                album="",
                position_ms=5000,
                duration_ms=200000,
                track_key="artist::audio only track",
                video_id="abcdefghijk",
                has_video=False,
                music_video_type="MUSIC_VIDEO_TYPE_ATV",
                ytm_av_mode="song",
            )
            await svc.process_music_state(snapshot_override=ytm_song)
            assert svc.is_ytm_video_active is False

            # 3. YTM Official Music Video with no matching storyboard -> activates YTM Video Wallpaper!
            ytm_mv = MediaSnapshot(
                source="youtube_music",
                bus_name="org.mpris.MediaPlayer2.chromium.instance1",
                player_name="Helium",
                playback_status="Playing",
                title="Eternity [Official Music Video]",
                artist="Yooh",
                album="",
                position_ms=12000,
                duration_ms=240000,
                track_key="yooh::eternity official music video",
                video_id="zyxwvutsrqp",
                has_video=True,
                video_width=1280,
                video_height=720,
                music_video_type="MUSIC_VIDEO_TYPE_OMV",
                ytm_av_mode="video",
                mse_hooked=True,
            )
            await svc.process_music_state(snapshot_override=ytm_mv)
            assert svc.is_ytm_video_active is True
            assert svc.renderer.visible is True
            assert svc.active_state_badge == "YTM VID 720p"
            assert sent_cfgs and sent_cfgs[-1] == (True, 720, "hd720")

            # 4. Changing storyboard render_scale -> 75% (1080p) immediately retargets extension!
            svc.set_render_scale(0.75)
            await asyncio.sleep(0.05)
            assert svc.target_video_height_px() == 1080
            assert svc.target_video_resolution_label == "1080p"
            assert sent_cfgs[-1] == (True, 1080, "hd1080")

            # 5. Manual link to an osu! storyboard preempts YTM Video Wallpaper immediately!
            demo_entry = svc.library.ensure_demo_entry()
            svc.library.entries.append(demo_entry)
            ok = await svc.link_entry_to_current_media(demo_entry.entry_id, offset_ms=0)
            assert ok is True
            assert svc.is_ytm_video_active is False
            assert svc.active_entry is not None
            assert svc.active_entry.entry_id == demo_entry.entry_id
            await asyncio.sleep(0.05)
            assert sent_cfgs[-1][0] is False  # Extension video streaming paused while storyboard plays!

            # 6. Toggling ytm_video_wallpaper OFF persists cleanly
            await svc.set_ytm_video_wallpaper(False)
            assert svc.ytm_video_wallpaper is False
            assert daemon.config["osu_storyboard"]["ytm_video_wallpaper"] is False
        finally:
            await svc.stop()

    asyncio.run(_run())


def test_browser_bridge_ytm_video_chunk_http_and_ws_binary() -> None:
    import struct
    import aiohttp

    from widgets.w06_music_player.browser_bridge import BrowserBridgeServer

    async def _run() -> None:
        received: list[tuple[dict[str, Any], bytes]] = []
        srv = BrowserBridgeServer(host="127.0.0.1", port=0)
        unsub = srv.subscribe_video_chunks(lambda meta, data: received.append((meta, data)))
        ok = await srv.start()
        assert ok is True
        port = srv.bound_port
        try:
            async with aiohttp.ClientSession() as sess:
                # 1. CORS / PNA preflight + direct binary POST from music.youtube.com
                async with sess.options(
                    f"http://127.0.0.1:{port}/ytm_video/chunk",
                    headers={"Origin": "https://music.youtube.com"},
                ) as opt_resp:
                    assert opt_resp.status == 204
                    assert opt_resp.headers.get("Access-Control-Allow-Private-Network") == "true"

                async with sess.post(
                    f"http://127.0.0.1:{port}/ytm_video/chunk?videoId=dQw4w9WgXcQ&mime=video%2Fmp4&sbId=1&seq=1&isInit=1",
                    headers={"Origin": "https://music.youtube.com", "Content-Type": "application/octet-stream"},
                    data=b"\x00\x00\x00\x18ftypiso5fakechunk",
                ) as post_resp:
                    assert post_resp.status == 204

                # 2. Binary WebSocket frame relay fallback + config broadcast on connect
                await srv.broadcast_video_wallpaper_config(enabled=True, target_height=720, target_quality="hd720")
                async with sess.ws_connect(
                    f"http://127.0.0.1:{port}/ws",
                    headers={"Origin": "chrome-extension://test-id"},
                ) as ws:
                    hello = await ws.receive_json()
                    assert hello["type"] == "hello"
                    cfg_cmd = await ws.receive_json()
                    assert cfg_cmd["action"] == "set_video_wallpaper_config"
                    assert cfg_cmd["enabled"] is True
                    assert cfg_cmd["targetHeight"] == 720
                    assert cfg_cmd["targetQuality"] == "hd720"

                    hdr = json.dumps({
                        "type": "ytm_video_chunk",
                        "videoId": "dQw4w9WgXcQ",
                        "mimeType": "video/webm",
                        "sbId": 2,
                        "seq": 2,
                        "isInit": False,
                    }).encode("utf-8")
                    frame = struct.pack(">I", len(hdr)) + hdr + b"\x1f\x43\xb6\x75clusterbytes"
                    await ws.send_bytes(frame)
                    await asyncio.sleep(0.05)

            assert len(received) == 2
            assert received[0][0]["videoId"] == "dQw4w9WgXcQ"
            assert received[0][1].startswith(b"\x00\x00\x00\x18ftyp")
            assert received[1][0]["mimeType"] == "video/webm"
            assert received[1][1].startswith(b"\x1f\x43\xb6\x75")
        finally:
            unsub()
            await srv.stop()

    asyncio.run(_run())


def test_ytm_video_decoder_forward_and_backward_seek_never_freezes() -> None:
    import subprocess
    import time

    from osu_storyboard_backend.ytm_video_stream import MseSegmentParser, YtmVideoStreamDecoder

    # Generate an 8-second fragmented MP4 with 1-second GOP segments (8 segments)
    proc = subprocess.run(
        [
            "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=24:duration=8",
            "-c:v", "libx264", "-g", "24", "-keyint_min", "24", "-pix_fmt", "yuv420p",
            "-movflags", "frag_keyframe+empty_moov+default_base_moof", "-f", "mp4", "pipe:1",
        ],
        capture_output=True,
        check=True,
    )
    parser = MseSegmentParser()
    segs = parser.feed(proc.stdout, mime_type='video/mp4; codecs="avc1.4d401e"')
    assert len(segs) >= 6

    def _wait_advancing(dec: YtmVideoStreamDecoder, start_ms: float, end_ms: float) -> list[int]:
        tokens: list[int] = []
        t = start_ms
        deadline = time.monotonic() + 4.0
        while t <= end_ms and time.monotonic() < deadline:
            tok = dec.peek_frame_token(t)
            if tok and (not tokens or tok != tokens[-1]):
                tokens.append(tok)
                t += 120.0
            else:
                time.sleep(0.025)
        return tokens

    dec = YtmVideoStreamDecoder(video_id="dQw4w9WgXcQ", max_output_height=180, min_frame_interval_ms=30.0)
    try:
        # 1. Feed only the first 3 segments (0s..3s) and play around 0.2s..1.0s
        dec.ingest_chunk(segs[0].init_bytes, video_id="dQw4w9WgXcQ", mime_type="video/mp4", sb_id=1)
        for s in segs[:3]:
            dec.ingest_chunk(s.media_bytes, video_id="dQw4w9WgXcQ", mime_type="video/mp4", sb_id=1)

        t1 = _wait_advancing(dec, 200.0, 900.0)
        assert len(t1) >= 4, f"Initial playback did not advance: {t1}"

        # 2. Forward seek to 6.0s BEFORE segments 3..7 arrive (simulating MSE fetch on forward seek!)
        tok_before_fwd = dec.peek_frame_token(6000.0)
        time.sleep(0.08)
        for s in segs[3:]:
            dec.ingest_chunk(s.media_bytes, video_id="dQw4w9WgXcQ", mime_type="video/mp4", sb_id=1)

        t2 = _wait_advancing(dec, 6000.0, 6800.0)
        assert len(t2) >= 4 and t2[-1] > tok_before_fwd, f"Forward seek froze: {t2}"

        # 3. Backward seek from 6.8s back to 0.4s (while queue still holds ~7.0s frames & seg 0 was completed!)
        tok_before_back = t2[-1]
        t3 = _wait_advancing(dec, 400.0, 1100.0)
        assert len(t3) >= 4 and t3[-1] > tok_before_back, f"Backward seek froze: {t3}"

        # 4. Forward seek to 4.2s, then backward seek all the way to 0.0s
        t4 = _wait_advancing(dec, 4200.0, 4800.0)
        assert len(t4) >= 3 and t4[-1] > t3[-1], f"Second forward seek froze: {t4}"

        t5 = _wait_advancing(dec, 0.0, 600.0)
        assert len(t5) >= 3 and t5[-1] > t4[-1], f"Seek to 0ms froze: {t5}"
    finally:
        dec.close()








