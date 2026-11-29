"""KDE Plasma Accent Watcher, Wallpaper Palette Fallback & Exact Bubble Color Math.

Mathematical derivation for User Chat Bubbles (verified on reference KDE accent #e8c02e):
- Fill RGBA: round(255 * 0.409 * (C_kde / 255.0) ** 1.70), alpha=192 -> (89, 64, 6, 192)
- Outline RGBA: HSV (H - 1.12 deg, S * 0.8462, V * 0.9784), alpha=255 -> (227, 191, 73, 255)
- AI Companion Fixed Violet Bubble: Fill (50, 17, 79, 206), Outline (160, 156, 240, 255)
"""
from __future__ import annotations

import colorsys
import configparser
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PySide6.QtCore import QFileSystemWatcher, QObject, Property, Signal
from PySide6.QtGui import QColor

logger = logging.getLogger(__name__)

REFERENCE_KDE_ACCENT: tuple[int, int, int] = (232, 192, 46)  # #e8c02e
AI_BUBBLE_FILL_RGBA: tuple[int, int, int, int] = (50, 17, 79, 206)
AI_BUBBLE_OUTLINE_RGBA: tuple[int, int, int, int] = (160, 156, 240, 255)
AI_INPUT_FILL_RGBA: tuple[int, int, int, int] = (24, 24, 42, 218)
AI_INPUT_OUTLINE_RGBA: tuple[int, int, int, int] = (165, 180, 252, 255)


def derive_user_bubble_colors(rgb0: tuple[int, int, int]) -> dict[str, Any]:
    """Derive translucent user bubble fill & specular rim from any KDE RGB accent."""
    r0, g0, b0 = (max(0, min(255, int(c))) for c in rgb0)

    # 1. Exact RGB Gamma-Gain Fill Formula (gamma=1.70, k=0.409, alpha=192)
    fill_r = round(255.0 * 0.409 * ((r0 / 255.0) ** 1.70))
    fill_g = round(255.0 * 0.409 * ((g0 / 255.0) ** 1.70))
    fill_b = round(255.0 * 0.409 * ((b0 / 255.0) ** 1.70))
    fill_rgba = (fill_r, fill_g, fill_b, 192)

    # 2. Exact HSV Specular Rim Outline Formula (dH=-1.12 deg, S*0.8462, V*0.9784, alpha=255)
    h0, s0, v0 = colorsys.rgb_to_hsv(r0 / 255.0, g0 / 255.0, b0 / 255.0)
    ho = ((h0 * 360.0 - 1.12) % 360.0) / 360.0
    so = min(1.0, max(0.0, s0 * 0.8462))
    vo = min(1.0, max(0.0, v0 * 0.9784))
    ro, go, bo = colorsys.hsv_to_rgb(ho, so, vo)
    outline_rgba = (round(ro * 255.0), round(go * 255.0), round(bo * 255.0), 255)

    return {
        "kde_accent_rgb": (r0, g0, b0),
        "kde_accent_hex": f"#{r0:02x}{g0:02x}{b0:02x}",
        "fill_rgba": fill_rgba,
        "fill_hex": f"#{fill_r:02x}{fill_g:02x}{fill_b:02x}",
        "outline_rgba": outline_rgba,
        "outline_hex": f"#{outline_rgba[0]:02x}{outline_rgba[1]:02x}{outline_rgba[2]:02x}",
    }


def parse_kdeglobals_accent(kdeglobals_path: Path | None = None) -> tuple[int, int, int] | None:
    """Read KDE Plasma 6 AccentColor or Colors:Selection BackgroundNormal from kdeglobals."""
    path = kdeglobals_path or (Path.home() / ".config" / "kdeglobals")
    if not path.exists():
        return None
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    try:
        parser.read(path, encoding="utf-8")
    except Exception:
        return None

    candidates = [
        ("General", "AccentColor"),
        ("Colors:Selection", "BackgroundNormal"),
        ("WM", "activeBackground"),
    ]
    for section, option in candidates:
        if parser.has_option(section, option):
            raw = parser.get(section, option).strip()
            parts = [p.strip() for p in raw.split(",")]
            if len(parts) >= 3:
                try:
                    return (int(parts[0]), int(parts[1]), int(parts[2]))
                except ValueError:
                    continue
    return None


def parse_gtk_accent(gtk_css_path: Path | None = None) -> tuple[int, int, int] | None:
    """Read accent_color / theme_selected_bg_color from ~/.config/gtk-4.0/colors.css."""
    path = gtk_css_path or (Path.home() / ".config" / "gtk-4.0" / "colors.css")
    if not path.exists():
        return None
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return None
    m = re.search(
        r"@define-color\s+(?:accent_color|accent_bg_color|theme_selected_bg_color)\s+#([0-9a-fA-F]{6})",
        text,
    )
    if not m:
        return None
    hx = m.group(1)
    return (int(hx[0:2], 16), int(hx[2:4], 16), int(hx[4:6], 16))


def extract_wallpaper_accent(image_path: Path) -> tuple[int, int, int] | None:
    """Extract the most vibrant dominant accent color from a wallpaper via Pillow + NumPy."""
    if not image_path.exists():
        return None
    try:
        import numpy as np
        from PIL import Image

        with Image.open(image_path) as im:
            small = im.convert("RGB").resize((64, 64))
            arr = np.asarray(small, dtype=np.float32).reshape(-1, 3) / 255.0
        # Score pixels by saturation * value to avoid muddy grays/blacks
        cmax = arr.max(axis=1)
        cmin = arr.min(axis=1)
        delta = cmax - cmin
        sat = np.where(cmax > 1e-4, delta / np.maximum(cmax, 1e-4), 0.0)
        vibrance = sat * cmax
        top_idx = np.argsort(vibrance)[-128:]
        mean_rgb = arr[top_idx].mean(axis=0) * 255.0
        return (round(float(mean_rgb[0])), round(float(mean_rgb[1])), round(float(mean_rgb[2])))
    except Exception:
        logger.debug("Wallpaper accent extraction failed for %s", image_path, exc_info=True)
        return None


@dataclass(frozen=True)
class ThemePaletteSnapshot:
    kde_accent_rgb: tuple[int, int, int]
    user_bubble_fill: tuple[int, int, int, int]
    user_bubble_outline: tuple[int, int, int, int]
    ai_bubble_fill: tuple[int, int, int, int] = AI_BUBBLE_FILL_RGBA
    ai_bubble_outline: tuple[int, int, int, int] = AI_BUBBLE_OUTLINE_RGBA
    ai_input_fill: tuple[int, int, int, int] = AI_INPUT_FILL_RGBA
    ai_input_outline: tuple[int, int, int, int] = AI_INPUT_OUTLINE_RGBA


class ThemeTokens(QObject):
    """Live Qt QObject exposed as ``ThemeTokens`` in QML context."""

    paletteChanged = Signal()

    def __init__(
        self,
        kdeglobals_path: Path | None = None,
        gtk_css_path: Path | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._kdeglobals_path = kdeglobals_path or (Path.home() / ".config" / "kdeglobals")
        self._gtk_css_path = gtk_css_path or (Path.home() / ".config" / "gtk-4.0" / "colors.css")
        self._snapshot = self._compute_snapshot(self._resolve_accent())
        self._watcher: QFileSystemWatcher | None = None

    def start_watching(self) -> None:
        if self._watcher is not None:
            return
        self._watcher = QFileSystemWatcher(self)
        watch_paths = [str(p) for p in (self._kdeglobals_path, self._gtk_css_path) if p.exists()]
        if watch_paths:
            self._watcher.addPaths(watch_paths)
        self._watcher.fileChanged.connect(self._on_file_changed)

    def _on_file_changed(self, path: str) -> None:
        # KDE writes kdeglobals atomically via rename; re-add path if it exists.
        if self._watcher is not None and Path(path).exists():
            if path not in self._watcher.files():
                self._watcher.addPath(path)
        self.refresh()

    def _resolve_accent(self, wallpaper_path: Path | None = None) -> tuple[int, int, int]:
        accent = parse_kdeglobals_accent(self._kdeglobals_path)
        if accent is None:
            accent = parse_gtk_accent(self._gtk_css_path)
        if accent is None and wallpaper_path is not None:
            accent = extract_wallpaper_accent(wallpaper_path)
        return accent or REFERENCE_KDE_ACCENT

    @staticmethod
    def _compute_snapshot(rgb0: tuple[int, int, int]) -> ThemePaletteSnapshot:
        derived = derive_user_bubble_colors(rgb0)
        return ThemePaletteSnapshot(
            kde_accent_rgb=derived["kde_accent_rgb"],
            user_bubble_fill=derived["fill_rgba"],
            user_bubble_outline=derived["outline_rgba"],
        )

    def set_accent_rgb(self, rgb0: tuple[int, int, int]) -> None:
        new_snap = self._compute_snapshot(rgb0)
        if new_snap != self._snapshot:
            self._snapshot = new_snap
            self.paletteChanged.emit()

    def refresh(self, wallpaper_path: Path | None = None) -> ThemePaletteSnapshot:
        self.set_accent_rgb(self._resolve_accent(wallpaper_path))
        return self._snapshot

    @property
    def snapshot(self) -> ThemePaletteSnapshot:
        return self._snapshot

    @Property(QColor, notify=paletteChanged)
    def accentColor(self) -> QColor:
        r, g, b = self._snapshot.kde_accent_rgb
        return QColor(r, g, b, 255)

    @Property(QColor, notify=paletteChanged)
    def userBubbleFill(self) -> QColor:
        return QColor(*self._snapshot.user_bubble_fill)

    @Property(QColor, notify=paletteChanged)
    def userBubbleOutline(self) -> QColor:
        return QColor(*self._snapshot.user_bubble_outline)

    @Property(QColor, notify=paletteChanged)
    def aiBubbleFill(self) -> QColor:
        return QColor(*self._snapshot.ai_bubble_fill)

    @Property(QColor, notify=paletteChanged)
    def aiBubbleOutline(self) -> QColor:
        return QColor(*self._snapshot.ai_bubble_outline)

    @Property(QColor, notify=paletteChanged)
    def aiInputFill(self) -> QColor:
        return QColor(*self._snapshot.ai_input_fill)

    @Property(QColor, notify=paletteChanged)
    def aiInputOutline(self) -> QColor:
        return QColor(*self._snapshot.ai_input_outline)

