"""Unit tests for Widget 07 Bilingual FR/EN Voice Pipeline & PipeWire Discord Bus."""
from __future__ import annotations

import asyncio
import os
import stat
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SRC_DIR = PROJECT_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from ai_companion.bus import (  # noqa: E402
    AIBus,
    AIConfig,
    TelemetryUpdateEvent,
    TtsSpeakClauseEvent,
    UserInputEvent,
    VadSpeechStartEvent,
)
from ai_companion.voice_pipeline import (  # noqa: E402
    DEFAULT_BILINGUAL_INITIAL_PROMPT,
    SAMPLE_RATE_STT,
    SAMPLE_RATE_TTS,
    TTS_CHUNK_SAMPLES,
    VAD_FRAME_SAMPLES,
    BilingualKokoroTTS,
    BilingualWhisperSTT,
    NullAudioSink,
    PipeWireDiscordRouter,
    SileroVadDetector,
    VoicePipeline,
)
from core.daemon.audio_coordinator import AudioCoordinator  # noqa: E402

PIPEWIRE_SCRIPT = SRC_DIR / "ai_companion" / "pipewire_setup.sh"


class TestPipeWireSetupScript:
    def test_script_exists_executable_and_valid_bash_syntax(self) -> None:
        assert PIPEWIRE_SCRIPT.exists()
        mode = PIPEWIRE_SCRIPT.stat().st_mode
        assert bool(mode & stat.S_IXUSR), "pipewire_setup.sh must have executable bit set"
        assert os.access(PIPEWIRE_SCRIPT, os.X_OK)

        proc = subprocess.run(
            ["bash", "-n", str(PIPEWIRE_SCRIPT)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"bash -n failed: {proc.stderr}"

    def test_script_idempotency_and_teardown_with_mock_pactl(self, tmp_path: Path) -> None:
        bin_dir = tmp_path / "bin"
        bin_dir.mkdir()
        state_file = tmp_path / "modules.txt"
        state_file.write_text("", encoding="utf-8")

        mock_pactl = bin_dir / "pactl"
        mock_pactl.write_text(
            f"""#!/usr/bin/env bash
set -euo pipefail
STATE="{state_file}"
cmd="${{1:-}}"
shift || true
case "$cmd" in
  get-default-source)
    echo "alsa_input.usb-Blue_Yeti_Nano.analog-stereo"
    ;;
  list)
    sub="${{1:-}}"; kind="${{2:-}}"
    if [[ "$sub" == "short" && "$kind" == "sinks" ]]; then
      grep "module-null-sink" "$STATE" | while read -r id mod args; do
        name=$(echo "$args" | sed -n 's/.*sink_name=\\([^ ]*\\).*/\\1/p')
        echo -e "$id\\t$name\\tPipeWire\\tfloat32le 2ch 48000Hz\\tSUSPENDED"
      done || true
    elif [[ "$sub" == "short" && "$kind" == "sources" ]]; then
      grep "Audio/Source/Virtual" "$STATE" | while read -r id mod args; do
        name=$(echo "$args" | sed -n 's/.*sink_name=\\([^ ]*\\).*/\\1/p')
        echo -e "$id\\t$name\\tPipeWire\\tfloat32le 2ch 48000Hz\\tSUSPENDED"
      done || true
    elif [[ "$sub" == "short" && "$kind" == "modules" ]]; then
      cat "$STATE"
    fi
    ;;
  load-module)
    mod="$1"; shift
    next_id=$(( $(wc -l < "$STATE") + 10 ))
    echo "$next_id $mod $*" >> "$STATE"
    echo "$next_id"
    ;;
  unload-module)
    target="$1"
    grep -v "^$target " "$STATE" > "${{STATE}}.tmp" || true
    mv "${{STATE}}.tmp" "$STATE"
    ;;
esac
""",
            encoding="utf-8",
        )
        mock_pactl.chmod(0o755)

        links_log = tmp_path / "pw_links.log"
        links_log.write_text("", encoding="utf-8")
        mock_pw_link = bin_dir / "pw-link"
        mock_pw_link.write_text(
            f"""#!/usr/bin/env bash
set -euo pipefail
LOG="{links_log}"
if [[ "${{1:-}}" == "-o" ]]; then
  echo "alsa_input.usb-Blue_Yeti_Nano.analog-stereo:capture_FL"
  echo "alsa_input.usb-Blue_Yeti_Nano.analog-stereo:capture_FR"
  exit 0
fi
if [[ "${{1:-}}" == "-l" ]]; then
  echo "alsa_input.usb-Blue_Yeti_Nano.analog-stereo:capture_FL"
  echo "  |-> smart_ai_virtual_mic:input_FL"
  echo "alsa_input.usb-Blue_Yeti_Nano.analog-stereo:capture_FR"
  echo "  |-> smart_ai_virtual_mic:input_FR"
  exit 0
fi
echo "$*" >> "$LOG"
""",
            encoding="utf-8",
        )
        mock_pw_link.chmod(0o755)

        env = {**os.environ, "PATH": f"{bin_dir}:{os.environ.get('PATH', '')}"}
        run1 = subprocess.run([str(PIPEWIRE_SCRIPT)], env=env, capture_output=True, text=True)
        assert run1.returncode == 0, run1.stderr
        lines1 = state_file.read_text(encoding="utf-8").strip().splitlines()
        assert len(lines1) == 3
        assert any("sink_name=smart_ai_tts_sink" in line for line in lines1)
        assert any("source=smart_ai_tts_sink.monitor" in line for line in lines1)
        assert any("sink_name=smart_ai_virtual_mic" in line for line in lines1)
        # Critical sidetone guard: NEVER load module-loopback targeting sink=smart_ai_virtual_mic
        assert not any(
            "module-loopback" in line and "sink=smart_ai_virtual_mic" in line for line in lines1
        )
        link_lines = links_log.read_text(encoding="utf-8").splitlines()
        assert (
            "alsa_input.usb-Blue_Yeti_Nano.analog-stereo:capture_FL smart_ai_virtual_mic:input_FL"
            in link_lines
        )
        assert (
            "alsa_input.usb-Blue_Yeti_Nano.analog-stereo:capture_FR smart_ai_virtual_mic:input_FR"
            in link_lines
        )

        # Second invocation must be idempotent (still 3 modules)
        run2 = subprocess.run([str(PIPEWIRE_SCRIPT)], env=env, capture_output=True, text=True)
        assert run2.returncode == 0, run2.stderr
        lines2 = state_file.read_text(encoding="utf-8").strip().splitlines()
        assert len(lines2) == 3

        # Teardown unloads all 3 modules and disconnects physical mic pw-links cleanly
        td = subprocess.run(
            [str(PIPEWIRE_SCRIPT), "--teardown"], env=env, capture_output=True, text=True
        )
        assert td.returncode == 0, td.stderr
        assert state_file.read_text(encoding="utf-8").strip() == ""
        td_links = links_log.read_text(encoding="utf-8").splitlines()
        assert (
            "-d alsa_input.usb-Blue_Yeti_Nano.analog-stereo:capture_FL smart_ai_virtual_mic:input_FL"
            in td_links
        )


class TestPipeWireDiscordRouter:
    def test_pw_link_connect_and_disconnect(self) -> None:
        recorded_cmds: list[list[str]] = []

        def fake_runner(cmd: list[str]) -> int:
            recorded_cmds.append(cmd)
            return 0

        router = PipeWireDiscordRouter(runner=fake_runner)
        assert router.enabled is False

        assert router.set_discord_broadcast(True) is True
        assert router.enabled is True
        assert recorded_cmds == [
            ["pw-link", "smart_ai_tts_sink:monitor_FL", "smart_ai_virtual_mic:input_FL"],
            ["pw-link", "smart_ai_tts_sink:monitor_FR", "smart_ai_virtual_mic:input_FR"],
        ]

        recorded_cmds.clear()
        assert router.set_discord_broadcast(False) is False
        assert router.enabled is False
        assert recorded_cmds == [
            ["pw-link", "-d", "smart_ai_tts_sink:monitor_FL", "smart_ai_virtual_mic:input_FL"],
            ["pw-link", "-d", "smart_ai_tts_sink:monitor_FR", "smart_ai_virtual_mic:input_FR"],
        ]

    @pytest.mark.parametrize(
        "unsafe_source",
        [
            "smart_ai_virtual_mic",
            "smart_ai_virtual_mic.monitor",
            "SmartWidget_Discord_AI_Mic",
            "smart_ai_tts_sink.monitor",
        ],
    )
    def test_echo_loop_capture_source_guard(self, unsafe_source: str) -> None:
        with pytest.raises(ValueError, match="echo-loop"):
            PipeWireDiscordRouter(capture_source=unsafe_source)

        router = PipeWireDiscordRouter(capture_source="@DEFAULT_AUDIO_SOURCE@")
        with pytest.raises(ValueError, match="echo-loop"):
            router.set_capture_source(unsafe_source)


class TestBilingualKokoroTTS:
    def test_omp_and_ort_threads_forced_and_voice_routing(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("OMP_NUM_THREADS", "16")
        monkeypatch.setenv("ORT_INTRA_OP_NUM_THREADS", "16")

        calls: list[dict[str, object]] = []

        class FakeKokoro:
            def create(
                self, text: str, *, voice: str, speed: float, lang: str
            ) -> tuple[np.ndarray, int]:
                calls.append({"text": text, "voice": voice, "speed": speed, "lang": lang})
                return np.full(800, 0.1, dtype=np.float32), SAMPLE_RATE_TTS

        tts = BilingualKokoroTTS(kokoro=FakeKokoro())
        assert os.environ["OMP_NUM_THREADS"] == "2"
        assert os.environ["ORT_INTRA_OP_NUM_THREADS"] == "2"

        fr_chunks = list(tts.iter_chunks("Attends un instant", lang="fr"))
        en_chunks = list(tts.iter_chunks("That shader is inverted.", lang="en"))

        assert calls[0]["voice"] == "ff_siwis"
        assert calls[0]["lang"] == "fr-fr"
        assert calls[0]["speed"] == pytest.approx(1.05)

        assert calls[1]["voice"] == "af_heart"
        assert calls[1]["lang"] == "en-us"
        assert calls[1]["speed"] == pytest.approx(1.05)

        assert all(c.shape == (TTS_CHUNK_SAMPLES,) and c.dtype == np.float32 for c in fr_chunks)
        assert all(c.shape == (TTS_CHUNK_SAMPLES,) and c.dtype == np.float32 for c in en_chunks)

    def test_deterministic_fallback_sine_synthesis(self) -> None:
        tts = BilingualKokoroTTS(model_path="/nonexistent/kokoro.onnx", voices_path="/nonexistent/v.bin")
        assert tts.using_fallback is True
        pcm_a = tts.synthesize("Bonjour le monde", lang="fr")
        pcm_b = tts.synthesize("Bonjour le monde", lang="fr")
        pcm_en = tts.synthesize("Hello world", lang="en")

        assert pcm_a.dtype == np.float32
        assert pcm_a.ndim == 1 and pcm_a.size >= TTS_CHUNK_SAMPLES
        assert np.array_equal(pcm_a, pcm_b)
        assert not np.array_equal(pcm_a, pcm_en)

    def test_configurable_kokoro_voices_british_lang_and_speed_clamp(self) -> None:
        calls: list[dict[str, object]] = []

        class FakeKokoro:
            def create(
                self, text: str, *, voice: str, speed: float, lang: str
            ) -> tuple[np.ndarray, int]:
                calls.append({"text": text, "voice": voice, "speed": speed, "lang": lang})
                return np.full(800, 0.1, dtype=np.float32), SAMPLE_RATE_TTS

        tts = BilingualKokoroTTS(kokoro=FakeKokoro(), voice_en="bf_emma", speed=1.9)
        assert tts.speed == pytest.approx(1.35)
        list(tts.iter_chunks("Cheerio!", lang="en"))
        assert calls[-1]["voice"] == "bf_emma"
        assert calls[-1]["lang"] == "en-gb"
        assert calls[-1]["speed"] == pytest.approx(1.35)

        tts.configure(voice_en="am_adam", voice_fr="ff_siwis", speed=0.5)
        assert tts.speed == pytest.approx(0.75)
        list(tts.iter_chunks("Hello", lang="en"))
        assert calls[-1]["voice"] == "am_adam"
        assert calls[-1]["lang"] == "en-us"
        assert calls[-1]["speed"] == pytest.approx(0.75)

    def test_emotion_prosody_and_custom_voice_style_blending(self) -> None:
        calls: list[dict[str, object]] = []

        class FakeBlendedKokoro:
            def get_voice_style(self, name: str) -> np.ndarray:
                seed = sum(ord(ch) for ch in name) % 17 + 1
                return np.full((10, 1, 4), float(seed), dtype=np.float32)

            def create(
                self, text: str, *, voice: object, speed: float, lang: str
            ) -> tuple[np.ndarray, int]:
                calls.append({"text": text, "voice": voice, "speed": speed, "lang": lang})
                return np.full(800, 0.1, dtype=np.float32), SAMPLE_RATE_TTS

        tts = BilingualKokoroTTS(kokoro=FakeBlendedKokoro(), voice_en="starry_neko", speed=1.0)
        pcm_hyped = tts.synthesize("Let's go!", lang="en", emote="hyped")
        pcm_sad = tts.synthesize("Oh no...", lang="en", emote="sadness")

        assert isinstance(calls[0]["voice"], np.ndarray)
        assert calls[0]["speed"] > 1.05
        assert calls[1]["speed"] < 0.92
        # Hyped clause should have slightly higher RMS energy than sadness
        assert float(np.sqrt(np.mean(pcm_hyped**2))) > float(np.sqrt(np.mean(pcm_sad**2)))

        # Custom user blend string "bf_lily:0.5+jf_alpha:0.5" works too
        tts.configure(voice_en="bf_lily:0.5+jf_alpha:0.5")
        tts.synthesize("Custom blend!", lang="en", emote="neutral")
        assert isinstance(calls[-1]["voice"], np.ndarray)

    def test_sounddevice_ring_buffer_prebuffer_and_anti_click_ramps(self) -> None:
        from ai_companion import _SoundDeviceAudioSink

        created_streams: list[object] = []

        class FakeStream:
            def __init__(self, **_kwargs: object) -> None:
                self.started = False
                self.stopped = False
                self.closed = False

            def start(self) -> None:
                self.started = True

            def stop(self) -> None:
                self.stopped = True

            def close(self) -> None:
                self.closed = True

        def fake_factory(**kwargs: object) -> FakeStream:
            s = FakeStream(**kwargs)
            created_streams.append(s)
            return s

        sink = _SoundDeviceAudioSink(
            sample_rate=24000,
            prebuffer_chunks=3,
            chunk_samples=400,
            fade_samples=100,
            stream_factory=fake_factory,
        )

        # Write 2 chunks (800 < 1200 prebuffer) -> callback outputs silence while priming
        sink.write(np.ones(400, dtype=np.float32) * 0.5)
        sink.write(np.ones(400, dtype=np.float32) * 0.5)
        assert len(created_streams) == 1
        out = np.zeros((400, 1), dtype=np.float32)
        sink._audio_callback(out, 400, None, None)
        assert float(np.max(np.abs(out))) == 0.0

        # 3rd chunk completes 1200-sample prebuffer -> fade-in starts smoothly from near zero
        sink.write(np.ones(400, dtype=np.float32) * 0.5)
        sink._audio_callback(out, 400, None, None)
        assert out[0, 0] < 0.02
        assert out[99, 0] == pytest.approx(0.5, abs=1e-4)
        assert out[200, 0] == pytest.approx(0.5, abs=1e-4)

        # Flush triggers smooth anti-click fade-out instead of abrupt cutoff
        sink.write(np.ones(400, dtype=np.float32) * 0.5)
        sink.flush()
        fade_out = np.zeros((200, 1), dtype=np.float32)
        sink._audio_callback(fade_out, 200, None, None)
        assert fade_out[0, 0] > fade_out[50, 0] > 0.0
        assert float(np.max(np.abs(fade_out[100:]))) == 0.0

        sink.close()
        assert created_streams[0].stopped is True
        assert created_streams[0].closed is True


class TestVadAndWhisperSTT:
    @pytest.mark.asyncio
    async def test_silero_vad_fallback_emits_start_and_segments_utterance(self) -> None:
        bus = AIBus()
        vad_events: list[VadSpeechStartEvent] = []
        bus.subscribe(VadSpeechStartEvent, vad_events.append)

        vad = SileroVadDetector(
            bus=bus,
            model_path="/nonexistent/silero_vad.onnx",
            threshold=0.55,
            min_silence_duration_ms=96,  # 3 frames at 32 ms
            speech_pad_ms=64,  # 2 frames
            rms_threshold=0.03,
        )
        assert vad.using_fallback is True

        silent_frame = np.zeros(VAD_FRAME_SAMPLES, dtype=np.float32)
        t = np.arange(VAD_FRAME_SAMPLES, dtype=np.float32) / float(SAMPLE_RATE_STT)
        voiced_frame = 0.20 * np.sin(2.0 * np.pi * 220.0 * t).astype(np.float32)

        assert await vad.process_frame(silent_frame) is None
        assert await vad.process_frame(silent_frame) is None
        assert len(vad_events) == 0

        # Speech onset immediately emits VadSpeechStartEvent
        assert await vad.process_frame(voiced_frame) is None
        assert len(vad_events) == 1
        assert bus.dream_abort_event.is_set()

        assert await vad.process_frame(voiced_frame) is None
        assert await vad.process_frame(silent_frame) is None
        assert await vad.process_frame(silent_frame) is None
        utterance = await vad.process_frame(silent_frame)

        assert utterance is not None
        assert utterance.dtype == np.float32
        # 2 pre-roll + 2 voiced + 3 silence = 7 frames
        assert utterance.size == 7 * VAD_FRAME_SAMPLES
        assert len(vad_events) == 1

    @pytest.mark.asyncio
    async def test_bilingual_whisper_stt_publishes_user_input(self) -> None:
        bus = AIBus()
        received: list[UserInputEvent] = []
        bus.subscribe(UserInputEvent, received.append)

        transcribe_calls: list[dict[str, object]] = []

        class FakeWhisperModel:
            def transcribe(self, audio_f32: np.ndarray, **kwargs: object):
                transcribe_calls.append({"len": len(audio_f32), **kwargs})
                segments = [SimpleNamespace(text="Check mon build PySide6"), SimpleNamespace(text="svp")]
                info = SimpleNamespace(language="fr", language_probability=0.92)
                return segments, info

        stt = BilingualWhisperSTT(bus=bus, model=FakeWhisperModel())
        audio = np.ones(1600, dtype=np.float32) * 0.05
        event = await stt.transcribe_and_publish(audio)

        assert event is not None
        assert len(received) == 1
        assert received[0].text == "Check mon build PySide6 svp"
        assert received[0].lang_hint == "fr"
        assert received[0].source == "voice"

        assert transcribe_calls[0]["language"] is None
        assert transcribe_calls[0]["beam_size"] == 1
        assert transcribe_calls[0]["vad_filter"] is False
        assert transcribe_calls[0]["initial_prompt"] == DEFAULT_BILINGUAL_INITIAL_PROMPT


class TestVoicePipeline:
    @pytest.mark.asyncio
    async def test_audio_duck_030_and_release_and_pcm_callback(self) -> None:
        bus = AIBus()
        gains: list[float] = []

        async def record_gain(gain: float) -> None:
            gains.append(gain)

        coordinator = AudioCoordinator(gain_applier=record_gain)
        sink = NullAudioSink(record=True)
        pcm_frames: list[tuple[int, bool]] = []

        pipeline = VoicePipeline(
            bus=bus,
            config=AIConfig(voice_mode="ptt"),
            audio_coordinator=coordinator,
            audio_sink=sink,
            pcm_frame_callback=lambda chunk, speaking: pcm_frames.append((len(chunk), speaking)),
            duck_release_tail_ms=20.0,
            chunk_interval_s=0.0,
        )
        await pipeline.start()
        try:
            await bus.publish(TtsSpeakClauseEvent(text="Salut !", lang="fr"))
            await pipeline.wait_until_idle(timeout=2.0, include_duck_release=True)

            assert gains == [pytest.approx(0.30), pytest.approx(1.0)]
            assert coordinator.current_gain == pytest.approx(1.0)
            assert len(sink.chunks) > 0
            assert any(speaking is True for _, speaking in pcm_frames)
            assert pcm_frames[-1] == (TTS_CHUNK_SAMPLES, False)
        finally:
            await pipeline.stop()

    @pytest.mark.asyncio
    async def test_barge_in_interrupt_under_25ms(self) -> None:
        bus = AIBus()
        gains: list[float] = []

        async def record_gain(gain: float) -> None:
            gains.append(gain)

        coordinator = AudioCoordinator(gain_applier=record_gain)
        sink = NullAudioSink(record=True)
        speaking_states: list[tuple[np.ndarray, bool]] = []
        first_chunk_emitted = asyncio.Event()

        def on_pcm(chunk: np.ndarray, is_speaking: bool) -> None:
            speaking_states.append((chunk.copy(), is_speaking))
            if is_speaking:
                first_chunk_emitted.set()

        pipeline = VoicePipeline(
            bus=bus,
            audio_coordinator=coordinator,
            audio_sink=sink,
            pcm_frame_callback=on_pcm,
            duck_release_tail_ms=350.0,
            chunk_interval_s=0.016,
        )
        await pipeline.start()
        try:
            # Queue two long clauses so playback stays active while we interrupt
            await bus.publish(
                TtsSpeakClauseEvent(
                    text="Voici une très longue phrase en français pour tester l'interruption.",
                    lang="fr",
                    clause_index=0,
                )
            )
            await bus.publish(
                TtsSpeakClauseEvent(
                    text="Second queued clause that must be flushed immediately.",
                    lang="en",
                    clause_index=1,
                )
            )

            await asyncio.wait_for(first_chunk_emitted.wait(), timeout=6.0)
            assert pipeline.is_speaking is True
            assert coordinator.current_gain == pytest.approx(0.30)

            t0 = time.perf_counter()
            await bus.publish(VadSpeechStartEvent())
            await pipeline.wait_until_idle(timeout=0.5, include_duck_release=False)
            elapsed_ms = (time.perf_counter() - t0) * 1000.0

            assert elapsed_ms < 25.0, f"Barge-in took {elapsed_ms:.2f} ms (limit <25 ms)"
            assert pipeline.is_speaking is False
            assert pipeline.queued_clauses == 0
            assert sink.flush_count >= 1
            assert coordinator.current_gain == pytest.approx(1.0)
            assert speaking_states[-1][1] is False
            assert float(np.max(np.abs(speaking_states[-1][0]))) == 0.0
        finally:
            await pipeline.stop()

    @pytest.mark.asyncio
    async def test_vad_stt_ptt_and_telemetry_events(self) -> None:
        bus = AIBus()
        telemetry_events: list[TelemetryUpdateEvent] = []
        user_inputs: list[UserInputEvent] = []
        vad_events: list[VadSpeechStartEvent] = []

        bus.subscribe(TelemetryUpdateEvent, telemetry_events.append)
        bus.subscribe(UserInputEvent, user_inputs.append)
        bus.subscribe(VadSpeechStartEvent, vad_events.append)

        class FakeWhisperModel:
            def transcribe(self, audio_f32: np.ndarray, **kwargs: object):
                return [SimpleNamespace(text="Ouvre mon projet")], SimpleNamespace(
                    language="fr", language_probability=0.95
                )

        vad = SileroVadDetector(
            bus=bus,
            min_silence_duration_ms=64,  # 2 frames
            speech_pad_ms=32,
            rms_threshold=0.03,
        )
        stt = BilingualWhisperSTT(bus=bus, model=FakeWhisperModel())
        router = PipeWireDiscordRouter(runner=lambda _cmd: 0)

        pipeline = VoicePipeline(
            bus=bus,
            config=AIConfig(voice_mode="ptt"),
            router=router,
            vad=vad,
            stt=stt,
        )
        await pipeline.start()
        try:
            # PTT flow: ignores frames when released, captures when pressed
            t = np.arange(VAD_FRAME_SAMPLES, dtype=np.float32) / float(SAMPLE_RATE_STT)
            voiced = 0.25 * np.sin(2.0 * np.pi * 220.0 * t).astype(np.float32)
            silent = np.zeros(VAD_FRAME_SAMPLES, dtype=np.float32)

            await pipeline.feed_mic_frame(voiced)
            assert await pipeline.ptt_release() is None

            await pipeline.ptt_press()
            assert len(vad_events) == 1
            await pipeline.feed_mic_frame(voiced)
            ptt_ev = await pipeline.ptt_release()
            assert ptt_ev is not None
            assert ptt_ev.text == "Ouvre mon projet"
            assert ptt_ev.source == "voice"

            # Mode + Discord telemetry updates
            await pipeline.set_voice_mode("vad")
            await pipeline.set_discord_broadcast(True)
            assert len(telemetry_events) == 2
            assert telemetry_events[0].mic_mode == "vad"
            assert telemetry_events[0].discord_broadcast is False
            assert telemetry_events[1].mic_mode == "vad"
            assert telemetry_events[1].discord_broadcast is True

            # Continuous VAD flow emits VadSpeechStartEvent + UserInputEvent
            await pipeline.feed_mic_frame(voiced)
            assert len(vad_events) == 2
            await pipeline.feed_mic_frame(silent)
            vad_ev = await pipeline.feed_mic_frame(silent)
            assert vad_ev is not None
            assert vad_ev.text == "Ouvre mon projet"
            assert len(user_inputs) == 2
        finally:
            await pipeline.stop()
