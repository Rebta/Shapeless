"""Real QQuickView-backed dual-layer mouse hotspots for KDE Plasma 6 Wayland.

Every widget zone gets TWO native Wayland LayerShellQt sensors on the target monitor:
1. ``desktop_area`` (LayerBottom, behind all open apps): sized to the widget's exact
   desktop footprint. When you hover that area on the empty desktop, it fades the widget in!
   When an app covers that area, Wayland naturally blocks pointer events to LayerBottom.
2. ``edge_strip`` (LayerOverlay, above all open apps): thin 12px screen-edge/corner strip
   at the widget's anchor. When an app covers the desktop area, brushing the edge/corner
   summons the widget cleanly on top of the app!
"""
from __future__ import annotations

import math
import time
from collections.abc import Callable

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QColor, QRegion, QScreen
from PySide6.QtQuick import QQuickView

from core.daemon.plugin_api import AnchorZone
from core.paths import AppPaths
from core.ui.LayerShellWindow import (
    _ANCHOR_BOTTOM,
    _ANCHOR_LEFT,
    _ANCHOR_NONE,
    _ANCHOR_RIGHT,
    _ANCHOR_TOP,
    _KB_NONE,
    _LAYER_BOTTOM,
    _LAYER_TOP,
    _WAYLAND_BRIDGE,
    is_wayland_platform,
    qobject_cpp_ptr,
)

# Velocity & calm-dwell thresholds so fast flicks across monitors never summon widgets
MAX_TRIGGER_SPEED_PX_S = 280.0
EDGE_DWELL_SECONDS = 0.13
DESKTOP_DWELL_SECONDS = 0.15
STILL_DECAY_SECONDS = 0.08
TICK_INTERVAL_MS = 30

# Edge strip specs when covered by an app: (anchor_bits, w, h, ml, mt, mr, mb)
_EDGE_STRIP_SPECS: dict[AnchorZone, tuple[int, int, int, int, int, int, int]] = {
    "top_left": (_ANCHOR_TOP | _ANCHOR_LEFT, 160, 12, 0, 0, 0, 0),
    "top_center": (_ANCHOR_TOP, 300, 12, 0, 0, 0, 0),
    "top_right": (_ANCHOR_TOP | _ANCHOR_RIGHT, 160, 12, 0, 0, 0, 0),
    "left_center": (_ANCHOR_TOP | _ANCHOR_LEFT, 12, 280, 0, 560, 0, 0),
    "center": (_ANCHOR_NONE, 220, 140, 0, 0, 0, 0),
    "right_center": (_ANCHOR_RIGHT, 12, 280, 0, 0, 0, 0),
    "bottom_left": (_ANCHOR_BOTTOM | _ANCHOR_LEFT, 180, 12, 0, 0, 0, 0),
    "bottom_center": (_ANCHOR_BOTTOM, 300, 12, 0, 0, 0, 0),
    "bottom_right": (_ANCHOR_BOTTOM | _ANCHOR_RIGHT, 180, 12, 0, 0, 0, 0),
}

# Desktop-area specs when uncovered on the desktop: (anchor_bits, w, h, ml, mt, mr, mb)
_DESKTOP_AREA_SPECS: dict[AnchorZone, tuple[int, int, int, int, int, int, int]] = {
    "top_left": (_ANCHOR_TOP | _ANCHOR_LEFT, 540, 280, 32, 32, 0, 0),
    "top_center": (_ANCHOR_TOP, 520, 260, 0, 32, 0, 0),
    "top_right": (_ANCHOR_TOP | _ANCHOR_RIGHT, 480, 310, 0, 32, 32, 0),
    "left_center": (_ANCHOR_TOP | _ANCHOR_LEFT, 405, 720, 32, 480, 0, 0),
    "center": (_ANCHOR_NONE, 460, 300, 0, 0, 0, 0),
    "right_center": (_ANCHOR_RIGHT, 440, 420, 0, 0, 32, 0),
    "bottom_left": (_ANCHOR_BOTTOM | _ANCHOR_LEFT, 520, 240, 32, 0, 0, 32),
    "bottom_center": (_ANCHOR_BOTTOM, 520, 240, 0, 0, 0, 32),
    "bottom_right": (_ANCHOR_BOTTOM | _ANCHOR_RIGHT, 480, 300, 0, 0, 32, 32),
}


class _HotspotBridge(QObject):
    """Velocity- and dwell-gated pointer sensor bridge for both edge and desktop hotspots.

    Only fires the hotspot callback when the cursor remains inside the zone while
    stationary or moving slowly (<= max_speed_px_s) for dwell_seconds. Fast flicks
    (e.g. moving the cursor across to another monitor) are ignored cleanly.
    """

    def __init__(
        self,
        zone: str,
        mode: str,
        callback: Callable[[str, str], None],
        *,
        max_speed_px_s: float = MAX_TRIGGER_SPEED_PX_S,
        dwell_seconds: float | None = None,
        still_decay_seconds: float = STILL_DECAY_SECONDS,
        clock: Callable[[], float] | None = None,
        use_timer: bool = True,
    ) -> None:
        super().__init__()
        self._zone = zone
        self._mode = mode
        self._callback = callback
        self.max_speed_px_s = float(max_speed_px_s)
        self.dwell_seconds = (
            float(dwell_seconds)
            if dwell_seconds is not None
            else (DESKTOP_DWELL_SECONDS if mode == "desktop_area" else EDGE_DWELL_SECONDS)
        )
        self.still_decay_seconds = float(still_decay_seconds)
        self._clock = clock or time.monotonic

        self._hovered: bool = False
        self._triggered: bool = False
        self._last_pos: tuple[float, float] | None = None
        self._last_move_ts: float = 0.0
        self._calm_since_ts: float | None = None
        self._smoothed_speed: float = 0.0

        self._timer: QTimer | None = None
        if use_timer:
            self._timer = QTimer(self)
            self._timer.setInterval(TICK_INTERVAL_MS)
            self._timer.setSingleShot(False)
            self._timer.timeout.connect(self.evaluate)

    def apply_settings(
        self,
        *,
        dwell_ms: float | None = None,
        max_speed_px_s: float | None = None,
    ) -> None:
        """Live-update velocity & dwell thresholds from Settings Hub."""
        if dwell_ms is not None:
            self.dwell_seconds = max(0.02, min(2.0, float(dwell_ms) / 1000.0))
        if max_speed_px_s is not None:
            self.max_speed_px_s = max(25.0, min(3000.0, float(max_speed_px_s)))

    def reset_hover(self) -> None:
        """Cancel any pending dwell evaluation (e.g. when suppressed in fullscreen)."""
        self.setHovered(False, 0.0, 0.0)

    @Slot(bool, float, float)
    def setHovered(self, hovered: bool, x: float = 0.0, y: float = 0.0) -> None:  # noqa: N802
        now = self._clock()
        if hovered:
            self._hovered = True
            self._triggered = False
            self._last_pos = (float(x), float(y))
            self._last_move_ts = now
            self._smoothed_speed = 0.0
            self._calm_since_ts = now
            if self._timer is not None and not self._timer.isActive():
                self._timer.start()
        else:
            self._hovered = False
            self._triggered = False
            self._last_pos = None
            self._calm_since_ts = None
            self._smoothed_speed = 0.0
            if self._timer is not None and self._timer.isActive():
                self._timer.stop()

    @Slot(float, float)
    def notifyMoved(self, x: float, y: float) -> None:  # noqa: N802
        if not self._hovered or self._triggered:
            return
        now = self._clock()
        fx, fy = float(x), float(y)
        if self._last_pos is None:
            self._last_pos = (fx, fy)
            self._last_move_ts = now
            return

        dist = math.hypot(fx - self._last_pos[0], fy - self._last_pos[1])
        if dist < 0.5:
            return

        dt = max(now - self._last_move_ts, 0.004)
        inst_speed = dist / dt
        if self._smoothed_speed <= 0.0:
            self._smoothed_speed = inst_speed
        else:
            self._smoothed_speed = 0.55 * inst_speed + 0.45 * self._smoothed_speed

        self._last_pos = (fx, fy)
        self._last_move_ts = now

        if self._smoothed_speed > self.max_speed_px_s or inst_speed > (self.max_speed_px_s * 1.4):
            # Fast flick / transit across the hotspot -> reset calm dwell
            self._calm_since_ts = None
        elif self._calm_since_ts is None:
            self._calm_since_ts = now

    @Slot()
    def evaluate(self) -> bool:
        """Check whether the cursor has remained calm/stationary long enough to trigger."""
        if not self._hovered or self._triggered:
            return False
        now = self._clock()
        since_move = now - self._last_move_ts
        if since_move >= self.still_decay_seconds:
            # Cursor came to rest inside the hotspot
            self._smoothed_speed = 0.0
            if self._calm_since_ts is None:
                self._calm_since_ts = self._last_move_ts + self.still_decay_seconds

        if self._calm_since_ts is not None and self._smoothed_speed <= self.max_speed_px_s:
            if (now - self._calm_since_ts) >= self.dwell_seconds:
                self._triggered = True
                if self._timer is not None and self._timer.isActive():
                    self._timer.stop()
                self._callback(self._zone, self._mode)
                return True
        return False

    @Slot()
    def notifyEntered(self) -> None:  # noqa: N802
        """Backward-compatible entry point delegating to velocity-gated hover start."""
        self.setHovered(True, 0.0, 0.0)


class EdgeHotspotWindow(QQuickView):
    """Commits a genuine transparent QML buffer so KWin Wayland always delivers Hover events."""

    hotspotEntered = Signal(str, str)  # (zone, mode: "desktop_area" | "edge_strip")

    def __init__(
        self,
        zone: AnchorZone,
        mode: str = "edge_strip",
        target_screen: QScreen | None = None,
    ) -> None:
        super().__init__()
        self.zone: AnchorZone = zone
        self.mode: str = mode
        self._target_screen = target_screen
        if target_screen is not None:
            self.setScreen(target_screen)

        self.setColor(QColor(0, 0, 0, 0))
        self.setFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
            | Qt.WindowType.BypassWindowManagerHint
            | Qt.WindowType.Tool
        )
        self.setResizeMode(QQuickView.ResizeMode.SizeRootObjectToView)

        specs = _DESKTOP_AREA_SPECS if mode == "desktop_area" else _EDGE_STRIP_SPECS
        # Use LayerTop (NOT LayerOverlay) for edge_strip so Wayland natively stacks fullscreen
        # games (e.g. osu!) AND LayerOverlay tools (e.g. Spectacle region capture) ABOVE hotspots,
        # while hotspots still sit above all normal and maximized desktop windows.
        layer = _LAYER_BOTTOM if mode == "desktop_area" else _LAYER_TOP
        anchor_bits, w, h, ml, mt, mr, mb = specs[zone]

        # Adjust left_center top margin dynamically to actual screen height (+120px lowered)
        if zone == "left_center" and target_screen is not None:
            sh = target_screen.geometry().height()
            if mode == "desktop_area":
                mt = max(32, (sh - h) // 2 + 120)
            else:
                mt = max(32, (sh - 720) // 2 + 120 + (720 - h) // 2)

        self.resize(w, h)
        self._bridge = _HotspotBridge(zone, mode, lambda z, m: self.hotspotEntered.emit(z, m))
        self.rootContext().setContextProperty("HotspotBridge", self._bridge)

        if _WAYLAND_BRIDGE is not None and is_wayland_platform():
            ptr = qobject_cpp_ptr(self)
            scr_ptr = qobject_cpp_ptr(target_screen) if target_screen is not None else 0
            if ptr is not None:
                _WAYLAND_BRIDGE.sw_configure_layer_shell(
                    ptr,
                    scr_ptr or 0,
                    anchor_bits,
                    ml,
                    mt,
                    mr,
                    mb,
                    layer,
                    _KB_NONE,
                    0,
                    f"smart-widgets-hotspot-{mode}".encode("utf-8"),
                )
                # Explicitly disable KWin blur/contrast/shadow effects on invisible hotspot sensors
                _WAYLAND_BRIDGE.sw_set_kwin_effects(ptr, 0, 1.0, 1.0, 1.0, None, 0)

        self.setSource(QUrl.fromLocalFile(str(AppPaths.UI_DIR / "HotspotSensor.qml")))
        self._suppressed: bool = False

    def apply_settings(
        self,
        *,
        dwell_ms: float | None = None,
        max_speed_px_s: float | None = None,
    ) -> None:
        """Update trigger dwell time (ms) and max cursor speed (px/s) live."""
        self._bridge.apply_settings(dwell_ms=dwell_ms, max_speed_px_s=max_speed_px_s)

    def set_suppressed(self, suppressed: bool) -> None:
        """Disable input region & hide Wayland surface cleanly so fullscreen games never lose pointer focus."""
        flag = bool(suppressed)
        if flag == self._suppressed:
            return
        self._suppressed = flag
        if flag:
            self._bridge.reset_hover()
            self.setMask(QRegion())
            if not bool(self.flags() & Qt.WindowType.WindowTransparentForInput):
                self.setFlag(Qt.WindowType.WindowTransparentForInput, True)
            if self.isVisible():
                self.hide()
        else:
            if bool(self.flags() & Qt.WindowType.WindowTransparentForInput):
                self.setFlag(Qt.WindowType.WindowTransparentForInput, False)
            self.setMask(QRegion(0, 0, max(1, self.width()), max(1, self.height())))
            if not self.isVisible():
                self.show()
