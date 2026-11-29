[AI Companion Home](INDEX.md) | [Next: 02 Bilingual Voice & PipeWire →](02-bilingual-voice-pipewire.md) | [Neon Playbook](../../work-orders/NEON_AI_WIDGET_ORCHESTRATION.md)

# 01 — VRAM/RAM Budgets & Local LLM Hot-Swap Engine

* **Owned Modules**: `src/ai_companion/bus.py` (`H-AI-1`), `src/ai_companion/llm_manager.py` (`H-AI-2`)
* **Hardware Target**: RTX 3050 Mobile (**4 GB VRAM total**; `800–1,500 MB` free headroom during gaming/work) + **32 GB System RAM** (`16–20 GB` free).

---

## 1. Hard Memory & Compute Budgets

| Component | Model / Quant | Compute Target | VRAM Footprint | System RAM Footprint | Lifecycle |
| :--- | :--- | :---: | :---: | :---: | :--- |
| **Live Persona (Gaming Mode)** | `Qwen 2.5 1.5B Instruct` (`Q4_K_M`) | GPU (`-ngl 99`) | **`~740 MB`** | `~1.05 GB` (`/dev/shm` GGUF) | Active when KWin reports fullscreen game (`osu!`, Steam) or VRAM free `< 1,250 MB` |
| **Live Persona (Desktop Mode)** | `Qwen 2.5 3B Instruct` (`Q4_K_M`) | GPU (`-ngl 99`) | **`~1,150 MB`** | `~1.65 GB` (`/dev/shm` GGUF) | Active during normal desktop / coding / browsing |
| **Dream Gardener (Idle)** | `Qwen 2.5 14B Instruct` (`Q4_K_M`) | **CPU Only (`-ngl 0`)** | **`0 MB`** | `~8.8 GB` (`--mmap`, evictable) | Sleeps at `0% CPU`; runs only after `>30s` AFK & `!is_gaming` |
| **Audio + Memory Models** | `silero-vad` + `faster-whisper small` + `multilingual-e5-small` + `Kokoro-82M` | **CPU Only (ONNX/int8)** | **`0 MB`** | `~1.1 GB` combined | Always warm in CPU RAM |
| **KV-Cache Slot Snapshots** | Prompt/Persona + Active Obsidian Prefixes | RAM tmpfs | `0 MB` | `~120 MB` (`/dev/shm`) | Restored on `1.5B <-> 3B` swap for `<150 ms` warm resume |

> [!CAUTION]
> **OOM Guardrail (Audit Catch #4)**: NEVER pass `--mlock` to `Qwen 2.5 14B`! Pinning `8.8 GB` + `/dev/shm` (`2.8 GB`) = `11.6 GB` unswappable RAM, which risks triggering Arch Linux `systemd-oomd` during heavy Steam games (`14–16 GB`). Using **`--mmap`** lets the Linux page cache keep `14B` hot in RAM automatically while remaining 100% evictable under pressure.

---

## 2. Exact `llama-server` Launch Profiles

All local models run via official `llama.cpp` (`llama-server`) managed as child processes by `llm_manager.py`.

### 2.1 Live Persona Server (Port `8081` — Exclusive GPU Slot)
Both `1.5B` and `3B` GGUFs are pre-copied at daemon startup to `/dev/shm/smart_ai_cache/` (`~2.7 GB` total tmpfs cap) so PCIe/RAM reload takes **`<150 ms`** with zero SSD I/O.

```bash
# Gaming Profile (~740 MB VRAM)
llama-server \
  --model /dev/shm/smart_ai_cache/qwen2.5-1.5b-instruct-q4_k_m.gguf \
  --host 127.0.0.1 --port 8081 \
  --n-gpu-layers 99 \
  --ctx-size 2048 \
  --flash-attn \
  --cache-type-k q4_0 --cache-type-v q4_0 \
  --parallel 1 \
  --slot-save-path /dev/shm/smart_ai_cache/slots_1.5b \
  --no-webui

# Desktop Profile (~1,150 MB VRAM)
llama-server \
  --model /dev/shm/smart_ai_cache/qwen2.5-3b-instruct-q4_k_m.gguf \
  --host 127.0.0.1 --port 8081 \
  --n-gpu-layers 99 \
  --ctx-size 2048 \
  --flash-attn \
  --cache-type-k q4_0 --cache-type-v q4_0 \
  --parallel 1 \
  --slot-save-path /dev/shm/smart_ai_cache/slots_3b \
  --no-webui
```

### 2.2 Background Dream Gardener Server (Port `8082` — CPU Only)
```bash
nice -n 19 ionice -c 3 llama-server \
  --model ~/.local/share/smart-widgets/models/qwen2.5-14b-instruct-q4_k_m.gguf \
  --host 127.0.0.1 --port 8082 \
  --n-gpu-layers 0 \
  --threads 4 \
  --ctx-size 4096 \
  --mmap \
  --parallel 1 \
  --no-webui
```
* **Never started during gaming**: Only spawns on-demand when idle `>30s` and `is_gaming == False` and `MemAvailable > 12 GB` (read from `/proc/meminfo`).
* **Instant Preemption**: The moment `silero-vad` detects speech (`vad_speech_start` on `bus.py`) or the user submits text, `llm_manager.py` immediately cancels any active HTTP request to `127.0.0.1:8082` (aborting generation inside `<10 ms`) and frees CPU cores for `faster-whisper` + `Kokoro-82M`.

---

## 3. Live `1.5B <-> 3B` Hot-Swap State Machine

```mermaid
stateDiagram-v2
    [*] --> Desktop_3B: Boot (not fullscreen, VRAM free >= 1300MB)
    [*] --> Gaming_1_5B: Boot (fullscreen or VRAM free < 1300MB)

    Desktop_3B --> Swapping_To_1_5B: KWin fullscreen_changed(true) OR pynvml free < 1100MB
    Swapping_To_1_5B --> Gaming_1_5B: Save slot -> SIGTERM 3B -> Spawn 1.5B from /dev/shm (<150ms)

    Gaming_1_5B --> Swapping_To_3B: KWin fullscreen_changed(false) for 5s debounce AND free >= 1400MB
    Swapping_To_3B --> Desktop_3B: Save slot -> SIGTERM 1.5B -> Spawn 3B from /dev/shm (<150ms)
```

1. **Hysteresis / Debounce**:
   * Downgrade (`3B -> 1.5B`): **Immediate (`0s` delay)** when KWin broadcasts `isFullscreen = true` or `nvidia-smi` / `pynvml` reports free VRAM `< 1,100 MB` so games never stutter.
   * Upgrade (`1.5B -> 3B`): **`5.0s` debounce** after leaving fullscreen AND free VRAM `>= 1,400 MB`, avoiding thrashing during Alt-Tab.
2. **In-Flight Generation Safety**: `bus.py` exposes an `asyncio.Lock` (`gpu_model_lock`). If the user is mid-sentence when a swap triggers, the swap waits up to `2.0s` for the current short reply to finish, saves the KV slot via `POST /slots/0?action=save`, swaps binaries, restores the persona prefix via `POST /slots/0?action=restore`, and publishes `telemetry_update` to `W3`.
3. **Fallback / Offline Test Mode**: If `llama-server` or GGUF weights are missing on disk, `llm_manager.py` degrades cleanly to a deterministic `MockLLMEngine` (emitting `[emote:neutral][en]` responses) and reports `STATUS: MODEL_MISSING` in `W3` Process Telemetry rather than crashing the widget.

---

## 4. `bus.py` Internal Asyncio Event Contract (`H-AI-1`)

All `src/ai_companion/` modules communicate exclusively through `AIBus` (`src/ai_companion/bus.py`) using typed dataclasses:

| Event Topic | Publisher | Subscribers | Payload Fields |
| :--- | :--- | :--- | :--- |
| `user_input` | QML UI / `voice_pipeline` | `llm_manager`, `memory_graph` | `text`, `lang_hint` (`fr`/`en`/`mixed`), `source` (`voice`/`text`), `timestamp` |
| `vad_speech_start` | `voice_pipeline` | `llm_manager`, `memory_graph`, `avatar_bridge` | `timestamp` *(immediately aborts 14B Dream & interrupts TTS)* |
| `llm_token_chunk` | `llm_manager` | `avatar_bridge`, QML UI | `delta_text`, `turn_id`, `is_final` |
| `tool_call_requested` | `llm_manager` | `agy_bridge` | `tool_name` (`ask_fast_brain`/`delegate_project`), `args`, `turn_id` |
| `tool_result_ready` | `agy_bridge` | `llm_manager`, QML UI (`W2`) | `job_id`, `tool_name`, `summary`, `artifact_md`, `status` |
| `tts_speak_clause` | `avatar_bridge` | `voice_pipeline` | `text`, `lang` (`fr`/`en`), `emote`, `turn_id` |
| `avatar_state` | `avatar_bridge` | `PNGTuberStage.qml` | `emote`, `rms` (`0.0..1.0`), `mouth_open`, `is_speaking`, `clause_boundary` |
| `telemetry_update` | `llm_manager`, `agy_bridge`, `memory_graph`, `voice_pipeline` | `AiCompanionWidget.qml` (`W3`) | `active_model`, `vram_mb`, `ram_gb`, `dream_state`, `mic_route`, `cloud_jobs` |

