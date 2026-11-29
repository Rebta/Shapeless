[AI Companion Home](INDEX.md) | [← 01 VRAM/RAM & Local LLMs](01-vram-ram-and-local-llms.md) | [Next: 03 Obsidian Dream Memory →](03-obsidian-dream-memory.md)

# 02 — Bilingual FR/EN Voice Pipeline & PipeWire Discord Bus

* **Owned Modules**: `src/ai_companion/voice_pipeline.py`, `src/ai_companion/pipewire_setup.sh` (`H-AI-3`)
* **Design Target**: **0 MB VRAM** (100% CPU quantized ONNX / CTranslate2), native **French + English ("Franglais") code-switching**, sub-`400 ms` end-to-end voice turn latency, and 1-click **Discord Virtual Mic** routing without feedback loops.

---

## 1. End-to-End Voice Pipeline (CPU Only)

```text
[User Mic] ---> Silero VAD v5 (ONNX, <1ms, 16kHz PCM)
                   | (speech_start -> aborts 14B Dream & interrupts TTS)
                   v
       faster-whisper (small, int8, CPU 4 threads)
       language=None + bilingual FR/EN initial_prompt
                   |
                   v
        [bus.py: user_input] ---> Local 1.5B/3B Persona
                                         |
                                         v (streams [emote:X][fr]/[en] clauses)
                          avatar_bridge.py clause splitter
                                         |
                                         v
             Kokoro-82M (kokoro-onnx int8, OMP_NUM_THREADS=2)
             fr -> ff_siwis | en -> af_heart (24kHz float32 PCM)
                                         |
             +---------------------------+---------------------------+
             v                                                       v
    60Hz RMS Envelope                                    PipeWire Audio Sink
    (numpy -> PNGTuberStage)                     (smart_ai_tts_sink -> Headphones
                                                  + optional smart_ai_virtual_mic)
```

---

## 2. Speech-to-Text (`silero-vad` + `faster-whisper`)

1. **Audio Capture**: `sounddevice` (PortAudio -> PipeWire) streaming `16 kHz`, mono, `float32`, `512`-sample (`32 ms`) frames from the configured mic source (default: `@DEFAULT_AUDIO_SOURCE@`).
2. **Activation Modes** (toggled in Settings or `Meta+Shift+V`):
   * **Push-to-Talk (Default during gaming)**: Holds `Meta+Shift+V` (via `org.kde.kglobalaccel`); guarantees zero keyboard clatter in `osu!` or Discord.
   * **Continuous VAD**: `silero-vad` (`threshold=0.55`, `min_silence_duration_ms=450`, `speech_pad_ms=150`).
3. **Bilingual FR/EN Whisper Configuration**:
   ```python
   from faster_whisper import WhisperModel

   model = WhisperModel(
       "small",
       device="cpu",
       compute_type="int8",
       cpu_threads=4,
       num_workers=1,
   )
   segments, info = model.transcribe(
       audio_f32,
       language=None,  # Auto-detect FR / EN per utterance
       beam_size=1,    # Greedy decoding for <220ms latency
       vad_filter=False,  # Already segmented by Silero VAD
       initial_prompt=(
           "Conversation bilingue en français et en anglais (Franglais) sur "
           "KDE Plasma, Arch Linux, Python, Qt, osu!, Steam, anime et trading Pepperstone."
       ),
   )
   ```
   * **Why `initial_prompt` matters**: Without a bilingual anchor prompt, Whisper `small` frequently hallucinates English phonetics over French tech sentences (or vice-versa). The domain-tuned bilingual prompt stabilizes mixed sentences like *"Check mon build PySide6 sur Wayland stp"*.

---

## 3. Bilingual Text-to-Speech (`Kokoro-82M` Clause Switcher)

* **Audit Catch #5 Mitigation**: `Kokoro-82M` synthesizes one language phonemizer per call (`en-us` or `fr-fr`). Sending raw mixed Franglais produces broken accents.
* **Two-Layer Clause Language Detection**:
  1. **Primary (Zero-Latency Inline Tags)**: The Local Persona system prompt instructs the LLM to tag switches inline (`[fr] Attends, [en] that shader uniform is inverted.`). `avatar_bridge.py` strips `[fr]`/`[en]` before display and passes the clause language directly.
  2. **Fallback (`lingua-py` restricted to `{FRENCH, ENGLISH}`)**: If the LLM omits language tags, `avatar_bridge.py` splits text on `. ! ? ; :` and comma clauses `>= 5` words and runs `lingua.LanguageDetectorBuilder.from_languages(Language.FRENCH, Language.ENGLISH).build()` (`<0.5 ms` per clause).
* **Voice Mapping**:
  * `fr` $\rightarrow$ `ff_siwis` (`lang="fr-fr"`, `speed=1.05`)
  * `en` $\rightarrow$ `af_heart` (`lang="en-us"`, `speed=1.05`)
* **CPU Thread Cap**: Always set `OMP_NUM_THREADS=2` and `ORT_INTRA_OP_NUM_THREADS=2` for `onnxruntime` so TTS synthesis never starves `osu!` or a Steam game's frame pacing.
* **Barge-In / Interrupt**: Receiving `vad_speech_start` immediately flushes the playback ring buffer within `<25 ms` and resets `avatar_bridge.py` RMS to `0.0`.

---

## 4. PipeWire Virtual Audio Bus & Discord Routing (`pipewire_setup.sh`)

To let your AI companion speak into **Discord voice calls** alongside you (when toggled on in `W3` or Settings) **without creating an acoustic echo loop**:

```bash
#!/usr/bin/env bash
set -euo pipefail

# 1. Create a null sink where Kokoro-82M outputs its 24kHz/48kHz PCM stream
pactl load-module module-null-sink \
  sink_name=smart_ai_tts_sink \
  sink_properties=device.description="SmartWidget_AI_Voice_Out"

# 2. Loopback AI voice to your default headphones (so YOU always hear her)
pactl load-module module-loopback \
  source=smart_ai_tts_sink.monitor \
  sink=@DEFAULT_AUDIO_SINK@ \
  latency_msec=20

# 3. Create a combined virtual microphone (Your Real Mic + AI Voice) for Discord
pactl load-module module-null-sink \
  media.class=Audio/Source/Virtual \
  sink_name=smart_ai_virtual_mic \
  sink_properties=device.description="SmartWidget_Discord_AI_Mic"

# 4. Route your physical mic into smart_ai_virtual_mic
pactl load-module module-loopback \
  source=@DEFAULT_AUDIO_SOURCE@ \
  sink=smart_ai_virtual_mic \
  latency_msec=15
```

* **Discord Toggle (`discord_broadcast: bool`)**:
  * **OFF (Default)**: `smart_ai_tts_sink.monitor` is **not** linked to `smart_ai_virtual_mic`. Discord only hears your physical microphone.
  * **ON**: `voice_pipeline.py` links `smart_ai_tts_sink.monitor` $\rightarrow$ `smart_ai_virtual_mic` via `pw-link`, and sets `voice_pipeline.py`'s own capture source strictly to the **physical mic** (never `smart_ai_virtual_mic`), making self-echo mathematically impossible.
* **System Audio Ducking (`audio_coordinator.py`)**:
  * Whenever `Kokoro-82M` starts speaking, `voice_pipeline.py` calls `ipc_bus -> audio_coordinator.request_duck(source="ai_tts", target_gain=0.30, fade_ms=180)`, smoothly ducking `06 Music Player` (MPRIS2/PipeWire stream) to `30%` and restoring it `350 ms` after the last clause finishes.
  * During active `osu!` fullscreen play, music ducking is skipped so `osu!` audio stays untouched.

