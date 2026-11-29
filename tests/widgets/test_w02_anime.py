"""Unit and integration tests for Widget 02 (Anime Planning of Today)."""
from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import tempfile
import time
import unittest
from pathlib import Path

from aiohttp import web
from aiohttp.test_utils import TestServer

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
from widgets.w02_anime_planning import register_widget
from widgets.w02_anime_planning.anilist_client import AniListClient
from widgets.w02_anime_planning.stream_probe import (
    AnimeStreamProbe,
    SiteProfile,
    detect_html_language,
    lang_labels_for_site,
    slugify_anime_title,
)
from widgets.w02_anime_planning.mal_client import MalClient
from widgets.w02_anime_planning.service import AnimeWidgetService, merge_anime_entries


class TestWidget02Anime(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QGuiApplication.instance() or QGuiApplication([])

    def _make_daemon(self, tmpdir: str, config_extra: dict | None = None) -> CoreDaemon:
        cfg_path = Path(tmpdir) / "config.json"
        cfg = {
            "schedules": {},
            "anime_site_base_url": "",
            "ai_companion": {},
        }
        if config_extra:
            cfg.update(config_extra)
        cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
        daemon = CoreDaemon(
            socket_path=Path(tmpdir) / "daemon.sock",
            config_path=cfg_path,
        )
        daemon.secrets_vault = SecretsVault(backend=InMemorySecretBackend())
        return daemon

    async def test_core_daemon_discovers_w02_plugin(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            daemon = self._make_daemon(td)
            plugins = daemon.discover_plugins()
            by_id = {p.widget_id: p for p in plugins}
            self.assertIn("02_anime_planning", by_id)

            plugin = by_id["02_anime_planning"]
            self.assertEqual(plugin.anchor, "top_left")
            self.assertEqual(plugin.slot_group, "top_left_mutex")
            self.assertEqual(plugin.default_keybind, "Meta+F2")
            self.assertEqual(plugin.expanded_size, (540, 280))
            self.assertEqual(plugin.compact_size, (466, 150))
            self.assertEqual(plugin.surface_size, (896, 280))
            self.assertTrue(plugin.qml_entry.exists())

            direct = register_widget(daemon)
            self.assertEqual(direct.widget_id, plugin.widget_id)

    async def test_missing_kwallet_token_sets_setup_required_gracefully(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            daemon = self._make_daemon(td)
            svc = AnimeWidgetService(daemon, db_path=Path(td) / "anime_cache.db")
            await svc.start()
            try:
                self.assertEqual(svc.mal_client.status, "SETUP_REQUIRED")
                self.assertTrue(svc.bridge.setupRequired)
                self.assertEqual(svc.bridge.accountStatus, "SETUP_REQUIRED")
                self.assertEqual(svc.bridge.airingTodayCount, 0)
                pager = daemon.slot_mutex.get_pager_state()
                slot_02 = next(s for s in pager["slots"] if s["widget_id"] == "02_anime_planning")
                self.assertEqual(slot_02["badge_count"], 0)
            finally:
                await svc.stop()

    async def test_mal_client_id_without_username_sets_username_required(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            daemon = self._make_daemon(td)
            await daemon.secrets_vault.set_secret(
                "mal", "client_id", "7c69b2c5514e7338611e0d68a96a33af"
            )
            svc = AnimeWidgetService(daemon, db_path=Path(td) / "anime_cache.db")
            await svc.start()
            try:
                self.assertEqual(svc.mal_client.status, "USERNAME_REQUIRED")
                self.assertEqual(svc.bridge.accountStatus, "USERNAME_REQUIRED")
                self.assertTrue(svc.bridge.setupRequired)
                self.assertIn("Settings -> Accounts -> MyAnimeList", svc.bridge.statusMessage)
            finally:
                await svc.stop()

    async def test_mal_client_id_only_public_watchlist_and_read_only_increment(self) -> None:
        seen_requests: list[dict] = []

        async def public_list_handler(request: web.Request) -> web.Response:
            seen_requests.append(
                {
                    "user": request.match_info["username"],
                    "status": request.query.get("status"),
                    "limit": request.query.get("limit"),
                    "client_id": request.headers.get("X-MAL-CLIENT-ID"),
                    "auth": request.headers.get("Authorization"),
                }
            )
            if request.headers.get("X-MAL-CLIENT-ID") != "7c69b2c5514e7338611e0d68a96a33af":
                return web.json_response({"error": "forbidden"}, status=403)
            if request.query.get("status") == "watching":
                return web.json_response(
                    {
                        "data": [
                            {
                                "node": {
                                    "id": 52991,
                                    "title": "Frieren",
                                    "num_episodes": 28,
                                    "mean": 9.1,
                                },
                                "list_status": {"status": "watching", "num_episodes_watched": 4},
                            }
                        ],
                        "paging": {},
                    }
                )
            if request.query.get("status") == "plan_to_watch":
                return web.json_response(
                    {
                        "data": [
                            {
                                "node": {
                                    "id": 51009,
                                    "title": "JJK S2",
                                    "num_episodes": 23,
                                    "mean": 8.8,
                                },
                                "list_status": {"status": "plan_to_watch", "num_episodes_watched": 0},
                            }
                        ],
                        "paging": {},
                    }
                )
            return web.json_response({"data": [], "paging": {}})

        async def anilist_empty(_request: web.Request) -> web.Response:
            return web.json_response({"data": {"Page": {"media": []}}})

        app = web.Application()
        app.router.add_get("/v2/users/{username}/animelist", public_list_handler)
        app.router.add_post("/graphql", anilist_empty)

        async with TestServer(app) as server:
            base = str(server.make_url("")).rstrip("/")
            with tempfile.TemporaryDirectory() as td:
                daemon = self._make_daemon(
                    td,
                    {
                        "anime_site_base_url": base,
                        "mal": {
                            "client_id": "7c69b2c5514e7338611e0d68a96a33af",
                            "username": "otaku_tester",
                        },
                    },
                )
                mal_client = MalClient(
                    secrets_vault=daemon.secrets_vault,
                    api_base=f"{base}/v2",
                    config_getter=lambda: daemon.config,
                )
                svc = AnimeWidgetService(
                    daemon,
                    db_path=Path(td) / "anime_cache.db",
                    mal_client=mal_client,
                    anilist_client=AniListClient(endpoint=f"{base}/graphql"),
                    probe=AnimeStreamProbe(base_url=base, db_path=Path(td) / "anime_cache.db"),
                )
                toasts: list[tuple[str, str, int]] = []
                svc.bridge.toastRequested.connect(lambda t, b, u: toasts.append((t, b, u)))
                await svc.start()
                try:
                    self.assertEqual(svc.mal_client.status, "READY")
                    self.assertTrue(svc.mal_client.read_only)
                    self.assertFalse(svc.bridge.setupRequired)
                    self.assertTrue(svc.bridge.readOnly)
                    self.assertEqual(len(svc.bridge.animeItems), 2)
                    self.assertEqual([r["status"] for r in seen_requests], ["watching", "plan_to_watch"])
                    for r in seen_requests:
                        self.assertEqual(r["user"], "otaku_tester")
                        self.assertEqual(r["limit"], "100")
                        self.assertIsNone(r["auth"])

                    res = await svc.increment_episode(52991)
                    self.assertTrue(res["ok"])
                    self.assertTrue(res["read_only"])
                    self.assertFalse(res["synced"])
                    self.assertEqual(res["num_episodes_watched"], 5)
                    frieren = next(i for i in svc.bridge.animeItems if i["mal_id"] == 52991)
                    self.assertEqual(frieren["episode_progress_text"], "EPISODE 05 / 28")
                    self.assertEqual(len(toasts), 1)
                    self.assertIn("OAuth", toasts[0][1])
                finally:
                    await svc.stop()

    async def test_mal_anilist_merge_and_plus_one_episode_update(self) -> None:
        now = time.time()
        airing_today_ts = int(now + 7200)  # 2 hours from now (same local day unless late night)
        # Ensure airing_today_ts stays on today's local date even near 23:00
        from datetime import datetime
        today_dt = datetime.fromtimestamp(now).replace(hour=23, minute=55, second=0, microsecond=0)
        if int(today_dt.timestamp()) <= int(now):
            airing_today_ts = int(now + 60)
        else:
            airing_today_ts = int(today_dt.timestamp())
        airing_later_ts = int(now + 3 * 86400)

        patch_calls: list[dict] = []

        async def mal_list_handler(request: web.Request) -> web.Response:
            auth = request.headers.get("Authorization", "")
            if auth != "Bearer test-mal-token":
                return web.json_response({"error": "unauthorized"}, status=401)
            return web.json_response(
                {
                    "data": [
                        {
                            "node": {
                                "id": 52991,
                                "title": "Frieren: Beyond Journey's End",
                                "num_episodes": 28,
                                "mean": 9.1,
                                "broadcast": {"day_of_the_week": "friday", "start_time": "23:00"},
                                "main_picture": {"large": "https://cdn.example/frieren_mal.jpg"},
                            },
                            "list_status": {
                                "status": "watching",
                                "num_episodes_watched": 14,
                                "score": 10,
                            },
                        },
                        {
                            "node": {
                                "id": 51009,
                                "title": "Jujutsu Kaisen Season 2",
                                "num_episodes": 23,
                                "mean": 8.8,
                                "broadcast": {"day_of_the_week": "thursday", "start_time": "23:56"},
                            },
                            "list_status": {
                                "status": "plan_to_watch",
                                "num_episodes_watched": 0,
                                "score": 0,
                            },
                        },
                    ],
                    "paging": {},
                }
            )

        async def mal_patch_handler(request: web.Request) -> web.Response:
            mal_id = int(request.match_info["mal_id"])
            post = await request.post()
            patch_calls.append({"mal_id": mal_id, "data": dict(post)})
            return web.json_response(
                {
                    "status": post.get("status", "watching"),
                    "num_episodes_watched": int(post.get("num_watched_episodes", 1)),
                }
            )

        async def anilist_handler(request: web.Request) -> web.Response:
            body = await request.json()
            mal_ids = body["variables"]["malIds"]
            self.assertEqual(sorted(mal_ids), [51009, 52991])
            return web.json_response(
                {
                    "data": {
                        "Page": {
                            "media": [
                                {
                                    "id": 154587,
                                    "idMal": 52991,
                                    "episodes": 28,
                                    "averageScore": 91,
                                    "description": "<p>An elf mage travels northward.</p>",
                                    "title": {"romaji": "Sousou no Frieren", "english": "Frieren"},
                                    "coverImage": {"extraLarge": "https://cdn.example/frieren_al.jpg"},
                                    "studios": {"nodes": [{"name": "Madhouse"}]},
                                    "nextAiringEpisode": {
                                        "airingAt": airing_today_ts,
                                        "timeUntilAiring": airing_today_ts - int(now),
                                        "episode": 15,
                                    },
                                },
                                {
                                    "id": 145064,
                                    "idMal": 51009,
                                    "episodes": 23,
                                    "averageScore": 88,
                                    "description": "Shibuya Incident arc.",
                                    "title": {"romaji": "Jujutsu Kaisen 2nd Season", "english": "JJK S2"},
                                    "coverImage": {"large": "https://cdn.example/jjk_al.jpg"},
                                    "studios": {"nodes": [{"name": "MAPPA"}]},
                                    "nextAiringEpisode": {
                                        "airingAt": airing_later_ts,
                                        "timeUntilAiring": airing_later_ts - int(now),
                                        "episode": 10,
                                    },
                                },
                            ]
                        }
                    }
                }
            )

        async def site_home(_request: web.Request) -> web.Response:
            return web.Response(
                text='<html lang="fr"><body>Accueil Catalogue Planning Derniers ajouts VOSTFR VF <a href="/catalogue/frieren/">Frieren</a></body></html>',
                status=200,
            )

        async def catalogue_ok(_request: web.Request) -> web.Response:
            return web.Response(text="<html>OK</html>", status=200)

        app = web.Application()
        app.router.add_get("/", site_home)
        app.router.add_get("/v2/users/@me/animelist", mal_list_handler)
        app.router.add_patch("/v2/anime/{mal_id}/my_list_status", mal_patch_handler)
        app.router.add_post("/graphql", anilist_handler)
        app.router.add_get("/catalogue/{tail:.*}", catalogue_ok)

        async with TestServer(app) as server:
            base = str(server.make_url("")).rstrip("/")
            with tempfile.TemporaryDirectory() as td:
                daemon = self._make_daemon(td, {"anime_site_base_url": base})
                mal_client = MalClient(
                    secrets_vault=daemon.secrets_vault,
                    api_base=f"{base}/v2",
                )
                await mal_client.save_tokens("test-mal-token", "test-refresh", client_id="cid")
                al_client = AniListClient(endpoint=f"{base}/graphql")
                probe = AnimeStreamProbe(
                    base_url=base,
                    db_path=Path(td) / "anime_cache.db",
                    clock=lambda: now,
                )
                svc = AnimeWidgetService(
                    daemon,
                    mal_client=mal_client,
                    anilist_client=al_client,
                    probe=probe,
                    clock=lambda: now,
                )
                await svc.start()
                try:
                    self.assertFalse(svc.bridge.setupRequired)
                    self.assertEqual(svc.bridge.accountStatus, "READY")
                    self.assertEqual(len(svc.bridge.animeItems), 2)
                    self.assertEqual(svc.bridge.airingTodayCount, 1)

                    pager = daemon.slot_mutex.get_pager_state()
                    slot_02 = next(s for s in pager["slots"] if s["widget_id"] == "02_anime_planning")
                    self.assertEqual(slot_02["badge_count"], 1)

                    first = svc.bridge.animeItems[0]
                    self.assertEqual(first["mal_id"], 52991)
                    self.assertTrue(first["is_airing_today"])
                    self.assertEqual(first["cover_url"], "https://cdn.example/frieren_al.jpg")
                    self.assertEqual(first["studio"], "Madhouse")
                    self.assertEqual(first["synopsis"], "An elf mage travels northward.")
                    self.assertEqual(first["next_airing_episode"], 15)
                    self.assertEqual(first["episode_progress_text"], "EPISODE 14 / 28")

                    # +1 episode update on Frieren (watching)
                    res1 = await svc.increment_episode(52991)
                    self.assertTrue(res1["ok"])
                    self.assertEqual(res1["num_episodes_watched"], 15)
                    self.assertEqual(svc.bridge.animeItems[0]["episode_progress_text"], "EPISODE 15 / 28")

                    # +1 episode update on JJK S2 (plan_to_watch -> auto-promotes to watching)
                    res2 = await svc.increment_episode(51009)
                    self.assertTrue(res2["ok"])
                    self.assertEqual(res2["status"], "watching")
                    self.assertEqual(res2["num_episodes_watched"], 1)
                    self.assertEqual(len(patch_calls), 2)
                finally:
                    await svc.stop()

    async def test_finished_old_anime_excluded_from_airing_schedule(self) -> None:
        from datetime import datetime

        now = time.time()
        today_weekday = datetime.fromtimestamp(now).strftime("%A").lower()

        async def mal_list_handler(_request: web.Request) -> web.Response:
            return web.json_response(
                {
                    "data": [
                        {
                            "node": {
                                "id": 6547,
                                "title": "Angel Beats!",
                                "status": "finished_airing",
                                "num_episodes": 13,
                                "mean": 8.06,
                                "start_season": {"year": 2010, "season": "spring"},
                                "broadcast": {"day_of_the_week": today_weekday, "start_time": "02:00"},
                            },
                            "list_status": {"status": "watching", "num_episodes_watched": 5},
                        },
                        {
                            "node": {
                                "id": 52991,
                                "title": "Current Seasonal Show",
                                "status": "currently_airing",
                                "num_episodes": 12,
                                "mean": 8.7,
                                "start_season": {"year": datetime.fromtimestamp(now).year, "season": "fall"},
                                "broadcast": {"day_of_the_week": today_weekday, "start_time": "23:00"},
                            },
                            "list_status": {"status": "watching", "num_episodes_watched": 4},
                        },
                    ],
                    "paging": {},
                }
            )

        async def anilist_handler(_request: web.Request) -> web.Response:
            return web.json_response(
                {
                    "data": {
                        "Page": {
                            "media": [
                                {
                                    "id": 6547,
                                    "idMal": 6547,
                                    "status": "FINISHED",
                                    "season": "SPRING",
                                    "seasonYear": 2010,
                                    "episodes": 13,
                                    "averageScore": 80,
                                    "title": {"romaji": "Angel Beats!", "english": "Angel Beats!"},
                                    "coverImage": {"large": ""},
                                    "studios": {"nodes": [{"name": "P.A. Works"}]},
                                    "nextAiringEpisode": None,
                                },
                                {
                                    "id": 99999,
                                    "idMal": 52991,
                                    "status": "RELEASING",
                                    "season": "FALL",
                                    "seasonYear": datetime.fromtimestamp(now).year,
                                    "episodes": 12,
                                    "averageScore": 87,
                                    "title": {"romaji": "Current Seasonal Show", "english": "Current Seasonal Show"},
                                    "coverImage": {"large": ""},
                                    "studios": {"nodes": [{"name": "Studio"}]},
                                    "nextAiringEpisode": None,
                                },
                            ]
                        }
                    }
                }
            )

        app = web.Application()
        app.router.add_get("/v2/users/@me/animelist", mal_list_handler)
        app.router.add_post("/graphql", anilist_handler)

        async with TestServer(app) as server:
            base = str(server.make_url("")).rstrip("/")
            with tempfile.TemporaryDirectory() as td:
                daemon = self._make_daemon(td, {"anime_site_base_url": base})
                mal_client = MalClient(secrets_vault=daemon.secrets_vault, api_base=f"{base}/v2")
                await mal_client.save_tokens("test-mal-token", "test-refresh", client_id="cid")
                svc = AnimeWidgetService(
                    daemon,
                    db_path=Path(td) / "anime_cache.db",
                    mal_client=mal_client,
                    anilist_client=AniListClient(endpoint=f"{base}/graphql"),
                    probe=AnimeStreamProbe(base_url=base, db_path=Path(td) / "anime_cache.db"),
                    clock=lambda: now,
                )
                await svc.start()
                try:
                    self.assertEqual(svc.bridge.airingTodayCount, 1)
                    by_id = {item["mal_id"]: item for item in svc.bridge.animeItems}
                    self.assertFalse(by_id[6547]["is_currently_airing"])
                    self.assertFalse(by_id[6547]["is_airing_today"])
                    self.assertTrue(by_id[52991]["is_currently_airing"])
                    self.assertTrue(by_id[52991]["is_airing_today"])
                finally:
                    await svc.stop()

    async def test_catalogue_site_prioritizes_english_title_with_romaji_fallback(self) -> None:
        probed_paths: list[str] = []

        async def home_fr(_request: web.Request) -> web.Response:
            return web.Response(
                text='<html lang="fr"><body>Accueil Catalogue Planning Derniers ajouts VOSTFR VF <a href="/catalogue/frieren/">Frieren</a></body></html>',
                status=200,
            )

        async def catalogue_handler(request: web.Request) -> web.Response:
            probed_paths.append(request.path)
            if "/catalogue/the-apothecary-diaries/saison2/vostfr/" in request.path:
                return web.Response(text="<html>OK</html>", status=200)
            if "/catalogue/kusuriya-no-hitorigoto/saison2/vostfr/" in request.path:
                return web.Response(text="<html>Fallback</html>", status=200)
            return web.Response(status=404)

        app = web.Application()
        app.router.add_get("/", home_fr)
        app.router.add_get("/catalogue/{tail:.*}", catalogue_handler)

        async with TestServer(app) as server:
            base = str(server.make_url("")).rstrip("/")
            with tempfile.TemporaryDirectory() as td:
                probe = AnimeStreamProbe(base_url=base, db_path=Path(td) / "anime.db")
                try:
                    # English title probed first and succeeds directly on French catalogue site
                    res = await probe.resolve_anime(
                        58514,
                        "The Apothecary Diaries Season 2",
                        fallback_titles=["Kusuriya no Hitorigoto 2nd Season"],
                    )
                    self.assertEqual(res.site_lang, "fr")
                    self.assertEqual(res.slug, "the-apothecary-diaries")
                    self.assertEqual(res.season, 2)
                    self.assertTrue(res.original_available)
                    self.assertTrue(res.launch_url.endswith("/catalogue/the-apothecary-diaries/saison2/vostfr/"))

                    # If English slug returns 404, automatically falls back to next candidate
                    res2 = await probe.resolve_anime(
                        99999,
                        "Nonexistent English Title Season 2",
                        fallback_titles=["Kusuriya no Hitorigoto 2nd Season"],
                    )
                    self.assertEqual(res2.slug, "kusuriya-no-hitorigoto")
                    self.assertTrue(res2.original_available)
                finally:
                    await probe.close_async()

    async def test_universal_language_detection_fr_vs_en_and_generic_search_sites(self) -> None:
        # 1. Pure HTML language classifier
        fr_html = '<html lang="fr"><body>Accueil Catalogue Planning Rechercher les derniers episodes en VOSTFR et VF</body></html>'
        en_html = '<html lang="en"><body>Home Browse Schedule Search latest anime episodes in Sub and English Dub</body></html>'
        self.assertEqual(detect_html_language(fr_html), "fr")
        self.assertEqual(detect_html_language(en_html), "en")
        self.assertEqual(lang_labels_for_site("fr")["primary_label"], "VOSTFR")
        self.assertEqual(lang_labels_for_site("fr")["dub_label"], "VF")
        self.assertEqual(lang_labels_for_site("en")["primary_label"], "SUB")
        self.assertEqual(lang_labels_for_site("en")["dub_label"], "DUB")
        self.assertEqual(lang_labels_for_site("")["primary_label"], "")

        # 2. English generic site with HTML search form -> auto-detects EN (SUB/DUB) and direct anime link
        async def en_home(_request: web.Request) -> web.Response:
            return web.Response(
                text=(
                    '<html lang="en"><body><h1>Watch Latest Anime Online</h1>'
                    '<form action="/search"><input name="keyword" type="text"/></form>'
                    '<p>Browse trending ongoing shows in sub and dub.</p></body></html>'
                ),
                status=200,
            )

        async def en_search(request: web.Request) -> web.Response:
            kw = request.query.get("keyword", "")
            return web.Response(
                text=f'<html><body><a href="/watch/solo-leveling">Solo Leveling ({kw})</a></body></html>',
                status=200,
            )

        app = web.Application()
        app.router.add_get("/", en_home)
        app.router.add_get("/search", en_search)

        async with TestServer(app) as server:
            base = str(server.make_url("")).rstrip("/")
            with tempfile.TemporaryDirectory() as td:
                probe = AnimeStreamProbe(base_url=base, db_path=Path(td) / "en_site.db")
                try:
                    res = await probe.resolve_anime(52299, "Solo Leveling")
                    self.assertEqual(res.site_lang, "en")
                    self.assertEqual(res.site_mode, "search_form")
                    self.assertEqual(res.launch_url, f"{base}/watch/solo-leveling")
                    self.assertIn("keyword=Solo+Leveling+dub", res.dub_url)

                    # Switching to English DUB flips launch_url to dub route
                    probe.set_preferred_lang(52299, "dub")
                    res_dub = await probe.resolve_anime(52299, "Solo Leveling")
                    self.assertEqual(res_dub.preferred_lang, "dub")
                    self.assertIn("dub", res_dub.launch_url)
                    self.assertEqual(res_dub.to_dict()["preferred_lang_label"], "DUB")
                finally:
                    await probe.close_async()

        # 3. Empty base_url -> no language selector and graceful MAL fallback
        with tempfile.TemporaryDirectory() as td:
            empty_probe = AnimeStreamProbe(base_url="", db_path=Path(td) / "empty.db")
            try:
                res_empty = await empty_probe.resolve_anime(52991, "Frieren")
                self.assertEqual(res_empty.site_lang, "")
                self.assertEqual(res_empty.site_mode, "none")
                self.assertEqual(res_empty.launch_url, "https://myanimelist.net/anime/52991")
            finally:
                await empty_probe.close_async()

    async def test_catalogue_6h_cache_and_cloudflare_403_503_fallback(self) -> None:
        probe_hits: list[str] = []

        async def home_fr(_request: web.Request) -> web.Response:
            return web.Response(
                text='<html lang="fr"><body>Accueil Catalogue Planning VOSTFR VF <a href="/catalogue/test/">Test</a></body></html>',
                status=200,
            )

        async def cf_handler(request: web.Request) -> web.Response:
            probe_hits.append(request.path)
            if request.path.endswith("/vostfr/"):
                return web.Response(text="Just a moment...", status=403)
            if request.path.endswith("/vf/"):
                return web.Response(text="Service Unavailable", status=503)
            return web.Response(status=404)

        app = web.Application()
        app.router.add_get("/", home_fr)
        app.router.add_get("/catalogue/{tail:.*}", cf_handler)

        slug, season = slugify_anime_title("Jujutsu Kaisen Season 2")
        self.assertEqual((slug, season), ("jujutsu-kaisen", 2))

        fake_time = [1_700_000_000.0]

        async with TestServer(app) as server:
            base = str(server.make_url("")).rstrip("/")
            with tempfile.TemporaryDirectory() as td:
                db_path = Path(td) / "anime_cache.db"
                probe = AnimeStreamProbe(
                    base_url=base,
                    db_path=db_path,
                    clock=lambda: fake_time[0],
                )
                try:
                    res1 = await probe.resolve_anime(51009, "Jujutsu Kaisen Season 2")
                    self.assertTrue(res1.cloudflare_fallback)
                    self.assertEqual(res1.original_status, 403)
                    self.assertEqual(res1.dub_status, 503)
                    self.assertEqual(
                        res1.launch_url,
                        f"{base}/catalogue/jujutsu-kaisen/saison2/vostfr/",
                    )
                    self.assertFalse(res1.cached)
                    self.assertEqual(len(probe_hits), 2)

                    # Within 6h TTL -> served strictly from SQLite cache (0 new HTTP hits)
                    fake_time[0] += 3600.0  # +1 hour
                    res2 = await probe.resolve_anime(51009, "Jujutsu Kaisen Season 2")
                    self.assertTrue(res2.cached)
                    self.assertTrue(res2.cloudflare_fallback)
                    self.assertEqual(len(probe_hits), 2)

                    # Save dub (VF) preference and reopen DB to verify persistence
                    probe.set_preferred_lang(51009, "vf")
                    await probe.close_async()

                    probe2 = AnimeStreamProbe(
                        base_url=base,
                        db_path=db_path,
                        clock=lambda: fake_time[0],
                    )
                    try:
                        res3 = await probe2.resolve_anime(51009, "Jujutsu Kaisen Season 2")
                        self.assertEqual(res3.preferred_lang, "dub")
                        self.assertEqual(
                            res3.launch_url,
                            f"{base}/catalogue/jujutsu-kaisen/saison2/vf/",
                        )
                        self.assertEqual(len(probe_hits), 2)

                        # Past 6h TTL -> re-probes server
                        fake_time[0] += 6 * 3600.0 + 10.0
                        res4 = await probe2.resolve_anime(51009, "Jujutsu Kaisen Season 2")
                        self.assertFalse(res4.cached)
                        self.assertEqual(len(probe_hits), 4)
                    finally:
                        await probe2.close_async()
                finally:
                    await probe.close_async()

    async def test_ipc_layout_cmd_slot_changed_and_watch_browser_launch(self) -> None:
        launched_cmds: list[list[str]] = []
        with tempfile.TemporaryDirectory() as td:
            daemon = self._make_daemon(td, {"anime_site_base_url": "https://anime-example.test/search?q={query}"})
            svc = AnimeWidgetService(
                daemon,
                db_path=Path(td) / "anime_cache.db",
                browser_launcher=lambda cmd: launched_cmds.append(cmd),
            )
            await svc.start()
            try:
                await daemon.ipc_bus.push_layout_cmd("02_anime_planning", mode="mini_tucked")
                self.assertTrue(svc.bridge.isCompact)

                await daemon.ipc_bus.push_layout_cmd("02_anime_planning", mode="expanded")
                self.assertFalse(svc.bridge.isCompact)

                await daemon.slot_mutex.activate("03_osu_profile", reason="manual")
                active_ids = [s["widget_id"] for s in svc.bridge.pagerSlots if s.get("active")]
                self.assertEqual(active_ids, ["03_osu_profile"])

                # Watch fallback when called with resolved probe entry (template URL)
                res = await svc.probe.resolve_anime(1, "Solo Leveling")
                svc._probe_map[1] = res
                svc._merged_items = [
                    {"mal_id": 1, "launch_url": res.launch_url},
                ]
                watch_res = await svc.watch_anime(1)
                self.assertTrue(watch_res["ok"])
                self.assertEqual(
                    launched_cmds,
                    [["xdg-open", "https://anime-example.test/search?q=Solo+Leveling"]],
                )
            finally:
                await svc.stop()

    def test_qml_compiles_with_zero_errors_and_zero_unicode_glyphs(self) -> None:
        widget_dir = AppPaths.SRC_DIR / "widgets" / "w02_anime_planning"
        qml_path = widget_dir / "AnimeWidget.qml"
        qml_text = qml_path.read_text(encoding="utf-8")

        # Strict Zero Unicode Icon Glyphs / ASCII-only check across w02 files
        for fpath in widget_dir.iterdir():
            if fpath.suffix in (".qml", ".py"):
                content = fpath.read_text(encoding="utf-8")
                non_ascii = [ch for ch in content if ord(ch) > 127]
                self.assertEqual(
                    non_ascii,
                    [],
                    f"Non-ASCII / Unicode glyph characters found in {fpath.name}: {non_ascii}",
                )

        # Verify hover-expand W2 mitosis structures match OsuWidget pattern
        self.assertIn("HoverHandler", qml_text)
        self.assertIn("_pinnedW2", qml_text)
        self.assertIn("hoverCloseTimer", qml_text)
        self.assertIn("interval: 220", qml_text)
        self.assertIn("updateHoverMitosis()", qml_text)

        # Verify every SvgIcon name referenced in AnimeWidget.qml exists in assets/icons/
        icon_names = re.findall(
            r'name:\s*(?:[a-zA-Z0-9_.]+\s*\?\s*"([a-z0-9_]+)"\s*:\s*"([a-z0-9_]+)"|"([a-z0-9_]+)")',
            qml_text,
        )
        flat_names = {n for tup in icon_names for n in tup if n}
        expected_icons = {
            "play",
            "plus",
            "external_link",
            "refresh",
            "clock_schedule",
            "star",
            "close",
            "chevron_right",
            "check",
            "lock_vault",
        }
        self.assertTrue(expected_icons.issubset(flat_names), f"Missing expected icons: {expected_icons - flat_names}")
        for icon in flat_names:
            self.assertTrue(
                (AppPaths.ICONS_DIR / f"{icon}.svg").exists(),
                f"Missing SVG icon file: {icon}.svg",
            )

        with tempfile.TemporaryDirectory() as td:
            daemon = self._make_daemon(td)
            svc = AnimeWidgetService(daemon, db_path=Path(td) / "anime_cache.db")

            engine = QQmlEngine()
            engine.addImportPath(str(AppPaths.UI_DIR))
            engine.addImageProvider("wallpaper", WallpaperProvider())
            ctx = engine.rootContext()
            ctx.setContextProperty("AppPaths", AppPathsContext())
            ctx.setContextProperty("ThemeTokens", ThemeTokens())
            ctx.setContextProperty("WidgetId", "02_anime_planning")
            for k, v in svc.get_qml_context_objects().items():
                ctx.setContextProperty(k, v)

            comp = QQmlComponent(engine, QUrl.fromLocalFile(str(qml_path)))
            errors = [e.toString() for e in comp.errors()]
            self.assertEqual(errors, [], f"QML compilation errors: {errors}")
            obj = comp.create()
            self.assertIsNotNone(obj, "Failed to instantiate AnimeWidget.qml")
            self.assertEqual(obj.property("width"), 896)
            self.assertEqual(obj.property("height"), 280)

            # Populate snapshot and verify W1 / W1c / W2 states
            svc.bridge.apply_snapshot(
                setup_required=False,
                account_status="READY",
                status_message="",
                airing_today_count=1,
                watching_count=1,
                is_refreshing=False,
                anime_items=[
                    {
                        "mal_id": 52991,
                        "title": "Frieren",
                        "cover_url": "",
                        "status_label": "MAL: WATCHING",
                        "episode_progress_text": "EPISODE 14 / 28",
                        "progress_ratio": 0.5,
                        "score_text": "9.1",
                        "studio": "Madhouse",
                        "synopsis": "Mage journey.",
                        "broadcast_day": "friday",
                        "airing_time_local": "23:00",
                        "countdown_text": "2h 10m",
                        "is_airing_today": True,
                        "has_stream_site": True,
                        "site_lang": "en",
                        "lang_primary_label": "SUB",
                        "lang_dub_label": "DUB",
                        "preferred_lang": "original",
                        "preferred_lang_label": "SUB",
                        "original_available": True,
                        "dub_available": True,
                        "launch_url": "https://anime-example.test/watch/frieren",
                        "num_episodes_watched": 14,
                    }
                ],
                pager_slots=daemon.slot_mutex.get_pager_state()["slots"],
            )

            self.assertFalse(obj.property("setupRequired"))
            self.assertEqual(obj.property("airingTodayCount"), 1)

            svc.bridge.setMitosisOpen(True)
            self.assertTrue(obj.property("mitosisOpen"))

            svc.bridge.selectDay("friday")
            self.assertEqual(obj.property("selectedDay"), "friday")

            svc.bridge.setCompact(True)
            self.assertTrue(obj.property("isCompact"))
            self.assertFalse(obj.property("mitosisOpen"))

            obj.deleteLater()
            svc.probe.close()


if __name__ == "__main__":
    unittest.main()
