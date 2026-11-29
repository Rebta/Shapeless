"""Comprehensive tests for Widget 09 (Settings, Auto-Display Schedules & Keybinds Hub)."""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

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

from PySide6.QtCore import QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlComponent, QQmlEngine

from core.daemon.daemon import CoreDaemon
from core.daemon.secrets_vault import InMemorySecretBackend, SecretsVault
from core.daemon.theme_watcher import ThemeTokens
from core.daemon.wallpaper_provider import WallpaperProvider
from core.paths import AppPaths
from core.ui.LayerShellWindow import AppPathsContext, LayerShellWindow
from widgets.w09_settings_hub import register_widget
from widgets.w09_settings_hub.config_store import (
    ConfigStore,
    SecretInConfigError,
    TrayMenuController,
    build_default_config,
    find_secret_keys,
    validate_and_normalize_config,
)
from widgets.w09_settings_hub.service import SettingsHubService


def _make_daemon(tmp_dir: Path) -> CoreDaemon:
    daemon = CoreDaemon(
        socket_path=tmp_dir / "daemon.sock",
        config_path=tmp_dir / "config.json",
    )
    daemon.secrets_vault = SecretsVault(backend=InMemorySecretBackend())
    return daemon


class TestW09ConfigStore(unittest.TestCase):
    def test_atomic_write_preserves_valid_json_on_simulated_failure(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            cfg_path = tmp / "config.json"
            store = ConfigStore(config_path=cfg_path)

            initial = build_default_config()
            initial["anime_site_base_url"] = "https://anime-example.test"
            store.save_sync(initial)
            original_text = cfg_path.read_text(encoding="utf-8")

            updated = build_default_config()
            updated["anime_site_base_url"] = "https://anime-alt.test"

            with mock.patch(
                "widgets.w09_settings_hub.config_store.os.replace",
                side_effect=OSError("simulated disk full during os.replace"),
            ):
                with self.assertRaises(OSError):
                    store.save_sync(updated)

            # Original config.json must remain intact and valid JSON
            self.assertEqual(cfg_path.read_text(encoding="utf-8"), original_text)
            parsed = json.loads(cfg_path.read_text(encoding="utf-8"))
            self.assertEqual(parsed["anime_site_base_url"], "https://anime-example.test")
            # Leftover .tmp must have been cleaned up
            self.assertFalse(cfg_path.with_name("config.json.tmp").exists())

    def test_secret_keys_are_stripped_and_rejected(self) -> None:
        dirty_payload = build_default_config()
        dirty_payload["password"] = "super_secret_pw"
        dirty_payload["api_key"] = "key_123"
        dirty_payload["nested"] = {
            "token": "tok_abc",
            "refresh_token": "ref_xyz",
            "secret": "shh",
            "safe_name": "kept",
        }

        self.assertGreaterEqual(len(find_secret_keys(dirty_payload)), 5)
        with self.assertRaises(SecretInConfigError):
            validate_and_normalize_config(dirty_payload, reject_secrets=True)

        with tempfile.TemporaryDirectory() as td:
            cfg_path = Path(td) / "config.json"
            store = ConfigStore(config_path=cfg_path)
            saved = store.save_sync(dirty_payload)
            raw_written = cfg_path.read_text(encoding="utf-8")

            self.assertEqual(find_secret_keys(saved), [])
            for forbidden in ("super_secret_pw", "key_123", "tok_abc", "ref_xyz", "shh"):
                self.assertNotIn(forbidden, raw_written)
            self.assertEqual(saved["nested"]["safe_name"], "kept")

    def test_tray_controller_graceful_noop_in_offscreen_mode(self) -> None:
        QGuiApplication.instance() or QGuiApplication([])
        tray = TrayMenuController(
            on_open_settings=lambda: None,
            on_toggle_all=lambda: None,
            on_reload_kwin=lambda: None,
            on_quit=lambda: None,
        )
        # In offscreen QGuiApplication mode, tray setup must cleanly no-op (False)
        self.assertFalse(tray.setup())
        self.assertFalse(tray.is_active)
        tray.teardown()


class TestW09SettingsService(unittest.IsolatedAsyncioTestCase):
    async def test_ipc_broadcast_and_vault_only_credentials(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            daemon = _make_daemon(tmp)
            events: list[dict[str, Any]] = []
            daemon.ipc_bus.subscribe("config_updated", lambda _t, p: events.append(p))

            svc = SettingsHubService("09_settings_hub", daemon, enable_tray=False)
            await svc.start()
            try:
                # 1. Save non-secret anime_site_base_url + appearance -> broadcasts config_updated
                svc.bridge.saveAnimeSiteUrl("https://anime-example.test/")
                svc.update_appearance_param("accent_override_hex", "#e8c02e")
                await svc.save_config(svc.config, changed_sections=["appearance", "anime_site_base_url"])

                self.assertGreaterEqual(len(events), 1)
                last_evt = events[-1]
                self.assertEqual(last_evt["source"], "09_settings_hub")
                self.assertEqual(last_evt["config"]["anime_site_base_url"], "https://anime-example.test")

                # Verify #e8c02e bubble color math via derive_user_bubble_colors
                self.assertEqual(svc.bridge.previewAccentHex, "#e8c02e")
                self.assertEqual(svc.bridge.previewUserBubbleFillHex, "#594006")
                self.assertEqual(svc.bridge.previewUserBubbleOutlineHex, "#e3bf49")
                self.assertEqual(svc.bridge.previewAiBubbleFillHex, "#32114f")
                self.assertEqual(svc.bridge.previewAiBubbleOutlineHex, "#a09cf0")

                # 2. Save credentials across all 5 Vault services
                await svc.save_credentials(
                    "mal",
                    {
                        "client_id": "mal_cid",
                        "access_token": "mal_secret_access",
                        "refresh_token": "mal_secret_refresh",
                    },
                )
                await svc.save_credentials(
                    "osu",
                    {
                        "client_id": "osu_cid",
                        "client_secret": "osu_secret_val",
                        "username": "Rebta",
                    },
                )
                await svc.save_credentials(
                    "steam",
                    {"api_key": "steam_secret_key", "steam_id64": "76561198000000000"},
                )
                await svc.save_credentials(
                    "ctrader",
                    {
                        "client_id": "ct_cid",
                        "client_secret": "ct_secret",
                        "access_token": "ct_tok",
                        "account_id": "123456",
                    },
                )
                await svc.save_credentials(
                    "mailbox:primary",
                    {
                        "email": "user@example.com",
                        "imap_host": "imap.example.com",
                        "imap_port": "993",
                        "password": "imap_super_password",
                    },
                )

                # Assert stored in SecretsVault
                self.assertEqual(
                    await daemon.secrets_vault.get_secret("mal", "access_token"),
                    "mal_secret_access",
                )
                self.assertEqual(
                    await daemon.secrets_vault.get_secret("osu", "client_secret"),
                    "osu_secret_val",
                )
                self.assertEqual(
                    await daemon.secrets_vault.get_secret("steam", "api_key"),
                    "steam_secret_key",
                )
                self.assertEqual(
                    await daemon.secrets_vault.get_secret("ctrader", "access_token"),
                    "ct_tok",
                )
                self.assertEqual(
                    await daemon.secrets_vault.get_secret("mailbox:primary", "password"),
                    "imap_super_password",
                )

                # Assert ZERO secrets appear anywhere in config.json
                cfg_text = daemon.config_path.read_text(encoding="utf-8")
                for secret_str in (
                    "mal_secret_access",
                    "mal_secret_refresh",
                    "osu_secret_val",
                    "steam_secret_key",
                    "ct_secret",
                    "ct_tok",
                    "imap_super_password",
                ):
                    self.assertNotIn(secret_str, cfg_text)

                self.assertTrue(svc.bridge.malConfigured)
                self.assertTrue(svc.bridge.osuConfigured)
                self.assertTrue(svc.bridge.steamConfigured)
                self.assertTrue(svc.bridge.ctraderConfigured)
                self.assertTrue(svc.bridge.mailboxConfigured)
                self.assertEqual(svc.bridge.osuUsername, "Rebta")

                # 3. Schedules, keybinds, AI companion & diagnostics export
                svc.update_schedule(
                    "01_clock_pomodoro", enabled=True, start="09:00", end="18:00", weekdays=[0, 1, 2, 3, 4]
                )
                svc.update_keybind("09_settings_hub", "Meta+Shift+Comma")
                svc.update_ai_param("voice_input_mode", "PTT")
                svc.update_ai_param("discord_virtual_mic", True)
                await svc.save_config(svc.config)

                self.assertEqual(daemon.keybinds.shortcuts["09_settings_hub"].key_sequence, "Meta+Shift+Comma")
                self.assertEqual(svc.bridge.voiceInputMode, "PTT")
                self.assertTrue(svc.bridge.discordVirtualMic)
                self.assertEqual(svc.bridge.avatarPack, "starry_neko")

                # Diagnostics readout + log export
                await daemon.handle_kwin_geometry_update(
                    [{"x": 0, "y": 0, "w": 1200, "h": 800}], is_fullscreen=False, active_app_class="kitty"
                )
                diag = svc.refresh_diagnostics()
                self.assertTrue(diag["kwin_script_installed"])
                self.assertEqual(diag["kwin_window_count"], 1)
                self.assertTrue(diag["shader_compiled_exists"])
                self.assertGreater(diag["shader_compiled_bytes"], 0)

                export_path = svc.export_diagnostics_log(tmp / "diag_export.json")
                self.assertTrue(export_path.exists())
                export_text = export_path.read_text(encoding="utf-8")
                self.assertNotIn("imap_super_password", export_text)
                self.assertNotIn("steam_secret_key", export_text)
            finally:
                await svc.stop()

    async def test_core_daemon_plugin_registration_and_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            daemon = _make_daemon(tmp)
            plugins = daemon.discover_plugins()
            ids = [p.widget_id for p in plugins]
            self.assertIn("09_settings_hub", ids)

            plugin = daemon.plugins["09_settings_hub"]
            self.assertEqual(plugin.anchor, "center_overlay")
            self.assertIsNone(plugin.slot_group)
            self.assertEqual(plugin.default_keybind, "Meta+Comma")
            self.assertEqual(plugin.expanded_size, (980, 680))
            self.assertEqual(plugin.compact_size, (980, 680))
            self.assertEqual(plugin.surface_size, (980, 680))
            self.assertTrue(plugin.qml_entry.exists())

            direct = register_widget(daemon)
            self.assertEqual(direct.widget_id, "09_settings_hub")

            svc = await plugin.create_service(daemon)
            self.assertIn("SettingsService", svc.get_qml_context_objects())
            await svc.start()
            res = await svc.handle_action("get_diagnostics", {})
            self.assertTrue(res["ok"])
            await svc.stop()

    async def test_google_sign_in_invokes_mailbox_service_directly_and_saves_keys(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            daemon = _make_daemon(tmp)

            sign_in_called: list[str | None] = []

            class _FakeMailboxSvc:
                async def sign_in_google(self) -> dict[str, Any]:
                    cid = await daemon.secrets_vault.get_secret("google", "client_id")
                    sign_in_called.append(cid)
                    return {"ok": True, "email": "tester@gmail.com"}

            daemon.services["08_mailbox_notifications"] = _FakeMailboxSvc()  # type: ignore[assignment]
            svc = SettingsHubService("09_settings_hub", daemon, enable_tray=False)
            await svc.start()
            try:
                res = await svc.launch_google_sign_in("my-google-client-id.apps.googleusercontent.com", "my-sec")
                self.assertTrue(res["ok"])
                self.assertEqual(sign_in_called, ["my-google-client-id.apps.googleusercontent.com"])
                self.assertIn("tester@gmail.com", svc.bridge.statusMessage)

                # Verify music color_mode setting persists and normalizes cleanly
                self.assertEqual(svc.bridge.musicColorMode, "kde")
                svc.update_music_color_mode("album")
                self.assertEqual(svc.bridge.musicColorMode, "album")
                self.assertEqual(svc.config["music"]["color_mode"], "album")
                svc.update_music_color_mode("invalid_mode")
                self.assertEqual(svc.bridge.musicColorMode, "kde")
            finally:
                await svc.stop()

    async def test_rapid_slider_burst_coalesces_saves_without_races_or_wpctl_calls(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            daemon = _make_daemon(tmp)
            svc = SettingsHubService("09_settings_hub", daemon, enable_tray=False)
            svc._save_debounce_seconds = 0.04
            await svc.start()
            try:
                disk_writes = 0
                orig_save_sync = svc.store.save_sync

                def _counting_save_sync(cfg: dict[str, Any], *, reject_secrets: bool = False) -> dict[str, Any]:
                    nonlocal disk_writes
                    disk_writes += 1
                    return orig_save_sync(cfg, reject_secrets=reject_secrets)

                svc.store.save_sync = _counting_save_sync  # type: ignore[method-assign]

                with mock.patch("widgets.w09_settings_hub.service.subprocess.run") as sub_run:
                    # Simulate rapid 25-step slider drag across multiple settings + KWin updates
                    for i in range(1, 26):
                        svc.update_appearance_param("glass_gain", round(0.1 + i * 0.035, 3))
                        svc.update_spatial_rule("hotspot_dwell_ms", 40 + i * 20)
                        svc.update_osu_preview_volume(round(i / 25.0, 2))
                    await svc._on_kwin_updated("kwin_windows_updated", {})

                    # Neither appearance drags nor KWin window switches may spawn wpctl synchronously
                    sub_run.assert_not_called()

                await svc.flush_pending_saves()

                # Burst of 75 mutations must coalesce into very few disk writes (<= 2)
                self.assertLessEqual(disk_writes, 2)
                persisted = json.loads(daemon.config_path.read_text(encoding="utf-8"))
                self.assertAlmostEqual(persisted["appearance"]["glass_gain"], round(0.1 + 25 * 0.035, 3), places=3)
                self.assertEqual(persisted["spatial_rules"]["hotspot_dwell_ms"], 40 + 25 * 20)
                self.assertAlmostEqual(persisted["osu"]["preview_volume"], 1.0, places=2)
            finally:
                await svc.stop()

    async def test_rapid_test_voice_is_throttled_and_log_volume_curve_is_monotonic(self) -> None:
        from widgets.w03_osu_profile.preview_player import (
            HeadlessPreviewBackend,
            linear_to_perceptual_volume,
            perceptual_to_linear_volume,
        )

        # Verify 40 dB logarithmic volume curve & inverse
        self.assertEqual(perceptual_to_linear_volume(0.0), 0.0)
        self.assertEqual(perceptual_to_linear_volume(1.0), 1.0)
        mid = perceptual_to_linear_volume(0.5)
        self.assertGreater(mid, 0.05)
        self.assertLess(mid, 0.15)  # ~0.0909 (-20.8 dB), much quieter than linear 0.5
        self.assertAlmostEqual(linear_to_perceptual_volume(mid), 0.5, places=5)

        backend = HeadlessPreviewBackend()
        backend.set_volume(0.5)
        self.assertAlmostEqual(backend.volume, 0.5, places=5)
        self.assertAlmostEqual(backend.linear_gain, mid, places=5)

        # Verify rapid test_voice double-clicks are throttled
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            daemon = _make_daemon(tmp)
            calls: list[str] = []

            class _FakeAiSvc:
                async def handle_action(self, action: str, _args: dict[str, Any]) -> dict[str, Any]:
                    calls.append(action)
                    return {"ok": True}

            daemon.services["07_ai_assistant"] = _FakeAiSvc()  # type: ignore[assignment]
            svc = SettingsHubService("09_settings_hub", daemon, enable_tray=False)
            await svc.start()
            try:
                await svc.trigger_ai_test_voice()
                await svc.trigger_ai_test_voice()
                self.assertEqual(calls, ["test_voice"])
            finally:
                await svc.stop()


class TestW09QmlCompilation(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QGuiApplication.instance() or QGuiApplication([])

    def test_settings_hub_qml_compiles_with_zero_errors_and_valid_svg_icons(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            daemon = _make_daemon(tmp)
            svc = SettingsHubService("09_settings_hub", daemon, enable_tray=False)

            qml_path = AppPaths.SRC_DIR / "widgets" / "w09_settings_hub" / "SettingsHub.qml"
            qml_source = qml_path.read_text(encoding="utf-8")

            # Enforce Zero Special Unicode Icon Characters rule (pure ASCII)
            non_ascii = [ch for ch in qml_source if ord(ch) > 127]
            self.assertEqual(non_ascii, [], f"Non-ASCII characters found in SettingsHub.qml: {non_ascii}")

            # Verify every static icon name references an existing assets/icons/*.svg
            for icon_name in re.findall(r'icon:\s*"([a-z0-9_]+)"', qml_source):
                self.assertTrue(
                    (AppPaths.ICONS_DIR / f"{icon_name}.svg").exists(),
                    f"Missing icon SVG: {icon_name}.svg",
                )
            for icon_name in re.findall(r'SvgIcon\s*\{[^}]*name:\s*"([a-z0-9_]+)"', qml_source):
                self.assertTrue(
                    (AppPaths.ICONS_DIR / f"{icon_name}.svg").exists(),
                    f"Missing SvgIcon SVG: {icon_name}.svg",
                )

            engine = QQmlEngine()
            engine.addImportPath(str(AppPaths.UI_DIR))
            engine.addImageProvider("wallpaper", WallpaperProvider())
            engine.rootContext().setContextProperty("AppPaths", AppPathsContext())
            engine.rootContext().setContextProperty("ThemeTokens", ThemeTokens())
            engine.rootContext().setContextProperty("WidgetId", "09_settings_hub")
            for k, v in svc.get_qml_context_objects().items():
                engine.rootContext().setContextProperty(k, v)

            comp = QQmlComponent(engine, QUrl.fromLocalFile(str(qml_path)))
            errors = [e.toString() for e in comp.errors()]
            self.assertEqual(errors, [], f"QML compilation errors: {errors}")

            obj = comp.create()
            self.assertIsNotNone(obj, f"Failed to instantiate SettingsHub.qml: {comp.errorString()}")
            assert obj is not None
            self.assertEqual(obj.property("width"), 980)
            self.assertEqual(obj.property("height"), 680)
            self._app.processEvents()

            # Verify every GlassSlider track expands properly across available width (never collapses to a point)
            tracks: list[float] = []

            def _collect_tracks(item: Any) -> None:
                if item.objectName() == "glassSliderTrack":
                    tracks.append(float(item.property("width")))
                for ch in item.childItems():
                    _collect_tracks(ch)

            _collect_tracks(obj)
            self.assertGreaterEqual(len(tracks), 10)
            for tw in tracks:
                self.assertGreaterEqual(tw, 250.0, f"Slider track collapsed to {tw}px")
            obj.deleteLater()

    def test_layer_shell_window_hosts_settings_hub(self) -> None:
        from PySide6.QtCore import QPoint

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            daemon = _make_daemon(tmp)
            svc = SettingsHubService("09_settings_hub", daemon, enable_tray=False)
            qml_path = AppPaths.SRC_DIR / "widgets" / "w09_settings_hub" / "SettingsHub.qml"

            win = LayerShellWindow(
                widget_id="09_settings_hub",
                anchor="center_overlay",
                qml_entry=qml_path,
                surface_size=(980, 680),
                theme_tokens=ThemeTokens(),
                wallpaper_provider=WallpaperProvider(),
                extra_context=svc.get_qml_context_objects(),
            )
            self.assertEqual(win.errors(), [], f"LayerShellWindow QML errors: {win.errors()}")
            self.assertFalse(win._layer_shell_bound)
            self.assertEqual(win.width(), 980)
            self.assertEqual(win.height(), 680)
            self.assertEqual(win.mask().boundingRect().width(), 980)
            self.assertEqual(win.mask().boundingRect().height(), 680)

            # Resizing the window must immediately expand the input mask so new area is clickable!
            win.resize(1240, 820)
            win._sync_center_overlay_mask()
            self.assertTrue(win.mask().contains(QPoint(1200, 800)))
            self.assertEqual(win.mask().boundingRect().width(), 1240)
            self.assertEqual(win.mask().boundingRect().height(), 820)
            win.close()


if __name__ == "__main__":
    unittest.main()
