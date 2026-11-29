[Wiki Home](../INDEX.md) | [← 01 KDE & Shaders](01-kde-wayland-and-shaders.md) | [Next: 03 SVG Icons & Theming →](03-svg-icons-and-theming.md)

# 02 — Daemon IPC Bus, Top-Left Slot Mutex, Spatial Arbiter & Audio Ducking

This document defines the **shared runtime backbone** (`src/core/daemon/`) that coordinates all 8 widgets, Settings, global keybinds, slot mutual exclusion, spatial collision avoidance, and PipeWire audio arbitration.

---

## 1. Local IPC Bus Protocol (`/run/user/$UID/smart_widgets.sock`)

All backend data fetchers (Python `asyncio` services) communicate with the Qt 6 QML UI shell over a single **line-delimited JSON-RPC Unix Domain Socket** (`NDJSON`):

* **Daemon $\rightarrow$ QML State Push**:
  ```json
  {"type": "state_update", "widget_id": "05_market_portfolio", "payload": {"symbol": "PEPPERSTONE:XAUUSD", "upnl": 4820.0}}
  ```
* **QML $\rightarrow$ Daemon User Action**:
  ```json
  {"type": "action", "widget_id": "02_anime_planning", "action": "set_lang_pref", "args": {"slug": "frieren", "lang": "fr"}}
  ```
* **Daemon $\rightarrow$ QML Layout / Visibility Command**:
  ```json
  {"type": "layout_cmd", "widget_id": "06_music_player", "mode": "mini_tucked", "reason": "collision_with_07_ai_W3"}
  ```

---

## 2. Multi-Zone Coexistence vs. `Top-Left` Slot Mutual Exclusion (Mutex)

1. **Simultaneous Display Across Distinct Zones**:
   * Up to **5 widgets** can be visible simultaneously: `01 Clock (TC)`, `05 Market (TR)`, `06 Music (BL)`, `07 AI (LC)`, and **at most ONE** widget from the `Top-Left (TL)` group.
2. **Strict Mutual Exclusion Inside `Top-Left (TL)` (`src/core/daemon/slot_mutex.py`)**:
   * **`02_anime_planning`**, **`03_osu_profile`**, **`04_steam_releases`**, and **`08_mailbox_notifications`** share `(32, 32)` and **can never be visible simultaneously**.
   * **Priority & Transition State Machine**:
     1. **Manual Keybind (`Highest`)**: `Meta+F2` (Anime), `Meta+F3` (osu!), `Meta+F4` (Steam), `Meta+F8` (Mail) triggers the video-reference card flip/morph transition (`280ms`) into that widget.
     2. **Temporary Event Preemption**: When an urgent unread mail/Discord alert arrives while `02 Anime` is passive, `TL_Slot_Controller` flips to `08 Mailbox` for `8s` (unless hovered/clicked), then flips back.
     3. **4-Dot Slot Pager Pill**: A subtle 4-dot pill on the top border of the active `TL` card (`Alt + Scroll` or click a dot to cycle; shows an accent pulse dot on any hidden `TL` widget that has an unread badge/airing episode).

---

## 3. Inter-Zone Mitosis Collision Arbiter (`src/core/daemon/spatial_manager.py`)

Whenever any widget opens a Mitosis child (`W2`/`W3`) or expands (`05 Market` `2×W × 3×H`), `SpatialManager` runs `QRect.intersects()` against all visible neighbor widgets and **auto-tucks colliding neighbors into `W1c` Mini Mode (or `opacity: 0.15` click-through)** until the Mitosis closes:

| Triggering Expansion / Mitosis | Colliding Neighbor | Automatic Resolution |
| :--- | :--- | :--- |
| `05 Market` (`TR`) `2×W × 3×H` (`960×930`) + Left `W2` (`380`) | `01 Clock` (`TC`) | Tucks `01 Clock` to Mini (`392×112`) or fades to `0.15` while Market is expanded |
| `04 Steam` (`TL`) Dual-Down `W2+W3` (`Y` reaches `598`) | `07 AI` (`LC`, `Y: 360..1080`) | Tucks `07 AI` to Mini Blade (`84×340`) or fades until Steam Shop closes |
| `03 osu!` (`TL`) Right Hover `W2` (`X` reaches `1028`) | `01 Clock` (`TC`, `X: 1020..1540`) | Tucks `01 Clock` to Mini (`X: 1084..1476`, clearing `1028` by `56px`) |
| `07 AI` (`LC`) Downward `W3` Process Info (`Y` reaches `1206`) | `06 Music` (`BL`, `Y: 1168..1408`) | Tucks `06 Music` to Mini (`112px` tall, `Y: 1296..1408`, leaving `90px` clean gap) |

---

## 4. Global Schedules, KDE Keybinds & KWallet Vault

* **Auto-Display Cron Engine (`scheduler.py`)**: Checks per-widget schedule windows every `15s` (e.g., `05 Market`: `08:00–22:00 Mon–Fri`; `02 Anime`: `17:30–23:30` or `30m` pre-airing; `01 Pomodoro`: `08:30–19:00`). Manual keybind toggles override the schedule until the next scheduled boundary.
* **KDE Wayland Global Shortcuts (`keybinds.py`)**: Registers every widget toggle directly with **`org.kde.kglobalaccel`** over D-Bus (`Meta+F1..F8`, `Meta+Space`, `Meta+Comma`, `Meta+Shift+H`).
* **Encrypted Credentials (`secrets_vault.py`)**: Uses Python `keyring` / `secretstorage` backed by **KDE KWallet (`org.freedesktop.secrets`)**. Zero API keys or passwords are ever written to plaintext JSON/YAML files.

---

## 5. PipeWire Audio Coordinator (`src/core/daemon/audio_coordinator.py`)

Arbitrates all 4 audio-capable widgets (`06 Music`, `03 osu! Preview`, `04 Steam Trailer`, `07 AI Voice`):
1. **Preview / Trailer Ducking**: Playing an `osu!` beatmap preview MP3 or unmuting a Steam `W3` trailer smoothly ducks `06 Music` MPRIS2/PipeWire stream volume to `20%` and restores `100%` on stop.
2. **Voice AI Ducking & Echo Prevention**: While `07 AI` VAD is listening or `Kokoro-82M` is speaking, background media ducks to `25%`. `faster-whisper` strictly captures the user's physical mic node (never `smart_ai_tts_sink`) so the AI never transcribes her own voice.
3. **Pomodoro DND Hook**: When `01 Clock + Pomodoro` is in an active Focus phase, it broadcasts `focus_dnd=true`, silencing non-urgent `08 Mailbox` toasts and non-urgent `TL` preemptions.

