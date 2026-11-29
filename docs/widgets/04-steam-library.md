[Wiki Home](../INDEX.md) | [Top-Left Mutex](../architecture/02-daemon-ipc-and-spatial-rules.md) | [Hydrogen Order](../work-orders/HYDROGEN_WIDGETS_BATCH_B.md)

# Widget 04 — Steam Library & Dual-Mitosis Releases

* **Blueprint**: [`04_steam_releases_layout.png`](../../design/blueprints/04_steam_releases_layout.png)
* **Module Path**: `src/widgets/w04_steam_library/`
* **Anchor**: `Top-Left (32, 32)` *(Shares `Top-Left` Slot Mutex)* | **Default Keybind**: `Meta+F4`

---

## 1. Layout & Sizing Rules
* **Passive / Wallpaper Library Mode (`W1`)**: `560 × 290 px`, `R: 25px` — **ZERO passive store ads!**
  * **`Z1` (Header Bar)**: Clean title (`STEAM RECENTLY PLAYED (TOP 3)`) + **`[shop_bag.svg SHOP / RELEASES chevron_down.svg]`** trigger button (generous spacing, zero text clipping).
  * **`Z2`..`Z4` (Top 3 Most Recently Played Games)**: Each row displays `130×60 px` game capsule art, Game Title, Last Played + Total Hours, **`[play.svg PLAY]`** button, and **`[workshop_wrench.svg WORKSHOP]`** button.
* **Compact Over-Window Mini Mode (`W1c`)**: `502 × 108 px`, `R: 15px`, `fit-content`, **`Pad = 16px` symmetric**. Shows `#1` most recent game capsule + `[PLAY]`, `[WORKSHOP]`, and `[SHOP]` trigger.
* **Dual Downward Mitosis (`M1 / W2` + `M2 / W3`)**:
  * **Trigger**: Clicking `[SHOP / RELEASES]`. Spawns **two child windows simultaneously** `16px` below `W1`:
    1. **`W2` (Bottom-Left, `272 × 260 px`)**: Front-page Store / Recent Releases list (title, discount badge, price in `€`).
    2. **`W3` (Bottom-Right, `272 × 260 px`)**: Synced 16:9 WebM/HLS video trailer preview (`QtMultimedia VideoOutput`, muted by default with unmute toggle hooked to `audio_coordinator`), tags, `[Open Store Page]`, and `[+ Wishlist]`.
  * **Sync Link**: Hovering or clicking any release in `W2` immediately switches the trailer preview in `W3`.
  * **Spatial Collision Rule**: Opening `W2 + W3` triggers `SpatialManager` to auto-tuck [`07 AI Companion`](07-ai-companion/INDEX.md) into its Mini Blade until closed.

---

## 2. Data Retrieval & URI Actions (`service.py`)
* **Passive Top 3 Recent Games (Instant Local + API)**:
  * Primary (instant, works offline): Parses `~/.steam/steam/userdata/<account_id>/config/localconfig.vdf` (watched via `inotify`) for `LastPlayed` timestamps and local capsule art in `~/.steam/steam/appcache/librarycache/<appid>_header.jpg`.
  * Enrichment: `IPlayerService/GetRecentlyPlayedGames/v1` (Steam Web API Key + `SteamID64` in KWallet).
* **Steam Actions**:
  * `[PLAY]` $\rightarrow$ `xdg-open steam://rungameid/<appid>`
  * `[WORKSHOP]` $\rightarrow$ `xdg-open steam://url/SteamWorkshopPage/<appid>`
  * `[Open Store Page]` $\rightarrow$ `xdg-open steam://store/<appid>`
* **Store & Trailers (No API Key Required)**:
  * Queries `https://store.steampowered.com/api/featuredcategories/?cc=fr&l=english` (cached `30m`) + `https://store.steampowered.com/api/appdetails?appids=<id>` for `.webm` / HLS trailer stream URLs.

