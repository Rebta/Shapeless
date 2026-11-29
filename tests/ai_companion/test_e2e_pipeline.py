"""End-to-end integration tests for Widget 07 (07_ai_assistant / src/ai_companion/)."""
from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from PySide6.QtCore import QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlComponent, QQmlEngine
from PySide6.QtQuick import QQuickView

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SRC_DIR = PROJECT_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from ai_companion import AICompanionService, register_widget  # noqa: E402
from ai_companion.bus import (  # noqa: E402
    AvatarStateEvent,
    LlmTokenChunkEvent,
    ToolCallRequestedEvent,
    ToolResultReadyEvent,
    TtsSpeakClauseEvent,
    UserInputEvent,
    VadSpeechStartEvent,
)
from ai_companion.memory_graph import MemoryNode, SynapticEdge  # noqa: E402
from ai_companion.voice_pipeline import (  # noqa: E402
    NullAudioSink,
    PipeWireDiscordRouter,
)
from core.daemon.daemon import CoreDaemon  # noqa: E402
from core.daemon.theme_watcher import ThemeTokens  # noqa: E402
from core.daemon.wallpaper_provider import WallpaperProvider  # noqa: E402
from core.paths import AppPaths  # noqa: E402
from core.ui.LayerShellWindow import AppPathsContext, LayerShellWindow  # noqa: E402


@pytest.fixture(scope="module")
def qapp() -> QGuiApplication:
    return QGuiApplication.instance() or QGuiApplication([])


class _FakeSubprocess:
    """Controllable mock asyncio subprocess for AgyBridge E2E testing."""

    def __init__(
        self,
        stdout: bytes = b"",
        stderr: bytes = b"",
        returncode: int = 0,
        delay_s: float = 0.01,
        hold_event: asyncio.Event | None = None,
    ) -> None:
        self._stdout = stdout
        self._stderr = stderr
        self._target_rc = returncode
        self._delay_s = delay_s
        self._hold_event = hold_event
        self.returncode: int | None = None
        self.pid: int | None = None
        self.terminated: bool = False
        self.killed: bool = False
        self._done = asyncio.Event()

    async def communicate(self) -> tuple[bytes, bytes]:
        if self._hold_event is not None:
            await self._hold_event.wait()
        elif self._delay_s > 0:
            await asyncio.sleep(self._delay_s)
        self.returncode = self._target_rc
        self._done.set()
        return self._stdout, self._stderr

    def terminate(self) -> None:
        self.terminated = True
        self.returncode = -15
        if self._hold_event is not None:
            self._hold_event.set()
        self._done.set()

    def kill(self) -> None:
        self.killed = True
        self.returncode = -9
        if self._hold_event is not None:
            self._hold_event.set()
        self._done.set()

    async def wait(self) -> int:
        await self._done.wait()
        return self.returncode if self.returncode is not None else 0


async def _wait_for(predicate: Any, timeout: float = 3.0, interval: float = 0.01) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        await asyncio.sleep(interval)
    assert predicate(), f"Condition did not become True within {timeout:.2f}s"


def _make_daemon(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> CoreDaemon:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg_config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg_data"))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "xdg_runtime"))
    return CoreDaemon(
        socket_path=tmp_path / "daemon.sock",
        config_path=tmp_path / "config.json",
    )


class TestE2EPipeline:
    @pytest.mark.asyncio
    async def test_a_full_franglais_pipeline_memory_llm_avatar_voice_lipsync(
        self, qapp: QGuiApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """(a) UserInputEvent -> MemoryGraph -> MockLLMEngine -> AvatarBridge -> VoicePipeline -> AvatarStateEvent."""
        daemon = _make_daemon(tmp_path, monkeypatch)
        sink = NullAudioSink(record=True)
        pw_cmds: list[list[str]] = []
        router = PipeWireDiscordRouter(runner=lambda cmd: pw_cmds.append(list(cmd)) or 0)

        service = AICompanionService(
            daemon,
            vault_path=tmp_path / "vault",
            models_dir=tmp_path / "models",
            shm_cache_dir=tmp_path / "shm",
            vram_provider=lambda: (2200, 4096),
            meminfo_provider=lambda: 20.0,
            audio_sink=sink,
            voice_router=router,
            chunk_interval_s=0.001,
            duck_release_tail_ms=20.0,
            stage_models=False,
            start_vault_watcher=False,
            start_dream_loop=False,
        )

        # Seed MemoryGraph with a 2-hop linked Obsidian note pair
        service.memory_graph.upsert_node(
            MemoryNode(
                id="wayland-shader",
                folder="01_Projects",
                title="Wayland Shader RefractivePanel",
                type="project",
                salience=0.95,
                summary="Wayland shader code for RefractivePanel glass refraction.",
                tags=["wayland", "shader", "qml"],
                links=[SynapticEdge(target_id="kde-plasma6", weight=0.9, relation="runs_on")],
            )
        )
        service.memory_graph.upsert_node(
            MemoryNode(
                id="kde-plasma6",
                folder="00_Core_Identity",
                title="KDE Plasma 6 Arch Setup",
                type="fact",
                salience=0.9,
                decay_exempt=True,
                summary="User runs Arch Linux KDE Plasma 6 Wayland on RTX 3050 Mobile.",
                tags=["kde", "arch", "wayland"],
            )
        )

        clauses: list[TtsSpeakClauseEvent] = []
        avatar_events: list[AvatarStateEvent] = []
        duck_events: list[dict[str, Any]] = []
        synthesized_calls: list[tuple[str, str]] = []

        orig_synth = service.voice_pipeline._tts.synthesize

        def _spy_synth(text: str, lang: str = "en") -> np.ndarray:
            synthesized_calls.append((text, lang))
            return orig_synth(text, lang)

        service.voice_pipeline._tts.synthesize = _spy_synth  # type: ignore[method-assign]
        service.bus.subscribe(TtsSpeakClauseEvent, clauses.append)
        service.bus.subscribe(AvatarStateEvent, avatar_events.append)
        daemon.ipc_bus.subscribe("audio_duck_changed", lambda _t, p: duck_events.append(p))

        await service.start()
        try:
            # Verify memory_provider retrieves both hop-0 and hop-1 nodes
            franglais_input = UserInputEvent(
                text="Salut ! Check the Wayland shader code for RefractivePanel please?",
                lang_hint="mixed",
                source="text",
                turn_id="turn-franglais-e2e",
            )
            retrieved = service._retrieve_memory_for_llm(franglais_input)
            assert "wayland-shader" in retrieved
            assert "kde-plasma6" in retrieved

            # Drive full E2E pipeline via AIBus
            await service.bus.publish(franglais_input)
            await service.voice_pipeline.wait_until_idle(timeout=3.0)

            # 1. AvatarBridge stripped all control tags and updated emote
            assert service.avatar_bridge.currentEmote == "joy"
            assert len(service.avatar_bridge.chatMessages) == 1
            assistant_text = service.avatar_bridge.chatMessages[0]["text"]
            assert "[emote:" not in assistant_text
            assert "[fr]" not in assistant_text
            assert "[en]" not in assistant_text
            assert "(context loaded)" in assistant_text

            # 2. Franglais clauses split cleanly into FR and EN and routed to Kokoro voices
            assert len(clauses) >= 2
            langs = [c.lang for c in clauses]
            assert "fr" in langs and "en" in langs
            assert any(lang == "fr" for _, lang in synthesized_calls)
            assert any(lang == "en" for _, lang in synthesized_calls)

            # 3. VoicePipeline wrote PCM to sink, ducked audio to 0.30, then restored to 1.0
            assert len(sink.chunks) > 0
            assert any(abs(ev.get("gain", 1.0) - 0.30) < 1e-6 for ev in duck_events)
            assert abs(daemon.audio_coordinator.current_gain - 1.0) < 1e-6

            # 4. 60 Hz PCM chunks drove AvatarStateEvent lip-sync (open/half -> closed)
            assert len(avatar_events) > 0
            assert any(ev.mouth_open in ("half", "open") and ev.is_speaking for ev in avatar_events)
            assert any(ev.emote == "joy" for ev in avatar_events)
            assert service.avatar_bridge.mouthState == "closed"
            assert service.avatar_bridge.isSpeaking is False

            # 5. AvatarBridge toggleMic & toggleDiscordMic propagate to VoicePipeline
            assert service.voice_pipeline.voice_mode == "ptt"
            service.avatar_bridge.toggleMic()
            await _wait_for(lambda: service.voice_pipeline.voice_mode == "vad")
            service.avatar_bridge.toggleMic()
            await _wait_for(lambda: service.voice_pipeline.voice_mode == "ptt")

            assert service.voice_pipeline.discord_broadcast is False
            service.avatar_bridge.toggleDiscordMic()
            await _wait_for(lambda: service.voice_pipeline.discord_broadcast is True)
            assert len(pw_cmds) == 2
        finally:
            await service.stop()

    @pytest.mark.asyncio
    async def test_b_cloud_tool_delegation_opens_w2_and_speaks_callback(
        self, qapp: QGuiApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """(b) ToolCallRequestedEvent('delegate_project') -> AgyBridge -> W2 auto-open + LLM spoken callback."""
        daemon = _make_daemon(tmp_path, monkeypatch)
        sink = NullAudioSink(record=True)

        artifact_body = (
            "# Shader Refactor Diff\n\n"
            "Fixed 145-degree specular refraction vector.\n\n"
            "```glsl\nvec2 refractUv = uv + normal * 0.005;\n```\n"
        )
        spawned_argv: list[list[str]] = []
        hold_cancel_event = asyncio.Event()
        hold_procs: list[_FakeSubprocess] = []

        async def _fake_process_factory(*argv: str, **_kwargs: Any) -> _FakeSubprocess:
            spawned_argv.append(list(argv))
            if any("CANCEL_ME" in arg for arg in argv):
                proc = _FakeSubprocess(hold_event=hold_cancel_event)
                hold_procs.append(proc)
                return proc
            return _FakeSubprocess(stdout=artifact_body.encode("utf-8"), returncode=0, delay_s=0.01)

        service = AICompanionService(
            daemon,
            vault_path=tmp_path / "vault",
            models_dir=tmp_path / "models",
            shm_cache_dir=tmp_path / "shm",
            vram_provider=lambda: (2200, 4096),
            meminfo_provider=lambda: 20.0,
            agy_process_factory=_fake_process_factory,
            audio_sink=sink,
            chunk_interval_s=0.001,
            duck_release_tail_ms=10.0,
            stage_models=False,
            start_vault_watcher=False,
            start_dream_loop=False,
        )

        results: list[ToolResultReadyEvent] = []
        llm_chunks: list[LlmTokenChunkEvent] = []
        tts_clauses: list[TtsSpeakClauseEvent] = []

        service.bus.subscribe(ToolResultReadyEvent, results.append)
        service.bus.subscribe(LlmTokenChunkEvent, llm_chunks.append)
        service.bus.subscribe(TtsSpeakClauseEvent, tts_clauses.append)

        await service.start()
        try:
            assert service.avatar_bridge.artifactOpen is False

            await service.bus.publish(
                ToolCallRequestedEvent(
                    tool_name="delegate_project",
                    args={
                        "goal": "Fix refractive shader vector",
                        "workspace_path": "scratch",
                        "deliverable_type": "code_diff",
                    },
                    turn_id="turn-cloud-e2e",
                    job_id="job-e2e-1",
                )
            )

            await _wait_for(lambda: len(results) == 1)
            await service.voice_pipeline.wait_until_idle(timeout=3.0)

            assert len(spawned_argv) == 1
            assert spawned_argv[0][0] == "agy"

            res = results[0]
            assert res.status == "ok"
            assert res.job_id == "job-e2e-1"
            assert "Shader Refactor Diff" in res.artifact_md

            # W2 Artifact Drawer auto-opened with full markdown
            assert service.avatar_bridge.artifactOpen is True
            assert service.avatar_bridge.artifactMarkdown == artifact_body.strip()

            # LocalLLMManager narrated the completion in-character and spoke via TTS
            assert len(llm_chunks) > 0
            combined_reply = "".join(c.delta_text for c in llm_chunks)
            assert "[emote:hyped]" in combined_reply
            assert service.avatar_bridge.currentEmote == "hyped"
            assert len(tts_clauses) >= 1
            assert len(sink.chunks) > 0

            # Also verify cancelCloudJob on AvatarBridge invokes AgyBridge.cancel_job
            await service.bus.publish(
                ToolCallRequestedEvent(
                    tool_name="delegate_project",
                    args={
                        "goal": "CANCEL_ME long task",
                        "workspace_path": "scratch",
                        "deliverable_type": "markdown_report",
                    },
                    turn_id="turn-cancel-e2e",
                    job_id="job-cancel-1",
                )
            )
            await _wait_for(lambda: len(hold_procs) == 1)
            service.avatar_bridge.cancelCloudJob("job-cancel-1")
            await _wait_for(lambda: any(r.job_id == "job-cancel-1" for r in results))
            cancel_res = next(r for r in results if r.job_id == "job-cancel-1")
            assert cancel_res.status == "cancelled"
            assert hold_procs[0].terminated is True
        finally:
            await service.stop()

    @pytest.mark.asyncio
    async def test_c_vad_preemption_aborts_dream_under_10ms_and_flushes_tts_under_25ms(
        self, qapp: QGuiApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """(c) VadSpeechStartEvent mid-dream aborts Dream (<10ms, preserving turns) & flushes TTS (<25ms)."""
        daemon = _make_daemon(tmp_path, monkeypatch)
        sink = NullAudioSink(record=True)

        service = AICompanionService(
            daemon,
            vault_path=tmp_path / "vault",
            models_dir=tmp_path / "models",
            shm_cache_dir=tmp_path / "shm",
            vram_provider=lambda: (2200, 4096),
            meminfo_provider=lambda: 20.0,
            audio_sink=sink,
            chunk_interval_s=0.016,  # real 60 Hz pacing during active speech
            duck_release_tail_ms=50.0,
            stage_models=False,
            start_vault_watcher=False,
            start_dream_loop=False,
        )

        # Seed 4 pending turns so all Dream Gardener guards pass
        for i in range(4):
            service.memory_graph.record_turn(
                role="user",
                text=f"Working on Arch KDE widget feature {i}",
                timestamp=time.time() - 120.0 + i,
            )
        assert len(service.memory_graph.pending_turns) == 4

        dream_started = asyncio.Event()

        async def _slow_dream_llm(
            _messages: list[dict[str, Any]],
            _schema: dict[str, Any] | None = None,
        ) -> dict[str, Any]:
            dream_started.set()
            await asyncio.sleep(5.0)
            return {
                "upsert_nodes": [],
                "add_edges": [],
                "reinforce_ids": [],
                "episodic_summary": "Should never finish.",
            }

        await service.start()
        try:
            service.bus.clear_dream_abort()

            # Start Dream Gardener cycle and TTS speech concurrently
            dream_task = asyncio.create_task(
                service.run_dream_cycle(
                    dream_llm_fn=_slow_dream_llm,
                    idle_seconds=45.0,
                    is_gaming=False,
                    mem_available_gb_override=18.0,
                )
            )
            await asyncio.wait_for(dream_started.wait(), timeout=1.0)

            await service.bus.publish(
                TtsSpeakClauseEvent(
                    text="This is a long continuous spoken sentence so barge-in hits mid playback.",
                    lang="en",
                    emote="confident",
                    turn_id="turn-barge-in",
                    clause_index=0,
                )
            )
            await service.bus.publish(
                TtsSpeakClauseEvent(
                    text="And this second clause should be flushed immediately.",
                    lang="en",
                    emote="confident",
                    turn_id="turn-barge-in",
                    clause_index=1,
                )
            )
            await _wait_for(lambda: service.voice_pipeline.is_speaking is True, timeout=2.0)

            # Fire VadSpeechStartEvent mid-dream + mid-TTS!
            t0 = time.perf_counter()
            await service.bus.publish(VadSpeechStartEvent())
            tts_flush_ms = (time.perf_counter() - t0) * 1000.0

            dream_result = await asyncio.wait_for(dream_task, timeout=1.0)
            dream_abort_ms = (time.perf_counter() - t0) * 1000.0

            # Dream Gardener aborted in <10 ms and preserved all 4 pending turns
            assert dream_result.aborted is True
            assert dream_result.ran is False
            assert dream_abort_ms < 10.0, f"Dream abort took {dream_abort_ms:.2f}ms (limit 10ms)"
            assert len(service.memory_graph.pending_turns) == 4

            # VoicePipeline flushed TTS in <25 ms and AvatarBridge mouth closed
            assert tts_flush_ms < 25.0, f"TTS barge-in flush took {tts_flush_ms:.2f}ms (limit 25ms)"
            assert service.voice_pipeline.is_speaking is False
            assert service.voice_pipeline.queued_clauses == 0
            assert sink.flush_count >= 1
            assert service.avatar_bridge.mouthState == "closed"
        finally:
            await service.stop()

    @pytest.mark.asyncio
    async def test_d_core_daemon_discovery_spatial_w3_auto_tuck_and_kwin_gaming_swap(
        self, qapp: QGuiApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """(d) CoreDaemon discovers 07 & 06, W3 auto-tucks 06, Steam dual-down tucks 07, osu! swaps to 1.5B."""
        daemon = _make_daemon(tmp_path, monkeypatch)
        discovered = daemon.discover_plugins()
        discovered_ids = {p.widget_id for p in discovered}

        assert "07_ai_assistant" in discovered_ids
        assert "06_music_player" in discovered_ids

        ai_plugin = daemon.plugins["07_ai_assistant"]
        assert ai_plugin.display_name == "Your AI of Choice"
        assert ai_plugin.anchor == "left_center"
        assert ai_plugin.slot_group is None
        assert ai_plugin.default_keybind == "Meta+Space"
        assert ai_plugin.qml_entry.name == "AiCompanionWidget.qml"
        assert ai_plugin.qml_entry.exists()
        assert ai_plugin.expanded_size == (405, 720)
        assert ai_plugin.compact_size == (368, 112)
        assert ai_plugin.surface_size == (901, 846)

        # Keep daemon startup scoped to 06_music_player + 07_ai_assistant for fast E2E check
        daemon.plugins = {
            "06_music_player": daemon.plugins["06_music_player"],
            "07_ai_assistant": ai_plugin,
        }

        await daemon.start()
        try:
            ai_service = daemon.services["07_ai_assistant"]
            music_service = daemon.services["06_music_player"]
            assert isinstance(ai_service, AICompanionService)

            # Force deterministic Desktop_3B start before KWin fullscreen event
            ai_service.llm_manager._vram_provider = lambda: (2400, 4096)  # type: ignore[assignment]
            await ai_service.llm_manager._swap_to("Desktop_3B")
            assert ai_service.llm_manager.state == "Desktop_3B"

            # 1. Toggle W3 telemetry ON -> SpatialManager auto-tucks 06_music_player
            assert music_service.layout_mode == "expanded"
            assert music_service.is_compact is False

            ai_service.avatar_bridge.toggleTelemetry()
            await _wait_for(lambda: daemon.spatial_manager.is_tucked("06_music_player"))
            assert daemon.spatial_manager.get_widget_mode("06_music_player") == "mini_tucked"
            assert music_service.layout_mode == "mini_tucked"
            assert music_service.is_compact is True

            # 2. Toggle W3 telemetry OFF -> SpatialManager restores 06_music_player
            ai_service.avatar_bridge.toggleTelemetry()
            await _wait_for(lambda: not daemon.spatial_manager.is_tucked("06_music_player"))
            assert daemon.spatial_manager.get_widget_mode("06_music_player") == "expanded"
            assert music_service.layout_mode == "expanded"
            assert music_service.is_compact is False

            # 3. Reverse collision: 04 Steam dual-down auto-tucks 07_ai_assistant to compact
            assert ai_service.avatar_bridge.isCompact is False
            await daemon.ipc_bus.publish(
                "spatial_expand", {"trigger": "04_steam_releases:dual_down"}
            )
            assert daemon.spatial_manager.is_tucked("07_ai_assistant") is True
            assert ai_service.avatar_bridge.isCompact is True
            assert ai_service.layout_mode == "mini_tucked"

            await daemon.ipc_bus.publish(
                "spatial_collapse", {"trigger": "04_steam_releases:dual_down"}
            )
            assert daemon.spatial_manager.is_tucked("07_ai_assistant") is False
            assert ai_service.avatar_bridge.isCompact is False
            assert ai_service.layout_mode == "expanded"

            # 4. KWin fullscreen osu! -> swaps LocalLLMManager to Gaming 1.5B + skips ai_tts ducking
            await daemon.handle_kwin_geometry_update([], is_fullscreen=True, active_app_class="osu!")
            assert await daemon.audio_coordinator.request_duck("ai_tts", 0.30, 180) == 1.0
            assert ai_service.llm_manager.state == "Gaming_1_5B"
        finally:
            await daemon.stop()

        # Verify zero leaked widget tasks after stop()
        pending = [
            t
            for t in asyncio.all_tasks()
            if t is not asyncio.current_task() and not t.done()
        ]
        assert pending == [], f"Leaked background tasks after daemon.stop(): {pending}"

    @pytest.mark.asyncio
    async def test_e_layer_shell_window_and_qml_component_load_zero_errors(
        self, qapp: QGuiApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """(e) LayerShellWindow + QQmlComponent load of AiCompanionWidget.qml bound to live AiCompanionBridge."""
        daemon = _make_daemon(tmp_path, monkeypatch)
        plugin = register_widget(daemon)

        service = AICompanionService(
            daemon,
            vault_path=tmp_path / "vault",
            models_dir=tmp_path / "models",
            shm_cache_dir=tmp_path / "shm",
            vram_provider=lambda: (2200, 4096),
            stage_models=False,
            start_vault_watcher=False,
            start_dream_loop=False,
        )
        await service.start()
        try:
            ctx_objects = service.get_qml_context_objects()
            assert "AiCompanionBridge" in ctx_objects
            assert ctx_objects["AiCompanionBridge"] is service.avatar_bridge

            # 1. Load via LayerShellWindow (production host wrapper)
            theme = ThemeTokens(
                kdeglobals_path=tmp_path / "kdeglobals",
                gtk_css_path=tmp_path / "colors.css",
            )
            window = LayerShellWindow(
                widget_id=plugin.widget_id,
                anchor=plugin.anchor,
                qml_entry=plugin.qml_entry,
                surface_size=plugin.surface_size or (901, 846),
                theme_tokens=theme,
                wallpaper_provider=WallpaperProvider(),
                extra_context=ctx_objects,
            )
            try:
                errors = [e.toString() for e in window.errors()]
                assert errors == [], f"LayerShellWindow QML errors: {errors}"
                assert window.status() == QQuickView.Status.Ready
                root = window.rootObject()
                assert root is not None
                assert int(root.property("width")) == 901
                assert int(root.property("height")) == 846
                assert root.property("currentEmote") == "neutral"

                # Live reactive binding through live AiCompanionBridge
                service.avatar_bridge.openArtifact("# E2E Artifact", "E2E Diff")
                assert root.property("artifactOpen") is True
                assert root.property("artifactTitle") == "E2E Diff"

                service.avatar_bridge.toggleTelemetry()
                await asyncio.sleep(0.01)
                assert root.property("telemetryOpen") is True
                service.avatar_bridge.toggleTelemetry()
                await asyncio.sleep(0.01)
                assert root.property("telemetryOpen") is False
            finally:
                window.close()
                window.deleteLater()

            # 2. Also validate standalone QQmlComponent compilation with 0 errors
            engine = QQmlEngine()
            engine.addImportPath(str(AppPaths.UI_DIR))
            engine.addImageProvider("wallpaper", WallpaperProvider())
            root_ctx = engine.rootContext()
            root_ctx.setContextProperty("AppPaths", AppPathsContext())
            root_ctx.setContextProperty("ThemeTokens", theme)
            root_ctx.setContextProperty("WidgetId", plugin.widget_id)
            root_ctx.setContextProperty("AiCompanionBridge", service.avatar_bridge)

            comp = QQmlComponent(engine, QUrl.fromLocalFile(str(plugin.qml_entry)))
            comp_errors = [e.toString() for e in comp.errors()]
            assert comp_errors == [], f"QQmlComponent errors: {comp_errors}"
            obj = comp.create()
            assert obj is not None, comp.errorString()
            assert obj.property("width") == 901
            assert obj.property("height") == 846
            obj.deleteLater()
        finally:
            await service.stop()

    def test_f_static_hardware_and_unicode_guardrails(self) -> None:
        """(f) Static audit: zero forbidden pin flag and zero forbidden Unicode icon glyphs in src/ai_companion/."""
        ai_dir = SRC_DIR / "ai_companion"
        forbidden_flag = "--" + "mlock"
        forbidden_glyphs = ("\u25b6", "\u2709", "\u2726", "\u00ab", "\u00bb")

        for path in sorted(ai_dir.rglob("*")):
            if not path.is_file() or "__pycache__" in path.parts:
                continue
            if path.suffix not in (".py", ".qml", ".sh"):
                continue
            content = path.read_text(encoding="utf-8")
            assert forbidden_flag not in content, f"Forbidden flag found in {path}"
            for glyph in forbidden_glyphs:
                assert glyph not in content, f"Forbidden Unicode glyph {glyph!r} found in {path}"

    @pytest.mark.asyncio
    async def test_g_live_config_updated_test_voice_and_brain_stats_ipc(
        self, qapp: QGuiApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """(g) config_updated IPC reloads voice/model/brain live, test_voice speaks, brain_stats reports counts."""
        daemon = _make_daemon(tmp_path, monkeypatch)
        sink = NullAudioSink(record=True)

        class _FakeKokoro:
            def __init__(self) -> None:
                self.calls: list[dict[str, Any]] = []

            def create(self, text: str, *, voice: str, speed: float, lang: str) -> tuple[np.ndarray, int]:
                self.calls.append({"text": text, "voice": voice, "speed": speed, "lang": lang})
                return np.full(800, 0.2, dtype=np.float32), 24000

        fake_kokoro = _FakeKokoro()
        from ai_companion.voice_pipeline import BilingualKokoroTTS

        tts = BilingualKokoroTTS(kokoro=fake_kokoro, speed=1.0)
        service = AICompanionService(
            daemon,
            memory_brain_path=tmp_path / "memory_brain",
            models_dir=tmp_path / "models",
            shm_cache_dir=tmp_path / "shm",
            vram_provider=lambda: (2200, 4096),
            meminfo_provider=lambda: 20.0,
            audio_sink=sink,
            tts=tts,
            chunk_interval_s=0.001,
            duck_release_tail_ms=10.0,
            stage_models=False,
            start_vault_watcher=False,
            start_dream_loop=False,
        )
        service.memory_graph.upsert_node(
            MemoryNode(
                id="brain-node-1",
                folder="01_Projects",
                title="Brain Node One",
                type="project",
                salience=0.9,
                summary="Stored in JSON memory brain.",
            )
        )

        await service.start()
        try:
            # Broadcast config_updated from Settings Hub
            await daemon.ipc_bus.publish(
                "config_updated",
                {
                    "source": "09_settings_hub",
                    "config": {
                        "ai_companion": {
                            "voice_en": "af_sky",
                            "voice_fr": "ff_siwis",
                            "voice_speed": 1.25,
                            "model_family": "gemma4",
                        }
                    },
                },
            )
            await asyncio.sleep(0.02)
            assert service.config.voice_en == "af_sky"
            assert service.config.voice_speed == pytest.approx(1.25)
            assert service.voice_pipeline._tts.voice_en == "af_sky"
            assert service.voice_pipeline._tts.speed == pytest.approx(1.25)

            # Audition voice via IPC action == "test_voice"
            res = await service.handle_action("test_voice", {"lang": "en"})
            await service.voice_pipeline.wait_until_idle(timeout=2.0)
            assert res["ok"] is True
            assert res["voice"] == "af_sky"
            assert res["speed"] == pytest.approx(1.25)
            assert len(fake_kokoro.calls) == 1
            assert fake_kokoro.calls[0]["voice"] == "af_sky"
            assert fake_kokoro.calls[0]["speed"] == pytest.approx(1.25)
            assert len(sink.chunks) > 0

            # Query brain_stats via IPC action
            stats_res = await service.handle_action("brain_stats", {})
            assert stats_res["ok"] is True
            assert stats_res["node_count"] == 1
            assert stats_res["brain_path"] == str((tmp_path / "memory_brain").resolve())
        finally:
            await service.stop()
