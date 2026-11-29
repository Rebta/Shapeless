[Wiki Home](../INDEX.md) | [Top-Left Mutex](../architecture/02-daemon-ipc-and-spatial-rules.md) | [Hydrogen Order](../work-orders/HYDROGEN_WIDGETS_BATCH_B.md)

# Widget 03 — Your osu! Profile (`osu! API v2` + `osuskills.com` + Audio Preview)

* **Blueprint**: [`03_osu_profile_layout.png`](../../design/blueprints/03_osu_profile_layout.png)
* **Module Path**: `src/widgets/w03_osu_profile/`
* **Branding Asset**: [`assets/branding/osu!std_logo.png`](../../assets/branding/osu!std_logo.png)
* **Anchor**: `Top-Left (32, 32)` *(Shares `Top-Left` Slot Mutex)* | **Default Keybind**: `Meta+F3`

---

## 1. Layout & Sizing Rules
* **Expanded Wallpaper Mode (`W1`)**: `620 × 360 px`, `R: 25px`
  * **`Z1` (Identity Block)**: `96×96 px` Avatar + Username + Country Flag (`FR France`) + **Team Flag (`user.team.flag_url` + Team Name) directly below Country Flag** *(no `"osu!standard"` text string!)*.
  * **`Z2` (Top-Right)**: 90-day Rank History sparkline + `osuskills.com` archetype pills (`Psychic`, `Versatile`).
  * **`Z3` (Middle Bar)**: Fetched XP Progress Bar (`user.statistics.level.progress`) + centered 6-sided **Level Hexagon** (`user.statistics.level.current`, e.g. `101`) + Grade Count Badges (`XH, X, SH, S, A`).
  * **`Z4` (Bottom-Left)**: PP, Medals, Total Playtime + centered 6-axis **`osuskills.com` Radar Hexagon** (`Stamina, Tenacity, Agility, Accuracy, Precision, Reaction`).
  * **`Z5` (Bottom-Center)**: Centered `Global Ranking` (`#42,453`) & `Country Ranking` (`#1,317`) rendered directly **over your faint [`osu!std_logo.png`](../../assets/branding/osu!std_logo.png) watermark (`14–16%` opacity)**.
  * **`Z6` (Bottom-Right)**: Balanced 2×2 Grid (`Acc`, `Combo`, `BP`, `#1 Ranks`).
* **Compact Over-Window Mini Mode (`W1c`)**: `418 × 116 px`, `R: 15px`, `fit-content`, **`Pad = 16px` symmetric**. Displays Avatar, Username + Country/Team flags, Global/Country Rank over the **faint `osu!std_logo.png` watermark**, and PP/Acc/BP.
* **Hover Rightward Mitosis (`M1 / W2`)**: `360 × 360 px`, spawns `16px` RIGHT of `W1` on hover. Lists Top/Recent Plays; every beatmap row includes a **`play.svg` / `pause.svg` Preview Song** button!

---

## 2. Theme Priority & Backend Data Sources (`service.py`)
1. **Dynamic Theme Color Priority**:
   * **Priority 1**: `user.profile_hue` from osu! API v2 (if the user has a custom profile color set).
   * **Priority 2 (Fallback)**: Active wallpaper general palette from `theme_watcher.py` (GTK4 / Matugen / KDE wallpaper).
2. **Official `osu! API v2` (`OAuth2 Client Credentials`, keys in KWallet)**:
   * `GET https://osu.ppy.sh/api/v2/users/{user}/osu` (Rank, PP, Acc, Combo, Playtime, `statistics.level.current`, `statistics.level.progress`, `team.flag_url`, `profile_hue`).
   * `GET https://osu.ppy.sh/api/v2/users/{user}/scores/best` & `recent` (for `M1`).
3. **`osuskills.com` Scraper (Cached `6h` in SQLite)**:
   * Fetches `https://osuskills.com/user/{username}` to parse the 6 skill numbers and archetype tags; degrades gracefully to cached values if offline.
4. **Beatmap Preview Audio (`audio_coordinator` Integrated)**:
   * Streams `https://b.ppy.sh/preview/{beatmapset_id}.mp3` via Qt 6 `QMediaPlayer`. Automatically requests `audio_coordinator.duck_media(0.20)` while playing and restores volume when stopped.

