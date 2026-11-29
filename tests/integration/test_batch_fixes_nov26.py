"""Regression tests for the 5-part fix batch:
1. AI mic pickup & no 25 Hz tray flicker ping-pong loop
2. GlassTooltip top-most Window.contentItem layering + pure ASCII QML compilation
3. Mailbox BecomeMonitor D-Bus notifications, Primary Inbox filtering, and Show/Hide Images toggle
4. Glass shader consistent Top-Left + 90% screen-ambient Bottom-Right across W1/W2/W3 mitosis
5. Steam cover art nested SHA-1 hash librarycache scanning + Steam CDN fallback
"""
from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from ai_companion.avatar_bridge import AvatarBridge
from ai_companion.bus import AIBus, AIConfig, TelemetryUpdateEvent
from ai_companion.voice_pipeline import VoicePipeline
from widgets.w04_steam_library.steam_local import SteamLocalLibrary
from widgets.w08_mailbox_notifications.notif_listener import NotificationListener
from widgets.w08_mailbox_notifications.service import MailboxWidgetService


REPO_ROOT = Path(__file__).resolve().parents[2]


def test_ai_mic_toggle_emits_dedicated_signal_and_prevents_telemetry_pingpong() -> None:
    """toggleMic() emits micToggleRequested; telemetry updates must never re-emit it."""
    bridge = AvatarBridge()
    mic_events: list[bool] = []
    bridge.micToggleRequested.connect(lambda active: mic_events.append(bool(active)))

    # Backend telemetry refreshes must NOT trigger micToggleRequested
    bridge._on_telemetry_update(TelemetryUpdateEvent(source="voice", extra={"mic_active": False, "mic_state": "off"}))
    bridge._on_telemetry_update(TelemetryUpdateEvent(source="voice", extra={"mic_active": True, "mic_state": "listening"}))
    bridge._on_telemetry_update(TelemetryUpdateEvent(source="voice", extra={"mic_active": False, "mic_state": "off"}))
    assert mic_events == []

    # User clicking mic button toggles once per click
    bridge.toggleMic()
    bridge.toggleMic()
    assert mic_events == [True, False]


def test_voice_pipeline_caches_failed_direct_input_device_index() -> None:
    """VoicePipeline caches failed direct ALSA indices to avoid repeated PortAudio -9997 failures."""
    src = (REPO_ROOT / "src/ai_companion/voice_pipeline.py").read_text(encoding="utf-8")
    assert "_failed_direct_input_devices" in src
    init_src = (REPO_ROOT / "src/ai_companion/__init__.py").read_text(encoding="utf-8")
    assert "micToggleRequested.connect" in init_src
    assert "_mic_toggle_lock" in init_src


def test_glass_tooltip_uses_window_content_item_overlay_and_high_z() -> None:
    """GlassTooltip must reparent tipPill into Window.contentItem at z: 999999."""
    src = (REPO_ROOT / "src/core/ui/GlassTooltip.qml").read_text(encoding="utf-8")
    assert "import QtQuick.Window" in src
    assert "tipHost.Window.contentItem" in src
    assert "parent: tipHost._overlayRoot" in src
    assert "z: 999999" in src


def test_all_qml_files_are_pure_ascii() -> None:
    """All QML files in src/ must remain 100% pure ASCII."""
    qml_files = sorted((REPO_ROOT / "src").rglob("*.qml"))
    assert len(qml_files) >= 12
    for qml_path in qml_files:
        text = qml_path.read_text(encoding="utf-8")
        non_ascii = [(idx + 1, ch) for idx, ch in enumerate(text) if ord(ch) > 127]
        assert not non_ascii, f"Non-ASCII characters in {qml_path}: {non_ascii[:5]}"


def test_glass_shader_per_panel_top_left_and_ambient_bottom_right() -> None:
    """glass_mitosis.frag must compute per-panel activeRect, Top-Left (-1,-1), Bottom-Right (+1,+1) at 90% ambient."""
    frag = (REPO_ROOT / "src/core/shaders/glass_mitosis.frag").read_text(encoding="utf-8")
    qsb = REPO_ROOT / "src/core/shaders/glass_mitosis.frag.qsb"
    assert qsb.is_file() and qsb.stat().st_size > 1000
    assert "sampleScreenAmbient()" in frag
    assert "vec4 activeRect = u_rect1;" in frag
    assert "vec2(-1.0, -1.0)" in frag
    assert "vec2(1.0, 1.0)" in frag
    assert "mix(vec3(1.0), ambReflect, 0.90)" in frag


def test_notification_listener_uses_become_monitor_and_swallows_method_calls() -> None:
    """NotificationListener must prefer BecomeMonitor and return True for METHOD_CALL in monitor mode."""
    src = (REPO_ROOT / "src/widgets/w08_mailbox_notifications/notif_listener.py").read_text(encoding="utf-8")
    assert "org.freedesktop.DBus.Monitoring" in src
    assert 'member="BecomeMonitor"' in src

    listener = NotificationListener(db_path=":memory:", enable_dbus=False)
    listener._monitor_mode = True
    try:
        from dbus_next import MessageType

        unrelated = SimpleNamespace(
            message_type=MessageType.METHOD_CALL,
            interface="org.example.Other",
            member="Ping",
            body=[],
        )
        assert listener._handle_dbus_message(unrelated) is True
    finally:
        listener.store.close()


def test_gmail_extension_filters_primary_inbox_only_and_skips_ads() -> None:
    """Browser extension must fetch Primary Inbox Atom feed and skip non-inbox views and ad rows."""
    bg = (REPO_ROOT / "extensions/youtube-media-bridge/background.js").read_text(encoding="utf-8")
    cs = (REPO_ROOT / "extensions/youtube-media-bridge/gmail_content.js").read_text(encoding="utf-8")
    assert "%5Esmartlabel_personal" in bg
    assert "/feed/atom/inbox" in bg
    assert "isPrimaryInboxView" in cs
    assert "isSponsoredAdRow" in cs


def test_mailbox_show_and_hide_images_toggle() -> None:
    """MailboxService.toggleSelectedMailImages() toggles show/hide state cleanly."""
    dummy_daemon = SimpleNamespace(
        config={},
        secrets_vault=MagicMock(),
        ipc_bus=MagicMock(),
        slot_mutex=MagicMock(),
    )
    svc = MailboxWidgetService(dummy_daemon, notif_db_path=":memory:", enable_dbus=False)
    try:
        svc.bridge._mail_items = [
            {
                "uid": "m1",
                "account_id": "browser_gmail",
                "sender": "Alice",
                "sender_email": "alice@example.com",
                "subject": "Photo",
                "body": "Hello",
                "image_urls": ["https://example.com/photo.jpg"],
                "images_authorized": False,
            }
        ]
        svc.bridge.openMail("m1", "browser_gmail")
        assert svc.bridge.selectedMailHasImages is True
        assert svc.bridge.selectedMailShowImages is False

        svc.bridge.toggleSelectedMailImages()
        assert svc.bridge.selectedMailShowImages is True

        svc.bridge.toggleSelectedMailImages()
        assert svc.bridge.selectedMailShowImages is False
    finally:
        svc.notif_listener.store.close()


def test_steam_find_capsule_art_nested_hash_and_cdn_fallback(tmp_path: Path) -> None:
    """SteamLocalLibrary finds covers inside modern SHA-1 hash subdirectories and falls back to Steam CDN."""
    steam_root = tmp_path / "Steam"
    nested = steam_root / "appcache" / "librarycache" / "220" / "b91f57c06260776c04648d061aba6e8de494ef59"
    nested.mkdir(parents=True)
    header_file = nested / "library_header.jpg"
    header_file.write_bytes(b"\xff\xd8\xff\xe0test")
    # Also drop a blur/logo file to confirm they are deprioritized/skipped
    (nested / "library_hero_blur.jpg").write_bytes(b"blur")
    (nested / "logo.png").write_bytes(b"logo")

    lib = SteamLocalLibrary(steam_root=steam_root)
    found = lib._find_capsule_art("220", [steam_root])
    assert Path(found) == header_file

    # Missing local art falls back to Steam CDN header URL
    fallback = lib._find_capsule_art("1245620", [steam_root])
    assert fallback == "https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/1245620/header.jpg"


def test_appearance_style_render_mode_and_media_tint_schema() -> None:
    """Config schema defaults to ui_style='tactile_soft', glass_render_mode, and media_tint_intensity."""
    from widgets.w09_settings_hub.config_store import (
        build_default_config,
        validate_and_normalize_config,
    )

    defaults = build_default_config()["appearance"]
    assert defaults["ui_style"] == "tactile_soft"
    assert defaults["glass_render_mode"] == "dynamic"
    assert defaults["media_tint_intensity"] == pytest.approx(0.34)

    norm = validate_and_normalize_config(
        {
            "appearance": {
                "ui_style": "unknown_style",
                "glass_render_mode": "prerendered",
                "media_tint_intensity": 1.8,
            }
        }
    )["appearance"]
    assert norm["ui_style"] == "tactile_soft"
    assert norm["glass_render_mode"] == "prerendered"
    assert norm["media_tint_intensity"] == pytest.approx(1.0)


@pytest.mark.asyncio
async def test_dynamic_backdrop_compositing_and_kwin_settings_rect_tracking() -> None:
    """CoreDaemon separates self_window settings_rect and WallpaperProvider composites dynamic backdrops."""
    from PySide6.QtCore import QRect
    from core.daemon.daemon import CoreDaemon
    from core.daemon.wallpaper_provider import WallpaperProvider

    daemon = CoreDaemon()
    await daemon.handle_kwin_geometry_update(
        [
            {"id": "{win-1}", "x": 100, "y": 100, "w": 800, "h": 600, "fullscreen": False, "app": "firefox"},
            {
                "id": "{settings}",
                "x": 500,
                "y": 200,
                "w": 980,
                "h": 680,
                "fullscreen": False,
                "self_window": True,
                "is_settings": True,
                "app": "Shapeless Settings",
            },
        ],
        False,
        "firefox",
    )
    assert len(daemon._window_entries) == 1
    assert daemon._window_entries[0]["id"] == "{win-1}"
    assert daemon._settings_global_rect == {"x": 500, "y": 200, "w": 980, "h": 680}

    wp = WallpaperProvider(screen_size=(1920, 1080))
    ok = await wp.composite_dynamic_backdrop(
        "09_settings_hub",
        QRect(500, 200, 980, 680),
        daemon._window_entries,
        QRect(0, 0, 1920, 1080),
    )
    assert ok is True
    assert wp.has_live_backdrop("09_settings_hub") is True

    # Off-monitor rect (e.g. dragged onto secondary monitor) must preserve exact size, never 512x512
    off_crop = wp.crop_rect(QRect(-1200, 150, 980, 680))
    assert (off_crop.width(), off_crop.height()) == (980, 680)


@pytest.mark.asyncio
async def test_media_tint_slider_config_update_emits_qml_bridge_theme_changed() -> None:
    """Dragging Media Tint in Settings Hub must update MusicPlayerService and emit qml_bridge.themeChanged."""
    from core.daemon.daemon import CoreDaemon
    from widgets.w06_music_player.service import MusicPlayerService

    daemon = CoreDaemon()
    svc = MusicPlayerService(daemon, enable_browser_bridge=False)
    emissions: list[float] = []
    svc.qml_bridge.themeChanged.connect(lambda: emissions.append(svc.qml_bridge.mediaTintIntensity))

    target = 0.78 if abs(svc.media_tint_intensity - 0.78) > 0.05 else 0.25
    await svc._on_config_updated(
        "config_updated",
        {
            "config": {
                "appearance": {"media_tint_intensity": target},
                "music": {"color_mode": "album"},
            }
        },
    )
    assert svc.media_tint_intensity == pytest.approx(target)
    assert svc.qml_bridge.mediaTintIntensity == pytest.approx(target)
    assert len(emissions) >= 1
    assert emissions[-1] == pytest.approx(target)


def test_kwin_tracker_is_self_window_strict_and_synced() -> None:
    """KWin tracker must not exclude external IDEs, must match Qt title prefixes, and track desktop surfaces."""
    main_js = (REPO_ROOT / "src/core/kwin_tracker/main.js").read_text(encoding="utf-8")
    pkg_js = (REPO_ROOT / "src/core/kwin_tracker/contents/code/main.js").read_text(encoding="utf-8")
    assert main_js == pkg_js
    assert 'combined.indexOf("smart-widget")' not in main_js
    assert 'cls === "smart-widgets"' in main_js
    assert 'cap.indexOf("shapeless settings") === 0' in main_js
    assert "liveMoveRects" in main_js
    assert "is_desktop: true" in main_js


def test_dual_kawase_shaders_and_occlusion_culling() -> None:
    """Dual-Kawase QSB shaders exist and WallpaperProvider culls occluded lower windows."""
    from PySide6.QtCore import QRect
    from core.daemon.wallpaper_provider import WallpaperProvider

    for name in ("kawase_blur.vert.qsb", "kawase_blur.frag.qsb", "glass_mitosis.frag.qsb"):
        p = REPO_ROOT / "src/core/shaders" / name
        assert p.is_file() and p.stat().st_size > 500, f"Missing/invalid compiled shader {name}"

    # Top opaque window {top} completely covers {bottom} and desktop {desk} inside widget rect
    layers = WallpaperProvider.select_visible_layers(
        QRect(100, 100, 600, 400),
        underlying_windows=[
            {"id": "{bottom}", "x": 0, "y": 0, "w": 1920, "h": 1080},
            {"id": "{top}", "x": 0, "y": 0, "w": 1920, "h": 1080},
        ],
        desktop_entries=[{"id": "{desk}", "x": 0, "y": 0, "w": 1920, "h": 1080, "is_desktop": True}],
    )
    assert [h for h, _r, _d in layers] == ["{top}"]

    # Partial top window keeps desktop + top in bottom-to-top paint order
    partial = WallpaperProvider.select_visible_layers(
        QRect(100, 100, 600, 400),
        underlying_windows=[{"id": "{half}", "x": 400, "y": 100, "w": 500, "h": 500}],
        desktop_entries=[{"id": "{desk}", "x": 0, "y": 0, "w": 1920, "h": 1080, "is_desktop": True}],
    )
    assert [(h, d) for h, _r, d in partial] == [("{desk}", True), ("{half}", False)]

    # Verify half-res composite produces exact 0.5x dimensions without TypeError
    wp = WallpaperProvider(screen_size=(1920, 1080))
    ok = asyncio.run(
        wp.composite_from_cache(
            "09_settings_hub",
            QRect(100, 100, 980, 680),
            [],
            QRect(0, 0, 1920, 1080),
            scale_factor=0.5,
        )
    )
    assert ok is True
    half_img = wp._live_backdrops["09_settings_hub"]
    assert (half_img.width(), half_img.height()) == (490, 340)


def test_window_tracker_replaces_existing_dbus_owner_and_launcher_cleans_zombies() -> None:
    """Prevent stale/wedged previous instances from squatting on org.smartwidgets.WindowTracker."""
    wt_src = (REPO_ROOT / "src/core/daemon/window_tracker.py").read_text(encoding="utf-8")
    assert "NameFlag.ALLOW_REPLACEMENT" in wt_src
    assert "NameFlag.REPLACE_EXISTING" in wt_src
    launcher = (REPO_ROOT / "scripts/launch_smart_widgets.sh").read_text(encoding="utf-8")
    assert "kill -KILL" in launcher
    assert "stop_existing_instances" in launcher


def test_gpu_uv_panning_and_hide_caller_windows_support() -> None:
    """Verify GPU UV-panning uniform in kawase_blur, LayerShellWindow, and KWin hide-caller-windows."""
    from PySide6.QtCore import QRect
    from PySide6.QtGui import QColor, QImage
    from core.daemon.wallpaper_provider import WallpaperProvider

    frag = (REPO_ROOT / "src/core/shaders/kawase_blur.frag").read_text(encoding="utf-8")
    assert "u_uvRect" in frag
    wp_src = (REPO_ROOT / "src/core/daemon/wallpaper_provider.py").read_text(encoding="utf-8")
    assert '"hide-caller-windows"' in wp_src
    assert "capture_area_live" in wp_src
    assert "capture_screen_backdrop" in wp_src

    wp = WallpaperProvider(screen_size=(1920, 1080))
    scr_img = QImage(960, 540, QImage.Format.Format_RGBA8888)
    scr_img.fill(QColor(40, 80, 120))
    wp._screen_backdrops["HDMI-A-1"] = (1.0, QRect(1920, 0, 2560, 1440), b"", scr_img)
    pan_geom = wp.activate_screen_backdrop("09_settings_hub", "HDMI-A-1")
    assert pan_geom == QRect(1920, 0, 2560, 1440)
    assert wp.has_live_backdrop("09_settings_hub") is True






