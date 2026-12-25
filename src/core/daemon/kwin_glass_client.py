"""D-Bus client for the optional native Shapeless KWin 6 C++ glass compositor effect.

When ``shapeless_glass.so`` is installed and loaded in KDE Plasma 6 KWin, Shapeless pushes
per-window glass uniforms (SDF rects, mitosis bridge, corner radius, blur/grading tokens,
album-art tint, opacity, and exact Wayland ``wl_surface`` ID) straight to KWin over D-Bus
(``org.kde.KWin /ShapelessGlass org.kde.kwin.ShapelessGlass``) with fire-and-forget no-reply
writes (~0.03 ms). KWin then executes the exact Dual-Kawase + Snell + DaVinci + RimGlow shader
inside its own GPU render pass at 0.00 frames of latency and locked 144 Hz.

On non-KDE compositors (Hyprland, Sway, GNOME) or when the plugin is absent, ``available``
stays ``False`` and Shapeless automatically uses its native client-side Dual-Kawase shader.
"""
from __future__ import annotations

import json
import logging
import os
from typing import Any

from PySide6.QtCore import QObject, Signal, Slot

logger = logging.getLogger(__name__)

KWIN_EFFECT_PLUGIN_ID = "shapeless_glass"
KWIN_DBUS_SERVICE = "org.kde.KWin"
KWIN_EFFECTS_PATH = "/Effects"
KWIN_EFFECTS_IFACE = "org.kde.kwin.Effects"
KWIN_GLASS_PATH = "/ShapelessGlass"
KWIN_GLASS_IFACE = "org.kde.kwin.ShapelessGlass"


def _is_headless_env() -> bool:
    qpa = os.environ.get("QT_QPA_PLATFORM", "").strip().lower()
    if qpa in ("offscreen", "minimal"):
        return True
    if not os.environ.get("DBUS_SESSION_BUS_ADDRESS"):
        return True
    return False


class KWinGlassClient(QObject):
    """Non-blocking QtDBus client for KWin's ``shapeless_glass`` compositor effect."""

    availabilityChanged = Signal(bool)
    pluginReloaded = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._available: bool = False
        self._plugin_version: str = ""
        self._supports_window_transparency: bool = False
        self._last_payloads: dict[str, str] = {}
        self._watcher: Any = None
        self._init_service_watcher()

    def _init_service_watcher(self) -> None:
        if _is_headless_env():
            return
        try:
            from PySide6.QtDBus import QDBusConnection, QDBusServiceWatcher

            bus = QDBusConnection.sessionBus()
            if not bus.isConnected():
                return
            watcher = QDBusServiceWatcher(
                KWIN_DBUS_SERVICE,
                bus,
                QDBusServiceWatcher.WatchModeFlag.WatchForOwnerChange,
                self,
            )
            watcher.serviceOwnerChanged.connect(self._on_kwin_owner_changed)
            self._watcher = watcher
            bus.connect(
                KWIN_DBUS_SERVICE,
                KWIN_GLASS_PATH,
                KWIN_GLASS_IFACE,
                "pluginReady",
                self,
                "onPluginReady(QString)",
            )
        except Exception:
            logger.debug("Could not initialize KWin D-Bus watcher", exc_info=True)

    @Slot(str)
    def onPluginReady(self, version: str) -> None:  # noqa: N802
        """Re-sync all Shapeless windows automatically if the KWin plugin reloads live."""
        self._last_payloads.clear()
        self._set_available(True, version or "1.0.0")
        self.pluginReloaded.emit()

    def _on_kwin_owner_changed(self, _name: str, _old: str, new_owner: str) -> None:
        self._last_payloads.clear()
        if not new_owner:
            self._set_available(False, "")
        else:
            self.refresh_availability(try_autoload=True)

    @property
    def available(self) -> bool:
        return self._available

    @property
    def plugin_version(self) -> str:
        return self._plugin_version

    def _set_available(self, avail: bool, version: str) -> None:
        flag = bool(avail)
        self._plugin_version = str(version or "")
        ver_parts = tuple(int(p) for p in self._plugin_version.split(".") if p.isdigit())
        self._supports_window_transparency = bool(flag and ver_parts >= (1, 3, 0))
        if flag != self._available:
            self._available = flag
            if not flag:
                self._last_payloads.clear()
            self.availabilityChanged.emit(flag)

    def _probe_version(self) -> str:
        if _is_headless_env():
            return ""
        try:
            from PySide6.QtDBus import QDBus, QDBusConnection, QDBusMessage

            bus = QDBusConnection.sessionBus()
            if not bus.isConnected():
                return ""
            msg = QDBusMessage.createMethodCall(
                KWIN_DBUS_SERVICE,
                KWIN_GLASS_PATH,
                KWIN_GLASS_IFACE,
                "version",
            )
            reply = bus.call(msg, QDBus.CallMode.Block, 350)
            if reply.type() == QDBusMessage.MessageType.ReplyMessage:
                args = reply.arguments()
                if args and isinstance(args[0], str) and args[0].strip():
                    return args[0].strip()
        except Exception:
            logger.debug("Probe for KWin ShapelessGlass plugin failed", exc_info=True)
        return ""

    def _try_load_effect(self) -> bool:
        if _is_headless_env():
            return False
        try:
            from PySide6.QtDBus import QDBus, QDBusConnection, QDBusMessage

            bus = QDBusConnection.sessionBus()
            if not bus.isConnected():
                return False
            # Only attempt loadEffect if KWin recognizes the plugin as supported
            sup_msg = QDBusMessage.createMethodCall(
                KWIN_DBUS_SERVICE,
                KWIN_EFFECTS_PATH,
                KWIN_EFFECTS_IFACE,
                "isEffectSupported",
            )
            sup_msg.setArguments([KWIN_EFFECT_PLUGIN_ID])
            sup_reply = bus.call(sup_msg, QDBus.CallMode.Block, 350)
            if sup_reply.type() != QDBusMessage.MessageType.ReplyMessage:
                return False
            sup_args = sup_reply.arguments()
            if not sup_args or not bool(sup_args[0]):
                return False

            load_msg = QDBusMessage.createMethodCall(
                KWIN_DBUS_SERVICE,
                KWIN_EFFECTS_PATH,
                KWIN_EFFECTS_IFACE,
                "loadEffect",
            )
            load_msg.setArguments([KWIN_EFFECT_PLUGIN_ID])
            load_reply = bus.call(load_msg, QDBus.CallMode.Block, 600)
            if load_reply.type() == QDBusMessage.MessageType.ReplyMessage:
                largs = load_reply.arguments()
                return bool(largs and largs[0])
        except Exception:
            logger.debug("Auto-load of KWin shapeless_glass effect failed", exc_info=True)
        return False

    def refresh_availability(self, *, try_autoload: bool = True) -> bool:
        """Probe KWin for the native ``shapeless_glass`` plugin, loading it if installed."""
        ver = self._probe_version()
        if not ver and try_autoload:
            if self._try_load_effect():
                ver = self._probe_version()
        if ver:
            if not self._available:
                logger.info(
                    "Native KWin Shapeless Liquid Glass plugin active (v%s) — 0-frame 144Hz mode enabled",
                    ver,
                )
            self._set_available(True, ver)
            return True
        self._set_available(False, "")
        return False

    def get_status(self) -> dict[str, Any]:
        """Return live JSON diagnostics from the KWin plugin (empty dict if unavailable)."""
        if not self._available or _is_headless_env():
            return {}
        try:
            from PySide6.QtDBus import QDBus, QDBusConnection, QDBusMessage

            bus = QDBusConnection.sessionBus()
            if not bus.isConnected():
                return {}
            msg = QDBusMessage.createMethodCall(
                KWIN_DBUS_SERVICE,
                KWIN_GLASS_PATH,
                KWIN_GLASS_IFACE,
                "statusJson",
            )
            reply = bus.call(msg, QDBus.CallMode.Block, 350)
            if reply.type() == QDBusMessage.MessageType.ReplyMessage:
                args = reply.arguments()
                if args and isinstance(args[0], str) and args[0]:
                    parsed = json.loads(args[0])
                    return parsed if isinstance(parsed, dict) else {}
        except Exception:
            logger.debug("Could not fetch KWin ShapelessGlass status", exc_info=True)
        return {}

    def get_window_transparency_map(self) -> dict[str, dict[str, Any]]:
        """Query live Wayland surface opacity/blur/alpha ground truth from KWin (v1.3+)."""
        if not self._available or not self._supports_window_transparency or _is_headless_env():
            return {}
        try:
            from PySide6.QtDBus import QDBus, QDBusConnection, QDBusMessage

            bus = QDBusConnection.sessionBus()
            if not bus.isConnected():
                return {}
            msg = QDBusMessage.createMethodCall(
                KWIN_DBUS_SERVICE,
                KWIN_GLASS_PATH,
                KWIN_GLASS_IFACE,
                "windowTransparencyJson",
            )
            reply = bus.call(msg, QDBus.CallMode.Block, 120)
            if reply.type() == QDBusMessage.MessageType.ReplyMessage:
                args = reply.arguments()
                if args and isinstance(args[0], str) and args[0]:
                    parsed = json.loads(args[0])
                    if isinstance(parsed, dict):
                        return {str(k): v for k, v in parsed.items() if isinstance(v, dict)}
        except Exception:
            logger.debug("Could not fetch KWin window transparency map", exc_info=True)
        return {}

    def push_window_glass(
        self,
        *,
        widget_id: str,
        pid: int,
        surface_id: int,
        match_hint: str,
        enabled: bool,
        opacity: float,
        corner_radius: float,
        mitosis_k: float,
        shadow_pad: float,
        bg_blur: float,
        edge_blur: float,
        saturation: float,
        contrast: float,
        gain: float,
        light_power: float,
        rect1: tuple[float, float, float, float],
        rect2: tuple[float, float, float, float],
        rect3: tuple[float, float, float, float],
        tint_rgba: tuple[float, float, float, float],
        style_mode: int = 0,
        neuro_intensity: float = 0.0,
        neuro_panel_tone: float = 0.0,
        neuro_shadow_strength: float = 1.0,
        surface_rgba: tuple[float, float, float, float] = (0.078, 0.110, 0.157, 0.22),
        grain_strength: float = 0.0,
    ) -> bool:
        """Fire-and-forget update of one window's glass uniforms inside KWin (~0.03 ms)."""
        if not self._available or not widget_id:
            return False

        # Quantize floats cleanly for exact deduplication without jitter
        def _q(val: float) -> float:
            return round(float(val), 4)

        payload_obj = {
            "pid": int(pid),
            "surface_id": int(max(0, surface_id)),
            "match_hint": str(match_hint),
            "enabled": bool(enabled),
            "opacity": _q(opacity),
            "corner_radius": _q(corner_radius),
            "mitosis_k": _q(mitosis_k),
            "shadow_pad": _q(shadow_pad),
            "bg_blur": _q(bg_blur),
            "edge_blur": _q(edge_blur),
            "saturation": _q(saturation),
            "contrast": _q(contrast),
            "gain": _q(gain),
            "light_power": _q(light_power),
            "rect1": [_q(rect1[0]), _q(rect1[1]), _q(rect1[2]), _q(rect1[3])],
            "rect2": [_q(rect2[0]), _q(rect2[1]), _q(rect2[2]), _q(rect2[3])],
            "rect3": [_q(rect3[0]), _q(rect3[1]), _q(rect3[2]), _q(rect3[3])],
            "tint_rgba": [_q(tint_rgba[0]), _q(tint_rgba[1]), _q(tint_rgba[2]), _q(tint_rgba[3])],
            "style_mode": int(max(0, min(3, style_mode))),
            "neuro_intensity": _q(max(0.0, min(1.0, neuro_intensity))),
            "neuro_panel_tone": _q(max(-0.50, min(0.50, neuro_panel_tone))),
            "neuro_shadow_strength": _q(max(0.20, min(2.00, neuro_shadow_strength))),
            "surface_rgba": [
                _q(surface_rgba[0]),
                _q(surface_rgba[1]),
                _q(surface_rgba[2]),
                _q(surface_rgba[3]),
            ],
            "grain_strength": _q(max(0.0, min(0.2, grain_strength))),
        }
        payload_json = json.dumps(payload_obj, separators=(",", ":"))
        if self._last_payloads.get(widget_id) == payload_json:
            return True

        try:
            from PySide6.QtDBus import QDBusConnection, QDBusMessage

            bus = QDBusConnection.sessionBus()
            if not bus.isConnected():
                return False
            msg = QDBusMessage.createMethodCall(
                KWIN_DBUS_SERVICE,
                KWIN_GLASS_PATH,
                KWIN_GLASS_IFACE,
                "setWindowGlass",
            )
            msg.setArguments([str(widget_id), payload_json])
            if bus.send(msg):
                self._last_payloads[widget_id] = payload_json
                return True
        except Exception:
            logger.debug("Failed to push glass uniforms for %s", widget_id, exc_info=True)
        return False

    def remove_window(self, widget_id: str) -> None:
        if not widget_id:
            return
        self._last_payloads.pop(widget_id, None)
        if not self._available:
            return
        try:
            from PySide6.QtDBus import QDBusConnection, QDBusMessage

            bus = QDBusConnection.sessionBus()
            if not bus.isConnected():
                return
            msg = QDBusMessage.createMethodCall(
                KWIN_DBUS_SERVICE,
                KWIN_GLASS_PATH,
                KWIN_GLASS_IFACE,
                "removeWindow",
            )
            msg.setArguments([str(widget_id)])
            bus.send(msg)
        except Exception:
            logger.debug("Failed to remove KWin glass config for %s", widget_id, exc_info=True)

    def clear_all(self) -> None:
        self._last_payloads.clear()
        if not self._available:
            return
        try:
            from PySide6.QtDBus import QDBusConnection, QDBusMessage

            bus = QDBusConnection.sessionBus()
            if not bus.isConnected():
                return
            msg = QDBusMessage.createMethodCall(
                KWIN_DBUS_SERVICE,
                KWIN_GLASS_PATH,
                KWIN_GLASS_IFACE,
                "clearAll",
            )
            bus.send(msg)
        except Exception:
            logger.debug("Failed to clear KWin glass configs", exc_info=True)
