"""Unit and integration tests for Widget 04 (Steam Library & Dual-Mitosis Releases)."""
from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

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
from core.ui.LayerShellWindow import AppPathsContext
from widgets.w04_steam_library import register_widget
from widgets.w04_steam_library.service import SteamWidgetService
from widgets.w04_steam_library.steam_local import SteamLocalLibrary, parse_vdf
from widgets.w04_steam_library.steam_store import SteamStoreClient


SAMPLE_FEATURED_JSON = json.dumps(
    {
        "specials": {
            "items": [
                {
                    "id": 1245620,
                    "name": "ELDEN RING",
                    "discounted": True,
                    "discount_percent": 30,
                    "final_price": 4199,
                    "currency": "EUR",
                    "large_capsule_image": "https://cdn.example.test/1245620.jpg",
                }
            ]
        },
        "coming_soon": {
            "items": [
                {
                    "id": 2358720,
                    "name": "Hollow Knight Silksong",
                    "discounted": False,
                    "discount_percent": 0,
                    "final_price": 0,
                    "currency": "EUR",
                    "large_capsule_image": "https://cdn.example.test/2358720.jpg",
                }
            ]
        },
    }
)

SAMPLE_APPDETAILS_JSON = json.dumps(
    {
        "1245620": {
            "success": True,
            "data": {
                "name": "ELDEN RING",
                "short_description": "<p>Action RPG adventure.</p>",
                "is_free": False,
                "price_overview": {
                    "final_formatted": "41.99\u20ac",
                    "discount_percent": 30,
                },
                "release_date": {"coming_soon": False, "date": "25 Feb, 2022"},
                "genres": [{"description": "Action"}, {"description": "RPG"}],
                "header_image": "https://cdn.example.test/1245620_header.jpg",
                "movies": [
                    {
                        "thumbnail": "https://cdn.example.test/1245620_thumb.jpg",
                        "webm": {"480": "https://cdn.example.test/1245620_480.webm"},
                        "hls_h264": "https://cdn.example.test/1245620.m3u8",
                    }
                ],
            },
        }
    }
)

SAMPLE_NEWS_RSS = """<?xml version="1.0" encoding="UTF-8" ?>
<rss version="2.0">
  <channel>
    <title>Steam News</title>
    <item>
      <title>Patch 1.14 Released</title>
      <link>https://store.steampowered.com/news/app/1245620/view/1</link>
      <pubDate>Thu, 14 Nov 2024 12:00:00 +0000</pubDate>
      <description>&lt;p&gt;Balance adjustments and fixes.&lt;/p&gt;</description>
    </item>
  </channel>
</rss>
"""


class TestWidget04Steam(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QGuiApplication.instance() or QGuiApplication([])

    def _make_daemon(self, tmpdir: str) -> CoreDaemon:
        daemon = CoreDaemon(
            socket_path=Path(tmpdir) / "daemon.sock",
            config_path=Path(tmpdir) / "config.json",
        )
        daemon.secrets_vault = SecretsVault(backend=InMemorySecretBackend())
        return daemon

    def _build_fake_steam_tree(self, root: Path) -> tuple[Path, Path]:
        steam_root = root / "steam_main"
        drive2 = root / "drive_nvme" / "SteamLibrary"

        (steam_root / "steamapps").mkdir(parents=True)
        (drive2 / "steamapps").mkdir(parents=True)
        (steam_root / "userdata" / "12345678" / "config").mkdir(parents=True)
        (steam_root / "appcache" / "librarycache").mkdir(parents=True)

        # Multi-drive libraryfolders.vdf (modern format + comment + escaped path)
        (steam_root / "steamapps" / "libraryfolders.vdf").write_text(
            f'''// Steam library folders
"libraryfolders"
{{
    "0"
    {{
        "path"        "{steam_root}"
        "label"       "Main"
    }}
    "1"
    {{
        "path"        "{drive2}"
        "label"       "NVMe Games"
    }}
}}
''',
            encoding="utf-8",
        )

        # Drive 1 appmanifest (complete)
        (steam_root / "steamapps" / "appmanifest_1245620.acf").write_text(
            '''"AppState"
{
    "appid"      "1245620"
    "name"       "ELDEN RING"
    "StateFlags" "4"
    "installdir" "ELDEN RING"
    "SizeOnDisk" "65000000000"
}
''',
            encoding="utf-8",
        )

        # Drive 2 appmanifest with missing optional fields (no name, no SizeOnDisk, non-int StateFlags)
        (drive2 / "steamapps" / "appmanifest_367520.acf").write_text(
            '''"AppState"
{
    "appid"      "367520"
    "installdir" "Hollow Knight"
}
''',
            encoding="utf-8",
        )

        # Drive 2 second game
        (drive2 / "steamapps" / "appmanifest_620.acf").write_text(
            '''"AppState"
{
    "appid"      "620"
    "name"       "Portal 2"
    "LastPlayed" "1700000100"
}
''',
            encoding="utf-8",
        )

        # localconfig.vdf with LastPlayed + Playtime and one entry missing Playtime
        (steam_root / "userdata" / "12345678" / "config" / "localconfig.vdf").write_text(
            '''"UserLocalConfigStore"
{
    "Software"
    {
        "Valve"
        {
            "Steam"
            {
                "apps"
                {
                    "1245620"
                    {
                        "LastPlayed"    "1700005000"
                        "Playtime"      "4320"
                    }
                    "367520"
                    {
                        "LastPlayed"    "1700002000"
                    }
                }
            }
        }
    }
}
''',
            encoding="utf-8",
        )

        # Capsule header for 1245620
        (steam_root / "appcache" / "librarycache" / "1245620_header.jpg").write_bytes(b"JPG")
        return steam_root, drive2

    async def test_core_daemon_discovers_w04_plugin(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            daemon = self._make_daemon(td)
            plugins = daemon.discover_plugins()
            by_id = {p.widget_id: p for p in plugins}
            self.assertIn("04_steam_releases", by_id)

            plugin = by_id["04_steam_releases"]
            self.assertEqual(plugin.anchor, "top_left")
            self.assertEqual(plugin.slot_group, "top_left_mutex")
            self.assertEqual(plugin.default_keybind, "Meta+F4")
            self.assertEqual(plugin.expanded_size, (560, 290))
            self.assertEqual(plugin.compact_size, (502, 108))
            self.assertEqual(plugin.surface_size, (560, 566))
            self.assertTrue(plugin.qml_entry.exists())

            direct = register_widget(daemon)
            self.assertEqual(direct.widget_id, "04_steam_releases")

    def test_vdf_parser_and_multidrive_missing_fields(self) -> None:
        # Malformed/empty edge cases
        self.assertEqual(parse_vdf(""), {})
        self.assertEqual(parse_vdf('"Root" { "k" "v" '), {"Root": {"k": "v"}})

        with tempfile.TemporaryDirectory() as td:
            steam_root, drive2 = self._build_fake_steam_tree(Path(td))
            launched: list[list[str]] = []
            lib = SteamLocalLibrary(
                steam_root=steam_root,
                launcher=lambda cmd: launched.append(cmd),
            )

            folders = lib.discover_library_folders()
            self.assertEqual(len(folders), 2)
            self.assertIn(steam_root, folders)
            self.assertIn(drive2, folders)

            games = lib.get_top_recent_games(limit=3)
            self.assertEqual([g.appid for g in games], ["1245620", "367520", "620"])

            elden, hk, portal = games
            self.assertEqual(elden.name, "ELDEN RING")
            self.assertEqual(elden.playtime_minutes, 4320)
            self.assertEqual(elden.last_played, 1700005000)
            self.assertTrue(elden.capsule_url.startswith("file://"))

            # Missing local cover art falls back to Steam CDN header URL
            self.assertEqual(hk.name, "Hollow Knight")
            self.assertEqual(hk.playtime_minutes, 0)
            self.assertEqual(hk.last_played, 1700002000)
            self.assertEqual(
                hk.capsule_url,
                "https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/367520/header.jpg",
            )

            # ACF LastPlayed fallback when absent from localconfig.vdf
            self.assertEqual(portal.last_played, 1700000100)

            self.assertTrue(lib.launch_game("1245620"))
            self.assertEqual(launched, [["steam", "steam://rungameid/1245620"]])

    async def test_steam_store_sqlite_6h_cache_and_offline_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "steam_cache.db"
            clock = [1_000_000.0]
            calls: list[str] = []
            fail_network = [False]

            async def fake_http_get(url: str) -> tuple[int, str]:
                calls.append(url)
                if fail_network[0]:
                    raise OSError("network unreachable")
                if "featuredcategories" in url:
                    return 200, SAMPLE_FEATURED_JSON
                if "appdetails" in url:
                    return 200, SAMPLE_APPDETAILS_JSON
                if "feeds/news" in url:
                    return 200, SAMPLE_NEWS_RSS
                return 404, ""

            client = SteamStoreClient(
                cache_db_path=db_path,
                http_get=fake_http_get,
                time_fn=lambda: clock[0],
            )
            try:
                # First call fetches from network and caches in SQLite
                feat1 = await client.fetch_featured_categories()
                self.assertFalse(feat1["from_cache"])
                self.assertFalse(feat1["offline"])
                self.assertEqual(len(feat1["items"]), 2)
                self.assertEqual(len(calls), 1)

                # Within 6 hours (+3h), cache hit without HTTP request
                clock[0] += 3 * 3600.0
                feat2 = await client.fetch_featured_categories()
                self.assertTrue(feat2["from_cache"])
                self.assertFalse(feat2["offline"])
                self.assertEqual(len(calls), 1)

                # Fetch appdetails & news RSS
                details = await client.fetch_app_details("1245620")
                self.assertEqual(details["trailer_url"], "https://cdn.example.test/1245620_480.webm")
                self.assertEqual(details["trailer_hls_url"], "https://cdn.example.test/1245620.m3u8")
                self.assertEqual(details["tags"], ["Action", "RPG"])
                self.assertIn("EUR", details["price_eur"])

                news = await client.fetch_app_news("1245620")
                self.assertEqual(len(news), 1)
                self.assertEqual(news[0]["title"], "Patch 1.14 Released")

                # Advance past 6h TTL while offline -> falls back gracefully to stale SQLite cache
                clock[0] += 4 * 3600.0
                fail_network[0] = True
                feat_offline = await client.fetch_featured_categories()
                self.assertTrue(feat_offline["from_cache"])
                self.assertTrue(feat_offline["offline"])
                self.assertEqual(len(feat_offline["items"]), 2)

                # Uncached appid while offline -> safe empty/offline dict without raising
                uncached = await client.fetch_app_details("999999")
                self.assertTrue(uncached["offline"])
                self.assertEqual(uncached["appid"], "999999")
            finally:
                await client.close()

    async def test_dual_down_spatial_expand_collapse_and_audio_duck(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            daemon = self._make_daemon(td)
            steam_root, _ = self._build_fake_steam_tree(Path(td))
            duck_gains: list[float] = []

            async def _fake_gain_applier(gain: float) -> None:
                duck_gains.append(gain)

            daemon.audio_coordinator._gain_applier = _fake_gain_applier
            daemon.spatial_manager.set_widget_mode("07_ai_assistant", "expanded")

            events: list[tuple[str, dict]] = []
            daemon.ipc_bus.subscribe(
                "spatial_expand", lambda t, p: events.append((t, p))
            )
            daemon.ipc_bus.subscribe(
                "spatial_collapse", lambda t, p: events.append((t, p))
            )

            async def fake_http_get(url: str) -> tuple[int, str]:
                if "featuredcategories" in url:
                    return 200, SAMPLE_FEATURED_JSON
                if "appdetails" in url:
                    return 200, SAMPLE_APPDETAILS_JSON
                if "feeds/news" in url:
                    return 200, SAMPLE_NEWS_RSS
                return 404, ""

            svc = SteamWidgetService(
                daemon,
                steam_root=steam_root,
                cache_db_path=Path(td) / "steam_cache.db",
                http_get=fake_http_get,
                watch_interval_s=60.0,
            )
            await svc.start()
            try:
                # 1. Dual-Down Mitosis opens -> spatial_expand tucks 07_ai_assistant
                await svc.set_mitosis_open(True)
                self.assertIn(
                    ("spatial_expand", {"trigger": "04_steam_releases:dual_down"}),
                    events,
                )
                self.assertTrue(daemon.spatial_manager.is_tucked("07_ai_assistant"))
                self.assertEqual(
                    daemon.spatial_manager.get_widget_mode("07_ai_assistant"),
                    "mini_tucked",
                )

                # 2. Unmuting trailer ducks audio_coordinator ("steam_trailer", 0.20)
                await svc.set_trailer_muted(False)
                self.assertAlmostEqual(daemon.audio_coordinator.current_gain, 0.20)
                self.assertIn("steam_trailer", daemon.audio_coordinator.active_sources)
                self.assertIn(0.20, duck_gains)

                # 3. Muting trailer releases duck back to 1.0
                await svc.set_trailer_muted(True)
                self.assertAlmostEqual(daemon.audio_coordinator.current_gain, 1.0)
                self.assertNotIn("steam_trailer", daemon.audio_coordinator.active_sources)

                # 4. Closing Dual-Down Mitosis -> spatial_collapse restores 07_ai_assistant
                await svc.set_mitosis_open(False)
                self.assertIn(
                    ("spatial_collapse", {"trigger": "04_steam_releases:dual_down"}),
                    events,
                )
                self.assertFalse(daemon.spatial_manager.is_tucked("07_ai_assistant"))
                self.assertEqual(
                    daemon.spatial_manager.get_widget_mode("07_ai_assistant"),
                    "expanded",
                )
            finally:
                await svc.stop()

    def test_qml_compiles_with_zero_errors_and_zero_unicode_glyphs(self) -> None:
        widget_dir = AppPaths.SRC_DIR / "widgets" / "w04_steam_library"
        qml_path = widget_dir / "SteamWidget.qml"
        qml_text = qml_path.read_text(encoding="utf-8")

        # Strict Zero Unicode Icon Glyphs / ASCII-only check across all .py & .qml files in w04
        for fpath in widget_dir.iterdir():
            if fpath.suffix in (".qml", ".py"):
                content = fpath.read_text(encoding="utf-8")
                non_ascii = [ch for ch in content if ord(ch) > 127]
                self.assertEqual(
                    non_ascii,
                    [],
                    f"Non-ASCII characters found in {fpath.name}: {non_ascii}",
                )

        # Verify every SvgIcon name referenced in SteamWidget.qml exists in assets/icons/
        icon_names = re.findall(
            r'name:\s*(?:[^\n]*?\?\s*"([a-z0-9_]+)"\s*:\s*"([a-z0-9_]+)"|"([a-z0-9_]+)")',
            qml_text,
        )
        flat_names = {n for tup in icon_names for n in tup if n}
        expected_icons = {
            "play",
            "stop",
            "shop_bag",
            "volume",
            "external_link",
            "refresh",
            "close",
            "workshop_wrench",
        }
        self.assertTrue(expected_icons.issubset(flat_names), f"Missing icons in QML: {expected_icons - flat_names}")
        for icon in flat_names:
            self.assertTrue(
                (AppPaths.ICONS_DIR / f"{icon}.svg").exists(),
                f"Missing SVG icon file: {icon}.svg",
            )

        with tempfile.TemporaryDirectory() as td:
            daemon = self._make_daemon(td)
            steam_root, _ = self._build_fake_steam_tree(Path(td))
            svc = SteamWidgetService(
                daemon,
                steam_root=steam_root,
                cache_db_path=Path(td) / "steam_cache.db",
                watch_interval_s=60.0,
            )
            asyncio.run(svc.refresh_local())
            svc.bridge.apply_releases(
                [
                    {
                        "appid": "1245620",
                        "title": "ELDEN RING",
                        "price_eur": "41.99 EUR",
                        "discount_percent": 30,
                        "is_upcoming": False,
                        "is_wishlisted": True,
                        "tags": ["Action", "RPG"],
                        "trailer_url": "",
                        "trailer_thumbnail": "",
                    }
                ],
                offline=False,
            )

            engine = QQmlEngine()
            engine.addImportPath(str(AppPaths.UI_DIR))
            engine.addImageProvider("wallpaper", WallpaperProvider())
            ctx = engine.rootContext()
            ctx.setContextProperty("AppPaths", AppPathsContext())
            ctx.setContextProperty("ThemeTokens", ThemeTokens())
            ctx.setContextProperty("WidgetId", "04_steam_releases")
            for k, v in svc.get_qml_context_objects().items():
                ctx.setContextProperty(k, v)

            comp = QQmlComponent(engine, QUrl.fromLocalFile(str(qml_path)))
            errors = [e.toString() for e in comp.errors()]
            self.assertEqual(errors, [], f"QML compilation errors: {errors}")

            obj = comp.create()
            self.assertIsNotNone(obj, "Failed to instantiate SteamWidget.qml")
            self.assertEqual(obj.property("width"), 560)
            self.assertEqual(obj.property("height"), 566)
            self.assertFalse(obj.property("isCompact"))
            self.assertFalse(obj.property("mitosisOpen"))

            # Toggle Dual-Down Mitosis and Compact mode via bridge
            svc.bridge.update_mitosis_flag(True)
            self.assertTrue(obj.property("mitosisOpen"))

            svc.bridge.set_compact_state(True)
            self.assertTrue(obj.property("isCompact"))
            self.assertFalse(obj.property("mitosisOpen"))

            obj.deleteLater()
            asyncio.run(svc.store_client.close())


if __name__ == "__main__":
    unittest.main()
