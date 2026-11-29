[Wiki Home](../INDEX.md) | [Top-Left Mutex](../architecture/02-daemon-ipc-and-spatial-rules.md) | [Hydrogen Order](../work-orders/HYDROGEN_WIDGETS_BATCH_B.md)

# Widget 02 — Anime Planning of Today (MAL + AniList Bridge + Universal Streaming Site Resolver)

* **Blueprint**: [`02_anime_planning_layout.png`](../../design/blueprints/02_anime_planning_layout.png)
* **Module Path**: `src/widgets/w02_anime_planning/`
* **Anchor**: `Top-Left (32, 32)` *(Shares `Top-Left` Slot Mutex with `03 osu!`, `04 Steam`, `08 Mailbox`)* | **Default Keybind**: `Meta+F2`

---

## 1. Layout & Sizing Rules
* **Expanded Wallpaper Mode (`W1`)**: `540 × 280 px`, `R: 25px`
  * **`Z1` (`140 × 140 px`, `R: 18px`)**: Square-cropped Key Visual poster artwork.
  * **`Z2` (`330 px` wide)**: Status Header (`MAL: WATCHING` or `PLAN TO WATCH` + exact local airing time), 2-line clamped series title, and episode progress counter (`EPISODE 03 / 24` + inline progress bar).
  * **`Z3` (CTA + Adaptive Language Toggle)**: Primary watch button (`play.svg` + `Watch`) alongside adaptive toggle pills shown when a streaming site URL is configured (**`[VOSTFR]` / `[VF]`** for French sites, **`[SUB]` / `[DUB]`** for English sites; active pill displays `check.svg`).
  * **`Z4` (`500 × 68 px`)**: Horizontal strip of today's filtered MAL airing cards (`Time`, `Status`, `Title`, `Ep`, active language badge).
* **Compact Over-Window Mini Mode (`W1c`)**: `466 × 150 px`, `R: 18px`, `fit-content`, **`Pad = 16px` symmetric**.
* **Rightward Mitosis (`M1 / W2`)**: `340 × 280 px`, spawns `16px` RIGHT of `W1` on hover/click. Shows Studio, MAL score (`star.svg`), synopsis, seasonal weekday tabs, and **`[+1 Ep]`** button.

---

## 2. 3-Stage Data Retrieval Pipeline (`service.py`)

1. **Stage 1 — MyAnimeList (Primary Personal List Filter)**:
   * Fetches **only** `watching` and `plan_to_watch` entries via **MAL API v2** (`OAuth2 PKCE` token stored in KWallet):
     ```http
     GET https://api.myanimelist.net/v2/users/@me/animelist?status=watching,plan_to_watch&limit=500&fields=list_status,num_episodes,broadcast
     ```
   * *(Optional Fallback in Settings)*: Supports public username read-only watchlist mode when OAuth tokens are not configured.
2. **Stage 2 — AniList Public `idMal_in` Airing Timestamp Bridge (No AniList Login Required)**:
   * Passes the user's MAL anime IDs into `https://graphql.anilist.co` to retrieve exact Unix `airingAt` timestamps and countdowns (`nextAiringEpisode { episode airingAt timeUntilAiring }`).
3. **Stage 3 — Universal Streaming Site Resolver (`stream_probe.py`)**:
   * Uses a user-configured optional base URL (`anime_site_base_url` in Settings Hub, blank by default; supports any site URL or custom `{query}` / `{slug}` template).
   * Automatically inspects the site homepage (24h cached in SQLite) to classify primary language (**French → `VOSTFR` / `VF`** vs **English → `SUB` / `DUB`**) and URL layout (catalogue routes, auto-discovered HTML search forms, or generic search URLs).
   * Caches route availability probes for `6h` in SQLite and saves per-series original/dub preference cleanly across restarts.
   * Clicking **`[+1 Ep]`** sends `PATCH https://api.myanimelist.net/v2/anime/{mal_id}/my_list_status` (auto-promoting `plan_to_watch` $\rightarrow$ `watching` on Ep 1).

