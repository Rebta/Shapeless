[Wiki Home](../INDEX.md) | [Core Shaders](../architecture/01-kde-wayland-and-shaders.md) | [Hydrogen Order](../work-orders/HYDROGEN_WIDGETS_BATCH_A.md)

# Widget 01 — Clock + Pomodoro

* **Blueprint**: [`01_clock_pomodoro_layout.png`](../../design/blueprints/01_clock_pomodoro_layout.png)
* **Module Path**: `src/widgets/w01_clock_pomodoro/`
* **Anchor**: `Top-Center (1280, 32)` | **Origin Parity**: Top-Center `(W/2, 0)` | **Default Keybind**: `Meta+F1`

---

## 1. Layout & Sizing Rules
* **Expanded Wallpaper Mode (`W1`)**: `520 × 260 px`, `R: 25px`
  * **Left Panel (`Z1`, `200 × 220 px` — Tallest Panel on the LEFT)**: Full-height circular **Pomodoro Radial Gauge** (`12px` ring stroke + `34pt` Mono countdown centered inside).
  * **Right Top (`Z2`, `260 × 110 px`)**: `68pt` Bold Digital Clock (`HH:MM`) + `34pt` Mono seconds (`:SS`) + Date & Timezone subtitle.
  * **Right Bottom (`Z3`, `260 × 94 px`)**: 4-Cycle Pomodoro Streak Pills + 3 transport buttons using **SVG icons** (`play.svg`/`pause.svg`, `reset.svg`, `skip_next.svg`).
* **Compact Over-Window Mini Mode (`W1c`)**: `392 × 112 px`, `R: 15px`, `width: fit-content`, **`Pad_L = Pad_R = Pad_T = Pad_B = 16px`**.
  * Left: `80×80 px` radial ring; Right: `HH:MM:SS` + focus streak status (`FOCUS #3`).
* **Downward Click-Mitosis (`M1 / W2`)**: `520 × 180 px`, spawns **`16px` BELOW `W1`**.
  * **Trigger**: Left-clicking anywhere on `W1` body (outside transport buttons).
  * **Auto-Merge**: Clicking anywhere outside the `W1 + W2` bounding box merges `W2` back upward into `W1` (`350ms` cubic-bezier).
  * **Contents**: Active Pomodoro Task Queue (checkboxes, task title, estimated cycles, quick-add input).

---

## 2. Backend & Data Persistence (`service.py`, `db.py`)
* **Database**: Local SQLite at `~/.local/share/smart-widgets/pomodoro.db` (`tasks` table: `id, title, completed, est_cycles, done_cycles, created_at`; `sessions` table for daily streak).
* **Clock**: Native `1s` Qt `QTimer` synced to system RTC.
* **Cross-Widget DND Hook**: When entering an active **Focus** phase, publishes `{"event": "focus_dnd", "active": true}` on `ipc_bus` so [`08 Mailbox & Notifications`](08-mailbox-notifications.md) suppresses non-urgent popups until the break begins.
* **Audio Chime**: Plays subtle PipeWire chime through `audio_coordinator` when a work/break timer finishes.

