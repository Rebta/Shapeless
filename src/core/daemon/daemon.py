"""CoreDaemon: Central runtime assembling all Phase 0 services and plugin discovery."""
from __future__ import annotations

import importlib
import json
import logging
import os
from pathlib import Path
from typing import Any

from core.daemon.audio_coordinator import AudioCoordinator
from core.daemon.ipc_bus import IpcBus
from core.daemon.keybinds import GlobalKeybindManager
from core.daemon.plugin_api import BaseWidgetService, WidgetPlugin
from core.daemon.scheduler import WidgetScheduler
from core.daemon.secrets_vault import SecretsVault
from core.daemon.slot_mutex import TopLeftSlotMutex
from core.daemon.spatial_manager import Rect, SpatialManager
from core.daemon.theme_watcher import ThemeTokens
from core.daemon.wallpaper_provider import WallpaperProvider
from core.daemon.window_tracker import KWinWindowTrackerBridge
from core.daemon.window_transparency import WindowTransparencyClassifier
from core.paths import AppPaths, load_design_tokens

logger = logging.getLogger(__name__)


class CoreDaemon:
    """Unified daemon facade passed to every Phase 1 & Phase 2 ``register_widget(daemon)``."""

    def __init__(
        self,
        socket_path: Path | None = None,
        config_path: Path | None = None,
    ) -> None:
        self.tokens: dict[str, Any] = load_design_tokens()
        self.config_path: Path = config_path or AppPaths.user_config_file()
        self.config: dict[str, Any] = self._load_config()

        self.ipc_bus = IpcBus(socket_path=socket_path)
        self.slot_mutex = TopLeftSlotMutex(ipc_bus=self.ipc_bus)
        self.spatial_manager = SpatialManager(ipc_bus=self.ipc_bus)
        self.scheduler = WidgetScheduler(ipc_bus=self.ipc_bus)
        self.keybinds = GlobalKeybindManager()
        self.secrets_vault = SecretsVault()
        self.audio_coordinator = AudioCoordinator(ipc_bus=self.ipc_bus)
        self.theme_tokens = ThemeTokens()
        self.wallpaper_provider = WallpaperProvider()
        self.window_tracker = KWinWindowTrackerBridge(self.handle_kwin_geometry_update)
        self.window_transparency = WindowTransparencyClassifier()
        self._apply_window_transparency_overrides()
        self._compositor_transparency_provider: Any = None

        self.plugins: dict[str, WidgetPlugin] = {}
        self.services: dict[str, BaseWidgetService] = {}
        self._window_entries: list[dict[str, Any]] = []
        self._desktop_entries: list[dict[str, Any]] = []
        self._settings_global_rect: dict[str, int] | None = None
        self._window_rects: list[Rect] = []
        self._fullscreen_rects: list[dict[str, Any]] = []
        self._fullscreen_active: bool = False
        self._active_app_class: str = ""

        self._wire_core_subscriptions()

    def _load_config(self) -> dict[str, Any]:
        if self.config_path.exists():
            try:
                return json.loads(self.config_path.read_text(encoding="utf-8"))
            except Exception:
                logger.warning("Failed to parse %s; using defaults", self.config_path)
        return {
            "schedules": {},
            "anime_site_base_url": "",
            "ai_companion": {},
        }

    def save_config_atomic(self, new_config: dict[str, Any]) -> None:
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.config_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(new_config, indent=2), encoding="utf-8")
        os.replace(tmp, self.config_path)
        self.config = new_config
        self._apply_window_transparency_overrides()

    def _apply_window_transparency_overrides(self) -> None:
        sb_cfg = self.config.get("osu_storyboard") if isinstance(self.config, dict) else None
        if not isinstance(sb_cfg, dict):
            sb_cfg = {}
        self.window_transparency.set_user_overrides(
            transparent_apps=sb_cfg.get("transparent_apps") if isinstance(sb_cfg.get("transparent_apps"), list) else None,
            opaque_apps=sb_cfg.get("opaque_apps") if isinstance(sb_cfg.get("opaque_apps"), list) else None,
        )

    def _wire_core_subscriptions(self) -> None:
        self.keybinds.load_defaults_from_tokens()

        async def _on_action(_topic: str, msg: dict[str, Any]) -> None:
            wid = msg.get("widget_id", "")
            svc = self.services.get(wid)
            if svc is not None:
                await svc.handle_action(str(msg.get("action", "")), msg.get("args") or {})

        async def _on_focus_dnd(_topic: str, payload: dict[str, Any]) -> None:
            self.slot_mutex.set_focus_dnd(bool(payload.get("active", False)))

        async def _on_spatial_expand(_topic: str, payload: dict[str, Any]) -> None:
            trigger = str(payload.get("trigger", ""))
            if trigger:
                await self.spatial_manager.notify_expand(trigger)

        async def _on_spatial_collapse(_topic: str, payload: dict[str, Any]) -> None:
            trigger = str(payload.get("trigger", ""))
            if trigger:
                await self.spatial_manager.notify_collapse(trigger)

        self.ipc_bus.subscribe("action", _on_action)
        self.ipc_bus.subscribe("focus_dnd", _on_focus_dnd)
        self.ipc_bus.subscribe("spatial_expand", _on_spatial_expand)
        self.ipc_bus.subscribe("spatial_collapse", _on_spatial_collapse)

        # Register core RPCs
        self.ipc_bus.register_rpc("slot_mutex", "activate", lambda p: self.slot_mutex.activate(p["widget_id"]))
        self.ipc_bus.register_rpc("slot_mutex", "cycle", lambda p: self.slot_mutex.cycle(int(p.get("delta", 1))))
        self.ipc_bus.register_rpc("slot_mutex", "pager_state", lambda _p: self.slot_mutex.get_pager_state())
        self.ipc_bus.register_rpc("spatial", "snapshot", lambda _p: self.spatial_manager.snapshot())

    def discover_plugins(self, external_packages_dir: Path | None = None) -> list[WidgetPlugin]:
        """Discover built-in widgets (src/widgets/w*, src/ai_companion/) AND external `.shapeless-widget` packages."""
        from core.packages.widget_manager import WidgetPackageManager

        discovered: list[WidgetPlugin] = []
        widgets_dir = AppPaths.SRC_DIR / "widgets"
        candidates: list[str] = []
        if widgets_dir.exists():
            for child in sorted(widgets_dir.iterdir()):
                if (
                    child.is_dir()
                    and child.name.startswith("w")
                    and child.name != "w00_setup_wizard"
                    and (child / "__init__.py").exists()
                ):
                    candidates.append(f"widgets.{child.name}")
        ai_dir = AppPaths.SRC_DIR / "ai_companion"
        if (ai_dir / "__init__.py").exists():
            candidates.append("ai_companion")

        for mod_name in candidates:
            try:
                mod = importlib.import_module(mod_name)
                reg_fn = getattr(mod, "register_widget", None)
                if callable(reg_fn):
                    plugin = reg_fn(self)
                    if isinstance(plugin, WidgetPlugin):
                        self.plugins[plugin.widget_id] = plugin
                        discovered.append(plugin)
            except Exception:
                logger.exception("Failed loading widget plugin module '%s'", mod_name)

        # External user-installed `.shapeless-widget` packages
        pkg_mgr = WidgetPackageManager(packages_root=external_packages_dir)
        for pkg in pkg_mgr.list_installed():
            try:
                plugin = pkg_mgr.load_plugin(pkg, self)
                self.plugins[plugin.widget_id] = plugin
                discovered.append(plugin)
            except Exception:
                logger.exception(
                    "Failed loading external widget package '%s'", pkg.manifest.package_id
                )

        # Ensure every plugin with a default_keybind (including external addons) is registered
        for plugin in self.plugins.values():
            if plugin.default_keybind and plugin.widget_id not in self.keybinds.shortcuts:
                self.keybinds.register_shortcut(
                    plugin.widget_id,
                    plugin.display_name,
                    plugin.default_keybind,
                )
        return discovered

    async def handle_kwin_geometry_update(
        self, rects: list[dict[str, Any]], is_fullscreen: bool, active_app_class: str = ""
    ) -> None:
        """Invoked by KWin Wayland tracker (org.smartwidgets.WindowTracker)."""
        external_entries: list[dict[str, Any]] = []
        desktop_entries: list[dict[str, Any]] = []
        settings_rect: dict[str, int] | None = None
        for r in rects:
            if not isinstance(r, dict) or not all(k in r for k in ("x", "y", "w", "h")):
                continue
            if bool(r.get("is_desktop")):
                desktop_entries.append(dict(r))
                continue
            if bool(r.get("self_window")):
                if bool(r.get("is_settings")):
                    settings_rect = {
                        "x": int(r["x"]),
                        "y": int(r["y"]),
                        "w": int(r["w"]),
                        "h": int(r["h"]),
                    }
                continue
            external_entries.append(dict(r))

        compositor_map: dict[str, dict[str, Any]] = {}
        provider = self._compositor_transparency_provider
        if callable(provider):
            try:
                raw_map = provider()
                if isinstance(raw_map, dict):
                    compositor_map = raw_map
            except Exception:
                compositor_map = {}

        external_entries = self.window_transparency.annotate_entries(
            external_entries, compositor_map=compositor_map
        )

        self._window_entries = external_entries
        self._desktop_entries = desktop_entries
        self._settings_global_rect = settings_rect
        self._window_rects = [
            Rect(int(r["x"]), int(r["y"]), int(r["w"]), int(r["h"]))
            for r in external_entries
        ]
        self._fullscreen_rects = [
            dict(r)
            for r in external_entries
            if bool(r.get("fullscreen"))
        ]
        prev_fs = self._fullscreen_active
        self._fullscreen_active = bool(is_fullscreen)
        self._active_app_class = active_app_class

        is_osu_fs = self._fullscreen_active and ("osu" in active_app_class.lower())
        self.audio_coordinator.set_osu_fullscreen(is_osu_fs)

        if prev_fs != self._fullscreen_active:
            logger.info(
                "Fullscreen state changed: %s (app=%s, osu=%s, fs_rects=%d)",
                self._fullscreen_active,
                active_app_class,
                is_osu_fs,
                len(self._fullscreen_rects),
            )
            await self.ipc_bus.publish(
                "fullscreen_changed",
                {
                    "is_fullscreen": self._fullscreen_active,
                    "app_class": active_app_class,
                    "is_osu": is_osu_fs,
                    "fullscreen_rects": list(self._fullscreen_rects),
                },
            )

        await self.ipc_bus.publish(
            "kwin_windows_updated",
            {
                "window_count": len(self._window_rects),
                "is_fullscreen": self._fullscreen_active,
                "app_class": active_app_class,
                "fullscreen_rects": list(self._fullscreen_rects),
                "settings_rect": settings_rect,
            },
        )

    async def start(self) -> None:
        AppPaths.ensure_user_dirs()
        await self.ipc_bus.start()
        self.theme_tokens.refresh(self.wallpaper_provider.wallpaper_path)
        self.theme_tokens.start_watching()
        if isinstance(self.config.get("schedules"), dict):
            self.scheduler.load_from_config(self.config["schedules"])
        await self.scheduler.start()
        await self.keybinds.start()
        await self.window_tracker.start()

        for plugin in self.plugins.values():
            try:
                svc = await plugin.create_service(self)
                self.services[plugin.widget_id] = svc
                await svc.start()
            except Exception:
                logger.exception("Failed starting service for widget '%s'", plugin.widget_id)

    async def stop(self) -> None:
        for wid, svc in list(self.services.items()):
            try:
                await svc.stop()
            except Exception:
                logger.exception("Error stopping service '%s'", wid)
        self.services.clear()
        await self.window_tracker.stop()
        await self.keybinds.stop()
        await self.scheduler.stop()
        await self.wallpaper_provider.close()
        await self.ipc_bus.stop()

