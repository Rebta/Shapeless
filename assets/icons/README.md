# Pure Vector SVG Icons (`assets/icons/`)

**Rule**: ZERO special Unicode icon characters (e.g. play triangles, arrows, envelopes, emojis) may be rendered in QML text strings. All UI icons MUST use monochromatic `24x24` `viewBox="0 0 24 24"` SVGs tinted at runtime via Qt 6 `MultiEffect` (`colorizationColor`).

## Required SVG Filenames (Created in Phase 0 by Core Shell Hydrogen Worker)

| Category | Required Filenames |
| :--- | :--- |
| **Media & Transport** | `play.svg`, `pause.svg`, `stop.svg`, `skip_next.svg`, `skip_prev.svg`, `reset.svg`, `shuffle.svg`, `loop.svg`, `volume.svg`, `headphones.svg` |
| **Navigation & Mitosis** | `chevron_left.svg`, `chevron_right.svg`, `chevron_down.svg`, `chevron_up.svg`, `retract_left.svg`, `expand_right.svg`, `external_link.svg`, `close.svg` |
| **Status & Actions** | `check.svg`, `star.svg`, `heart.svg`, `info_pulse.svg`, `settings_gear.svg`, `lock_vault.svg`, `clock_schedule.svg`, `keyboard.svg` |
| **Applets & AI** | `mail.svg`, `bell.svg`, `bell_off.svg`, `mic.svg`, `mic_off.svg`, `discord_mic.svg`, `send.svg`, `document_code.svg`, `copy.svg`, `workshop_wrench.svg`, `shop_bag.svg` |
| **Extended Applet Controls** | `cpu_telemetry.svg`, `sparkle.svg`, `lyrics.svg`, `trash.svg`, `reply.svg`, `plus.svg`, `expand.svg`, `chart_tv.svg`, `refresh.svg`, `expand_drawer.svg` |

