"""Comprehensive verification tests for the 7 user-requested fixes & upgrades."""
from __future__ import annotations

import asyncio
import json
import os
import tempfile
import time
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import aiohttp
import pytest
from PySide6.QtCore import QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlComponent, QQmlEngine

from ai_companion.avatar_bridge import AvatarBridge
from ai_companion.bus import AIBus, UserInputEvent
from ai_companion.voice_pipeline import VoicePipeline
from core.daemon.daemon import CoreDaemon
from core.paths import AppPaths
from widgets.w02_anime_planning.anilist_client import AniListMediaInfo
from widgets.w02_anime_planning.stream_probe import (
    AnimeStreamProbe,
    ProbeEntry,
    SiteProfile,
    build_catalogue_url,
    extract_catalogue_candidates_from_html,
    score_catalogue_candidate,
)
from widgets.w02_anime_planning.mal_client import MalAnimeEntry
from widgets.w02_anime_planning.service import (
    POST_AIRING_HOLD_SECONDS,
    AnimeWidgetService,
    merge_anime_entries,
)
from widgets.w03_osu_profile.osu_client import (
    OsuAccountBundle,
    OsuPlayItem,
    OsuProfileStats,
    compute_mod_adjusted_attributes,
    estimate_max_pp_from_attributes,
    parse_osu_score_item,
)
from widgets.w03_osu_profile.service import OsuWidgetService
from widgets.w04_steam_library.service import SteamWidgetService
from widgets.w04_steam_library.steam_store import SteamStoreClient, StoreRelease
from widgets.w06_music_player.browser_bridge import BrowserBridgeServer, BrowserMediaState
from widgets.w06_music_player.cava_bridge import CavaBridge, build_cava_config
from widgets.w06_music_player.service import MusicPlayerService
from widgets.w08_mailbox_notifications.service import MailboxWidgetService


def _ensure_qt_app() -> QGuiApplication:
    app = QGuiApplication.instance()
    if app is None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        app = QGuiApplication([])
    return app  # type: ignore[return-value]


def _make_daemon(tmp_path: Path) -> CoreDaemon:
    return CoreDaemon(
        config_path=tmp_path / "config.json",
        socket_path=tmp_path / "daemon.sock",
    )


# ---------------------------------------------------------------------------
# 1. PipeWire Audio Saturation: CavaBridge concurrency lock & PipeWire config
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cava_bridge_concurrency_lock_spawns_only_one_process() -> None:
    cfg = build_cava_config()
    assert "method = pipewire" in cfg
    assert "source = auto" in cfg
    assert "sleep_timer = 2" in cfg

    spawn_count = 0

    class _FakeStdout:
        async def readline(self) -> bytes:
            await asyncio.sleep(60.0)
            return b""

    class _FakeProc:
        returncode = None
        stdout = _FakeStdout()

        def terminate(self) -> None:
            self.returncode = 0

        def kill(self) -> None:
            self.returncode = -9

        async def wait(self) -> int:
            self.returncode = 0
            return 0

    async def _fake_create_subprocess(*_args: Any, **_kwargs: Any) -> _FakeProc:
        nonlocal spawn_count
        await asyncio.sleep(0.03)  # Simulate async subprocess creation race window
        spawn_count += 1
        return _FakeProc()

    bridge = CavaBridge(cava_bin="cava")
    with (
        patch.object(bridge, "_resolve_binary", return_value="/usr/bin/cava"),
        patch("asyncio.create_subprocess_exec", side_effect=_fake_create_subprocess),
    ):
        await asyncio.gather(*[bridge.set_playback_active(True) for _ in range(10)])
        assert spawn_count == 1
        assert bridge.is_running
        await bridge.stop()
        assert not bridge.is_running


# ---------------------------------------------------------------------------
# 2. AI STT + Voice Transcript Chat Bubbles
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_voice_pipeline_mic_toggle_and_avatar_voice_bubble() -> None:
    _ensure_qt_app()
    bus = AIBus()
    vp = VoicePipeline(bus=bus, enable_live_mic=False)
    await vp.start()
    try:
        assert not vp.is_mic_active
        assert await vp.set_mic_active(True) is True
        assert vp.is_mic_active is True
        assert await vp.set_mic_active(False) is False
        assert vp.is_mic_active is False
    finally:
        await vp.stop()

    avatar = AvatarBridge(bus=bus)
    try:
        await bus.publish(UserInputEvent(text="Salut test vocal", source="voice"))
        history = avatar.chatMessages
        assert any(
            item.get("role") == "user" and "Salut test vocal" in str(item.get("text"))
            for item in history
        )
    finally:
        avatar.detach_bus()


# ---------------------------------------------------------------------------
# 3. Media Widget Volume Sync + Echo Cooldown
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_media_widget_volume_echo_cooldown_and_sync(tmp_path: Path) -> None:
    _ensure_qt_app()
    daemon = _make_daemon(tmp_path)
    svc = MusicPlayerService(
        daemon=daemon,
        lyrics_cache_path=tmp_path / "lyrics.db",
        art_cache_dir=tmp_path / "art",
        enable_browser_bridge=False,
    )
    svc.mpris.set_volume = AsyncMock(return_value=True)
    svc.mpris.state.player_bus_name = "org.mpris.MediaPlayer2.spotify"
    svc.mpris.state.volume = 0.20

    res = await svc.handle_action("set_volume", {"volume": 0.72})
    assert res["ok"] is True
    assert abs(svc.user_volume - 0.72) < 1e-6

    # Immediate stale echo from MPRIS within cooldown should NOT snap volume back
    svc.mpris.state.volume = 0.20
    await svc._on_mpris_state(svc.mpris.state)
    assert abs(svc.user_volume - 0.72) < 1e-6

    # Once cooldown expires, external player volume change syncs 1:1
    svc._last_local_volume_set_ts = time.monotonic() - 2.0
    svc.mpris.state.volume = 0.45
    await svc._on_mpris_state(svc.mpris.state)
    assert abs(svc.user_volume - 0.45) < 1e-6


# ---------------------------------------------------------------------------
# 4. osu! Score Link Fix + Bathbot Mod-Adjusted Stats
# ---------------------------------------------------------------------------


def test_osu_score_urls_and_mod_adjusted_attributes(tmp_path: Path) -> None:
    _ensure_qt_app()
    modern_raw = {
        "id": 9988776655,
        "ruleset_id": 0,
        "total_score": 1234567,
        "accuracy": 0.985,
        "max_combo": 512,
        "pp": 412.5,
        "rank": "S",
        "mods": [{"acronym": "HD"}, {"acronym": "DT"}],
        "statistics": {"great": 500, "ok": 10, "meh": 2, "miss": 0},
        "beatmap": {
            "id": 222222,
            "difficulty_rating": 6.4,
            "cs": 4.0,
            "ar": 9.0,
            "accuracy": 8.0,
            "drain": 5.0,
            "bpm": 180.0,
            "max_combo": 520,
            "hit_length": 150,
            "version": "Insane",
        },
        "beatmapset": {
            "id": 111111,
            "title": "Test Song",
            "artist": "Test Artist",
            "creator": "Mapper",
            "covers": {"list@2x": "https://assets.ppy.sh/beatmaps/111111/covers/list@2x.jpg"},
        },
        "user": {"username": "Rebta", "country_code": "FR"},
    }
    modern_play = parse_osu_score_item(modern_raw)
    assert modern_play.score_url == "https://osu.ppy.sh/scores/9988776655"
    assert modern_play.bpm == 270.0
    assert modern_play.ar > 10.2
    assert modern_play.od > 9.5
    assert modern_play.beatmap_max_combo == 520
    assert modern_play.player_username == "Rebta"

    legacy_raw = {
        "id": 4455667788,
        "score": 987654,
        "accuracy": 0.97,
        "max_combo": 300,
        "pp": 210.0,
        "rank": "A",
        "mods": ["HR"],
        "statistics": {"count_300": 300, "count_100": 8, "count_50": 1, "count_miss": 2},
        "beatmap": {"id": 333333, "cs": 4.0, "ar": 9.0, "accuracy": 8.0, "drain": 6.0, "bpm": 200.0},
        "beatmapset": {"id": 222222, "title": "Legacy Map"},
    }
    legacy_play = parse_osu_score_item(legacy_raw)
    assert legacy_play.score_url == "https://osu.ppy.sh/scores/osu/4455667788"
    assert legacy_play.cs == 5.2
    assert legacy_play.ar == 10.0
    assert legacy_play.od == 10.0

    dt_attrs = compute_mod_adjusted_attributes(cs=4.0, ar=9.0, od=8.0, hp=5.0, bpm=180.0, mods=["DT"])
    assert dt_attrs["bpm"] == 270.0
    assert dt_attrs["ar"] > 10.3
    ht_attrs = compute_mod_adjusted_attributes(cs=4.0, ar=9.0, od=8.0, hp=5.0, bpm=180.0, mods=["HT"])
    assert ht_attrs["bpm"] == 135.0
    assert ht_attrs["ar"] < 8.0
    ez_attrs = compute_mod_adjusted_attributes(cs=4.0, ar=9.0, od=8.0, hp=5.0, bpm=180.0, mods=["EZ"])
    assert ez_attrs["cs"] == 2.0 and ez_attrs["ar"] == 4.5

    max_pp = estimate_max_pp_from_attributes(
        star_rating=7.2,
        aim_difficulty=3.5,
        speed_difficulty=3.2,
        overall_difficulty=9.8,
        approach_rate=10.3,
        total_objects=600,
        mods=["HD", "DT"],
    )
    assert max_pp > 200.0

    # Service exposes Bathbot stats switcher
    daemon = _make_daemon(tmp_path)
    osu_svc = OsuWidgetService(daemon=daemon, cache_db_path=tmp_path / "osu.db")
    bundle = OsuAccountBundle(
        status="READY",
        profile=OsuProfileStats(user_id=1, username="Rebta", pp=6500.0),
        top_plays=[modern_play],
        recent_plays=[modern_play, legacy_play],
        recent_chronological=[legacy_play, modern_play],
    )
    osu_svc.bridge.apply_bundle(bundle)
    assert osu_svc.bridge.statsPlayCount == 2
    assert osu_svc.bridge.selectedStatsPlay["score_id"] == 4455667788
    osu_svc.bridge.stepStatsPlay(1)
    assert osu_svc.bridge.selectedStatsPlay["score_id"] == 9988776655


# ---------------------------------------------------------------------------
# 5. Anime Applet: Smart Search Fallback + 1-Hour Post-Airing Hold + Peeks
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_anime_smart_fallback_and_post_airing_hold(tmp_path: Path) -> None:
    html_fragment = """
    <div class="card">
      <a href="https://anime-fr.test/catalogue/re-zero/">Re:Zero kara Hajimeru Isekai Seikatsu</a>
      <a href="/catalogue/other-show/">Some Other Show</a>
    </div>
    """
    cands = extract_catalogue_candidates_from_html(html_fragment)
    assert any(slug == "re-zero" for slug, _ in cands)
    assert score_catalogue_candidate("re-zero", "Re:Zero kara Hajimeru Isekai Seikatsu", ["Re:ZERO -Starting Life in Another World-"]) >= 0.52

    probe = AnimeStreamProbe(base_url="https://anime-fr.test", db_path=tmp_path / "anime.db")

    async def _fake_probe_route(
        slug: str, season: int = 1, lang: str = "original", site_lang: str = "fr", force_refresh: bool = False
    ) -> ProbeEntry:
        url = build_catalogue_url(probe.base_url, slug, season=season, lang=lang, site_lang=site_lang)
        ok = (slug == "re-zero" and season == 1 and lang == "original")
        return ProbeEntry(
            url=url,
            available=ok,
            http_status=200 if ok else 404,
            cloudflare_fallback=False,
        )

    fake_profile = SiteProfile(base_url="https://anime-fr.test", site_lang="fr", site_mode="catalogue")
    with (
        patch.object(probe, "detect_site_profile", new=AsyncMock(return_value=fake_profile)),
        patch.object(probe, "probe_catalogue_route", side_effect=_fake_probe_route),
        patch.object(probe, "search_catalogue_slug", new=AsyncMock(return_value="re-zero")) as mock_search,
    ):
        res = await probe.resolve_anime(
            mal_id=31240,
            title="Unpredictable Weird Title Season 3",
            fallback_titles=["Re:Zero kara Hajimeru Isekai Seikatsu"],
        )
        assert mock_search.await_count == 1
        assert res.original_available is True
        assert res.slug == "re-zero"
        assert probe.get_custom_slug(31240) == "re-zero"

    # 1-hour post-airing hold + prev/next peek properties
    now = time.time()
    mal_recent = MalAnimeEntry(
        mal_id=101,
        title="Just Aired Show",
        airing_status="currently_airing",
        num_episodes=12,
        num_episodes_watched=4,
    )
    mal_next = MalAnimeEntry(
        mal_id=102,
        title="Upcoming Next Show",
        airing_status="currently_airing",
        num_episodes=12,
        num_episodes_watched=3,
    )
    mal_old = MalAnimeEntry(
        mal_id=103,
        title="Aired Two Hours Ago",
        airing_status="currently_airing",
        num_episodes=12,
        num_episodes_watched=5,
    )
    al_map = {
        101: AniListMediaInfo(
            mal_id=101,
            anilist_id=1001,
            status="RELEASING",
            next_airing_episode=6,
            next_airing_at=int(now + 7 * 86400 - 1200),
            last_airing_episode=5,
            last_airing_at=int(now - 1200),  # 20m ago (within 1h hold!)
        ),
        102: AniListMediaInfo(
            mal_id=102,
            anilist_id=1002,
            status="RELEASING",
            next_airing_episode=4,
            next_airing_at=int(now + 1800),  # 30m from now
            last_airing_episode=3,
            last_airing_at=int(now - 7 * 86400 + 1800),
        ),
        103: AniListMediaInfo(
            mal_id=103,
            anilist_id=1003,
            status="RELEASING",
            next_airing_episode=7,
            next_airing_at=int(now + 7 * 86400 - 7200),
            last_airing_episode=6,
            last_airing_at=int(now - POST_AIRING_HOLD_SECONDS - 1800),  # 1.5h ago (expired hold)
        ),
    }

    merged = merge_anime_entries([mal_recent, mal_next, mal_old], al_map, {}, now=now)
    assert merged[0]["mal_id"] == 101
    assert merged[0]["recently_aired"] is True
    assert merged[0]["countdown_text"] == "Aired 20m ago"
    old_item = next(it for it in merged if it["mal_id"] == 103)
    assert old_item["recently_aired"] is False

    _ensure_qt_app()
    daemon = _make_daemon(tmp_path)
    anime_svc = AnimeWidgetService(daemon=daemon, db_path=tmp_path / "anime2.db")
    anime_svc.bridge.apply_snapshot(
        setup_required=False,
        account_status="READY",
        status_message="",
        airing_today_count=2,
        watching_count=3,
        is_refreshing=False,
        anime_items=merged,
        pager_slots=[],
    )
    assert anime_svc.bridge.previousAiringAnime["mal_id"] == 101
    assert anime_svc.bridge.nextAiringAnime["mal_id"] == 102


# ---------------------------------------------------------------------------
# 6. Steam Shop Newly Released Games
# ---------------------------------------------------------------------------


def test_steam_store_parses_new_releases_and_tab_filters(tmp_path: Path) -> None:
    _ensure_qt_app()
    raw = {
        "new_releases": {
            "items": [
                {"id": 9001, "name": "Brand New RPG", "final_price": 3999, "discount_percent": 0, "currency": "EUR"}
            ]
        },
        "coming_soon": {
            "items": [
                {"id": 9002, "name": "Upcoming Sci-Fi", "final_price": 0, "discount_percent": 0, "currency": "EUR"}
            ]
        },
    }
    parsed = SteamStoreClient._parse_featured_payload(raw)
    assert "9001" in parsed["new_release_ids"]
    assert "9002" in parsed["upcoming_ids"]

    by_id = {item["appid"]: item for item in parsed["items"]}
    assert by_id["9001"]["is_new_release"] is True
    assert by_id["9001"]["is_upcoming"] is False
    assert by_id["9002"]["is_upcoming"] is True

    daemon = _make_daemon(tmp_path)
    steam_svc = SteamWidgetService(daemon=daemon, cache_db_path=tmp_path / "steam.db")
    steam_svc.bridge.apply_releases(
        [
            StoreRelease(appid="9001", title="Brand New RPG", is_new_release=True).to_dict(),
            StoreRelease(appid="9002", title="Upcoming Sci-Fi", is_upcoming=True).to_dict(),
        ],
        offline=False,
    )
    steam_svc.bridge.setW2Tab("new_releases")
    filtered = steam_svc.bridge.featuredReleases
    assert len(filtered) == 1
    assert filtered[0]["appid"] == "9001"


# ---------------------------------------------------------------------------
# 7. Browser Companion Extension Gmail Bridge -> Widget 08 End-to-End
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_browser_extension_gmail_bridge_end_to_end(tmp_path: Path) -> None:
    _ensure_qt_app()
    daemon = _make_daemon(tmp_path)

    music_svc = MusicPlayerService(
        daemon=daemon,
        lyrics_cache_path=tmp_path / "lyrics.db",
        art_cache_dir=tmp_path / "art",
        browser_bridge_port=0,
        enable_browser_bridge=True,
    )
    mail_svc = MailboxWidgetService(
        daemon=daemon,
        notif_db_path=tmp_path / "notif.db",
        enable_dbus=False,
    )

    await music_svc.browser_bridge.start()
    unsub_refresh = daemon.ipc_bus.subscribe("browser_mail_refresh", music_svc._on_browser_mail_refresh)
    await mail_svc.start()

    try:
        assert mail_svc.bridge.setupRequired is True
        port = music_svc.browser_bridge.bound_port
        assert port > 0

        async with aiohttp.ClientSession() as session:
            async with session.ws_connect(f"ws://127.0.0.1:{port}/ws") as ws:
                hello = await ws.receive_json()
                assert hello["type"] == "hello"

                await ws.send_json(
                    {
                        "type": "gmail_state",
                        "signedIn": True,
                        "email": "user@example.com",
                        "unreadCount": 2,
                        "source": "atom",
                        "messages": [
                            {
                                "uid": "gm_101",
                                "sender": "GitHub",
                                "senderEmail": "noreply@github.com",
                                "subject": "New PR review",
                                "preview": "Looks great!",
                                "body": "Looks great!",
                                "receivedAt": time.time() - 60,
                                "unread": True,
                                "url": "https://mail.google.com/mail/u/0/#inbox/gm_101",
                            },
                            {
                                "uid": "gm_102",
                                "sender": "Steam",
                                "senderEmail": "noreply@steampowered.com",
                                "subject": "Wishlist item on sale",
                                "preview": "50% off today",
                                "body": "50% off today",
                                "receivedAt": time.time() - 120,
                                "unread": True,
                                "url": "https://mail.google.com/mail/u/0/#inbox/gm_102",
                            },
                        ],
                    }
                )
                await asyncio.sleep(0.08)

                assert mail_svc.bridge.setupRequired is False
                assert mail_svc.bridge.accountStatus == "BROWSER_BRIDGE"
                assert mail_svc.bridge.accountEmail == "user@example.com"
                assert mail_svc.bridge.unreadMailCount == 2
                assert len(mail_svc.bridge.mailItems) == 2
                assert mail_svc.bridge.mailItems[0]["web_url"].startswith("https://mail.google.com/")

                # Mark one read and archive the other
                ok_read = await mail_svc.mark_mail_read("browser_gmail", "gm_101")
                assert ok_read is True
                assert mail_svc.bridge.unreadMailCount == 1

                ok_arch = await mail_svc.archive_mail("browser_gmail", "gm_102")
                assert ok_arch is True
                assert mail_svc.bridge.unreadMailCount == 0
                assert len(mail_svc.bridge.mailItems) == 1

                # Refresh sends refresh_gmail command back over WS
                await mail_svc.refresh()
                cmd = await asyncio.wait_for(ws.receive_json(), timeout=2.0)
                assert cmd == {"type": "command", "action": "refresh_gmail"}
    finally:
        unsub_refresh()
        await mail_svc.stop()
        await music_svc.browser_bridge.stop()


# ---------------------------------------------------------------------------
# 8. Pure ASCII & QML Compilation Check for All Modified Widgets
# ---------------------------------------------------------------------------


def test_all_modified_qml_files_are_pure_ascii_and_compile() -> None:
    _ensure_qt_app()
    engine = QQmlEngine()
    qml_files = [
        AppPaths.SRC_DIR / "widgets" / "w02_anime_planning" / "AnimeWidget.qml",
        AppPaths.SRC_DIR / "widgets" / "w03_osu_profile" / "OsuWidget.qml",
        AppPaths.SRC_DIR / "widgets" / "w04_steam_library" / "SteamWidget.qml",
        AppPaths.SRC_DIR / "widgets" / "w06_music_player" / "MusicWidget.qml",
        AppPaths.SRC_DIR / "widgets" / "w06_music_player" / "MusicFullscreenView.qml",
        AppPaths.SRC_DIR / "widgets" / "w08_mailbox_notifications" / "MailboxWidget.qml",
    ]
    for qml_path in qml_files:
        text = qml_path.read_text(encoding="utf-8")
        assert all(ord(ch) <= 127 for ch in text), f"Non-ASCII character in {qml_path}"
        comp = QQmlComponent(engine, QUrl.fromLocalFile(str(qml_path)))
        assert comp.status() == QQmlComponent.Status.Ready, f"QML errors in {qml_path}: {comp.errorString()}"


# ---------------------------------------------------------------------------
# 9. Music Fullscreen Visualizer Mode + Cover/Escape State Transitions
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_music_fullscreen_toggle_and_ipc_event(tmp_path: Path) -> None:
    _ensure_qt_app()
    daemon = _make_daemon(tmp_path)
    svc = MusicPlayerService(
        daemon=daemon,
        lyrics_cache_path=tmp_path / "lyrics_fs.db",
        art_cache_dir=tmp_path / "art_fs",
        enable_browser_bridge=False,
    )
    events: list[dict[str, Any]] = []

    async def _on_fs(_topic: str, payload: dict[str, Any]) -> None:
        events.append(dict(payload))

    unsub = daemon.ipc_bus.subscribe("music_fullscreen_changed", _on_fs)
    try:
        assert svc.is_fullscreen is False
        res = await svc.handle_action("set_fullscreen", {"enabled": True})
        assert res["ok"] is True
        assert svc.is_fullscreen is True
        assert svc.qml_bridge.isFullscreen is True
        assert events[-1]["enabled"] is True

        # Clicking cover / Escape exits fullscreen cleanly
        res2 = await svc.handle_action("set_fullscreen", {"enabled": False})
        assert res2["ok"] is True
        assert svc.is_fullscreen is False
        assert events[-1]["enabled"] is False
    finally:
        unsub()


# ---------------------------------------------------------------------------
# 10. osu! Batch /beatmaps Metadata & Legacy History Self-Healing + Mod SR
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_osu_batch_beatmaps_metadata_heals_zero_attributes_and_mod_stars(tmp_path: Path) -> None:
    from core.daemon.secrets_vault import InMemorySecretBackend, SecretsVault
    from widgets.w03_osu_profile.osu_client import OsuApiClient

    vault = SecretsVault(backend=InMemorySecretBackend())
    await vault.set_secret("osu", "client_id", "123")
    await vault.set_secret("osu", "client_secret", "abc")
    await vault.set_secret("osu", "username", "Rebta")

    calls: list[tuple[str, str]] = []

    async def _mock_http(
        method: str,
        url: str,
        _headers: dict[str, str] | None,
        body: dict[str, Any] | None,
        params: Any,
    ) -> tuple[int, Any]:
        calls.append((method, url))
        if url.endswith("/oauth/token"):
            return 200, {"access_token": "tok_test", "expires_in": 3600}
        if "/users/Rebta/osu" in url:
            return 200, {"id": 42, "username": "Rebta", "statistics": {"pp": 6500.0, "global_rank": 15000}}
        if "/scores/best" in url:
            return 200, [
                {
                    "id": 9001,
                    "ruleset_id": 0,
                    "total_score": 1000000,
                    "accuracy": 0.99,
                    "max_combo": 500,
                    "pp": 480.0,
                    "rank": "S",
                    "mods": [{"acronym": "HD"}, {"acronym": "DT"}],
                    "statistics": {"great": 490, "ok": 10, "meh": 0, "miss": 0},
                    # BeatmapCompact (no cs/ar/od/hp/bpm!)
                    "beatmap": {"id": 777001, "difficulty_rating": 4.8, "version": "Insane"},
                    "beatmapset": {"id": 77700, "title": "HDDT Top Play"},
                }
            ]
        if "/scores/recent" in url:
            # Empty 24h recent -> forces fallback to legacy zeroed osu_recent_history!
            return 200, []
        if url.endswith("/beatmaps"):
            return 200, {
                "beatmaps": [
                    {
                        "id": 777001,
                        "cs": 4.0,
                        "ar": 9.0,
                        "accuracy": 8.0,
                        "drain": 5.5,
                        "bpm": 180.0,
                        "max_combo": 520,
                        "hit_length": 110,
                        "difficulty_rating": 4.8,
                        "count_circles": 320,
                        "count_sliders": 180,
                        "count_spinners": 2,
                    },
                    {
                        "id": 777002,
                        "cs": 4.2,
                        "ar": 9.3,
                        "accuracy": 8.5,
                        "drain": 6.0,
                        "bpm": 190.0,
                        "max_combo": 1200,
                        "hit_length": 210,
                        "difficulty_rating": 6.4,
                        "count_circles": 700,
                        "count_sliders": 300,
                        "count_spinners": 3,
                    },
                ]
            }
        if url.endswith("/scores/8001"):
            return 200, {
                "id": 8001,
                "ruleset_id": 0,
                "total_score": 891234,
                "accuracy": 0.982,
                "max_combo": 1150,
                "pp": 350.0,
                "rank": "S",
                "mods": [{"acronym": "DT"}],
                "statistics": {
                    "great": 850,
                    "ok": 22,
                    "meh": 3,
                    "miss": 4,
                    "slider_tail_hit": 140,
                    "large_tick_hit": 95,
                    "large_tick_miss": 2,
                },
                "maximum_statistics": {
                    "great": 879,
                    "slider_tail_hit": 148,
                    "large_tick_hit": 97,
                },
                "beatmap": {"id": 777002, "difficulty_rating": 6.4, "version": "Extra"},
                "beatmapset": {"id": 77701, "title": "Legacy History Play"},
            }
        if "/attributes" in url:
            if "777001" in url:
                return 200, {
                    "attributes": {
                        "star_rating": 7.18,
                        "max_combo": 520,
                        "aim_difficulty": 3.8,
                        "speed_difficulty": 2.9,
                    }
                }
            return 200, {
                "attributes": {
                    "star_rating": 6.45,
                    "max_combo": 1200,
                    "aim_difficulty": 3.2,
                    "speed_difficulty": 2.5,
                }
            }
        return 404, {}

    client = OsuApiClient(
        secrets_vault=vault,
        cache_db_path=tmp_path / "osu_heal.db",
        http_requester=_mock_http,
    )
    # Seed a legacy zero-attribute play in osu_recent_history (like real user's DB!)
    legacy_recent = OsuPlayItem(
        score_id=8001,
        beatmap_id=777002,
        beatmapset_id=77701,
        title="Legacy History Play",
        artist="Artist",
        version="Extra",
        difficulty_rating=6.4,
        pp=350.0,
        accuracy=98.2,
        rank="S",
        mods=["DT"],
        max_combo=1150,
        created_at="2026-11-22T18:00:00Z",
        cs=0.0,
        ar=0.0,
        od=0.0,
        hp=0.0,
        bpm=0.0,
        mod_star_rating=0.0,
    )
    client.cache.merge_recent_history("Rebta", [legacy_recent])

    bundle = await client.fetch_bundle(force_refresh=True)
    assert bundle.status == "OK"
    # Top play got exact mod-adjusted SR (7.18 instead of 4.8) AND full DT-adjusted BPM (270) & CS/AR/OD/HP!
    tp = bundle.top_plays[0]
    assert tp.mod_star_rating == 7.18
    assert tp.bpm == 270.0
    assert tp.cs == 4.0 and tp.ar > 10.3 and tp.hp == 5.5

    # Legacy recent_chronological play healed from 0.0 -> full lazer score, hits, slider ends/ticks, BPM & SR!
    lp = bundle.recent_chronological[0]
    assert lp.beatmap_id == 777002
    assert lp.score == 891234
    assert lp.count_300 == 850 and lp.count_100 == 22 and lp.count_50 == 3 and lp.count_miss == 4
    assert lp.slider_end_hit == 140 and lp.slider_end_total == 148
    assert lp.slider_tick_hit == 95 and lp.slider_tick_miss == 2 and lp.slider_tick_total == 97
    assert lp.bpm == 285.0
    assert lp.cs == 4.2 and lp.ar > 10.4 and lp.od > 9.5 and lp.hp == 6.0
    assert lp.mod_star_rating == 6.45
    assert lp.beatmap_max_combo == 1200
    assert lp.max_pp > 0.0


# ---------------------------------------------------------------------------
# 11. PipeWire Idle Loopback Cleanup + CAVA PIPEWIRE_LATENCY Guard
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_pipewire_idle_loopback_cleanup_and_cava_latency_env() -> None:
    from ai_companion.voice_pipeline import cleanup_idle_smart_ai_loopbacks

    unloaded_ids: list[str] = []

    class _FakeCompleted:
        def __init__(self, rc: int, stdout: str = "") -> None:
            self.returncode = rc
            self.stdout = stdout

    def _fake_run(cmd: list[str], **_kwargs: Any) -> _FakeCompleted:
        if cmd[:3] == ["pactl", "list", "short"]:
            return _FakeCompleted(
                0,
                "536870916\tmodule-null-sink\tsink_name=smart_ai_tts_sink\n"
                "536870917\tmodule-loopback\tsource=smart_ai_tts_sink.monitor sink=@DEFAULT_AUDIO_SINK@ latency_msec=20\n"
                "536870919\tmodule-loopback\tsource=@DEFAULT_AUDIO_SOURCE@ sink=smart_ai_virtual_mic latency_msec=15\n"
                "999\tmodule-loopback\tsource=other_source sink=other_sink\n",
            )
        if cmd[:2] == ["pactl", "unload-module"]:
            unloaded_ids.append(cmd[2])
            return _FakeCompleted(0)
        return _FakeCompleted(1)

    with (
        patch("shutil.which", return_value="/usr/bin/pactl"),
        patch("subprocess.run", side_effect=_fake_run),
    ):
        count = cleanup_idle_smart_ai_loopbacks()
        assert count == 2
        assert unloaded_ids == ["536870917", "536870919"]

    # Verify CavaBridge passes PIPEWIRE_LATENCY=1024/48000
    captured_env: dict[str, str] = {}

    class _FakeStdout:
        async def readline(self) -> bytes:
            await asyncio.sleep(60.0)
            return b""

    class _FakeProc:
        returncode = None
        stdout = _FakeStdout()
        def terminate(self) -> None: self.returncode = 0
        def kill(self) -> None: self.returncode = -9
        async def wait(self) -> int: return 0

    async def _capture_exec(*_args: Any, **kwargs: Any) -> _FakeProc:
        captured_env.update(kwargs.get("env") or {})
        return _FakeProc()

    bridge = CavaBridge(cava_bin="cava")
    with (
        patch.object(bridge, "_resolve_binary", return_value="/usr/bin/cava"),
        patch("asyncio.create_subprocess_exec", side_effect=_capture_exec),
    ):
        await bridge.set_playback_active(True)
        assert captured_env.get("PIPEWIRE_LATENCY") == "1024/48000"
        await bridge.stop()


# ---------------------------------------------------------------------------
# 12. Mailbox Reader Opt-In Images, Tracking Pixel Filter & Sender Whitelist
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_mailbox_html_image_extraction_and_privacy_whitelist(tmp_path: Path) -> None:
    from widgets.w08_mailbox_notifications.imap_watcher import extract_html_images

    html_body = (
        '<p>Line one<br>Line two</p>'
        '<img src="https://tracker.example/pixel.gif" width="1" height="1" />'
        '<img src="https://cdn.example/banner.png" width="600" height="200" />'
        '<img src="cid:logo@mail" />'
    )
    imgs = extract_html_images(html_body, cid_map={"logo@mail": "data:image/png;base64,AAAA"})
    assert imgs == ["https://cdn.example/banner.png", "data:image/png;base64,AAAA"]

    _ensure_qt_app()
    daemon = _make_daemon(tmp_path)
    notif_db = tmp_path / "notif_img.db"
    mail_svc = MailboxWidgetService(daemon=daemon, notif_db_path=notif_db, enable_dbus=False)
    await mail_svc.start()
    try:
        await mail_svc._handle_browser_mail_updated(
            "browser_mail_updated",
            {
                "connected": True,
                "signedIn": True,
                "email": "user@example.com",
                "unreadCount": 2,
                "messages": [
                    {
                        "uid": "m_untrusted",
                        "sender": "Promo",
                        "senderEmail": "promo@shop.example",
                        "subject": "Weekly Deals",
                        "body": "Hello!\nLine 2\nLine 3",
                        "imageUrls": ["https://cdn.example/deal.png"],
                        "imagesAuthorized": False,
                    },
                    {
                        "uid": "m_gmail_auto",
                        "sender": "Trusted Friend",
                        "senderEmail": "friend@gmail.com",
                        "subject": "Photos",
                        "body": "Check this out",
                        "imageUrls": ["https://ci3.googleusercontent.com/proxy/photo.jpg"],
                        "imagesAuthorized": True,
                    },
                ],
            },
        )

        # Untrusted sender: images hidden by default until user clicks Display or Always Allow
        mail_svc.bridge.openMail("m_untrusted", "browser_gmail")
        assert mail_svc.bridge.selectedMailHasImages is True
        assert mail_svc.bridge.selectedMailShowImages is False
        assert mail_svc.bridge.selectedMailSenderTrusted is False

        mail_svc.bridge.showSelectedMailImages()
        assert mail_svc.bridge.selectedMailShowImages is True
        assert mail_svc.bridge.selectedMailSenderTrusted is False

        # Whitelisting sender persists to SQLite
        mail_svc.bridge.toggleTrustSelectedSenderImages()
        assert mail_svc.bridge.selectedMailSenderTrusted is True
        assert "promo@shop.example" in mail_svc.notif_listener.store.list_trusted_image_senders()

        # Gmail-authorized sender displays images automatically & gets remembered
        mail_svc.bridge.openMail("m_gmail_auto", "browser_gmail")
        assert mail_svc.bridge.selectedMailShowImages is True
        assert mail_svc.bridge.selectedMailSenderTrusted is True
    finally:
        await mail_svc.stop()


# ---------------------------------------------------------------------------
# 13. AI LLM VRAM Layer Guard, Auto-Recovery & Qwen3-TTS Orphan Cleanup
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_llm_manager_vram_guard_auto_recovery_and_tts_orphan_cleanup(tmp_path: Path) -> None:
    from types import SimpleNamespace

    from ai_companion.bus import AIBus, AIConfig, LlmTokenChunkEvent, UserInputEvent
    from ai_companion.llm_manager import LocalLLMManager
    from ai_companion.qwen_tts import Qwen3TtsEngine

    models_dir = tmp_path / "models"
    shm_dir = tmp_path / "shm"
    models_dir.mkdir()
    g_model = models_dir / "Qwen3.5-2B-Q4_K_M.gguf"
    d_model = models_dir / "Qwen3.5-4B-Q4_K_M.gguf"
    g_model.write_bytes(b"2b")
    d_model.write_bytes(b"4b")
    fake_bin = tmp_path / "llama-server"
    fake_bin.write_text("#!/bin/sh\n", encoding="utf-8")

    # 1. VRAM guard caps Gaming_1_5B layers safely when free VRAM is tight
    bus = AIBus()
    cfg = AIConfig(
        models_dir=str(models_dir),
        shm_cache_dir=str(shm_dir),
        gaming_model_name=g_model.name,
        desktop_model_name=d_model.name,
        live_port=18981,
    )

    class _DeadThenAliveProc:
        def __init__(self, alive: bool) -> None:
            self.returncode: int | None = None if alive else 1
            self.pid = 4242

        def terminate(self) -> None:
            self.returncode = 0

        def kill(self) -> None:
            self.returncode = -9

        async def wait(self) -> int:
            if self.returncode is None:
                self.returncode = 0
            return self.returncode

    spawn_count = {"n": 0}

    async def _fake_subproc(*_args: Any, **_kwargs: Any) -> _DeadThenAliveProc:
        spawn_count["n"] += 1
        return _DeadThenAliveProc(alive=True)

    mgr = LocalLLMManager(
        bus,
        cfg,
        llama_binary=str(fake_bin),
        vram_provider=lambda: (1500, 4096),
        subprocess_factory=_fake_subproc,
    )
    mgr._vram_free_mb = 1500
    gaming_ngl = mgr._compute_live_gpu_layers(g_model, "Gaming_1_5B")
    assert 8 <= gaming_ngl < 99

    # 2. Server-error mock reason shows LLM OFFLINE (RETRYING), not MODEL_MISSING, and auto-recovers
    await mgr.start(stage_models=False)
    try:
        mgr._is_mock = True
        mgr._mock_reason = "server_error"
        assert mgr.active_model_label == "LLM OFFLINE (RETRYING)"

        chunks: list[LlmTokenChunkEvent] = []
        bus.subscribe(LlmTokenChunkEvent, lambda ev: chunks.append(ev))

        with patch.object(
            mgr,
            "_stream_live_completion",
            new=AsyncMock(return_value=("[emote:joy] Back online!", [])),
        ):
            before_spawns = spawn_count["n"]
            await bus.publish(UserInputEvent(text="Are you back?", lang_hint="en"))
            assert spawn_count["n"] == before_spawns + 1
            assert mgr.is_mock is False
            assert "Qwen 3.5" in mgr.active_model_label
    finally:
        await mgr.stop()

    # 3. Qwen3TtsEngine cleans up orphaned tts-server holding its port
    class _FakePsutilProc:
        def __init__(self, pid: int, name: str, cmdline: list[str]) -> None:
            self.pid = pid
            self.info = {"pid": pid, "name": name, "cmdline": cmdline}
            self.terminated = False

        def terminate(self) -> None:
            self.terminated = True

        def is_running(self) -> bool:
            return False

        def kill(self) -> None:
            pass

    orphan = _FakePsutilProc(
        18265,
        "tts-server",
        ["/home/testuser/.local/bin/tts-server", "--port", "8084", "--device", "CUDA0"],
    )
    other = _FakePsutilProc(999, "python3", ["python3", "main.py"])
    fake_psutil = SimpleNamespace(
        process_iter=lambda _attrs: [other, orphan],
        NoSuchProcess=RuntimeError,
        AccessDenied=PermissionError,
    )
    tts_engine = Qwen3TtsEngine(AIConfig(tts_port=8084))
    with patch.dict("sys.modules", {"psutil": fake_psutil}):
        await tts_engine._cleanup_stale_port_server()
    assert orphan.terminated is True
    assert other.terminated is False


# ---------------------------------------------------------------------------
# 14. Settings Hub Audio Input/Output Device Parsing, Switching & QML Check
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_settings_hub_audio_io_parsing_selection_and_qml(tmp_path: Path) -> None:
    from PySide6.QtCore import QUrl
    from PySide6.QtQml import QQmlComponent, QQmlEngine

    from ai_companion.bus import AIBus, AIConfig
    from ai_companion.voice_pipeline import VoicePipeline
    from widgets.w09_settings_hub.service import (
        SettingsHubService,
        parse_wpctl_audio_devices,
    )

    sample_wpctl = """PipeWire 'pipewire-0' [1.6.10, rebta@arch, cookie:123]
Audio
 ├─ Devices:
 │      44. Built-in Audio
 │
 ├─ Sinks:
 │  *   62. Razer Kraken V3 HyperSense Analog Stereo [vol: 1.00]
 │      64. Yeti Nano Analog Stereo               [vol: 1.00]
 │      66. Built-in Audio Analog Stereo          [vol: 1.00]
 │     129. SmartWidget_AI_Voice_Out              [vol: 1.00]
 │
 ├─ Sources:
 │      45. Webcam Vitade AF Mono                 [vol: 1.00]
 │      63. Razer Kraken V3 HyperSense Analog Stereo [vol: 1.00]
 │  *   65. Yeti Nano Analog Stereo               [vol: 0.72]
 │      67. Built-in Audio Analog Stereo          [vol: 1.00]
 │     141. SmartWidget_Discord_AI_Mic            [vol: 1.00]
 │
 └─ Streams:

Video
 ├─ Sources:
 │      90. Webcam Vitade AF
"""
    outputs, inputs = parse_wpctl_audio_devices(sample_wpctl)
    assert [d["id"] for d in outputs] == [62, 64, 66]
    assert outputs[0]["name"] == "Razer Kraken V3 HyperSense Analog Stereo"
    assert outputs[0]["is_default"] is True
    assert all("SmartWidget" not in d["name"] for d in outputs)

    assert [d["id"] for d in inputs] == [45, 63, 65, 67]
    assert next(d for d in inputs if d["id"] == 65)["is_default"] is True
    assert all("SmartWidget" not in d["name"] for d in inputs)

    _ensure_qt_app()
    daemon = _make_daemon(tmp_path)
    cfg_path = tmp_path / "config.json"
    svc = SettingsHubService(
        widget_id="09_settings_hub",
        daemon=daemon,
        config_path=cfg_path,
        enable_tray=False,
    )
    svc.audio_outputs = outputs
    svc.audio_inputs = inputs

    with patch.object(svc, "_wpctl_set_default", new=AsyncMock(return_value=True)) as mock_wpctl:
        ok_out = await svc.select_audio_output(64, "Yeti Nano Analog Stereo")
        ok_in = await svc.select_audio_input(63, "Razer Kraken V3 HyperSense Analog Stereo")
        await svc.flush_pending_saves()

    assert ok_out is True and ok_in is True
    assert mock_wpctl.await_count == 2
    assert svc.config["audio"]["output_device"] == "Yeti Nano Analog Stereo"
    assert svc.config["audio"]["input_device"] == "Razer Kraken V3 HyperSense Analog Stereo"
    assert svc.bridge.activeAudioOutputName == "Yeti Nano Analog Stereo"
    assert svc.bridge.activeAudioInputName == "Razer Kraken V3 HyperSense Analog Stereo"

    # VoicePipeline guards against forbidden loopback mics and accepts physical mics
    vp = VoicePipeline(AIBus(), AIConfig(), enable_live_mic=False)
    await vp.set_input_device("Yeti Nano Analog Stereo")
    assert vp._preferred_input_device == "Yeti Nano Analog Stereo"
    with pytest.raises(ValueError):
        await vp.set_input_device("SmartWidget_Discord_AI_Mic")

    # SettingsHub.qml compiles cleanly with zero errors
    from core.paths import AppPaths

    qml_path = AppPaths.SRC_DIR / "widgets" / "w09_settings_hub" / "SettingsHub.qml"
    engine = QQmlEngine()
    engine.addImportPath(str(AppPaths.UI_DIR))
    comp = QQmlComponent(engine, QUrl.fromLocalFile(str(qml_path)))
    assert comp.status() == QQmlComponent.Status.Ready, f"SettingsHub.qml errors: {comp.errorString()}"


# ---------------------------------------------------------------------------
# 15. Music Fullscreen High-Res Artwork Upgrade & Bottom-Right Volume Slider
# ---------------------------------------------------------------------------


def test_music_fullscreen_high_res_artwork_and_volume_slider() -> None:
    from PySide6.QtCore import QUrl
    from PySide6.QtQml import QQmlComponent, QQmlEngine

    from core.paths import AppPaths
    from widgets.w06_music_player.service import (
        build_high_res_art_candidates,
        upgrade_artwork_url,
    )

    ytm_small = "https://lh3.googleusercontent.com/abc123=w226-h226-l90-rj"
    assert upgrade_artwork_url(ytm_small) == "https://lh3.googleusercontent.com/abc123=w1080-h1080-l90-rj"

    yt_small = "https://i.ytimg.com/vi/dQw4w9WgXcQ/hqdefault.jpg"
    assert upgrade_artwork_url(yt_small) == "https://i.ytimg.com/vi/dQw4w9WgXcQ/maxresdefault.jpg"

    cands = build_high_res_art_candidates(
        art_url="file:///tmp/tiny_mpris_thumb.jpg",
        youtube_video_id="dQw4w9WgXcQ",
        browser_art_url=ytm_small,
    )
    assert cands[0] == "https://lh3.googleusercontent.com/abc123=w1080-h1080-l90-rj"
    assert "https://i.ytimg.com/vi/dQw4w9WgXcQ/maxresdefault.jpg" in cands
    assert "https://i.ytimg.com/vi/dQw4w9WgXcQ/sddefault.jpg" in cands

    _ensure_qt_app()
    qml_path = AppPaths.SRC_DIR / "widgets" / "w06_music_player" / "MusicFullscreenView.qml"
    src_text = qml_path.read_text(encoding="utf-8")
    assert all(ord(ch) <= 127 for ch in src_text), "MusicFullscreenView.qml must remain pure ASCII"
    assert "fsVolumePill" in src_text
    assert "highResArtUrl" in src_text

    engine = QQmlEngine()
    engine.addImportPath(str(AppPaths.UI_DIR))
    comp = QQmlComponent(engine, QUrl.fromLocalFile(str(qml_path)))
    assert comp.status() == QQmlComponent.Status.Ready, f"MusicFullscreenView.qml errors: {comp.errorString()}"


# ---------------------------------------------------------------------------
# 16. AI Artifact Rich Markdown Rendering & Independent W2/W3 Mitosis Rects
# ---------------------------------------------------------------------------


def test_ai_artifact_rich_markdown_and_independent_mitosis_panel() -> None:
    from PySide6.QtCore import QUrl
    from PySide6.QtQml import QQmlComponent, QQmlEngine

    from ai_companion.avatar_bridge import (
        AvatarBridge,
        extract_primary_artifact_link,
        markdown_to_rich_html,
    )
    from core.paths import AppPaths

    sample_md = (
        "Created a self-contained animation in [mitosis.html](file:///home/testuser/mitosis.html).\n\n"
        "### What's included\n"
        "- **Interphase:** Single cell with intact nucleus.\n"
        "- **Prophase:** Chromosomes condense.\n"
    )
    assert extract_primary_artifact_link(sample_md) == "file:///home/testuser/mitosis.html"
    rich_html = markdown_to_rich_html(sample_md)
    assert 'href="file:///home/testuser/mitosis.html"' in rich_html
    assert "What&#x27;s included" in rich_html or "What's included" in rich_html
    assert "<b " in rich_html
    assert "&#8226;" in rich_html

    _ensure_qt_app()
    bridge = AvatarBridge()
    bridge.openArtifact(sample_md, "Mitosis Animation")
    assert bridge.artifactOpen is True
    assert bridge.telemetryOpen is False
    assert bridge.artifactPrimaryLink == "file:///home/testuser/mitosis.html"
    assert "mitosis.html" in bridge.artifactHtml

    for rel in ("ai_companion/ui/AiCompanionWidget.qml", "core/ui/RefractivePanel.qml"):
        qml_path = AppPaths.SRC_DIR / rel
        src_text = qml_path.read_text(encoding="utf-8")
        assert all(ord(ch) <= 127 for ch in src_text), f"{rel} must remain pure ASCII"
        engine = QQmlEngine()
        engine.addImportPath(str(AppPaths.UI_DIR))
        engine.rootContext().setContextProperty("AiCompanionBridge", bridge)
        comp = QQmlComponent(engine, QUrl.fromLocalFile(str(qml_path)))
        assert comp.status() == QQmlComponent.Status.Ready, f"{rel} errors: {comp.errorString()}"


# ---------------------------------------------------------------------------
# 17. Draggable Media Progress Bars (Seek-on-Release) & AI Voice STT Feedback
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_voice_stt_fast_decode_flush_on_stop_and_visual_feedback() -> None:
    from types import SimpleNamespace

    import numpy as np

    from ai_companion.avatar_bridge import AvatarBridge
    from ai_companion.bus import AIBus, AIConfig, TelemetryUpdateEvent, UserInputEvent
    from ai_companion.voice_pipeline import (
        SAMPLE_RATE_STT,
        VAD_FRAME_SAMPLES,
        BilingualWhisperSTT,
        NullAudioSink,
        SileroVadDetector,
        VoicePipeline,
    )

    bus = AIBus()
    received_inputs: list[UserInputEvent] = []
    telemetry_events: list[TelemetryUpdateEvent] = []
    bus.subscribe(UserInputEvent, received_inputs.append)
    bus.subscribe(TelemetryUpdateEvent, telemetry_events.append)

    transcribe_kwargs: list[dict[str, Any]] = []

    class FakeFastWhisper:
        def transcribe(self, audio_f32: np.ndarray, **kwargs: Any):
            transcribe_kwargs.append(dict(kwargs))
            return (
                [SimpleNamespace(text="Salut les amis")],
                SimpleNamespace(language="fr", language_probability=0.96),
            )

    stt = BilingualWhisperSTT(bus=bus, model=FakeFastWhisper())
    assert stt.is_loaded is True
    assert stt.warmup() is True

    vad = SileroVadDetector(
        bus=bus,
        model_path="/nonexistent/silero_vad.onnx",
        threshold=0.55,
        min_silence_duration_ms=450,
        rms_threshold=0.03,
    )
    pipeline = VoicePipeline(
        bus=bus,
        config=AIConfig(voice_mode="vad"),
        vad=vad,
        stt=stt,
        audio_sink=NullAudioSink(),
        enable_live_mic=False,
    )
    await pipeline.start()
    try:
        assert await pipeline.set_mic_active(True) is True
        assert pipeline.mic_state == "listening"

        # Buffer 0.4s of active voiced speech (no trailing silence yet)
        t = np.arange(VAD_FRAME_SAMPLES, dtype=np.float32) / float(SAMPLE_RATE_STT)
        voiced = (0.20 * np.sin(2.0 * np.pi * 240.0 * t)).astype(np.float32)
        for _ in range(14):
            await vad.process_frame(voiced)
        assert vad.is_speaking is True

        # Clicking Mic OFF must flush & transcribe the buffered speech instead of discarding it!
        assert await pipeline.set_mic_active(False) is False
        if pipeline._pending_transcribe_tasks:
            await asyncio.gather(*list(pipeline._pending_transcribe_tasks))

        assert len(received_inputs) == 1
        assert received_inputs[0].text == "Salut les amis"
        assert received_inputs[0].source == "voice"
        assert transcribe_kwargs[0]["temperature"] == 0.0
        assert transcribe_kwargs[0]["condition_on_previous_text"] is False
        assert transcribe_kwargs[0]["without_timestamps"] is True
        assert pipeline.mic_state == "off"

        states_seen = [ev.extra.get("mic_state") for ev in telemetry_events if ev.extra]
        assert "listening" in states_seen
        assert "transcribing" in states_seen
        assert "off" in states_seen
    finally:
        await pipeline.stop()

    # Verify AvatarBridge status labels & AiCompanionWidget live mic feedback QML
    _ensure_qt_app()
    bridge = AvatarBridge()
    bridge._on_telemetry_update(
        TelemetryUpdateEvent(source="voice_pipeline", extra={"mic_active": True, "mic_state": "hearing", "mic_level": 0.65})
    )
    assert bridge.telemetry["status_label"] == "HEARING VOICE"
    bridge._on_telemetry_update(
        TelemetryUpdateEvent(source="voice_pipeline", extra={"mic_active": False, "mic_state": "transcribing", "mic_level": 0.0})
    )
    assert bridge.telemetry["status_label"] == "TRANSCRIBING"

    ai_qml = (AppPaths.SRC_DIR / "ai_companion" / "ui" / "AiCompanionWidget.qml").read_text(encoding="utf-8")
    assert all(ord(ch) <= 127 for ch in ai_qml)
    assert "micPlaceholderText" in ai_qml
    assert "micLevel" in ai_qml
    assert "Transcribing voice..." in ai_qml


@pytest.mark.asyncio
async def test_media_progress_bars_draggable_seek_on_release(tmp_path: Path) -> None:
    _ensure_qt_app()
    daemon = _make_daemon(tmp_path)
    svc = MusicPlayerService(
        daemon=daemon,
        lyrics_cache_path=tmp_path / "lyrics_seek.db",
        art_cache_dir=tmp_path / "art_seek",
        enable_browser_bridge=False,
    )
    svc.mpris.state.length_us = 200_000_000  # 200s
    res = await svc.handle_action("seek_progress", {"ratio": 0.5})
    assert res["position_ms"] == 100_000
    assert svc.qml_bridge.progress == pytest.approx(0.5, abs=1e-3)

    engine = QQmlEngine()
    engine.addImportPath(str(AppPaths.UI_DIR))
    for fname in ("MusicWidget.qml", "MusicFullscreenView.qml"):
        qml_path = AppPaths.SRC_DIR / "widgets" / "w06_music_player" / fname
        text = qml_path.read_text(encoding="utf-8")
        assert all(ord(ch) <= 127 for ch in text), f"{fname} must remain pure ASCII"
        assert "isSeeking" in text
        assert "dragRatio" in text
        assert "onReleased:" in text
        assert "seekToProgress(" in text
        comp = QQmlComponent(engine, QUrl.fromLocalFile(str(qml_path)))
        assert comp.status() == QQmlComponent.Status.Ready, f"{fname} QML errors: {comp.errorString()}"


# ---------------------------------------------------------------------------
# 18. Dev Feature: Discord VC Listener (PipeWire Isolation + Smart Speak/Skip)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_discord_vc_listener_isolation_smart_gate_and_settings_ui() -> None:
    from types import SimpleNamespace

    import numpy as np

    from ai_companion.avatar_bridge import AvatarBridge
    from ai_companion.bus import AIBus, AIConfig, LlmTokenChunkEvent, UserInputEvent
    from ai_companion.llm_manager import LocalLLMManager
    from ai_companion.voice_pipeline import (
        SAMPLE_RATE_STT,
        VAD_FRAME_SAMPLES,
        BilingualWhisperSTT,
        NullAudioSink,
        PipeWireDiscordRouter,
        SileroVadDetector,
        VoicePipeline,
        find_discord_playback_node,
    )
    from widgets.w09_settings_hub.config_store import validate_and_normalize_config

    # 1. PipeWire node discovery isolates Discord/Vesktop playback ports only
    pw_sample = "\n".join(
        [
            "smart_ai_tts_sink:monitor_FL",
            "smart_ai_virtual_mic:capture_FL",
            "easyeffects_sink:monitor_FL",
            "vesktop:output_FL",
            "vesktop:output_FR",
            "vesktop:monitor_FL",
        ]
    )
    assert find_discord_playback_node(pw_sample) == "vesktop"
    assert find_discord_playback_node("smart_ai_tts_sink:output_FL\nHelium:output_FL\n") is None

    # 2. Config coupling: disabling discord_virtual_mic forces discord_vc_listen=False
    cfg_on = validate_and_normalize_config(
        {"ai_companion": {"discord_virtual_mic": True, "discord_vc_listen": True}}
    )
    assert cfg_on["ai_companion"]["discord_vc_listen"] is True
    cfg_off = validate_and_normalize_config(
        {"ai_companion": {"discord_virtual_mic": False, "discord_vc_listen": True}}
    )
    assert cfg_off["ai_companion"]["discord_vc_listen"] is False

    # 2b. AICompanionService.apply_config honors Settings Hub alias `discord_virtual_mic` live
    from ai_companion import AICompanionService

    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("QT_QPA_PLATFORM", "offscreen")
        daemon_tmp = _make_daemon(Path("/tmp/smart_widget_vc_alias_test"))
        ai_svc = AICompanionService(
            daemon=daemon_tmp,
            voice_router=PipeWireDiscordRouter(runner=lambda _cmd: 0),
            audio_sink=NullAudioSink(),
            start_vault_watcher=False,
            start_dream_loop=False,
            start_vram_poller=False,
            stage_models=False,
        )
        cfg1 = ai_svc.apply_config({"discord_virtual_mic": True, "discord_vc_listen": True})
        assert cfg1.discord_broadcast is True
        assert cfg1.discord_vc_listen is True
        cfg2 = ai_svc.apply_config({"discord_virtual_mic": False, "discord_vc_listen": True})
        assert cfg2.discord_broadcast is False
        assert cfg2.discord_vc_listen is False

    # 3. Smart listen-vs-speak gate (direct address, short banter, cooldown, prompt rules)
    bus = AIBus()
    llm = LocalLLMManager(bus=bus, config=AIConfig(discord_broadcast=True, discord_vc_listen=True))
    assert llm.should_consider_discord_vc_reply("yo", now=100.0) == (False, False)
    assert llm.should_consider_discord_vc_reply("wait what", now=100.0) == (False, False)
    assert llm.should_consider_discord_vc_reply("Hey AI, rate this clutch play!", now=100.0) == (
        True,
        True,
    )
    assert llm.should_consider_discord_vc_reply(
        "I think we should push point B right now", now=100.0
    ) == (True, False)
    llm._last_discord_vc_reply_ts = 100.0
    # Within 12s cooldown: general chatter stays quiet, direct address still answers immediately!
    assert llm.should_consider_discord_vc_reply(
        "Wait look at that tank over there", now=105.0
    ) == (False, False)
    assert llm.should_consider_discord_vc_reply("Yo bot what do you think?", now=105.0) == (
        True,
        True,
    )
    msgs_chatter = llm._build_chat_messages(
        "Did anyone see that?", source="discord_vc", direct_address=False
    )
    assert "[SKIP]" in msgs_chatter[0]["content"]
    assert msgs_chatter[-1]["content"] == "[Discord VC] Did anyone see that?"

    # 4. VoicePipeline echo guard + isolated discord_vc UserInputEvent emission
    received: list[UserInputEvent] = []
    bus.subscribe(UserInputEvent, received.append)

    class FakeVcWhisper:
        def transcribe(self, _audio: np.ndarray, **_kwargs: Any):
            return (
                [SimpleNamespace(text="Hey AI how are you?")],
                SimpleNamespace(language="en", language_probability=0.98),
            )

    router = PipeWireDiscordRouter(runner=lambda _cmd: 0)
    pipeline = VoicePipeline(
        bus=bus,
        config=AIConfig(voice_mode="vad"),
        router=router,
        stt=BilingualWhisperSTT(bus=bus, model=FakeVcWhisper()),
        audio_sink=NullAudioSink(),
        enable_live_mic=False,
    )
    # Use deterministic RMS fallback VAD for synthetic sine-wave speech frames
    pipeline._discord_vad = SileroVadDetector(
        model_path="/nonexistent/silero_vad.onnx",
        bus=None,
        threshold=0.60,
        min_silence_duration_ms=600,
        rms_threshold=0.035,
    )
    await pipeline.start()
    try:
        # Cannot enable VC listen while Discord Mic broadcast is OFF
        assert await pipeline.set_discord_vc_listen(True) is False
        assert await pipeline.set_discord_broadcast(True) is True
        assert await pipeline.set_discord_vc_listen(True) is True

        t = np.arange(VAD_FRAME_SAMPLES, dtype=np.float32) / float(SAMPLE_RATE_STT)
        voiced = (0.22 * np.sin(2.0 * np.pi * 220.0 * t)).astype(np.float32)
        silence = np.zeros(VAD_FRAME_SAMPLES, dtype=np.float32)

        # Echo guard: while AI is speaking, Discord VC frames are completely ignored
        pipeline._is_speaking = True
        for _ in range(18):
            await pipeline.feed_discord_vc_frame(voiced)
        assert pipeline._discord_vad.is_speaking is False
        pipeline._is_speaking = False
        pipeline._last_tts_end_ts = 0.0

        # Normal friend speech (>= 0.75s) -> transcribed & emitted with source="discord_vc"
        for _ in range(28):
            await pipeline.feed_discord_vc_frame(voiced)
        for _ in range(25):
            ev = await pipeline.feed_discord_vc_frame(silence)
            if ev is not None:
                break
        assert len(received) == 1
        assert received[0].source == "discord_vc"
        assert received[0].text == "Hey AI how are you?"

        # Natural opening wait: yields floor immediately if someone starts talking again
        pipeline._discord_vc_last_speech_ts = time.monotonic() - 2.0
        assert (
            await pipeline.wait_for_discord_vc_opening(
                min_quiet_s=1.0,
                max_wait_s=0.3,
                yield_on_new_speech=True,
                baseline_speech_ts=pipeline._discord_vc_last_speech_ts,
            )
            is True
        )
        baseline = pipeline._discord_vc_last_speech_ts
        pipeline._discord_vc_last_speech_ts = time.monotonic()  # New speech arrived mid-think!
        assert (
            await pipeline.wait_for_discord_vc_opening(
                min_quiet_s=0.1,
                max_wait_s=0.3,
                yield_on_new_speech=True,
                baseline_speech_ts=baseline,
            )
            is False
        )

        # Disabling Discord Mic automatically shuts off Discord VC Listener
        assert await pipeline.set_discord_broadcast(False) is False
        assert pipeline.discord_vc_listen is False
    finally:
        await pipeline.stop()

    # 4b. Strict language isolation: French VC chatter never leaks into direct English chat
    llm._append_discord_vc_history("user", "[Discord VC] Salut les gars, on joue à quoi ce soir ?")
    llm._append_discord_vc_history("assistant", "Salut tout le monde !")
    direct_msgs = llm._build_chat_messages(
        "Can you check what time the match starts today?", source="text", lang_hint="mixed"
    )
    assert "[USER_LANG_LOCK] en" in direct_msgs[0]["content"]
    assert all("[Discord VC]" not in m["content"] for m in direct_msgs)
    fr_msgs = llm._build_chat_messages(
        "Salut, tu peux vérifier la météo aujourd'hui ?", source="text", lang_hint="mixed"
    )
    assert "[USER_LANG_LOCK] fr" in fr_msgs[0]["content"]

    # 5. AvatarBridge defers [Discord VC] bubble until an actual reply streams (zero [SKIP] spam)
    _ensure_qt_app()
    bridge = AvatarBridge(bus=bus)
    ev_skip = UserInputEvent(text="Just background banter", source="discord_vc", turn_id="t-skip")
    bridge._on_user_input(ev_skip)
    assert len(bridge.chatMessages) == 0

    ev_reply = UserInputEvent(text="Hey AI say hi!", source="discord_vc", turn_id="t-reply")
    bridge._on_user_input(ev_reply)
    assert len(bridge.chatMessages) == 0
    await bridge._on_llm_chunk(
        LlmTokenChunkEvent(delta_text="Yo Discord, what's up!", turn_id="t-reply", is_final=True)
    )
    assert len(bridge.chatMessages) == 2
    assert bridge.chatMessages[0]["text"] == "[Discord VC] Hey AI say hi!"
    assert "Yo Discord" in bridge.chatMessages[1]["text"]

    # 6. SettingsHub.qml conditional DEV toggle compiles cleanly and is pure ASCII
    qml_path = AppPaths.SRC_DIR / "widgets" / "w09_settings_hub" / "SettingsHub.qml"
    src_text = qml_path.read_text(encoding="utf-8")
    assert all(ord(ch) <= 127 for ch in src_text)
    assert "discordVcListenCard" in src_text
    assert "Hear Discord VC & Reply" in src_text
    assert "SettingsService.discordVcListen" in src_text
    engine = QQmlEngine()
    engine.addImportPath(str(AppPaths.UI_DIR))
    comp = QQmlComponent(engine, QUrl.fromLocalFile(str(qml_path)))
    assert comp.status() == QQmlComponent.Status.Ready, f"SettingsHub.qml errors: {comp.errorString()}"


# ---------------------------------------------------------------------------
# 19. Qwen3-TTS Heavy-Gaming-Only Pause & Automatic VRAM Headroom Recovery
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_qwen_tts_stays_active_in_light_fullscreen_and_auto_recovers_vram(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ai_companion import AICompanionService
    from ai_companion.voice_pipeline import NullAudioSink, PipeWireDiscordRouter

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")

    class FakeQwenTts:
        def __init__(self) -> None:
            self.gaming_paused: bool = False
            self.is_running: bool = True
            self.is_ready: bool = True
            self.start_calls: int = 0
            self.pause_history: list[bool] = []

        def can_launch(self) -> bool:
            return True

        async def start(self, *, force: bool = False) -> bool:
            self.start_calls += 1
            self.is_running = True
            self.is_ready = True
            return True

        async def stop(self, *, close_session: bool = False) -> None:
            self.is_running = False
            self.is_ready = False

        async def set_gaming_paused(self, paused: bool) -> None:
            self.gaming_paused = bool(paused)
            self.pause_history.append(self.gaming_paused)
            if self.gaming_paused:
                await self.stop()
            else:
                await self.start(force=True)

    daemon = _make_daemon(tmp_path)
    svc = AICompanionService(
        daemon=daemon,
        voice_router=PipeWireDiscordRouter(runner=lambda _cmd: 0),
        audio_sink=NullAudioSink(),
        start_vault_watcher=False,
        start_dream_loop=False,
        start_vram_poller=False,
        stage_models=False,
    )
    fake_tts = FakeQwenTts()
    svc.qwen_tts = fake_tts

    # 1. Light fullscreen / screen recording (Gaming_1_5B with 2 GB free VRAM) MUST NOT pause Qwen3-TTS
    svc.llm_manager._other_vram_mb = 120
    await svc._on_llm_state_changed("Gaming_1_5B")
    await asyncio.sleep(0.02)
    assert fake_tts.gaming_paused is False
    assert fake_tts.is_ready is True

    # 2. Heavy gaming (HeavyGame_CPU / Paused_HeavyLoad) DOES pause Qwen3-TTS -> Kokoro fallback
    await svc._on_llm_state_changed("HeavyGame_CPU")
    assert fake_tts.gaming_paused is True
    assert fake_tts.is_ready is False

    # 3. Returning to Gaming_1_5B / Desktop with ample VRAM automatically revives Qwen3-TTS
    await svc._on_llm_vram_update("Gaming_1_5B", free_mb=2200, other_vram_mb=100)
    await asyncio.sleep(0.02)
    assert fake_tts.gaming_paused is False
    assert fake_tts.is_ready is True

    # 4. Transient crash/death while VRAM is free auto-recovers on next VRAM poll
    fake_tts.is_ready = False
    fake_tts.is_running = False
    before_starts = fake_tts.start_calls
    await svc._on_llm_vram_update("Gaming_1_5B", free_mb=2200, other_vram_mb=50)
    await asyncio.sleep(0.02)
    assert fake_tts.start_calls > before_starts
    assert fake_tts.is_ready is True


# ---------------------------------------------------------------------------
# 20. Media Track-Change Peek, Split Widgets Tab (Enable/Disable) & Tooltips
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_media_track_change_peek_modular_widgets_and_tooltips(tmp_path: Path) -> None:
    from core.daemon.slot_mutex import TopLeftSlotMutex
    from widgets.w06_music_player.mpris_client import MprisTrackState
    from widgets.w09_settings_hub.config_store import validate_and_normalize_config
    from widgets.w09_settings_hub.service import SettingsHubService

    _ensure_qt_app()
    daemon = _make_daemon(tmp_path)

    # 1. Media track-change IPC event fires on track transition (not initial empty->first)
    track_events: list[dict[str, Any]] = []

    async def _on_track(_topic: str, payload: dict[str, Any]) -> None:
        track_events.append(dict(payload))

    unsub = daemon.ipc_bus.subscribe("music_track_changed", _on_track)
    music_svc = MusicPlayerService(
        daemon=daemon,
        lyrics_cache_path=tmp_path / "lyrics_peek.db",
        art_cache_dir=tmp_path / "art_peek",
        enable_browser_bridge=False,
    )
    try:
        st1 = MprisTrackState(
            player_bus_name="org.mpris.MediaPlayer2.chromium",
            player_name="Chromium",
            playback_status="Playing",
            title="Track One",
            artist="Artist A",
            length_us=180_000_000,
        )
        await music_svc._on_mpris_state(st1)
        assert len(track_events) == 0  # Initial track does not flash on boot

        st2 = MprisTrackState(
            player_bus_name="org.mpris.MediaPlayer2.chromium",
            player_name="Chromium",
            playback_status="Playing",
            title="Track Two",
            artist="Artist B",
            length_us=210_000_000,
        )
        await music_svc._on_mpris_state(st2)
        assert len(track_events) == 1
        assert track_events[0]["title"] == "Track Two"
        assert track_events[0]["artist"] == "Artist B"

        # Empty metadata gap + Paused/buffering transition (Chromium Media-Next) must still emit once
        st_gap = MprisTrackState(
            player_bus_name="org.mpris.MediaPlayer2.chromium",
            player_name="Chromium",
            playback_status="Paused",
            title="",
            artist="",
        )
        await music_svc._on_mpris_state(st_gap)
        assert len(track_events) == 1

        st3_buf = MprisTrackState(
            player_bus_name="org.mpris.MediaPlayer2.chromium",
            player_name="Chromium",
            playback_status="Paused",
            title="Track Three",
            artist="Artist C",
            length_us=195_000_000,
        )
        await music_svc._on_mpris_state(st3_buf)
        assert len(track_events) == 2
        assert track_events[1]["title"] == "Track Three"

        # Subsequent Playing update for the same Track Three must not double-fire
        st3_play = MprisTrackState(
            player_bus_name="org.mpris.MediaPlayer2.chromium",
            player_name="Chromium",
            playback_status="Playing",
            title="Track Three",
            artist="Artist C",
            length_us=195_000_000,
        )
        await music_svc._on_mpris_state(st3_play)
        assert len(track_events) == 2
    finally:
        unsub()
        await music_svc.stop()

    # 2. Modular Widgets enable/disable config, service API & slot_mutex skipping
    norm = validate_and_normalize_config(
        {"enabled_widgets": {"02_anime_planning": False, "09_settings_hub": False}}
    )
    assert norm["enabled_widgets"]["02_anime_planning"] is False
    assert norm["enabled_widgets"]["06_music_player"] is True
    assert "09_settings_hub" not in norm["enabled_widgets"]

    mutex = TopLeftSlotMutex()
    mutex.set_disabled_slots({"02_anime_planning", "04_steam_releases"})
    assert mutex.active_slot_id == "03_osu_profile"
    assert await mutex.cycle(1) == "08_mailbox_notifications"
    assert await mutex.cycle(1) == "03_osu_profile"

    settings_svc = SettingsHubService(widget_id="09_settings_hub", daemon=daemon)
    assert settings_svc.bridge.totalWidgetsCount == 8
    assert settings_svc.bridge.enabledWidgetsCount == 8
    settings_svc.bridge.setWidgetEnabled("02_anime_planning", False)
    assert settings_svc.bridge.enabledWidgetsCount == 7
    assert settings_svc.bridge.topLeftDefaultSlot != "02_anime_planning"

    # 3. GlassTooltip & all widget QML files are pure ASCII and compile cleanly
    engine = QQmlEngine()
    engine.addImportPath(str(AppPaths.UI_DIR))
    qml_paths = [
        AppPaths.SRC_DIR / "core" / "ui" / "GlassTooltip.qml",
        AppPaths.SRC_DIR / "core" / "ui" / "TopLeftSlotPager.qml",
        AppPaths.SRC_DIR / "widgets" / "w01_clock_pomodoro" / "ClockWidget.qml",
        AppPaths.SRC_DIR / "widgets" / "w02_anime_planning" / "AnimeWidget.qml",
        AppPaths.SRC_DIR / "widgets" / "w03_osu_profile" / "OsuWidget.qml",
        AppPaths.SRC_DIR / "widgets" / "w04_steam_library" / "SteamWidget.qml",
        AppPaths.SRC_DIR / "widgets" / "w05_market_pepperstone" / "MarketWidget.qml",
        AppPaths.SRC_DIR / "widgets" / "w06_music_player" / "MusicWidget.qml",
        AppPaths.SRC_DIR / "widgets" / "w06_music_player" / "MusicFullscreenView.qml",
        AppPaths.SRC_DIR / "ai_companion" / "ui" / "AiCompanionWidget.qml",
        AppPaths.SRC_DIR / "widgets" / "w08_mailbox_notifications" / "MailboxWidget.qml",
        AppPaths.SRC_DIR / "widgets" / "w09_settings_hub" / "SettingsHub.qml",
    ]
    for qml_path in qml_paths:
        src_text = qml_path.read_text(encoding="utf-8")
        assert all(ord(ch) <= 127 for ch in src_text), f"Non-ASCII char in {qml_path}"
        if qml_path.name != "GlassTooltip.qml":
            assert "GlassTooltip" in src_text, f"Missing GlassTooltip in {qml_path.name}"
        comp = QQmlComponent(engine, QUrl.fromLocalFile(str(qml_path)))
        assert comp.status() == QQmlComponent.Status.Ready, f"QML errors in {qml_path}: {comp.errorString()}"


def test_fullscreen_media_peek_passthrough_and_hotspot_suppression() -> None:
    """Verify fullscreen media peek is click/hover-through, maximized/normal peek is interactible,
    and fullscreen hotspot suppression disables Wayland input regions & detects borderless fullscreen.
    """
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QGuiApplication

    from core.paths import AppPaths
    from core.ui.EdgeHotspotWindow import EdgeHotspotWindow
    from core.ui.LayerShellWindow import LayerShellWindow

    _app = QGuiApplication.instance() or QGuiApplication([])

    # 1. EdgeHotspotWindow suppression clears input mask + sets WindowTransparentForInput
    hs = EdgeHotspotWindow(zone="top_left", mode="edge_strip")
    try:
        hs.set_suppressed(True)
        assert hs._suppressed is True
        assert bool(hs.flags() & Qt.WindowType.WindowTransparentForInput) is True
        assert hs.mask().isEmpty() is True

        hs.set_suppressed(False)
        assert hs._suppressed is False
        assert bool(hs.flags() & Qt.WindowType.WindowTransparentForInput) is False
        assert hs.mask().isEmpty() is False
    finally:
        hs.hide()
        hs.deleteLater()

    # 2. LayerShellWindow.setFullscreenPassthrough toggles transparent-for-input + empty mask cleanly
    win = LayerShellWindow(
        widget_id="06_music_player",
        anchor="bottom_left",
        qml_entry=AppPaths.SRC_DIR / "widgets" / "w06_music_player" / "MusicWidget.qml",
        surface_size=(520, 240),
        theme_tokens={},
    )
    try:
        win.updateInputRects([{"x": 0, "y": 0, "width": 260, "height": 96}])
        assert win.fullscreen_passthrough is False
        assert bool(win.flags() & Qt.WindowType.WindowTransparentForInput) is False
        assert win.mask().isEmpty() is False

        win.setFullscreenPassthrough(True)
        assert win.fullscreen_passthrough is True
        assert bool(win.flags() & Qt.WindowType.WindowTransparentForInput) is True
        assert win.mask().isEmpty() is True

        # Restoring for maximized/normal peek makes the surface interactible again
        win.setFullscreenPassthrough(False)
        assert win.fullscreen_passthrough is False
        assert bool(win.flags() & Qt.WindowType.WindowTransparentForInput) is False
        assert win.mask().isEmpty() is False
    finally:
        win.hide()
        win.deleteLater()

    # 3. KWin tracker detects native fullScreen, Spectacle capture overlay & borderless games
    # while excluding maximized CSD desktop apps, and edge_strip uses LayerTop (never LayerOverlay)
    kwin_js = (AppPaths.SRC_DIR / "core" / "kwin_tracker" / "main.js").read_text(encoding="utf-8")
    assert "function isWindowFullscreen(win)" in kwin_js
    assert "function isFullscreenCaptureOverlay(win)" in kwin_js
    assert "spectacle" in kwin_js
    assert "win.noBorder" in kwin_js
    assert "win.noBorderChanged" in kwin_js
    assert "DESKTOP_CSD_TOKENS" in kwin_js
    assert "BORDERLESS_GAME_TOKENS" in kwin_js

    edge_src = (AppPaths.SRC_DIR / "core" / "ui" / "EdgeHotspotWindow.py").read_text(encoding="utf-8")
    assert "_LAYER_OVERLAY" not in edge_src
    assert "_LAYER_TOP" in edge_src

    # 4. main.py wires fullscreen non-interactible peek, target-monitor fullscreen scoping,
    #    and CoreDaemon preserves per-window fullscreen_rects for multi-monitor isolation
    main_src = (AppPaths.SRC_DIR / "main.py").read_text(encoding="utf-8")
    assert "music_win.setFullscreenPassthrough(True)" in main_src
    assert "music_win.setFullscreenPassthrough(False)" in main_src
    assert "_zone_has_enabled_widget" in main_src
    assert "_has_fullscreen_on_target_screen" in main_src

    daemon_src = (AppPaths.SRC_DIR / "core" / "daemon" / "daemon.py").read_text(encoding="utf-8")
    assert "self._fullscreen_rects" in daemon_src
    assert '"fullscreen_rects"' in daemon_src


def test_rebuilt_tray_context_menu_krunner_shortcuts_and_widget_hover_submenu() -> None:
    """Verify rebuilt tray menu has working KRunner actions, late-bound Quit/Restart callbacks,
    and a live Display Widget hover submenu for every individual widget.
    """
    import os
    import subprocess
    import sys

    from core.paths import AppPaths

    probe = """
from PySide6.QtWidgets import QApplication, QSystemTrayIcon
from widgets.w09_settings_hub.config_store import WIDGET_LABELS, TrayMenuController

app = QApplication([])
QSystemTrayIcon.isSystemTrayAvailable = staticmethod(lambda: True)
QSystemTrayIcon.show = lambda self: None

calls = []
widget_states = {
    wid: {"enabled": wid != "04_steam_releases", "visible": wid == "06_music_player"}
    for wid in WIDGET_LABELS
}
all_visible = [False]

ctrl = TrayMenuController(
    on_open_settings=lambda: calls.append(("open_settings", None)),
    on_toggle_all=lambda: calls.append(("toggle_all", None)),
    on_reload_kwin=lambda: calls.append(("reload_kwin", None)),
    on_restart=lambda: calls.append(("restart", None)),
    on_quit=None,
)
try:
    assert ctrl.setup() is True
    assert ctrl._menu is not None
    assert ctrl._widgets_submenu is not None
    assert ctrl._widgets_submenu.title() == "Display Widget"
    assert set(ctrl._widget_actions.keys()) == set(WIDGET_LABELS.keys())

    ctrl.set_callbacks(
        on_toggle_widget=lambda wid: calls.append(("toggle_widget", wid)),
        on_quit=lambda: calls.append(("quit", None)),
        get_widget_states=lambda: widget_states,
        get_all_visible=lambda: all_visible[0],
    )

    assert ctrl._widget_actions["06_music_player"].isChecked() is True
    assert ctrl._widget_actions["06_music_player"].isEnabled() is True
    assert ctrl._widget_actions["04_steam_releases"].isEnabled() is False
    assert "(Disabled)" in ctrl._widget_actions["04_steam_releases"].text()

    ctrl._widget_actions["01_clock_pomodoro"].trigger()
    assert ("toggle_widget", "01_clock_pomodoro") in calls

    top_actions = {a.text(): a for a in ctrl._menu.actions() if not a.isSeparator()}
    for expected in (
        "Open Settings Hub",
        "Display Widget",
        "Toggle All Widgets",
        "Reload KWin Tracker",
        "Restart Shapeless",
        "Stop Shapeless",
    ):
        assert expected in top_actions, f"Missing tray item: {expected}"

    top_actions["Open Settings Hub"].trigger()
    top_actions["Toggle All Widgets"].trigger()
    top_actions["Reload KWin Tracker"].trigger()
    top_actions["Restart Shapeless"].trigger()
    top_actions["Stop Shapeless"].trigger()

    fired = [name for name, _arg in calls]
    assert fired == ["toggle_widget", "open_settings", "toggle_all", "reload_kwin", "restart", "quit"], fired
finally:
    ctrl.teardown()
"""
    env = dict(os.environ)
    env["PYTHONPATH"] = str(AppPaths.SRC_DIR)
    env["QT_QPA_PLATFORM"] = "offscreen"
    proc = subprocess.run(
        [sys.executable, "-c", probe],
        env=env,
        capture_output=True,
        text=True,
        timeout=15.0,
        check=False,
    )
    assert proc.returncode == 0, f"Tray menu test failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"


