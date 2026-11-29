# Smart Widget System — Engineering Wiki Index

> **Status**: Pre-Implementation Final Review (V6) | **Target**: Arch Linux, KDE Plasma 6 (KWin Wayland), Qt 6.12 / PySide6, RTX 3050 Mobile (4GB VRAM), 32GB System RAM.

---

## 0. Audit & Pre-Coding Review
* [**00 — Project Audit, Design Gaps & Critical Engineering Risks**](00-project-audit-and-risks.md) — Review of Wayland refraction constraints, single-surface Mitosis masking, 32GB RAM OOM prevention, audio ducking, bilingual FR/EN code-switching, and spatial collision fixes.

---

## 1. Core Platform Architecture (`docs/architecture/`)
* [**01 — KDE Plasma Wayland, LayerShellQt & Optical Shader Pipeline**](architecture/01-kde-wayland-and-shaders.md) — `zwlr_layer_shell_v1`, KWin window-overlap script, `KWindowEffects` + cached-wallpaper `.qsb` GLSL 145° refraction & `0.215` SDF metaball Mitosis.
* [**02 — Daemon IPC Bus, Top-Left Slot Mutex, Spatial Arbiter & Audio Ducking**](architecture/02-daemon-ipc-and-spatial-rules.md) — Unix socket JSON-RPC protocol, 4-widget `Top-Left` Mutex + 4-dot pager, inter-zone Mitosis auto-tuck rules, PipeWire audio ducking, and fullscreen `osu!`/Steam click-through.
* [**03 — Pure Vector SVG Icons, Theming & Chat Bubble Color Math**](architecture/03-svg-icons-and-theming.md) — Zero-Unicode-Glyph SVG policy, KDE/GTK wallpaper accent extraction, and exact RGB Gamma-Gain & HSV formulas for `#e8c02e`-derived user glass bubbles.
* [**04 — Planned `src/` Repository Structure & File Ownership Boundaries**](architecture/04-repo-and-code-structure.md) — Strict folder/module contracts so parallel Hydrogen agents never collide during implementation.

---

## 2. Widget & Applet Wiki (`docs/widgets/`)

| ID | Applet Wiki Page | Screen Anchor | Blueprint Sheet |
| :--- | :--- | :--- | :--- |
| **01** | [**Clock + Pomodoro**](widgets/01-clock-pomodoro.md) | `Top-Center (1280, 32)` | [`01_clock_pomodoro_layout.png`](../design/blueprints/01_clock_pomodoro_layout.png) |
| **02** | [**Anime Planning of Today (MAL + AniList + Streaming Resolver)**](widgets/02-anime-planning.md) | `Top-Left (32, 32)` *(Mutex)* | [`02_anime_planning_layout.png`](../design/blueprints/02_anime_planning_layout.png) |
| **03** | [**Your osu! Profile (API v2 + osu!skills + Audio Preview)**](widgets/03-osu-profile.md) | `Top-Left (32, 32)` *(Mutex)* | [`03_osu_profile_layout.png`](../design/blueprints/03_osu_profile_layout.png) |
| **04** | [**Steam Library & Dual-Mitosis Releases**](widgets/04-steam-library.md) | `Top-Left (32, 32)` *(Mutex)* | [`04_steam_releases_layout.png`](../design/blueprints/04_steam_releases_layout.png) |
| **05** | [**Market Graphs & Portfolio (Pepperstone + TradingView)**](widgets/05-market-pepperstone-tv.md) | `Top-Right (2528, 32)` | [`05_market_portfolio_layout.png`](../design/blueprints/05_market_portfolio_layout.png) |
| **06** | [**Music Player (MPRIS2 + PipeWire + CAVA + LRC)**](widgets/06-music-player.md) | `Bottom-Left (32, 1408)` | [`06_music_player_layout.png`](../design/blueprints/06_music_player_layout.png) |
| **07** | [**AI Companion Sub-Wiki (Local 1.5B/3B + 14B Dream + `agy` + Track 2 PNGTuber)**](widgets/07-ai-companion/INDEX.md) | `Left-Center (32, 720)` | [`07_ai_assistant_layout.png`](../design/blueprints/07_ai_assistant_layout.png) & [`10_cognitive_ai...png`](../design/blueprints/10_cognitive_ai_and_memory_architecture.png) |
| **08** | [**Mailbox & System Notifications (IMAP IDLE + DBus)**](widgets/08-mailbox-notifications.md) | `Top-Left (32, 32)` *(Mutex)* | [`08_mailbox_notifications_layout.png`](../design/blueprints/08_mailbox_notifications_layout.png) |
| **09** | [**Settings, Auto-Display Schedules & Keybinds Hub**](widgets/09-settings-hub.md) | `Center Overlay` | [`09_settings_and_architecture_layout.png`](../design/blueprints/09_settings_and_architecture_layout.png) |

---

## 3. Agent Execution Work Orders (`docs/work-orders/`)
* [**Execution Roadmap & Dependency DAG**](work-orders/EXECUTION_ROADMAP.md) — Build order across Phase 0 (Core), Phase 1 (Parallel Hydrogen Widgets), Phase 2 (Neon + Hydrogen AI Companion), and Phase 3 (Integration).
* [**Hydrogen Work Order — Phase 0: Core Shell, Shaders & Daemon**](work-orders/HYDROGEN_CORE_SHELL.md)
* [**Hydrogen Work Orders — Batch A: 01 Clock, 06 Music, 08 Mailbox**](work-orders/HYDROGEN_WIDGETS_BATCH_A.md)
* [**Hydrogen Work Orders — Batch B: 02 Anime, 03 osu!, 04 Steam**](work-orders/HYDROGEN_WIDGETS_BATCH_B.md)
* [**Hydrogen Work Orders — Batch C: 05 Market (Pepperstone+TV) & 09 Settings Hub**](work-orders/HYDROGEN_WIDGETS_BATCH_C.md)
* [**Neon Master Orchestration Playbook — Phase 2: 07 AI Companion (6 Hydrogen Sub-Workers)**](work-orders/NEON_AI_WIDGET_ORCHESTRATION.md)

