[Wiki Home](../../INDEX.md) | [Audit & Risks](../../00-project-audit-and-risks.md) | [Neon Orchestration Playbook](../../work-orders/NEON_AI_WIDGET_ORCHESTRATION.md)

# Widget 07 — AI Companion Sub-Wiki (`Your AI of Choice`)

* **Blueprints**: [`07_ai_assistant_layout.png`](../../../design/blueprints/07_ai_assistant_layout.png) (UI & Glass Layering) | [`10_cognitive_ai_and_memory_architecture.png`](../../../design/blueprints/10_cognitive_ai_and_memory_architecture.png) (Cognitive & Memory Engine)
* **Module Path**: `src/ai_companion/` (Built in Phase 2 by a **Neon** orchestrator managing **6 Hydrogen sub-workers `H-AI-1`..`H-AI-6`**)
* **Anchor**: `Left-Center (32, 720)` | **Origin Parity**: Left-Center `(0, H/2)` | **Default Keybinds**: `Meta+A` (Toggle Widget), `Meta+Shift+V` (Push-to-Talk)
* **Spatial Arbitration**: Opening downward **`W3` Process Telemetry** (`Y: 1096..1206`) triggers `SpatialManager` to auto-tuck [`06 Music Player`](../06-music-player.md) into `W1c` (`112px`, `Y: 1296..1408`) to avoid the `38px` vertical overlap.

---

## 1. Architectural Philosophy

Widget `07` is not a generic chat wrapper—it is a **Dual-Speed, Bilingual (FR/EN) Cognitive Companion** designed around three strict constraints on your Arch Linux / KDE Plasma 6 laptop:

1. **Strict Gaming VRAM & 32 GB RAM Safety**: Runs on an **RTX 3050 Mobile (4 GB VRAM total; `800–1,500 MB` free)** and **32 GB System RAM**. Automatically hot-swaps a `1.5B` Gaming brain (`740 MB VRAM`) and a `3B` Desktop brain (`1,150 MB VRAM`) in `<150 ms` via `/dev/shm`, while a sleeping `Qwen 2.5 14B` Dream Gardener uses **`--mmap`** (never `--mlock`) on CPU during idle periods with instant VAD preemption.
2. **Intellectual Peer Persona & Cloud Pro Routing**: The local LLM owns 100% of voice, personality, and low-latency conversation (`<300 ms`), while transparently calling your **Antigravity Pro (`agy` CLI)** cloud brains (`Gemini Hydrogen 4` for fast facts, `Gemini Argon` orchestrating `Claude Opus 5.5` & `ChatGPT Sol` for deep coding/research) and summarizing results back in-character.
3. **Full-Height Frameless Track 2 Anime Glass UI**: Zero inner avatar card, zero emotion buttons, zero always-visible model banner, and zero chat-box background. The character floats full-height (`405 × 720 px`) inside the main refractive glass window while translucent KDE-accent / deep-violet chat bubbles float over the lower body below the `Y = 280 px` bust-clearance line.

---

## 2. Sub-Wiki Navigation

| Page | Owner Worker | Scope & Technical Contracts |
| :--- | :---: | :--- |
| [**01 — VRAM/RAM Budgets & Local LLM Hot-Swap Engine**](01-vram-ram-and-local-llms.md) | `H-AI-1`, `H-AI-2` | `llama-server` CLI flags (`-fa -ctk q4_0 -ctv q4_0`), `1.5B` $\leftrightarrow$ `3B` `/dev/shm` `<150 ms` swap via KWin fullscreen signal, `14B` `--mmap` Dream Gardener & instant VAD abort. |
| [**02 — Bilingual FR/EN Voice Pipeline & PipeWire Discord Bus**](02-bilingual-voice-pipewire.md) | `H-AI-3` | `silero-vad`, `faster-whisper` (`small` `int8` CPU, FR+EN code-switching), `Kokoro-82M` per-clause FR (`ff_siwis`) / EN (`af_heart`) TTS, PipeWire `smart_ai_virtual_mic`, and `audio_coordinator` ducking. |
| [**03 — Obsidian Synaptic Memory Graph & 14B Dream Gardener**](03-obsidian-dream-memory.md) | `H-AI-4` | Markdown YAML Vault schema, `<5 ms` `multilingual-e5-small` Spreading Activation read path, `/dev/shm` KV-slot snapshots, `SynapticGraphGardenerDelta` JSON schema, `>0.85` entity merge & 14-day decay. |
| [**04 — Antigravity CLI (`agy`) Pro Cloud Routing & Persona**](04-agy-cloud-routing.md) | `H-AI-5` | Strict 2-tool GBNF router (`ask_fast_brain` / `delegate_project`), non-interactive subprocess timeouts (`15s`/`300s`), max 2 concurrent tasks, auto-Mitosis `W2` Artifact delivery, Intellectual Peer persona rules. |
| [**05 — Full-Height Glass UI & Track 2 24fps PNGTuber Engine**](05-pngtuber-track2-qml.md) | `H-AI-6` | Frameless `405×720` Z-stacking, `Y = 280 px` Bust Clearance fade mask, zero-chat-box `GlassChatBubble.qml` (`#e8c02e` Gamma-Gain formula), `W3` telemetry Mitosis, `avatar_bridge.py` 60 Hz RMS & `PNGTuberStage.qml`. |
| [**06 — AI Avatar Asset Manifest (Charadesigner Handoff)**](06-avatar-asset-manifest.md) | *Art / `H-AI-6`* | Complete 103-PNG Track 2 inventory (`5` poses $\rightarrow$ `16` emotions, `32` transition frames, `24` hair loop frames, `18` mouths, `6` props/FX) + [`manifest.json`](../../../assets/avatar/starry_neko/manifest.json). |

---

## 3. High-Level Window & Mitosis Geometry (`2560×1440`)

```text
+-------------------------------+ 16px +------------------------------------+
| W1: AI Companion (405 x 720)  |  ~~  | W2: Right Mitosis Artifact Drawer  |
| Y: 360..1080                  | (M1) | 405 x 720 (Code, Diffs, Research)  |
|  - Top 0..280: Bust Clearance |      | Spawned by delegate_project or UI  |
|  - 280..626: Floating Bubbles |      +------------------------------------+
|  - 626..720: Input + Telemetry|
+-------------------------------+
            16px ~~ (M2: Small Telemetry Icon Toggle)
+-------------------------------+
| W3: Process Telemetry         |  <-- Triggers SpatialManager auto-tuck on
| 405 x 110 (Y: 1096..1206)     |      Widget 06 Music Player (112px W1c)
| Active LLM, VRAM, PipeWire,   |
| Dream Status, agy Cloud Jobs  |
+-------------------------------+
```

* **Compact Over-Window Mini Mode (`W1c`)**: `368 × 112 px`, `R: 15px`, `Pad: 16px`, `width: fit-content`. Shows circular cropped live avatar bust (reflecting current Track 2 emotion + lip-sync), concise status line (`LISTENING` / `GAMING 1.5B` / `CLOUD: ARGON`), and two SVG buttons (`mic.svg` toggle, `sparkle.svg` expand).

