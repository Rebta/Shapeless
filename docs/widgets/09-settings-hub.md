[Wiki Home](../INDEX.md) | [Daemon & Keybinds](../architecture/02-daemon-ipc-and-spatial-rules.md) | [Hydrogen Order](../work-orders/HYDROGEN_WIDGETS_BATCH_C.md)

# Widget 09 — Comfy Refractive Glass Settings, Schedules & Keybinds Hub

* **Blueprint**: [`09_settings_and_architecture_layout.png`](../../design/blueprints/09_settings_and_architecture_layout.png)
* **Module Path**: `src/widgets/w09_settings_hub/`
* **Anchor**: Centered Glass Overlay (`780 × 560 px`, `R: 25px`) | **Summon**: KDE System Tray icon, Right-Click any widget $\rightarrow$ *Configure*, or **`Meta + ,`**.

---

## 1. Visual Style & Navigation UX
Matches the exact **Refractive Glass** aesthetic of the desktop widgets (`25px` corners, `145°` specular bevel, `Gain 0.65` dark frosted backdrop, pure **SVG icons** from `assets/icons/`).

### Left Navigation Sidebar (`Z1`) — 7 Cozy Pages
1. **`Schedules & Keys`** (`clock_schedule.svg`):
   * Per-widget **Automatic Display Time Windows** (start/end time + days of week + event triggers like *"30m before MAL Watching episode airs"*).
   * Interactive **KDE Global Keybind Recorder** (`keyboard.svg`) wired directly to `org.kde.kglobalaccel` (`Meta+F1..F8`, `Meta+Space`, `Meta+Shift+H`).
2. **`API Keys & Vault`** (`lock_vault.svg`):
   * Unified masked credential cards with live status pills (`CONNECTED`, `LIVE TICK`, `AGY PRO`, `2.8G VRAM`) and 1-click **`[Test Connection]`** buttons. All secrets write directly to **KDE KWallet**.
3. **`Anime & MyAnimeList`** (`play.svg`):
   * MyAnimeList OAuth2 login (or public username mode), optional user-configured streaming site URL (`anime_site_base_url`), and per-series adaptive language preferences (`VOSTFR`/`VF` on French sites, `SUB`/`DUB` on English sites).
4. **`Pepperstone & TV`** (`external_link.svg`):
   * Pepperstone **cTrader Open API** OAuth2 credentials (or **MT5 Local Bridge** toggle), watchlist tickers, and TradingView Desktop launcher test button.
5. **`Local AI & agy Pro`** (`mic.svg`):
   * Model paths (`1.5B` Gaming, `3B` Desktop, `14B` Dream), `/dev/shm` hot-swap toggle, Obsidian Vault directory picker, `agy` CLI health check (`Hydrogen 4 / Argon / Opus 5.5 / Sol`), bilingual FR/EN STT/TTS toggles, PipeWire Discord Virtual Mic selector, and Avatar Pack selector (`starry_neko`).
6. **`osu! & Steam Sync`** (`star.svg`):
   * `osu! API v2` Client ID/Secret + Username + Theme Source (`Profile Hue` vs `GTK Wallpaper`), and `Steam API Key` + `SteamID64` + local `~/.steam` path.
7. **`Shader & KDE Blur`** (`settings_gear.svg`):
   * Live preview sliders for Wallpaper Radius (`25px`), Over-App KDE Radius (`15px`), Auto-Mini on Window Overlap (`ON/OFF`), Fullscreen Game Click-Through (`ON/OFF`), Blur (`0.120`), Edge Pop (`0.215`), Light Angle (`145°`), and User Chat Bubble KDE Accent Color preview (`#e8c02e` $\rightarrow$ `#594006` / `#e3bf49`).

---

## 2. Config Persistence (`~/.config/smart-widgets/config.json`)
* **Non-Secret Settings** (schedules, keybinds, anime slugs/VOSTFR prefs, watchlist symbols, shader sliders) are stored in clean, human-readable JSON with atomic writes and instant hot-reload pushed over `ipc_bus`.
* **Secrets** (OAuth2 secrets, API keys, IMAP passwords) are **never** stored in `config.json`—only in KDE KWallet via `secrets_vault.py`.

