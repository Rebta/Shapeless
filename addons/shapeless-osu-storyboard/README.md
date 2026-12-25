# osu! Storyboard Wallpaper — Shapeless Addon

A GPU-accelerated osu! beatmap storyboard desktop wallpaper addon for **Shapeless** (KDE Plasma 6 Wayland).

## Features

- **Direct osu!lazer Integration + Custom Storyboards Folder:**
  - Automatically detects osu!lazer via `~/.local/share/osu/storage.ini` (and Flatpak fallback).
  - Includes a safe read-only C# `.NET` Realm snapshot reader (`IsDynamic = true, IsReadOnly = true`) so it reads `client.realm` and SHA-256 `files/` directly without ever locking or modifying osu!lazer or duplicating gigabytes of beatmaps.
  - Also watches `~/.local/share/smart-widgets/osu_storyboards/` (with a one-click **Folder** button in the UI) supporting both unpacked beatmap folders and raw `.osz` archives.
- **Full-Spec GPU OpenGL Storyboard Renderer:**
  - Renders via a click-through fullscreen `QOpenGLWindow` bound to Wayland `zwlr_layer_shell_v1` using Shapeless's native `libsmart_wayland_bridge.so`.
  - Supports `.osu` + `.osb`, `[Variables]`, `Sprite`, `Animation`, all 35 osu! easing curves (`0..34`), `F`/`M`/`MX`/`MY`/`S`/`V`/`R`/`C`/`P` (`A` hardware additive blending, `H`/`V` flip), `L` loops, background cover fallback, and optional PyAV beatmap videos.
  - Automatically hides/pauses during fullscreen apps & games (zero GPU overhead while playing osu! or watching fullscreen video).
- **Selective Media Interception & Shapeless Music Widget Integration:**
  - Hooks directly into Shapeless's **Music Player (`06_music_player`)** and **YouTube Companion Browser Bridge**.
  - **Only** triggers for **YouTube Music**, **Spotify**, or **Deezer** — strictly ignores regular YouTube (`www.youtube.com`), anime streams, VLC, mpv, Twitch, etc.
  - **Intercept Mode (Default):** Pauses the streaming service when a matching storyboarded beatmap is found, plays the beatmap's own audio + storyboard in sample-accurate sync, and exports `org.mpris.MediaPlayer2.shapeless_storyboard` so Shapeless's Music Widget (Play/Pause, Seek, Volume, Album Art, CAVA, AI Ducking, Next/Prev playlist handoff) controls it seamlessly.
  - **Sync Mode:** Keeps Spotify/YTM/Deezer audio playing and phase-locks the wallpaper storyboard to MPRIS with per-beatmap ms offset adjustment.
  - **Manual Mode + Built-in Demo:** Browse and play any storyboard (or the built-in Cosmic Storyboard Demo) on demand.

## Install / Pack with Shapeless

```bash
cd /home/rebta/.gemini/antigravity/scratch/smart-widget-project
.venv/bin/python -m core.packages.cli pack-widget /home/rebta/.gemini/antigravity/scratch/shapeless-osu-storyboard --out /home/rebta/.gemini/antigravity/scratch/shapeless-osu-storyboard/dist
.venv/bin/python -m core.packages.cli install-widget /home/rebta/.gemini/antigravity/scratch/shapeless-osu-storyboard/dist/shapeless-osu-storyboard-1.0.0.shapeless-widget
```

Restart Shapeless (`./scripts/launch_smart_widgets.sh --restart`) to load the addon.
