[Wiki Home](../INDEX.md) | [← 03 SVG Icons & Theming](03-svg-icons-and-theming.md) | [Next: Execution Roadmap →](../work-orders/EXECUTION_ROADMAP.md)

# 04 — Planned `src/` Codebase Structure & Agent Ownership Boundaries

To allow multiple **Hydrogen** agents (and **Neon + 6 Hydrogen sub-workers** for the AI widget) to work **in parallel without merge conflicts**, every module owns a strictly isolated directory inside `src/`.

```text
src/
├── main.py                                    # Single entry point: boots Daemon + QML Shell
├── pyproject.toml                             # Dependencies (PySide6, aiohttp, keyring, etc.)
├── core/                                      # OWNED BY: Phase 0 Core Shell Hydrogen
│   ├── daemon/
│   │   ├── ipc_bus.py                         # Unix Domain Socket NDJSON router
│   │   ├── slot_mutex.py                      # Top-Left 4-widget Mutex & 4-dot pager
│   │   ├── spatial_manager.py                 # Inter-zone Mitosis auto-tuck collision arbiter
│   │   ├── scheduler.py                       # Per-widget auto-display time windows
│   │   ├── keybinds.py                        # org.kde.kglobalaccel D-Bus global shortcuts
│   │   ├── secrets_vault.py                   # KDE KWallet / org.freedesktop.secrets wrapper
│   │   ├── theme_watcher.py                   # KDE Accent + Bubble Gamma-Gain Math + GTK fallback
│   │   ├── wallpaper_provider.py              # Active KDE wallpaper cropper for W1 shader
│   │   └── audio_coordinator.py               # PipeWire ducking across Music/osu!/Steam/AI
│   ├── kwin_tracker/
│   │   ├── metadata.json                      # KWin 6 script manifest
│   │   └── main.js                            # Broadcasts active window rects & fullscreen state
│   ├── shaders/
│   │   ├── glass_mitosis.frag                 # Source GLSL (0.120 blur, 0.215 SDF, 145° refr)
│   │   └── glass_mitosis.frag.qsb             # Compiled Qt 6 shader binary
│   └── ui/
│       ├── LayerShellWindow.py                # PySide6 LayerShellQt + KWindowEffects wrapper
│       ├── RefractivePanel.qml                # Reusable W1/W1c/Mitosis glass base component
│       ├── SvgIcon.qml                        # Zero-Unicode tinted SVG icon loader
│       └── TopLeftSlotPager.qml               # 4-dot slot indicator for TL Mutex widgets
│
├── widgets/                                   # OWNED BY: Phase 1 Parallel Hydrogen Workers
│   ├── w01_clock_pomodoro/                    # Backend (service.py, db.py) + UI (ClockWidget.qml)
│   ├── w02_anime_planning/                    # MAL v2 + AniList idMal + universal stream probe + QML
│   ├── w03_osu_profile/                       # osu! API v2 + osuskills scraper + MP3 preview + QML
│   ├── w04_steam_library/                     # localconfig.vdf + Store API + Dual-Down QML
│   ├── w05_market_pepperstone/                # cTrader Protobuf / MT5 + TradingView URI + Canvas QML
│   ├── w06_music_player/                      # MPRIS2 + wpctl + CAVA FIFO + LRCLIB + QML
│   ├── w08_mailbox_notifications/             # IMAP IDLE + org.freedesktop.Notifications + QML
│   └── w09_settings_hub/                      # Refractive Glass Settings App + Tray Icon
│
└── ai_companion/                              # OWNED BY: Phase 2 Neon Orchestrator + 6 Hydrogens
    ├── bus.py                                 # H-AI-1: Asyncio AI Event Bus & GPU Lock
    ├── llm_manager.py                         # H-AI-2: llama-server 1.5B/3B /dev/shm Hot-Swap + 14B Dream
    ├── voice_pipeline.py                      # H-AI-3: Silero VAD + Bilingual FR/EN Whisper + Kokoro-82M
    ├── pipewire_setup.sh                      # H-AI-3: smart_ai_tts_sink + smart_ai_virtual_mic (Discord)
    ├── memory_graph.py                        # H-AI-4: Obsidian .md + multilingual-e5-small + 14B Gardener
    ├── agy_bridge.py                          # H-AI-5: Antigravity CLI `agy` Pro (Hydrogen 4 / Argon / Opus / Sol)
    ├── avatar_bridge.py                       # H-AI-6: [emote] + [fr]/[en] tag stripper + 60Hz RMS stream
    └── ui/                                    # H-AI-6: Frameless Full-Height 9:16 Widget
        ├── AiCompanionWidget.qml              # W1 (Full-Height + Bust Mask) + W2 (Right Artifact) + W3 (Down Process)
        ├── PNGTuberStage.qml                  # Track 2 24fps 5-Pose + 16-Face + 24f Hair/Shader Engine
        └── GlassChatBubble.qml                # Translucent KDE Accent / Deep Violet Bubble Renderer
```

## Strict Contract for Parallel Agents
1. **Plugin Registration Interface**: Every widget in `src/widgets/wXX_*/` exposes a `register_widget(daemon)` function returning a `WidgetPlugin` dataclass (`widget_id`, `anchor`, `slot_group`, `qml_entry`, `service_coro`).
2. **No Core Edits by Widget Workers**: Phase 1 Hydrogen workers **never** edit `src/core/`—they strictly consume `RefractivePanel.qml`, `SvgIcon.qml`, `ipc_bus`, `secrets_vault`, and `audio_coordinator` via the frozen Phase 0 API.

