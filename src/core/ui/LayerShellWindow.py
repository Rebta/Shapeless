"""PySide6 QQuickView wrapper for KDE Plasma 6 Wayland LayerShellQt + KWindowEffects.

Handles:
1. Target monitor selection (prefers BOE / 2560x1440 / HDMI main monitor or configured monitor).
2. Native Wayland zwlr_layer_shell_v1 anchoring via libsmart_wayland_bridge.so.
3. Regular movable desktop window mode for center_overlay (09 Settings Hub) via startSystemMove().
4. Hover Z-elevation: hovered widget promotes to LayerOverlay so it sits above all apps & widgets.
5. Single-Surface Mitosis click-through masking via QWindow.setMask(QRegion).
6. Native KDE KWindowEffects blur-behind in dynamic glass mode (over-app / compact / shader off).
7. Invisible shadow bleed margin (SHADOW_PAD_PX) around edge widgets so the Gaussian rim
   feather and drop shadow are never clipped by the surface edges. The QML root object keeps
   its exact logical size and is offset by the pad, so widget QML coordinates are unchanged
   and the logical widget rect stays at the same desktop coordinates.
8. Live appearance tokens (blur / grading / radii) + Wallpaper GLSL shader toggle for QML.
"""
from __future__ import annotations

import ctypes
import logging
import math
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import (
    QEasingCurve,
    QObject,
    QPointF,
    QRect,
    QRectF,
    QSize,
    QSizeF,
    Qt,
    QUrl,
    QVariantAnimation,
    Property,
    Signal,
    Slot,
)
from PySide6.QtGui import QColor, QGuiApplication, QRegion, QScreen, QVector4D
from PySide6.QtQuick import QQuickView

from core.daemon.plugin_api import AnchorZone
from core.daemon.theme_watcher import ThemeTokens
from core.daemon.wallpaper_provider import WallpaperProvider, WallpaperProviderProxy
from core.paths import AppPaths

logger = logging.getLogger(__name__)

# LayerShellQt::Window::Anchor bitmask constants
_ANCHOR_NONE = 0
_ANCHOR_TOP = 1
_ANCHOR_BOTTOM = 2
_ANCHOR_LEFT = 4
_ANCHOR_RIGHT = 8

# LayerShellQt::Window::Layer enum values
_LAYER_BOTTOM = 1
_LAYER_TOP = 2
_LAYER_OVERLAY = 3

# LayerShellQt::Window::KeyboardInteractivity enum values
_KB_NONE = 0
_KB_ON_DEMAND = 2


def _load_wayland_bridge() -> ctypes.CDLL | None:
    so_path = AppPaths.UI_DIR / "libsmart_wayland_bridge.so"
    if not so_path.exists():
        return None
    try:
        lib = ctypes.CDLL(str(so_path))
        lib.sw_configure_layer_shell.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_char_p,
        ]
        lib.sw_configure_layer_shell.restype = ctypes.c_int

        lib.sw_set_layer.argtypes = [ctypes.c_void_p, ctypes.c_int]
        lib.sw_set_layer.restype = ctypes.c_int

        lib.sw_set_keyboard_interactivity.argtypes = [ctypes.c_void_p, ctypes.c_int]
        lib.sw_set_keyboard_interactivity.restype = ctypes.c_int

        lib.sw_set_kwin_effects.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_double,
            ctypes.c_double,
            ctypes.c_double,
            ctypes.POINTER(ctypes.c_int),
            ctypes.c_int,
        ]
        lib.sw_set_kwin_effects.restype = ctypes.c_int

        if hasattr(lib, "sw_get_wl_surface_id"):
            lib.sw_get_wl_surface_id.argtypes = [ctypes.c_void_p]
            lib.sw_get_wl_surface_id.restype = ctypes.c_uint32

        if hasattr(lib, "sw_set_opaque_region"):
            lib.sw_set_opaque_region.argtypes = [
                ctypes.c_void_p,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_int,
            ]
            lib.sw_set_opaque_region.restype = ctypes.c_int
        return lib
    except Exception:
        logger.debug("Could not load libsmart_wayland_bridge.so", exc_info=True)
        return None


_WAYLAND_BRIDGE: ctypes.CDLL | None = _load_wayland_bridge()


def qobject_cpp_ptr(obj: Any) -> int | None:
    if obj is None:
        return None
    try:
        import shiboken6  # type: ignore[import-not-found]

        ptrs = shiboken6.getCppPointer(obj)
        if ptrs:
            return int(ptrs[0])
    except Exception:
        pass
    return None


def is_wayland_platform() -> bool:
    app = QGuiApplication.instance()
    if app is None:
        return False
    return app.platformName().lower().startswith("wayland")


# Headless QPA platforms have no compositor that could show a shadow bleed margin.
_HEADLESS_PLATFORMS = ("offscreen", "minimal")


def platform_supports_shadow_bleed() -> bool:
    app = QGuiApplication.instance()
    if app is None:
        return False
    return app.platformName().lower() not in _HEADLESS_PLATFORMS


def rounded_rect_strips(rect: QRect, radius: float) -> list[tuple[int, int, int, int]]:
    """Decompose a rounded rectangle into (x, y, w, h) strips for a KWin blur region.

    Keeps compositor blur-behind from leaking out of the rounded glass corners.
    """
    x, y, w, h = rect.x(), rect.y(), rect.width(), rect.height()
    if w <= 0 or h <= 0:
        return []
    r = int(max(0.0, min(float(radius), w / 2.0, h / 2.0)))
    if r <= 1:
        return [(x, y, w, h)]
    insets = []
    for i in range(r):
        dy = r - i - 0.5
        insets.append(int(math.ceil(r - math.sqrt(max(0.0, r * r - dy * dy)))))
    strips: list[tuple[int, int, int, int]] = []
    start = 0
    while start < r:
        end = start
        while end + 1 < r and insets[end + 1] == insets[start]:
            end += 1
        inset = insets[start]
        rows = end - start + 1
        if w - 2 * inset > 0:
            strips.append((x + inset, y + start, w - 2 * inset, rows))
            strips.append((x + inset, y + h - 1 - end, w - 2 * inset, rows))
        start = end + 1
    if h - 2 * r > 0:
        strips.append((x, y + r, w, h - 2 * r))
    return strips


def resolve_target_screen(preferred: str | None = None) -> QScreen | None:
    """Pick the target monitor for widgets.

    Priority:
    1. Exact/substring match for `preferred` (name, manufacturer, or model, e.g. 'HDMI-A-1' or 'DP-1').
    2. KDE Plasma's configured primary display (`QGuiApplication.primaryScreen()`).
    3. Largest resolution screen as final fallback.
    """
    screens = QGuiApplication.screens()
    if not screens:
        return QGuiApplication.primaryScreen()

    if preferred and preferred.strip():
        needle = preferred.strip().lower()
        for scr in screens:
            haystack = f"{scr.name()} {scr.manufacturer()} {scr.model()}".lower()
            if needle in haystack:
                return scr

    primary = QGuiApplication.primaryScreen()
    if primary is not None and primary in screens:
        return primary

    return max(screens, key=lambda s: s.geometry().width() * s.geometry().height())


def compute_effective_surface_luminance(
    hex_color: str,
    panel_tone: float = 0.0,
    ui_style: str = "tactile_soft",
    neuro_enabled: bool = True,
) -> float:
    """Return perceptual luma [0.0..1.0] of the effective panel surface color."""
    c = QColor(str(hex_color or ""))
    if not c.isValid():
        c = QColor(43, 46, 53)
    r, g, b = c.redF(), c.greenF(), c.blueF()
    tone = max(-0.50, min(0.50, float(panel_tone or 0.0)))
    style = str(ui_style or "tactile_soft").strip().lower()
    if (neuro_enabled or style == "tactile_soft") and abs(tone) > 0.002:
        if tone < 0.0:
            t = min(0.50, -tone)
            r = r + (0.03 - r) * t
            g = g + (0.04 - g) * t
            b = b + (0.07 - b) * t
        else:
            t = min(0.50, tone)
            r = r + (0.92 - r) * t
            g = g + (0.94 - g) * t
            b = b + (0.97 - b) * t
    return max(0.0, min(1.0, 0.299 * r + 0.587 * g + 0.114 * b))


def is_light_surface_color(
    hex_color: str,
    panel_tone: float = 0.0,
    ui_style: str = "tactile_soft",
    neuro_enabled: bool = True,
) -> bool:
    """Return True when the effective surface color is light enough to require dark ink text/icons."""
    return compute_effective_surface_luminance(
        hex_color,
        panel_tone=panel_tone,
        ui_style=ui_style,
        neuro_enabled=neuro_enabled,
    ) >= 0.56


def adapt_accent_for_light_mode(color: Any, *, target_max_luma: float = 0.38) -> QColor:
    """Deepen bright/pastel accent colors for crisp contrast on light surfaces while keeping hue vivid.

    Yellow/gold hues gently shift warmer toward amber-bronze so darkening never turns muddy olive.
    Already-dark accents (luma <= target_max_luma) are returned untouched.
    """
    c = color if isinstance(color, QColor) else QColor(str(color or "#e8c02e"))
    if not c.isValid():
        c = QColor("#8b5d08")
    luma = 0.299 * c.redF() + 0.587 * c.greenF() + 0.114 * c.blueF()
    if luma <= target_max_luma:
        return c
    h, s, v, a = c.getHsvF()
    if h >= 0.0 and s > 0.08:
        h_deg = h * 360.0
        # Shift yellow/chartreuse hues gently toward warm amber-gold so darkening stays rich, never muddy olive
        if 38.0 <= h_deg <= 76.0:
            t = 1.0 - abs(h_deg - 54.0) / 22.0
            h_deg = max(28.0, h_deg - 12.0 * max(0.0, t))
        h_norm = (h_deg % 360.0) / 360.0
        s_new = min(1.0, max(s * 1.18, s + 0.12))
        unit = QColor.fromHsvF(h_norm, s_new, 1.0, a)
        unit_luma = 0.299 * unit.redF() + 0.587 * unit.greenF() + 0.114 * unit.blueF()
        v_new = max(0.28, min(v, target_max_luma / max(unit_luma, 0.01)))
        return QColor.fromHsvF(h_norm, s_new, v_new, a)
    scale = target_max_luma / max(luma, 0.01)
    return QColor.fromRgbF(
        max(0.0, min(1.0, c.redF() * scale)),
        max(0.0, min(1.0, c.greenF() * scale)),
        max(0.0, min(1.0, c.blueF() * scale)),
        a,
    )


class AppPathsContext(QObject):
    """Exposes project asset and shader paths cleanly to QML."""

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)

    @Property(str, constant=True)
    def iconsDir(self) -> str:
        return str(AppPaths.ICONS_DIR)

    @Property(str, constant=True)
    def shadersDir(self) -> str:
        return str(AppPaths.SHADERS_DIR)

    @Property(str, constant=True)
    def avatarsDir(self) -> str:
        return str(AppPaths.AVATARS_DIR)

    @Property(str, constant=True)
    def brandingDir(self) -> str:
        return str(AppPaths.BRANDING_DIR)

    @Property(str, constant=True)
    def uiDir(self) -> str:
        return str(AppPaths.UI_DIR)


class LayerShellWindow(QQuickView):
    """Frameless transparent Qt 6 widget host with native Wayland LayerShell & Mitosis masking."""

    SAFE_EDGE_MARGIN_PX = 32
    # Invisible bleed margin around edge widgets for the Gaussian rim feather + drop shadow.
    SHADOW_PAD_PX = 24

    # Reference DaVinci Fusion optical tokens (config/widget_design_tokens.json)
    DEFAULT_APPEARANCE: dict[str, float] = {
        "bgBlur": 0.120,
        "edgeBlur": 0.215,
        "saturation": 1.40,
        "contrast": 1.15,
        "glassGain": 0.65,
        "wallpaperRadiusPx": 25.0,
        "compactRadiusPx": 15.0,
        "innerRadiusScale": -1.0,
        "neuroEdgeIntensity": 0.55,
        "neuroPanelTone": 0.0,
        "neuroShadowStrength": 1.0,
        "surfaceOpacity": 0.22,
        "grainStrength": 0.0,
    }
    _STYLE_MODE_MAP: dict[str, int] = {
        "glassy": 0,
        "matte_frost": 1,
        "obsidian_flat": 2,
        "tactile_soft": 3,
    }
    # config["appearance"] snake_case keys -> camelCase QML property names
    _APPEARANCE_KEY_ALIASES: dict[str, str] = {
        "bg_blur": "bgBlur",
        "edge_blur": "edgeBlur",
        "saturation": "saturation",
        "contrast": "contrast",
        "glass_gain": "glassGain",
        "gain": "glassGain",
        "wallpaper_radius_px": "wallpaperRadiusPx",
        "compact_radius_px": "compactRadiusPx",
        "inner_radius_scale": "innerRadiusScale",
        "neuro_edge_intensity": "neuroEdgeIntensity",
        "neuro_panel_tone": "neuroPanelTone",
        "neuro_shadow_strength": "neuroShadowStrength",
        "surface_opacity": "surfaceOpacity",
        "grain_strength": "grainStrength",
    }
    _APPEARANCE_LIMITS: dict[str, tuple[float, float]] = {
        "bgBlur": (0.0, 1.0),
        "edgeBlur": (0.0, 1.0),
        "saturation": (0.0, 3.0),
        "contrast": (0.0, 3.0),
        "glassGain": (0.05, 3.0),
        "wallpaperRadiusPx": (0.0, 200.0),
        "compactRadiusPx": (0.0, 200.0),
        "innerRadiusScale": (-1.0, 1.5),
        "neuroEdgeIntensity": (0.0, 1.0),
        "neuroPanelTone": (-0.50, 0.50),
        "neuroShadowStrength": (0.20, 2.00),
        "surfaceOpacity": (0.0, 1.0),
        "grainStrength": (0.0, 0.2),
    }

    hoverChanged = Signal(str, bool)
    wallpaperShaderEnabledChanged = Signal(bool)
    overAppChanged = Signal(bool)
    dynamicGlassModeChanged = Signal(bool)
    appearanceChanged = Signal()
    backdropRevisionChanged = Signal()
    backdropUvRectChanged = Signal()
    compositorGlassChanged = Signal(bool)
    anchorChanged = Signal()
    morphChanged = Signal()
    clusterChanged = Signal()
    clusterSlotSelected = Signal(str, str)  # (source_widget_id, target_widget_id)
    clusterSlotCycled = Signal(str, int)  # (source_widget_id, delta)
    escapePressed = Signal()

    def __init__(
        self,
        widget_id: str,
        anchor: AnchorZone,
        qml_entry: Path,
        surface_size: tuple[int, int],
        theme_tokens: ThemeTokens,
        wallpaper_provider: WallpaperProvider | None = None,
        extra_context: dict[str, Any] | None = None,
        target_screen: QScreen | None = None,
        summoned_layer_top: bool = False,
        shadow_pad: int | None = None,
        rest_primary_size: tuple[int, int] | None = None,
    ) -> None:
        super().__init__()
        self.widget_id = widget_id
        self.anchor: AnchorZone = anchor
        self._surface_size = surface_size
        self._target_screen: QScreen | None = target_screen or resolve_target_screen()
        self._is_compact: bool = False
        self._is_hovered: bool = False
        self._keyboard_interactive: bool = self.anchor in ("center_overlay", "fullscreen_overlay")
        self._summoned_layer_top: bool = bool(summoned_layer_top)
        self._overlay_over_fullscreen: bool = False
        self._fullscreen_passthrough: bool = False
        self._wallpaper_shader_enabled: bool = True
        self._backdrop_revision: int = 0
        self._wallpaper_provider: WallpaperProvider | None = wallpaper_provider
        self._has_live_backdrop: bool = False
        self._backdrop_uv_rect: QVector4D = QVector4D(0.0, 0.0, 1.0, 1.0)
        self._kwin_glass_client: Any = None
        self._compositor_glass_enabled: bool = False
        self._last_glass_panel_state: dict[str, Any] = {}
        self._ui_style: str = "tactile_soft"
        self._glass_light_mode: bool = False
        self._custom_theme_id: str = ""
        self._custom_panel_shader_url: str = ""
        self._custom_surface_shader_url: str = ""
        self._custom_panel_chrome_url: str = ""
        self._custom_surface_chrome_url: str = ""
        self._custom_overlay_image_url: str = ""
        self._custom_overlay_opacity: float = 0.0
        self._neuro_edge_enabled: bool = True
        self._surface_color_hex: str = "#2b2e35"
        self._layout_offset: tuple[int, int] = (0, 0)
        self._cluster_slots: list[dict[str, Any]] = []
        self._cluster_managed: bool = False
        # Movable center_overlay (Settings Hub) always uses live dynamic glass
        self._over_app: bool = self.anchor == "center_overlay"
        self._appearance: dict[str, float] = dict(self.DEFAULT_APPEARANCE)
        # Shadow bleed margin: never for movable center_overlay or fullscreen_overlay; by default
        # only on real compositors (headless/offscreen QPA has nothing to bleed into).
        if self.anchor in ("center_overlay", "fullscreen_overlay"):
            self._shadow_pad = 0
        elif shadow_pad is not None:
            self._shadow_pad = max(0, int(shadow_pad))
        else:
            self._shadow_pad = self.SHADOW_PAD_PX if platform_supports_shadow_bleed() else 0
        # Active input rects in QML (logical surface) coordinates
        init_w, init_h = rest_primary_size or surface_size
        self._rest_primary_rect: QRectF = QRectF(0.0, 0.0, float(init_w), float(init_h))
        self._active_rects: list[QRect] = [QRect(0, 0, int(init_w), int(init_h))]
        self._app_paths_ctx = AppPathsContext(self)
        self._layer_shell_bound: bool = False
        self._visual_opacity: float = 1.0
        self._fade_anim = QVariantAnimation(self)
        self._fade_anim.setDuration(220)
        self._fade_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._fade_anim.valueChanged.connect(lambda v: self._set_visual_opacity(float(v)))
        self._fade_anim.finished.connect(self._on_fade_finished)
        self._hiding_after_fade: bool = False

        # Cluster liquid-glass morph animation state
        self._morph_active: bool = False
        self._morph_mode: str = ""  # "", "out", "in"
        self._morph_rect: QRectF = QRectF(self._rest_primary_rect)
        self._morph_from_rect: QRectF = QRectF(self._rest_primary_rect)
        self._morph_to_rect: QRectF = QRectF(self._rest_primary_rect)
        self._morph_content_opacity: float = 1.0
        self._morph_content_offset_x: float = 0.0
        self._morph_mitosis_scale: float = 1.0
        self._morph_direction: int = 1
        self._morph_handoff_cb: Callable[[QRectF], None] | None = None
        self._morph_anim = QVariantAnimation(self)
        self._morph_anim.valueChanged.connect(lambda v: self._on_morph_tick(float(v)))
        self._morph_anim.finished.connect(self._on_morph_finished)

        if self._target_screen is not None:
            self.setScreen(self._target_screen)

        # Transparent glass window flags:
        # - center_overlay (09 Settings Hub) is a regular movable desktop Window (NOT LayerShell!)
        # - all edge widgets are frameless Tool/LayerShell overlays
        self.setColor(QColor(0, 0, 0, 0))
        logo_path = AppPaths.BRANDING_DIR / "shapeless_logo.svg"
        if logo_path.is_file():
            from PySide6.QtGui import QIcon

            self.setIcon(QIcon(str(logo_path)))
        if self.anchor == "center_overlay":
            self.setTitle("Shapeless Settings")
            self.setFlags(
                Qt.WindowType.Window
                | Qt.WindowType.FramelessWindowHint
                | Qt.WindowType.WindowStaysOnTopHint
            )
        elif self.anchor == "fullscreen_overlay":
            self.setTitle("Shapeless Fullscreen")
            self.setFlags(
                Qt.WindowType.FramelessWindowHint
                | Qt.WindowType.WindowStaysOnTopHint
            )
        else:
            self.setTitle(f"shapeless-widget:{self.widget_id}")
            self.setFlags(
                Qt.WindowType.FramelessWindowHint
                | Qt.WindowType.WindowDoesNotAcceptFocus
                | Qt.WindowType.Tool
            )
        self.setResizeMode(QQuickView.ResizeMode.SizeRootObjectToView)
        pad = self._shadow_pad
        if self.anchor == "center_overlay":
            self.setMinimumSize(QSize(780, 560))
        self.resize(surface_size[0] + 2 * pad, surface_size[1] + 2 * pad)
        if self.anchor in ("center_overlay", "fullscreen_overlay"):
            self.setMask(QRegion(0, 0, self.width(), self.height()))

        # Compute exact screen-local crop rect BEFORE setSource() so wallpaper matches frame 1!
        # The crop covers the padded surface so the shader has real wallpaper bleed to refract.
        local_rect = self._apply_anchor_position()
        if wallpaper_provider is not None:
            wallpaper_provider.register_widget_rect(
                self.widget_id, local_rect.adjusted(-pad, -pad, pad, pad)
            )

        engine = self.engine()
        engine.addImportPath(str(AppPaths.UI_DIR))
        if wallpaper_provider is not None:
            self._wp_proxy = WallpaperProviderProxy(wallpaper_provider)
            engine.addImageProvider("wallpaper", self._wp_proxy)

        self._theme_tokens = theme_tokens
        if theme_tokens is not None and hasattr(theme_tokens, "paletteChanged"):
            try:
                theme_tokens.paletteChanged.connect(self.appearanceChanged.emit)
            except Exception:
                pass

        ctx = self.rootContext()
        ctx.setContextProperty("AppPaths", self._app_paths_ctx)
        ctx.setContextProperty("ThemeTokens", theme_tokens)
        ctx.setContextProperty("WidgetHost", self)
        ctx.setContextProperty("WidgetId", widget_id)
        if extra_context:
            for key, obj in extra_context.items():
                ctx.setContextProperty(key, obj)

        if self.anchor != "center_overlay":
            self._configure_wayland_layer_shell()
        self.statusChanged.connect(self._on_status_changed)
        self.setSource(QUrl.fromLocalFile(str(qml_entry)))
        self._layout_root_object()

    # ------------------------------------------------------------------
    # Shadow bleed margin geometry
    # ------------------------------------------------------------------
    def _on_status_changed(self, status: QQuickView.Status) -> None:
        if status == QQuickView.Status.Ready:
            self._layout_root_object()

    def _layout_root_object(self) -> None:
        """Keep the QML root at its exact logical size, offset by the shadow pad."""
        if self._shadow_pad <= 0:
            return
        root = self.rootObject()
        if root is None:
            return
        pad = float(self._shadow_pad)
        w, h = self._surface_size
        root.setPosition(QPointF(pad, pad))
        root.setSize(QSizeF(float(w), float(h)))

    def _sync_center_overlay_mask(self) -> None:
        """Keep resizable center_overlay input mask & rounded KWin blur synced to live window size."""
        if self.anchor != "center_overlay":
            return
        w = max(1, int(self.width()))
        h = max(1, int(self.height()))
        self._surface_size = (w, h)
        self._active_rects = [QRect(0, 0, w, h)]
        self.setMask(QRegion(0, 0, w, h))
        self._sync_kwin_effects()

    def resizeEvent(self, event: Any) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._sync_center_overlay_mask()
        self._layout_root_object()
        self._push_compositor_glass_state()

    def keyPressEvent(self, event: Any) -> None:  # noqa: N802
        if event is not None and event.key() == Qt.Key.Key_Escape:
            self.escapePressed.emit()
            if self.anchor == "fullscreen_overlay":
                event.accept()
                return
        super().keyPressEvent(event)

    def showEvent(self, event: Any) -> None:  # noqa: N802
        super().showEvent(event)
        self._sync_center_overlay_mask()
        self._layout_root_object()
        self._push_compositor_glass_state()

    def exposeEvent(self, event: Any) -> None:  # noqa: N802
        super().exposeEvent(event)
        if self.isExposed():
            self._push_compositor_glass_state()

    def hideEvent(self, event: Any) -> None:  # noqa: N802
        super().hideEvent(event)
        # Reset hover state cleanly in Python only (never mutate Wayland LayerShell or override
        # QQuickWindow.event() here, which can deadlock QSGRenderThread against the Python GIL).
        self._is_hovered = False
        if self._kwin_glass_client is not None:
            self._kwin_glass_client.remove_window(self.widget_id)

    def logical_geometry(self) -> QRect:
        """Global geometry of the visible widget surface, excluding the shadow bleed margin."""
        pad = self._shadow_pad
        return self.geometry().adjusted(pad, pad, -pad, -pad)

    def global_padded_rect(self) -> QRect:
        """Global screen rect of the full padded shader surface for 1:1 live backdrop capture."""
        pad = self._shadow_pad
        scr = self._target_screen or QGuiApplication.primaryScreen()
        sx = int(scr.geometry().x()) if scr is not None else 0
        sy = int(scr.geometry().y()) if scr is not None else 0
        if self.anchor == "center_overlay":
            g = self.geometry()
            if g.width() > 0 and g.height() > 0:
                # On Wayland clients cannot read their global (x, y), so g.topLeft() is (0, 0).
                # Before KWin reports the live settings_rect, center on target_screen instead.
                if is_wayland_platform() and g.x() == 0 and g.y() == 0 and scr is not None:
                    sw = int(scr.geometry().width())
                    sh = int(scr.geometry().height())
                    return QRect(
                        sx + max(0, (sw - g.width()) // 2),
                        sy + max(0, (sh - g.height()) // 2),
                        g.width(),
                        g.height(),
                    )
                return QRect(g)
        local = self._apply_anchor_position()
        return QRect(
            sx + local.x() - pad,
            sy + local.y() - pad,
            local.width() + 2 * pad,
            local.height() + 2 * pad,
        )

    def _get_backdrop_revision(self) -> int:
        return int(self._backdrop_revision)

    def _get_has_live_backdrop(self) -> bool:
        return bool(self._has_live_backdrop)

    def _get_backdrop_uv_rect(self) -> QVector4D:
        return QVector4D(self._backdrop_uv_rect)

    def set_backdrop_uv_rect(self, u0: float, v0: float, uw: float, vh: float) -> None:
        """Update GPU UV sub-window uniform synchronously (0.03 ms, zero texture uploads)."""
        new_rect = QVector4D(float(u0), float(v0), max(1e-4, float(uw)), max(1e-4, float(vh)))
        cur = self._backdrop_uv_rect
        if (
            abs(cur.x() - new_rect.x()) > 1e-5
            or abs(cur.y() - new_rect.y()) > 1e-5
            or abs(cur.z() - new_rect.z()) > 1e-5
            or abs(cur.w() - new_rect.w()) > 1e-5
        ):
            self._backdrop_uv_rect = new_rect
            self.backdropUvRectChanged.emit()

    def bump_backdrop_revision(self, *, live: bool = True) -> None:
        self._has_live_backdrop = bool(live)
        self._backdrop_revision += 1
        self.backdropRevisionChanged.emit()

    backdropRevision = Property(int, _get_backdrop_revision, notify=backdropRevisionChanged)
    hasLiveBackdrop = Property(bool, _get_has_live_backdrop, notify=backdropRevisionChanged)
    backdropUvRect = Property(QVector4D, _get_backdrop_uv_rect, notify=backdropUvRectChanged)

    def _apply_anchor_position(self) -> QRect:
        """Compute global window position and the LOGICAL screen-local widget rect.

        The window itself is placed ``shadow_pad`` px up/left of the logical rect and is
        ``2 * shadow_pad`` px larger, so the visible widget stays at identical coordinates.
        ``self._layout_offset`` shifts ungrouped co-located widgets cleanly without overlap.
        """
        scr = self._target_screen or QGuiApplication.primaryScreen()
        if scr is None:
            sx, sy, sw, sh = 0, 0, 2560, 1440
        else:
            g = scr.geometry()
            sx, sy, sw, sh = g.x(), g.y(), g.width(), g.height()
        w, h = self._surface_size
        m = self.SAFE_EDGE_MARGIN_PX
        pad = self._shadow_pad
        dx, dy = self._layout_offset

        if self.anchor == "top_center":
            lx = max(0, min(max(0, sw - w), (sw - w) // 2 + dx))
            ly = max(m, min(max(m, sh - h - m), m + dy))
        elif self.anchor == "top_left":
            lx = max(m, min(max(m, sw - w - m), m + dx))
            ly = max(m, min(max(m, sh - h - m), m + dy))
        elif self.anchor == "top_right":
            lx = max(0, sw - w - m - dx)
            ly = max(m, min(max(m, sh - h - m), m + dy))
        elif self.anchor == "left_center":
            lx = max(m, min(max(m, sw - w - m), m + dx))
            ly = max(m, min(max(m, sh - h - m), (sh - h) // 2 + 120 + dy))
        elif self.anchor == "center":
            lx = max(0, min(max(0, sw - w), (sw - w) // 2 + dx))
            ly = max(0, min(max(0, sh - h), (sh - h) // 2 + dy))
        elif self.anchor == "right_center":
            lx = max(0, sw - w - m - dx)
            ly = max(m, min(max(m, sh - h - m), (sh - h) // 2 + dy))
        elif self.anchor == "bottom_left":
            lx = max(m, min(max(m, sw - w - m), m + dx))
            ly = max(0, sh - h - m - dy)
        elif self.anchor == "bottom_center":
            lx = max(0, min(max(0, sw - w), (sw - w) // 2 + dx))
            ly = max(0, sh - h - m - dy)
        elif self.anchor == "bottom_right":
            lx = max(0, sw - w - m - dx)
            ly = max(0, sh - h - m - dy)
        elif self.anchor == "fullscreen_overlay":
            lx, ly = 0, 0
        else:  # center_overlay
            lx, ly = max(0, (sw - w) // 2), max(0, (sh - h) // 2)

        self.setPosition(sx + lx - pad, sy + ly - pad)
        return QRect(lx, ly, w, h)

    def _reapply_placement(self, *, rebind_surface: bool = False) -> None:
        was_visible = self.isVisible()
        if rebind_surface and was_visible and is_wayland_platform():
            self.hide()
        local_rect = self._apply_anchor_position()
        if self._wallpaper_provider is not None:
            pad = self._shadow_pad
            self._wallpaper_provider.register_widget_rect(
                self.widget_id, local_rect.adjusted(-pad, -pad, pad, pad)
            )
            self.bump_backdrop_revision(live=False)
        self._configure_wayland_layer_shell()
        if rebind_surface and was_visible and is_wayland_platform():
            self.show()
        self._sync_kwin_effects()
        self._push_compositor_glass_state()

    def _get_anchor_zone(self) -> str:
        return str(self.anchor)

    anchorZone = Property(str, _get_anchor_zone, notify=anchorChanged)

    def set_anchor(self, new_anchor: AnchorZone) -> None:
        """Dynamically re-anchor this widget to a new screen zone without restarting."""
        if self.anchor in ("center_overlay", "fullscreen_overlay"):
            return
        if new_anchor == self.anchor:
            return
        self.anchor = new_anchor
        self.anchorChanged.emit()
        self._reapply_placement(rebind_surface=True)

    def set_target_screen(self, screen: QScreen | None) -> None:
        """Move this widget live onto any connected monitor."""
        if self.anchor in ("center_overlay", "fullscreen_overlay"):
            return
        if screen is None or screen is self._target_screen:
            return
        self._target_screen = screen
        self.setScreen(screen)
        self._reapply_placement(rebind_surface=True)

    def set_layout_offset(self, dx: int, dy: int) -> None:
        """Apply non-overlapping offset (px) for ungrouped multi-widget anchor spots."""
        if self.anchor in ("center_overlay", "fullscreen_overlay"):
            return
        new_off = (int(dx), int(dy))
        if new_off == self._layout_offset:
            return
        self._layout_offset = new_off
        self._reapply_placement(rebind_surface=True)

    def logical_origin(self) -> QPointF:
        """Global desktop top-left origin of the unpadded logical QML root."""
        scr = self._target_screen or QGuiApplication.primaryScreen()
        sx = float(scr.geometry().x()) if scr is not None else 0.0
        sy = float(scr.geometry().y()) if scr is not None else 0.0
        local = self._apply_anchor_position()
        return QPointF(sx + float(local.x()), sy + float(local.y()))

    def global_primary_rect(self) -> QRectF:
        """Global desktop rect of this widget's resting W1 primary panel."""
        origin = self.logical_origin()
        return self.rest_primary_rect().translated(origin)

    def clamp_rect_to_surface(self, rect: QRectF) -> QRectF:
        """Keep a morph rect strictly inside this window's logical surface to prevent shader clipping."""
        sw = max(2.0, float(self._surface_size[0]))
        sh = max(2.0, float(self._surface_size[1]))
        w = max(24.0, min(sw, float(rect.width())))
        h = max(24.0, min(sh, float(rect.height())))
        x = max(0.0, min(sw - w, float(rect.x())))
        y = max(0.0, min(sh - h, float(rect.y())))
        return QRectF(x, y, w, h)

    def _get_cluster_slots(self) -> list[dict[str, Any]]:
        return list(self._cluster_slots)

    def _get_cluster_managed(self) -> bool:
        return bool(self._cluster_managed)

    def set_cluster_slots(
        self, slots: list[dict[str, Any]], *, managed: bool = True
    ) -> None:
        """Update dynamic cluster pager slots shown by TopLeftSlotPager inside this widget."""
        norm = [dict(item) for item in slots] if isinstance(slots, list) else []
        if norm == self._cluster_slots and bool(managed) == self._cluster_managed:
            return
        self._cluster_slots = norm
        self._cluster_managed = bool(managed)
        self.clusterChanged.emit()

    @Slot(str)
    def selectClusterSlot(self, target_widget_id: str) -> None:  # noqa: N802
        wid = str(target_widget_id or "").strip()
        if wid:
            self.clusterSlotSelected.emit(self.widget_id, wid)

    @Slot(int)
    def cycleClusterSlot(self, delta: int) -> None:  # noqa: N802
        self.clusterSlotCycled.emit(self.widget_id, int(delta))

    clusterSlots = Property("QVariantList", _get_cluster_slots, notify=clusterChanged)
    clusterManaged = Property(bool, _get_cluster_managed, notify=clusterChanged)

    def _desired_layer(self) -> int:
        if self.anchor == "fullscreen_overlay":
            return _LAYER_OVERLAY
        if self._is_hovered or self._overlay_over_fullscreen:
            return _LAYER_OVERLAY
        if self._is_compact or self._summoned_layer_top:
            return _LAYER_TOP
        return _LAYER_BOTTOM

    def _anchor_spec(self) -> tuple[int, int, int, int, int, int, int]:
        """Return (anchor_bits, m_left, m_top, m_right, m_bottom, layer, kb_mode).

        Margins on anchored edges are reduced by the shadow pad so the logical widget rect
        lands on exactly the same desktop pixels as without padding.
        """
        m = self.SAFE_EDGE_MARGIN_PX
        mp = m - self._shadow_pad
        dx, dy = self._layout_offset
        layer = self._desired_layer()
        scr = self._target_screen or QGuiApplication.primaryScreen()
        sw = 2560 if scr is None else max(1, int(scr.geometry().width()))
        sh = 1440 if scr is None else max(1, int(scr.geometry().height()))
        w, h = self._surface_size

        if self.anchor == "top_center":
            if dx != 0:
                lx = max(0, min(max(0, sw - w), (sw - w) // 2 + dx))
                return (_ANCHOR_TOP | _ANCHOR_LEFT, lx - self._shadow_pad, mp + dy, 0, 0, layer, _KB_NONE)
            return (_ANCHOR_TOP, 0, mp + dy, 0, 0, layer, _KB_NONE)
        if self.anchor == "top_left":
            return (_ANCHOR_TOP | _ANCHOR_LEFT, mp + dx, mp + dy, 0, 0, layer, _KB_NONE)
        if self.anchor == "top_right":
            return (_ANCHOR_TOP | _ANCHOR_RIGHT, 0, mp + dy, mp + dx, 0, layer, _KB_NONE)
        if self.anchor == "left_center":
            top_margin = max(m, min(max(m, sh - h - m), (sh - h) // 2 + 120 + dy))
            return (
                _ANCHOR_TOP | _ANCHOR_LEFT,
                mp + dx,
                top_margin - self._shadow_pad,
                0,
                0,
                layer,
                _KB_NONE,
            )
        if self.anchor == "center":
            if dx != 0 or dy != 0:
                lx = max(0, min(max(0, sw - w), (sw - w) // 2 + dx))
                ly = max(0, min(max(0, sh - h), (sh - h) // 2 + dy))
                return (
                    _ANCHOR_TOP | _ANCHOR_LEFT,
                    lx - self._shadow_pad,
                    ly - self._shadow_pad,
                    0,
                    0,
                    layer,
                    _KB_NONE,
                )
            return (_ANCHOR_NONE, 0, 0, 0, 0, layer, _KB_NONE)
        if self.anchor == "right_center":
            if dy != 0:
                top_margin = max(m, min(max(m, sh - h - m), (sh - h) // 2 + dy))
                return (
                    _ANCHOR_TOP | _ANCHOR_RIGHT,
                    0,
                    top_margin - self._shadow_pad,
                    mp + dx,
                    0,
                    layer,
                    _KB_NONE,
                )
            return (_ANCHOR_RIGHT, 0, 0, mp + dx, 0, layer, _KB_NONE)
        if self.anchor == "bottom_left":
            return (_ANCHOR_BOTTOM | _ANCHOR_LEFT, mp + dx, 0, 0, mp + dy, layer, _KB_NONE)
        if self.anchor == "bottom_center":
            if dx != 0:
                lx = max(0, min(max(0, sw - w), (sw - w) // 2 + dx))
                return (_ANCHOR_BOTTOM | _ANCHOR_LEFT, lx - self._shadow_pad, 0, 0, mp + dy, layer, _KB_NONE)
            return (_ANCHOR_BOTTOM, 0, 0, 0, mp + dy, layer, _KB_NONE)
        if self.anchor == "bottom_right":
            return (_ANCHOR_BOTTOM | _ANCHOR_RIGHT, 0, 0, mp + dx, mp + dy, layer, _KB_NONE)
        if self.anchor == "fullscreen_overlay":
            return (
                _ANCHOR_TOP | _ANCHOR_BOTTOM | _ANCHOR_LEFT | _ANCHOR_RIGHT,
                0,
                0,
                0,
                0,
                _LAYER_OVERLAY,
                _KB_ON_DEMAND,
            )
        return (_ANCHOR_NONE, 0, 0, 0, 0, _LAYER_OVERLAY, _KB_ON_DEMAND)

    def _configure_wayland_layer_shell(self) -> None:
        """Bind native zwlr_layer_shell_v1 on target_screen when running on Wayland."""
        self.setProperty("layerShellAnchor", self.anchor)
        is_fs_overlay = self.anchor == "fullscreen_overlay"
        self.setProperty("layerShellExclusiveZone", -1 if is_fs_overlay else 0)
        self.setProperty(
            "layerShellLayer",
            "overlay" if is_fs_overlay else ("top" if (self._is_compact or self._summoned_layer_top) else "bottom"),
        )
        self.setProperty(
            "layerShellKeyboardInteractivity",
            "on_demand" if is_fs_overlay else "none",
        )

        if _WAYLAND_BRIDGE is None or not is_wayland_platform():
            return
        ptr = qobject_cpp_ptr(self)
        if ptr is None:
            return
        scr_ptr = qobject_cpp_ptr(self._target_screen) if self._target_screen is not None else 0
        anchor_bits, ml, mt, mr, mb, layer, kb = self._anchor_spec()
        rc = _WAYLAND_BRIDGE.sw_configure_layer_shell(
            ptr,
            scr_ptr or 0,
            anchor_bits,
            ml,
            mt,
            mr,
            mb,
            layer,
            kb,
            -1 if is_fs_overlay else 0,
            b"smart-widgets-fullscreen"
            if is_fs_overlay
            else f"shapeless-widget:{self.widget_id}".encode("utf-8"),
        )
        if rc == 0:
            self._layer_shell_bound = True
        else:
            logger.debug("sw_configure_layer_shell returned %d for %s", rc, self.widget_id)

    def _apply_desired_layer(self) -> None:
        if self.anchor == "center_overlay":
            return
        layer = self._desired_layer()
        names = {_LAYER_BOTTOM: "bottom", _LAYER_TOP: "top", _LAYER_OVERLAY: "overlay"}
        self.setProperty("layerShellLayer", names.get(layer, "top"))
        if self._layer_shell_bound and _WAYLAND_BRIDGE is not None:
            ptr = qobject_cpp_ptr(self)
            if ptr is not None:
                _WAYLAND_BRIDGE.sw_set_layer(ptr, layer)

    def _set_visual_opacity(self, value: float) -> None:
        """Animate QML rootObject opacity instead of QWindow.setOpacity (unsupported on Wayland)."""
        clamped = max(0.0, min(1.0, float(value)))
        self._visual_opacity = clamped
        root = self.rootObject()
        if root is not None:
            root.setProperty("opacity", clamped)
        self._push_compositor_glass_state()

    def _on_fade_finished(self) -> None:
        if self._hiding_after_fade:
            self._hiding_after_fade = False
            self.hide()
            self._set_visual_opacity(1.0)

    def fade_in(self) -> None:
        """Smoothly fade the widget in over 220ms via QML root opacity."""
        self.clear_morph()
        self._hiding_after_fade = False
        self._fade_anim.stop()
        if not self.isVisible():
            self._is_hovered = False
            self._set_visual_opacity(0.0)
            self.show()
            self._sync_kwin_effects()
        self.raise_()
        start_val = float(self._visual_opacity)
        if start_val >= 0.99:
            self._set_visual_opacity(1.0)
            return
        self._fade_anim.setStartValue(start_val)
        self._fade_anim.setEndValue(1.0)
        self._fade_anim.start()

    def fade_out(self) -> None:
        """Smoothly fade the widget out over 220ms and hide when complete."""
        self.clear_morph()
        if not self.isVisible():
            return
        self._hiding_after_fade = True
        self._fade_anim.stop()
        self._fade_anim.setStartValue(float(self._visual_opacity))
        self._fade_anim.setEndValue(0.0)
        self._fade_anim.start()

    # ------------------------------------------------------------------
    # Cluster Liquid-Glass Morph Animation
    # ------------------------------------------------------------------
    @staticmethod
    def _lerp_rect(a: QRectF, b: QRectF, t: float) -> QRectF:
        u = max(0.0, min(1.0, float(t)))
        return QRectF(
            a.x() + (b.x() - a.x()) * u,
            a.y() + (b.y() - a.y()) * u,
            a.width() + (b.width() - a.width()) * u,
            a.height() + (b.height() - a.height()) * u,
        )

    def _get_morph_active(self) -> bool:
        return self._morph_active

    def _get_morph_rect(self) -> QRectF:
        return QRectF(self._morph_rect)

    def _get_morph_content_opacity(self) -> float:
        return float(self._morph_content_opacity)

    def _get_morph_content_offset_x(self) -> float:
        return float(self._morph_content_offset_x)

    def _get_morph_mitosis_scale(self) -> float:
        return float(self._morph_mitosis_scale)

    morphActive = Property(bool, _get_morph_active, notify=morphChanged)
    morphRect = Property(QRectF, _get_morph_rect, notify=morphChanged)
    morphContentOpacity = Property(float, _get_morph_content_opacity, notify=morphChanged)
    morphContentOffsetX = Property(float, _get_morph_content_offset_x, notify=morphChanged)
    morphMitosisScale = Property(float, _get_morph_mitosis_scale, notify=morphChanged)

    @Slot(float, float, float, float)
    def setRestPrimaryRect(self, x: float, y: float, w: float, h: float) -> None:  # noqa: N802
        if w > 1.0 and h > 1.0:
            self._rest_primary_rect = QRectF(float(x), float(y), float(w), float(h))

    def rest_primary_rect(self) -> QRectF:
        return QRectF(self._rest_primary_rect)

    def current_visible_rect(self) -> QRectF:
        if self._morph_active and self._morph_rect.width() > 1.0 and self._morph_rect.height() > 1.0:
            return QRectF(self._morph_rect)
        return QRectF(self._rest_primary_rect)

    def is_morphing(self) -> bool:
        return self._morph_active

    def clear_morph(self) -> None:
        self._morph_handoff_cb = None
        if self._morph_anim.state() == QVariantAnimation.State.Running:
            self._morph_anim.stop()
        was_active = (
            self._morph_active
            or self._morph_mode != ""
            or self._morph_content_opacity < 0.999
            or abs(self._morph_content_offset_x) > 0.01
            or self._morph_mitosis_scale < 0.999
        )
        self._morph_active = False
        self._morph_mode = ""
        self._morph_rect = QRectF(self._rest_primary_rect)
        self._morph_content_opacity = 1.0
        self._morph_content_offset_x = 0.0
        self._morph_mitosis_scale = 1.0
        if was_active:
            self.morphChanged.emit()

    def start_morph_out(
        self,
        target_rect: QRectF,
        *,
        direction: int = 1,
        duration_ms: int = 90,
        on_handoff: Callable[[QRectF], None] | None = None,
    ) -> None:
        """Phase 1: Dissolve outgoing content while starting to stretch glass toward target_rect."""
        self._hiding_after_fade = False
        self._fade_anim.stop()
        self._set_visual_opacity(1.0)
        if self._morph_anim.state() == QVariantAnimation.State.Running:
            self._morph_anim.stop()

        start_rect = self.current_visible_rect()
        mid_rect = self._lerp_rect(start_rect, target_rect, 0.34)
        self._morph_active = True
        self._morph_mode = "out"
        self._morph_from_rect = QRectF(start_rect)
        self._morph_to_rect = QRectF(mid_rect)
        self._morph_rect = QRectF(start_rect)
        self._morph_direction = 1 if direction >= 0 else -1
        self._morph_content_opacity = 1.0
        self._morph_content_offset_x = 0.0
        self._morph_mitosis_scale = 1.0
        self._morph_handoff_cb = on_handoff
        self.morphChanged.emit()

        self._morph_anim.setDuration(max(30, int(duration_ms)))
        self._morph_anim.setEasingCurve(QEasingCurve.Type.InCubic)
        self._morph_anim.setStartValue(0.0)
        self._morph_anim.setEndValue(1.0)
        self._morph_anim.start()

    def start_morph_in(
        self,
        from_rect: QRectF,
        *,
        direction: int = 1,
        duration_ms: int = 235,
    ) -> None:
        """Phase 2: Present incoming glass at from_rect (100% opaque) and morph smoothly to rest."""
        self._hiding_after_fade = False
        self._fade_anim.stop()
        if self._morph_anim.state() == QVariantAnimation.State.Running:
            self._morph_anim.stop()
        self._morph_handoff_cb = None

        target_rect = self.rest_primary_rect()
        self._morph_active = True
        self._morph_mode = "in"
        self._morph_from_rect = QRectF(from_rect)
        self._morph_to_rect = QRectF(target_rect)
        self._morph_rect = QRectF(from_rect)
        self._morph_direction = 1 if direction >= 0 else -1
        self._morph_content_opacity = 0.0
        self._morph_content_offset_x = float(self._morph_direction) * 14.0
        self._morph_mitosis_scale = 0.0

        # Ensure glass is 100% opaque at exact handoff rect before showing (zero crossfade blink)
        self._set_visual_opacity(1.0)
        self._active_rects = [
            QRect(
                int(round(from_rect.x())),
                int(round(from_rect.y())),
                max(1, int(round(from_rect.width()))),
                max(1, int(round(from_rect.height()))),
            )
        ]
        self._apply_input_mask()
        self.morphChanged.emit()
        if not self.isVisible():
            self._is_hovered = False
            self.show()
        self._sync_kwin_effects()
        self.raise_()

        self._morph_anim.setDuration(max(60, int(duration_ms)))
        self._morph_anim.setEasingCurve(QEasingCurve.Type.OutQuart)
        self._morph_anim.setStartValue(0.0)
        self._morph_anim.setEndValue(1.0)
        self._morph_anim.start()

    def _on_morph_tick(self, t: float) -> None:
        if not self._morph_active:
            return
        u = max(0.0, min(1.0, float(t)))
        self._morph_rect = self._lerp_rect(self._morph_from_rect, self._morph_to_rect, u)
        if self._morph_mode == "out":
            self._morph_content_opacity = max(0.0, 1.0 - u * 1.15)
            self._morph_content_offset_x = -float(self._morph_direction) * 12.0 * u
            self._morph_mitosis_scale = max(0.0, 1.0 - u)
        elif self._morph_mode == "in":
            ct = max(0.0, min(1.0, (u - 0.12) / 0.88))
            self._morph_content_opacity = ct
            self._morph_content_offset_x = float(self._morph_direction) * 14.0 * (1.0 - ct)
            self._morph_mitosis_scale = u
        self.morphChanged.emit()

    def _on_morph_finished(self) -> None:
        mode = self._morph_mode
        cb = self._morph_handoff_cb
        final_rect = QRectF(self._morph_rect)
        self._morph_handoff_cb = None
        if mode == "out":
            self._morph_content_opacity = 0.0
            self.morphChanged.emit()
            if cb is not None:
                cb(final_rect)
            return
        if mode == "in":
            self.clear_morph()

    def set_summoned_top(self, on_top: bool) -> None:
        self._summoned_layer_top = bool(on_top)
        self._apply_desired_layer()

    def set_overlay_over_fullscreen(self, enabled: bool) -> None:
        """Promote this widget to Wayland LayerOverlay so it renders above fullscreen apps."""
        flag = bool(enabled)
        if flag == self._overlay_over_fullscreen:
            return
        self._overlay_over_fullscreen = flag
        self._apply_desired_layer()

    @Slot()
    def beginSystemMove(self) -> None:  # noqa: N802
        """Allow dragging the movable Settings Hub window natively under KWin Wayland."""
        try:
            self.startSystemMove()
        except Exception:
            pass

    @Slot(int)
    def beginSystemResize(self, edges_mask: int) -> None:  # noqa: N802
        """Allow resizing the Settings Hub window natively from edges/corners under Wayland."""
        try:
            edges = Qt.Edge(int(edges_mask))
            self.startSystemResize(edges)
        except Exception:
            pass

    @Slot(bool)
    def setHovered(self, hovered: bool) -> None:  # noqa: N802
        """Raise hovered widget to LayerOverlay so it sits above all apps & other widgets."""
        flag = bool(hovered)
        if flag == self._is_hovered:
            return
        self._is_hovered = flag
        self._apply_desired_layer()
        if flag:
            self.raise_()
        self.hoverChanged.emit(self.widget_id, flag)

    @Slot(bool)
    def setCompactMode(self, compact: bool) -> None:  # noqa: N802
        was_dynamic = self._dynamic_glass_mode()
        self._is_compact = bool(compact)
        self._apply_desired_layer()
        self._on_glass_mode_inputs_changed(was_dynamic)

    # ------------------------------------------------------------------
    # Wallpaper GLSL shader mode / over-app dynamic glass / appearance tokens
    # ------------------------------------------------------------------
    def _dynamic_glass_mode(self) -> bool:
        """True -> translucent frosted glass + KWin blur-behind; False -> Wallpaper GLSL refraction."""
        return (
            self.anchor == "center_overlay"
            or self._is_compact
            or self._over_app
            or not self._wallpaper_shader_enabled
        )

    def _on_glass_mode_inputs_changed(self, was_dynamic: bool) -> None:
        now_dynamic = self._dynamic_glass_mode()
        if now_dynamic != was_dynamic:
            self.dynamicGlassModeChanged.emit(now_dynamic)
        self._sync_kwin_effects()

    def _get_shadow_pad(self) -> int:
        return int(self._shadow_pad)

    shadowPad = Property(int, _get_shadow_pad, constant=True)

    def _get_wallpaper_shader_enabled(self) -> bool:
        return self._wallpaper_shader_enabled

    @Slot(bool)
    def setWallpaperShaderEnabled(self, enabled: bool) -> None:  # noqa: N802
        flag = bool(enabled)
        if flag == self._wallpaper_shader_enabled:
            return
        was_dynamic = self._dynamic_glass_mode()
        self._wallpaper_shader_enabled = flag
        self.wallpaperShaderEnabledChanged.emit(flag)
        self._on_glass_mode_inputs_changed(was_dynamic)

    wallpaperShaderEnabled = Property(
        bool,
        _get_wallpaper_shader_enabled,
        setWallpaperShaderEnabled,
        notify=wallpaperShaderEnabledChanged,
    )

    def _get_over_app(self) -> bool:
        return self._over_app

    @Slot(bool)
    def setOverApp(self, over_app: bool) -> None:  # noqa: N802
        flag = bool(over_app)
        if flag == self._over_app:
            return
        was_dynamic = self._dynamic_glass_mode()
        self._over_app = flag
        self.overAppChanged.emit(flag)
        self._on_glass_mode_inputs_changed(was_dynamic)

    overApp = Property(bool, _get_over_app, setOverApp, notify=overAppChanged)

    def _get_dynamic_glass_mode(self) -> bool:
        return self._dynamic_glass_mode()

    dynamicGlassMode = Property(bool, _get_dynamic_glass_mode, notify=dynamicGlassModeChanged)

    @Slot("QVariantMap")
    def applyAppearance(self, params: dict[str, Any]) -> None:  # noqa: N802
        """Apply live optical tokens (snake_case config keys or camelCase names)."""
        if not isinstance(params, dict):
            return
        if "wallpaper_mode" in params or "wallpaperShaderEnabled" in params:
            raw_mode = params.get("wallpaperShaderEnabled", params.get("wallpaper_mode"))
            if raw_mode is not None:
                self.setWallpaperShaderEnabled(bool(raw_mode))
        changed = False
        if "ui_style" in params or "uiStyle" in params:
            raw_style = str(params.get("ui_style", params.get("uiStyle", self._ui_style))).strip().lower()
            if raw_style in self._STYLE_MODE_MAP and raw_style != self._ui_style:
                self._ui_style = raw_style
                changed = True
        if "glass_light_mode" in params or "glassLightMode" in params:
            raw_glm = bool(params.get("glass_light_mode", params.get("glassLightMode", self._glass_light_mode)))
            if raw_glm != self._glass_light_mode:
                self._glass_light_mode = raw_glm
                changed = True
        if "neuro_edge_enabled" in params or "neuroEdgeEnabled" in params:
            raw_ne = bool(params.get("neuro_edge_enabled", params.get("neuroEdgeEnabled", self._neuro_edge_enabled)))
            if raw_ne != self._neuro_edge_enabled:
                self._neuro_edge_enabled = raw_ne
                changed = True
        if "surface_color_hex" in params or "surfaceColorHex" in params:
            raw_hex = str(params.get("surface_color_hex", params.get("surfaceColorHex", self._surface_color_hex))).strip().lower()
            if len(raw_hex) == 7 and raw_hex.startswith("#") and raw_hex != self._surface_color_hex:
                self._surface_color_hex = raw_hex
                changed = True
        for key_snake, key_camel, attr in (
            ("custom_theme_id", "customThemeId", "_custom_theme_id"),
            ("custom_panel_shader_url", "customPanelShaderUrl", "_custom_panel_shader_url"),
            ("custom_surface_shader_url", "customSurfaceShaderUrl", "_custom_surface_shader_url"),
            ("custom_panel_chrome_url", "customPanelChromeUrl", "_custom_panel_chrome_url"),
            ("custom_surface_chrome_url", "customSurfaceChromeUrl", "_custom_surface_chrome_url"),
            ("custom_overlay_image_url", "customOverlayImageUrl", "_custom_overlay_image_url"),
        ):
            if key_snake in params or key_camel in params:
                nv = str(params.get(key_camel, params.get(key_snake, "")) or "").strip()
                if getattr(self, attr) != nv:
                    setattr(self, attr, nv)
                    changed = True
        if "custom_overlay_opacity" in params or "customOverlayOpacity" in params:
            try:
                ov = max(0.0, min(1.0, float(params.get("customOverlayOpacity", params.get("custom_overlay_opacity", 0.0)))))
                if abs(self._custom_overlay_opacity - ov) > 1e-6:
                    self._custom_overlay_opacity = ov
                    changed = True
            except (TypeError, ValueError):
                pass
        for key, value in params.items():
            name = self._APPEARANCE_KEY_ALIASES.get(key, key)
            if name not in self._appearance:
                continue
            try:
                num = float(value)
            except (TypeError, ValueError):
                continue
            if not math.isfinite(num):
                continue
            lo, hi = self._APPEARANCE_LIMITS[name]
            num = max(lo, min(hi, num))
            if abs(self._appearance[name] - num) > 1e-9:
                self._appearance[name] = num
                changed = True
        if changed:
            self.appearanceChanged.emit()
            self._sync_kwin_effects()

    def _get_appearance_params(self) -> dict[str, Any]:
        out: dict[str, Any] = dict(self._appearance)
        out["effectiveInnerRadiusScale"] = self._get_effective_inner_radius_scale()
        out["uiStyle"] = self._ui_style
        out["styleMode"] = self._get_style_mode()
        out["neuroEdgeEnabled"] = self._neuro_edge_enabled
        out["surfaceColorHex"] = self._surface_color_hex
        out["isLightMode"] = self._get_is_light_mode()
        out["wallpaperShaderEnabled"] = self._wallpaper_shader_enabled
        out["overApp"] = self._over_app
        return out

    appearanceParams = Property("QVariantMap", _get_appearance_params, notify=appearanceChanged)

    def _get_ui_style(self) -> str:
        return self._ui_style

    def _get_style_mode(self) -> int:
        return int(self._STYLE_MODE_MAP.get(self._ui_style, 0))

    def _get_neuro_edge_enabled(self) -> bool:
        return bool(self._neuro_edge_enabled)

    def _get_neuro_edge_intensity(self) -> float:
        return float(self._appearance["neuroEdgeIntensity"])

    def _get_neuro_panel_tone(self) -> float:
        return float(self._appearance["neuroPanelTone"])

    def _get_neuro_shadow_strength(self) -> float:
        return float(self._appearance["neuroShadowStrength"])

    def _get_effective_neuro_intensity(self) -> float:
        if self._ui_style == "tactile_soft":
            return max(0.35, float(self._appearance["neuroEdgeIntensity"])) if self._neuro_edge_enabled else 0.35
        return float(self._appearance["neuroEdgeIntensity"]) if self._neuro_edge_enabled else 0.0

    def _get_surface_color_hex(self) -> str:
        return self._surface_color_hex

    def _get_surface_color(self) -> QColor:
        c = QColor(self._surface_color_hex)
        if not c.isValid():
            c = QColor(20, 28, 40)
        c.setAlphaF(max(0.0, min(1.0, float(self._appearance["surfaceOpacity"]))))
        return c

    def _get_surface_opacity(self) -> float:
        return float(self._appearance["surfaceOpacity"])

    def _get_grain_strength(self) -> float:
        return float(self._appearance["grainStrength"])

    def _get_bg_blur(self) -> float:
        return float(self._appearance["bgBlur"])

    def _get_edge_blur(self) -> float:
        return float(self._appearance["edgeBlur"])

    def _get_saturation(self) -> float:
        return float(self._appearance["saturation"])

    def _get_contrast(self) -> float:
        return float(self._appearance["contrast"])

    def _get_glass_gain(self) -> float:
        return float(self._appearance["glassGain"])

    def _get_wallpaper_radius(self) -> float:
        return float(self._appearance["wallpaperRadiusPx"])

    def _get_compact_radius(self) -> float:
        return float(self._appearance["compactRadiusPx"])

    def _get_inner_radius_scale(self) -> float:
        return float(self._appearance["innerRadiusScale"])

    def _get_effective_inner_radius_scale(self) -> float:
        raw = float(self._appearance["innerRadiusScale"])
        if raw >= 0.0:
            return max(0.0, min(1.5, raw))
        outer = float(self._appearance["wallpaperRadiusPx"])
        return max(0.0, min(1.0, outer / 20.0))

    def _get_custom_theme_id(self) -> str:
        return self._custom_theme_id

    def _get_custom_panel_shader_url(self) -> str:
        return self._custom_panel_shader_url

    def _get_custom_surface_shader_url(self) -> str:
        return self._custom_surface_shader_url

    def _get_custom_panel_chrome_url(self) -> str:
        return self._custom_panel_chrome_url

    def _get_custom_surface_chrome_url(self) -> str:
        return self._custom_surface_chrome_url

    def _get_custom_overlay_image_url(self) -> str:
        return self._custom_overlay_image_url

    def _get_custom_overlay_opacity(self) -> float:
        return float(self._custom_overlay_opacity)

    def _get_glass_light_mode(self) -> bool:
        return bool(self._glass_light_mode)

    def _get_is_light_mode(self) -> bool:
        if self._ui_style == "glassy":
            if self._glass_light_mode or float(self._appearance.get("glassGain", 0.65)) > 1.05:
                return True
        return is_light_surface_color(
            self._surface_color_hex,
            panel_tone=float(self._appearance.get("neuroPanelTone", 0.0)),
            ui_style=self._ui_style,
            neuro_enabled=self._neuro_edge_enabled,
        )

    def _get_text_primary(self) -> QColor:
        return QColor("#090E1A") if self._get_is_light_mode() else QColor("#F8FAFC")

    def _get_text_secondary(self) -> QColor:
        return QColor("#141C2B") if self._get_is_light_mode() else QColor("#CBD5E1")

    def _get_text_muted(self) -> QColor:
        return QColor("#263245") if self._get_is_light_mode() else QColor("#94A3B8")

    def _get_divider_color(self) -> QColor:
        return QColor(15, 23, 42, 36) if self._get_is_light_mode() else QColor(255, 255, 255, 36)

    def _get_adaptive_accent(self) -> QColor:
        base = QColor("#e8c02e")
        if self._theme_tokens is not None and hasattr(self._theme_tokens, "accentColor"):
            cand = self._theme_tokens.accentColor
            if isinstance(cand, QColor) and cand.isValid():
                base = cand
        return adapt_accent_for_light_mode(base) if self._get_is_light_mode() else base

    @Slot(QColor, result=QColor)
    def adaptColorForLightMode(self, color: QColor) -> QColor:  # noqa: N802
        return adapt_accent_for_light_mode(color) if self._get_is_light_mode() else QColor(color)

    uiStyle = Property(str, _get_ui_style, notify=appearanceChanged)
    styleMode = Property(int, _get_style_mode, notify=appearanceChanged)
    glassLightMode = Property(bool, _get_glass_light_mode, notify=appearanceChanged)
    isLightMode = Property(bool, _get_is_light_mode, notify=appearanceChanged)
    textPrimary = Property(QColor, _get_text_primary, notify=appearanceChanged)
    textSecondary = Property(QColor, _get_text_secondary, notify=appearanceChanged)
    textMuted = Property(QColor, _get_text_muted, notify=appearanceChanged)
    dividerColor = Property(QColor, _get_divider_color, notify=appearanceChanged)
    adaptiveAccent = Property(QColor, _get_adaptive_accent, notify=appearanceChanged)
    neuroEdgeEnabled = Property(bool, _get_neuro_edge_enabled, notify=appearanceChanged)
    neuroEdgeIntensity = Property(float, _get_neuro_edge_intensity, notify=appearanceChanged)
    neuroPanelTone = Property(float, _get_neuro_panel_tone, notify=appearanceChanged)
    neuroShadowStrength = Property(float, _get_neuro_shadow_strength, notify=appearanceChanged)
    effectiveNeuroIntensity = Property(float, _get_effective_neuro_intensity, notify=appearanceChanged)
    surfaceColorHex = Property(str, _get_surface_color_hex, notify=appearanceChanged)
    surfaceColor = Property(QColor, _get_surface_color, notify=appearanceChanged)
    surfaceOpacity = Property(float, _get_surface_opacity, notify=appearanceChanged)
    grainStrength = Property(float, _get_grain_strength, notify=appearanceChanged)
    bgBlur = Property(float, _get_bg_blur, notify=appearanceChanged)
    edgeBlur = Property(float, _get_edge_blur, notify=appearanceChanged)
    saturation = Property(float, _get_saturation, notify=appearanceChanged)
    contrast = Property(float, _get_contrast, notify=appearanceChanged)
    glassGain = Property(float, _get_glass_gain, notify=appearanceChanged)
    wallpaperRadiusPx = Property(float, _get_wallpaper_radius, notify=appearanceChanged)
    compactRadiusPx = Property(float, _get_compact_radius, notify=appearanceChanged)
    innerRadiusScale = Property(float, _get_inner_radius_scale, notify=appearanceChanged)
    effectiveInnerRadiusScale = Property(float, _get_effective_inner_radius_scale, notify=appearanceChanged)
    customThemeId = Property(str, _get_custom_theme_id, notify=appearanceChanged)
    customPanelShaderUrl = Property(str, _get_custom_panel_shader_url, notify=appearanceChanged)
    customSurfaceShaderUrl = Property(str, _get_custom_surface_shader_url, notify=appearanceChanged)
    customPanelChromeUrl = Property(str, _get_custom_panel_chrome_url, notify=appearanceChanged)
    customSurfaceChromeUrl = Property(str, _get_custom_surface_chrome_url, notify=appearanceChanged)
    customOverlayImageUrl = Property(str, _get_custom_overlay_image_url, notify=appearanceChanged)
    customOverlayOpacity = Property(float, _get_custom_overlay_opacity, notify=appearanceChanged)

    @Slot(bool)
    def setKeyboardInteractive(self, interactive: bool) -> None:  # noqa: N802
        """Switch to KeyboardInteractivityOnDemand only when typing in AI/Mail/Settings."""
        flag = bool(interactive)
        if flag == self._keyboard_interactive:
            return
        self._keyboard_interactive = flag
        self.setProperty(
            "layerShellKeyboardInteractivity",
            "on_demand" if flag else "none",
        )
        if self._layer_shell_bound and _WAYLAND_BRIDGE is not None:
            ptr = qobject_cpp_ptr(self)
            if ptr is not None:
                _WAYLAND_BRIDGE.sw_set_keyboard_interactivity(
                    ptr, _KB_ON_DEMAND if flag else _KB_NONE
                )
        if self.anchor != "center_overlay":
            old_flags = self.flags()
            flags = old_flags
            if flag:
                flags &= ~Qt.WindowType.WindowDoesNotAcceptFocus
            else:
                flags |= Qt.WindowType.WindowDoesNotAcceptFocus
            if flags != old_flags:
                self.setFlags(flags)

    @property
    def fullscreen_passthrough(self) -> bool:
        return self._fullscreen_passthrough

    @Slot(bool)
    def setFullscreenPassthrough(self, passthrough: bool) -> None:  # noqa: N802
        """Make the Wayland surface completely click/hover-transparent over fullscreen games."""
        flag = bool(passthrough)
        if flag == self._fullscreen_passthrough:
            return
        self._fullscreen_passthrough = flag
        if self.anchor not in ("center_overlay", "fullscreen_overlay"):
            has_flag = bool(self.flags() & Qt.WindowType.WindowTransparentForInput)
            if has_flag != flag:
                self.setFlag(Qt.WindowType.WindowTransparentForInput, flag)
        self._apply_input_mask()
        self._sync_kwin_effects()

    @Slot("QVariantList")
    def updateInputRects(self, rects: list[dict[str, Any]]) -> None:  # noqa: N802
        """Update Single-Surface Mitosis input region from active QML panel rectangles."""
        parsed: list[QRect] = []
        for r in rects:
            if isinstance(r, QRect):
                if not r.isEmpty():
                    parsed.append(r)
            elif isinstance(r, dict):
                w = int(round(float(r.get("width", r.get("w", 0)))))
                h = int(round(float(r.get("height", r.get("h", 0)))))
                if w > 0 and h > 0:
                    x = int(round(float(r.get("x", 0))))
                    y = int(round(float(r.get("y", 0))))
                    parsed.append(QRect(x, y, w, h))
        if parsed == self._active_rects:
            return
        self._active_rects = parsed
        self._apply_input_mask()
        self._sync_kwin_effects()

    def _apply_input_mask(self) -> None:
        if self.anchor in ("center_overlay", "fullscreen_overlay"):
            w = max(1, int(self.width()))
            h = max(1, int(self.height()))
            self.setMask(QRegion(0, 0, w, h))
            return
        if self._fullscreen_passthrough:
            self.setMask(QRegion())
            return
        # QML rects are logical-surface coordinates; the window adds the shadow bleed margin
        pad = self._shadow_pad
        region = QRegion()
        for rect in self._active_rects:
            region = region.united(QRegion(rect.translated(pad, pad)))
        self.setMask(region)

    def _sync_kwin_effects(self) -> None:
        """Explicitly disable KWin compositor blur/contrast effects on all surfaces.

        Shapeless renders its optical glass, frosted substrate, curved bevel refraction,
        and Gaussian shadow 100% natively in ``glass_mitosis.frag.qsb`` so the app never
        inherits KDE/KWin-specific glass plugins and looks identical across compositors.
        """
        self.setProperty("kwinBlurEnabled", False)
        self.setProperty(
            "kwinBackgroundContrast",
            {
                "enabled": False,
                "contrast": 1.0,
                "intensity": 1.0,
                "saturation": 1.0,
            },
        )
        if _WAYLAND_BRIDGE is None or not is_wayland_platform():
            return
        ptr = qobject_cpp_ptr(self)
        if ptr is None:
            return
        _WAYLAND_BRIDGE.sw_set_kwin_effects(ptr, 0, 1.0, 1.0, 1.0, None, 0)

    # ------------------------------------------------------------------
    # Native KWin 6 Shapeless Liquid Glass Plugin Handoff (0-frame 144Hz)
    # ------------------------------------------------------------------
    def wayland_surface_id(self) -> int:
        """Return the client wl_surface Wayland object ID for exact KWin window matching."""
        if _WAYLAND_BRIDGE is None or not hasattr(_WAYLAND_BRIDGE, "sw_get_wl_surface_id"):
            return 0
        if not is_wayland_platform():
            return 0
        ptr = qobject_cpp_ptr(self)
        if ptr is None:
            return 0
        try:
            return int(_WAYLAND_BRIDGE.sw_get_wl_surface_id(ptr))
        except Exception:
            return 0

    def _compositor_match_hint(self) -> str:
        if self.anchor == "center_overlay":
            return "Shapeless Settings"
        return f"shapeless-widget:{self.widget_id}"

    def set_kwin_glass_client(self, client: Any) -> None:
        self._kwin_glass_client = client
        self._push_compositor_glass_state()

    def _get_compositor_glass_active(self) -> bool:
        return bool(self._compositor_glass_enabled and self.anchor != "fullscreen_overlay")

    def set_compositor_glass_enabled(self, enabled: bool) -> None:
        flag = bool(enabled) and (self.anchor != "fullscreen_overlay")
        if flag == self._compositor_glass_enabled:
            if flag:
                self._push_compositor_glass_state()
            return
        self._compositor_glass_enabled = flag
        self.compositorGlassChanged.emit(flag)
        if flag:
            self._push_compositor_glass_state()
        elif self._kwin_glass_client is not None:
            self._kwin_glass_client.remove_window(self.widget_id)

    compositorGlassActive = Property(
        bool, _get_compositor_glass_active, notify=compositorGlassChanged
    )

    @Slot("QVariantMap")
    def syncCompositorGlass(self, state: dict[str, Any]) -> None:  # noqa: N802
        """Receive live RefractivePanel SDF & optical uniforms from QML and push to KWin."""
        if isinstance(state, dict):
            self._last_glass_panel_state = dict(state)
        self._push_compositor_glass_state()

    def _push_compositor_glass_state(self) -> None:
        client = self._kwin_glass_client
        if client is None or not self._compositor_glass_enabled or self.anchor == "fullscreen_overlay":
            return
        if not self.isVisible():
            client.remove_window(self.widget_id)
            return

        st = self._last_glass_panel_state
        pad = float(self._shadow_pad)
        w = max(1.0, float(self.width()) - 2.0 * pad)
        h = max(1.0, float(self.height()) - 2.0 * pad)

        def _rect4(key: str, default: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
            raw = st.get(key)
            if isinstance(raw, (list, tuple)) and len(raw) >= 4:
                try:
                    return (float(raw[0]), float(raw[1]), float(raw[2]), float(raw[3]))
                except (TypeError, ValueError):
                    pass
            return default

        rect1 = _rect4("rect1", (pad, pad, w, h))
        rect2 = _rect4("rect2", (0.0, 0.0, 0.0, 0.0))
        rect3 = _rect4("rect3", (0.0, 0.0, 0.0, 0.0))
        tint = _rect4("tintRgba", (0.08, 0.09, 0.14, 0.22))

        panel_opacity = float(st.get("opacity", 1.0))
        effective_opacity = max(0.0, min(1.0, self._visual_opacity * panel_opacity))
        corner_radius = float(
            st.get(
                "cornerRadius",
                self._get_compact_radius() if self._is_compact else self._get_wallpaper_radius(),
            )
        )

        surf_c = self._get_surface_color()
        surface_rgba = _rect4(
            "surfaceRgba",
            (surf_c.redF(), surf_c.greenF(), surf_c.blueF(), surf_c.alphaF()),
        )
        client.push_window_glass(
            widget_id=self.widget_id,
            pid=os.getpid(),
            surface_id=self.wayland_surface_id(),
            match_hint=self._compositor_match_hint(),
            enabled=bool(st.get("visible", True)) and effective_opacity > 0.001,
            opacity=effective_opacity,
            corner_radius=corner_radius,
            mitosis_k=float(st.get("mitosisK", 0.0)),
            shadow_pad=float(st.get("shadowPad", pad)),
            bg_blur=float(st.get("bgBlur", self._get_bg_blur())),
            edge_blur=float(st.get("edgeBlur", self._get_edge_blur())),
            saturation=float(st.get("saturation", self._get_saturation())),
            contrast=float(st.get("contrast", self._get_contrast())),
            gain=float(st.get("gain", self._get_glass_gain())),
            light_power=float(st.get("lightPower", 3.0)),
            rect1=rect1,
            rect2=rect2,
            rect3=rect3,
            tint_rgba=tint,
            style_mode=int(st.get("styleMode", self._get_style_mode())),
            neuro_intensity=float(st.get("neuroIntensity", self._get_effective_neuro_intensity())),
            neuro_panel_tone=float(st.get("neuroPanelTone", self._get_neuro_panel_tone())),
            neuro_shadow_strength=float(st.get("neuroShadowStrength", self._get_neuro_shadow_strength())),
            surface_rgba=surface_rgba,
            grain_strength=float(st.get("grainStrength", self._get_grain_strength())),
        )
