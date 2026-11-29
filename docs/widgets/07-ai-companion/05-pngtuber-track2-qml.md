[AI Companion Home](INDEX.md) | [← 04 agy Cloud Routing](04-agy-cloud-routing.md) | [Next: 06 Avatar Asset Manifest →](06-avatar-asset-manifest.md)

# 05 — Full-Height Glass UI & Track 2 24fps PNGTuber Engine

* **Owned Modules**: `src/ai_companion/avatar_bridge.py`, `src/ai_companion/ui/AiCompanionWidget.qml`, `src/ai_companion/ui/PNGTuberStage.qml`, `src/ai_companion/ui/GlassChatBubble.qml` (`H-AI-6`)
* **Blueprints**: [`07_ai_assistant_layout.png`](../../../design/blueprints/07_ai_assistant_layout.png) | [`06-avatar-asset-manifest.md`](06-avatar-asset-manifest.md) | [`assets/avatar/starry_neko/manifest.json`](../../../assets/avatar/starry_neko/manifest.json)

---

## 1. Visual Architecture: Full-Height Frameless Glass (`405 × 720 px`)

Widget `07` strictly follows your finalized glass art direction:
1. **No Inner Avatar Box**: The character sprite (`PNGTuberStage.qml`) floats directly inside the main `405 × 720 px` `RefractivePanel` (`R: 25px`) spanning the **full height (`720 px`)**.
2. **No Emotion Buttons & No Always-Visible Model Banner**: Emotion is communicated purely through the animated sprite; technical model/VRAM/PipeWire info is hidden behind a single subtle **telemetry SVG toggle button** (`cpu_telemetry.svg`) in the bottom bar that spawns **Downward Mitosis `W3` (`405 × 110 px`)**.
3. **No Chat Box Background**: The chat `ListView` is completely transparent—only the individual floating `GlassChatBubble` items have tinted frosted glass backgrounds.
4. **Strict Bust Clearance (`Y = 280 px` Top Fade Mask)**:
   * The character's cat ears, head, face, and upper bust live in the top `39%` (`Y: 0..280 px` on `405 × 720`, corresponding to `Y: 0..415 px` on the `600 × 1067` source canvas).
   * The chat `ListView` occupies **`Y: 280..632 px`** (`height: 352 px`) with a smooth `28 px` top alpha-gradient opacity mask (`OpacityMask` / `LinearGradient`) so scrolling messages fade gently out *below* the character's bust—**never covering her face or chest**, while her waist, skirt, and legs subtly show through the translucent glass bubbles.

### Z-Order Layer Stack (`AiCompanionWidget.qml`)
| Z | Component | Geometry (`W1`) | Purpose |
| :---: | :--- | :--- | :--- |
| `0` | `RefractivePanel` (`glass_mitosis.frag.qsb`) | `405 × 720`, `R: 25px` | Main frosted refractive glass background + `145°` specular rim |
| `1` | `PNGTuberStage.qml` | `405 × 720` (full height) | 5-layer Track 2 24fps anime avatar (`poses`, `hair`, `face`, `mouth`, `props`) |
| `2` | Chat `ListView` (`GlassChatBubble.qml`) | `X: 16..389`, `Y: 280..632` | Floating transparent message stream (bottom-aligned, `28 px` top fade) |
| `3` | Floating Input Dock | `X: 16..389`, `Y: 644..704` | Frosted glass pill (`R: 18px`) with text input + 3 SVG icons: `mic.svg`, `send.svg`, `cpu_telemetry.svg` |

---

## 2. Floating Glass Chat Bubbles (`GlassChatBubble.qml`)

Consumes live computed tokens from `theme_watcher.py` (full math documented in [`architecture/03-svg-icons-and-theming.md`](../../architecture/03-svg-icons-and-theming.md)):

* **User Bubble (Right-Aligned, Dynamic KDE Accent)**:
  * Derived from the active KDE accent (example `#e8c02e` = `(232, 192, 46)`):
    * **Fill**: `round(255 * 0.409 * (C_kde / 255.0) ** 1.70)` $\rightarrow$ `(89, 64, 6, 192)` (`75%` opacity, `rgba(89, 64, 6, 0.753)`).
    * **Outline (`1.5 px`)**: HSV `H - 1.12°`, `S * 0.8462`, `V * 0.9784` $\rightarrow$ `(227, 191, 73, 255)`.
* **AI Bubble (Left-Aligned, Fixed Character Violet)**:
  * **Fill**: `(50, 17, 79, 206)` (`81%` opacity, `rgba(50, 17, 79, 0.808)`).
  * **Outline (`1.5 px`)**: `(160, 156, 240, 255)` (`#a09cf0`).
* **Zero Unicode Icons**: Any inline copy/expand buttons on bubbles use `SvgIcon.qml` (`copy.svg`, `expand_drawer.svg`).

---

## 3. Mitosis Child Panels (`W2` Right & `W3` Down)

Rendered inside the **same single `LayerShellQt` window surface** (using `QWindow.setMask(QRegion)` for click-through on empty space, per Audit Catch #2):

* **Right Mitosis `W2` — Artifact & Code Drawer (`405 × 720 px`, `+16 px` right of `W1`)**:
  * Opens automatically when `agy_bridge.py` finishes a `delegate_project` job (or when clicking an artifact pill in chat).
  * Renders syntax-highlighted Markdown / code diffs with `copy.svg` and `close.svg` SVG action buttons.
* **Downward Mitosis `W3` — Process Telemetry (`405 × 110 px`, `+16 px` below `W1`)**:
  * Toggled by `cpu_telemetry.svg` in the bottom dock (starts **collapsed**).
  * Triggers `SpatialManager` to auto-tuck [`06 Music Player`](../06-music-player.md) to `W1c` (`112 px`).
  * Displays 4 live compact rows (pure text + SVG status dots):
    1. **Local Brain**: `Qwen 2.5 3B (Desktop)` or `1.5B (Gaming)` + live VRAM `1,150 / 4,096 MB`
    2. **Dream Gardener**: `IDLE (14B mmap)` or `GARDENING (4T)` + pending turns count
    3. **Voice / PipeWire**: `VAD: ON` / `PTT` + clickable `Discord Mic: OFF/ON` toggle
    4. **Cloud (`agy`)**: Active job spinner (`Argon -> Opus 5.5`, elapsed time, `close.svg` cancel button) or `Standby`

---

## 4. `avatar_bridge.py` — Tag Stripper & 60 Hz Lip-Sync Envelope

`avatar_bridge.py` sits between `llm_manager`, `voice_pipeline`, and `PNGTuberStage.qml`:

1. **Streaming Tag Parser**:
   * Strips leading `[emote:<id>]` (validates against the 16 keys in `manifest.json`; falls back to `neutral` on unknown tags).
   * Strips inline `[fr]` / `[en]` tags before forwarding clean display text to `GlassChatBubble.qml`, while routing `(clause_text, lang, emote)` to `voice_pipeline.py`.
2. **60 Hz Audio RMS Envelope**:
   * Reads each `24 kHz` `float32` PCM chunk played by `Kokoro-82M` (`400` samples = `16.67 ms` per frame).
   * Computes smoothed RMS (`ema = 0.65 * rms + 0.35 * prev_ema`) and maps to discrete 3-level anime lip-sync states:
     * `ema < 0.025` $\rightarrow$ `closed`
     * `0.025 <= ema < 0.095` $\rightarrow$ `half`
     * `ema >= 0.095` $\rightarrow$ `open`
   * Emits `avatar_state` over Qt Signal (`@Slot` / `QObject` bridge) at `60 Hz` while speaking (drops to `0 Hz` idle to keep GPU/CPU at `0%`).

---

## 5. `PNGTuberStage.qml` — Track 2 24fps Anime Engine

Loads `~/.local/share/smart-widgets/avatars/starry_neko/manifest.json` (fallback: repo `assets/avatar/starry_neko/manifest.json`).

### 5.1 5-Layer Pixel-Locked Compositing (`600 × 1067` scaled cleanly to `405 × 720`)
1. **Layer 1 (`Base Pose` / `Transition Frame`)**: Displays static `poses/<pose>.png`, or plays the `8`-frame `24fps` (`41.67 ms/frame`) Hub-and-Spoke transition sequence via `Pose 3 (Neutral)` when switching poses.
2. **Layer 2 (`Hair & Tail Loop`)**:
   * If `hair_loop_24f/*.png` exists: plays the `24`-frame seamless breeze loop at `24fps` (`1.0s`).
   * **Graceful Fallback**: If only static poses exist (47-PNG pack or placeholder), applies a lightweight QML `ShaderEffect` 2D horizontal sine-wave sway (`amplitude: 2.5px`, `period: 3.2s`) masked strictly to the hair/tail alpha region—keeping the character alive even before full sprite generation finishes!
3. **Layer 3 (`Face Overlay`)**: Swaps among the 16 emotions (`faces/<emote>.png`) and injects randomized automatic eye blinks (`2.5–6.0 s` interval: `blink_half` `42 ms` $\rightarrow$ `blink_closed` `84 ms` $\rightarrow$ `blink_half` `42 ms` $\rightarrow$ restore) for open-eye states.
4. **Layer 4 (`Mouth Lip-Sync`)**: Driven by `avatar_bridge.py` (`closed` / `half` / `open` matching current head-angle family `straight`, `tilt`, `reactive`, or special expression mouth `smug`/`anger`/`sad`/`flabbergasted`/`ironic_sip`).
5. **Layer 5 (`Props & Anime Trope FX`)**: Renders `teacup_prop.png` on `Pose 4` and optional floating stickers (`anger_vein`, `sweatdrop`, `question_mark`, `shock_lines`, `sparkles`) with gentle QML `NumberAnimation` bobbing.

### 5.2 Clause-Pause Pose Transition Rule (Solving Mid-Speech Lip-Sync)
* When a new emotion requires changing Base Pose (e.g., `Pose 1 -> Pose 3 -> Pose 2`), `PNGTuberStage.qml` **waits for the next natural clause pause** (`~250–330 ms` silence between TTS clauses), plays the `8`-frame (`333 ms` at `24fps`) pose transition cleanly with mouth closed, and immediately resumes lip-sync on the destination pose.
* Same-pose emotion swaps (e.g., `thinking -> curious` on `Pose 2`) cross-swap Layer 3 Face **instantly (`0 ms`)** with zero transition delay.
* **Placeholder Fallback**: If `poses/` PNGs are not yet drawn by the charadesigner AI, `PNGTuberStage.qml` falls back cleanly to `assets/avatar/reference/ai_avatar_cutout.png` + subtle idle breath bob + status aura so **Phase 2 development and testing never block on art assets**.

