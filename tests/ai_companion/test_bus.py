"""Unit tests for Widget 07 frozen AI Event Bus, concurrency primitives, and config."""
from __future__ import annotations

import asyncio
import json
import sys
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SRC_DIR = PROJECT_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from ai_companion.bus import (  # noqa: E402
    EVENT_TYPES,
    MODEL_FAMILY_PRESETS,
    TOPIC_TO_EVENT,
    VALID_EMOTES,
    AgyCliConfig,
    AIBus,
    AIConfig,
    AvatarStateEvent,
    LlmTokenChunkEvent,
    TelemetryUpdateEvent,
    ToolCallRequestedEvent,
    ToolResultReadyEvent,
    TtsSpeakClauseEvent,
    UserInputEvent,
    VadSpeechStartEvent,
)


class TestEventDataclasses:
    def test_all_eight_events_registered_and_frozen(self) -> None:
        expected_topics = {
            UserInputEvent: "user_input",
            VadSpeechStartEvent: "vad_speech_start",
            LlmTokenChunkEvent: "llm_token_chunk",
            ToolCallRequestedEvent: "tool_call_requested",
            ToolResultReadyEvent: "tool_result_ready",
            TtsSpeakClauseEvent: "tts_speak_clause",
            AvatarStateEvent: "avatar_state",
            TelemetryUpdateEvent: "telemetry_update",
        }
        assert len(EVENT_TYPES) == 8
        assert set(EVENT_TYPES) == set(expected_topics.keys())
        for cls, topic in expected_topics.items():
            assert cls.topic == topic
            assert TOPIC_TO_EVENT[topic] is cls

    def test_user_input_event_defaults_and_immutability(self) -> None:
        ev1 = UserInputEvent(text="Salut !")
        ev2 = UserInputEvent(text="Hi there", lang_hint="en", source="voice")
        assert ev1.topic == "user_input"
        assert ev1.lang_hint == "mixed"
        assert ev1.source == "text"
        assert isinstance(ev1.timestamp, float) and ev1.timestamp > 0
        assert ev1.turn_id and ev1.turn_id != ev2.turn_id
        assert ev2.lang_hint == "en"
        assert ev2.source == "voice"

        with pytest.raises(FrozenInstanceError):
            ev1.text = "mutated"  # type: ignore[misc]

    def test_remaining_seven_event_dataclasses(self) -> None:
        vad = VadSpeechStartEvent()
        assert vad.topic == "vad_speech_start"
        assert vad.timestamp > 0

        chunk = LlmTokenChunkEvent(delta_text="bonjour", turn_id="t1")
        assert chunk.topic == "llm_token_chunk"
        assert chunk.is_final is False

        req1 = ToolCallRequestedEvent(
            tool_name="ask_fast_brain", args={"query": "2+2", "lang": "en"}, turn_id="t1"
        )
        req2 = ToolCallRequestedEvent(
            tool_name="delegate_project",
            args={"goal": "refactor", "workspace_path": "/tmp", "deliverable_type": "code_diff"},
            turn_id="t2",
        )
        assert req1.topic == "tool_call_requested"
        assert req1.job_id and req1.job_id != req2.job_id

        res = ToolResultReadyEvent(job_id=req1.job_id, tool_name="ask_fast_brain", summary="4")
        assert res.topic == "tool_result_ready"
        assert res.artifact_md == ""
        assert res.status == "ok"
        assert res.turn_id == ""

        tts = TtsSpeakClauseEvent(text="Allons-y !", lang="fr")
        assert tts.topic == "tts_speak_clause"
        assert tts.emote == "neutral"
        assert tts.turn_id == ""
        assert tts.clause_index == 0

        avatar = AvatarStateEvent()
        assert avatar.topic == "avatar_state"
        assert avatar.emote == "neutral"
        assert avatar.rms == 0.0
        assert avatar.mouth_open == "closed"
        assert avatar.is_speaking is False
        assert avatar.clause_boundary is False

        telem = TelemetryUpdateEvent(source="llm_manager", active_model="3B", vram_mb=1150)
        assert telem.topic == "telemetry_update"
        assert telem.source == "llm_manager"
        assert telem.active_model == "3B"
        assert telem.vram_mb == 1150
        assert telem.extra == {}

        for ev in (vad, chunk, req1, res, tts, avatar, telem):
            with pytest.raises(FrozenInstanceError):
                setattr(ev, "topic", "other")


class TestAIBus:
    @pytest.mark.asyncio
    async def test_subscribe_by_type_topic_wildcard_and_unsubscribe(self) -> None:
        bus = AIBus()
        by_type: list[LlmTokenChunkEvent] = []
        by_topic: list[LlmTokenChunkEvent] = []
        by_wildcard: list[object] = []

        async def async_handler(ev: LlmTokenChunkEvent) -> None:
            by_type.append(ev)

        def sync_handler(ev: LlmTokenChunkEvent) -> None:
            by_topic.append(ev)

        def wildcard_handler(ev: object) -> None:
            by_wildcard.append(ev)

        unsub_type = bus.subscribe(LlmTokenChunkEvent, async_handler)
        unsub_topic = bus.subscribe("llm_token_chunk", sync_handler)
        unsub_wild = bus.subscribe("*", wildcard_handler)

        e1 = LlmTokenChunkEvent(delta_text="Hel", turn_id="t1", is_final=False)
        e2 = AvatarStateEvent(emote="joy", rms=0.2, mouth_open="open", is_speaking=True)
        await bus.publish(e1)
        await bus.publish(e2)

        assert by_type == [e1]
        assert by_topic == [e1]
        assert by_wildcard == [e1, e2]

        # Unsubscribe is effective and idempotent
        unsub_type()
        unsub_type()
        unsub_topic()
        e3 = LlmTokenChunkEvent(delta_text="lo", turn_id="t1", is_final=True)
        await bus.publish(e3)

        assert by_type == [e1]
        assert by_topic == [e1]
        assert by_wildcard == [e1, e2, e3]
        unsub_wild()

    @pytest.mark.asyncio
    async def test_subscriber_error_isolation(self, caplog: pytest.LogCaptureFixture) -> None:
        bus = AIBus()
        received: list[str] = []

        def broken_sync(_ev: AvatarStateEvent) -> None:
            raise RuntimeError("sync boom")

        async def broken_async(_ev: AvatarStateEvent) -> None:
            raise ValueError("async boom")

        async def healthy_handler(ev: AvatarStateEvent) -> None:
            received.append(ev.emote)

        bus.subscribe(AvatarStateEvent, broken_sync)
        bus.subscribe(AvatarStateEvent, broken_async)
        bus.subscribe(AvatarStateEvent, healthy_handler)

        await bus.publish(AvatarStateEvent(emote="smug"))
        assert received == ["smug"]
        assert "sync boom" in caplog.text
        assert "async boom" in caplog.text

    @pytest.mark.asyncio
    async def test_gpu_model_lock_mutual_exclusion(self) -> None:
        bus = AIBus()
        in_critical = 0
        max_concurrent = 0

        async def worker(delay: float) -> None:
            nonlocal in_critical, max_concurrent
            async with bus.gpu_model_lock:
                in_critical += 1
                max_concurrent = max(max_concurrent, in_critical)
                await asyncio.sleep(delay)
                in_critical -= 1

        await asyncio.gather(worker(0.02), worker(0.02), worker(0.02))
        assert max_concurrent == 1
        assert not bus.gpu_model_lock.locked()

    @pytest.mark.asyncio
    async def test_dream_abort_event_auto_fires_and_clears(self) -> None:
        bus = AIBus()
        assert not bus.dream_abort_event.is_set()

        # Non-preempting events do NOT set dream_abort_event
        await bus.publish(TelemetryUpdateEvent(source="memory_graph", dream_state="idle"))
        assert not bus.dream_abort_event.is_set()

        # Dream abort must already be set when VadSpeechStartEvent subscribers execute
        observed_in_handler: list[bool] = []
        bus.subscribe(
            VadSpeechStartEvent, lambda _ev: observed_in_handler.append(bus.dream_abort_event.is_set())
        )
        await bus.publish(VadSpeechStartEvent())
        assert bus.dream_abort_event.is_set()
        assert observed_in_handler == [True]

        bus.clear_dream_abort()
        assert not bus.dream_abort_event.is_set()

        # UserInputEvent also triggers dream_abort_event
        await bus.publish(UserInputEvent(text="Ping"))
        assert bus.dream_abort_event.is_set()

    def test_invalid_subscribe_target_raises(self) -> None:
        bus = AIBus()
        with pytest.raises(ValueError):
            bus.subscribe("", lambda _ev: None)
        with pytest.raises(TypeError):
            bus.subscribe(object, lambda _ev: None)  # type: ignore[arg-type]


class TestAIConfig:
    def test_defaults_and_no_mlock(self) -> None:
        cfg = AIConfig()
        assert cfg.shm_cache_dir == "/dev/shm/smart_ai_cache"
        assert cfg.shm_cap_bytes == int(4.5 * 1024**3)
        assert cfg.model_family == "qwen3.5"
        assert cfg.gaming_model_name == "Qwen3.5-2B-Q4_K_M.gguf"
        assert cfg.desktop_model_name == "Qwen3.5-4B-Q4_K_M.gguf"
        assert cfg.dream_backend == "cloud"
        assert cfg.live_ctx_size == 16384
        assert cfg.cpu_ctx_size == 8192
        assert cfg.live_port == 8081
        assert cfg.dream_port == 8082
        assert cfg.models_dir == "~/.local/share/smart-widgets/models"
        assert cfg.vault_path == "~/Documents/SmartWidgetVault"
        assert cfg.avatar_pack == "starry_neko"
        assert cfg.voice_mode == "ptt"
        assert cfg.discord_broadcast is False

        assert isinstance(cfg.agy_cli, AgyCliConfig)
        assert cfg.agy_cli.binary == "agy"
        assert cfg.agy_cli.fast_args == [
            "--model",
            "gemini-4-hydrogen-low",
            "--output-format",
            "text",
            "--disable-slash-commands",
            "-p",
            "{prompt}",
        ]
        assert cfg.agy_cli.project_args == [
            "--model",
            "gemini-4-neon-medium",
            "--output-format",
            "text",
            "--disable-slash-commands",
            "--add-dir",
            "{workspace}",
            "-p",
            "{prompt}",
        ]
        assert cfg.agy_cli.fast_timeout_s == 45.0
        assert cfg.agy_cli.project_timeout_s == 300.0
        assert cfg.agy_cli.max_concurrent_projects == 2

        bus_source = (PROJECT_ROOT / "src" / "ai_companion" / "bus.py").read_text(encoding="utf-8")
        assert "--mlock" not in bus_source

    def test_from_dict_partial_and_nested_overrides(self) -> None:
        # Direct section dict
        cfg = AIConfig.from_dict(
            {
                "voice_mode": "vad",
                "discord_broadcast": True,
                "live_port": 8091,
                "agy_cli": {
                    "binary": "/usr/local/bin/agy",
                    "fast_timeout_s": 22.5,
                    "max_concurrent_projects": 1,
                },
            }
        )
        assert cfg.voice_mode == "vad"
        assert cfg.discord_broadcast is True
        assert cfg.live_port == 8091
        assert cfg.dream_port == 8082  # preserved default
        assert cfg.agy_cli.binary == "/usr/local/bin/agy"
        assert cfg.agy_cli.fast_timeout_s == 22.5
        assert cfg.agy_cli.project_timeout_s == 300.0  # preserved default
        assert cfg.agy_cli.max_concurrent_projects == 1
        assert cfg.agy_cli.fast_args[0] == "--model"

        # Top-level config dict with ai_companion key
        wrapped = AIConfig.from_dict({"schedules": {}, "ai_companion": {"avatar_pack": "custom"}})
        assert wrapped.avatar_pack == "custom"
        assert wrapped.voice_mode == "ptt"

        assert AIConfig.from_dict(None) == AIConfig()
        assert AIConfig.from_dict({}) == AIConfig()

    def test_load_from_file_and_fallbacks(self, tmp_path: Path) -> None:
        cfg_file = tmp_path / "config.json"
        cfg_file.write_text(
            json.dumps(
                {
                    "schedules": {},
                    "ai_companion": {
                        "voice_mode": "vad",
                        "vault_path": "/tmp/vault",
                        "agy_cli": {"project_timeout_s": 180},
                    },
                }
            ),
            encoding="utf-8",
        )
        loaded = AIConfig.load(cfg_file)
        assert loaded.voice_mode == "vad"
        assert loaded.vault_path == "/tmp/vault"
        assert loaded.agy_cli.project_timeout_s == 180.0
        assert loaded.agy_cli.fast_timeout_s == 45.0

        # Missing file -> defaults
        assert AIConfig.load(tmp_path / "nonexistent.json") == AIConfig()

        # Malformed JSON -> defaults
        bad_file = tmp_path / "bad.json"
        bad_file.write_text("{not valid json", encoding="utf-8")
        assert AIConfig.load(bad_file) == AIConfig()

    def test_voice_speed_clamping_model_family_presets_and_settings_aliases(self) -> None:
        assert set(MODEL_FAMILY_PRESETS.keys()) == {"qwen3.5", "gemma4", "gemma3", "qwen2.5"}

        cfg_g4 = AIConfig.from_dict(
            {
                "model_family": "gemma4",
                "voice_en": "af_bella",
                "voice_fr": "ff_siwis",
                "voice_speed": 2.5,
                "voice_input_mode": "VAD",
                "discord_virtual_mic": True,
                "memory_brain_path": "/tmp/custom_brain",
            }
        )
        assert cfg_g4.model_family == "gemma4"
        assert cfg_g4.gaming_model_name == "gemma-4-E2B-it-Q4_K_M.gguf"
        assert cfg_g4.desktop_model_name == "gemma-4-E4B-it-Q4_K_M.gguf"
        assert cfg_g4.dream_model_name == "gemma-4-12B-it-Q4_K_M.gguf"
        assert cfg_g4.voice_en == "af_bella"
        assert cfg_g4.voice_fr == "ff_siwis"
        assert cfg_g4.voice_speed == 1.35
        assert cfg_g4.voice_mode == "vad"
        assert cfg_g4.discord_broadcast is True
        assert cfg_g4.memory_brain_path == "/tmp/custom_brain"

        cfg_slow = AIConfig.from_dict({"model_family": "gemma3", "voice_speed": 0.2})
        assert cfg_slow.voice_speed == 0.75
        assert cfg_slow.desktop_model_name == "gemma-3-4b-it-Q4_K_M.gguf"


class TestValidEmotes:
    def test_valid_emotes_matches_starry_neko_manifest(self) -> None:
        manifest_path = PROJECT_ROOT / "assets" / "avatar" / "starry_neko" / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest_emotes = tuple(manifest["emotions"].keys())

        assert len(VALID_EMOTES) == 16
        assert VALID_EMOTES == manifest_emotes

