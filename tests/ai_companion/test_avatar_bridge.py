"""Unit & QML compilation tests for Widget 07 AvatarBridge, StreamingTagParser, RmsLipSyncTracker, and Track 2 UI."""
from __future__ import annotations

import asyncio
import json
import re
import sys
import tempfile
from pathlib import Path

import numpy as np
import pytest
from PySide6.QtCore import QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlComponent, QQmlEngine

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SRC_DIR = PROJECT_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from ai_companion.avatar_bridge import (  # noqa: E402
    AvatarBridge,
    RmsLipSyncTracker,
    StreamingTagParser,
    detect_clause_lang,
)
from ai_companion.bus import (  # noqa: E402
    AIBus,
    AvatarStateEvent,
    LlmTokenChunkEvent,
    TelemetryUpdateEvent,
    ToolCallRequestedEvent,
    ToolResultReadyEvent,
    TtsSpeakClauseEvent,
    UserInputEvent,
    VALID_EMOTES,
    VadSpeechStartEvent,
)
from core.daemon.daemon import CoreDaemon  # noqa: E402
from core.daemon.theme_watcher import ThemeTokens  # noqa: E402
from core.daemon.wallpaper_provider import WallpaperProvider  # noqa: E402
from core.paths import AppPaths  # noqa: E402
from core.ui.LayerShellWindow import AppPathsContext  # noqa: E402

UI_DIR = SRC_DIR / "ai_companion" / "ui"


class TestLanguageAndTagParser:
    def test_detect_clause_lang_bilingual_fr_en(self) -> None:
        assert detect_clause_lang("Attends deux secondes, je vérifie ça.") == "fr"
        assert detect_clause_lang("C'est bon, on peut lancer le build.") == "fr"
        assert detect_clause_lang("Sure, let me check the shader uniform now.") == "en"
        assert detect_clause_lang("This is a clean Python module for Wayland.") == "en"
        assert detect_clause_lang("   ", default="fr") == "fr"

    @pytest.mark.asyncio
    async def test_streaming_tag_stripping_and_unknown_emote_fallback(self) -> None:
        bus = AIBus()
        clauses: list[TtsSpeakClauseEvent] = []
        bus.subscribe(TtsSpeakClauseEvent, clauses.append)

        parser = StreamingTagParser(bus=bus)
        chunks = [
            LlmTokenChunkEvent("[emo", "turn-1"),
            LlmTokenChunkEvent("te:hyped][f", "turn-1"),
            LlmTokenChunkEvent("r] Salut ! ", "turn-1"),
            LlmTokenChunkEvent("[en] Ready to test ", "turn-1"),
            LlmTokenChunkEvent("this shader?", "turn-1", is_final=True),
        ]
        deltas = [await parser.feed(ch) for ch in chunks]
        full_display = "".join(deltas)

        assert parser.current_emote == "hyped"
        assert full_display == "Salut ! Ready to test this shader?"
        assert "[emote:" not in full_display
        assert "[fr]" not in full_display
        assert "[en]" not in full_display

        assert len(clauses) == 2
        assert clauses[0].text == "Salut !"
        assert clauses[0].lang == "fr"
        assert clauses[0].emote == "hyped"
        assert clauses[0].clause_index == 0
        assert clauses[1].text == "Ready to test this shader?"
        assert clauses[1].lang == "en"
        assert clauses[1].emote == "hyped"
        assert clauses[1].clause_index == 1

        # Unknown emote must strip cleanly and fall back to "neutral"
        clauses.clear()
        clean = await parser.feed(
            LlmTokenChunkEvent("[emote:nonexistent_tag] Hello world.", "turn-2", is_final=True)
        )
        assert parser.current_emote == "neutral"
        assert clean == "Hello world."
        assert len(clauses) == 1
        assert clauses[0].emote == "neutral"

        # Bare shorthand & alias emotion brackets (e.g. [joy], [joking], [playfully]) must also strip cleanly
        clauses.clear()
        shorthand_chunks = [
            LlmTokenChunkEvent("[jo", "turn-3"),
            LlmTokenChunkEvent("y] Hey there!", "turn-3", is_final=True),
        ]
        clean3 = "".join([await parser.feed(ch) for ch in shorthand_chunks])
        assert parser.current_emote == "joy"
        assert clean3 == "Hey there!"
        assert clauses[0].text == "Hey there!"
        assert clauses[0].emote == "joy"

        clauses.clear()
        clean4 = await parser.feed(
            LlmTokenChunkEvent("[joking] Pretty much, bud!", "turn-4", is_final=True)
        )
        assert parser.current_emote == "smug"
        assert clean4 == "Pretty much, bud!"
        assert clauses[0].text == "Pretty much, bud!"
        assert clauses[0].emote == "smug"

        clauses.clear()
        clean5 = await parser.feed(
            LlmTokenChunkEvent("[winking] Secret hint [1].", "turn-5", is_final=True)
        )
        assert parser.current_emote == "neutral"
        assert clean5 == "Secret hint [1]."

        # Stage directions (*Scratching my head*, *laughs*, (sighs)) and markdown must strip cleanly
        clauses.clear()
        stage_chunks = [
            LlmTokenChunkEvent("*Scratch", "turn-6"),
            LlmTokenChunkEvent("ing my head* Hey, ", "turn-6"),
            LlmTokenChunkEvent("that's **really** cool! ", "turn-6"),
            LlmTokenChunkEvent("(chuckles) Right?", "turn-6", is_final=True),
        ]
        clean6 = "".join([await parser.feed(ch) for ch in stage_chunks])
        assert parser.current_emote == "confused"
        assert "*Scratching my head*" not in clean6
        assert "**" not in clean6
        assert clean6.startswith("Hey, that's really cool!")
        spoken6 = " ".join(c.text for c in clauses)
        assert "*" not in spoken6
        assert "(chuckles)" not in spoken6
        assert "Hey, that's really cool!" in spoken6

        # Math multiplication with spaces around * must stay untouched
        clauses.clear()
        clean7 = await parser.feed(
            LlmTokenChunkEvent("[emote:confident] 3 * 4 is 12.", "turn-7", is_final=True)
        )
        assert clean7 == "3 * 4 is 12."

    @pytest.mark.asyncio
    async def test_franglais_clause_splitting_and_comma_threshold(self) -> None:
        bus = AIBus()
        clauses: list[TtsSpeakClauseEvent] = []
        bus.subscribe(TtsSpeakClauseEvent, clauses.append)

        parser = StreamingTagParser(bus=bus)
        # Short comma (<5 words) + inline [en] switch + long comma (>=5 words) + decimal number
        text = (
            "[emote:ironic][fr] Attends, [en] that shader uniform is inverted, "
            "and the value 3.14 should be checked at 12:30; got it?"
        )
        clean = await parser.feed(LlmTokenChunkEvent(text, "turn-franglais", is_final=True))

        assert clean == (
            "Attends, that shader uniform is inverted, "
            "and the value 3.14 should be checked at 12:30; got it?"
        )
        assert [c.text for c in clauses] == [
            "Attends,",
            "that shader uniform is inverted,",
            "and the value 3.14 should be checked at 12:30;",
            "got it?",
        ]
        assert [c.lang for c in clauses] == ["fr", "en", "en", "en"]
        assert all(c.emote == "ironic" for c in clauses)
        assert [c.clause_index for c in clauses] == [0, 1, 2, 3]

    @pytest.mark.asyncio
    async def test_short_comma_does_not_split_same_language(self) -> None:
        bus = AIBus()
        clauses: list[TtsSpeakClauseEvent] = []
        bus.subscribe(TtsSpeakClauseEvent, clauses.append)

        parser = StreamingTagParser(bus=bus)
        clean = await parser.feed(
            LlmTokenChunkEvent("[emote:joy][fr] Oui, tout marche bien !", "turn-short", is_final=True)
        )
        assert clean == "Oui, tout marche bien !"
        assert len(clauses) == 1
        assert clauses[0].text == "Oui, tout marche bien !"
        assert clauses[0].lang == "fr"


class TestRmsLipSyncTracker:
    @pytest.mark.asyncio
    async def test_60hz_ema_rms_thresholds_and_reset(self) -> None:
        bus = AIBus()
        events: list[AvatarStateEvent] = []
        bus.subscribe(AvatarStateEvent, events.append)

        tracker = RmsLipSyncTracker(bus=bus)

        # 400 samples = 16.67 ms at 24 kHz
        quiet = np.full(400, 0.01, dtype=np.float32)
        ev1 = await tracker.process_chunk(quiet, emote="confident")
        assert pytest.approx(ev1.rms, abs=1e-5) == 0.0065  # 0.65 * 0.01
        assert ev1.mouth_open == "closed"
        assert ev1.is_speaking is False
        assert ev1.emote == "confident"

        # Drive EMA into "half" band [0.025, 0.095)
        mid = np.full(400, 0.08, dtype=np.float32)
        ev2 = await tracker.process_chunk(mid)
        expected_ema2 = 0.65 * 0.08 + 0.35 * 0.0065  # ~0.054275
        assert pytest.approx(ev2.rms, abs=1e-5) == expected_ema2
        assert ev2.mouth_open == "half"
        assert ev2.is_speaking is True

        # Drive EMA into "open" band >= 0.095
        loud = np.full(400, 0.25, dtype=np.float32)
        ev3 = await tracker.process_chunk(loud, clause_boundary=True)
        expected_ema3 = 0.65 * 0.25 + 0.35 * expected_ema2  # ~0.181496
        assert pytest.approx(ev3.rms, abs=1e-5) == expected_ema3
        assert ev3.mouth_open == "open"
        assert ev3.is_speaking is True
        assert ev3.clause_boundary is True

        # Exact boundary checks on classify_mouth
        assert tracker.classify_mouth(0.024999) == "closed"
        assert tracker.classify_mouth(0.025) == "half"
        assert tracker.classify_mouth(0.094999) == "half"
        assert tracker.classify_mouth(0.095) == "open"

        # Reset sets EMA back to 0.0 and mouth_open="closed"
        ev4 = await tracker.reset()
        assert ev4.rms == 0.0
        assert ev4.mouth_open == "closed"
        assert ev4.is_speaking is False
        assert len(events) == 4


class TestAvatarBridge:
    def test_manifest_and_properties_loaded(self, tmp_path: Path) -> None:
        bus = AIBus()
        bridge = AvatarBridge(bus=bus)

        manifest = json.loads(bridge.manifestJson)
        assert manifest["avatar_name"] == "starry_neko"
        assert set(manifest["emotions"].keys()) == set(VALID_EMOTES)
        assert bridge.currentEmote == "neutral"
        assert bridge.currentPose == "pose3_neutral"
        assert bridge.mouthState == "closed"
        assert bridge.isSpeaking is False
        assert Path(bridge.fallbackCutoutPath).exists()
        assert Path(bridge.avatarBaseDir).exists()

        # Custom XDG manifest path override works cleanly
        custom_manifest = tmp_path / "manifest.json"
        custom_manifest.write_text(
            json.dumps(
                {
                    "avatar_name": "custom_pack",
                    "emotions": {"neutral": {"pose": "pose3_neutral", "face": "p3_neutral"}},
                }
            ),
            encoding="utf-8",
        )
        custom_bridge = AvatarBridge(manifest_path=custom_manifest)
        assert json.loads(custom_bridge.manifestJson)["avatar_name"] == "custom_pack"

    @pytest.mark.asyncio
    async def test_w3_telemetry_toggle_triggers_spatial_manager_tuck(self, tmp_path: Path) -> None:
        daemon = CoreDaemon(
            socket_path=tmp_path / "daemon.sock",
            config_path=tmp_path / "config.json",
        )
        ai_bus = AIBus()
        spatial_calls: list[tuple[str, dict[str, str]]] = []
        bridge = AvatarBridge(
            bus=ai_bus,
            ipc_bus=daemon.ipc_bus,
            spatial_callback=lambda topic, payload: spatial_calls.append((topic, payload)),
        )

        assert bridge.telemetryOpen is False
        assert daemon.spatial_manager.is_tucked("06_music_player") is False

        # Open W3 -> spatial_expand 07_ai_assistant:W3 -> 06_music_player tucked
        bridge.toggleTelemetry()
        await asyncio.sleep(0.02)
        assert bridge.telemetryOpen is True
        assert spatial_calls[-1] == ("spatial_expand", {"trigger": "07_ai_assistant:W3"})
        assert daemon.spatial_manager.is_tucked("06_music_player") is True
        assert daemon.spatial_manager.get_widget_mode("06_music_player") == "mini_tucked"

        # Close W3 -> spatial_collapse 07_ai_assistant:W3 -> 06_music_player restored
        bridge.toggleTelemetry()
        await asyncio.sleep(0.02)
        assert bridge.telemetryOpen is False
        assert spatial_calls[-1] == ("spatial_collapse", {"trigger": "07_ai_assistant:W3"})
        assert daemon.spatial_manager.is_tucked("06_music_player") is False
        assert daemon.spatial_manager.get_widget_mode("06_music_player") == "expanded"

    @pytest.mark.asyncio
    async def test_tool_result_ready_auto_opens_w2_and_streams_chat(self) -> None:
        bus = AIBus()
        user_inputs: list[UserInputEvent] = []
        bus.subscribe(UserInputEvent, user_inputs.append)
        cancelled_jobs: list[str] = []

        bridge = AvatarBridge(
            bus=bus,
            cancel_job_callback=lambda jid: cancelled_jobs.append(jid),
        )

        bridge.sendUserMessage("Refactor the shader please")
        await asyncio.sleep(0.01)
        assert len(user_inputs) == 1
        assert user_inputs[0].text == "Refactor the shader please"
        assert len(bridge.chatMessages) == 1
        assert bridge.chatMessages[0]["role"] == "user"

        turn_id = user_inputs[0].turn_id
        await bus.publish(
            LlmTokenChunkEvent("[emote:confident][en] Sent to Argon.", turn_id, is_final=True)
        )
        assert bridge.currentEmote == "confident"
        assert bridge.currentPose == "pose1_energetic"
        assert len(bridge.chatMessages) == 2
        assert bridge.chatMessages[1]["text"] == "Sent to Argon."

        await bus.publish(
            ToolCallRequestedEvent(
                tool_name="delegate_project",
                args={"goal": "Refactor shader"},
                turn_id=turn_id,
                job_id="job-42",
            )
        )
        assert len(bridge.telemetry["cloud_jobs"]) == 1
        assert bridge.telemetry["status_label"] == "CLOUD: NEON 4"

        assert bridge.artifactOpen is False
        await bus.publish(
            ToolResultReadyEvent(
                job_id="job-42",
                tool_name="delegate_project",
                summary="Shader refactor diff ready",
                artifact_md="```glsl\n// updated shader\n```",
                status="ok",
                turn_id=turn_id,
            )
        )
        assert bridge.artifactOpen is True
        assert bridge.artifactMarkdown == "```glsl\n// updated shader\n```"
        assert bridge.artifactTitle == "Shader refactor diff ready"
        assert bridge.chatMessages[1]["hasArtifact"] is True
        assert bridge.telemetry["cloud_jobs"] == []

        # Telemetry updates, mic, discord mic, and job cancellation slots
        await bus.publish(
            TelemetryUpdateEvent(
                source="llm_manager",
                active_model="Qwen2.5-1.5B-Instruct-Q4_K_M.gguf",
                vram_mb=740,
                dream_state="GARDENING (4T)",
                pending_turns=3,
            )
        )
        assert bridge.telemetry["vram_mb"] == 740
        assert bridge.telemetry["status_label"] == "GAMING 1.5B"

        bridge.toggleMic()
        assert bridge.telemetry["mic_active"] is True
        assert bridge.telemetry["status_label"] == "LISTENING"

        bridge.toggleDiscordMic()
        await asyncio.sleep(0.01)
        assert bridge.telemetry["discord_broadcast"] is True

        await bus.publish(
            ToolCallRequestedEvent(
                tool_name="delegate_project",
                args={"goal": "Another job"},
                turn_id=turn_id,
                job_id="job-99",
            )
        )
        bridge.cancelCloudJob("job-99")
        assert cancelled_jobs == ["job-99"]
        assert bridge.telemetry["cloud_jobs"] == []


@pytest.fixture(scope="module")
def qapp() -> QGuiApplication:
    return QGuiApplication.instance() or QGuiApplication([])


class TestQmlCompilationAndSvgRules:
    def _build_engine(self, tmp_path: Path, bridge: AvatarBridge) -> QQmlEngine:
        engine = QQmlEngine()
        engine.addImportPath(str(AppPaths.UI_DIR))
        engine.addImageProvider("wallpaper", WallpaperProvider())
        ctx = engine.rootContext()
        ctx.setContextProperty("AppPaths", AppPathsContext())
        ctx.setContextProperty("ThemeTokens", ThemeTokens(
            kdeglobals_path=tmp_path / "kdeglobals",
            gtk_css_path=tmp_path / "colors.css",
        ))
        ctx.setContextProperty("WidgetId", "07_ai_assistant")
        ctx.setContextProperty("AiCompanionBridge", bridge)
        return engine

    def test_pure_ascii_and_valid_svg_icons_across_all_qml_files(self) -> None:
        qml_files = [
            UI_DIR / "GlassChatBubble.qml",
            UI_DIR / "PNGTuberStage.qml",
            UI_DIR / "AiCompanionWidget.qml",
        ]
        all_icons: set[str] = set()
        for qml_file in qml_files:
            assert qml_file.exists(), f"Missing QML file: {qml_file}"
            text = qml_file.read_text(encoding="utf-8")
            non_ascii = [(idx, ch) for idx, ch in enumerate(text) if ord(ch) > 127]
            assert non_ascii == [], f"Found non-ASCII chars in {qml_file.name}: {non_ascii}"

            # Extract quoted icon names from SvgIcon `name:` bindings (including ternaries)
            for match in re.finditer(r"name:\s*([^\n]+)", text):
                expr = match.group(1)
                for icon_name in re.findall(r'"([a-z0-9_]+)"', expr):
                    all_icons.add(icon_name)

        expected_icons = {
            "mic",
            "mic_off",
            "send",
            "cpu_telemetry",
            "copy",
            "close",
            "expand_drawer",
            "sparkle",
            "document_code",
            "info_pulse",
        }
        assert expected_icons.issubset(all_icons)
        for icon in all_icons:
            svg_path = AppPaths.ICONS_DIR / f"{icon}.svg"
            assert svg_path.exists(), f"Missing SVG asset: {svg_path}"

    def test_qml_components_compile_with_zero_errors(self, qapp: QGuiApplication, tmp_path: Path) -> None:
        bridge = AvatarBridge()
        engine = self._build_engine(tmp_path, bridge)

        expected_dims = {
            "GlassChatBubble.qml": (373, None),
            "PNGTuberStage.qml": (405, 720),
            "AiCompanionWidget.qml": (901, 846),
        }

        components = []
        created_objs = []
        for filename, (exp_w, exp_h) in expected_dims.items():
            qml_path = UI_DIR / filename
            comp = QQmlComponent(engine, QUrl.fromLocalFile(str(qml_path)))
            errors = [e.toString() for e in comp.errors()]
            assert errors == [], f"{filename} failed QML compilation: {errors}"
            obj = comp.create()
            assert obj is not None, f"{filename} failed instantiation: {comp.errorString()}"
            assert obj.property("width") == exp_w
            if exp_h is not None:
                assert obj.property("height") == exp_h
            components.append(comp)
            created_objs.append(obj)

        # Verify strict Y=280px bust clearance, W2/W3/W1c reactivity, and pose mapping
        stage_obj = created_objs[1]
        assert stage_obj.property("activePose") == "pose3_neutral"
        assert stage_obj.property("hasPoseAssets") is False

        main_widget = created_objs[-1]
        assert main_widget.property("isCompact") is False
        bridge.toggleTelemetry()
        assert main_widget.property("telemetryOpen") is True
        bridge.setTelemetryOpen(False)
        assert main_widget.property("telemetryOpen") is False
        bridge.setTelemetryOpen(True)
        assert main_widget.property("telemetryOpen") is True
        bridge.openArtifact("# Diff", "Test Diff")
        assert main_widget.property("artifactOpen") is True
        bridge.setCompactMode(True)
        assert main_widget.property("isCompact") is True

        qml_src = (UI_DIR / "AiCompanionWidget.qml").read_text(encoding="utf-8")
        assert "telemBtnHover" in qml_src
        assert "telemGapHover" in qml_src
        assert "w3Hover" in qml_src
        assert "interval: 180" in qml_src

        for obj in created_objs:
            obj.deleteLater()
