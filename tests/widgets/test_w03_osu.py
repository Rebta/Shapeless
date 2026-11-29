"""Unit and integration tests for Widget 03 (Your osu! Profile)."""
from __future__ import annotations

import asyncio
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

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
from PySide6.QtGui import QColor, QGuiApplication, QImage
from PySide6.QtQml import QQmlComponent, QQmlEngine
from PySide6.QtSvg import QSvgRenderer

from core.daemon.daemon import CoreDaemon
from core.daemon.secrets_vault import InMemorySecretBackend, SecretsVault
from core.daemon.theme_watcher import ThemeTokens
from core.daemon.wallpaper_provider import WallpaperProvider
from core.paths import AppPaths
from core.ui.LayerShellWindow import AppPathsContext
from widgets.w03_osu_profile import register_widget
from widgets.w03_osu_profile.osu_client import (
    DEFAULT_API_TTL_SECONDS,
    OsuApiClient,
    OsuPlayItem,
    select_recent_session_best_plays,
)
from widgets.w03_osu_profile.osuskills_scraper import (
    DEFAULT_SKILLS_TTL_SECONDS,
    SKILL_AXES,
    OsuSkillsScraper,
    parse_osuskills_html,
)
from widgets.w03_osu_profile.preview_player import (
    OSU_PREVIEW_DUCK_GAIN,
    OSU_PREVIEW_SOURCE,
    BeatmapPreviewPlayer,
)
from widgets.w03_osu_profile.service import OsuWidgetService, profile_hue_to_qcolor

VALID_OSUSKILLS_HTML = """
<!doctype html>
<html>
<body>
  <div class="user-header">
    <span class="archetype">Psychic</span>
    <span class="archetype">Versatile</span>
  </div>
  <div class="skills-container">
    <div class="skill"><span class="skillName">Stamina</span><span class="skillValue">742</span></div>
    <div class="skill"><span class="skillName">Tenacity</span><span class="skillValue">685</span></div>
    <div class="skill"><span class="skillName">Agility</span><span class="skillValue">810</span></div>
    <div class="skill"><span class="skillName">Accuracy</span><span class="skillValue">790</span></div>
    <div class="skill"><span class="skillName">Precision</span><span class="skillValue">640</span></div>
    <div class="skill"><span class="skillName">Reaction</span><span class="skillValue">830</span></div>
  </div>
</body>
</html>
"""


def _sample_user_payload(profile_hue: int | None = 333) -> dict[str, Any]:
    return {
        "id": 123456,
        "username": "AireuTest",
        "avatar_url": "https://a.ppy.sh/123456",
        "country_code": "FR",
        "country": {"code": "FR", "name": "France"},
        "team": {
            "id": 77,
            "name": "Team Hexagon",
            "short_name": "HEX",
            "flag_url": "https://assets.ppy.sh/teams/flag/77.png",
        },
        "profile_hue": profile_hue,
        "scores_first_count": 14,
        "user_achievements": [{"achievement_id": i} for i in range(42)],
        "rank_history": {"data": [45000, 44200, 43100, 42453]},
        "statistics": {
            "global_rank": 42453,
            "country_rank": 1317,
            "pp": 6420.5,
            "hit_accuracy": 98.42,
            "maximum_combo": 2145,
            "play_time": 1483200,
            "level": {"current": 101, "progress": 67},
            "grade_counts": {"ssh": 3, "ss": 18, "sh": 9, "s": 140, "a": 310},
        },
    }


def _sample_scores_payload(prefix: str = "Top") -> list[dict[str, Any]]:
    return [
        {
            "id": 9001,
            "pp": 412.6,
            "accuracy": 0.9912,
            "rank": "S",
            "mods": ["HD", "DT"],
            "max_combo": 1240,
            "created_at": "2026-11-18T12:00:00Z",
            "beatmap": {
                "id": 55501,
                "beatmapset_id": 22201,
                "version": "Insane",
                "difficulty_rating": 6.42,
            },
            "beatmapset": {
                "id": 22201,
                "title": f"{prefix} Song Alpha",
                "artist": "Camellia",
                "covers": {"list": "https://assets.ppy.sh/beatmaps/22201/covers/list.jpg"},
            },
        },
        {
            "id": 9002,
            "pp": 388.1,
            "accuracy": 0.9785,
            "rank": "SH",
            "mods": ["HD"],
            "max_combo": 980,
            "created_at": "2026-11-17T20:00:00Z",
            "beatmap": {
                "id": 55502,
                "beatmapset_id": 22202,
                "version": "Extra",
                "difficulty_rating": 6.15,
            },
            "beatmapset": {
                "id": 22202,
                "title": f"{prefix} Song Beta",
                "artist": "Xi",
                "covers": {"list": "https://assets.ppy.sh/beatmaps/22202/covers/list.jpg"},
            },
        },
    ]


class TestWidget03OsuProfile(unittest.IsolatedAsyncioTestCase):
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

    async def test_core_daemon_discovers_w03_plugin_with_design_tokens(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            daemon = self._make_daemon(td)
            plugins = daemon.discover_plugins()
            by_id = {p.widget_id: p for p in plugins}
            self.assertIn("03_osu_profile", by_id)

            plugin = by_id["03_osu_profile"]
            self.assertEqual(plugin.anchor, "top_left")
            self.assertEqual(plugin.slot_group, "top_left_mutex")
            self.assertEqual(plugin.default_keybind, "Meta+F3")
            self.assertEqual(plugin.expanded_size, (620, 360))
            self.assertEqual(plugin.compact_size, (418, 116))
            self.assertEqual(plugin.surface_size, (996, 360))
            self.assertTrue(plugin.qml_entry.exists())

            direct = register_widget(daemon)
            self.assertEqual(direct.widget_id, plugin.widget_id)
            self.assertEqual(direct.surface_size, (996, 360))

    async def test_missing_credentials_returns_setup_required_gracefully(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            daemon = self._make_daemon(td)
            svc = OsuWidgetService(
                daemon,
                cache_db_path=Path(td) / "osu_cache.db",
                use_headless_audio=True,
            )
            await svc.start()
            try:
                self.assertTrue(svc.bridge.setupRequired)
                self.assertEqual(svc.bridge.status, "SETUP_REQUIRED")
                self.assertEqual(svc.bridge.globalRankText, "#--")
                self.assertEqual(svc.bridge.topPlays, [])
            finally:
                await svc.stop()

    def test_osuskills_html_parser_valid_and_malformed(self) -> None:
        parsed = parse_osuskills_html(VALID_OSUSKILLS_HTML, username="AireuTest")
        self.assertFalse(parsed.is_fallback)
        self.assertEqual(parsed.skills["Stamina"], 742.0)
        self.assertEqual(parsed.skills["Tenacity"], 685.0)
        self.assertEqual(parsed.skills["Agility"], 810.0)
        self.assertEqual(parsed.skills["Accuracy"], 790.0)
        self.assertEqual(parsed.skills["Precision"], 640.0)
        self.assertEqual(parsed.skills["Reaction"], 830.0)
        self.assertEqual(parsed.archetypes, ["Psychic", "Versatile"])
        self.assertEqual(len(parsed.radar_points()), 6)

        # Malformed / broken HTML must return safe fallback without raising
        malformed = parse_osuskills_html("<html><div><<<broken>>>no skills here", username="BrokenUser")
        self.assertTrue(malformed.is_fallback)
        for axis in SKILL_AXES:
            self.assertEqual(malformed.skills[axis], 0.0)

        empty = parse_osuskills_html("", username="EmptyUser")
        self.assertTrue(empty.is_fallback)

    async def test_sqlite_cache_ttl_for_osu_api_and_osuskills(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "osu_cache.db"
            clock = [1000.0]

            vault = SecretsVault(backend=InMemorySecretBackend())
            await vault.set_secret("osu", "client_id", "cid_1")
            await vault.set_secret("osu", "client_secret", "csec_1")
            await vault.set_secret("osu", "username", "AireuTest")

            api_calls: list[str] = []

            async def fake_http(
                method: str,
                url: str,
                _headers: dict[str, str] | None,
                _form: dict[str, Any] | None,
                _params: dict[str, Any] | None,
            ) -> tuple[int, Any]:
                api_calls.append(f"{method} {url}")
                if url.endswith("/oauth/token"):
                    return 200, {"access_token": "tok_abc", "expires_in": 3600}
                if "/users/AireuTest/osu" in url:
                    return 200, _sample_user_payload(profile_hue=210)
                if "/scores/best" in url:
                    return 200, _sample_scores_payload("Best")
                if "/scores/recent" in url:
                    return 200, _sample_scores_payload("Recent")
                return 404, {}

            client = OsuApiClient(
                secrets_vault=vault,
                cache_db_path=db_path,
                ttl_seconds=DEFAULT_API_TTL_SECONDS,
                http_requester=fake_http,
                now_fn=lambda: clock[0],
            )
            try:
                first = await client.fetch_bundle()
                self.assertEqual(first.status, "OK")
                self.assertFalse(first.from_cache)
                self.assertEqual(first.profile.global_rank, 42453)
                self.assertEqual(first.profile.best_play_pp, 412.6)
                calls_after_first = len(api_calls)

                # Within 5-minute TTL -> served from SQLite cache with zero HTTP calls
                clock[0] += 120.0
                second = await client.fetch_bundle()
                self.assertEqual(second.status, "OK")
                self.assertTrue(second.from_cache)
                self.assertEqual(len(api_calls), calls_after_first)

                # Past 5-minute TTL -> triggers fresh API fetch
                clock[0] += DEFAULT_API_TTL_SECONDS + 10.0
                third = await client.fetch_bundle()
                self.assertFalse(third.from_cache)
                self.assertGreater(len(api_calls), calls_after_first)
            finally:
                client.close()

            # osuskills 12-hour SQLite cache TTL
            skill_fetches = 0

            async def fake_skills_html(_url: str) -> str:
                nonlocal skill_fetches
                skill_fetches += 1
                return VALID_OSUSKILLS_HTML

            scraper = OsuSkillsScraper(
                cache_db_path=db_path,
                ttl_seconds=DEFAULT_SKILLS_TTL_SECONDS,
                html_fetcher=fake_skills_html,
                now_fn=lambda: clock[0],
            )
            try:
                s1 = await scraper.fetch_skills("AireuTest")
                self.assertFalse(s1.from_cache)
                self.assertEqual(skill_fetches, 1)

                # Within 12h TTL -> cached
                clock[0] += 3600.0
                s2 = await scraper.fetch_skills("AireuTest")
                self.assertTrue(s2.from_cache)
                self.assertEqual(skill_fetches, 1)

                # Past 12h TTL -> re-fetch
                clock[0] += DEFAULT_SKILLS_TTL_SECONDS + 60.0
                s3 = await scraper.fetch_skills("AireuTest")
                self.assertFalse(s3.from_cache)
                self.assertEqual(skill_fetches, 2)
            finally:
                scraper.close()

    async def test_preview_player_audio_coordinator_duck_and_release(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            daemon = self._make_daemon(td)
            duck_events: list[tuple[str, float]] = []
            daemon.ipc_bus.subscribe(
                "audio_duck_changed",
                lambda _t, p: duck_events.append((",".join(p["sources"]), float(p["gain"]))),
            )

            player = BeatmapPreviewPlayer(daemon.audio_coordinator, use_headless=True)
            try:
                self.assertEqual(daemon.audio_coordinator.current_gain, 1.0)
                started = await player.play(22201)
                self.assertTrue(started)
                self.assertTrue(player.is_playing)
                self.assertEqual(player.current_beatmapset_id, 22201)
                self.assertEqual(player.backend.current_url, "https://b.ppy.sh/preview/22201.mp3")
                self.assertIn(OSU_PREVIEW_SOURCE, daemon.audio_coordinator.active_sources)
                self.assertAlmostEqual(daemon.audio_coordinator.current_gain, OSU_PREVIEW_DUCK_GAIN)

                await player.on_hover_exit()
                self.assertFalse(player.is_playing)
                self.assertEqual(player.current_beatmapset_id, 0)
                self.assertNotIn(OSU_PREVIEW_SOURCE, daemon.audio_coordinator.active_sources)
                self.assertAlmostEqual(daemon.audio_coordinator.current_gain, 1.0)
                self.assertGreaterEqual(len(duck_events), 2)
            finally:
                player.close()

    async def test_w2_spatial_expand_collapse_ipc_and_theme_priority(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            daemon = self._make_daemon(td)
            await daemon.secrets_vault.set_secret("osu", "client_id", "cid_1")
            await daemon.secrets_vault.set_secret("osu", "client_secret", "csec_1")
            await daemon.secrets_vault.set_secret("osu", "username", "AireuTest")

            current_hue: list[int | None] = [333]

            async def fake_http(
                _method: str,
                url: str,
                _headers: dict[str, str] | None,
                _form: dict[str, Any] | None,
                _params: dict[str, Any] | None,
            ) -> tuple[int, Any]:
                if url.endswith("/oauth/token"):
                    return 200, {"access_token": "tok", "expires_in": 3600}
                if "/users/AireuTest/osu" in url:
                    return 200, _sample_user_payload(profile_hue=current_hue[0])
                if "/scores/best" in url:
                    return 200, _sample_scores_payload("Best")
                if "/scores/recent" in url:
                    return 200, _sample_scores_payload("Recent")
                return 404, {}

            spatial_events: list[tuple[str, dict[str, Any]]] = []
            daemon.ipc_bus.subscribe(
                "spatial_expand",
                lambda t, p: spatial_events.append((t, dict(p))),
            )
            daemon.ipc_bus.subscribe(
                "spatial_collapse",
                lambda t, p: spatial_events.append((t, dict(p))),
            )

            svc = OsuWidgetService(
                daemon,
                cache_db_path=Path(td) / "osu_cache.db",
                http_requester=fake_http,
                html_fetcher=lambda _u: asyncio.sleep(0, result=VALID_OSUSKILLS_HTML),
                use_headless_audio=True,
            )
            await svc.start()
            try:
                # Theme Priority 1: profile_hue overrides ThemeTokens
                self.assertTrue(svc.bridge.hasCustomHue)
                self.assertEqual(svc.bridge.accentColor, profile_hue_to_qcolor(333))

                # Open Hover-Right W2 -> publishes spatial_expand & SpatialManager tucks 01_clock_pomodoro
                await svc.set_w2_open(True)
                self.assertTrue(svc.bridge.w2Open)
                self.assertEqual(spatial_events[-1], ("spatial_expand", {"trigger": "03_osu_profile:W2"}))
                self.assertTrue(daemon.spatial_manager.is_tucked("01_clock_pomodoro"))
                self.assertEqual(daemon.spatial_manager.get_widget_mode("01_clock_pomodoro"), "mini_tucked")

                # Start preview inside W2, then close W2 -> stops preview & publishes spatial_collapse
                await svc.toggle_preview(22201)
                self.assertTrue(svc.bridge.isPlayingPreview)
                self.assertAlmostEqual(daemon.audio_coordinator.current_gain, 0.25)

                await svc.set_w2_open(False)
                self.assertFalse(svc.bridge.w2Open)
                self.assertFalse(svc.bridge.isPlayingPreview)
                self.assertAlmostEqual(daemon.audio_coordinator.current_gain, 1.0)
                self.assertEqual(spatial_events[-1], ("spatial_collapse", {"trigger": "03_osu_profile:W2"}))
                self.assertFalse(daemon.spatial_manager.is_tucked("01_clock_pomodoro"))

                # Theme Priority 2: when profile_hue is None, falls back to daemon.theme_tokens
                current_hue[0] = None
                daemon.theme_tokens.set_accent_rgb((40, 180, 240))
                await svc.refresh(force=True)
                self.assertFalse(svc.bridge.hasCustomHue)
                self.assertEqual(svc.bridge.accentColor, QColor(40, 180, 240, 255))
            finally:
                await svc.stop()

    def test_qml_compiles_with_zero_errors_and_zero_unicode_glyphs(self) -> None:
        widget_dir = AppPaths.SRC_DIR / "widgets" / "w03_osu_profile"
        qml_path = widget_dir / "OsuWidget.qml"
        qml_text = qml_path.read_text(encoding="utf-8")

        # Strict Zero Unicode Icon Glyphs check across all .qml and .py files in w03
        for fpath in widget_dir.iterdir():
            if fpath.suffix in (".qml", ".py"):
                content = fpath.read_text(encoding="utf-8")
                non_ascii = [ch for ch in content if ord(ch) > 127]
                self.assertEqual(
                    non_ascii,
                    [],
                    f"Non-ASCII / Unicode glyph characters found in {fpath.name}: {non_ascii}",
                )

        # Verify every SvgIcon name referenced in OsuWidget.qml exists in assets/icons/
        svg_blocks = re.findall(r"SvgIcon\s*\{([^}]+)\}", qml_text)
        flat_names: set[str] = set()
        for blk in svg_blocks:
            for m in re.findall(r'"([a-z0-9_]+)"', blk):
                flat_names.add(m)
        expected_icons = {
            "play",
            "stop",
            "star",
            "refresh",
            "external_link",
            "headphones",
            "chevron_right",
            "lock_vault",
        }
        self.assertTrue(expected_icons.issubset(flat_names), f"Missing expected icon refs: {expected_icons - flat_names}")
        for icon in flat_names:
            self.assertTrue((AppPaths.ICONS_DIR / f"{icon}.svg").exists(), f"Missing SVG icon: {icon}.svg")

        # Verify branding watermark exists
        self.assertTrue((AppPaths.BRANDING_DIR / "osu!std_logo.png").exists())

        with tempfile.TemporaryDirectory() as td:
            daemon = self._make_daemon(td)
            svc = OsuWidgetService(
                daemon,
                cache_db_path=Path(td) / "osu_cache.db",
                use_headless_audio=True,
            )

            engine = QQmlEngine()
            engine.addImportPath(str(AppPaths.UI_DIR))
            engine.addImageProvider("wallpaper", WallpaperProvider())
            ctx = engine.rootContext()
            ctx.setContextProperty("AppPaths", AppPathsContext())
            ctx.setContextProperty("ThemeTokens", ThemeTokens())
            ctx.setContextProperty("WidgetId", "03_osu_profile")
            for k, v in svc.get_qml_context_objects().items():
                ctx.setContextProperty(k, v)

            comp = QQmlComponent(engine, QUrl.fromLocalFile(str(qml_path)))
            errors = [e.toString() for e in comp.errors()]
            self.assertEqual(errors, [], f"QML compilation errors: {errors}")
            obj = comp.create()
            self.assertIsNotNone(obj, "Failed to instantiate OsuWidget.qml")
            self.assertEqual(obj.property("width"), 996)
            self.assertEqual(obj.property("height"), 360)
            self.assertTrue(obj.property("setupRequired"))

            # Populate configured data and exercise W1, W2 mitosis, and W1c compact mode
            asyncio.run(daemon.secrets_vault.set_secret("osu", "client_id", "cid_1"))
            asyncio.run(daemon.secrets_vault.set_secret("osu", "client_secret", "csec_1"))
            asyncio.run(daemon.secrets_vault.set_secret("osu", "username", "AireuTest"))

            async def fake_http(
                _m: str,
                url: str,
                _h: dict[str, str] | None,
                _f: dict[str, Any] | None,
                _p: dict[str, Any] | None,
            ) -> tuple[int, Any]:
                if url.endswith("/oauth/token"):
                    return 200, {"access_token": "tok", "expires_in": 3600}
                if "/users/AireuTest/osu" in url:
                    return 200, _sample_user_payload(profile_hue=333)
                if "/scores/best" in url:
                    return 200, _sample_scores_payload("Best")
                return 200, _sample_scores_payload("Recent")

            svc.osu_client._http_requester = fake_http
            svc.skills_scraper._html_fetcher = lambda _u: asyncio.sleep(0, result=VALID_OSUSKILLS_HTML)
            asyncio.run(svc.refresh(force=True))

            self.assertFalse(obj.property("setupRequired"))
            self.assertEqual(obj.property("username"), "AireuTest")
            self.assertEqual(obj.property("globalRankText"), "#42,453")
            self.assertEqual(obj.property("countryRankText"), "#1,317")
            self.assertEqual(obj.property("levelCurrent"), 101)
            self.assertEqual(obj.property("levelProgress"), 67)
            self.assertEqual(obj.property("teamId"), 77)
            self.assertIn("1f1eb-1f1f7", str(obj.property("countryFlagUrl")))

            opened_urls: list[str] = []
            svc.launch_url = lambda u: opened_urls.append(u)
            svc.bridge.openProfile()
            svc.bridge.openCountryLeaderboard()
            svc.bridge.openTeam()
            svc.bridge.openScoreWeb(7933249066, 1256809)
            svc.bridge.openScoreWeb(0, 1256809)
            self.assertEqual(
                opened_urls,
                [
                    "https://osu.ppy.sh/users/123456",
                    "https://osu.ppy.sh/rankings/osu/performance?country=FR",
                    "https://osu.ppy.sh/teams/77",
                    "https://osu.ppy.sh/scores/7933249066",
                    "https://osu.ppy.sh/b/1256809",
                ],
            )

            asyncio.run(svc.set_w2_open(True))
            self.assertTrue(obj.property("w2Open"))

            asyncio.run(svc.set_compact(True))
            self.assertTrue(obj.property("isCompact"))
            self.assertFalse(obj.property("w2Open"))

            obj.deleteLater()
            svc.osu_client.close()
            svc.skills_scraper.close()

    def test_argon_grade_badges_exist_and_render_in_qt_and_qml(self) -> None:
        grades_dir = AppPaths.ICONS_DIR / "osu_grades"
        expected_grades = ["XH", "X", "SH", "S", "A", "B", "C", "D", "F"]
        for grade in expected_grades:
            svg_path = grades_dir / f"{grade}.svg"
            self.assertTrue(svg_path.exists(), f"Missing Argon grade SVG: {svg_path}")
            svg_text = svg_path.read_text(encoding="utf-8")
            self.assertNotIn("<text", svg_text, f"{grade}.svg should use pure vector paths, not <text>")
            renderer = QSvgRenderer(str(svg_path))
            self.assertTrue(renderer.isValid(), f"Invalid SVG in {svg_path}")
            img = QImage(str(svg_path))
            self.assertFalse(img.isNull(), f"Failed to load QImage for {svg_path}")

        with tempfile.TemporaryDirectory() as td:
            daemon = self._make_daemon(td)
            svc = OsuWidgetService(
                daemon,
                cache_db_path=Path(td) / "osu_cache.db",
                use_headless_audio=True,
            )
            engine = QQmlEngine()
            engine.addImportPath(str(AppPaths.UI_DIR))
            engine.addImageProvider("wallpaper", WallpaperProvider())
            ctx = engine.rootContext()
            ctx.setContextProperty("AppPaths", AppPathsContext())
            ctx.setContextProperty("ThemeTokens", ThemeTokens())
            ctx.setContextProperty("WidgetId", "03_osu_profile")
            for k, v in svc.get_qml_context_objects().items():
                ctx.setContextProperty(k, v)

            comp = QQmlComponent(
                engine,
                QUrl.fromLocalFile(str(AppPaths.SRC_DIR / "widgets" / "w03_osu_profile" / "OsuWidget.qml")),
            )
            self.assertEqual([e.toString() for e in comp.errors()], [])
            obj = comp.create()
            self.assertIsNotNone(obj)
            assert obj is not None

            from PySide6.QtCore import QMetaObject, Qt, Q_ARG, Q_RETURN_ARG

            mappings = {
                "SSH": "XH.svg",
                "ssh": "XH.svg",
                "xh": "XH.svg",
                "SS": "X.svg",
                "ss": "X.svg",
                "X": "X.svg",
                "sh": "SH.svg",
                "s": "S.svg",
                "a": "A.svg",
                "b": "B.svg",
                "c": "C.svg",
                "d": "D.svg",
                "f": "F.svg",
            }
            for raw_grade, suffix in mappings.items():
                res = QMetaObject.invokeMethod(
                    obj,
                    "gradeBadgeSource",
                    Qt.ConnectionType.DirectConnection,
                    Q_RETURN_ARG("QVariant"),
                    Q_ARG("QVariant", raw_grade),
                )
                self.assertTrue(str(res).endswith(f"/osu_grades/{suffix}"), f"{raw_grade} -> {res}")

            obj.deleteLater()
            svc.osu_client.close()
            svc.skills_scraper.close()

    async def test_preview_volume_startup_slot_and_live_config_reload(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            daemon = self._make_daemon(td)
            daemon.config["osu"] = {"preview_volume": 0.22}
            svc = OsuWidgetService(
                daemon,
                cache_db_path=Path(td) / "osu_cache.db",
                use_headless_audio=True,
            )
            await svc.start()
            try:
                self.assertAlmostEqual(svc.bridge.previewVolume, 0.22, places=4)
                self.assertAlmostEqual(svc.preview_player.volume, 0.22, places=4)
                self.assertAlmostEqual(svc.preview_player.backend.volume, 0.22, places=4)

                # Slot clamps to 0.0..1.0 and updates backend immediately
                svc.bridge.setPreviewVolume(1.5)
                self.assertAlmostEqual(svc.bridge.previewVolume, 1.0, places=4)
                self.assertAlmostEqual(svc.preview_player.backend.volume, 1.0, places=4)

                svc.bridge.setPreviewVolume(-0.3)
                self.assertAlmostEqual(svc.bridge.previewVolume, 0.0, places=4)
                self.assertAlmostEqual(svc.preview_player.backend.volume, 0.0, places=4)

                # Live config_updated from Settings Hub updates preview volume immediately
                await daemon.ipc_bus.publish(
                    "config_updated",
                    {
                        "source": "09_settings_hub",
                        "config": {"osu": {"preview_volume": 0.65}},
                    },
                )
                self.assertAlmostEqual(svc.bridge.previewVolume, 0.65, places=4)
                self.assertAlmostEqual(svc.preview_player.backend.volume, 0.65, places=4)
            finally:
                await svc.stop()

        # Verify default 0.45 when osu.preview_volume is unset
        with tempfile.TemporaryDirectory() as td:
            daemon = self._make_daemon(td)
            svc = OsuWidgetService(
                daemon,
                cache_db_path=Path(td) / "osu_cache.db",
                use_headless_audio=True,
            )
            self.assertAlmostEqual(svc.bridge.previewVolume, 0.45, places=4)
            svc.preview_player.close()
            svc.osu_client.close()
            svc.skills_scraper.close()

    def test_recent_plays_hides_fails_keeps_last_3_sessions_and_sorts_by_pp(self) -> None:
        # 4 sessions separated by >2h gaps (all older than 24h from now_ts except session 1)
        plays = [
            # Session 1 (newest) - includes an F fail that must be hidden
            OsuPlayItem(1, 101, 10, "Fail Map", "Art", "Hard", 6.0, 0.0, 82.0, "F", created_at="2026-11-21T10:00:00Z"),
            OsuPlayItem(2, 102, 10, "Sess1 Low", "Art", "Insane", 5.8, 195.0, 97.5, "A", created_at="2026-11-21T09:50:00Z"),
            OsuPlayItem(3, 103, 10, "Sess1 High", "Art", "Extra", 6.5, 310.0, 99.1, "S", created_at="2026-11-21T09:30:00Z"),
            # Session 2 (yesterday)
            OsuPlayItem(4, 104, 11, "Sess2 Best", "Art", "Extra", 6.8, 365.0, 98.8, "S", created_at="2026-11-19T18:00:00Z"),
            # Session 3 (3 days ago)
            OsuPlayItem(5, 105, 12, "Sess3 Mid", "Art", "Insane", 6.1, 250.0, 98.0, "A", created_at="2026-11-18T14:00:00Z"),
            # Session 4 (5 days ago - outside last 3 sessions and outside 24h -> excluded)
            OsuPlayItem(6, 106, 13, "Sess4 TooOld", "Art", "Extra", 7.2, 500.0, 99.5, "SS", created_at="2026-11-15T12:00:00Z"),
        ]
        # now_ts = 2026-11-21T10:30:00Z
        from datetime import datetime, timezone
        now_ts = datetime(2026, 11, 21, 10, 30, 0, tzinfo=timezone.utc).timestamp()

        selected = select_recent_session_best_plays(plays, now_ts=now_ts)
        self.assertEqual([p.score_id for p in selected], [4, 3, 5, 2])
        self.assertTrue(all(p.rank != "F" for p in selected))

    def test_osuskills_real_user_rank_title_pills_with_colors(self) -> None:
        html = """
        <html><body>
          <div class="userRank">
            <div class="userRankTitle" style="background-color:#E9CE14;">Versatile</div>
            <div class="userRankTitle" style="background-color:#69E8C0;">Psychic</div>
          </div>
          <ul class="skillsList">
            <li><div class="skillLabel">Stamina</div><output class="skillValue">479</output></li>
            <li><div class="skillLabel">Tenacity</div><output class="skillValue">503</output></li>
            <li><div class="skillLabel">Agility</div><output class="skillValue">501</output></li>
            <li><div class="skillLabel">Accuracy</div><output class="skillValue">435</output></li>
            <li><div class="skillLabel">Precision</div><output class="skillValue">405</output></li>
            <li><div class="skillLabel">Reaction</div><output class="skillValue">511</output></li>
          </ul>
        </body></html>
        """
        parsed = parse_osuskills_html(html, username="Rebta")
        self.assertFalse(parsed.is_fallback)
        self.assertEqual(parsed.archetypes, ["Versatile", "Psychic"])
        self.assertEqual(
            parsed.archetype_pills,
            [
                {"name": "Versatile", "color": "#E9CE14"},
                {"name": "Psychic", "color": "#69E8C0"},
            ],
        )

    def test_launch_beatmap_in_lazer_prefers_local_appimage_with_osu_uri(self) -> None:
        from unittest import mock

        with tempfile.TemporaryDirectory() as td:
            daemon = self._make_daemon(td)
            svc = OsuWidgetService(
                daemon,
                cache_db_path=Path(td) / "osu_cache.db",
                use_headless_audio=True,
            )
            try:
                with (
                    mock.patch(
                        "widgets.w03_osu_profile.service.find_lutris_osu_entry",
                        return_value=None,
                    ),
                    mock.patch(
                        "widgets.w03_osu_profile.service.is_osu_running",
                        return_value=False,
                    ),
                    mock.patch(
                        "widgets.w03_osu_profile.service.find_osu_lazer_command",
                        return_value=["/home/testuser/Documents/osu.AppImage"],
                    ),
                    mock.patch("widgets.w03_osu_profile.service.subprocess.Popen") as popen_mock,
                ):
                    ok = svc.launch_beatmap_in_lazer(55501, 22201)
                    self.assertTrue(ok)
                    popen_mock.assert_called_once()
                    args = popen_mock.call_args[0][0]
                    self.assertEqual(args, ["/home/testuser/Documents/osu.AppImage", "osu://b/55501"])
            finally:
                svc.preview_player.close()
                svc.osu_client.close()
                svc.skills_scraper.close()

    def test_find_lutris_osu_entry_and_lutris_first_launch(self) -> None:
        import sqlite3
        from unittest import mock
        from widgets.w03_osu_profile.service import LutrisOsuEntry, find_lutris_osu_entry

        with tempfile.TemporaryDirectory() as td:
            lutris_dir = Path(td) / "lutris"
            (lutris_dir / "games").mkdir(parents=True)
            fake_exe = Path(td) / "osu.AppImage"
            fake_exe.write_text("#!/bin/sh\n", encoding="utf-8")
            fake_exe.chmod(0o755)
            (lutris_dir / "games" / "osu-12345.yml").write_text(
                f"game:\n  exe: {fake_exe}\nsystem:\n  env:\n    SDL_VIDEODRIVER: x11\n",
                encoding="utf-8",
            )
            db_path = lutris_dir / "pga.db"
            conn = sqlite3.connect(str(db_path))
            conn.execute(
                "CREATE TABLE games (id INTEGER PRIMARY KEY, name TEXT, slug TEXT, runner TEXT, installed INTEGER, configpath TEXT)"
            )
            conn.execute(
                "INSERT INTO games VALUES (1, 'osu!', 'osu', 'linux', 1, 'osu-12345')"
            )
            conn.commit()
            conn.close()

            entry = find_lutris_osu_entry(lutris_data_dir=lutris_dir, lutris_binary="/usr/bin/lutris")
            self.assertIsInstance(entry, LutrisOsuEntry)
            assert entry is not None
            self.assertEqual(entry.game_id, 1)
            self.assertEqual(entry.slug, "osu")
            self.assertEqual(entry.runner, "linux")
            self.assertEqual(entry.launch_cmd, ["/usr/bin/lutris", "lutris:rungameid/1"])
            self.assertEqual(entry.exe_path, str(fake_exe))

            daemon = self._make_daemon(td)
            svc = OsuWidgetService(
                daemon,
                cache_db_path=Path(td) / "osu_cache.db",
                use_headless_audio=True,
            )
            try:
                # 1. When osu! is NOT running -> launch via Lutris + schedule IPC beatmap handoff
                with (
                    mock.patch(
                        "widgets.w03_osu_profile.service.find_lutris_osu_entry",
                        return_value=entry,
                    ),
                    mock.patch(
                        "widgets.w03_osu_profile.service.is_osu_running",
                        return_value=False,
                    ),
                    mock.patch("widgets.w03_osu_profile.service.subprocess.Popen") as popen_mock,
                    mock.patch.object(svc, "_schedule_lutris_uri_handoff") as handoff_mock,
                ):
                    ok = svc.launch_beatmap_in_lazer(55501, 22201)
                    self.assertTrue(ok)
                    popen_mock.assert_called_once()
                    self.assertEqual(
                        popen_mock.call_args[0][0],
                        ["/usr/bin/lutris", "lutris:rungameid/1"],
                    )
                    handoff_mock.assert_called_once_with([str(fake_exe)], "osu://b/55501")

                # 2. When osu! IS already running -> send osu:// URI directly to existing instance
                with (
                    mock.patch(
                        "widgets.w03_osu_profile.service.find_lutris_osu_entry",
                        return_value=entry,
                    ),
                    mock.patch(
                        "widgets.w03_osu_profile.service.is_osu_running",
                        return_value=True,
                    ),
                    mock.patch("widgets.w03_osu_profile.service.subprocess.Popen") as popen_mock,
                ):
                    ok = svc.launch_beatmap_in_lazer(77702, 33302)
                    self.assertTrue(ok)
                    popen_mock.assert_called_once()
                    self.assertEqual(
                        popen_mock.call_args[0][0],
                        [str(fake_exe), "osu://b/77702"],
                    )
            finally:
                svc.preview_player.close()
                svc.osu_client.close()
                svc.skills_scraper.close()


if __name__ == "__main__":
    unittest.main()
