"""Unit tests for Qwen3-TTS custom emotion voice cloning, Kokoro fallback, and GPU split."""
from __future__ import annotations

import asyncio
import json
import struct
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from ai_companion.bus import AIBus, AIConfig, TtsSpeakClauseEvent, VadSpeechStartEvent
from ai_companion.llm_manager import (
    DEFAULT_DESKTOP_CO_RESIDENT_GPU_LAYERS,
    DEFAULT_DESKTOP_HYBRID_THREADS,
    LocalLLMManager,
)
from ai_companion.qwen_tts import (
    QWEN_TTS_CHUNK_SAMPLES,
    CustomVoiceLibrary,
    Qwen3TtsEngine,
)
from ai_companion.voice_pipeline import BilingualKokoroTTS, VoicePipeline


class _DummyProc:
    def __init__(self, pid: int = 4242) -> None:
        self.pid = pid
        self.returncode: int | None = None
        self.terminated = False

    def terminate(self) -> None:
        self.terminated = True
        self.returncode = 0

    def kill(self) -> None:
        self.terminated = True
        self.returncode = -9

    async def wait(self) -> int:
        if self.returncode is None:
            self.returncode = 0
        return self.returncode


def _make_voice_dir(tmp_path: Path, *, with_latents: bool = True) -> Path:
    vdir = tmp_path / "voices"
    vdir.mkdir(parents=True, exist_ok=True)
    for fname in ("neutral.wav", "confident_1.wav", "confident_2.wav", "joy.wav"):
        (vdir / fname).write_bytes(b"RIFF\x24\x00\x00\x00WAVEfmt ")
        if with_latents:
            stem = Path(fname).stem
            (vdir / f"{stem}.spk").write_bytes(b"SPK_LATENT")
            (vdir / f"{stem}.rvq").write_bytes(b"RVQ_LATENT")

    manifest = {
        "voice_name": "test_anime",
        "emotes": {
            "neutral": [{"file": "neutral.wav", "transcript": "Hello there.", "duration_s": 5.0}],
            "joy": [{"file": "joy.wav", "transcript": "Yay, awesome!", "duration_s": 6.0}],
            "confident": [
                {"file": "confident_1.wav", "transcript": "Easy win.", "duration_s": 5.5},
                {"file": "confident_2.wav", "transcript": "Easy win.", "duration_s": 5.8},
            ],
        },
    }
    (vdir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return vdir


def test_custom_voice_library_round_robin_and_fallback(tmp_path: Path) -> None:
    vdir = _make_voice_dir(tmp_path, with_latents=True)
    lib = CustomVoiceLibrary(vdir)

    assert lib.is_available
    assert len(lib.all_takes) == 4

    # Multi-take round-robin on 'confident'
    t1 = lib.pick_take("confident")
    t2 = lib.pick_take("confident")
    t3 = lib.pick_take("confident")
    assert t1 is not None and t2 is not None and t3 is not None
    assert t1.voice_id == "confident_1"
    assert t2.voice_id == "confident_2"
    assert t3.voice_id == "confident_1"
    assert t1.spk_path is not None and t1.rvq_path is not None

    # Sibling emotion fallback: hyped -> joy
    hyped = lib.pick_take("hyped")
    assert hyped is not None
    assert hyped.emote == "joy"

    # Unknown emotion falls back to neutral
    unknown = lib.pick_take("nonexistent_emote")
    assert unknown is not None
    assert unknown.emote == "neutral"


@pytest.mark.asyncio
async def test_qwen3_tts_engine_register_stream_and_gaming_pause(tmp_path: Path) -> None:
    vdir = _make_voice_dir(tmp_path, with_latents=True)
    talker = tmp_path / "talker.gguf"
    codec = tmp_path / "codec.gguf"
    talker.write_bytes(b"GGUF")
    codec.write_bytes(b"GGUF")

    registered_payloads: list[dict[str, Any]] = []
    speech_requests: list[dict[str, Any]] = []

    async def handle_health(_request: web.Request) -> web.Response:
        return web.json_response({"status": "ok"})

    async def handle_voices(request: web.Request) -> web.Response:
        body = await request.json()
        registered_payloads.append(body)
        return web.json_response({"status": "registered", "name": body["name"]})

    async def handle_speech(request: web.Request) -> web.StreamResponse:
        body = await request.json()
        speech_requests.append(body)
        resp = web.StreamResponse(status=200, headers={"Content-Type": "audio/pcm"})
        await resp.prepare(request)
        # Stream 1000 samples (2.5 frames of 400 samples) as s16le
        samples = [int(0.25 * 32767)] * 1000
        raw = struct.pack(f"<{len(samples)}h", *samples)
        await resp.write(raw[:900])
        await resp.write(raw[900:])
        await resp.write_eof()
        return resp

    app = web.Application()
    app.router.add_get("/health", handle_health)
    app.router.add_post("/v1/audio/voices", handle_voices)
    app.router.add_post("/v1/audio/speech", handle_speech)

    spawned: list[tuple[str, ...]] = []
    procs: list[_DummyProc] = []

    async def fake_spawn(*cmd: str, **_kwargs: Any) -> _DummyProc:
        spawned.append(cmd)
        p = _DummyProc()
        procs.append(p)
        return p

    async with TestServer(app) as server:
        cfg = AIConfig(
            models_dir=str(tmp_path),
            tts_port=server.port,
            qwen_tts_voice_dir=str(vdir),
            qwen_tts_talker_model="talker.gguf",
            qwen_tts_codec_model="codec.gguf",
            qwen_tts_device="CUDA0",
        )
        engine = Qwen3TtsEngine(
            cfg,
            binary_resolver=lambda _b: "/usr/bin/tts-server",
            subprocess_factory=fake_spawn,
        )
        assert engine.can_launch()
        ok = await engine.start()
        assert ok is True
        assert engine.is_ready is True
        assert len(spawned) == 1
        assert "--device" in spawned[0] and "CUDA0" in spawned[0]
        assert len(registered_payloads) == 4
        # Pre-encoded spk_b64 + rvq_b64 preferred over wav_b64
        assert all("spk_b64" in p and "rvq_b64" in p for p in registered_payloads)

        # Stream a French clause with confident emote
        frames = [
            f async for f in engine.stream_clause("On gère ça facile !", lang="fr", emote="confident")
        ]
        assert len(frames) == 3  # 1000 samples -> 400 + 400 + padded 400
        assert all(f.shape == (QWEN_TTS_CHUNK_SAMPLES,) and f.dtype == np.float32 for f in frames)
        assert speech_requests[-1]["voice"] == "confident_1"
        assert speech_requests[-1]["language"] == "French"

        # Gaming pause stops tts-server immediately
        await engine.set_gaming_paused(True)
        assert engine.gaming_paused is True
        assert engine.is_ready is False
        assert procs[-1].terminated is True

        # Stream returns nothing while gaming-paused
        paused_frames = [f async for f in engine.stream_clause("Hello", lang="en", emote="joy")]
        assert paused_frames == []

        # Resuming desktop restarts tts-server
        await engine.set_gaming_paused(False)
        assert engine.is_ready is True
        assert len(spawned) == 2

        await engine.stop(close_session=True)


@pytest.mark.asyncio
async def test_voice_pipeline_uses_qwen3_tts_and_falls_back_to_kokoro(tmp_path: Path) -> None:
    bus = AIBus()
    cfg = AIConfig(tts_backend="qwen3_tts")
    written_pcm: list[np.ndarray] = []

    class _FakeQwen:
        def __init__(self) -> None:
            self.gaming_paused = False
            self.calls: list[tuple[str, str, str]] = []

        def can_launch(self) -> bool:
            return True

        async def start(self) -> bool:
            return True

        async def stop(self, *, close_session: bool = False) -> None:  # noqa: ARG002
            return None

        async def stream_clause(
            self,
            text: str,
            *,
            lang: str = "en",
            emote: str = "neutral",
            cancel_event: asyncio.Event | None = None,  # noqa: ARG002
            chunk_samples: int = 400,  # noqa: ARG002
        ):
            self.calls.append((text, lang, emote))
            if self.gaming_paused:
                return
            # Yield two distinctive constant frames (amplitude 0.42)
            yield np.full(400, 0.42, dtype=np.float32)
            yield np.full(400, 0.42, dtype=np.float32)

    fake_qwen = _FakeQwen()
    kokoro_mock = BilingualKokoroTTS(
        model_path=tmp_path / "missing.onnx",
        voices_path=tmp_path / "missing.bin",
    )
    vp = VoicePipeline(
        bus,
        cfg,
        tts=kokoro_mock,
        qwen_tts=fake_qwen,
        audio_sink=lambda chunk: written_pcm.append(chunk),
        chunk_interval_s=0.0,
    )
    await vp.start()
    try:
        # 1. Desktop mode -> uses Qwen3-TTS (amplitude 0.42)
        await bus.publish(
            TtsSpeakClauseEvent(text="Hello!", lang="en", emote="joy", turn_id="t1", clause_index=0)
        )
        await asyncio.wait_for(vp._idle_event.wait(), timeout=2.0)
        assert len(fake_qwen.calls) == 1
        assert fake_qwen.calls[0] == ("Hello!", "en", "joy")
        assert any(np.allclose(chunk, 0.42) for chunk in written_pcm)

        # 2. Gaming paused -> transparently falls back to CPU Kokoro
        written_pcm.clear()
        fake_qwen.gaming_paused = True
        await bus.publish(
            TtsSpeakClauseEvent(text="In game!", lang="en", emote="smug", turn_id="t2", clause_index=0)
        )
        await asyncio.wait_for(vp._idle_event.wait(), timeout=2.0)
        assert len(written_pcm) > 0
        assert not any(np.allclose(chunk, 0.42) for chunk in written_pcm)
    finally:
        await vp.stop()


@pytest.mark.asyncio
async def test_llm_manager_partial_gpu_offload_and_gaming_callback(tmp_path: Path) -> None:
    models_dir = tmp_path / "models"
    models_dir.mkdir()
    (models_dir / "Qwen3.5-4B-Q4_K_M.gguf").write_bytes(b"4B_MODEL")
    (models_dir / "Qwen3.5-2B-Q4_K_M.gguf").write_bytes(b"2B_MODEL")

    spawned_cmds: list[tuple[str, ...]] = []
    state_events: list[str] = []

    async def fake_spawn(*cmd: str, **_kwargs: Any) -> _DummyProc:
        spawned_cmds.append(cmd)
        return _DummyProc()

    bus = AIBus()
    cfg = AIConfig(
        models_dir=str(models_dir),
        shm_cache_dir=str(tmp_path / "shm"),
        model_family="qwen3.5",
        tts_backend="qwen3_tts",
        desktop_gpu_layers=0,
    )
    mgr = LocalLLMManager(
        bus,
        cfg,
        vram_provider=lambda: (3800, 4096),
        subprocess_factory=fake_spawn,
        binary_resolver=lambda _b: "/usr/bin/llama-server",
        tts_vram_reserve_mb=1100,
        state_change_callback=lambda st: state_events.append(st),
    )

    await mgr.start(stage_models=False, start_vram_poller=False, initial_fullscreen=False)
    try:
        assert mgr.state == "Desktop_3B"
        assert state_events[-1] == "Desktop_3B"
        cmd_desktop = spawned_cmds[-1]
        ngl_idx = cmd_desktop.index("--n-gpu-layers")
        assert int(cmd_desktop[ngl_idx + 1]) == DEFAULT_DESKTOP_CO_RESIDENT_GPU_LAYERS
        thr_idx = cmd_desktop.index("--threads")
        assert int(cmd_desktop[thr_idx + 1]) == DEFAULT_DESKTOP_HYBRID_THREADS

        # Entering fullscreen gaming frees Qwen3-TTS and gives 2B full GPU offload (-ngl 99)
        await mgr.on_fullscreen_changed(True)
        assert mgr.state == "Gaming_1_5B"
        assert state_events[-1] == "Gaming_1_5B"
        cmd_gaming = spawned_cmds[-1]
        ngl_idx_g = cmd_gaming.index("--n-gpu-layers")
        assert int(cmd_gaming[ngl_idx_g + 1]) == 99
        assert "--threads" not in cmd_gaming
    finally:
        await mgr.stop()

