[Wiki Home](../INDEX.md) | [Top-Left Mutex](../architecture/02-daemon-ipc-and-spatial-rules.md) | [Hydrogen Order](../work-orders/HYDROGEN_WIDGETS_BATCH_A.md)

# Widget 08 — Mailbox & Desktop Notifications (IMAP IDLE + FreeDesktop DBus)

* **Blueprint**: [`08_mailbox_notifications_layout.png`](../../design/blueprints/08_mailbox_notifications_layout.png)
* **Module Path**: `src/widgets/w08_mailbox_notifications/`
* **Anchor**: `Top-Left (32, 32)` *(Shares `Top-Left` Slot Mutex with `02 Anime`, `03 osu!`, `04 Steam`)* | **Default Keybind**: `Meta+F8`

---

## 1. Layout & Sizing Rules
* **Expanded Wallpaper Mode (`W1`)**: `520 × 340 px`, `R: 25px`
  * **`Z1` (`480 × 44 px`)**: Category filter tabs (`ALL`, `UNREAD MAIL`, `SYSTEM / APPS`) + Pomodoro-synced **`[bell.svg / bell_off.svg DND]`** toggle switch.
  * **`Z2` (`480 × 176 px`)**: Priority Mailbox Stream (3 rows, `480×48 px` each: Unread indicator dot, Sender, Subject, Relative Time, `[Archive]` & `[Mark Read]` SVG actions).
  * **`Z3` (`480 × 84 px`)**: 2-Column live desktop notification cards (Discord, KDE Connect, system alerts).
* **Compact Over-Window Mini Mode (`W1c`)**: `442 × 100 px`, `R: 15px`, `fit-content`, **`Pad = 16px` symmetric**. (`68×68 px` blue unread badge with `mail.svg` + count, latest alert preview, `[Reply]` & `[Dismiss]`).
* **Rightward Mitosis (`M1 / W2`)**: `380 × 340 px`, spawns `16px` RIGHT of `W1` when clicking any mail row. Displays full plaintext/sanitized HTML body + inline Quick-Reply composer (`send.svg`). Clicking the reply box temporarily switches `LayerShellQt` to `KeyboardInteractivityOnDemand`.

---

## 2. Backend Daemons & Security (`service.py`)
1. **IMAP IDLE (SSL) + SMTP Reply**:
   * Reads IMAP Host/Port, SMTP Host/Port, Email, and App Password / OAuth2 token exclusively from **KDE KWallet** (`secrets_vault.py`).
   * Maintains an async `aioimaplib` `IDLE` connection for instant push arrival (with exponential backoff reconnect on sleep/wake).
2. **FreeDesktop Notifications D-Bus Listener**:
   * Monitors `org.freedesktop.Notifications` on the session D-Bus (mirroring Plasma's notification stream via D-Bus eavesdrop/history or acting as an optional notification collector) to populate `Z3`.
3. **Top-Left Mutex & Pomodoro DND Coordination**:
   * Respects `focus_dnd=true` from [`01 Clock + Pomodoro`](01-clock-pomodoro.md) by queuing non-urgent alerts quietly (updating only the orange indicator dot on the `TL` 4-dot pager).
   * When DND is OFF and a priority email/message arrives, requests an `8s` temporary `Top-Left` slot flip via `slot_mutex.py`.

