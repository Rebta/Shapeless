[Wiki Home](../INDEX.md) | [Audio Coordinator](../architecture/02-daemon-ipc-and-spatial-rules.md) | [Hydrogen Order](../work-orders/HYDROGEN_WIDGETS_BATCH_A.md)

# Widget 06 — Music Player (MPRIS2 + PipeWire + CAVA + Wrapped LRC)

* **Blueprint**: [`06_music_player_layout.png`](../../design/blueprints/06_music_player_layout.png)
* **Module Path**: `src/widgets/w06_music_player/`
* **Anchor**: `Bottom-Left (32, 1408)` | **Origin Parity**: Bottom-Left `(0, H)` | **Default Keybind**: `Meta+F6`

---

## 1. Layout & Sizing Rules
* **Expanded Wallpaper Mode (`W1`)**: `520 × 240 px`, `R: 25px`
  * **`Z1` (`148 × 148 px`, `R: 18px`)**: 1:1 Album Cover Art (fetched from MPRIS2 `mpris:artUrl`, cached locally).
  * **`Z2` (`316 × 76 px`)**: Track Title (`20pt` Bold, smooth marquee on overflow), Artist + Active Player name (`Spotify / Elisa / Firefox`), and Codec pill (`FLAC 24/96` when available).
  * **`Z3` (`316 × 60 px`)**: 36-band real-time **CAVA / PipeWire FFT waveform scrubber** (click-to-seek progress + mono elapsed/remaining timestamps).
  * **`Z4` (`480 × 48 px`)**: Transport buttons using **SVG icons** (`shuffle.svg`, `skip_prev.svg`, `play.svg`/`pause.svg`, `skip_next.svg`, `loop.svg`) + 1-click **PipeWire Audio Output Sink Switcher** (`headphones.svg` + sink name + volume slider).
* **Compact Over-Window Mini Mode (`W1c`)**: `368 × 112 px`, `R: 15px`, `fit-content`, **`Pad = 16px` symmetric**. (`80×80 px` art + Title + elapsed/total + Prev/Play/Next/Like SVG buttons).
  * *Spatial Rule*: Auto-tucks to `W1c` (`Y: 1296..1408`) whenever [`07 AI Companion`](07-ai-companion/INDEX.md) opens its downward `W3` Process Telemetry mini-widget (`Y: 1096..1206`).
* **Rightward Mitosis (`M1 / W2`)**: `340 × 240 px`, spawns `16px` RIGHT of `W1`.
  * **Multi-Line Wrapped Synced LRC Lyrics**: Enforces `wrapMode: Text.WordWrap` and `padding-right: 16px` (`maxWidth: 280px`) so long lyric lines automatically wrap onto a second line with zero clipping, plus Up-Next queue preview.

---

## 2. Linux System Integrations (`service.py`)
1. **MPRIS2 Session D-Bus (`dbus-next`)**: Discovers and controls any `org.mpris.MediaPlayer2.*` player (Spotify, Firefox, Chromium, Elisa, Amberol, mpv).
2. **PipeWire / WirePlumber Output Switcher**: Queries `wpctl status` / PipeWire JSON to list audio sinks (e.g., *Fiio K7*, *Speakers*) and switches default output in 1 click via `wpctl set-default <sink_id>`.
3. **36-Band CAVA Spectrum**: Runs `cava` in raw FIFO ASCII/binary mode (`36` bars, `60fps`) feeding the QML bar canvas; pauses `cava` automatically when playback stops (`0% CPU` when paused).
4. **LRCLIB.net Synced Lyrics**: Queries `https://lrclib.net/api/get?artist_name=...&track_name=...&duration=...` (cached in SQLite) and highlights the active timestamped line synced to MPRIS2 `Position`.
5. **Audio Ducking Compliance**: Registers its active PipeWire stream with `audio_coordinator.py` so `03 osu!` previews, `04 Steam` trailers, and `07 AI` voice interactions can smoothly duck music volume.

