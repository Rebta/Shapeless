"""Event-driven D-Bus receiver for the KDE Plasma 6 KWin Window Tracker script.

Exposes ``org.smartwidgets.WindowTracker`` at ``/WindowTracker`` on the session D-Bus
so ``src/core/kwin_tracker/main.js`` can push visible window rects and fullscreen state
directly into ``CoreDaemon.handle_kwin_geometry_update`` with zero polling overhead.
"""

import asyncio
import json
import logging
import os
import shutil
import subprocess
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, Optional

from core.paths import AppPaths

logger = logging.getLogger(__name__)

DBUS_SERVICE_NAME = "org.smartwidgets.WindowTracker"
DBUS_OBJECT_PATH = "/WindowTracker"
DBUS_INTERFACE_NAME = "org.smartwidgets.WindowTracker"
KWIN_SCRIPT_PLUGIN_ID = "smart-widgets-window-tracker"

GeometryCallback = Callable[[list[dict[str, int]], bool, str], Awaitable[None]]


def _install_or_sync_kwin_script() -> Optional[Path]:
    """Keep ``~/.local/share/kwin/scripts/smart-widgets-window-tracker`` synced with repo."""
    src_js = AppPaths.SRC_DIR / "core" / "kwin_tracker" / "main.js"
    src_meta = AppPaths.SRC_DIR / "core" / "kwin_tracker" / "metadata.json"
    if not src_js.is_file() or not src_meta.is_file():
        return None
    dest_root = Path.home() / ".local" / "share" / "kwin" / "scripts" / KWIN_SCRIPT_PLUGIN_ID
    dest_code = dest_root / "contents" / "code"
    try:
        dest_code.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src_js, dest_code / "main.js")
        shutil.copyfile(src_meta, dest_root / "metadata.json")
        # Remove any stale legacy top-level main.js copy
        stale_top = dest_root / "main.js"
        if stale_top.is_file():
            stale_top.unlink(missing_ok=True)
        return dest_code / "main.js"
    except OSError:
        logger.debug("Could not sync KWin tracker script into %s", dest_root, exc_info=True)
        return None


def _ensure_kwin_script_loaded() -> None:
    """Best-effort enable & load the KWin window tracker script on KDE Plasma 6."""
    script_path = _install_or_sync_kwin_script()
    if script_path is None:
        return
    kwrite = shutil.which("kwriteconfig6")
    if kwrite:
        try:
            subprocess.run(
                [
                    kwrite,
                    "--file",
                    "kwinrc",
                    "--group",
                    "Plugins",
                    "--key",
                    f"{KWIN_SCRIPT_PLUGIN_ID}Enabled",
                    "true",
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=2.0,
                check=False,
            )
        except Exception:
            pass

    qdbus = shutil.which("qdbus6") or shutil.which("qdbus")
    if not qdbus:
        return
    try:
        loaded = subprocess.run(
            [qdbus, "org.kde.KWin", "/Scripting", "isScriptLoaded", KWIN_SCRIPT_PLUGIN_ID],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
        if loaded.returncode == 0 and loaded.stdout.strip().lower() == "true":
            subprocess.run(
                [qdbus, "org.kde.KWin", "/Scripting", "unloadScript", KWIN_SCRIPT_PLUGIN_ID],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=2.0,
                check=False,
            )
        load_res = subprocess.run(
            [
                qdbus,
                "org.kde.KWin",
                "/Scripting",
                "loadScript",
                str(script_path),
                KWIN_SCRIPT_PLUGIN_ID,
            ],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
        script_id = load_res.stdout.strip()
        if load_res.returncode == 0 and script_id.isdigit():
            subprocess.run(
                [qdbus, "org.kde.KWin", f"/Scripting/Script{script_id}", "run"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=2.0,
                check=False,
            )
            logger.info("Loaded KDE KWin window/fullscreen tracker script (id=%s)", script_id)
    except Exception:
        logger.debug("Could not auto-load KWin script via qdbus", exc_info=True)


class KWinWindowTrackerBridge:
    """Async session D-Bus server receiving KWin window & fullscreen updates."""

    def __init__(self, on_update: GeometryCallback) -> None:
        self._on_update = on_update
        self._fast_settings_cb: Callable[[dict[str, Any]], None] | None = None
        self._bus: Any = None
        self._running: bool = False

    def set_fast_settings_callback(self, cb: Callable[[dict[str, Any]], None] | None) -> None:
        """Register a 0-hop synchronous callback fired immediately when Settings Hub moves."""
        self._fast_settings_cb = cb

    @property
    def is_running(self) -> bool:
        return self._running

    async def start(self) -> None:
        if self._running:
            return
        if os.environ.get("QT_QPA_PLATFORM", "").lower() in ("offscreen", "minimal"):
            return
        if not os.environ.get("DBUS_SESSION_BUS_ADDRESS"):
            return

        try:
            from dbus_next import NameFlag, RequestNameReply  # type: ignore[import-not-found]
            from dbus_next.aio import MessageBus  # type: ignore[import-not-found]
            from dbus_next.service import ServiceInterface, method  # type: ignore[import-not-found]

            callback = self._on_update
            bridge_self = self

            class _TrackerInterface(ServiceInterface):
                def __init__(self) -> None:
                    super().__init__(DBUS_INTERFACE_NAME)

                @method()
                def UpdateGeometry(self, rects_json: "s", is_fullscreen: "b", active_class: "s"):  # noqa: N802, F821
                    try:
                        parsed = json.loads(rects_json) if rects_json else []
                        rects = (
                            [r for r in parsed if isinstance(r, dict)]
                            if isinstance(parsed, list)
                            else []
                        )
                    except Exception:
                        rects = []
                    fast_cb = bridge_self._fast_settings_cb
                    if fast_cb is not None:
                        for r in rects:
                            if bool(r.get("self_window")) and bool(r.get("is_settings")):
                                try:
                                    fast_cb(r)
                                except Exception:
                                    logger.debug("Fast settings move callback failed", exc_info=True)
                                break
                    asyncio.ensure_future(
                        callback(rects, bool(is_fullscreen), str(active_class or ""))
                    )

            bus = await MessageBus().connect()
            iface = _TrackerInterface()
            bus.export(DBUS_OBJECT_PATH, iface)
            reply = await bus.request_name(
                DBUS_SERVICE_NAME,
                NameFlag.ALLOW_REPLACEMENT | NameFlag.REPLACE_EXISTING,
            )
            self._bus = bus
            self._running = True
            if reply not in (RequestNameReply.PRIMARY_OWNER, RequestNameReply.ALREADY_OWNER):
                logger.warning(
                    "KWin WindowTracker D-Bus name %s returned %s (another instance may be holding it)",
                    DBUS_SERVICE_NAME,
                    reply,
                )
            else:
                logger.info("KWin WindowTracker D-Bus service active on %s", DBUS_SERVICE_NAME)
            await asyncio.to_thread(_ensure_kwin_script_loaded)
        except Exception:
            logger.warning(
                "Could not register %s on session D-Bus; continuing without KWin fullscreen hook",
                DBUS_SERVICE_NAME,
                exc_info=True,
            )
            await self.stop()

    async def stop(self) -> None:
        self._running = False
        bus = self._bus
        self._bus = None
        if bus is not None:
            try:
                bus.disconnect()
            except Exception:
                pass
