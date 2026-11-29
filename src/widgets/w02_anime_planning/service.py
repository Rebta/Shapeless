"""Widget 02 backend service & PySide6 QObject bridge for QML."""
from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QObject, Property, Signal, Slot

from core.daemon.plugin_api import BaseWidgetService
from widgets.w02_anime_planning.anilist_client import AniListClient, AniListMediaInfo
from widgets.w02_anime_planning.stream_probe import (
    DEFAULT_ANIME_SITE_URL,
    AnimeStreamProbe,
    StreamResolution,
    build_catalogue_url,
    build_generic_search_url,
    lang_labels_for_site,
    launch_browser_url,
    normalize_lang_pref,
    slugify_anime_title,
)
from widgets.w02_anime_planning.mal_client import MalAnimeEntry, MalClient

if TYPE_CHECKING:
    from core.daemon.daemon import CoreDaemon

logger = logging.getLogger(__name__)

WEEKDAYS = (
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
)


def format_countdown(airing_at: int, now: float, broadcast_day: str = "") -> str:
    """Format a compact ASCII countdown or weekday badge."""
    if airing_at > 0:
        diff = int(airing_at - now)
        if diff <= 0:
            return "Airing now"
        if diff < 3600:
            return f"{max(1, diff // 60)}m"
        if diff < 86400:
            hours = diff // 3600
            mins = (diff % 3600) // 60
            return f"{hours}h {mins:02d}m"
        days = diff // 86400
        hours = (diff % 86400) // 3600
        return f"{days}d {hours}h"
    if broadcast_day:
        return broadcast_day[:3].upper()
    return "Schedule N/A"


POST_AIRING_HOLD_SECONDS = 3600  # Keep showing the just-aired anime for 1 hour before advancing


def resolve_stream_candidate_titles(
    entry: MalAnimeEntry,
    al: AniListMediaInfo | None = None,
) -> list[str]:
    """Return ordered anime title candidates prioritizing English titles first."""
    raw: list[str] = []
    al_en = (al.title_english if al else "").strip()
    mal_en = (entry.title_en or "").strip()
    mal_title = (entry.title or "").strip()
    al_romaji = (al.title_romaji if al else "").strip()

    # 1. Primary English titles first (most streaming catalogues index English slugs first)
    for t in (al_en, mal_en):
        if t:
            raw.append(t)
            # Also offer the base title before ':' (e.g. "Frieren: Beyond Journey's End" -> "Frieren")
            if ":" in t:
                base_part = t.split(":", 1)[0].strip()
                if base_part and len(base_part) >= 3:
                    _, full_season = slugify_anime_title(t)
                    _, base_season = slugify_anime_title(base_part)
                    if full_season > 1 and base_season == 1:
                        raw.append(f"{base_part} Season {full_season}")
                    else:
                        raw.append(base_part)

    # 2. Fallback to MAL default / AniList romaji titles
    for t in (mal_title, al_romaji):
        if t:
            raw.append(t)

    # 3. Latin-script AniList synonyms (often include localized/short titles used on streaming sites)
    if al and getattr(al, "synonyms", None):
        for syn in al.synonyms[:6]:
            s = str(syn).strip()
            if s and len(s) >= 3 and sum(c.isascii() and c.isalnum() for c in s) >= 3:
                raw.append(s)

    deduped: list[str] = []
    seen: set[str] = set()
    for t in raw:
        key = t.lower()
        if key not in seen:
            seen.add(key)
            deduped.append(t)
    return deduped or [mal_title or "unknown"]


def _is_entry_currently_airing(
    entry: MalAnimeEntry,
    al: AniListMediaInfo | None,
    next_at: int,
    ref_year: int,
) -> bool:
    """Return True only if the anime is genuinely currently airing (never old finished shows)."""
    mal_st = (entry.airing_status or "").lower().strip()
    if mal_st == "currently_airing":
        return True
    if mal_st in ("finished_airing", "not_yet_aired"):
        return False

    al_st = (al.status if al else "").upper().strip()
    if al_st == "RELEASING":
        return True
    if al_st in ("FINISHED", "NOT_YET_RELEASED", "CANCELLED"):
        return False

    if next_at > 0:
        return True

    # Guard against legacy payloads without explicit status: reject old start_season years
    season_year = al.season_year if (al and al.season_year > 0) else 0
    if season_year == 0 and entry.start_season:
        for tok in entry.start_season.split():
            if tok.isdigit() and len(tok) == 4:
                season_year = int(tok)
                break
    if season_year > 0 and season_year < ref_year - 1:
        return False

    return bool(entry.broadcast_day.strip())


def merge_anime_entries(
    mal_entries: list[MalAnimeEntry],
    anilist_map: dict[int, AniListMediaInfo],
    probe_map: dict[int, StreamResolution],
    base_url: str = DEFAULT_ANIME_SITE_URL,
    now: float | None = None,
    preferred_langs: dict[int, str] | None = None,
    site_lang: str = "",
    site_mode: str = "generic",
    search_template: str = "",
) -> list[dict[str, Any]]:
    """Merge MAL list items, AniList airing data, and universal stream site probe results."""
    ref_now = float(now if now is not None else time.time())
    local_now_dt = datetime.fromtimestamp(ref_now)
    today_date = local_now_dt.date()
    today_weekday = WEEKDAYS[local_now_dt.weekday()]
    pref_map = preferred_langs or {}

    merged: list[dict[str, Any]] = []
    for entry in mal_entries:
        al = anilist_map.get(entry.mal_id)
        probe = probe_map.get(entry.mal_id)

        total_eps = entry.num_episodes or (al.episodes if al else 0)
        watched = max(0, entry.num_episodes_watched)
        ep_total_str = f"{total_eps:02d}" if total_eps > 0 else "??"
        progress_ratio = min(1.0, watched / total_eps) if total_eps > 0 else 0.0

        next_ep = al.next_airing_episode if al else 0
        next_at = al.next_airing_at if al else 0
        last_ep = al.last_airing_episode if al else 0
        last_at = al.last_airing_at if al else 0
        currently_airing = _is_entry_currently_airing(entry, al, next_at, local_now_dt.year)

        # Infer last episode air timestamp for weekly shows if AniList airingSchedule wasn't returned
        if currently_airing and last_at <= 0 and next_at > 0 and next_ep > 1:
            inferred_prev = next_at - 7 * 86400
            if inferred_prev <= ref_now:
                last_at = inferred_prev
                last_ep = next_ep - 1

        recently_aired = False
        if currently_airing and last_at > 0:
            elapsed_since = int(ref_now - last_at)
            if 0 <= elapsed_since <= POST_AIRING_HOLD_SECONDS:
                recently_aired = True

        b_day = entry.broadcast_day.lower().strip() if currently_airing else ""
        if currently_airing and not b_day and next_at > 0:
            b_day = WEEKDAYS[datetime.fromtimestamp(next_at).weekday()]

        if not currently_airing:
            is_today = False
            airing_time_local = "--:--"
            countdown_str = entry.start_season.title() if entry.start_season else "Finished"
        elif recently_aired:
            is_today = True
            elapsed_min = max(0, int(ref_now - last_at) // 60)
            airing_time_local = datetime.fromtimestamp(last_at).strftime("%H:%M")
            countdown_str = "Just aired" if elapsed_min < 1 else f"Aired {elapsed_min}m ago"
        elif next_at > 0:
            airing_dt = datetime.fromtimestamp(next_at)
            is_today = airing_dt.date() == today_date
            airing_time_local = airing_dt.strftime("%H:%M")
            countdown_str = format_countdown(next_at, ref_now, b_day)
        else:
            is_today = bool(b_day and b_day == today_weekday)
            airing_time_local = entry.broadcast_time or "--:--"
            countdown_str = format_countdown(0, ref_now, b_day)

        cover_url = (
            al.cover_image_url
            if (al and al.cover_image_url)
            else entry.main_picture_url
        )
        banner_url = al.banner_image_url if al else ""
        trailer_thumb = al.trailer_thumbnail_url if al else ""
        synopsis = (al.synopsis if (al and al.synopsis) else entry.synopsis) or "No synopsis available."
        studio = (
            al.studio
            if (al and al.studio)
            else (entry.studios[0] if entry.studios else "Unknown Studio")
        )
        mean_score = entry.mean_score if entry.mean_score > 0 else (al.average_score if al else 0.0)
        score_text = f"{mean_score:.1f}" if mean_score > 0 else "--"

        mal_url = f"https://myanimelist.net/anime/{entry.mal_id}"
        has_site = bool((base_url or "").strip())

        if probe is not None:
            pref_lang = normalize_lang_pref(probe.preferred_lang)
            orig_url = probe.original_url
            dub_url = probe.dub_url
            orig_avail = probe.original_available
            dub_avail = probe.dub_available
            cf_fallback = probe.cloudflare_fallback
            launch_url = probe.launch_url or mal_url
            eff_site_lang = probe.site_lang
            eff_has_site = has_site and probe.site_mode != "none"
        elif has_site:
            candidates = resolve_stream_candidate_titles(entry, al)
            slug, season = slugify_anime_title(candidates[0])
            pref_lang = normalize_lang_pref(pref_map.get(entry.mal_id, "original"))
            eff_site_lang = site_lang or "en"
            if site_mode == "catalogue":
                orig_url = build_catalogue_url(
                    base_url, slug, season=season, lang="original", site_lang=eff_site_lang
                )
                dub_url = build_catalogue_url(
                    base_url, slug, season=season, lang="dub", site_lang=eff_site_lang
                )
                orig_avail = True
                dub_avail = False
            else:
                orig_url = build_generic_search_url(
                    base_url,
                    candidates[0],
                    lang="original",
                    site_lang=eff_site_lang,
                    search_template=search_template,
                    season=season,
                )
                dub_url = build_generic_search_url(
                    base_url,
                    candidates[0],
                    lang="dub",
                    site_lang=eff_site_lang,
                    search_template=search_template,
                    season=season,
                )
                orig_avail = True
                dub_avail = True
            cf_fallback = False
            launch_url = dub_url if pref_lang == "dub" else orig_url
            eff_has_site = True
        else:
            pref_lang = normalize_lang_pref(pref_map.get(entry.mal_id, "original"))
            orig_url = mal_url
            dub_url = mal_url
            orig_avail = False
            dub_avail = False
            cf_fallback = False
            launch_url = mal_url
            eff_site_lang = ""
            eff_has_site = False

        labels = lang_labels_for_site(eff_site_lang if eff_has_site else "")
        pref_lang_label = (
            labels["dub_label"] if pref_lang == "dub" else labels["primary_label"]
        )

        status_label = (
            "MAL: WATCHING"
            if entry.list_status == "watching"
            else entry.list_status.replace("_", " ").upper()
        )

        merged.append(
            {
                "mal_id": entry.mal_id,
                "anilist_id": al.anilist_id if al else 0,
                "title": entry.title,
                "cover_url": cover_url,
                "banner_url": banner_url,
                "trailer_thumbnail_url": trailer_thumb,
                "list_status": entry.list_status,
                "status_label": status_label,
                "num_episodes_watched": watched,
                "num_episodes": total_eps,
                "episode_progress_text": f"EPISODE {watched:02d} / {ep_total_str}",
                "progress_ratio": round(progress_ratio, 4),
                "mean_score": mean_score,
                "score_text": score_text,
                "studio": studio,
                "synopsis": synopsis,
                "broadcast_day": b_day,
                "broadcast_time": entry.broadcast_time if currently_airing else "",
                "is_currently_airing": currently_airing,
                "airing_status": entry.airing_status or (al.status.lower() if al and al.status else ""),
                "start_season": entry.start_season,
                "next_airing_episode": next_ep if currently_airing else 0,
                "next_airing_at": next_at if currently_airing else 0,
                "last_airing_episode": last_ep if currently_airing else 0,
                "last_airing_at": last_at if currently_airing else 0,
                "recently_aired": recently_aired,
                "airing_time_local": airing_time_local,
                "countdown_text": countdown_str,
                "is_airing_today": is_today,
                "has_stream_site": eff_has_site,
                "site_lang": labels["site_lang"],
                "lang_primary_label": labels["primary_label"],
                "lang_dub_label": labels["dub_label"],
                "lang_primary_tooltip": labels["primary_tooltip"],
                "lang_dub_tooltip": labels["dub_tooltip"],
                "preferred_lang": pref_lang,
                "preferred_lang_label": pref_lang_label,
                "original_available": orig_avail,
                "dub_available": dub_avail,
                "cloudflare_fallback": cf_fallback,
                "launch_url": launch_url,
                "original_url": orig_url,
                "dub_url": dub_url,
                "mal_url": mal_url,
            }
        )

    merged.sort(
        key=lambda item: (
            0 if item.get("recently_aired") else 1,
            0 if item["is_airing_today"] else 1,
            0 if item["list_status"] == "watching" else 1,
            -int(item.get("last_airing_at") or 0) if item.get("recently_aired") else (
                item["next_airing_at"] if item["next_airing_at"] > 0 else 9_999_999_999
            ),
            item["title"].lower(),
        )
    )
    return merged


class AnimeService(QObject):
    """Qt QObject bridge exposed to AnimeWidget.qml as ``AnimeService``."""

    stateChanged = Signal()
    animeListChanged = Signal()
    pagerChanged = Signal()
    compactChanged = Signal()
    mitosisChanged = Signal()
    selectionChanged = Signal()
    toastRequested = Signal(str, str, int)

    def __init__(self, owner: "AnimeWidgetService", parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._owner = owner
        self._setup_required: bool = True
        self._read_only: bool = False
        self._account_status: str = "SETUP_REQUIRED"
        self._status_message: str = ""
        self._airing_today_count: int = 0
        self._watching_count: int = 0
        self._is_refreshing: bool = False
        self._is_compact: bool = False
        self._mitosis_open: bool = False
        self._selected_day: str = "today"
        self._selected_mal_id: int = 0
        self._anime_items: list[dict[str, Any]] = []
        self._today_items: list[dict[str, Any]] = []
        self._day_items: list[dict[str, Any]] = []
        self._selected_anime: dict[str, Any] = {}
        self._previous_airing_anime: dict[str, Any] = {}
        self._next_airing_anime: dict[str, Any] = {}
        self._pager_slots: list[dict[str, Any]] = []

    def _schedule(self, coro: Any) -> None:
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(coro)
        except RuntimeError:
            if asyncio.iscoroutine(coro):
                coro.close()

    @Property(bool, notify=stateChanged)
    def setupRequired(self) -> bool:  # noqa: N802
        return self._setup_required

    @Property(bool, notify=stateChanged)
    def readOnly(self) -> bool:  # noqa: N802
        return self._read_only

    @Property(str, notify=stateChanged)
    def accountStatus(self) -> str:  # noqa: N802
        return self._account_status

    @Property(str, notify=stateChanged)
    def statusMessage(self) -> str:  # noqa: N802
        return self._status_message

    @Property(int, notify=stateChanged)
    def airingTodayCount(self) -> int:  # noqa: N802
        return self._airing_today_count

    @Property(int, notify=stateChanged)
    def watchingCount(self) -> int:  # noqa: N802
        return self._watching_count

    @Property(bool, notify=stateChanged)
    def isRefreshing(self) -> bool:  # noqa: N802
        return self._is_refreshing

    @Property(str, notify=stateChanged)
    def selectedDay(self) -> str:  # noqa: N802
        return self._selected_day

    @Property(bool, notify=compactChanged)
    def isCompact(self) -> bool:  # noqa: N802
        return self._is_compact

    @Property(bool, notify=mitosisChanged)
    def mitosisOpen(self) -> bool:  # noqa: N802
        return self._mitosis_open

    @Property("QVariantList", notify=animeListChanged)
    def animeItems(self) -> list[dict[str, Any]]:  # noqa: N802
        return list(self._anime_items)

    @Property("QVariantList", notify=animeListChanged)
    def todayItems(self) -> list[dict[str, Any]]:  # noqa: N802
        return list(self._today_items)

    @Property("QVariantList", notify=animeListChanged)
    def dayItems(self) -> list[dict[str, Any]]:  # noqa: N802
        return list(self._day_items)

    @Property("QVariantMap", notify=selectionChanged)
    def selectedAnime(self) -> dict[str, Any]:  # noqa: N802
        return dict(self._selected_anime)

    @Property("QVariantMap", notify=animeListChanged)
    def previousAiringAnime(self) -> dict[str, Any]:  # noqa: N802
        return dict(self._previous_airing_anime)

    @Property("QVariantMap", notify=animeListChanged)
    def nextAiringAnime(self) -> dict[str, Any]:  # noqa: N802
        return dict(self._next_airing_anime)

    @Property("QVariantList", notify=pagerChanged)
    def pagerSlots(self) -> list[dict[str, Any]]:  # noqa: N802
        return list(self._pager_slots)

    def _recompute_day_items(self) -> None:
        if self._selected_day == "today":
            self._day_items = list(self._today_items)
        elif self._selected_day == "all":
            self._day_items = list(self._anime_items)
        else:
            self._day_items = [
                item
                for item in self._anime_items
                if item.get("is_currently_airing", False)
                and item.get("broadcast_day") == self._selected_day
            ]

    def apply_snapshot(
        self,
        *,
        setup_required: bool,
        account_status: str,
        status_message: str,
        airing_today_count: int,
        watching_count: int,
        is_refreshing: bool,
        anime_items: list[dict[str, Any]],
        pager_slots: list[dict[str, Any]],
        read_only: bool = False,
    ) -> None:
        self._setup_required = setup_required
        self._read_only = read_only
        self._account_status = account_status
        self._status_message = status_message
        self._airing_today_count = airing_today_count
        self._watching_count = watching_count
        self._is_refreshing = is_refreshing
        self._anime_items = list(anime_items)
        self._today_items = [item for item in anime_items if item.get("is_airing_today")]
        self._recompute_day_items()
        self._pager_slots = list(pager_slots)

        # Compute quick-peek Previous (most recently aired) and Next (soonest upcoming) airing shows
        now_ts = float(self._owner._clock())
        prev_candidates = [
            item
            for item in self._anime_items
            if item.get("is_currently_airing")
            and int(item.get("last_airing_at") or 0) > 0
            and int(item.get("last_airing_at") or 0) <= now_ts
        ]
        prev_candidates.sort(key=lambda x: int(x.get("last_airing_at") or 0), reverse=True)
        self._previous_airing_anime = dict(prev_candidates[0]) if prev_candidates else {}

        next_candidates = [
            item
            for item in self._anime_items
            if item.get("is_currently_airing")
            and int(item.get("next_airing_at") or 0) > now_ts
        ]
        next_candidates.sort(key=lambda x: int(x.get("next_airing_at") or 0))
        if next_candidates:
            prev_id = int(self._previous_airing_anime.get("mal_id") or 0)
            distinct_next = next((x for x in next_candidates if int(x.get("mal_id") or 0) != prev_id), next_candidates[0])
            self._next_airing_anime = dict(distinct_next)
        else:
            self._next_airing_anime = {}

        selected: dict[str, Any] | None = None
        if self._selected_mal_id > 0:
            for item in self._anime_items:
                if int(item.get("mal_id", 0)) == self._selected_mal_id:
                    selected = item
                    break
        if selected is None:
            if self._today_items:
                selected = self._today_items[0]
            elif self._anime_items:
                selected = self._anime_items[0]
        if selected is not None:
            self._selected_mal_id = int(selected.get("mal_id", 0))
            self._selected_anime = dict(selected)
        else:
            self._selected_mal_id = 0
            self._selected_anime = {}

        self.stateChanged.emit()
        self.animeListChanged.emit()
        self.selectionChanged.emit()
        self.pagerChanged.emit()

    def set_pager_slots(self, slots: list[dict[str, Any]]) -> None:
        self._pager_slots = list(slots)
        self.pagerChanged.emit()

    def set_compact_state(self, compact: bool) -> None:
        val = bool(compact)
        if self._is_compact != val:
            self._is_compact = val
            if val and self._mitosis_open:
                self._mitosis_open = False
                self.mitosisChanged.emit()
            self.compactChanged.emit()

    def set_mitosis_state(self, opened: bool) -> None:
        val = bool(opened) and not self._is_compact
        if self._mitosis_open != val:
            self._mitosis_open = val
            self.mitosisChanged.emit()

    def set_selected_mal_id(self, mal_id: int) -> None:
        self._selected_mal_id = int(mal_id)
        for item in self._anime_items:
            if int(item.get("mal_id", 0)) == self._selected_mal_id:
                self._selected_anime = dict(item)
                self.selectionChanged.emit()
                return

    @Slot()
    def refresh(self) -> None:
        self._schedule(self._owner.refresh(force_probe=True))

    @Slot(int)
    def selectAnime(self, malId: int) -> None:  # noqa: N802
        self.set_selected_mal_id(int(malId))

    @Slot(int)
    def incrementEpisode(self, malId: int) -> None:  # noqa: N802
        self._schedule(self._owner.increment_episode(int(malId)))

    @Slot(int, str)
    def setLanguage(self, malId: int, lang: str) -> None:  # noqa: N802
        self._schedule(self._owner.set_preferred_language(int(malId), lang))

    @Slot(int)
    def watchAnime(self, malId: int) -> None:  # noqa: N802
        self._schedule(self._owner.watch_anime(int(malId)))

    @Slot(int)
    def openMalPage(self, malId: int) -> None:  # noqa: N802
        url = f"https://myanimelist.net/anime/{int(malId)}"
        self._owner.open_url(url)

    @Slot(bool)
    def setMitosisOpen(self, opened: bool) -> None:  # noqa: N802
        self.set_mitosis_state(bool(opened))

    @Slot()
    def toggleMitosis(self) -> None:  # noqa: N802
        self.set_mitosis_state(not self._mitosis_open)

    @Slot(bool)
    def setCompact(self, compact: bool) -> None:  # noqa: N802
        self.set_compact_state(bool(compact))

    @Slot(str)
    def selectDay(self, day: str) -> None:  # noqa: N802
        norm = day.strip().lower() or "today"
        if norm != self._selected_day:
            self._selected_day = norm
            self._recompute_day_items()
            self.stateChanged.emit()
            self.animeListChanged.emit()

    @Slot(str)
    def selectSlot(self, widgetId: str) -> None:  # noqa: N802
        self._schedule(self._owner.daemon.slot_mutex.activate(widgetId, reason="manual"))

    @Slot(int)
    def cycleSlot(self, delta: int) -> None:  # noqa: N802
        self._schedule(self._owner.daemon.slot_mutex.cycle(int(delta)))


class AnimeWidgetService(BaseWidgetService):
    """Widget 02 lifecycle service orchestrating MAL, AniList, and universal stream site links."""

    WIDGET_ID = "02_anime_planning"

    def __init__(
        self,
        daemon: "CoreDaemon",
        db_path: Path | str | None = None,
        mal_client: MalClient | None = None,
        anilist_client: AniListClient | None = None,
        probe: AnimeStreamProbe | None = None,
        browser_launcher: Callable[[list[str]], Any] | None = None,
        clock: Callable[[], float] | None = None,
        refresh_interval_s: float = 900.0,
    ) -> None:
        super().__init__(self.WIDGET_ID, daemon)
        base_url = str(daemon.config.get("anime_site_base_url", DEFAULT_ANIME_SITE_URL) or "").strip()
        self.mal_client = mal_client or MalClient(
            secrets_vault=daemon.secrets_vault,
            config_getter=lambda: self.daemon.config,
        )
        self.anilist_client = anilist_client or AniListClient()
        self.probe = probe or AnimeStreamProbe(base_url=base_url, db_path=db_path, clock=clock)
        self._browser_launcher = browser_launcher
        self._clock = clock or time.time
        self._refresh_interval_s = float(refresh_interval_s)

        self._mal_entries: list[MalAnimeEntry] = []
        self._anilist_map: dict[int, AniListMediaInfo] = {}
        self._probe_map: dict[int, StreamResolution] = {}
        self._merged_items: list[dict[str, Any]] = []
        self._notice_message: str = ""
        self._is_refreshing: bool = False
        self._refresh_task: asyncio.Task[None] | None = None
        self._unsubscribers: list[Callable[[], None]] = []

        self.bridge = AnimeService(self)

    def get_qml_context_objects(self) -> dict[str, Any]:
        return {"AnimeService": self.bridge}

    async def start(self) -> None:
        self._unsubscribers.append(
            self.daemon.ipc_bus.subscribe("slot_changed", self._handle_slot_changed_event)
        )
        self._unsubscribers.append(
            self.daemon.ipc_bus.subscribe("layout_cmd", self._handle_layout_cmd_event)
        )
        await self.refresh()
        self._refresh_task = asyncio.create_task(self._periodic_loop())

    async def stop(self) -> None:
        if self._refresh_task is not None:
            self._refresh_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._refresh_task
            self._refresh_task = None

        for unsub in self._unsubscribers:
            with contextlib.suppress(Exception):
                unsub()
        self._unsubscribers.clear()

        await self.mal_client.close()
        await self.anilist_client.close()
        await self.probe.close_async()

    async def _periodic_loop(self) -> None:
        tick = 0
        while True:
            await asyncio.sleep(60.0)
            tick += 1
            if tick * 60.0 >= self._refresh_interval_s:
                tick = 0
                await self.refresh()
            elif self._mal_entries:
                await self._rebuild_and_publish()

    async def _handle_slot_changed_event(self, _topic: str, payload: dict[str, Any]) -> None:
        pager = payload.get("pager")
        if isinstance(pager, dict) and isinstance(pager.get("slots"), list):
            self.bridge.set_pager_slots(list(pager["slots"]))
        else:
            self.bridge.set_pager_slots(self.daemon.slot_mutex.get_pager_state()["slots"])

    async def _handle_layout_cmd_event(self, _topic: str, payload: dict[str, Any]) -> None:
        if payload.get("widget_id") != self.WIDGET_ID:
            return
        mode = str(payload.get("mode", ""))
        if mode in ("mini_tucked", "compact"):
            self.bridge.set_compact_state(True)
        elif mode == "expanded":
            self.bridge.set_compact_state(False)

    async def refresh(self, force_probe: bool = False) -> list[dict[str, Any]]:
        """Run the 3-stage pipeline: MAL -> AniList idMal_in -> universal site probe."""
        self._is_refreshing = True
        self._notice_message = ""
        base_url = str(self.daemon.config.get("anime_site_base_url", DEFAULT_ANIME_SITE_URL) or "").strip()
        self.probe.set_base_url(base_url)

        try:
            self._mal_entries = await self.mal_client.fetch_animelist()
            if self._mal_entries:
                mal_ids = [e.mal_id for e in self._mal_entries]
                self._anilist_map = await self.anilist_client.fetch_by_mal_ids(mal_ids)

                if self.probe.base_url:
                    await self.probe.detect_site_profile(force_refresh=force_probe)

                probe_results = await asyncio.gather(
                    *(
                        self._resolve_entry_probe(entry, force_refresh=force_probe)
                        for entry in self._mal_entries
                    ),
                    return_exceptions=True,
                )
                self._probe_map = {}
                for entry, res in zip(self._mal_entries, probe_results):
                    if isinstance(res, StreamResolution):
                        self._probe_map[entry.mal_id] = res
            else:
                self._anilist_map = {}
                self._probe_map = {}
        finally:
            self._is_refreshing = False

        await self._rebuild_and_publish()
        return list(self._merged_items)

    async def _rebuild_and_publish(self) -> None:
        base_url = self.probe.base_url
        prof = self.probe.get_cached_site_profile()
        pref_langs = {
            e.mal_id: self.probe.get_preferred_lang(e.mal_id) for e in self._mal_entries
        }
        self._merged_items = merge_anime_entries(
            self._mal_entries,
            self._anilist_map,
            self._probe_map,
            base_url=base_url,
            now=self._clock(),
            preferred_langs=pref_langs,
            site_lang=prof.site_lang,
            site_mode=prof.site_mode,
            search_template=prof.search_template,
        )

        airing_today_count = sum(1 for item in self._merged_items if item["is_airing_today"])
        watching_count = sum(
            1 for item in self._merged_items if item["list_status"] == "watching"
        )
        setup_required = self.mal_client.status in ("SETUP_REQUIRED", "USERNAME_REQUIRED")
        status_message = self.mal_client.last_error or self._notice_message

        pager = self.daemon.slot_mutex.set_badge(self.WIDGET_ID, airing_today_count)

        self.bridge.apply_snapshot(
            setup_required=setup_required,
            account_status=self.mal_client.status,
            status_message=status_message,
            airing_today_count=airing_today_count,
            watching_count=watching_count,
            is_refreshing=self._is_refreshing,
            anime_items=self._merged_items,
            pager_slots=list(pager.get("slots", [])),
            read_only=self.mal_client.read_only,
        )

        await self.daemon.ipc_bus.push_state_update(
            self.WIDGET_ID,
            {
                "setup_required": setup_required,
                "read_only": self.mal_client.read_only,
                "account_status": self.mal_client.status,
                "airing_today_count": airing_today_count,
                "watching_count": watching_count,
                "items_count": len(self._merged_items),
            },
        )

    async def increment_episode(self, mal_id: int) -> dict[str, Any]:
        target: MalAnimeEntry | None = None
        for entry in self._mal_entries:
            if entry.mal_id == mal_id:
                target = entry
                break
        if target is None:
            return {"ok": False, "error": f"Unknown mal_id {mal_id}"}

        result = await self.mal_client.increment_episode(
            mal_id=target.mal_id,
            current_watched=target.num_episodes_watched,
            current_status=target.list_status,
            total_episodes=target.num_episodes,
        )
        if result.get("ok"):
            target.num_episodes_watched = int(result["num_episodes_watched"])
            target.list_status = str(result["status"])
            if result.get("read_only") and result.get("message"):
                self._notice_message = str(result["message"])
                self.bridge.toastRequested.emit("MAL Read-Only Mode", self._notice_message, 1)
            await self._rebuild_and_publish()
        return result

    async def set_preferred_language(self, mal_id: int, lang: str) -> dict[str, Any]:
        saved_lang = self.probe.set_preferred_lang(mal_id, lang)
        res = self._probe_map.get(mal_id)
        if res is not None:
            res.preferred_lang = saved_lang
            if saved_lang == "dub" and res.dub_available:
                res.launch_url = res.dub_url
            elif res.original_available:
                res.launch_url = res.original_url
            else:
                res.launch_url = res.dub_url if saved_lang == "dub" else res.original_url
        await self._rebuild_and_publish()
        return {
            "ok": True,
            "mal_id": mal_id,
            "preferred_lang": saved_lang,
            "launch_url": res.launch_url if res else "",
        }

    def open_url(self, url: str) -> bool:
        return launch_browser_url(url, runner=self._browser_launcher)

    async def _resolve_entry_probe(
        self,
        entry: MalAnimeEntry,
        *,
        force_refresh: bool = False,
    ) -> StreamResolution:
        al = self._anilist_map.get(entry.mal_id)
        candidates = resolve_stream_candidate_titles(entry, al)
        return await self.probe.resolve_anime(
            entry.mal_id,
            candidates[0],
            force_refresh=force_refresh,
            fallback_titles=candidates[1:],
        )

    async def watch_anime(self, mal_id: int, lang: str | None = None) -> dict[str, Any]:
        if lang is not None:
            await self.set_preferred_language(mal_id, lang)

        launch_url = ""
        for item in self._merged_items:
            if int(item["mal_id"]) == int(mal_id):
                launch_url = str(item.get("launch_url", ""))
                break

        if not launch_url:
            entry = next((e for e in self._mal_entries if e.mal_id == mal_id), None)
            if entry is not None:
                res = await self._resolve_entry_probe(entry)
                self._probe_map[entry.mal_id] = res
                launch_url = res.launch_url

        opened = self.open_url(launch_url) if launch_url else False
        return {"ok": opened, "mal_id": mal_id, "launch_url": launch_url}

    async def handle_action(self, action: str, args: dict[str, Any]) -> Any:
        if action == "refresh":
            items = await self.refresh(force_probe=bool(args.get("force_probe", True)))
            return {"ok": True, "count": len(items)}
        if action == "increment_episode":
            return await self.increment_episode(int(args["mal_id"]))
        if action == "set_lang":
            return await self.set_preferred_language(int(args["mal_id"]), str(args.get("lang", "original")))
        if action == "watch":
            return await self.watch_anime(int(args["mal_id"]), args.get("lang"))
        if action == "select_anime":
            self.bridge.set_selected_mal_id(int(args["mal_id"]))
            return {"ok": True, "mal_id": int(args["mal_id"])}
        if action == "set_mitosis":
            self.bridge.set_mitosis_state(bool(args.get("open", False)))
            return {"ok": True, "mitosis_open": self.bridge.mitosisOpen}
        if action == "set_compact":
            self.bridge.set_compact_state(bool(args.get("compact", False)))
            return {"ok": True, "is_compact": self.bridge.isCompact}
        if action == "select_day":
            self.bridge.selectDay(str(args.get("day", "today")))
            return {"ok": True, "selected_day": self.bridge.selectedDay}
        return await super().handle_action(action, args)
