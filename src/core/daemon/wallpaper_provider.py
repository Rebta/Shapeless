"""Active Desktop Wallpaper & Live Behind-Widget Screen Backdrop Provider.

Supplies cropped wallpaper OR live pre-show behind-widget screen captures as
``image://wallpaper/<widget_id>?rev=<n>`` so ``glass_mitosis.frag.qsb`` can perform
100% native real-time blur, Snell/lens refraction, RGB chromatic fringing, and Oklab
saturation over actual behind-panel windows without inheriting any KWin blur plugin.

Capture backends (automatic, zero prompts):
1. KDE Plasma 6 Wayland: ``org.kde.KWin.ScreenShot2.CaptureArea`` (~4 ms raw capture).
2. wlroots Wayland (Hyprland/Sway/River/Wayfire/Niri): ``grim -g X,Y WxH -t ppm -``.
3. Fallback (headless/offscreen/desktop): cropped static desktop wallpaper.
"""
from __future__ import annotations

import asyncio
import fcntl
import logging
import os
import re
import shutil
import time
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter, QRegion
from PySide6.QtQuick import QQuickImageProvider

logger = logging.getLogger(__name__)


def _edge_clamp_capture(
    captured: QImage,
    captured_rect: QRect,
    requested_rect: QRect,
) -> QImage:
    """Place ``captured`` (at ``captured_rect``) into ``requested_rect``, edge-clamping margins."""
    if captured.isNull():
        return captured
    if captured_rect == requested_rect and captured.size() == requested_rect.size():
        return captured

    src = captured
    if src.size() != captured_rect.size():
        src = src.scaled(
            captured_rect.size(),
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )

    out = QImage(requested_rect.size(), QImage.Format.Format_RGBA8888)
    out.fill(Qt.GlobalColor.black)
    painter = QPainter(out)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)

    ox = captured_rect.left() - requested_rect.left()
    oy = captured_rect.top() - requested_rect.top()
    cw, ch = src.width(), src.height()
    rw, rh = requested_rect.width(), requested_rect.height()

    # Main captured interior
    painter.drawImage(QRect(ox, oy, cw, ch), src, QRect(0, 0, cw, ch))
    # Edge-clamp any out-of-screen shadow bleed margin so refraction never samples black bars
    if ox > 0:
        painter.drawImage(QRect(0, oy, ox, ch), src, QRect(0, 0, 1, ch))
    if ox + cw < rw:
        painter.drawImage(QRect(ox + cw, oy, rw - (ox + cw), ch), src, QRect(cw - 1, 0, 1, ch))
    if oy > 0:
        painter.drawImage(QRect(ox, 0, cw, oy), src, QRect(0, 0, cw, 1))
    if oy + ch < rh:
        painter.drawImage(QRect(ox, oy + ch, cw, rh - (oy + ch)), src, QRect(0, ch - 1, cw, 1))
    # Four corners
    if ox > 0 and oy > 0:
        painter.drawImage(QRect(0, 0, ox, oy), src, QRect(0, 0, 1, 1))
    if ox + cw < rw and oy > 0:
        painter.drawImage(QRect(ox + cw, 0, rw - (ox + cw), oy), src, QRect(cw - 1, 0, 1, 1))
    if ox > 0 and oy + ch < rh:
        painter.drawImage(QRect(0, oy + ch, ox, rh - (oy + ch)), src, QRect(0, ch - 1, 1, 1))
    if ox + cw < rw and oy + ch < rh:
        painter.drawImage(
            QRect(ox + cw, oy + ch, rw - (ox + cw), rh - (oy + ch)),
            src,
            QRect(cw - 1, ch - 1, 1, 1),
        )
    painter.end()
    return out


_F_SETPIPE_SZ = 1031
_PIPE_BUFFER_BYTES = 1048576  # 1 MiB (4x lower CaptureWindow jitter on 2K/4K frames)


def _configure_large_pipe(fd: int) -> None:
    try:
        fcntl.fcntl(fd, _F_SETPIPE_SZ, _PIPE_BUFFER_BYTES)
    except OSError:
        pass


def _read_pipe_all(fd: int) -> bytes:
    buf = bytearray()
    try:
        while True:
            chunk = os.read(fd, 1048576)
            if not chunk:
                break
            buf.extend(chunk)
    finally:
        try:
            os.close(fd)
        except OSError:
            pass
    return bytes(buf)


def detect_kde_wallpaper_path(appletsrc_path: Path | None = None) -> Path | None:
    """Parse ~/.config/plasma-org.kde.plasma.desktop-appletsrc for the active wallpaper."""
    path = appletsrc_path or (Path.home() / ".config" / "plasma-org.kde.plasma.desktop-appletsrc")
    if not path.exists():
        return None
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None

    # Find Wallpaper/org.kde.image/General -> Image=...
    blocks = re.split(r"(?m)^\[", text)
    for block in blocks:
        if "org.kde.image" not in block:
            continue
        m = re.search(r"(?m)^Image=(.+)$", block)
        if not m:
            continue
        raw = m.group(1).strip()
        if raw.startswith("file://"):
            raw = unquote(raw[7:])
        candidate = Path(raw)
        if candidate.is_file():
            return candidate
        if candidate.is_dir():
            # KDE Wallpaper package folder -> look inside contents/images/
            imgs = sorted((candidate / "contents" / "images").glob("*.*"))
            if imgs:
                return imgs[-1]
    return None


def _make_fallback_wallpaper(width: int = 2560, height: int = 1440) -> QImage:
    """Deep starry slate gradient used when no KDE wallpaper file is accessible."""
    img = QImage(width, height, QImage.Format.Format_RGBA8888)
    painter = QPainter(img)
    grad = QLinearGradient(0, 0, width, height)
    grad.setColorAt(0.0, QColor(18, 22, 38))
    grad.setColorAt(0.5, QColor(32, 26, 56))
    grad.setColorAt(1.0, QColor(14, 24, 34))
    painter.fillRect(0, 0, width, height, grad)
    painter.end()
    return img


class WallpaperProvider(QQuickImageProvider):
    """Supplies cropped wallpaper regions as ``image://wallpaper/<widget_id>`` to QML."""

    def __init__(
        self,
        screen_size: tuple[int, int] = (2560, 1440),
        appletsrc_path: Path | None = None,
    ) -> None:
        super().__init__(QQuickImageProvider.ImageType.Image)
        self._screen_size = screen_size
        self._appletsrc_path = appletsrc_path
        self._widget_rects: dict[str, QRect] = {}
        self._live_backdrops: dict[str, QImage] = {}
        self._live_backdrop_refs: dict[str, bytes] = {}
        # screen_name -> (timestamp, screen_geom, raw_bytes_ref, qimage)
        self._screen_backdrops: dict[str, tuple[float, QRect, bytes, QImage]] = {}
        self._wallpaper_path: Path | None = None
        self._scaled_wallpaper: QImage = _make_fallback_wallpaper(*screen_size)
        self._capture_bus: Any = None
        self._screenshot2_iface: Any = None
        self._screenshot2_failed: bool = False
        self._capture_lock: asyncio.Lock | None = None
        self._capture_lock_loop: asyncio.AbstractEventLoop | None = None
        # handle -> (timestamp, raw_bytes_ref, native_qimage, is_desktop)
        self._win_capture_cache: dict[str, tuple[float, bytes, QImage, bool]] = {}
        self.reload()

    def set_live_backdrop(self, widget_id: str, image: QImage, raw_ref: bytes | None = None) -> None:
        if not image.isNull():
            self._live_backdrops[widget_id] = image
            if raw_ref is not None:
                self._live_backdrop_refs[widget_id] = raw_ref
            else:
                self._live_backdrop_refs.pop(widget_id, None)

    def copy_live_backdrop(self, src_widget_id: str, dst_widget_id: str) -> bool:
        img = self._live_backdrops.get(src_widget_id)
        if img is None or img.isNull():
            return False
        self._live_backdrops[dst_widget_id] = img
        ref = self._live_backdrop_refs.get(src_widget_id)
        if ref is not None:
            self._live_backdrop_refs[dst_widget_id] = ref
        else:
            self._live_backdrop_refs.pop(dst_widget_id, None)
        return True

    def clear_live_backdrop(self, widget_id: str) -> None:
        self._live_backdrops.pop(widget_id, None)
        self._live_backdrop_refs.pop(widget_id, None)

    def has_screen_backdrop(self, screen_name: str) -> bool:
        entry = self._screen_backdrops.get(screen_name)
        return entry is not None and not entry[3].isNull()

    def activate_screen_backdrop(self, widget_id: str, screen_name: str) -> QRect | None:
        """Bind a pre-captured monitor texture onto ``widget_id`` for 0-upload GPU UV panning."""
        entry = self._screen_backdrops.get(screen_name)
        if entry is None or entry[3].isNull():
            return None
        self._live_backdrops[widget_id] = entry[3]
        self._live_backdrop_refs[widget_id] = entry[2]
        return QRect(entry[1])

    def has_live_backdrop(self, widget_id: str) -> bool:
        img = self._live_backdrops.get(widget_id)
        return img is not None and not img.isNull()

    def _get_capture_lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if self._capture_lock is None or self._capture_lock_loop is not loop:
            self._capture_lock = asyncio.Lock()
            self._capture_lock_loop = loop
        return self._capture_lock

    async def _ensure_screenshot2(self) -> Any:
        if self._screenshot2_iface is not None:
            return self._screenshot2_iface
        if self._screenshot2_failed:
            return None
        try:
            from dbus_next import BusType
            from dbus_next.aio import MessageBus

            bus = await MessageBus(bus_type=BusType.SESSION, negotiate_unix_fd=True).connect()
            intro = await bus.introspect("org.kde.KWin", "/org/kde/KWin/ScreenShot2")
            obj = bus.get_proxy_object("org.kde.KWin", "/org/kde/KWin/ScreenShot2", intro)
            iface = obj.get_interface("org.kde.KWin.ScreenShot2")
            self._capture_bus = bus
            self._screenshot2_iface = iface
            return iface
        except Exception:
            self._screenshot2_failed = True
            logger.debug("KWin ScreenShot2 unavailable; will try wlroots grim or wallpaper fallback", exc_info=True)
            return None

    async def _capture_area_kwin_raw(
        self,
        rect: QRect,
        *,
        hide_caller: bool = True,
    ) -> tuple[bytes, QImage] | None:
        """Fast KWin ScreenShot2 CaptureArea with native ``hide-caller-windows`` (zero feedback loop)."""
        iface = await self._ensure_screenshot2()
        if iface is None:
            return None
        from dbus_next import Variant

        r_fd, w_fd = os.pipe()
        _configure_large_pipe(w_fd)
        read_task = asyncio.create_task(asyncio.to_thread(_read_pipe_all, r_fd))
        try:
            meta = await asyncio.wait_for(
                iface.call_capture_area(
                    int(rect.x()),
                    int(rect.y()),
                    int(rect.width()),
                    int(rect.height()),
                    {
                        "native-resolution": Variant("b", False),
                        "hide-caller-windows": Variant("b", bool(hide_caller)),
                    },
                    w_fd,
                ),
                timeout=0.35,
            )
            os.close(w_fd)
            w_fd = -1
            raw = await asyncio.wait_for(read_task, timeout=0.45)
        except Exception:
            if w_fd >= 0:
                try:
                    os.close(w_fd)
                except OSError:
                    pass
            if not read_task.done():
                read_task.cancel()
            logger.debug("KWin ScreenShot2 CaptureArea failed", exc_info=True)
            return None

        try:
            w = int(meta["width"].value)
            h = int(meta["height"].value)
            stride = int(meta["stride"].value)
            fmt_val = int(meta["format"].value)
            if w <= 0 or h <= 0 or len(raw) < stride * h:
                return None
            qfmt = QImage.Format(fmt_val)
            img = QImage(raw, w, h, stride, qfmt)
            if img.isNull():
                return None
            return (raw, img)
        except Exception:
            logger.debug("Could not decode ScreenShot2 raw frame", exc_info=True)
            return None

    async def _capture_area_kwin(self, rect: QRect) -> QImage | None:
        res = await self._capture_area_kwin_raw(rect, hide_caller=True)
        if res is None:
            return None
        raw, img = res
        out = img.convertToFormat(QImage.Format.Format_RGBA8888)
        _ = raw
        return out

    async def capture_area_live(
        self,
        widget_id: str,
        global_rect: QRect,
        screen_geom: QRect | None = None,
        *,
        scale_factor: float = 1.0,
    ) -> bool:
        """Ultra-low-latency live capture behind a visible widget via KWin ``hide-caller-windows``.

        Captures ONLY the exact widget pixels (~1.6 ms for Clock/Music, ~7 ms for Settings Hub)
        directly from KWin's GPU compositor with all Shapeless windows excluded by PID.
        """
        if os.environ.get("QT_QPA_PLATFORM", "").strip().lower() in ("offscreen", "minimal"):
            return False
        if global_rect.isEmpty() or global_rect.width() <= 0 or global_rect.height() <= 0:
            return False

        cap_rect = QRect(global_rect)
        if screen_geom is not None and not screen_geom.isEmpty():
            cap_rect = cap_rect.intersected(screen_geom)
        if cap_rect.isEmpty():
            return False

        async with self._get_capture_lock():
            res = await self._capture_area_kwin_raw(cap_rect, hide_caller=True)
        if res is None:
            return False

        raw, img = res
        sf = max(0.25, min(1.0, float(scale_factor)))
        if cap_rect == global_rect and img.size() == global_rect.size() and sf >= 0.999:
            # Zero-copy fast path: keep `raw` alive alongside `img`
            self.set_live_backdrop(widget_id, img, raw_ref=raw)
            return True

        def _finalize_sync() -> QImage:
            aligned = _edge_clamp_capture(img, cap_rect, global_rect)
            if sf < 0.999:
                tw = max(2, int(round(global_rect.width() * sf)))
                th = max(2, int(round(global_rect.height() * sf)))
                aligned = aligned.scaled(
                    tw,
                    th,
                    Qt.AspectRatioMode.IgnoreAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            return aligned

        final_img = await asyncio.to_thread(_finalize_sync)
        _ = raw
        if final_img.isNull():
            return False
        self.set_live_backdrop(widget_id, final_img)
        return True

    async def capture_screen_backdrop(
        self,
        screen_name: str,
        screen_geom: QRect,
        *,
        ttl_s: float = 1.5,
        scale_factor: float = 0.5,
    ) -> bool:
        """Capture an entire monitor (excluding Shapeless windows) for 0-upload GPU drag panning."""
        if not screen_name or screen_geom.isEmpty():
            return False
        if os.environ.get("QT_QPA_PLATFORM", "").strip().lower() in ("offscreen", "minimal"):
            return False
        cached = self._screen_backdrops.get(screen_name)
        if cached is not None and (time.monotonic() - cached[0]) <= ttl_s:
            return False

        iface = await self._ensure_screenshot2()
        if iface is None:
            return False
        from dbus_next import Variant

        async with self._get_capture_lock():
            r_fd, w_fd = os.pipe()
            _configure_large_pipe(w_fd)
            read_task = asyncio.create_task(asyncio.to_thread(_read_pipe_all, r_fd))
            try:
                meta = await asyncio.wait_for(
                    iface.call_capture_screen(
                        str(screen_name),
                        {
                            "native-resolution": Variant("b", False),
                            "hide-caller-windows": Variant("b", True),
                        },
                        w_fd,
                    ),
                    timeout=0.45,
                )
                os.close(w_fd)
                w_fd = -1
                raw = await asyncio.wait_for(read_task, timeout=0.55)
            except Exception:
                if w_fd >= 0:
                    try:
                        os.close(w_fd)
                    except OSError:
                        pass
                if not read_task.done():
                    read_task.cancel()
                logger.debug("KWin ScreenShot2 CaptureScreen(%s) failed", screen_name, exc_info=True)
                return False

        try:
            w = int(meta["width"].value)
            h = int(meta["height"].value)
            stride = int(meta["stride"].value)
            fmt_val = int(meta["format"].value)
            if w <= 0 or h <= 0 or len(raw) < stride * h:
                return False
            qfmt = QImage.Format(fmt_val)
            raw_img = QImage(raw, w, h, stride, qfmt)
            if raw_img.isNull():
                return False
            sf = max(0.25, min(1.0, float(scale_factor)))
            if sf < 0.999:
                tw = max(2, int(round(w * sf)))
                th = max(2, int(round(h * sf)))
                scaled = await asyncio.to_thread(
                    lambda: raw_img.scaled(
                        tw,
                        th,
                        Qt.AspectRatioMode.IgnoreAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                )
                self._screen_backdrops[screen_name] = (
                    time.monotonic(),
                    QRect(screen_geom),
                    b"",
                    scaled,
                )
            else:
                self._screen_backdrops[screen_name] = (
                    time.monotonic(),
                    QRect(screen_geom),
                    raw,
                    raw_img,
                )
            return True
        except Exception:
            logger.debug("Could not decode CaptureScreen frame", exc_info=True)
            return False

    async def _capture_area_grim(self, rect: QRect) -> QImage | None:
        grim = shutil.which("grim")
        if not grim:
            return None
        geom = f"{rect.x()},{rect.y()} {rect.width()}x{rect.height()}"
        try:
            proc = await asyncio.create_subprocess_exec(
                grim,
                "-g",
                geom,
                "-t",
                "ppm",
                "-",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=0.6)
            if proc.returncode != 0 or not stdout:
                return None
            img = QImage()
            if not img.loadFromData(stdout, "PPM") or img.isNull():
                return None
            return img.convertToFormat(QImage.Format.Format_RGBA8888)
        except Exception:
            return None

    async def capture_widget_backdrop(
        self,
        widget_id: str,
        global_rect: QRect,
        screen_geom: QRect | None = None,
    ) -> bool:
        """Capture live screen pixels behind ``widget_id`` right before it appears."""
        if os.environ.get("QT_QPA_PLATFORM", "").strip().lower() in ("offscreen", "minimal"):
            return False
        if global_rect.isEmpty() or global_rect.width() <= 0 or global_rect.height() <= 0:
            return False

        cap_rect = QRect(global_rect)
        if screen_geom is not None and not screen_geom.isEmpty():
            cap_rect = cap_rect.intersected(screen_geom)
        if cap_rect.isEmpty():
            return False

        async with self._get_capture_lock():
            img = await self._capture_area_kwin(cap_rect)
            if img is None:
                img = await self._capture_area_grim(cap_rect)
        if img is None or img.isNull():
            return False

        aligned = _edge_clamp_capture(img, cap_rect, global_rect)
        self._live_backdrops[widget_id] = aligned
        return True

    async def _capture_window_kwin(
        self,
        window_handle: str,
        *,
        include_decoration: bool = True,
    ) -> tuple[bytes, QImage] | None:
        """Capture an individual underlying window by KWin UUID in native format (zero 15MB copy).

        Passes ``include-shadow=False`` so KWin returns exact ``frameGeometry`` dimensions
        without Breeze drop-shadow padding (which otherwise adds +130px and offsets refraction).
        """
        iface = await self._ensure_screenshot2()
        if iface is None or not window_handle:
            return None
        from dbus_next import Variant

        r_fd, w_fd = os.pipe()
        _configure_large_pipe(w_fd)
        read_task = asyncio.create_task(asyncio.to_thread(_read_pipe_all, r_fd))
        try:
            meta = await asyncio.wait_for(
                iface.call_capture_window(
                    str(window_handle),
                    {
                        "include-decoration": Variant("b", bool(include_decoration)),
                        "include-shadow": Variant("b", False),
                        "native-resolution": Variant("b", False),
                    },
                    w_fd,
                ),
                timeout=0.35,
            )
            os.close(w_fd)
            w_fd = -1
            raw = await asyncio.wait_for(read_task, timeout=0.45)
        except Exception:
            if w_fd >= 0:
                try:
                    os.close(w_fd)
                except OSError:
                    pass
            if not read_task.done():
                read_task.cancel()
            logger.debug("KWin ScreenShot2 CaptureWindow(%s) failed", window_handle, exc_info=True)
            return None

        try:
            w = int(meta["width"].value)
            h = int(meta["height"].value)
            stride = int(meta["stride"].value)
            fmt_val = int(meta["format"].value)
            if w <= 0 or h <= 0 or len(raw) < stride * h:
                return None
            qfmt = QImage.Format(fmt_val)
            # Zero-copy view over `raw` (we keep `raw` alive alongside `img` in the cache!)
            img = QImage(raw, w, h, stride, qfmt)
            if img.isNull():
                return None
            return (raw, img)
        except Exception:
            logger.debug("Could not decode CaptureWindow frame", exc_info=True)
            return None

    @staticmethod
    def select_visible_layers(
        global_rect: QRect,
        underlying_windows: list[dict[str, Any]],
        desktop_entries: list[dict[str, Any]] | None = None,
    ) -> list[tuple[str, QRect, bool]]:
        """Select unoccluded layers intersecting ``global_rect`` in bottom-to-top paint order.

        Walks external windows top-to-bottom and subtracts each opaque window rect from the
        uncovered region so 100%-occluded windows (and desktop wallpaper under maximized apps)
        are never unnecessarily captured or blitted.
        """
        if global_rect.isEmpty() or global_rect.width() <= 0 or global_rect.height() <= 0:
            return []

        uncovered = QRegion(global_rect)
        visible_apps_rev: list[tuple[str, QRect, bool]] = []
        for entry in reversed(underlying_windows or []):
            if not isinstance(entry, dict) or bool(entry.get("self_window")) or bool(entry.get("is_desktop")):
                continue
            wid_handle = str(entry.get("id") or "").strip()
            if not wid_handle:
                continue
            wr = QRect(
                int(entry.get("x", 0)),
                int(entry.get("y", 0)),
                int(entry.get("w", 0)),
                int(entry.get("h", 0)),
            )
            if wr.isEmpty() or not wr.intersects(global_rect):
                continue
            if uncovered.intersected(QRegion(wr)).isEmpty():
                continue
            visible_apps_rev.append((wid_handle, wr, False))
            uncovered = uncovered.subtracted(QRegion(wr))
            if uncovered.isEmpty() or len(visible_apps_rev) >= 4:
                break

        layers: list[tuple[str, QRect, bool]] = []
        if not uncovered.isEmpty() and desktop_entries:
            for entry in desktop_entries:
                if not isinstance(entry, dict):
                    continue
                d_handle = str(entry.get("id") or "").strip()
                if not d_handle:
                    continue
                dr = QRect(
                    int(entry.get("x", 0)),
                    int(entry.get("y", 0)),
                    int(entry.get("w", 0)),
                    int(entry.get("h", 0)),
                )
                if dr.isEmpty() or uncovered.intersected(QRegion(dr)).isEmpty():
                    continue
                layers.append((d_handle, dr, True))

        layers.extend(reversed(visible_apps_rev))
        return layers

    async def refresh_window_captures(
        self,
        layers: list[tuple[str, QRect, bool]],
        *,
        window_ttl_s: float = 0.025,
        desktop_ttl_s: float = 8.0,
    ) -> bool:
        """Background producer: refresh stale KWin ``CaptureWindow`` buffers into cache."""
        if not layers:
            return False
        if os.environ.get("QT_QPA_PLATFORM", "").strip().lower() in ("offscreen", "minimal"):
            return False

        # Deduplicate handles while preserving desktop flag
        unique: dict[str, bool] = {}
        for handle, _wr, is_desktop in layers:
            if handle and handle not in unique:
                unique[handle] = bool(is_desktop)
        if not unique:
            return False

        now = time.monotonic()
        for k in list(self._win_capture_cache.keys()):
            cached = self._win_capture_cache[k]
            max_age = 16.0 if cached[3] else 3.0
            if now - cached[0] > max_age:
                self._win_capture_cache.pop(k, None)

        updated_any = False
        async with self._get_capture_lock():
            for handle, is_desktop in unique.items():
                ttl = desktop_ttl_s if is_desktop else window_ttl_s
                cached = self._win_capture_cache.get(handle)
                if cached is not None and (time.monotonic() - cached[0]) <= ttl:
                    continue
                cap = await self._capture_window_kwin(
                    handle,
                    include_decoration=not is_desktop,
                )
                if cap is not None:
                    raw_ref, w_img = cap
                    self._win_capture_cache[handle] = (time.monotonic(), raw_ref, w_img, is_desktop)
                    updated_any = True
        return updated_any

    def _paint_composite_sync(
        self,
        local_rect: QRect,
        global_rect: QRect,
        captured_layers: list[tuple[QRect, QImage]],
        has_full_opaque_base: bool = False,
        scale_factor: float = 1.0,
    ) -> QImage:
        """Off-thread CPU composite of wallpaper base + overlapping window sub-regions.

        When ``scale_factor < 1.0`` (e.g. ``0.5`` while Dual-Kawase blur is active), writes
        directly into a half-res canvas — cutting GPU texture upload bandwidth by 4x on iGPUs.
        """
        sf = max(0.25, min(1.0, float(scale_factor)))
        out_w = max(2, int(round(global_rect.width() * sf)))
        out_h = max(2, int(round(global_rect.height() * sf)))
        if has_full_opaque_base and captured_layers:
            canvas = QImage(out_w, out_h, QImage.Format.Format_RGBA8888)
            canvas.fill(Qt.GlobalColor.black)
        else:
            base = self.crop_rect(local_rect)
            if sf < 0.999:
                base = base.scaled(
                    out_w,
                    out_h,
                    Qt.AspectRatioMode.IgnoreAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            canvas = base.convertToFormat(QImage.Format.Format_RGBA8888)
        if not captured_layers:
            return canvas
        painter = QPainter(canvas)
        sx_out = out_w / max(1.0, float(global_rect.width()))
        sy_out = out_h / max(1.0, float(global_rect.height()))
        for wr, w_img in captured_layers:
            inter = wr.intersected(global_rect)
            if inter.isEmpty():
                continue
            if sf >= 0.999:
                dst_rect = QRect(
                    inter.x() - global_rect.x(),
                    inter.y() - global_rect.y(),
                    inter.width(),
                    inter.height(),
                )
            else:
                dx0 = int(round((inter.x() - global_rect.x()) * sx_out))
                dy0 = int(round((inter.y() - global_rect.y()) * sy_out))
                dx1 = int(round((inter.x() + inter.width() - global_rect.x()) * sx_out))
                dy1 = int(round((inter.y() + inter.height() - global_rect.y()) * sy_out))
                dst_rect = QRect(dx0, dy0, max(1, dx1 - dx0), max(1, dy1 - dy0))
            if w_img.width() == wr.width() and w_img.height() == wr.height():
                src_rect = QRect(
                    inter.x() - wr.x(),
                    inter.y() - wr.y(),
                    inter.width(),
                    inter.height(),
                )
                painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, sf < 0.999)
            else:
                sx_scale = w_img.width() / max(1.0, float(wr.width()))
                sy_scale = w_img.height() / max(1.0, float(wr.height()))
                src_rect = QRect(
                    int(round((inter.x() - wr.x()) * sx_scale)),
                    int(round((inter.y() - wr.y()) * sy_scale)),
                    max(1, int(round(inter.width() * sx_scale))),
                    max(1, int(round(inter.height() * sy_scale))),
                ).intersected(QRect(0, 0, w_img.width(), w_img.height()))
                painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            if not src_rect.isEmpty() and not dst_rect.isEmpty():
                painter.drawImage(dst_rect, w_img, src_rect)
        painter.end()
        return canvas

    async def composite_from_cache(
        self,
        widget_id: str,
        global_rect: QRect,
        underlying_windows: list[dict[str, Any]],
        screen_geom: QRect | None = None,
        *,
        desktop_entries: list[dict[str, Any]] | None = None,
        scale_factor: float = 1.0,
    ) -> bool:
        """Instant off-thread composite using the latest cached window frames (ZERO D-Bus wait)."""
        if global_rect.isEmpty() or global_rect.width() <= 0 or global_rect.height() <= 0:
            return False

        sx = int(screen_geom.x()) if screen_geom is not None else 0
        sy = int(screen_geom.y()) if screen_geom is not None else 0
        local_rect = QRect(
            global_rect.x() - sx,
            global_rect.y() - sy,
            global_rect.width(),
            global_rect.height(),
        )

        layers = self.select_visible_layers(global_rect, underlying_windows, desktop_entries)
        captured_layers: list[tuple[QRect, QImage]] = []
        buf_refs: list[bytes] = []
        desktop_covered = QRegion()
        for handle, wr, is_desktop in layers:
            cached = self._win_capture_cache.get(handle)
            if cached is None:
                continue
            raw_ref, w_img = cached[1], cached[2]
            buf_refs.append(raw_ref)
            captured_layers.append((wr, w_img))
            if is_desktop:
                desktop_covered = desktop_covered.united(QRegion(wr.intersected(global_rect)))

        has_full_opaque_base = QRegion(global_rect).subtracted(desktop_covered).isEmpty()
        canvas = await asyncio.to_thread(
            self._paint_composite_sync,
            local_rect,
            global_rect,
            captured_layers,
            has_full_opaque_base,
            scale_factor,
        )
        _ = buf_refs
        self._live_backdrops[widget_id] = canvas
        return True

    async def composite_dynamic_backdrop(
        self,
        widget_id: str,
        global_rect: QRect,
        underlying_windows: list[dict[str, Any]],
        screen_geom: QRect | None = None,
        *,
        desktop_entries: list[dict[str, Any]] | None = None,
        cache_ttl_s: float = 0.03,
    ) -> bool:
        """One-shot refresh + composite for ``widget_id`` (captures stale layers then composites)."""
        if global_rect.isEmpty() or global_rect.width() <= 0 or global_rect.height() <= 0:
            return False
        layers = self.select_visible_layers(global_rect, underlying_windows, desktop_entries)
        if layers:
            await self.refresh_window_captures(layers, window_ttl_s=cache_ttl_s)
        return await self.composite_from_cache(
            widget_id,
            global_rect,
            underlying_windows,
            screen_geom,
            desktop_entries=desktop_entries,
        )

    async def close(self) -> None:
        if self._capture_bus is not None:
            try:
                self._capture_bus.disconnect()
            except Exception:
                pass
            self._capture_bus = None
        self._screenshot2_iface = None

    @property
    def wallpaper_path(self) -> Path | None:
        return self._wallpaper_path

    def register_widget_rect(self, widget_id: str, rect: QRect) -> None:
        """Register the screen-local crop rect (including any shadow bleed margin)."""
        self._widget_rects[widget_id] = QRect(rect)

    def reload(self) -> Path | None:
        self._wallpaper_path = detect_kde_wallpaper_path(self._appletsrc_path)
        w, h = self._screen_size
        if self._wallpaper_path is not None:
            loaded = QImage(str(self._wallpaper_path))
            if not loaded.isNull():
                self._scaled_wallpaper = loaded.scaled(
                    w,
                    h,
                    Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                    Qt.TransformationMode.SmoothTransformation,
                )
                # Center-crop to exact screen size
                ox = max(0, (self._scaled_wallpaper.width() - w) // 2)
                oy = max(0, (self._scaled_wallpaper.height() - h) // 2)
                self._scaled_wallpaper = self._scaled_wallpaper.copy(ox, oy, w, h)
                return self._wallpaper_path
        self._scaled_wallpaper = _make_fallback_wallpaper(w, h)
        return None

    def crop_rect(self, rect: QRect) -> QImage:
        """Return exactly ``rect.size()`` pixels of the screen-sized wallpaper.

        Widget crop rects include the invisible shadow bleed margin, so they may extend
        past the screen edge (or move onto another monitor). Out-of-screen pixels are
        filled by edge-clamping so the returned image ALWAYS matches ``rect.size()``.
        """
        src = self._scaled_wallpaper
        req_w = max(1, int(rect.width()))
        req_h = max(1, int(rect.height()))
        screen = QRect(0, 0, src.width(), src.height())
        bounded = rect.intersected(screen)
        if bounded.isEmpty():
            # Window is outside the primary wallpaper bounds (e.g. dragged onto another monitor):
            # wrap/clamp inside the wallpaper while preserving the exact requested pixel size so
            # downstream window compositing never clips or stretches.
            cx = max(0, min(src.width() - 1, rect.left() % max(1, src.width())))
            cy = max(0, min(src.height() - 1, rect.top() % max(1, src.height())))
            cw = min(req_w, src.width() - cx)
            ch = min(req_h, src.height() - cy)
            if cw == req_w and ch == req_h:
                return src.copy(cx, cy, req_w, req_h)
            return src.scaled(
                req_w,
                req_h,
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.FastTransformation,
            ).copy(0, 0, req_w, req_h)
        if bounded == rect:
            return src.copy(rect)

        out = QImage(rect.size(), src.format())
        out.fill(Qt.GlobalColor.black)
        painter = QPainter(out)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
        # 3x3 grid: (target span, source span) per axis; outer spans replicate the edge pixel
        x_spans = [
            (rect.left(), bounded.left(), bounded.left(), 1),
            (bounded.left(), bounded.right() + 1, bounded.left(), bounded.width()),
            (bounded.right() + 1, rect.right() + 1, bounded.right(), 1),
        ]
        y_spans = [
            (rect.top(), bounded.top(), bounded.top(), 1),
            (bounded.top(), bounded.bottom() + 1, bounded.top(), bounded.height()),
            (bounded.bottom() + 1, rect.bottom() + 1, bounded.bottom(), 1),
        ]
        for ty0, ty1, sy, sh in y_spans:
            if ty1 <= ty0:
                continue
            for tx0, tx1, sx, sw in x_spans:
                if tx1 <= tx0:
                    continue
                target = QRect(tx0 - rect.left(), ty0 - rect.top(), tx1 - tx0, ty1 - ty0)
                painter.drawImage(target, src, QRect(sx, sy, sw, sh))
        painter.end()
        return out

    def requestImage(self, id: str, size: QSize, requestedSize: QSize) -> QImage:  # noqa: N802
        # Strip optional cache-buster query string: "w01?rev=3" -> "w01"
        widget_id = id.split("?", 1)[0]
        live = self._live_backdrops.get(widget_id)
        if live is not None and not live.isNull():
            crop = live
        else:
            rect = self._widget_rects.get(widget_id)
            if rect is None or rect.isEmpty():
                crop = self._scaled_wallpaper.copy(0, 0, 512, 512)
            else:
                crop = self.crop_rect(rect)
        if requestedSize.isValid() and requestedSize.width() > 0 and requestedSize.height() > 0:
            crop = crop.scaled(requestedSize)
        return crop


class WallpaperProviderProxy(QQuickImageProvider):
    """Per-engine QQuickImageProvider proxy delegating to a shared WallpaperProvider.

    QQmlEngine takes C++ ownership of added QQuickImageProvider instances, so each
    QQuickView engine must receive its own proxy rather than sharing one instance.
    """

    def __init__(self, shared: WallpaperProvider) -> None:
        super().__init__(QQuickImageProvider.ImageType.Image)
        self._shared = shared

    def requestImage(self, id: str, size: QSize, requestedSize: QSize) -> QImage:  # noqa: N802
        return self._shared.requestImage(id, size, requestedSize)

