[AI Companion Home](INDEX.md) | [← 05 PNGTuber Track 2 & Glass UI](05-pngtuber-track2-qml.md) | [Manifest JSON](../../../assets/avatar/starry_neko/manifest.json)

# 06 — AI Avatar Asset Manifest — Full Sprite & Layer List (Track 2: 24fps Anime Style)

This document is the **complete production & character-designer AI handoff specification** listing every sprite, base pose, 24fps transition sequence, 24-frame hair loop, facial expression overlay, mouth lip-sync frame, prop, and `manifest.json` structure for the **Track 2 (24fps Anime Limited Animation)** PNGTuber avatar in Widget 07 (`Your AI of Choice`).

---

## 1. Character Designer AI Instructions & Canvas Standards

* **Reference Character**: Starry deep-indigo / lavender-pink gradient long-haired cat-girl (`heterochromia`: left eye crimson-pink, right eye amber-gold, 4-point star hairpins & outfit accents, matching the project's `ai_avatar_ref.png` / `ai_avatar_cutout.png`).
* **Canvas Size & Format**: `600 × 1067 px` (`9:16` aspect ratio, transparent `RGBA` 32-bit PNG, crisp cel-shaded 2D anime lineart).
* **Strict Pixel-Locked Alignment**: **Every single layer** (base bodies, hair loop, eye/brow overlays, mouth overlays, props) **must be exported on the exact same `600 × 1067 px` canvas** with `(0, 0)` aligned, so `PNGTuberStage.qml` stacks them pixel-perfectly with zero manual offset math.
* **Bust Clearance Rule**: Keep the character's head, cat ears, face, and upper bust strictly in the **top `39%` of the canvas** (`Y: 0..415 px` on `600 × 1067`). Everything below `Y = 415 px` (waist, skirt, tail, legs) sits behind translucent floating chat bubbles.
* **Head-Angle Consistency Rule**: Keep the head size and anchor position consistent within each Pose family so facial overlays (`Layer 3`) and mouth sprites (`Layer 4`) drop onto the blank face cleanly without clipping bangs.
* **Target Directory**: `~/.local/share/smart-widgets/avatars/starry_neko/`

---

## 2. Master Summary Count (`5` True Base Poses $\rightarrow$ `16` Emotions)

| Asset Category | Count | Notes |
| :--- | :---: | :--- |
| **1. Base Body Poses (Static Holds)** | **5 PNGs** | Exactly 1 clean base body per Pose family (faceless) |
| **2. 24fps Pose Transitions (`8 frames` each)** | **32 PNGs** | 4 Hub-and-Spoke transitions from `Pose 3 (Neutral)` (`8 frames` each; reverse plays `8 -> 1` in QML) |
| **3. 24-Frame Hair & Tail Idle Loop (`24fps`)** | **24 PNGs** | Seamless `1.0s` breeze loop *(or `0 PNGs` if using QML 2D sine-wave vertex shader)* |
| **4. Facial Expression Overlays (16 Emotions + Blink)** | **18 PNGs** | 16 emotion eye/brow/blush overlays + 2 shared blink frames (`blink_half`, `blink_closed`) |
| **5. Mouth Lip-Sync Sprites** | **18 PNGs** | `closed`, `half`, `open` per head-angle family + special expression mouths (`smug`, `anger`, `sad`, `flabbergasted`, `ironic_sip`) |
| **6. Props & Anime Trope FX Overlays** | **6 PNGs** | Teacup prop + 5 modular trope stickers (`anger_vein`, `sweatdrop`, `question_mark`, `shock_lines`, `sparkles`) |
| **7. Config Manifest** | **1 JSON** | `manifest.json` binding poses, transitions, emotions, mouths, and FX for `PNGTuberStage.qml` |
| **TOTAL (Full Track 2 Pack)** | **103 PNGs** | *(Or **47 PNGs** for static poses + faces + mouths + props without hair loop/transitions)* |

---

## 3. Detailed Asset-by-Asset Inventory

### 3.1 Layer 1 — Base Body Poses (`5` Faceless / Blank-Face Bodies)
*Export each pose **without** eyes, eyebrows, or mouth (keep clean skin tone + bangs/hair framing) so Layer 3 Face and Layer 4 Mouth overlays swap cleanly on top.*

| File Path | Pose Family | Silhouette & Hand Placement | Assigned Emotions |
| :--- | :--- | :--- | :--- |
| `poses/pose1_energetic.png` | **Pose 1** *(Energetic Ref)* | Matches your uploaded reference stance: playful finger pointing near cheek, other arm extended outward, lively posture. | `joy`, `confident`, `laughing`, `hyped` |
| `poses/pose2_headtilt.png` | **Pose 2** *(Analytical Tilt)* | Slight `5°` head tilt, index finger resting lightly under chin, contemplative posture. | `thinking`, `curious`, `confused`, `unsure` |
| `poses/pose3_neutral.png` | **Pose 3** *(Calm Upright Hub)* | Relaxed upright standing posture, hands loosely behind back or gently at sides. **Central transition hub.** | `neutral`, `assured`, `sadness` |
| `poses/pose4_teacup.png` | **Pose 4** *(Tea-Sipping Prop)* | One hand holding a dark-indigo & gold teacup raised near chest/chin level (Discord sipping emote vibe). | `ironic`, `smug` |
| `poses/pose5_reactive.png` | **Pose 5** *(High-Tension / Reactive)* | Shoulders raised slightly, both hands up / clenched near chest-height—works for both shock recoil and fierce pouty anger. | `surprised`, `flabbergasted`, `anger` |

---

### 3.2 Layer 1B — 24fps Pose Transitions (`8 Frames` Each, `333ms`, Mouth Closed)
*Played at `24fps` during the `250ms–350ms` breath/comma pause **right before** a new spoken clause begins. Because her mouth stays closed during these `333ms` movements, **zero transition mouth sprites are needed**.*
*To return to Neutral, `PNGTuberStage.qml` plays frames `08 -> 01` in reverse.*

| Folder Path | Frames | Start $\rightarrow$ End |
| :--- | :--- | :--- |
| `transitions/neutral_to_pose1/` | `01.png` .. `08.png` *(8 PNGs)* | `pose3_neutral` $\rightarrow$ `pose1_energetic` |
| `transitions/neutral_to_pose2/` | `01.png` .. `08.png` *(8 PNGs)* | `pose3_neutral` $\rightarrow$ `pose2_headtilt` |
| `transitions/neutral_to_pose4/` | `01.png` .. `08.png` *(8 PNGs)* | `pose3_neutral` $\rightarrow$ `pose4_teacup` |
| `transitions/neutral_to_pose5/` | `01.png` .. `08.png` *(8 PNGs)* | `pose3_neutral` $\rightarrow$ `pose5_reactive` |

---

### 3.3 Layer 2 — 24-Frame Hair & Tail Idle Loop (`24fps`, `1.0s` Seamless Loop)
*Rendered **behind** the body/head (`z: 0`) so the long purple-pink hair strands, cat tail, and floating star ornaments sway gently in a continuous loop.*

| File Path | Count | Description |
| :--- | :---: | :--- |
| `hair_loop/back_hair_01.png` .. `back_hair_24.png` | **24 PNGs** | Seamless 24-frame loop of her long back hair, cat tail, and trailing ribbon ends swaying softly. *(Optional: can be replaced at zero token cost by a QML 2D sine-wave vertex shader on a single `back_hair_static.png`!)* |

---

### 3.4 Layer 3 — Facial Expression Overlays (`16 Emotions` + `2 Blink Frames`)
*Transparent PNGs containing **only eyes, eyebrows, ear-droop/twitch if applicable, and cheek blush/shadow** aligned to the head position of their assigned Pose.*

| File Path | Emotion Tag | Pose | Eye & Brow Expression Details |
| :--- | :--- | :--- | :--- |
| `faces/p1_joy.png` | `[joy]` | Pose 1 | Eyes closed in cheerful **`∩`** (inverted U) arcs, bright cheek blush. |
| `faces/p1_confident.png` | `[confident]` | Pose 1 | Eyes closed in happy **`U`** arcs, proud relaxed eyebrows. |
| `faces/p1_laughing.png` | `[laughing]` | Pose 1 | Tightly squeezed **`><`** laughing eyes, rosy cheeks. |
| `faces/p1_hyped.png` | `[hyped]` | Pose 1 | Huge sparkling heterochromia eyes with **anime 4-point stars inside the pupils**! |
| `faces/p2_thinking.png` | `[thinking]` | Pose 2 | Eyes looking slightly upward/sideways, one eyebrow raised, focused squint. |
| `faces/p2_curious.png` | `[curious]` | Pose 2 | Wide, bright heterochromia eyes tilted toward user, raised eyebrows. |
| `faces/p2_confused.png` | `[confused]` | Pose 2 | Asymmetric squinting/wide eyes (one half-closed, one open) + tilted brows. |
| `faces/p2_unsure.png` | `[unsure]` | Pose 2 | Eyes averted slightly to the side, hesitant wavy brows. |
| `faces/p3_neutral.png` | `[neutral]` | Pose 3 | Calm, relaxed open heterochromia eyes (crimson + amber-gold), soft neutral brows. |
| `faces/p3_assured.png` | `[assured]` | Pose 3 | Eyes wide open, steady determined forward gaze, confident slight brow angle. |
| `faces/p3_sadness.png` | `[sadness]` | Pose 3 | Downcast glossy eyes, worried upturned inner brows, slightly drooped cat ears. |
| `faces/p4_ironic.png` | `[ironic]` | Pose 4 | Half-lidded deadpan side-eye gaze over the teacup rim (classic Discord sipping vibe). |
| `faces/p4_smug.png` | `[smug]` | Pose 4 | Half-lidded knowing smug eyes, one eyebrow cocked playfully. |
| `faces/p5_surprised.png` | `[surprised]` | Pose 5 | Wide open eyes with slightly shrunk pupils, high raised brows. |
| `faces/p5_flabbergasted.png` | `[flabbergasted]` | Pose 5 | **Pinprick/tiny white-ringed pupils**, blank pale shock lines across upper face (stunned by a terrible blunder). |
| `faces/p5_anger.png` | `[anger]` | Pose 5 | Sharp angled V-brows, narrowed glaring eyes, subtle forehead shadow. |
| `faces/blink_half.png` | *(Auto-Blink)* | Shared | Half-closed eyelids (`50ms` transition frame). |
| `faces/blink_closed.png` | *(Auto-Blink)* | Shared | Fully closed neutral eyelids (`110ms` hold frame). |

---

### 3.5 Layer 4 — Mouth Lip-Sync Sprites (`18 PNGs`)
*Driven at `60Hz` by `Kokoro-82M`'s RMS audio amplitude (`closed`, `half`, `open`).*

| File Path | Pose Group | Mouth State |
| :--- | :--- | :--- |
| `mouths/upright_closed.png`, `upright_half.png`, `upright_open.png` | Pose 1 & Pose 3 | Neutral/happy smile closed, half-open, wide open (`3 PNGs`). |
| `mouths/tilt_closed.png`, `tilt_half.png`, `tilt_open.png` | Pose 2 | Slight `5°` head-tilt aligned closed, half-open, wide open (`3 PNGs`). |
| `mouths/teasip_closed.png`, `teasip_half.png`, `teasip_open.png` | Pose 4 | Positioned just above/behind teacup rim when speaking (`3 PNGs`). |
| `mouths/reactive_closed.png`, `reactive_half.png`, `reactive_open.png` | Pose 5 | Shocked/tense closed, half-open, wide open (`3 PNGs`). |
| `mouths/special_smug_closed.png` | `smug` | Classic `:3` / cat-smirk closed mouth (`1 PNG`). |
| `mouths/special_anger_closed.png`, `special_anger_open.png` | `anger` | Grit teeth / sharp shouting open mouth (`2 PNGs`). |
| `mouths/special_sad_closed.png` | `sadness` / `unsure` | Small downward pout / wavy uncertain line (`1 PNG`). |
| `mouths/special_flabbergasted_open.png` | `flabbergasted` | Wide jaw-dropped shocked mouth (`1 PNG`). |
| `mouths/special_ironic_sip.png` | `ironic` | Lip-to-cup-rim sipping pose (`1 PNG`, used when silent). |

---

### 3.6 Layer 5 — Props & Modular Anime Trope FX (`6 PNGs`)
*Floated on top (`z: 4`) and animated with QML `SpringAnimation` / `OpacityAnimator` when specific emotions trigger.*

| File Path | Triggered By | Visual Description |
| :--- | :--- | :--- |
| `props/teacup_starry.png` | `ironic`, `smug` | Dark-indigo & gold-trimmed teacup with tiny rising steam curl (rendered in front of mouth during `ironic` sip). |
| `fx/anger_vein.png` | `anger` | Classic anime 4-point red pulsing anger vein symbol near temple. |
| `fx/sweatdrop.png` | `unsure`, `flabbergasted` | Glossy blue anime sweatdrop on temple. |
| `fx/question_mark.png` | `curious`, `confused` | Floating pastel lavender/gold `?` icon near head. |
| `fx/shock_lines.png` | `surprised`, `flabbergasted` | Radial black/white manga impact lines around head/shoulders. |
| `fx/sparkles.png` | `joy`, `hyped`, `confident`, `laughing` | Twinkling 4-point starry sparkles matching her hairpins. |

---

## 4. `manifest.json` Schema (For `PNGTuberStage.qml`)

```json
{
  "avatar_name": "starry_neko",
  "canvas_size": [600, 1067],
  "fps": 24,
  "hair_loop": {
    "frames": 24,
    "pattern": "hair_loop/back_hair_{:02d}.png"
  },
  "emotions": {
    "joy":           { "pose": "pose1_energetic", "face": "p1_joy",           "mouth_set": "upright",       "fx": "sparkles" },
    "confident":     { "pose": "pose1_energetic", "face": "p1_confident",     "mouth_set": "upright",       "fx": "sparkles" },
    "laughing":      { "pose": "pose1_energetic", "face": "p1_laughing",      "mouth_set": "upright",       "fx": "sparkles" },
    "hyped":         { "pose": "pose1_energetic", "face": "p1_hyped",         "mouth_set": "upright",       "fx": "sparkles" },
    "thinking":      { "pose": "pose2_headtilt",  "face": "p2_thinking",      "mouth_set": "tilt",          "fx": null },
    "curious":       { "pose": "pose2_headtilt",  "face": "p2_curious",       "mouth_set": "tilt",          "fx": "question_mark" },
    "confused":      { "pose": "pose2_headtilt",  "face": "p2_confused",      "mouth_set": "tilt",          "fx": "question_mark" },
    "unsure":        { "pose": "pose2_headtilt",  "face": "p2_unsure",        "mouth_set": "sad",           "fx": "sweatdrop" },
    "neutral":       { "pose": "pose3_neutral",   "face": "p3_neutral",       "mouth_set": "upright",       "fx": null },
    "assured":       { "pose": "pose3_neutral",   "face": "p3_assured",       "mouth_set": "upright",       "fx": null },
    "sadness":       { "pose": "pose3_neutral",   "face": "p3_sadness",       "mouth_set": "sad",           "fx": null },
    "ironic":        { "pose": "pose4_teacup",    "face": "p4_ironic",        "mouth_set": "teasip",        "fx": null, "prop": "teacup_starry" },
    "smug":          { "pose": "pose4_teacup",    "face": "p4_smug",          "mouth_set": "smug",          "fx": null, "prop": "teacup_starry" },
    "surprised":     { "pose": "pose5_reactive",  "face": "p5_surprised",     "mouth_set": "reactive",      "fx": "shock_lines" },
    "flabbergasted": { "pose": "pose5_reactive",  "face": "p5_flabbergasted", "mouth_set": "flabbergasted", "fx": "shock_lines" },
    "anger":         { "pose": "pose5_reactive",  "face": "p5_anger",         "mouth_set": "anger",         "fx": "anger_vein" }
  }
}
```
