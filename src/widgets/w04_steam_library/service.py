"""Widget 04 (Steam Library & Dual-Mitosis Releases) service & PySide6 QObject bridge."""
from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import Property, QObject, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices

from core.daemon.plugin_api import BaseWidgetService
from widgets.w04_steam_library.steam_local import SteamLocalLibrary
from widgets.w04_steam_library.steam_store import HttpGetFn, SteamStoreClient

if TYPE_CHECKING:
    from core.daemon.daemon import CoreDaemon

logger = logging.getLogger(__name__)

SPATIAL_TRIGGER = "04_steam_releases:dual_down"
AUDIO_DUCK_SOURCE = "steam_trailer"
AUDIO_DUCK_GAIN = 0.20


class SteamService(QObject):
    """PySide6 QObject bridge exposed to ``SteamWidget.qml`` as ``SteamService``."""

    gamesChanged = Signal()
    releasesChanged = Signal()
    selectedReleaseChanged = Signal()
    newsChanged = Signal()
    mitosisChanged = Signal()
    audioChanged = Signal()
    compactChanged = Signal()
    stateChanged = Signal()
    pagerChanged = Signal()

    def __init__(self, owner: "SteamWidgetService", parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._owner = owner
        self._recent_games: list[dict[str, Any]] = []
        self._installed_games: list[dict[str, Any]] = []
        self._releases: list[dict[str, Any]] = []
        self._selected_release: dict[str, Any] = {}
        self._news_items: list[dict[str, Any]] = []
        self._mitosis_open: bool = False
        self._trailer_muted: bool = True
        self._trailer_playing: bool = False
        self._is_compact: bool = False
        self._is_offline: bool = False
        self._is_loading: bool = False
        self._status_message: str = ""
        self._active_w2_tab: str = "all"
        self._pager_slots: list[dict[str, Any]] = []

    def _schedule(self, coro: Any) -> None:
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(coro)
        except RuntimeError:
            if asyncio.iscoroutine(coro):
                coro.close()

    @Property("QVariantList", notify=gamesChanged)
    def recentGames(self) -> list[dict[str, Any]]:  # noqa: N802
        return list(self._recent_games)

    @Property("QVariantList", notify=gamesChanged)
    def installedGames(self) -> list[dict[str, Any]]:  # noqa: N802
        return list(self._installed_games)

    @Property(int, notify=gamesChanged)
    def installedCount(self) -> int:  # noqa: N802
        return len(self._installed_games)

    @Property("QVariantList", notify=releasesChanged)
    def featuredReleases(self) -> list[dict[str, Any]]:  # noqa: N802
        if self._active_w2_tab == "wishlist":
            return [r for r in self._releases if r.get("is_wishlisted")]
        if self._active_w2_tab == "new_releases":
            return [r for r in self._releases if r.get("is_new_release")]
        if self._active_w2_tab == "upcoming":
            return [r for r in self._releases if r.get("is_upcoming")]
        return list(self._releases)

    @Property("QVariantMap", notify=selectedReleaseChanged)
    def selectedRelease(self) -> dict[str, Any]:  # noqa: N802
        return dict(self._selected_release)

    @Property(str, notify=selectedReleaseChanged)
    def trailerUrl(self) -> str:  # noqa: N802
        return str(
            self._selected_release.get("trailer_url")
            or self._selected_release.get("trailer_hls_url")
            or ""
        )

    @Property(str, notify=selectedReleaseChanged)
    def trailerThumbnail(self) -> str:  # noqa: N802
        return str(
            self._selected_release.get("trailer_thumbnail")
            or self._selected_release.get("header_image")
            or ""
        )

    @Property("QVariantList", notify=selectedReleaseChanged)
    def releaseTags(self) -> list[str]:  # noqa: N802
        tags = self._selected_release.get("tags")
        return list(tags) if isinstance(tags, list) else []

    @Property("QVariantList", notify=newsChanged)
    def newsItems(self) -> list[dict[str, Any]]:  # noqa: N802
        return list(self._news_items)

    @Property(bool, notify=mitosisChanged)
    def mitosisOpen(self) -> bool:  # noqa: N802
        return self._mitosis_open

    @Property(bool, notify=audioChanged)
    def trailerMuted(self) -> bool:  # noqa: N802
        return self._trailer_muted

    @Property(bool, notify=audioChanged)
    def trailerPlaying(self) -> bool:  # noqa: N802
        return self._trailer_playing

    @Property(bool, notify=compactChanged)
    def isCompact(self) -> bool:  # noqa: N802
        return self._is_compact

    @Property(bool, notify=stateChanged)
    def isOffline(self) -> bool:  # noqa: N802
        return self._is_offline

    @Property(bool, notify=stateChanged)
    def isLoading(self) -> bool:  # noqa: N802
        return self._is_loading

    @Property(str, notify=stateChanged)
    def statusMessage(self) -> str:  # noqa: N802
        return self._status_message

    @Property(str, notify=releasesChanged)
    def activeW2Tab(self) -> str:  # noqa: N802
        return self._active_w2_tab

    @Property("QVariantList", notify=pagerChanged)
    def pagerSlots(self) -> list[dict[str, Any]]:  # noqa: N802
        return list(self._pager_slots)

    def apply_games(
        self, recent: list[dict[str, Any]], installed: list[dict[str, Any]]
    ) -> None:
        self._recent_games = recent
        self._installed_games = installed
        self.gamesChanged.emit()

    def apply_releases(self, releases: list[dict[str, Any]], offline: bool) -> None:
        self._releases = releases
        self._is_offline = offline
        if not self._selected_release and releases:
            self._selected_release = dict(releases[0])
            self.selectedReleaseChanged.emit()
        elif self._selected_release:
            sel_id = str(self._selected_release.get("appid") or "")
            for r in releases:
                if str(r.get("appid") or "") == sel_id:
                    merged = {**self._selected_release, **r}
                    if not r.get("trailer_url") and self._selected_release.get("trailer_url"):
                        merged["trailer_url"] = self._selected_release["trailer_url"]
                    if not r.get("tags") and self._selected_release.get("tags"):
                        merged["tags"] = self._selected_release["tags"]
                    self._selected_release = merged
                    self.selectedReleaseChanged.emit()
                    break
        self.releasesChanged.emit()
        self.stateChanged.emit()

    def apply_selected_release(self, detail: dict[str, Any], news: list[dict[str, Any]]) -> None:
        self._selected_release = dict(detail)
        self._news_items = list(news)
        self.selectedReleaseChanged.emit()
        self.newsChanged.emit()

    def set_pager_slots(self, slots: list[dict[str, Any]]) -> None:
        self._pager_slots = list(slots)
        self.pagerChanged.emit()

    def set_loading(self, loading: bool, message: str = "") -> None:
        self._is_loading = loading
        self._status_message = message
        self.stateChanged.emit()

    def set_compact_state(self, compact: bool) -> None:
        norm = bool(compact)
        if self._is_compact != norm:
            self._is_compact = norm
            if norm and self._mitosis_open:
                self._mitosis_open = False
                self._trailer_playing = False
                self.mitosisChanged.emit()
                self.audioChanged.emit()
                self._schedule(self._owner.set_mitosis_open(False))
            self.compactChanged.emit()

    def update_mitosis_flag(self, open_state: bool) -> None:
        norm = bool(open_state)
        if self._mitosis_open != norm:
            self._mitosis_open = norm
            if not norm and self._trailer_playing:
                self._trailer_playing = False
                self.audioChanged.emit()
            self.mitosisChanged.emit()

    def update_trailer_muted_flag(self, muted: bool) -> None:
        norm = bool(muted)
        if self._trailer_muted != norm:
            self._trailer_muted = norm
            self.audioChanged.emit()

    @Slot(str)
    def launchGame(self, appid: str) -> None:  # noqa: N802
        self._owner.local_library.launch_game(appid)

    @Slot(str)
    def openWorkshop(self, appid: str) -> None:  # noqa: N802
        self._owner.local_library.open_workshop(appid)

    @Slot(str)
    def openStorePage(self, appid: str) -> None:  # noqa: N802
        self._owner.local_library.open_store_page(appid)

    @Slot(str)
    def openExternalUrl(self, url: str) -> None:  # noqa: N802
        if url:
            QDesktopServices.openUrl(QUrl(url))

    @Slot()
    def toggleMitosis(self) -> None:  # noqa: N802
        self.setMitosisOpen(not self._mitosis_open)

    @Slot(bool)
    def setMitosisOpen(self, openState: bool) -> None:  # noqa: N802
        target = bool(openState)
        if target and self._is_compact:
            self._is_compact = False
            self.compactChanged.emit()
        self.update_mitosis_flag(target)
        self._schedule(self._owner.set_mitosis_open(target))

    @Slot(str)
    def selectRelease(self, appid: str) -> None:  # noqa: N802
        clean = str(appid).strip()
        for rel in self._releases:
            if str(rel.get("appid") or "") == clean:
                self._selected_release = dict(rel)
                self.selectedReleaseChanged.emit()
                break
        self._schedule(self._owner.select_release(clean))

    @Slot()
    def toggleTrailerMute(self) -> None:  # noqa: N802
        self.setTrailerMuted(not self._trailer_muted)

    @Slot(bool)
    def setTrailerMuted(self, muted: bool) -> None:  # noqa: N802
        target = bool(muted)
        self.update_trailer_muted_flag(target)
        self._schedule(self._owner.set_trailer_muted(target))

    @Slot()
    def toggleTrailerPlay(self) -> None:  # noqa: N802
        self._trailer_playing = not self._trailer_playing
        self.audioChanged.emit()

    @Slot(str)
    def setW2Tab(self, tab: str) -> None:  # noqa: N802
        norm = tab if tab in ("all", "new_releases", "upcoming", "wishlist") else "all"
        if self._active_w2_tab != norm:
            self._active_w2_tab = norm
            self.releasesChanged.emit()

    @Slot(str)
    def toggleWishlist(self, appid: str) -> None:  # noqa: N802
        self._schedule(self._owner.toggle_wishlist(appid))

    @Slot(bool)
    def setCompact(self, compact: bool) -> None:  # noqa: N802
        self.set_compact_state(bool(compact))

    @Slot()
    def refresh(self) -> None:
        self._schedule(self._owner.refresh_all(force_store=True))

    @Slot(str)
    def selectSlot(self, widgetId: str) -> None:  # noqa: N802
        self._schedule(self._owner.daemon.slot_mutex.activate(widgetId, reason="manual"))

    @Slot(int)
    def cycleSlot(self, delta: int) -> None:  # noqa: N802
        self._schedule(self._owner.daemon.slot_mutex.cycle(int(delta)))


class SteamWidgetService(BaseWidgetService):
    """Widget 04 service managing local VDF/ACF reads, Store API cache, mitosis & audio ducking."""

    WIDGET_ID = "04_steam_releases"

    def __init__(
        self,
        daemon: "CoreDaemon",
        steam_root: Path | str | None = None,
        cache_db_path: Path | str | None = None,
        http_get: HttpGetFn | None = None,
        launcher: Callable[[list[str]], Any] | None = None,
        local_library: SteamLocalLibrary | None = None,
        store_client: SteamStoreClient | None = None,
        watch_interval_s: float = 5.0,
    ) -> None:
        super().__init__(self.WIDGET_ID, daemon)
        self.local_library = local_library or SteamLocalLibrary(
            steam_root=steam_root, launcher=launcher
        )
        self.store_client = store_client or SteamStoreClient(
            cache_db_path=cache_db_path, http_get=http_get
        )
        self._watch_interval_s = watch_interval_s
        self.bridge = SteamService(self)

        self._wishlist_appids: list[str] = self._load_configured_wishlist()
        self._mitosis_open: bool = False
        self._trailer_muted: bool = True
        self._unsubscribers: list[Callable[[], None]] = []
        self._watch_task: asyncio.Task[None] | None = None
        self._last_mtimes: dict[Path, float] = {}

    def _load_configured_wishlist(self) -> list[str]:
        steam_cfg = self.daemon.config.get("steam")
        if isinstance(steam_cfg, dict) and isinstance(steam_cfg.get("wishlist_appids"), list):
            return [str(x).strip() for x in steam_cfg["wishlist_appids"] if str(x).strip().isdigit()]
        return []

    def get_qml_context_objects(self) -> dict[str, Any]:
        return {"SteamService": self.bridge}

    async def start(self) -> None:
        self._unsubscribers.append(
            self.daemon.ipc_bus.subscribe("slot_changed", self._handle_slot_changed)
        )
        self._unsubscribers.append(
            self.daemon.ipc_bus.subscribe("layout_cmd", self._handle_layout_cmd)
        )
        self.bridge.set_pager_slots(self.daemon.slot_mutex.get_pager_state().get("slots", []))

        await self.refresh_local()
        await self.refresh_store(force=False)
        self._last_mtimes = self._collect_mtimes()
        self._watch_task = asyncio.create_task(self._watch_local_loop())

    async def stop(self) -> None:
        if self._watch_task is not None:
            self._watch_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._watch_task
            self._watch_task = None

        for unsub in self._unsubscribers:
            with contextlib.suppress(Exception):
                unsub()
        self._unsubscribers.clear()

        if not self._trailer_muted:
            await self.set_trailer_muted(True)
        if self._mitosis_open:
            await self.set_mitosis_open(False)

        await self.store_client.close()

    def _collect_mtimes(self) -> dict[Path, float]:
        mtimes: dict[Path, float] = {}
        for p in self.local_library.get_watch_paths():
            with contextlib.suppress(OSError):
                mtimes[p] = p.stat().st_mtime
        return mtimes

    async def _watch_local_loop(self) -> None:
        while True:
            await asyncio.sleep(self._watch_interval_s)
            current = self._collect_mtimes()
            if current != self._last_mtimes:
                self._last_mtimes = current
                await self.refresh_local()

    async def _handle_slot_changed(self, _topic: str, payload: dict[str, Any]) -> None:
        pager = payload.get("pager")
        if isinstance(pager, dict) and isinstance(pager.get("slots"), list):
            self.bridge.set_pager_slots(list(pager["slots"]))
        else:
            self.bridge.set_pager_slots(self.daemon.slot_mutex.get_pager_state().get("slots", []))

    async def _handle_layout_cmd(self, _topic: str, payload: dict[str, Any]) -> None:
        if payload.get("widget_id") != self.WIDGET_ID:
            return
        mode = str(payload.get("mode", ""))
        if mode in ("mini_tucked", "compact"):
            self.bridge.set_compact_state(True)
            if self._mitosis_open:
                await self.set_mitosis_open(False)
        elif mode == "expanded":
            self.bridge.set_compact_state(False)

    async def refresh_local(self) -> list[dict[str, Any]]:
        """Reload local VDF/ACF library snapshot and push to QML + IPC."""
        now = time.time()
        snapshot = await asyncio.to_thread(self.local_library.load_snapshot)
        installed_dicts = [g.to_dict(now=now) for g in snapshot.games]
        recent_dicts = installed_dicts[:3]
        self.bridge.apply_games(recent=recent_dicts, installed=installed_dicts)

        await self.daemon.ipc_bus.push_state_update(
            self.WIDGET_ID,
            {
                "installed_count": len(installed_dicts),
                "recent_games": recent_dicts,
                "mitosis_open": self._mitosis_open,
            },
        )
        return recent_dicts

    async def refresh_store(self, force: bool = False) -> list[dict[str, Any]]:
        """Fetch featured/upcoming/wishlist releases from Store API (with 6h cache)."""
        self.bridge.set_loading(True, "Syncing Steam Store...")
        try:
            releases, offline = await self.store_client.fetch_wishlist_and_releases(
                wishlist_appids=self._wishlist_appids,
                force_refresh=force,
            )
            self.bridge.apply_releases(releases, offline=offline)
            if releases and not self.bridge.selectedRelease.get("trailer_url"):
                first_id = str(releases[0].get("appid") or "")
                if first_id:
                    await self.select_release(first_id)
            msg = "Offline cache" if offline else ""
            self.bridge.set_loading(False, msg)
            return releases
        except Exception as exc:
            logger.debug("Store refresh failed: %s", exc)
            self.bridge.set_loading(False, "Store unavailable")
            return []

    async def refresh_all(self, force_store: bool = False) -> None:
        await self.refresh_local()
        await self.refresh_store(force=force_store)

    async def select_release(self, appid: str | int) -> dict[str, Any]:
        """Load full appdetails (trailer, tags) and RSS news for W3 preview."""
        clean = str(appid).strip()
        if not clean:
            return {}
        detail, news = await asyncio.gather(
            self.store_client.fetch_app_details(clean),
            self.store_client.fetch_app_news(clean, limit=3),
        )
        detail["is_wishlisted"] = clean in self._wishlist_appids
        self.bridge.apply_selected_release(detail, news)
        return detail

    async def toggle_wishlist(self, appid: str | int) -> bool:
        clean = str(appid).strip()
        if not clean.isdigit():
            return False
        if clean in self._wishlist_appids:
            self._wishlist_appids.remove(clean)
            wishlisted = False
        else:
            self._wishlist_appids.append(clean)
            wishlisted = True

        # Persist into daemon config if steam section exists or create cleanly
        cfg = dict(self.daemon.config)
        steam_cfg = dict(cfg.get("steam") or {})
        steam_cfg["wishlist_appids"] = list(self._wishlist_appids)
        cfg["steam"] = steam_cfg
        self.daemon.config = cfg

        # Update current release list & selected release flags
        updated = []
        for r in self.bridge._releases:
            item = dict(r)
            if str(item.get("appid")) == clean:
                item["is_wishlisted"] = wishlisted
            updated.append(item)
        self.bridge.apply_releases(updated, offline=self.bridge.isOffline)
        if str(self.bridge.selectedRelease.get("appid")) == clean:
            sel = dict(self.bridge.selectedRelease)
            sel["is_wishlisted"] = wishlisted
            self.bridge.apply_selected_release(sel, self.bridge.newsItems)
        return wishlisted

    async def set_mitosis_open(self, open_state: bool) -> bool:
        """Open or close Dual-Down Mitosis (W2+W3) and notify SpatialManager via IPC."""
        target = bool(open_state)
        prev = self._mitosis_open
        self._mitosis_open = target
        self.bridge.update_mitosis_flag(target)

        if target and not prev:
            await self.daemon.ipc_bus.publish(
                "spatial_expand", {"trigger": SPATIAL_TRIGGER}
            )
        elif not target and prev:
            if not self._trailer_muted:
                await self.set_trailer_muted(True)
            await self.daemon.ipc_bus.publish(
                "spatial_collapse", {"trigger": SPATIAL_TRIGGER}
            )
        return self._mitosis_open

    async def set_trailer_muted(self, muted: bool) -> bool:
        """Mute/unmute W3 trailer preview and duck/release audio_coordinator."""
        target = bool(muted)
        self._trailer_muted = target
        self.bridge.update_trailer_muted_flag(target)

        if not target:
            await self.daemon.audio_coordinator.request_duck(
                AUDIO_DUCK_SOURCE, AUDIO_DUCK_GAIN
            )
        else:
            await self.daemon.audio_coordinator.release_duck(AUDIO_DUCK_SOURCE)
        return self._trailer_muted

    async def handle_action(self, action: str, args: dict[str, Any]) -> Any:
        if action == "launch":
            ok = self.local_library.launch_game(str(args.get("appid", "")))
            return {"ok": ok}
        if action == "workshop":
            ok = self.local_library.open_workshop(str(args.get("appid", "")))
            return {"ok": ok}
        if action == "store":
            ok = self.local_library.open_store_page(str(args.get("appid", "")))
            return {"ok": ok}
        if action == "open_mitosis":
            state = await self.set_mitosis_open(True)
            return {"ok": True, "mitosis_open": state}
        if action == "close_mitosis":
            state = await self.set_mitosis_open(False)
            return {"ok": True, "mitosis_open": state}
        if action == "toggle_mitosis":
            state = await self.set_mitosis_open(not self._mitosis_open)
            return {"ok": True, "mitosis_open": state}
        if action == "select_release":
            detail = await self.select_release(str(args.get("appid", "")))
            return {"ok": bool(detail), "release": detail}
        if action == "unmute_trailer":
            muted = await self.set_trailer_muted(False)
            return {"ok": True, "muted": muted}
        if action == "mute_trailer":
            muted = await self.set_trailer_muted(True)
            return {"ok": True, "muted": muted}
        if action == "refresh":
            await self.refresh_all(force_store=bool(args.get("force", True)))
            return {"ok": True}
        return await super().handle_action(action, args)
