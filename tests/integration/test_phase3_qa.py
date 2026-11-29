"""Phase 3 System Integration QA suite covering Section 4 of EXECUTION_ROADMAP.md.

Runs all 8 cross-widget integration scenarios inside a single live CoreDaemon
with isolated temporary XDG directories under QT_QPA_PLATFORM=offscreen.
"""
from __future__ import annotations

import asyncio
import json
import re
import sys
import tempfile
import time
from collections.abc import AsyncIterator
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import pytest_asyncio
from PySide6.QtCore import QObject, QPoint, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlComponent, QQmlEngine
from PySide6.QtQuick import QQuickItem, QQuickView

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SRC_DIR = PROJECT_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from ai_companion import AICompanionService  # noqa: E402
from ai_companion.bus import (  # noqa: E402
    AvatarStateEvent,
    TtsSpeakClauseEvent,
    UserInputEvent,
)
from ai_companion.llm_manager import (  # noqa: E402
    MAX_SHM_CAP_BYTES,
    LlamaServerProcess,
    ShmModelStager,
)
from ai_companion.voice_pipeline import NullAudioSink  # noqa: E402
from core.daemon.daemon import CoreDaemon  # noqa: E402
from core.daemon.secrets_vault import InMemorySecretBackend, SecretsVault  # noqa: E402
from core.daemon.slot_mutex import DEFAULT_TOP_LEFT_SLOTS  # noqa: E402
from core.daemon.wallpaper_provider import WallpaperProvider  # noqa: E402
from core.paths import AppPaths, load_design_tokens  # noqa: E402
from core.ui.LayerShellWindow import AppPathsContext, LayerShellWindow  # noqa: E402
from widgets.w01_clock_pomodoro.service import ClockPomodoroService  # noqa: E402
from widgets.w03_osu_profile.service import OsuWidgetService  # noqa: E402
from widgets.w04_steam_library.service import SteamWidgetService  # noqa: E402
from widgets.w05_market_pepperstone.service import MarketWidgetService  # noqa: E402
from widgets.w06_music_player.service import MusicPlayerService  # noqa: E402
from widgets.w08_mailbox_notifications.imap_watcher import MailMessage  # noqa: E402
from widgets.w08_mailbox_notifications.notif_listener import Urgency  # noqa: E402
from widgets.w08_mailbox_notifications.service import MailboxWidgetService  # noqa: E402
from widgets.w09_settings_hub.config_store import SecretInConfigError  # noqa: E402
from widgets.w09_settings_hub.service import SettingsHubService  # noqa: E402

pytestmark = pytest.mark.asyncio(loop_scope="module")

ALL_9_WIDGET_IDS: tuple[str, ...] = (
    "01_clock_pomodoro",
    "02_anime_planning",
    "03_osu_profile",
    "04_steam_releases",
    "05_market_portfolio",
    "06_music_player",
    "07_ai_assistant",
    "08_mailbox_notifications",
    "09_settings_hub",
)

EXPECTED_CONTEXT_BRIDGES: dict[str, str] = {
    "01_clock_pomodoro": "ClockService",
    "02_anime_planning": "AnimeService",
    "03_osu_profile": "OsuService",
    "04_steam_releases": "SteamService",
    "05_market_portfolio": "MarketService",
    "06_music_player": "MusicService",
    "07_ai_assistant": "AiCompanionBridge",
    "08_mailbox_notifications": "MailboxService",
    "09_settings_hub": "SettingsService",
}


async def _wait_for(predicate: Any, timeout: float = 3.0, interval: float = 0.01) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        await asyncio.sleep(interval)
    assert predicate(), f"Condition did not become True within {timeout:.2f}s"


@pytest.fixture(scope="module")
def qapp() -> QGuiApplication:
    return QGuiApplication.instance() or QGuiApplication([])


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def live_daemon(qapp: QGuiApplication) -> AsyncIterator[CoreDaemon]:
    """Single live CoreDaemon with temp XDG dirs running all 9 widgets."""
    with tempfile.TemporaryDirectory(prefix="smart_widgets_qa_") as tmp_str:
        tmp_path = Path(tmp_str)
        mp = pytest.MonkeyPatch()
        mp.setenv("QT_QPA_PLATFORM", "offscreen")
        mp.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg_config"))
        mp.setenv("XDG_DATA_HOME", str(tmp_path / "xdg_data"))
        mp.setenv("XDG_RUNTIME_DIR", str(tmp_path / "xdg_runtime"))

        daemon = CoreDaemon(
            socket_path=tmp_path / "xdg_runtime" / "smart_widgets.sock",
            config_path=tmp_path / "xdg_config" / "smart-widgets" / "config.json",
        )
        daemon.secrets_vault = SecretsVault(backend=InMemorySecretBackend())
        daemon.discover_plugins()
        await daemon.start()
        try:
            yield daemon
        finally:
            if daemon.services or daemon.ipc_bus.is_running:
                await daemon.stop()
            mp.undo()


class TestPhase3SystemIntegrationQA:
    """Section 4 Phase 3 QA Suite on a single live CoreDaemon."""

    # ------------------------------------------------------------------
    # 1. All-9-Widgets Discovery & Lifecycle
    # ------------------------------------------------------------------
    async def test_01_all_9_widgets_discovery_and_lifecycle(
        self, qapp: QGuiApplication, live_daemon: CoreDaemon
    ) -> None:
        """CoreDaemon discovers and starts all 9 widgets with valid QML & QObject bridges."""
        assert sorted(live_daemon.plugins.keys()) == sorted(ALL_9_WIDGET_IDS)
        assert sorted(live_daemon.services.keys()) == sorted(ALL_9_WIDGET_IDS)
        assert live_daemon.ipc_bus.is_running is True

        for wid in ALL_9_WIDGET_IDS:
            plugin = live_daemon.plugins[wid]
            svc = live_daemon.services[wid]

            assert plugin.qml_entry.exists(), f"Missing QML entry for {wid}: {plugin.qml_entry}"

            ctx = svc.get_qml_context_objects()
            expected_key = EXPECTED_CONTEXT_BRIDGES[wid]
            assert expected_key in ctx, f"{wid} missing context key {expected_key}"
            assert isinstance(ctx[expected_key], QObject), (
                f"{wid} bridge {expected_key} is not a QObject"
            )

            win = LayerShellWindow(
                widget_id=plugin.widget_id,
                anchor=plugin.anchor,
                qml_entry=plugin.qml_entry,
                surface_size=plugin.surface_size or plugin.expanded_size,
                theme_tokens=live_daemon.theme_tokens,
                wallpaper_provider=WallpaperProvider(),
                extra_context=ctx,
            )
            try:
                errors = [e.toString() for e in win.errors()]
                assert errors == [], f"QML compile errors in {wid}: {errors}"
                assert win.status() == QQuickView.Status.Ready
                assert win.rootObject() is not None
            finally:
                win.close()
                win.deleteLater()

    # ------------------------------------------------------------------
    # 2. Dual-Mode Optical & Single-Surface Click-Through
    # ------------------------------------------------------------------
    async def test_02_dual_mode_optical_and_single_surface_click_through(
        self, qapp: QGuiApplication, live_daemon: CoreDaemon
    ) -> None:
        """glass_mitosis.frag.qsb compiles; W1/W1c/W2/W3 QRegion masking & fullscreen passthrough work."""
        qsb_path = AppPaths.SHADERS_DIR / "glass_mitosis.frag.qsb"
        assert qsb_path.exists(), "Missing compiled glass_mitosis.frag.qsb"
        assert qsb_path.stat().st_size > 1024

        # Compile RefractivePanel.qml via QQmlComponent and verify optical pipeline constants
        engine = QQmlEngine()
        engine.addImportPath(str(AppPaths.UI_DIR))
        engine.addImageProvider("wallpaper", WallpaperProvider())
        engine.rootContext().setContextProperty("AppPaths", AppPathsContext())
        engine.rootContext().setContextProperty("ThemeTokens", live_daemon.theme_tokens)
        engine.rootContext().setContextProperty("WidgetId", "qa_optical_panel")

        comp = QQmlComponent(engine, QUrl.fromLocalFile(str(AppPaths.UI_DIR / "RefractivePanel.qml")))
        assert [e.toString() for e in comp.errors()] == []
        panel = comp.create()
        assert panel is not None
        try:
            assert pytest.approx(float(panel.property("bgBlur")), abs=1e-4) == 0.120
            assert pytest.approx(float(panel.property("edgeBlur")), abs=1e-4) == 0.215
            assert pytest.approx(float(panel.property("saturation")), abs=1e-4) == 1.40
            assert pytest.approx(float(panel.property("contrast")), abs=1e-4) == 1.15
            assert pytest.approx(float(panel.property("gain")), abs=1e-4) == 0.65
            assert float(panel.property("cornerRadius")) == 25.0

            shader_items = [
                c for c in panel.childItems() if c.property("u_mode") is not None
            ]
            assert len(shader_items) == 1
            shader = shader_items[0]
            assert float(shader.property("u_mode")) == 0.0

            panel.setProperty("isCompact", True)
            assert float(shader.property("u_mode")) == 1.0
        finally:
            panel.deleteLater()

        # Verify LayerShellWindow QRegion click-through masking across W1 / W1c / W2 / W3
        ai_plugin = live_daemon.plugins["07_ai_assistant"]
        ai_svc = live_daemon.services["07_ai_assistant"]
        assert isinstance(ai_svc, AICompanionService)

        win = LayerShellWindow(
            widget_id=ai_plugin.widget_id,
            anchor=ai_plugin.anchor,
            qml_entry=ai_plugin.qml_entry,
            surface_size=ai_plugin.surface_size or (901, 846),
            theme_tokens=live_daemon.theme_tokens,
            wallpaper_provider=WallpaperProvider(),
            extra_context=ai_svc.get_qml_context_objects(),
        )
        try:
            assert [e.toString() for e in win.errors()] == []

            # W1 only (405x720 at (0,0) on 901x846 surface)
            w1_mask = win.mask()
            assert not w1_mask.isEmpty()
            assert w1_mask.contains(QPoint(200, 360))
            assert not w1_mask.contains(QPoint(600, 360))  # W2 closed -> transparent click-through
            assert not w1_mask.contains(QPoint(200, 780))  # W3 closed -> transparent click-through

            # Open W2 (421..901, 0..720) and W3 (0..405, 736..846) with 16px Mitosis gaps
            ai_svc.avatar_bridge.openArtifact("# QA Mitosis", "QA Artifact")
            ai_svc.avatar_bridge.toggleTelemetry()
            await _wait_for(
                lambda: win.mask().contains(QPoint(600, 360))
                and win.mask().contains(QPoint(200, 780))
            )
            mitosis_mask = win.mask()
            assert mitosis_mask.contains(QPoint(200, 360))  # inside W1
            assert mitosis_mask.contains(QPoint(600, 360))  # inside W2
            assert mitosis_mask.contains(QPoint(200, 780))  # inside W3
            assert not mitosis_mask.contains(QPoint(413, 360))  # 16px horizontal Mitosis gap (405..421)
            assert not mitosis_mask.contains(QPoint(200, 728))  # 16px vertical Mitosis gap (720..736)
            assert not mitosis_mask.contains(QPoint(600, 780))  # empty corner outside W2 & W3

            # W1c compact mode promotion -> LayerTop + KWin compositor effects disabled on applets
            ai_svc.avatar_bridge.setCompactMode(True)
            await _wait_for(lambda: win.property("layerShellLayer") == "top")
            contrast_meta = win.property("kwinBackgroundContrast")
            assert contrast_meta["enabled"] is False
            assert pytest.approx(contrast_meta["contrast"], abs=1e-4) == 1.15
            assert pytest.approx(contrast_meta["intensity"], abs=1e-4) == 0.65
            assert pytest.approx(contrast_meta["saturation"], abs=1e-4) == 1.40
            assert win.mask().contains(QPoint(100, 50))
            assert not win.mask().contains(QPoint(600, 360))

            # Fullscreen game passthrough -> empty QRegion
            win.setFullscreenPassthrough(True)
            assert win.mask().isEmpty()
            win.setFullscreenPassthrough(False)
            assert not win.mask().isEmpty()

            # Restore clean expanded W1 state
            ai_svc.avatar_bridge.setCompactMode(False)
            if ai_svc.avatar_bridge.artifactOpen:
                ai_svc.avatar_bridge.toggleArtifactDrawer()
            if ai_svc.avatar_bridge.telemetryOpen:
                ai_svc.avatar_bridge.toggleTelemetry()
            await _wait_for(
                lambda: not ai_svc.avatar_bridge.telemetryOpen
                and not ai_svc.avatar_bridge.artifactOpen
                and not ai_svc.avatar_bridge.isCompact
            )
            await _wait_for(lambda: not live_daemon.spatial_manager.is_tucked("06_music_player"))
        finally:
            if ai_svc.avatar_bridge.telemetryOpen:
                ai_svc.avatar_bridge.toggleTelemetry()
                await asyncio.sleep(0.05)
            ai_svc.avatar_bridge.setCompactMode(False)
            win.close()
            win.deleteLater()

    # ------------------------------------------------------------------
    # 3. Top-Left 4-Widget Mutex & Pager
    # ------------------------------------------------------------------
    async def test_03_top_left_mutex_pager_and_focus_dnd(
        self, live_daemon: CoreDaemon
    ) -> None:
        """Top-Left 4 slots cycle with strictly 1 visible + focus_dnd suppresses non-urgent preemption."""
        layout_cmds: list[dict[str, Any]] = []
        unsub = live_daemon.ipc_bus.subscribe(
            "layout_cmd", lambda _t, p: layout_cmds.append(p)
        )
        try:
            mutex = live_daemon.slot_mutex
            clock_svc = live_daemon.services["01_clock_pomodoro"]
            mailbox_svc = live_daemon.services["08_mailbox_notifications"]
            assert isinstance(clock_svc, ClockPomodoroService)
            assert isinstance(mailbox_svc, MailboxWidgetService)

            # Activate starting slot & cycle forward through all 4 slots
            await mutex.activate("02_anime_planning", reason="manual")
            visited: list[str] = [mutex.active_slot_id]
            for _ in range(len(DEFAULT_TOP_LEFT_SLOTS)):
                layout_cmds.clear()
                nxt = await mutex.cycle(1)
                visited.append(nxt)

                # Strictly 1 visible Top-Left slot at a time
                assert len(mutex.visible_widgets) == 1
                assert mutex.visible_widgets == [nxt]
                pager = mutex.get_pager_state()
                active_entries = [s for s in pager["slots"] if s["active"]]
                assert len(active_entries) == 1
                assert active_entries[0]["widget_id"] == nxt

                visible_cmds = [
                    c["widget_id"]
                    for c in layout_cmds
                    if c["widget_id"] in DEFAULT_TOP_LEFT_SLOTS and c["mode"] == "visible"
                ]
                hidden_cmds = [
                    c["widget_id"]
                    for c in layout_cmds
                    if c["widget_id"] in DEFAULT_TOP_LEFT_SLOTS and c["mode"] == "hidden_mutex"
                ]
                assert visible_cmds == [nxt]
                assert len(hidden_cmds) == 3

            assert visited == [
                "02_anime_planning",
                "03_osu_profile",
                "04_steam_releases",
                "08_mailbox_notifications",
                "02_anime_planning",
            ]
            # Backward cycle check
            assert await mutex.cycle(-1) == "08_mailbox_notifications"
            assert await mutex.activate("02_anime_planning", reason="manual") == "02_anime_planning"

            # Start Pomodoro FOCUS -> broadcasts focus_dnd=True to slot_mutex & 08 Mailbox
            await clock_svc.start_focus()
            await _wait_for(lambda: mailbox_svc.bridge.focusDnd is True)
            assert mutex._focus_dnd is True

            # Non-urgent mail/preemption suppressed during focus_dnd
            normal_mail = MailMessage(
                uid="u-normal",
                account_id="primary",
                sender="newsletter@example.com",
                sender_email="newsletter@example.com",
                subject="Weekly Digest",
                preview="Non urgent mail",
                body="Non urgent mail body",
                received_at=time.time(),
                unread=True,
                urgent=False,
            )
            await mailbox_svc._on_new_mail(normal_mail)
            assert mutex.active_slot_id == "02_anime_planning"

            accepted_normal = await mutex.preempt_temporarily(
                "08_mailbox_notifications", duration_s=0.05, urgent=False
            )
            assert accepted_normal is False
            assert mutex.active_slot_id == "02_anime_planning"

            # CRITICAL urgency bypasses focus_dnd and preempts temporarily, then reverts
            accepted_critical = await mutex.preempt_temporarily(
                "08_mailbox_notifications", duration_s=0.05, urgent=True
            )
            assert accepted_critical is True
            assert mutex.active_slot_id == "08_mailbox_notifications"
            await _wait_for(lambda: mutex.active_slot_id == "02_anime_planning", timeout=1.0)

            # Notification listener also drops NORMAL popup during focus_dnd while allowing CRITICAL
            _, allow_normal = await mailbox_svc.notif_listener.ingest_notification(
                app_name="System", summary="Normal", body="ok", urgency=Urgency.NORMAL
            )
            assert allow_normal is False
            assert mutex.active_slot_id == "02_anime_planning"

            _, allow_crit = await mailbox_svc.notif_listener.ingest_notification(
                app_name="Battery", summary="CRITICAL", body="2%", urgency=Urgency.CRITICAL
            )
            assert allow_crit is True
            assert mutex.active_slot_id == "08_mailbox_notifications"

            # Cancel 8s revert timer cleanly and reset Pomodoro so focus_dnd clears
            await mutex.activate("02_anime_planning", reason="manual")
            await clock_svc.reset()
            await _wait_for(lambda: mailbox_svc.bridge.focusDnd is False)
            assert mutex._focus_dnd is False
        finally:
            unsub()

    # ------------------------------------------------------------------
    # 4. All 4 Inter-Zone SpatialManager Auto-Tuck Rules Live
    # ------------------------------------------------------------------
    async def test_04_all_4_spatial_manager_auto_tuck_rules_live(
        self, live_daemon: CoreDaemon
    ) -> None:
        """All 4 SpatialManager auto-tuck rules + ref-counted dual tuck work live."""
        spatial = live_daemon.spatial_manager
        clock_svc = live_daemon.services["01_clock_pomodoro"]
        osu_svc = live_daemon.services["03_osu_profile"]
        steam_svc = live_daemon.services["04_steam_releases"]
        market_svc = live_daemon.services["05_market_portfolio"]
        music_svc = live_daemon.services["06_music_player"]
        ai_svc = live_daemon.services["07_ai_assistant"]

        assert isinstance(clock_svc, ClockPomodoroService)
        assert isinstance(osu_svc, OsuWidgetService)
        assert isinstance(steam_svc, SteamWidgetService)
        assert isinstance(market_svc, MarketWidgetService)
        assert isinstance(music_svc, MusicPlayerService)
        assert isinstance(ai_svc, AICompanionService)

        # Rule 1: 07 AI W3 toggle -> auto-tucks 06 Music to mini_tucked & restores on close
        assert music_svc.is_compact is False
        ai_svc.avatar_bridge.toggleTelemetry()
        await _wait_for(lambda: spatial.is_tucked("06_music_player"))
        assert spatial.get_widget_mode("06_music_player") == "mini_tucked"
        assert music_svc.layout_mode == "mini_tucked"
        assert music_svc.is_compact is True

        ai_svc.avatar_bridge.toggleTelemetry()
        await _wait_for(lambda: not spatial.is_tucked("06_music_player"))
        assert spatial.get_widget_mode("06_music_player") == "expanded"
        assert music_svc.layout_mode == "expanded"
        assert music_svc.is_compact is False

        # Rule 2: 05 Market expand / W2 -> auto-tucks 01 Clock to mini_tucked & restores on close
        assert clock_svc.bridge.isCompact is False
        await market_svc.set_graph_expanded(True)
        assert spatial.is_tucked("01_clock_pomodoro") is True
        assert spatial.get_widget_mode("01_clock_pomodoro") == "mini_tucked"
        assert clock_svc.bridge.isCompact is True

        await market_svc.set_graph_expanded(False)
        assert spatial.is_tucked("01_clock_pomodoro") is False
        assert clock_svc.bridge.isCompact is False

        # Rule 3: 04 Steam dual-down -> auto-tucks 07 AI to mini_tucked & restores on close
        await live_daemon.slot_mutex.activate("04_steam_releases", reason="manual")
        assert ai_svc.avatar_bridge.isCompact is False
        await steam_svc.set_mitosis_open(True)
        assert spatial.is_tucked("07_ai_assistant") is True
        assert spatial.get_widget_mode("07_ai_assistant") == "mini_tucked"
        assert ai_svc.avatar_bridge.isCompact is True
        assert ai_svc.is_forced_tucked is True

        await steam_svc.set_mitosis_open(False)
        assert spatial.is_tucked("07_ai_assistant") is False
        assert ai_svc.avatar_bridge.isCompact is False
        assert ai_svc.is_forced_tucked is False

        # Rule 4: 03 osu! W2 hover -> auto-tucks 01 Clock to mini_tucked & restores on close
        await live_daemon.slot_mutex.activate("03_osu_profile", reason="manual")
        assert clock_svc.bridge.isCompact is False
        await osu_svc.set_w2_open(True)
        assert spatial.is_tucked("01_clock_pomodoro") is True
        assert clock_svc.bridge.isCompact is True

        await osu_svc.set_w2_open(False)
        assert spatial.is_tucked("01_clock_pomodoro") is False
        assert clock_svc.bridge.isCompact is False

        # Reference-counted dual tuck: 05 Market AND 03 osu! W2 both open
        await market_svc.set_expanded(True)
        await osu_svc.set_w2_open(True)
        assert spatial.is_tucked("01_clock_pomodoro") is True
        assert clock_svc.bridge.isCompact is True

        # Closing 03 osu! W2 alone keeps 01 Clock tucked because 05 Market still holds a ref
        await osu_svc.set_w2_open(False)
        assert spatial.is_tucked("01_clock_pomodoro") is True
        assert clock_svc.bridge.isCompact is True

        # Closing 05 Market releases the final ref and restores 01 Clock
        await market_svc.set_expanded(False)
        assert spatial.is_tucked("01_clock_pomodoro") is False
        assert clock_svc.bridge.isCompact is False

    # ------------------------------------------------------------------
    # 5. Fullscreen Gaming & VRAM Hot-Swap
    # ------------------------------------------------------------------
    async def test_05_fullscreen_gaming_and_vram_hotswap(
        self, live_daemon: CoreDaemon
    ) -> None:
        """osu! fullscreen swaps 07 AI Desktop 3B -> Gaming 1.5B, enables audio bypass & blocks 14B Dream."""
        ai_svc = live_daemon.services["07_ai_assistant"]
        assert isinstance(ai_svc, AICompanionService)

        # Ensure deterministic Desktop_3B starting state
        ai_svc.llm_manager._vram_provider = lambda: (2400, 4096)  # type: ignore[assignment]
        await ai_svc.llm_manager._swap_to("Desktop_3B")
        assert ai_svc.llm_manager.state == "Desktop_3B"

        fs_events: list[dict[str, Any]] = []
        unsub = live_daemon.ipc_bus.subscribe(
            "fullscreen_changed", lambda _t, p: fs_events.append(p)
        )
        try:
            await live_daemon.handle_kwin_geometry_update(
                rects=[{"x": 0, "y": 0, "w": 2560, "h": 1440}],
                is_fullscreen=True,
                active_app_class="osu!",
            )

            assert ai_svc.llm_manager.state == "Gaming_1_5B"
            assert ai_svc.llm_manager.is_fullscreen is True
            assert len(fs_events) == 1
            assert fs_events[0]["is_fullscreen"] is True
            assert fs_events[0]["is_osu"] is True

            # AudioCoordinator skips ai_tts ducking while osu! fullscreen is active
            assert live_daemon.audio_coordinator._osu_fullscreen is True
            assert await live_daemon.audio_coordinator.request_duck("ai_tts", 0.30, 180) == 1.0

            # 14B Dream Gardener stays suspended during fullscreen gaming
            assert ai_svc.llm_manager.can_run_dream() is False
            dream_res = await ai_svc.run_dream_cycle(idle_seconds=120.0, ensure_server=True)
            assert dream_res.ran is False
        finally:
            # Exit fullscreen cleanly so subsequent tests have normal desktop state
            await live_daemon.handle_kwin_geometry_update(
                rects=[],
                is_fullscreen=False,
                active_app_class="",
            )
            ai_svc.llm_manager._cancel_upgrade_timer()
            await ai_svc.llm_manager._swap_to("Desktop_3B")
            unsub()
            assert live_daemon.audio_coordinator._osu_fullscreen is False

    # ------------------------------------------------------------------
    # 6. Bilingual Franglais Voice + Audio Ducking + Bust Clearance
    # ------------------------------------------------------------------
    async def test_06_bilingual_franglais_voice_ducking_and_bust_clearance(
        self, qapp: QGuiApplication, live_daemon: CoreDaemon
    ) -> None:
        """Franglais UserInputEvent -> tag strip -> Kokoro FR/EN -> 06 Music duck 0.30 -> 60Hz RMS & Y=280."""
        ai_svc = live_daemon.services["07_ai_assistant"]
        music_svc = live_daemon.services["06_music_player"]
        assert isinstance(ai_svc, AICompanionService)
        assert isinstance(music_svc, MusicPlayerService)

        # Configure fast deterministic headless audio sink for E2E voice pipeline
        sink = NullAudioSink(record=True)
        orig_sink = ai_svc.voice_pipeline._audio_sink
        orig_interval = ai_svc.voice_pipeline._chunk_interval_s
        orig_tail = ai_svc.voice_pipeline._duck_release_tail_ms
        orig_synth = ai_svc.voice_pipeline._tts.synthesize

        ai_svc.voice_pipeline._audio_sink = sink
        ai_svc.voice_pipeline._chunk_interval_s = 0.001
        ai_svc.voice_pipeline._duck_release_tail_ms = 20.0

        clauses: list[TtsSpeakClauseEvent] = []
        avatar_events: list[AvatarStateEvent] = []
        duck_events: list[dict[str, Any]] = []
        music_duck_gains: list[float] = []
        synthesized_calls: list[tuple[str, str, str]] = []

        def _spy_synth(text: str, lang: str = "en") -> np.ndarray:
            voice_name, _, _ = ai_svc.voice_pipeline._tts.resolve_voice(lang)
            synthesized_calls.append((text, lang, voice_name))
            return orig_synth(text, lang)

        orig_apply_duck = music_svc.apply_duck_gain

        async def _spy_apply_duck(gain: float) -> float:
            music_duck_gains.append(gain)
            return await orig_apply_duck(gain)

        ai_svc.voice_pipeline._tts.synthesize = _spy_synth  # type: ignore[method-assign]
        music_svc.apply_duck_gain = _spy_apply_duck  # type: ignore[method-assign]
        unsub_clause = ai_svc.bus.subscribe(TtsSpeakClauseEvent, clauses.append)
        unsub_avatar = ai_svc.bus.subscribe(AvatarStateEvent, avatar_events.append)
        unsub_duck = live_daemon.ipc_bus.subscribe(
            "audio_duck_changed", lambda _t, p: duck_events.append(p)
        )
        try:
            franglais_input = UserInputEvent(
                text="Salut ! Check the osu! rank please, et dis-moi si j'ai des mails.",
                lang_hint="mixed",
                source="voice",
                turn_id="qa-franglais-turn",
            )
            await ai_svc.bus.publish(franglais_input)
            await ai_svc.voice_pipeline.wait_until_idle(timeout=4.0)
            # Let tail release settle cleanly
            await _wait_for(lambda: abs(live_daemon.audio_coordinator.current_gain - 1.0) < 1e-6)

            # 1. Control tags stripped from displayed assistant chat message
            assert len(ai_svc.avatar_bridge.chatMessages) >= 1
            last_msg = ai_svc.avatar_bridge.chatMessages[-1]
            assert "[emote:" not in last_msg["text"]
            assert "[fr]" not in last_msg["text"]
            assert "[en]" not in last_msg["text"]
            assert ai_svc.avatar_bridge.currentEmote == "joy"

            # 2. Bilingual FR/EN clause splitting & Kokoro voice selection (ff_siwis / af_heart)
            assert any(c.lang == "fr" for c in clauses)
            assert any(c.lang == "en" for c in clauses)
            assert any(lang == "fr" and voice == "ff_siwis" for _, lang, voice in synthesized_calls)
            assert any(lang == "en" and voice == "af_heart" for _, lang, voice in synthesized_calls)

            # 3. AudioCoordinator ducked 06 Music to 0.30 then restored to 1.0
            assert any(abs(ev.get("gain", 1.0) - 0.30) < 1e-6 for ev in duck_events)
            assert any(abs(g - 0.30) < 1e-6 for g in music_duck_gains)
            assert abs(music_svc.duck_gain - 1.0) < 1e-6

            # 4. 60 Hz RMS chunks drove AvatarBridge lip-sync without crashing
            assert len(sink.chunks) > 0
            assert any(ev.mouth_open in ("half", "open") and ev.is_speaking for ev in avatar_events)
            assert ai_svc.avatar_bridge.mouthState == "closed"
            assert ai_svc.avatar_bridge.isSpeaking is False

            # 5. Bust clearance Y = 280 px in tokens & QML
            tokens = load_design_tokens()
            ai_tok = next(w for w in tokens["widgets"] if w["id"] == "07_ai_assistant")
            assert ai_tok["bust_clearance_y_px"] == 280

            ai_plugin = live_daemon.plugins["07_ai_assistant"]
            win = LayerShellWindow(
                widget_id=ai_plugin.widget_id,
                anchor=ai_plugin.anchor,
                qml_entry=ai_plugin.qml_entry,
                surface_size=ai_plugin.surface_size or (901, 846),
                theme_tokens=live_daemon.theme_tokens,
                wallpaper_provider=WallpaperProvider(),
                extra_context=ai_svc.get_qml_context_objects(),
            )
            try:
                root = win.rootObject()
                assert root is not None
                # Locate chatFadeMask & chatStreamContainer (both at x == 16, y == 280, 373x352)
                items_at_280 = [
                    item
                    for item in root.findChildren(QQuickItem)
                    if int(round(item.y())) == 280
                    and int(round(item.width())) == 373
                    and int(round(item.height())) == 352
                ]
                assert len(items_at_280) >= 1, "Expected chatStreamContainer at Y=280px"
                assert any(int(round(item.z())) == 2 for item in items_at_280)

                # Feed live 60Hz RMS PCM directly while QML view is mounted
                await ai_svc.avatar_bridge.lip_sync.process_chunk(
                    np.full(400, 0.25, dtype=np.float32), emote="joy", clause_boundary=False
                )
                assert ai_svc.avatar_bridge.mouthState in ("half", "open")
                await ai_svc.avatar_bridge.lip_sync.reset(clause_boundary=True)
                assert ai_svc.avatar_bridge.mouthState == "closed"
            finally:
                win.close()
                win.deleteLater()
        finally:
            unsub_clause()
            unsub_avatar()
            unsub_duck()
            ai_svc.voice_pipeline._tts.synthesize = orig_synth  # type: ignore[method-assign]
            music_svc.apply_duck_gain = orig_apply_duck  # type: ignore[method-assign]
            ai_svc.voice_pipeline._audio_sink = orig_sink
            ai_svc.voice_pipeline._chunk_interval_s = orig_interval
            ai_svc.voice_pipeline._duck_release_tail_ms = orig_tail

    # ------------------------------------------------------------------
    # 7. 32 GB RAM & Security Guardrails
    # ------------------------------------------------------------------
    async def test_07_ram_security_and_qml_svg_guardrails(
        self, live_daemon: CoreDaemon
    ) -> None:
        """0 --mlock in src/, shm cap <= 2.8 GB, 0 secrets in config.json, 0 non-ASCII & 100% SVGs."""
        # 1. Zero occurrences of --mlock across entire src/ & Dream args use --mmap
        forbidden_flag = "--" + "mlock"
        for path in sorted(SRC_DIR.rglob("*")):
            if not path.is_file() or "__pycache__" in path.parts:
                continue
            if path.suffix in (".py", ".qml", ".sh", ".js", ".json", ".toml"):
                content = path.read_text(encoding="utf-8")
                assert forbidden_flag not in content, f"Forbidden {forbidden_flag} in {path}"

        dream_args = LlamaServerProcess.build_dream_args("/tmp/qwen14b.gguf", 8082)
        assert "--mmap" in dream_args
        assert forbidden_flag not in dream_args

        # 2. /dev/shm/smart_ai_cache cap <= 2.8 GB
        expected_cap_bytes = int(2.8 * 1024**3)
        assert MAX_SHM_CAP_BYTES <= expected_cap_bytes

        ai_svc = live_daemon.services["07_ai_assistant"]
        assert isinstance(ai_svc, AICompanionService)
        assert ai_svc.config.shm_cache_dir == "/dev/shm/smart_ai_cache"
        assert ai_svc.config.shm_cap_bytes <= expected_cap_bytes
        assert ai_svc.llm_manager.stager.cap_bytes <= expected_cap_bytes

        # Verify ShmModelStager rejects oversized file (> 2.8 GB cap)
        with tempfile.TemporaryDirectory() as shm_tmp:
            tmp_p = Path(shm_tmp)
            models_d = tmp_p / "models"
            shm_d = tmp_p / "shm"
            models_d.mkdir()
            oversized = models_d / "oversized.gguf"
            oversized.write_bytes(b"\x00" * 1024)
            stager = ShmModelStager(
                ai_svc.config,
                max_cap_bytes=512,
            )
            stager.models_dir = models_d
            stager.shm_dir = shm_d
            assert stager.stage_model("oversized.gguf") is None
            assert stager.current_cache_bytes() <= 512

        # 3. Zero secrets leak into config.json via 09 Settings Hub
        settings_svc = live_daemon.services["09_settings_hub"]
        assert isinstance(settings_svc, SettingsHubService)

        await settings_svc.save_credentials(
            "osu",
            {
                "client_id": "osu_client_99",
                "client_secret": "SUPER_SECRET_OSU_VALUE",
                "username": "qa_player",
            },
        )
        await settings_svc.save_credentials(
            "mailbox:primary",
            {
                "email": "qa@example.com",
                "imap_host": "imap.example.com",
                "imap_port": "993",
                "password": "SUPER_SECRET_MAIL_PASSWORD",
            },
        )
        await settings_svc.save_config(settings_svc.config)

        # Reject secrets when reject_secrets=True
        bad_cfg = dict(settings_svc.config)
        bad_cfg["leaked_api_key"] = "SHOULD_NOT_WRITE"
        with pytest.raises(SecretInConfigError):
            await settings_svc.save_config(bad_cfg, reject_secrets=True)

        # Strip secrets when reject_secrets=False
        leaky_payload = dict(settings_svc.config)
        leaky_payload["password"] = "STRIP_ME_PASSWORD"
        leaky_payload["nested_test"] = {"access_token": "STRIP_ME_TOKEN", "safe": "ok"}
        await settings_svc.handle_action(
            "save_config", {"config": leaky_payload, "reject_secrets": False}
        )

        disk_text = live_daemon.config_path.read_text(encoding="utf-8")
        for forbidden_secret in (
            "SUPER_SECRET_OSU_VALUE",
            "SUPER_SECRET_MAIL_PASSWORD",
            "SHOULD_NOT_WRITE",
            "STRIP_ME_PASSWORD",
            "STRIP_ME_TOKEN",
        ):
            assert forbidden_secret not in disk_text
        assert await live_daemon.secrets_vault.get_secret("osu", "client_secret") == "SUPER_SECRET_OSU_VALUE"

        # 4. Zero non-ASCII / forbidden Unicode icon glyphs across all QML files (11 widget/AI + 3 core)
        #    and 100% of SvgIcon names exist in assets/icons/*.svg
        widget_and_ai_qmls = sorted(
            list((SRC_DIR / "widgets").rglob("*.qml"))
            + list((SRC_DIR / "ai_companion").rglob("*.qml"))
        )
        assert len(widget_and_ai_qmls) == 11, f"Expected 11 widget+AI QML files, got {len(widget_and_ai_qmls)}"
        all_qmls = sorted(SRC_DIR.rglob("*.qml"))
        available_svgs = {p.stem for p in AppPaths.ICONS_DIR.glob("*.svg")}
        assert len(available_svgs) >= 37

        for qml_path in all_qmls:
            text = qml_path.read_text(encoding="utf-8")
            non_ascii = [
                (idx + 1, ch)
                for idx, line in enumerate(text.splitlines())
                for ch in line
                if ord(ch) > 127
            ]
            assert non_ascii == [], f"Non-ASCII / Unicode glyph in {qml_path}: {non_ascii[:5]}"

            # Check every SvgIcon { ... name: ... } literal
            for block in re.finditer(r"SvgIcon\s*\{([^}]+)\}", text, re.DOTALL):
                nm = re.search(r"\bname\s*:\s*([^\n]+(?:\n\s*[?:][^\n]+)*)", block.group(1))
                if nm:
                    for icon_name in re.findall(r'"([a-z0-9_]+)"', nm.group(1)):
                        assert icon_name in available_svgs, (
                            f"Missing SVG asset '{icon_name}.svg' referenced in {qml_path}"
                        )

            # Also verify ActionPill / nav item iconName / icon string literals
            for m in re.finditer(r'\b(?:iconName|icon)\s*:\s*"([a-z0-9_]+)"', text):
                icon_name = m.group(1)
                assert icon_name in available_svgs, (
                    f"Missing SVG asset '{icon_name}.svg' referenced in {qml_path}"
                )

    # ------------------------------------------------------------------
    # 8. Global Keybinds & Scheduler
    # ------------------------------------------------------------------
    async def test_08_global_keybinds_and_scheduler(
        self, live_daemon: CoreDaemon
    ) -> None:
        """All default keybinds from widget_design_tokens.json registered; Scheduler windows & overrides work."""
        tokens = load_design_tokens()
        expected_keybinds: dict[str, str] = tokens["default_global_keybinds"]
        assert len(expected_keybinds) == 10

        registered = live_daemon.keybinds.shortcuts
        for action_id, key_seq in expected_keybinds.items():
            assert action_id in registered, f"Missing shortcut {action_id} on daemon.keybinds"
            assert registered[action_id].key_sequence == key_seq

        # Trigger a bound shortcut callback end-to-end
        triggered_actions: list[str] = []

        async def _on_cycle_slot(aid: str) -> None:
            triggered_actions.append(aid)
            await live_daemon.slot_mutex.activate(aid, reason="keybind")

        live_daemon.keybinds.bind_callback("03_osu_profile", _on_cycle_slot)
        assert await live_daemon.keybinds.trigger("03_osu_profile") is True
        assert triggered_actions == ["03_osu_profile"]
        assert live_daemon.slot_mutex.active_slot_id == "03_osu_profile"

        # WidgetScheduler weekday/time windows & manual overrides
        sched = live_daemon.scheduler
        # 05_market_portfolio default: Mon-Fri (0..4) 08:00..22:00
        mon_midday = datetime(2026, 11, 16, 12, 0)  # Monday
        mon_night = datetime(2026, 11, 16, 23, 0)   # Monday outside window
        sun_midday = datetime(2026, 11, 22, 12, 0)  # Sunday outside weekdays
        tue_midday = datetime(2026, 11, 17, 12, 0)  # Tuesday

        assert sched.evaluate_widget("05_market_portfolio", mon_midday) is True
        assert sched.evaluate_widget("05_market_portfolio", mon_night) is False
        assert sched.evaluate_widget("05_market_portfolio", sun_midday) is False

        # Manual override hides during active window, then auto-expires on boundary flip
        sched.set_manual_override("05_market_portfolio", False, now=mon_midday)
        assert sched.evaluate_widget("05_market_portfolio", mon_midday) is False
        # Boundary flip into inactive window expires override -> next active window restores True
        assert sched.evaluate_widget("05_market_portfolio", mon_night) is False
        assert sched.evaluate_widget("05_market_portfolio", tue_midday) is True

        # Scheduler tick emits layout_cmd scheduled_show / scheduled_hide
        sched_cmds: list[dict[str, Any]] = []
        unsub = live_daemon.ipc_bus.subscribe(
            "layout_cmd",
            lambda _t, p: sched_cmds.append(p) if p.get("reason") == "scheduler_window" else None,
        )
        try:
            sched._last_visibility.clear()
            changes = await sched.tick(now=mon_midday)
            assert changes.get("05_market_portfolio") is True
            assert any(
                c["widget_id"] == "05_market_portfolio" and c["mode"] == "scheduled_show"
                for c in sched_cmds
            )

            sched_cmds.clear()
            changes_night = await sched.tick(now=mon_night)
            assert changes_night.get("05_market_portfolio") is False
            assert any(
                c["widget_id"] == "05_market_portfolio" and c["mode"] == "scheduled_hide"
                for c in sched_cmds
            )
        finally:
            unsub()

    # ------------------------------------------------------------------
    # 9. Clean Daemon Shutdown & Zero Leaked Asyncio Tasks
    # ------------------------------------------------------------------
    async def test_09_clean_daemon_shutdown_zero_leaked_tasks(
        self, live_daemon: CoreDaemon
    ) -> None:
        """Stopping CoreDaemon cleanly stops all 9 services with zero leaked asyncio tasks."""
        await live_daemon.stop()
        assert live_daemon.services == {}
        assert live_daemon.ipc_bus.is_running is False

        # Allow one event-loop turn for cancelled tasks to finalize
        await asyncio.sleep(0)
        current = asyncio.current_task()
        pending = [t for t in asyncio.all_tasks() if t is not current and not t.done()]
        assert pending == [], f"Leaked asyncio tasks after CoreDaemon.stop(): {pending}"
