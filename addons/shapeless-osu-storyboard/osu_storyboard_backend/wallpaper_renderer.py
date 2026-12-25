"""Ultra-efficient Instanced OpenGL + Wayland LayerShellQt multi-monitor storyboard renderer.

Tier 1 (zero visual loss) GPU optimizations:
- Tight alpha bounding-box cropping on transparent PNGs (cuts Storybrew overdraw 50-90%)
- Zero-dim-pass & hardware fast-clear & opaque-first GL_BLEND bypass
- Native Wayland wl_surface_set_opaque_region (KWin skips blending Plasma desktop behind it)
- 64-bit quantized static-frame hash skip (0% GPU & 0 KWin commits on held scenes/breaks)
- Back-to-front opaque full-screen cover culling inside C++17 evaluator
- GL_LINEAR_MIPMAP_NEAREST + compact GL_RGB8 / GL_RG8 (swizzled) texture formats

Tier 2 (user-toggleable) GPU optimizations:
- 4-step internal FBO render scale (100% / 75% / 66% / 50%) with hardware linear blit
- 2048x2048 2D shelf Texture Atlas for sprites <= 256x256 (collapses batches to ~2-4 calls)
- Live partial-occlusion glScissor clipping to uncovered desktop bounds
"""
from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
import ctypes
from dataclasses import dataclass
import logging
import math
import os
from pathlib import Path
import threading
import time
from typing import Any

import numpy as np

from osu_storyboard_backend.library import StoryboardEntry
from osu_storyboard_backend.storyboard_parser import EvaluatedSprite

logger = logging.getLogger(__name__)

_ANCHOR_ALL = 1 | 2 | 4 | 8  # Top | Bottom | Left | Right
_LAYER_BACKGROUND = 0
_LAYER_BOTTOM = 1
_KB_NONE = 0

_MAX_TEXTURE_DIM = 2560
_ATLAS_SIZE = 2048
_ATLAS_MAX_SPRITE_DIM = 256
_ATLAS_PAD = 4
_ATLAS_BATCH_GROUP = -1

_MAX_DECODED_BYTES_BUDGET = 160 * 1024 * 1024  # 160 MB pre-decoded RAM cap
_UPLOAD_BUDGET_SEC = 0.005  # Max 5 ms texture upload per frame

_INSTANCE_FLOATS = 16
_INSTANCE_STRIDE = _INSTANCE_FLOATS * 4  # 64 bytes (1 cache line) per sprite instance

RENDER_SCALES: tuple[float, ...] = (1.0, 0.75, 0.66, 0.50)

# Affine instanced vertex shader (zero cos/sin, zero branches, handles atlas UVs & flips in 1 FMA):
#   location 0 (per-vertex):   vec2 a_quad (unit quad 0..1)
#   location 1 (per-instance): vec4 a_posEx   (px0, py0, ex_x, ex_y)
#   location 2 (per-instance): vec4 a_eyFlags (ey_x, ey_y, solidFlag, 0)
#   location 3 (per-instance): vec4 a_uvRect  (u0, v0, uw, vh)
#   location 4 (per-instance): vec4 a_color   (r, g, b, alpha) -- already dim-scaled!
_VERT_SRC_BODY = """
layout(location = 0) in vec2 a_quad;
layout(location = 1) in vec4 a_posEx;
layout(location = 2) in vec4 a_eyFlags;
layout(location = 3) in vec4 a_uvRect;
layout(location = 4) in vec4 a_color;

out vec2 v_uv;
out vec4 v_color;
out float v_solid;

uniform vec2 u_viewport;
uniform vec3 u_sbTransform; // (scale, offsetX, offsetY)

void main() {
    v_uv = a_uvRect.xy + a_quad * a_uvRect.zw;
    v_color = a_color;
    v_solid = a_eyFlags.z;

    vec2 sbPos = a_posEx.xy + a_quad.x * a_posEx.zw + a_quad.y * a_eyFlags.xy;
    vec2 px = vec2(
        u_sbTransform.y + sbPos.x * u_sbTransform.x,
        u_sbTransform.z + sbPos.y * u_sbTransform.x
    );
    vec2 ndc = vec2(
        (px.x / max(1.0, u_viewport.x)) * 2.0 - 1.0,
        1.0 - (px.y / max(1.0, u_viewport.y)) * 2.0
    );
    gl_Position = vec4(ndc, 0.0, 1.0);
}
"""

_FRAG_SRC_BODY = """
in vec2 v_uv;
in vec4 v_color;
in float v_solid;
out vec4 fragColor;

uniform sampler2D u_tex;

void main() {
    if (v_solid > 0.5) {
        float a = clamp(v_color.a, 0.0, 1.0);
        fragColor = vec4(v_color.rgb * a, a);
        return;
    }
    vec4 texel = texture(u_tex, v_uv);
    float a = clamp(texel.a * v_color.a, 0.0, 1.0);
    fragColor = vec4(texel.rgb * v_color.rgb * a, a);
}
"""


def normalize_render_scale(scale: float) -> float:
    s = float(scale)
    return min(RENDER_SCALES, key=lambda c: abs(c - s))


def format_render_scale_label(scale: float) -> str:
    return f"{int(round(normalize_render_scale(scale) * 100))}%"


def normalize_fps_divisor(divisor: int) -> int:
    d = int(divisor)
    return d if d in (1, 2, 4) else 2


def format_fps_label(divisor: int, native_hz: int = 60) -> str:
    d = normalize_fps_divisor(divisor)
    eff = max(15, int(round(max(30, int(native_hz)) / float(d))))
    frac = "1:1" if d == 1 else f"1/{d}"
    return f"{frac} ({eff}fps)"


def is_transparent_window_entry(entry: dict[str, Any]) -> bool:
    """Return True if a KWin window/fullscreen entry is translucent and reveals the wallpaper."""
    if not isinstance(entry, dict):
        return False
    if bool(entry.get("is_transparent")):
        return True
    raw_op = entry.get("opacity", 1.0)
    try:
        return float(raw_op) < 0.99
    except (TypeError, ValueError):
        return False


def compute_rect_union_coverage_ratio(
    target_rect: tuple[int, int, int, int],
    occluders: list[tuple[int, int, int, int]],
) -> float:
    """Return exact fraction ``[0.0, 1.0]`` of ``target_rect (x, y, w, h)`` covered by ``occluders``."""
    tx, ty, tw, th = target_rect
    if tw <= 0 or th <= 0 or not occluders:
        return 0.0
    tx1 = tx + tw
    ty1 = ty + th

    clipped: list[tuple[int, int, int, int]] = []
    xs_set: set[int] = set()
    for ox, oy, ow, oh in occluders:
        if ow <= 0 or oh <= 0:
            continue
        x0 = max(tx, ox)
        y0 = max(ty, oy)
        x1 = min(tx1, ox + ow)
        y1 = min(ty1, oy + oh)
        if x1 > x0 and y1 > y0:
            clipped.append((x0, y0, x1, y1))
            xs_set.add(x0)
            xs_set.add(x1)

    if not clipped:
        return 0.0

    xs = sorted(xs_set)
    covered_area = 0
    for i in range(len(xs) - 1):
        sx0 = xs[i]
        sx1 = xs[i + 1]
        if sx1 <= sx0:
            continue
        intervals = [(y0, y1) for x0, y0, x1, y1 in clipped if x0 <= sx0 and x1 >= sx1]
        if not intervals:
            continue
        intervals.sort()
        cur_y0, cur_y1 = intervals[0]
        strip_h = 0
        for ny0, ny1 in intervals[1:]:
            if ny0 <= cur_y1:
                if ny1 > cur_y1:
                    cur_y1 = ny1
            else:
                strip_h += cur_y1 - cur_y0
                cur_y0, cur_y1 = ny0, ny1
        strip_h += cur_y1 - cur_y0
        covered_area += (sx1 - sx0) * strip_h

    return max(0.0, min(1.0, covered_area / float(tw * th)))


def compute_uncovered_bounding_box(
    target_rect: tuple[int, int, int, int],
    occluders: list[tuple[int, int, int, int]],
) -> tuple[int, int, int, int] | None:
    """Return tight screen-local ``(lx, ly, lw, lh)`` bounding box of the uncovered desktop region.

    Returns ``None`` if 100% covered, or ``(0, 0, tw, th)`` if completely uncovered.
    """
    tx, ty, tw, th = target_rect
    if tw <= 0 or th <= 0:
        return None
    if not occluders:
        return (0, 0, tw, th)

    tx1 = tx + tw
    ty1 = ty + th
    clipped: list[tuple[int, int, int, int]] = []
    xs_set: set[int] = {tx, tx1}
    for ox, oy, ow, oh in occluders:
        if ow <= 0 or oh <= 0:
            continue
        x0 = max(tx, ox)
        y0 = max(ty, oy)
        x1 = min(tx1, ox + ow)
        y1 = min(ty1, oy + oh)
        if x1 > x0 and y1 > y0:
            clipped.append((x0, y0, x1, y1))
            xs_set.add(x0)
            xs_set.add(x1)

    if not clipped:
        return (0, 0, tw, th)

    xs = sorted(xs_set)
    min_ux = tx1
    min_uy = ty1
    max_ux = tx
    max_uy = ty
    found_any = False

    for i in range(len(xs) - 1):
        sx0 = xs[i]
        sx1 = xs[i + 1]
        if sx1 <= sx0:
            continue
        intervals = [(y0, y1) for x0, y0, x1, y1 in clipped if x0 <= sx0 and x1 >= sx1]
        if not intervals:
            found_any = True
            min_ux = min(min_ux, sx0)
            max_ux = max(max_ux, sx1)
            min_uy = ty
            max_uy = ty1
            continue
        intervals.sort()
        cursor = ty
        for y0, y1 in intervals:
            if y0 > cursor:
                found_any = True
                min_ux = min(min_ux, sx0)
                max_ux = max(max_ux, sx1)
                min_uy = min(min_uy, cursor)
                max_uy = max(max_uy, y0)
            if y1 > cursor:
                cursor = y1
        if cursor < ty1:
            found_any = True
            min_ux = min(min_ux, sx0)
            max_ux = max(max_ux, sx1)
            min_uy = min(min_uy, cursor)
            max_uy = max(max_uy, ty1)

    if not found_any or max_ux <= min_ux or max_uy <= min_uy:
        return None
    return (min_ux - tx, min_uy - ty, max_ux - min_ux, max_uy - min_uy)


@dataclass(slots=True)
class DecodedAsset:
    """Alpha-trimmed, format-optimized decoded image ready for fast GL upload."""

    raw_bytes: bytes
    gl_format: str  # "rgb8" | "rg8" | "rgba8"
    orig_w: int
    orig_h: int
    trim_x0: int
    trim_y0: int
    trim_w: int
    trim_h: int
    is_opaque: bool
    rgba_bytes_for_atlas: bytes | None = None


def decode_image_asset(fpath: Path) -> DecodedAsset | None:
    """Thread-safe decode with alpha-bbox trim + compact RGB8/RG8 format selection."""
    try:
        from PIL import Image

        with Image.open(fpath) as im:
            orig_w, orig_h = im.size
            if orig_w <= 0 or orig_h <= 0:
                return None

            # Downscale absurdly huge (>2560px) images while preserving logical aspect ratio
            if max(orig_w, orig_h) > _MAX_TEXTURE_DIM:
                scale = _MAX_TEXTURE_DIM / float(max(orig_w, orig_h))
                nw = max(1, int(round(orig_w * scale)))
                nh = max(1, int(round(orig_h * scale)))
                im = im.resize((nw, nh), Image.Resampling.LANCZOS)
                orig_w, orig_h = im.size

            has_alpha_band = im.mode in ("RGBA", "LA", "PA") or (
                im.mode == "P" and "transparency" in im.info
            )
            if not has_alpha_band:
                rgb = im.convert("RGB")
                raw = rgb.tobytes()
                rgba_atlas = rgb.convert("RGBA").tobytes() if max(orig_w, orig_h) <= _ATLAS_MAX_SPRITE_DIM else None
                return DecodedAsset(
                    raw_bytes=raw,
                    gl_format="rgb8",
                    orig_w=orig_w,
                    orig_h=orig_h,
                    trim_x0=0,
                    trim_y0=0,
                    trim_w=orig_w,
                    trim_h=orig_h,
                    is_opaque=True,
                    rgba_bytes_for_atlas=rgba_atlas,
                )

            rgba = im.convert("RGBA")
            alpha_band = rgba.getchannel("A")
            a_min, a_max = alpha_band.getextrema()
            if a_max == 0:
                # 100% transparent image -> 1x1 empty sentinel
                return DecodedAsset(
                    raw_bytes=b"\x00\x00\x00\x00",
                    gl_format="rgba8",
                    orig_w=orig_w,
                    orig_h=orig_h,
                    trim_x0=0,
                    trim_y0=0,
                    trim_w=1,
                    trim_h=1,
                    is_opaque=False,
                    rgba_bytes_for_atlas=b"\x00\x00\x00\x00",
                )

            if a_min == 255:
                rgb = rgba.convert("RGB")
                raw = rgb.tobytes()
                rgba_atlas = rgba.tobytes() if max(orig_w, orig_h) <= _ATLAS_MAX_SPRITE_DIM else None
                return DecodedAsset(
                    raw_bytes=raw,
                    gl_format="rgb8",
                    orig_w=orig_w,
                    orig_h=orig_h,
                    trim_x0=0,
                    trim_y0=0,
                    trim_w=orig_w,
                    trim_h=orig_h,
                    is_opaque=True,
                    rgba_bytes_for_atlas=rgba_atlas,
                )

            # Tier 1 #1: Tight transparent-padding crop when it saves >= 20% area!
            trim_x0, trim_y0, trim_w, trim_h = 0, 0, orig_w, orig_h
            bbox = alpha_band.getbbox()
            if bbox is not None:
                bx0, by0, bx1, by1 = bbox
                # Pad by 1px transparent border so GL_LINEAR filtering never clips edge AA
                px0 = max(0, bx0 - 1)
                py0 = max(0, by0 - 1)
                px1 = min(orig_w, bx1 + 1)
                py1 = min(orig_h, by1 + 1)
                tw = px1 - px0
                th = py1 - py0
                if tw > 0 and th > 0 and (tw * th) <= int(orig_w * orig_h * 0.80):
                    rgba = rgba.crop((px0, py0, px1, py1))
                    trim_x0, trim_y0, trim_w, trim_h = px0, py0, tw, th

            rgba_bytes = rgba.tobytes()
            # Tier 1 #6: Detect grayscale+alpha glow/particle sprites -> compact GL_RG8 (50% bandwidth!)
            if max(trim_w, trim_h) <= 1024:
                arr = np.frombuffer(rgba_bytes, dtype=np.uint8).reshape((trim_h, trim_w, 4))
                if np.array_equal(arr[:, :, 0], arr[:, :, 1]) and np.array_equal(arr[:, :, 0], arr[:, :, 2]):
                    rg = np.empty((trim_h, trim_w, 2), dtype=np.uint8)
                    rg[:, :, 0] = arr[:, :, 0]
                    rg[:, :, 1] = arr[:, :, 3]
                    return DecodedAsset(
                        raw_bytes=rg.tobytes(),
                        gl_format="rg8",
                        orig_w=orig_w,
                        orig_h=orig_h,
                        trim_x0=trim_x0,
                        trim_y0=trim_y0,
                        trim_w=trim_w,
                        trim_h=trim_h,
                        is_opaque=False,
                        rgba_bytes_for_atlas=rgba_bytes if max(trim_w, trim_h) <= _ATLAS_MAX_SPRITE_DIM else None,
                    )

            return DecodedAsset(
                raw_bytes=rgba_bytes,
                gl_format="rgba8",
                orig_w=orig_w,
                orig_h=orig_h,
                trim_x0=trim_x0,
                trim_y0=trim_y0,
                trim_w=trim_w,
                trim_h=trim_h,
                is_opaque=False,
                rgba_bytes_for_atlas=rgba_bytes if max(trim_w, trim_h) <= _ATLAS_MAX_SPRITE_DIM else None,
            )
    except Exception:
        pass

    # Fallback via Qt QImageReader (content-sniffed)
    try:
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QImage, QImageReader

        reader = QImageReader(str(fpath))
        reader.setDecideFormatFromContent(True)
        img = reader.read()
        if img.isNull():
            img = QImage(str(fpath))
        if img.isNull() or img.width() <= 0 or img.height() <= 0:
            return None
        if max(img.width(), img.height()) > _MAX_TEXTURE_DIM:
            img = img.scaled(
                _MAX_TEXTURE_DIM,
                _MAX_TEXTURE_DIM,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        rgba = img.convertToFormat(QImage.Format.Format_RGBA8888)
        w, h = rgba.width(), rgba.height()
        raw = rgba.constBits().tobytes()
        return DecodedAsset(
            raw_bytes=raw,
            gl_format="rgba8",
            orig_w=w,
            orig_h=h,
            trim_x0=0,
            trim_y0=0,
            trim_w=w,
            trim_h=h,
            is_opaque=False,
            rgba_bytes_for_atlas=raw if max(w, h) <= _ATLAS_MAX_SPRITE_DIM else None,
        )
    except Exception:
        return None


class TextureAtlasPacker:
    """Pure 2D shelf packer for a 2048x2048 sprite atlas with transparent gutter padding."""

    def __init__(self, size: int = _ATLAS_SIZE, pad: int = _ATLAS_PAD) -> None:
        self.size = int(size)
        self.pad = int(pad)
        self._cur_x = self.pad
        self._cur_y = self.pad
        self._shelf_h = 0
        self.count = 0

    def reset(self) -> None:
        self._cur_x = self.pad
        self._cur_y = self.pad
        self._shelf_h = 0
        self.count = 0

    def allocate(self, w: int, h: int) -> tuple[int, int] | None:
        if w <= 0 or h <= 0 or w > _ATLAS_MAX_SPRITE_DIM or h > _ATLAS_MAX_SPRITE_DIM:
            return None
        if self._cur_x + w + self.pad > self.size:
            self._cur_x = self.pad
            self._cur_y += self._shelf_h + self.pad
            self._shelf_h = 0
        if self._cur_y + h + self.pad > self.size:
            return None
        ax, ay = self._cur_x, self._cur_y
        self._cur_x += w + self.pad
        if h > self._shelf_h:
            self._shelf_h = h
        self.count += 1
        return (ax, ay)


class BackgroundAssetPredecoder:
    """Decodes & alpha-trims storyboard images off the GUI thread into a bounded RAM cache."""

    def __init__(self) -> None:
        self._pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="osu-sb-decode")
        self._lock = threading.Lock()
        self._generation: int = 0
        self._cache: OrderedDict[str, DecodedAsset] = OrderedDict()
        self._missing: set[str] = set()
        self._bytes_used: int = 0

    def start_preload(self, entry: StoryboardEntry, ordered_keys: list[str]) -> None:
        with self._lock:
            self._generation += 1
            gen = self._generation
            self._cache.clear()
            self._missing.clear()
            self._bytes_used = 0

        if not ordered_keys:
            return

        work: list[tuple[str, Path]] = []
        seen: set[str] = set()
        for key in ordered_keys:
            if not key or key in seen:
                continue
            seen.add(key)
            fp = entry.resolve_asset(key)
            if fp is not None:
                work.append((key, fp))

        if not work:
            return

        def _worker(items: list[tuple[str, Path]], my_gen: int) -> None:
            for key, fp in items:
                with self._lock:
                    if self._generation != my_gen:
                        return
                    if key in self._cache or key in self._missing:
                        continue
                    if self._bytes_used >= _MAX_DECODED_BYTES_BUDGET:
                        return
                decoded = decode_image_asset(fp)
                with self._lock:
                    if self._generation != my_gen:
                        return
                    if decoded is None:
                        self._missing.add(key)
                        continue
                    sz = len(decoded.raw_bytes) + (
                        len(decoded.rgba_bytes_for_atlas) if decoded.rgba_bytes_for_atlas is not None else 0
                    )
                    while self._bytes_used + sz > _MAX_DECODED_BYTES_BUDGET and self._cache:
                        _, old_dec = self._cache.popitem(last=False)
                        old_sz = len(old_dec.raw_bytes) + (
                            len(old_dec.rgba_bytes_for_atlas) if old_dec.rgba_bytes_for_atlas is not None else 0
                        )
                        self._bytes_used = max(0, self._bytes_used - old_sz)
                    self._cache[key] = decoded
                    self._bytes_used += sz

        if len(work) > 8:
            self._pool.submit(_worker, work[0::2], gen)
            self._pool.submit(_worker, work[1::2], gen)
        else:
            self._pool.submit(_worker, work, gen)

    def pop_decoded(self, asset_key: str) -> DecodedAsset | None:
        with self._lock:
            val = self._cache.pop(asset_key, None)
            if val is not None:
                sz = len(val.raw_bytes) + (
                    len(val.rgba_bytes_for_atlas) if val.rgba_bytes_for_atlas is not None else 0
                )
                self._bytes_used = max(0, self._bytes_used - sz)
            return val

    def is_known_missing(self, asset_key: str) -> bool:
        with self._lock:
            return asset_key in self._missing

    def clear(self) -> None:
        with self._lock:
            self._generation += 1
            self._cache.clear()
            self._missing.clear()
            self._bytes_used = 0

    def close(self) -> None:
        self.clear()
        try:
            self._pool.shutdown(wait=False, cancel_futures=True)
        except Exception:
            pass


class VideoFrameDecoder:
    """Lightweight on-demand PyAV frame decoder for optional beatmap background videos."""

    def __init__(self, video_path: Path, offset_ms: int = 0) -> None:
        self.video_path = video_path
        self.offset_ms = int(offset_ms)
        self._container: Any = None
        self._stream: Any = None
        self._frame_iter: Any = None
        self._last_pts_ms: float = -1e9
        self._last_rgb: bytes | None = None
        self._width: int = 0
        self._height: int = 0
        self._failed: bool = False
        self._open()

    def _open(self) -> None:
        try:
            import av  # type: ignore[import-not-found]

            self._container = av.open(str(self.video_path))
            if not self._container.streams.video:
                self._failed = True
                return
            self._stream = self._container.streams.video[0]
            self._stream.thread_type = "AUTO"
            self._frame_iter = self._container.decode(self._stream)
        except Exception:
            logger.debug("PyAV could not open beatmap video %s", self.video_path, exc_info=True)
            self._failed = True

    def get_frame(self, storyboard_time_ms: float) -> tuple[bytes, int, int] | None:
        if self._failed or self._container is None or self._stream is None:
            return None
        target_ms = storyboard_time_ms - self.offset_ms
        if target_ms < 0.0:
            return None

        if target_ms < self._last_pts_ms - 80.0 or (
            self._last_pts_ms > -1e8 and target_ms - self._last_pts_ms > 1800.0
        ):
            try:
                tb = float(self._stream.time_base) if self._stream.time_base else 1.0 / 1000.0
                seek_pts = max(0, int((target_ms / 1000.0) / tb))
                self._container.seek(seek_pts, stream=self._stream, any_frame=False, backward=True)
                self._frame_iter = self._container.decode(self._stream)
                self._last_pts_ms = -1e9
            except Exception:
                return None

        steps = 0
        while self._last_pts_ms < target_ms - 12.0 and steps < 8:
            steps += 1
            try:
                frame = next(self._frame_iter)
            except StopIteration:
                break
            except Exception:
                self._failed = True
                break
            pts_s = float(frame.time) if frame.time is not None else (self._last_pts_ms + 33.3) / 1000.0
            self._last_pts_ms = pts_s * 1000.0
            if self._last_pts_ms >= target_ms - 45.0 or self._last_rgb is None:
                rgb = frame.to_ndarray(format="rgb24")
                self._height, self._width = int(rgb.shape[0]), int(rgb.shape[1])
                self._last_rgb = rgb.tobytes()

        if self._last_rgb is not None and self._width > 0 and self._height > 0:
            return (self._last_rgb, self._width, self._height)
        return None

    def close(self) -> None:
        if self._container is not None:
            try:
                self._container.close()
            except Exception:
                pass
            self._container = None
        self._frame_iter = None
        self._last_rgb = None


class HeadlessWallpaperRenderer:
    """Deterministic no-GL renderer used in offscreen/headless pytest runs."""

    def __init__(self) -> None:
        self.entry: StoryboardEntry | None = None
        self.storyboard: Any = None
        self.external_video_decoder: Any = None
        self.visible: bool = False
        self._want_visible: bool = False
        self._fullscreen_suppressed: bool = False
        self._occluded: bool = False
        self.layer_mode: str = "bottom"
        self.dim_amount: float = 0.22
        self.video_enabled: bool = True
        self.screen_mode: str = "auto"
        self.fps_divisor: int = 2
        self.render_scale: float = 1.0
        self.use_atlas: bool = True
        self.use_scissor: bool = False
        self.pause_on_occluded: bool = True
        self.hide_on_fullscreen: bool = True
        self.native_hz: int = 144
        self.virtual_screen_geom: tuple[int, int, int, int] = (1920, 0, 2560, 1440)
        self.virtual_avail_geom: tuple[int, int, int, int] = (1920, 0, 2560, 1396)
        self.last_scissor_rect: tuple[int, int, int, int] | None = None
        self._last_window_entries: list[dict[str, Any]] = []
        self._last_fs_rects: list[dict[str, Any]] = []
        self._last_global_fs: bool = False
        self.last_frame_time_ms: float = 0.0
        self.last_sprite_count: int = 0
        self._time_provider: Callable[[], float] | None = None
        self._playing_provider: Callable[[], bool] | None = None
        self._auto_screen_resolver: Callable[[], str] | None = None

    def set_clock_providers(
        self,
        time_fn: Callable[[], float],
        playing_fn: Callable[[], bool],
    ) -> None:
        self._time_provider = time_fn
        self._playing_provider = playing_fn

    def set_auto_screen_resolver(self, resolver: Callable[[], str] | None) -> None:
        self._auto_screen_resolver = resolver

    def set_screen_mode(self, mode: str) -> None:
        self.screen_mode = str(mode or "auto").strip() or "auto"

    def set_fps_divisor(self, divisor: int) -> None:
        self.fps_divisor = normalize_fps_divisor(divisor)

    def set_render_scale(self, scale: float) -> None:
        self.render_scale = normalize_render_scale(scale)

    def set_use_atlas(self, enabled: bool) -> None:
        self.use_atlas = bool(enabled)

    def set_use_scissor(self, enabled: bool) -> None:
        self.use_scissor = bool(enabled)
        self.update_window_occlusion(
            self._last_window_entries,
            self._last_fs_rects,
            global_fullscreen=self._last_global_fs,
        )

    def set_occlusion_policy(self, *, hide_on_fullscreen: bool, pause_on_occluded: bool) -> None:
        self.hide_on_fullscreen = bool(hide_on_fullscreen)
        self.pause_on_occluded = bool(pause_on_occluded)

    @property
    def is_occluded(self) -> bool:
        return self._occluded

    @property
    def is_fullscreen_suppressed(self) -> bool:
        return self._fullscreen_suppressed

    def fps_label(self) -> str:
        return format_fps_label(self.fps_divisor, self.native_hz)

    def available_screen_modes(self) -> list[str]:
        return ["auto", "all"]

    def active_screen_label(self) -> str:
        if self.screen_mode == "all":
            return "All"
        if self.screen_mode == "auto":
            resolved = self._auto_screen_resolver() if self._auto_screen_resolver else ""
            return f"Auto ({resolved})" if resolved else "Auto"
        return self.screen_mode

    def refresh_screens(self) -> None:
        return None

    def update_window_occlusion(
        self,
        window_entries: list[dict[str, Any]],
        fullscreen_rects: list[dict[str, Any]],
        *,
        global_fullscreen: bool = False,
    ) -> tuple[bool, str]:
        self._last_window_entries = list(window_entries) if isinstance(window_entries, list) else []
        self._last_fs_rects = list(fullscreen_rects) if isinstance(fullscreen_rects, list) else []
        self._last_global_fs = bool(global_fullscreen)
        fs_boxes = [
            (int(r.get("x", 0)), int(r.get("y", 0)), int(r.get("w", r.get("width", 0))), int(r.get("h", r.get("height", 0))))
            for r in fullscreen_rects
            if not is_transparent_window_entry(r)
        ]
        win_boxes = [
            (int(r.get("x", 0)), int(r.get("y", 0)), int(r.get("w", r.get("width", 0))), int(r.get("h", r.get("height", 0))))
            for r in window_entries
            if not bool(r.get("is_desktop"))
            and not bool(r.get("self_window"))
            and not is_transparent_window_entry(r)
        ]
        fs_cov = compute_rect_union_coverage_ratio(self.virtual_screen_geom, fs_boxes) if fs_boxes else (
            1.0 if (global_fullscreen and not fullscreen_rects and not window_entries) else 0.0
        )
        occ_cov = compute_rect_union_coverage_ratio(self.virtual_avail_geom, win_boxes)
        self._fullscreen_suppressed = bool(self.hide_on_fullscreen and fs_cov >= 0.85)
        self._occluded = bool(self.pause_on_occluded and not self._fullscreen_suppressed and occ_cov >= 0.96)
        has_content = self.storyboard is not None or self.external_video_decoder is not None
        self.visible = bool(self._want_visible and has_content and not self._fullscreen_suppressed)
        if self.use_scissor and win_boxes and not self._fullscreen_suppressed and not self._occluded:
            ub = compute_uncovered_bounding_box(self.virtual_screen_geom, win_boxes)
            sw, sh = self.virtual_screen_geom[2], self.virtual_screen_geom[3]
            if ub is not None and (ub[2] * ub[3]) < int(sw * sh * 0.88):
                self.last_scissor_rect = ub
            else:
                self.last_scissor_rect = None
        else:
            self.last_scissor_rect = None
        if self._fullscreen_suppressed:
            return (False, "fullscreen")
        if self._occluded:
            return (False, "occluded")
        return (self.visible, "")

    def set_fullscreen_state(self, is_fullscreen: bool, fs_rects: list[dict[str, Any]] | None = None) -> None:
        self.update_window_occlusion(
            [],
            list(fs_rects) if isinstance(fs_rects, list) else [],
            global_fullscreen=bool(is_fullscreen),
        )

    def target_video_height(self) -> int:
        return max(144, int(round(max(240, int(self.virtual_screen_geom[3])) * self.render_scale)))

    def load_video_stream(self, decoder: Any) -> None:
        self.entry = None
        self.storyboard = None
        self.external_video_decoder = decoder

    def clear_video_stream(self) -> None:
        self.external_video_decoder = None
        if self.storyboard is None:
            self._want_visible = False
            self.visible = False

    def load_storyboard(self, entry: StoryboardEntry, storyboard: Any) -> None:
        self.external_video_decoder = None
        self.entry = entry
        self.storyboard = storyboard

    def clear_storyboard(self) -> None:
        self.entry = None
        self.storyboard = None
        self.external_video_decoder = None
        self._want_visible = False
        self.visible = False

    def show_wallpaper(self) -> None:
        self._want_visible = True
        has_content = self.storyboard is not None or self.external_video_decoder is not None
        self.visible = bool(has_content and not self._fullscreen_suppressed)

    def hide_wallpaper(self, *, immediate: bool = False) -> None:
        _ = immediate
        self._want_visible = False
        self.visible = False

    def set_layer_mode(self, mode: str) -> None:
        self.layer_mode = "background" if mode == "background" else "bottom"

    def set_dim_amount(self, dim: float) -> None:
        self.dim_amount = max(0.0, min(0.85, float(dim)))

    def set_video_enabled(self, enabled: bool) -> None:
        self.video_enabled = bool(enabled)

    def set_target_screen(self, screen: Any) -> None:
        _ = screen

    def step_once(self) -> int:
        if self.storyboard is None or self._time_provider is None:
            return 0
        t = self._time_provider()
        self.last_frame_time_ms = t
        sprites = self.storyboard.evaluate_frame(t)
        self.last_sprite_count = len(sprites)
        return self.last_sprite_count

    def close(self) -> None:
        self.clear_storyboard()


def _create_gl_wallpaper_window_class() -> type:
    """Lazily define the optimized Instanced QOpenGLWindow subclass when a live Qt GUI app exists."""
    from OpenGL import GL as gl  # type: ignore[import-not-found]
    from PySide6.QtCore import QRectF, QTimer, Qt
    from PySide6.QtGui import QColor, QImage, QPainter, QRegion, QScreen, QSurfaceFormat, QTransform
    from PySide6.QtOpenGL import QOpenGLWindow

    from core.ui.LayerShellWindow import (
        _WAYLAND_BRIDGE,
        is_wayland_platform,
        qobject_cpp_ptr,
        resolve_target_screen,
    )

    class StoryboardWallpaperWindow(QOpenGLWindow):
        """Fullscreen click-through Instanced OpenGL 3.3 / ES 3.0 Wayland LayerShell surface."""

        MAX_TEXTURES = 480

        def __init__(
            self,
            target_screen: QScreen | None = None,
            predecoder: BackgroundAssetPredecoder | None = None,
        ) -> None:
            fmt = QSurfaceFormat()
            fmt.setAlphaBufferSize(8)
            fmt.setDepthBufferSize(0)
            fmt.setSwapBehavior(QSurfaceFormat.SwapBehavior.DoubleBuffer)
            fmt.setSwapInterval(1)
            super().__init__(QOpenGLWindow.UpdateBehavior.NoPartialUpdate)
            self.setFormat(fmt)

            self._target_screen: QScreen | None = target_screen or resolve_target_screen()
            self._predecoder: BackgroundAssetPredecoder | None = predecoder
            self.entry: StoryboardEntry | None = None
            self.storyboard: Any = None
            self._time_provider: Callable[[], float] | None = None
            self._playing_provider: Callable[[], bool] | None = None

            self.layer_mode: str = "bottom"
            self.dim_amount: float = 0.22
            self.video_enabled: bool = True
            self.fps_divisor: int = 2
            self.render_scale: float = 1.0
            self.use_atlas: bool = True
            self.use_scissor: bool = False
            self.native_hz: int = 60
            self._occluded: bool = False

            self._master_opacity: float = 0.0
            self._target_opacity: float = 0.0
            self._last_tick_mono: float = time.monotonic()
            self._surface_marked_opaque: bool = False

            self._gl_ready: bool = False
            self._is_gles: bool = False
            self._has_base_instance: bool = False
            self._use_qpainter_fallback: bool = False
            self._first_frame_logged: bool = False
            self._paint_error_logged: bool = False

            self._program: int = 0
            self._vao: int = 0
            self._quad_vbo: int = 0
            self._inst_vbo: int = 0
            self._inst_vbo_cap_bytes: int = 0
            self._uniforms: dict[str, int] = {}

            # Offscreen FBO for optional 75%/66%/50% internal render scaling
            self._fbo: int = 0
            self._fbo_tex: int = 0
            self._fbo_size: tuple[int, int] = (0, 0)

            # 2048x2048 2D shelf Texture Atlas for small/medium sprites
            self._atlas_tex: int = 0
            self._atlas_packer = TextureAtlasPacker(_ATLAS_SIZE, _ATLAS_PAD)
            self._atlas_mip_dirty: bool = False

            # Partial-occlusion scissor rect (logical screen-local x, y, w, h) + swapchain flush frames
            self._scissor_rect: tuple[int, int, int, int] | None = None
            self._full_repaint_frames: int = 3

            # Static-frame 64-bit hash skip state
            self._last_painted_hash: int = -1
            self._static_skips: int = 0
            self._pre_eval_result: tuple[int, int, int, int, bool, int] | None = None

            # Pre-allocated instanced draw buffers (zero per-frame heap allocation)
            self._inst_buf = np.empty((8192, _INSTANCE_FLOATS), dtype=np.float32)
            self._single_inst = np.empty((1, _INSTANCE_FLOATS), dtype=np.float32)
            self._batch_buf = np.empty((4096, 4), dtype=np.int32)
            self._unloaded_buf = np.empty((64,), dtype=np.int32)
            self._asset_info: np.ndarray = np.zeros((1, 8), dtype=np.float32)
            self._asset_uvs: np.ndarray = np.zeros((1, 4), dtype=np.float32)
            # Per-asset GL cache: asset_id -> (gl_tex_id, DecodedAsset_meta_tuple)
            self._asset_tex_ids: list[int] = []

            # LRU standalone texture cache: asset_key -> (gl_tex_id, orig_w, orig_h, trim_x0, trim_y0, trim_w, trim_h, is_opaque, u0, v0, uw, vh, in_atlas)
            self._textures: OrderedDict[str, tuple[Any, ...]] = OrderedDict()
            self._qimages: OrderedDict[str, QImage] = OrderedDict()
            self._missing_assets: set[str] = set()
            self._pending_clear_textures: bool = False

            # Optional beatmap background video OR standalone YTM video wallpaper stream
            self._video_decoder: VideoFrameDecoder | None = None
            self._external_video_decoder: Any = None
            self._last_ext_video_token: int = -1
            self._video_tex_id: int = 0
            self._video_tex_size: tuple[int, int] = (0, 0)
            self._last_video_bytes_id: int = 0

            self._layer_bound: bool = False
            self._timer = QTimer(self)
            self._timer.setTimerType(Qt.TimerType.PreciseTimer)
            self._timer.timeout.connect(self._on_frame_tick)

            self.setTitle("shapeless-widget:ext_osu_storyboard_wallpaper")
            self.setFlags(
                Qt.WindowType.FramelessWindowHint
                | Qt.WindowType.WindowDoesNotAcceptFocus
                | Qt.WindowType.WindowTransparentForInput
                | Qt.WindowType.Tool
            )

            if self._target_screen is not None:
                self.setScreen(self._target_screen)
                g = self._target_screen.geometry()
                self.resize(max(1, g.width()), max(1, g.height()))
                if not is_wayland_platform():
                    self.setPosition(g.x(), g.y())
                hz = float(self._target_screen.refreshRate() or 60.0)
                self.native_hz = max(30, min(240, int(round(hz))))

            self._configure_layer_shell()

        @property
        def screen_name(self) -> str:
            if self._target_screen is not None:
                return str(self._target_screen.name() or "")
            return ""

        @property
        def effective_fps(self) -> int:
            return max(15, int(round(self.native_hz / float(normalize_fps_divisor(self.fps_divisor)))))

        def _invalidate_static_cache(self, *, full_frames: int = 2) -> None:
            self._last_painted_hash = -1
            self._pre_eval_result = None
            if full_frames > self._full_repaint_frames:
                self._full_repaint_frames = full_frames

        def _sync_wayland_opaque_region(self, opaque: bool) -> None:
            if not is_wayland_platform() or _WAYLAND_BRIDGE is None:
                return
            if not hasattr(_WAYLAND_BRIDGE, "sw_set_opaque_region"):
                return
            flag = bool(opaque and self.isVisible())
            if flag == self._surface_marked_opaque:
                return
            ptr = qobject_cpp_ptr(self)
            if ptr is None:
                return
            rc = _WAYLAND_BRIDGE.sw_set_opaque_region(
                ptr,
                1 if flag else 0,
                max(1, int(self.width())),
                max(1, int(self.height())),
            )
            if rc == 0:
                self._surface_marked_opaque = flag

        def resizeEvent(self, event: Any) -> None:  # noqa: N802
            super().resizeEvent(event)
            self._invalidate_static_cache(full_frames=3)
            if self._surface_marked_opaque:
                self._surface_marked_opaque = False
                self._sync_wayland_opaque_region(True)

        def _sync_timer_interval(self) -> None:
            interval_ms = max(6, int(round(1000.0 / float(self.effective_fps))))
            if self._occluded:
                if self._timer.isActive():
                    self._timer.stop()
                return
            if self.isVisible():
                if not self._timer.isActive() or self._timer.interval() != interval_ms:
                    self._timer.start(interval_ms)

        def set_fps_divisor(self, divisor: int) -> None:
            self.fps_divisor = normalize_fps_divisor(divisor)
            self._sync_timer_interval()

        def set_render_scale(self, scale: float) -> None:
            norm = normalize_render_scale(scale)
            if abs(norm - self.render_scale) > 1e-4:
                self.render_scale = norm
                self._invalidate_static_cache(full_frames=3)
                if self.isVisible() and not self._occluded:
                    self.update()

        def set_use_atlas(self, enabled: bool) -> None:
            flag = bool(enabled)
            if flag == self.use_atlas:
                return
            self.use_atlas = flag
            self._pending_clear_textures = True
            self._invalidate_static_cache(full_frames=2)
            if self.isVisible() and not self._occluded:
                self.update()

        def set_use_scissor(self, enabled: bool) -> None:
            flag = bool(enabled)
            if flag == self.use_scissor:
                return
            self.use_scissor = flag
            if not flag:
                self._scissor_rect = None
            self._invalidate_static_cache(full_frames=3)
            if self.isVisible() and not self._occluded:
                self.update()

        def set_scissor_rect(self, rect: tuple[int, int, int, int] | None) -> None:
            if rect == self._scissor_rect:
                return
            self._scissor_rect = rect
            # Refresh full double/triple-buffered Wayland swapchain whenever uncovered region shifts
            self._invalidate_static_cache(full_frames=3)
            if self.isVisible() and not self._occluded:
                self.update()

        def set_occluded(self, occluded: bool) -> None:
            flag = bool(occluded)
            if flag == self._occluded:
                return
            self._occluded = flag
            if flag:
                if self._timer.isActive():
                    self._timer.stop()
            else:
                self._last_tick_mono = time.monotonic()
                self._invalidate_static_cache(full_frames=2)
                if self.isVisible() and (self.storyboard is not None or self._external_video_decoder is not None):
                    self._sync_timer_interval()
                    self.update()

        def _configure_layer_shell(self) -> None:
            if _WAYLAND_BRIDGE is None or not is_wayland_platform():
                return
            ptr = qobject_cpp_ptr(self)
            if ptr is None:
                return
            scr_ptr = qobject_cpp_ptr(self._target_screen) if self._target_screen is not None else 0
            layer_val = _LAYER_BACKGROUND if self.layer_mode == "background" else _LAYER_BOTTOM
            rc = _WAYLAND_BRIDGE.sw_configure_layer_shell(
                ptr,
                scr_ptr or 0,
                _ANCHOR_ALL,
                0,
                0,
                0,
                0,
                layer_val,
                _KB_NONE,
                -1,
                b"shapeless-osu-storyboard-wallpaper",
            )
            _WAYLAND_BRIDGE.sw_set_kwin_effects(ptr, 0, 1.0, 1.0, 1.0, None, 0)
            self._layer_bound = rc == 0
            g = self._target_screen.geometry() if self._target_screen is not None else None
            logger.info(
                "Storyboard wallpaper LayerShell configured: screen=%s geom=%s hz=%d fps=%d layer=%s rc=%d",
                self.screen_name or "default",
                f"{g.width()}x{g.height()}+{g.x()}+{g.y()}" if g is not None else "none",
                self.native_hz,
                self.effective_fps,
                self.layer_mode,
                rc,
            )

        def set_clock_providers(
            self,
            time_fn: Callable[[], float],
            playing_fn: Callable[[], bool],
        ) -> None:
            self._time_provider = time_fn
            self._playing_provider = playing_fn

        def set_target_screen(self, screen: QScreen | None) -> None:
            if screen is None or screen is self._target_screen:
                return
            was_vis = self.isVisible()
            if was_vis and is_wayland_platform():
                self._sync_wayland_opaque_region(False)
                self.hide()
            self._target_screen = screen
            self.setScreen(screen)
            g = screen.geometry()
            self.resize(max(1, g.width()), max(1, g.height()))
            if not is_wayland_platform():
                self.setPosition(g.x(), g.y())
            hz = float(screen.refreshRate() or 60.0)
            self.native_hz = max(30, min(240, int(round(hz))))
            self._configure_layer_shell()
            self._invalidate_static_cache(full_frames=3)
            if was_vis:
                self.show()
                if is_wayland_platform():
                    self.setMask(QRegion())
                self._sync_timer_interval()

        def set_layer_mode(self, mode: str) -> None:
            norm = "background" if str(mode).strip().lower() == "background" else "bottom"
            if norm == self.layer_mode:
                return
            self.layer_mode = norm
            layer_val = _LAYER_BACKGROUND if norm == "background" else _LAYER_BOTTOM
            if self._layer_bound and _WAYLAND_BRIDGE is not None:
                ptr = qobject_cpp_ptr(self)
                if ptr is not None:
                    _WAYLAND_BRIDGE.sw_set_layer(ptr, layer_val)
            else:
                self._configure_layer_shell()
            self._invalidate_static_cache(full_frames=2)
            if self.isVisible() and not self._occluded:
                self.update()

        def set_dim_amount(self, dim: float) -> None:
            self.dim_amount = max(0.0, min(0.85, float(dim)))
            self._invalidate_static_cache(full_frames=2)
            if self.isVisible() and not self._occluded:
                self.update()

        def set_video_enabled(self, enabled: bool) -> None:
            self.video_enabled = bool(enabled)
            if not self.video_enabled and self._video_decoder is not None:
                self._video_decoder.close()
                self._video_decoder = None
            elif (
                self.video_enabled
                and self._video_decoder is None
                and self.entry is not None
                and self.storyboard is not None
                and self.entry.video_path is not None
                and self.entry.video_path.is_file()
            ):
                self._video_decoder = VideoFrameDecoder(
                    self.entry.video_path, offset_ms=self.storyboard.video_offset_ms
                )
            self._invalidate_static_cache(full_frames=2)
            if self.isVisible() and not self._occluded:
                self.update()

        def load_video_stream(self, decoder: Any) -> None:
            if self._video_decoder is not None:
                self._video_decoder.close()
                self._video_decoder = None
            self.entry = None
            self.storyboard = None
            self._external_video_decoder = decoder
            self._last_ext_video_token = -1
            self._last_video_bytes_id = 0
            self._video_tex_size = (0, 0)
            self._missing_assets.clear()
            self._qimages.clear()
            self._asset_tex_ids = []
            self._pending_clear_textures = True
            self._first_frame_logged = False
            self._paint_error_logged = False
            self._invalidate_static_cache(full_frames=3)
            if self.isVisible() and not self._occluded:
                self._sync_timer_interval()
                self.update()

        def clear_video_stream(self) -> None:
            self._external_video_decoder = None
            self._last_ext_video_token = -1
            self._last_video_bytes_id = 0
            self._video_tex_size = (0, 0)
            self._invalidate_static_cache(full_frames=2)
            if self.storyboard is None:
                self.hide_wallpaper(immediate=True)

        def load_storyboard(self, entry: StoryboardEntry, storyboard: Any) -> None:
            if self._video_decoder is not None:
                self._video_decoder.close()
                self._video_decoder = None
            self._external_video_decoder = None
            self._last_ext_video_token = -1
            self.entry = entry
            self.storyboard = storyboard
            self._missing_assets.clear()
            self._qimages.clear()
            self._pending_clear_textures = True
            self._first_frame_logged = False
            self._paint_error_logged = False
            self._static_skips = 0
            self._invalidate_static_cache(full_frames=3)

            acount = len(getattr(storyboard, "asset_names", []))
            self._asset_info = np.zeros((max(1, acount), 8), dtype=np.float32)
            self._asset_uvs = np.zeros((max(1, acount), 4), dtype=np.float32)
            self._asset_tex_ids = [0] * acount

            if (
                self.video_enabled
                and entry.video_path is not None
                and entry.video_path.is_file()
            ):
                self._video_decoder = VideoFrameDecoder(
                    entry.video_path, offset_ms=storyboard.video_offset_ms
                )
            if self.isVisible() and not self._occluded:
                self.update()

        def clear_storyboard(self) -> None:
            if self._video_decoder is not None:
                self._video_decoder.close()
                self._video_decoder = None
            self._external_video_decoder = None
            self._last_ext_video_token = -1
            self.entry = None
            self.storyboard = None
            self._missing_assets.clear()
            self._qimages.clear()
            self._asset_tex_ids = []
            self._pending_clear_textures = True
            self._invalidate_static_cache(full_frames=2)
            self.hide_wallpaper(immediate=True)

        def show_wallpaper(self) -> None:
            # Fast idempotent path: avoid resetting the frame timer, flushing static-frame
            # cache, or firing out-of-cadence repaints when already visible and fully opaque.
            if self.isVisible() and self._target_opacity >= 0.996 and self._master_opacity >= 0.996:
                return
            self._target_opacity = 1.0
            self._master_opacity = max(self._master_opacity, 0.05)
            self._last_tick_mono = time.monotonic()
            self._invalidate_static_cache(full_frames=3)
            if not self.isVisible():
                if self._target_screen is not None:
                    g = self._target_screen.geometry()
                    self.setScreen(self._target_screen)
                    self.resize(max(1, g.width()), max(1, g.height()))
                    if not is_wayland_platform():
                        self.setPosition(g.x(), g.y())
                self._configure_layer_shell()
                self._surface_marked_opaque = False
                self.show()
                if is_wayland_platform():
                    self.setMask(QRegion())
                logger.info(
                    "Storyboard wallpaper shown on %s (%dx%d @ %dfps, scale=%d%%, atlas=%s, scissor=%s)",
                    self.screen_name or "default",
                    self.width(),
                    self.height(),
                    self.effective_fps,
                    int(round(self.render_scale * 100)),
                    self.use_atlas,
                    self.use_scissor,
                )
            if not self._occluded:
                self._sync_timer_interval()
                self.update()

        def hide_wallpaper(self, *, immediate: bool = False) -> None:
            self._target_opacity = 0.0
            self._sync_wayland_opaque_region(False)
            self._invalidate_static_cache(full_frames=1)
            if immediate:
                self._master_opacity = 0.0
                self._timer.stop()
                if self.isVisible():
                    self.hide()
                return
            if self.isVisible() and not self._timer.isActive() and not self._occluded:
                self._last_tick_mono = time.monotonic()
                self._timer.start(16)

        def _on_frame_tick(self) -> None:
            if self._occluded:
                self._timer.stop()
                return
            now = time.monotonic()
            dt = max(0.0, min(0.1, now - self._last_tick_mono))
            self._last_tick_mono = now

            fading = abs(self._master_opacity - self._target_opacity) > 0.004
            if fading:
                step = dt / 0.35
                if self._master_opacity < self._target_opacity:
                    self._master_opacity = min(self._target_opacity, self._master_opacity + step)
                else:
                    self._master_opacity = max(self._target_opacity, self._master_opacity - step)
                if self._master_opacity <= 0.004 and self._target_opacity <= 0.004:
                    self._master_opacity = 0.0
                    self._timer.stop()
                    self._sync_wayland_opaque_region(False)
                    if self.isVisible():
                        self.hide()
                    return
                if self._master_opacity < 0.996:
                    self._sync_wayland_opaque_region(False)

            playing = bool(self._playing_provider()) if self._playing_provider is not None else False
            if not (playing or fading):
                return

            # Tier 1 #4: Static-frame hash skip BEFORE waking GL/KWin!
            sb = self.storyboard
            ext_vid = self._external_video_decoder
            if sb is None and ext_vid is not None:
                t_ms = self._time_provider() if self._time_provider is not None else 0.0
                tok = ext_vid.peek_frame_token(t_ms) if hasattr(ext_vid, "peek_frame_token") else -1
                if (
                    not fading
                    and self._master_opacity >= 0.996
                    and self._full_repaint_frames <= 0
                    and tok >= 0
                    and tok == self._last_ext_video_token
                ):
                    self._static_skips += 1
                    return
                self.update()
                return

            if (
                not fading
                and self._master_opacity >= 0.996
                and self._gl_ready
                and not self._use_qpainter_fallback
                and not self._pending_clear_textures
                and self._full_repaint_frames <= 0
                and sb is not None
                and getattr(sb, "is_native", False)
                and not (self.video_enabled and self._video_decoder is not None)
            ):
                t_ms = self._time_provider() if self._time_provider is not None else 0.0
                dpr = float(self.devicePixelRatio() or 1.0)
                vw = max(1.0, float(self.width()) * dpr * self.render_scale)
                vh = max(1.0, float(self.height()) * dpr * self.render_scale)
                sb_scale = vh / 480.0
                sb_off_x = (vw - 640.0 * sb_scale) * 0.5
                sb_min_x = -sb_off_x / sb_scale
                sb_max_x = (vw - sb_off_x) / sb_scale
                dim_scale = max(0.0, 1.0 - self.dim_amount)

                res = sb.evaluate_packed_v2(
                    t_ms,
                    sb_min_x,
                    sb_max_x,
                    1.0,
                    dim_scale,
                    self._asset_info,
                    self._asset_uvs,
                    self._inst_buf,
                    self._batch_buf,
                    self._unloaded_buf,
                )
                _ic, _bc, _cc, unloaded_cnt, _bg_occ, fhash = res
                if unloaded_cnt == 0 and fhash == self._last_painted_hash:
                    self._static_skips += 1
                    return
                self._pre_eval_result = res

            self.update()

        # ------------------------------------------------------------------
        # OpenGL Instanced Lifecycle & Rendering
        # ------------------------------------------------------------------
        @staticmethod
        def _gl_id(val: Any) -> int:
            if isinstance(val, (list, tuple)):
                return int(val[0])
            if hasattr(val, "item"):
                return int(val.item())
            return int(val)

        def _compile_shader(self, stype: int, source: str) -> int:
            sid = gl.glCreateShader(stype)
            gl.glShaderSource(sid, source)
            gl.glCompileShader(sid)
            if not gl.glGetShaderiv(sid, gl.GL_COMPILE_STATUS):
                info = gl.glGetShaderInfoLog(sid)
                logger.error("Storyboard GL shader compile error: %s", info)
                gl.glDeleteShader(sid)
                return 0
            return sid

        def _bind_instance_attribs(self, base_byte: int = 0) -> None:
            gl.glBindBuffer(gl.GL_ARRAY_BUFFER, self._inst_vbo)
            gl.glVertexAttribPointer(1, 4, gl.GL_FLOAT, gl.GL_FALSE, _INSTANCE_STRIDE, ctypes.c_void_p(base_byte + 0))
            gl.glVertexAttribPointer(2, 4, gl.GL_FLOAT, gl.GL_FALSE, _INSTANCE_STRIDE, ctypes.c_void_p(base_byte + 16))
            gl.glVertexAttribPointer(3, 4, gl.GL_FLOAT, gl.GL_FALSE, _INSTANCE_STRIDE, ctypes.c_void_p(base_byte + 32))
            gl.glVertexAttribPointer(4, 4, gl.GL_FLOAT, gl.GL_FALSE, _INSTANCE_STRIDE, ctypes.c_void_p(base_byte + 48))

        def initializeGL(self) -> None:  # noqa: N802
            try:
                ctx = self.context()
                self._is_gles = bool(ctx is not None and ctx.isOpenGLES())
                ver_bytes = gl.glGetString(gl.GL_VERSION)
                ren_bytes = gl.glGetString(gl.GL_RENDERER)
                ver_str = ver_bytes.decode("utf-8", "ignore") if isinstance(ver_bytes, bytes) else str(ver_bytes)
                ren_str = ren_bytes.decode("utf-8", "ignore") if isinstance(ren_bytes, bytes) else str(ren_bytes)

                hdr = (
                    "#version 300 es\nprecision highp float;\n"
                    if self._is_gles
                    else "#version 330 core\n"
                )
                vs = self._compile_shader(gl.GL_VERTEX_SHADER, hdr + _VERT_SRC_BODY)
                fs = self._compile_shader(gl.GL_FRAGMENT_SHADER, hdr + _FRAG_SRC_BODY)
                if not vs or not fs:
                    self._use_qpainter_fallback = True
                    return

                prog = gl.glCreateProgram()
                gl.glAttachShader(prog, vs)
                gl.glAttachShader(prog, fs)
                gl.glLinkProgram(prog)
                gl.glDeleteShader(vs)
                gl.glDeleteShader(fs)
                if not gl.glGetProgramiv(prog, gl.GL_LINK_STATUS):
                    logger.error("Storyboard GL link error: %s", gl.glGetProgramInfoLog(prog))
                    gl.glDeleteProgram(prog)
                    self._use_qpainter_fallback = True
                    return

                self._program = prog
                for name in ("u_viewport", "u_sbTransform", "u_tex"):
                    self._uniforms[name] = gl.glGetUniformLocation(prog, name)

                quad = np.array([0.0, 0.0, 1.0, 0.0, 0.0, 1.0, 1.0, 1.0], dtype=np.float32)
                self._vao = self._gl_id(gl.glGenVertexArrays(1))
                self._quad_vbo = self._gl_id(gl.glGenBuffers(1))
                self._inst_vbo = self._gl_id(gl.glGenBuffers(1))

                gl.glBindVertexArray(self._vao)
                gl.glBindBuffer(gl.GL_ARRAY_BUFFER, self._quad_vbo)
                gl.glBufferData(gl.GL_ARRAY_BUFFER, quad.nbytes, quad, gl.GL_STATIC_DRAW)
                gl.glEnableVertexAttribArray(0)
                gl.glVertexAttribPointer(0, 2, gl.GL_FLOAT, gl.GL_FALSE, 0, None)
                gl.glVertexAttribDivisor(0, 0)

                init_bytes = 256 * _INSTANCE_STRIDE
                gl.glBindBuffer(gl.GL_ARRAY_BUFFER, self._inst_vbo)
                gl.glBufferData(gl.GL_ARRAY_BUFFER, init_bytes, None, gl.GL_STREAM_DRAW)
                self._inst_vbo_cap_bytes = init_bytes
                for loc in (1, 2, 3, 4):
                    gl.glEnableVertexAttribArray(loc)
                    gl.glVertexAttribDivisor(loc, 1)
                self._bind_instance_attribs(0)
                gl.glBindVertexArray(0)

                gl.glDisable(gl.GL_DEPTH_TEST)
                gl.glEnable(gl.GL_BLEND)
                self._has_base_instance = bool(
                    not self._is_gles and bool(getattr(gl, "glDrawArraysInstancedBaseInstance", None))
                )
                self._gl_ready = True
                self._use_qpainter_fallback = False
                logger.info(
                    "Storyboard GPU-Optimized OpenGL ready on %s: %s | %s (base_inst=%s)",
                    self.screen_name or "default",
                    ver_str,
                    ren_str,
                    self._has_base_instance,
                )
            except Exception:
                logger.exception("Storyboard initializeGL failed on %s; using QPainter fallback", self.screen_name)
                self._gl_ready = False
                self._use_qpainter_fallback = True

        def _ensure_atlas(self) -> int:
            if self._atlas_tex:
                return self._atlas_tex
            tex = self._gl_id(gl.glGenTextures(1))
            gl.glBindTexture(gl.GL_TEXTURE_2D, tex)
            zero_buf = bytes(_ATLAS_SIZE * _ATLAS_SIZE * 4)
            gl.glPixelStorei(gl.GL_UNPACK_ALIGNMENT, 1)
            gl.glTexImage2D(
                gl.GL_TEXTURE_2D,
                0,
                gl.GL_RGBA8,
                _ATLAS_SIZE,
                _ATLAS_SIZE,
                0,
                gl.GL_RGBA,
                gl.GL_UNSIGNED_BYTE,
                zero_buf,
            )
            gl.glTexParameteri(gl.GL_TEXTURE_2D, gl.GL_TEXTURE_BASE_LEVEL, 0)
            gl.glTexParameteri(gl.GL_TEXTURE_2D, gl.GL_TEXTURE_MAX_LEVEL, 2)
            gl.glTexParameteri(gl.GL_TEXTURE_2D, gl.GL_TEXTURE_MIN_FILTER, gl.GL_LINEAR_MIPMAP_NEAREST)
            gl.glTexParameteri(gl.GL_TEXTURE_2D, gl.GL_TEXTURE_MAG_FILTER, gl.GL_LINEAR)
            gl.glTexParameteri(gl.GL_TEXTURE_2D, gl.GL_TEXTURE_WRAP_S, gl.GL_CLAMP_TO_EDGE)
            gl.glTexParameteri(gl.GL_TEXTURE_2D, gl.GL_TEXTURE_WRAP_T, gl.GL_CLAMP_TO_EDGE)
            gl.glGenerateMipmap(gl.GL_TEXTURE_2D)
            self._atlas_tex = tex
            self._atlas_packer.reset()
            self._atlas_mip_dirty = False
            return tex

        def _ensure_fbo(self, rw: int, rh: int) -> bool:
            if self._fbo and self._fbo_size == (rw, rh):
                return True
            if self._fbo_tex:
                try:
                    gl.glDeleteTextures([self._fbo_tex])
                except Exception:
                    pass
                self._fbo_tex = 0
            if self._fbo:
                try:
                    gl.glDeleteFramebuffers(1, [self._fbo])
                except Exception:
                    pass
                self._fbo = 0

            tex = self._gl_id(gl.glGenTextures(1))
            gl.glBindTexture(gl.GL_TEXTURE_2D, tex)
            gl.glTexImage2D(gl.GL_TEXTURE_2D, 0, gl.GL_RGBA8, rw, rh, 0, gl.GL_RGBA, gl.GL_UNSIGNED_BYTE, None)
            gl.glTexParameteri(gl.GL_TEXTURE_2D, gl.GL_TEXTURE_MIN_FILTER, gl.GL_LINEAR)
            gl.glTexParameteri(gl.GL_TEXTURE_2D, gl.GL_TEXTURE_MAG_FILTER, gl.GL_LINEAR)
            gl.glTexParameteri(gl.GL_TEXTURE_2D, gl.GL_TEXTURE_WRAP_S, gl.GL_CLAMP_TO_EDGE)
            gl.glTexParameteri(gl.GL_TEXTURE_2D, gl.GL_TEXTURE_WRAP_T, gl.GL_CLAMP_TO_EDGE)

            fbo = self._gl_id(gl.glGenFramebuffers(1))
            gl.glBindFramebuffer(gl.GL_FRAMEBUFFER, fbo)
            gl.glFramebufferTexture2D(gl.GL_FRAMEBUFFER, gl.GL_COLOR_ATTACHMENT0, gl.GL_TEXTURE_2D, tex, 0)
            ok = gl.glCheckFramebufferStatus(gl.GL_FRAMEBUFFER) == gl.GL_FRAMEBUFFER_COMPLETE
            gl.glBindFramebuffer(gl.GL_FRAMEBUFFER, 0)
            if not ok:
                gl.glDeleteFramebuffers(1, [fbo])
                gl.glDeleteTextures([tex])
                return False
            self._fbo = fbo
            self._fbo_tex = tex
            self._fbo_size = (rw, rh)
            return True

        def _flush_textures(self) -> None:
            for rec in self._textures.values():
                tex_id = int(rec[0])
                in_atlas = bool(rec[12])
                if tex_id and not in_atlas:
                    try:
                        gl.glDeleteTextures([tex_id])
                    except Exception:
                        pass
            self._textures.clear()
            if self._atlas_tex:
                try:
                    gl.glDeleteTextures([self._atlas_tex])
                except Exception:
                    pass
                self._atlas_tex = 0
            self._atlas_packer.reset()
            self._atlas_mip_dirty = False
            if self._asset_tex_ids:
                self._asset_tex_ids = [0] * len(self._asset_tex_ids)
            if self._asset_info.size > 0:
                self._asset_info.fill(0.0)
            if self._asset_uvs.size > 0:
                self._asset_uvs.fill(0.0)
            if self._video_tex_id:
                try:
                    gl.glDeleteTextures([self._video_tex_id])
                except Exception:
                    pass
                self._video_tex_id = 0
                self._video_tex_size = (0, 0)
            self._pending_clear_textures = False
            self._invalidate_static_cache(full_frames=3)

        def _upload_decoded_asset(self, asset_key: str, dec: DecodedAsset, *, allow_atlas: bool = True) -> tuple[Any, ...]:
            # Tier 2 #8: Pack small/medium sprites into 2048x2048 2D shelf atlas when enabled!
            if (
                allow_atlas
                and self.use_atlas
                and dec.rgba_bytes_for_atlas is not None
                and dec.trim_w <= _ATLAS_MAX_SPRITE_DIM
                and dec.trim_h <= _ATLAS_MAX_SPRITE_DIM
            ):
                slot = self._atlas_packer.allocate(dec.trim_w, dec.trim_h)
                if slot is not None:
                    ax, ay = slot
                    atlas_tex = self._ensure_atlas()
                    gl.glBindTexture(gl.GL_TEXTURE_2D, atlas_tex)
                    gl.glPixelStorei(gl.GL_UNPACK_ALIGNMENT, 1)
                    gl.glTexSubImage2D(
                        gl.GL_TEXTURE_2D,
                        0,
                        ax,
                        ay,
                        dec.trim_w,
                        dec.trim_h,
                        gl.GL_RGBA,
                        gl.GL_UNSIGNED_BYTE,
                        dec.rgba_bytes_for_atlas,
                    )
                    self._atlas_mip_dirty = True
                    inv = 1.0 / float(_ATLAS_SIZE)
                    rec = (
                        atlas_tex,
                        dec.orig_w,
                        dec.orig_h,
                        dec.trim_x0,
                        dec.trim_y0,
                        dec.trim_w,
                        dec.trim_h,
                        dec.is_opaque,
                        ax * inv,
                        ay * inv,
                        dec.trim_w * inv,
                        dec.trim_h * inv,
                        True,
                    )
                    self._textures[asset_key] = rec
                    return rec

            # Standalone compact texture (GL_RGB8 / GL_RG8 + swizzle / GL_RGBA8) with GL_LINEAR_MIPMAP_NEAREST
            if len(self._textures) >= self.MAX_TEXTURES:
                for k_evict in list(self._textures.keys()):
                    ev = self._textures[k_evict]
                    if not bool(ev[12]):
                        self._textures.pop(k_evict, None)
                        old_id = int(ev[0])
                        gl.glDeleteTextures([old_id])
                        for idx, tid in enumerate(self._asset_tex_ids):
                            if tid == old_id:
                                self._asset_tex_ids[idx] = 0
                                self._asset_info[idx, 0] = 0.0
                                break
                        break

            tex_id = self._gl_id(gl.glGenTextures(1))
            gl.glBindTexture(gl.GL_TEXTURE_2D, tex_id)
            gl.glPixelStorei(gl.GL_UNPACK_ALIGNMENT, 1)

            if dec.gl_format == "rgb8":
                gl.glTexImage2D(
                    gl.GL_TEXTURE_2D, 0, gl.GL_RGB8, dec.trim_w, dec.trim_h, 0,
                    gl.GL_RGB, gl.GL_UNSIGNED_BYTE, dec.raw_bytes,
                )
            elif dec.gl_format == "rg8":
                gl.glTexImage2D(
                    gl.GL_TEXTURE_2D, 0, gl.GL_RG8, dec.trim_w, dec.trim_h, 0,
                    gl.GL_RG, gl.GL_UNSIGNED_BYTE, dec.raw_bytes,
                )
                # Hardware swizzle (R, R, R, G) maps 2-channel luminance+alpha to full RGBA at zero shader cost!
                gl.glTexParameteri(gl.GL_TEXTURE_2D, gl.GL_TEXTURE_SWIZZLE_R, gl.GL_RED)
                gl.glTexParameteri(gl.GL_TEXTURE_2D, gl.GL_TEXTURE_SWIZZLE_G, gl.GL_RED)
                gl.glTexParameteri(gl.GL_TEXTURE_2D, gl.GL_TEXTURE_SWIZZLE_B, gl.GL_RED)
                gl.glTexParameteri(gl.GL_TEXTURE_2D, gl.GL_TEXTURE_SWIZZLE_A, gl.GL_GREEN)
            else:
                gl.glTexImage2D(
                    gl.GL_TEXTURE_2D, 0, gl.GL_RGBA8, dec.trim_w, dec.trim_h, 0,
                    gl.GL_RGBA, gl.GL_UNSIGNED_BYTE, dec.raw_bytes,
                )

            gl.glGenerateMipmap(gl.GL_TEXTURE_2D)
            # Tier 1 #6: GL_LINEAR_MIPMAP_NEAREST cuts texture fetches in half vs trilinear!
            gl.glTexParameteri(gl.GL_TEXTURE_2D, gl.GL_TEXTURE_MIN_FILTER, gl.GL_LINEAR_MIPMAP_NEAREST)
            gl.glTexParameteri(gl.GL_TEXTURE_2D, gl.GL_TEXTURE_MAG_FILTER, gl.GL_LINEAR)
            gl.glTexParameteri(gl.GL_TEXTURE_2D, gl.GL_TEXTURE_WRAP_S, gl.GL_CLAMP_TO_EDGE)
            gl.glTexParameteri(gl.GL_TEXTURE_2D, gl.GL_TEXTURE_WRAP_T, gl.GL_CLAMP_TO_EDGE)

            rec = (
                tex_id,
                dec.orig_w,
                dec.orig_h,
                dec.trim_x0,
                dec.trim_y0,
                dec.trim_w,
                dec.trim_h,
                dec.is_opaque,
                0.0,
                0.0,
                1.0,
                1.0,
                False,
            )
            self._textures[asset_key] = rec
            return rec

        def _get_or_load_texture(
            self,
            asset_key: str,
            *,
            upload_deadline: float | None = None,
            uploaded_so_far: list[int] | None = None,
            allow_atlas: bool = True,
        ) -> tuple[Any, ...] | None:
            cached = self._textures.get(asset_key)
            if cached is not None:
                self._textures.move_to_end(asset_key)
                return cached
            if asset_key in self._missing_assets or self.entry is None:
                return None

            if (
                upload_deadline is not None
                and uploaded_so_far is not None
                and uploaded_so_far[0] >= 3
                and time.monotonic() >= upload_deadline
            ):
                return None

            dec = self._predecoder.pop_decoded(asset_key) if self._predecoder is not None else None
            if dec is None:
                if self._predecoder is not None and self._predecoder.is_known_missing(asset_key):
                    self._missing_assets.add(asset_key)
                    return None
                fpath = self.entry.resolve_asset(asset_key)
                if fpath is None:
                    self._missing_assets.add(asset_key)
                    return None
                dec = decode_image_asset(fpath)
                if dec is None:
                    self._missing_assets.add(asset_key)
                    return None

            rec = self._upload_decoded_asset(asset_key, dec, allow_atlas=allow_atlas)
            if uploaded_so_far is not None:
                uploaded_so_far[0] += 1
            return rec

        def _register_asset_record(self, aid: int, rec: tuple[Any, ...]) -> None:
            tex_id, ow, oh, tx0, ty0, tw, th, is_op, u0, v0, uw, vh, in_atlas = rec
            if 0 <= aid < len(self._asset_tex_ids):
                self._asset_tex_ids[aid] = int(tex_id)
                row = self._asset_info[aid]
                row[0] = float(ow)
                row[1] = float(oh)
                row[2] = float(tx0)
                row[3] = float(ty0)
                row[4] = float(tw)
                row[5] = float(th)
                row[6] = 1.0 if is_op else 0.0
                row[7] = float(_ATLAS_BATCH_GROUP if in_atlas else aid)
                uv = self._asset_uvs[aid]
                uv[0] = float(u0)
                uv[1] = float(v0)
                uv[2] = float(uw)
                uv[3] = float(vh)

        def _flush_atlas_mipmaps_if_dirty(self) -> None:
            if self._atlas_mip_dirty and self._atlas_tex:
                gl.glBindTexture(gl.GL_TEXTURE_2D, self._atlas_tex)
                gl.glGenerateMipmap(gl.GL_TEXTURE_2D)
                self._atlas_mip_dirty = False

        def _upload_instance_array(self, arr: np.ndarray, count: int) -> None:
            nbytes = count * _INSTANCE_STRIDE
            gl.glBindBuffer(gl.GL_ARRAY_BUFFER, self._inst_vbo)
            if nbytes > self._inst_vbo_cap_bytes:
                new_cap = max(nbytes, self._inst_vbo_cap_bytes * 2)
                gl.glBufferData(gl.GL_ARRAY_BUFFER, new_cap, None, gl.GL_STREAM_DRAW)
                self._inst_vbo_cap_bytes = new_cap
            gl.glBufferSubData(gl.GL_ARRAY_BUFFER, 0, nbytes, arr[:count])

        def _draw_single_quad(
            self,
            *,
            solid: bool,
            tex_id: int,
            px0: float,
            py0: float,
            ex_x: float,
            ey_y: float,
            r: float,
            g: float,
            b: float,
            a: float,
            blend: bool = True,
        ) -> None:
            row = self._single_inst[0]
            row[0] = px0
            row[1] = py0
            row[2] = ex_x
            row[3] = 0.0
            row[4] = 0.0
            row[5] = ey_y
            row[6] = 1.0 if solid else 0.0
            row[7] = 0.0
            row[8] = 0.0
            row[9] = 0.0
            row[10] = 1.0
            row[11] = 1.0
            row[12] = r
            row[13] = g
            row[14] = b
            row[15] = a
            self._upload_instance_array(self._single_inst, 1)
            self._bind_instance_attribs(0)
            if blend:
                gl.glEnable(gl.GL_BLEND)
                gl.glBlendFunc(gl.GL_ONE, gl.GL_ONE_MINUS_SRC_ALPHA)
            else:
                gl.glDisable(gl.GL_BLEND)
            if not solid and tex_id:
                gl.glBindTexture(gl.GL_TEXTURE_2D, tex_id)
            gl.glDrawArraysInstanced(gl.GL_TRIANGLE_STRIP, 0, 4, 1)
            if not blend:
                gl.glEnable(gl.GL_BLEND)

        def _get_or_load_qimage(self, asset_key: str) -> QImage | None:
            cached = self._qimages.get(asset_key)
            if cached is not None:
                self._qimages.move_to_end(asset_key)
                return cached
            if asset_key in self._missing_assets or self.entry is None:
                return None
            fpath = self.entry.resolve_asset(asset_key)
            if fpath is None:
                self._missing_assets.add(asset_key)
                return None
            from PySide6.QtGui import QImageReader

            reader = QImageReader(str(fpath))
            reader.setDecideFormatFromContent(True)
            img = reader.read()
            if img.isNull():
                img = QImage(str(fpath))
            if img.isNull() or img.width() <= 0 or img.height() <= 0:
                self._missing_assets.add(asset_key)
                return None
            if len(self._qimages) >= 240:
                self._qimages.popitem(last=False)
            self._qimages[asset_key] = img
            return img

        def _paint_qpainter_fallback(self) -> None:
            sb = self.storyboard
            ext_vid = self._external_video_decoder
            vw = max(1.0, float(self.width()))
            vh = max(1.0, float(self.height()))
            p = QPainter(self)
            try:
                p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
                p.fillRect(QRectF(0.0, 0.0, vw, vh), QColor(0, 0, 0, 0))
                if (sb is None and ext_vid is None) or self._master_opacity <= 0.003:
                    return
                master_a = max(0.0, min(1.0, self._master_opacity))
                t_ms = self._time_provider() if self._time_provider is not None else 0.0
                if sb is None and ext_vid is not None:
                    vframe = ext_vid.get_frame(t_ms)
                    if vframe is None:
                        return
                    vbytes, vtw, vth = vframe
                    qimg = QImage(vbytes, vtw, vth, vtw * 3, QImage.Format.Format_RGB888)
                    cover = max(vw / max(1.0, float(vtw)), vh / max(1.0, float(vth)))
                    dw, dh = float(vtw) * cover, float(vth) * cover
                    p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
                    p.setOpacity(master_a)
                    p.drawImage(QRectF((vw - dw) * 0.5, (vh - dh) * 0.5, dw, dh), qimg)
                    if self.dim_amount > 0.005:
                        p.setOpacity(1.0)
                        p.fillRect(QRectF(0.0, 0.0, vw, vh), QColor(0, 0, 0, int(round(255 * self.dim_amount * master_a))))
                    return
                p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
                p.fillRect(QRectF(0.0, 0.0, vw, vh), QColor(8, 10, 18, int(round(255 * master_a))))

                sb_scale = vh / 480.0
                sb_off_x = (vw - 640.0 * sb_scale) * 0.5

                if sb.background_asset and not sb.background_overridden:
                    bg_img = self._get_or_load_qimage(sb.background_asset)
                    if bg_img is not None:
                        cover = max(vw / max(1.0, bg_img.width()), vh / max(1.0, bg_img.height()))
                        dw, dh = bg_img.width() * cover, bg_img.height() * cover
                        p.setOpacity(master_a)
                        p.drawImage(QRectF((vw - dw) * 0.5, (vh - dh) * 0.5, dw, dh), bg_img)

                for sp in sb.evaluate_frame(t_ms):
                    img = self._get_or_load_qimage(sp.asset_key)
                    if img is None:
                        continue
                    p.save()
                    p.setCompositionMode(
                        QPainter.CompositionMode.CompositionMode_Plus
                        if sp.additive
                        else QPainter.CompositionMode.CompositionMode_SourceOver
                    )
                    p.setOpacity(max(0.0, min(1.0, sp.alpha * master_a)))
                    tr = QTransform()
                    tr.translate(sb_off_x + sp.x * sb_scale, sp.y * sb_scale)
                    if abs(sp.rotation) > 1e-5:
                        tr.rotate(math.degrees(sp.rotation))
                    tr.scale(
                        sp.scale_x * sb_scale * (-1.0 if sp.flip_h else 1.0),
                        sp.scale_y * sb_scale * (-1.0 if sp.flip_v else 1.0),
                    )
                    p.setTransform(tr)
                    p.drawImage(QRectF(-sp.origin_x * img.width(), -sp.origin_y * img.height(), img.width(), img.height()), img)
                    p.restore()

                if self.dim_amount > 0.005:
                    p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
                    p.setOpacity(1.0)
                    p.fillRect(QRectF(0.0, 0.0, vw, vh), QColor(0, 0, 0, int(round(255 * self.dim_amount * master_a))))
            finally:
                p.end()

        def paintGL(self) -> None:  # noqa: N802
            if self._use_qpainter_fallback:
                self._paint_qpainter_fallback()
                return
            if not self._gl_ready:
                return
            try:
                self._paint_gl_inner()
            except Exception:
                if not self._paint_error_logged:
                    self._paint_error_logged = True
                    logger.exception("Storyboard paintGL error on %s; switching to QPainter fallback", self.screen_name)
                self._use_qpainter_fallback = True
                self._paint_qpainter_fallback()

        def _paint_gl_inner(self) -> None:
            if self._pending_clear_textures:
                self._flush_textures()

            dpr = float(self.devicePixelRatio() or 1.0)
            full_w = max(1, int(round(float(self.width()) * dpr)))
            full_h = max(1, int(round(float(self.height()) * dpr)))
            default_fbo = int(self.defaultFramebufferObject())

            sb = self.storyboard
            ext_vid = self._external_video_decoder
            if (sb is None and ext_vid is None) or self._master_opacity <= 0.003:
                self._sync_wayland_opaque_region(False)
                gl.glDisable(gl.GL_SCISSOR_TEST)
                gl.glBindFramebuffer(gl.GL_FRAMEBUFFER, default_fbo)
                gl.glViewport(0, 0, full_w, full_h)
                gl.glClearColor(0.0, 0.0, 0.0, 0.0)
                gl.glClear(gl.GL_COLOR_BUFFER_BIT)
                return

            # Standalone YouTube Music video wallpaper mode (avoids black flash before frame 1,
            # and holds the last uploaded frame smoothly across any brief seek/buffer gap!)
            if sb is None and ext_vid is not None:
                t_ms = self._time_provider() if self._time_provider is not None else 0.0
                vframe = ext_vid.get_frame(t_ms)
                have_prev_tex = bool(self._video_tex_id and self._video_tex_size[0] > 0 and self._video_tex_size[1] > 0)
                if vframe is None and not have_prev_tex:
                    self._last_ext_video_token = 0
                    self._sync_wayland_opaque_region(False)
                    gl.glDisable(gl.GL_SCISSOR_TEST)
                    gl.glBindFramebuffer(gl.GL_FRAMEBUFFER, default_fbo)
                    gl.glViewport(0, 0, full_w, full_h)
                    gl.glClearColor(0.0, 0.0, 0.0, 0.0)
                    gl.glClear(gl.GL_COLOR_BUFFER_BIT)
                    return

                master_a = max(0.0, min(1.0, self._master_opacity))
                fully_opaque = master_a >= 0.996
                self._sync_wayland_opaque_region(fully_opaque)
                dim_scale = max(0.0, 1.0 - self.dim_amount)

                use_fbo = self.render_scale < 0.99
                rw = max(1, int(round(full_w * self.render_scale))) if use_fbo else full_w
                rh = max(1, int(round(full_h * self.render_scale))) if use_fbo else full_h
                if use_fbo and self._ensure_fbo(rw, rh):
                    gl.glBindFramebuffer(gl.GL_FRAMEBUFFER, self._fbo)
                else:
                    use_fbo = False
                    rw, rh = full_w, full_h
                    gl.glBindFramebuffer(gl.GL_FRAMEBUFFER, default_fbo)

                scissor_active = False
                sc_box_fbo: tuple[int, int, int, int] | None = None
                if self._full_repaint_frames > 0:
                    self._full_repaint_frames -= 1
                elif self.use_scissor and self._scissor_rect is not None and fully_opaque:
                    lx, ly, lw, lh = self._scissor_rect
                    sx_ratio = rw / max(1.0, float(self.width()))
                    sy_ratio = rh / max(1.0, float(self.height()))
                    sx0 = max(0, int(math.floor(lx * sx_ratio)))
                    sw = min(rw - sx0, max(1, int(math.ceil(lw * sx_ratio))))
                    sy_top = max(0, int(math.floor(ly * sy_ratio)))
                    sh = min(rh - sy_top, max(1, int(math.ceil(lh * sy_ratio))))
                    sy0_gl = max(0, rh - (sy_top + sh))
                    if sw < rw or sh < rh:
                        gl.glEnable(gl.GL_SCISSOR_TEST)
                        gl.glScissor(sx0, sy0_gl, sw, sh)
                        scissor_active = True
                        sc_box_fbo = (sx0, sy0_gl, sw, sh)
                if not scissor_active:
                    gl.glDisable(gl.GL_SCISSOR_TEST)

                vw, vh = float(rw), float(rh)
                gl.glViewport(0, 0, rw, rh)
                if fully_opaque:
                    gl.glClearColor(0.0, 0.0, 0.0, 1.0)
                else:
                    gl.glClearColor(0.0, 0.0, 0.0, 0.0)
                gl.glClear(gl.GL_COLOR_BUFFER_BIT)

                sb_scale = vh / 480.0
                sb_off_x = (vw - 640.0 * sb_scale) * 0.5
                u = self._uniforms
                gl.glUseProgram(self._program)
                gl.glBindVertexArray(self._vao)
                gl.glActiveTexture(gl.GL_TEXTURE0)
                gl.glUniform1i(u["u_tex"], 0)
                gl.glUniform2f(u["u_viewport"], vw, vh)
                gl.glUniform3f(u["u_sbTransform"], sb_scale, sb_off_x, 0.0)

                if vframe is not None:
                    vbytes, vtw, vth = vframe
                    if not self._video_tex_id:
                        self._video_tex_id = self._gl_id(gl.glGenTextures(1))
                        gl.glBindTexture(gl.GL_TEXTURE_2D, self._video_tex_id)
                        gl.glTexParameteri(gl.GL_TEXTURE_2D, gl.GL_TEXTURE_MIN_FILTER, gl.GL_LINEAR)
                        gl.glTexParameteri(gl.GL_TEXTURE_2D, gl.GL_TEXTURE_MAG_FILTER, gl.GL_LINEAR)
                        gl.glTexParameteri(gl.GL_TEXTURE_2D, gl.GL_TEXTURE_WRAP_S, gl.GL_CLAMP_TO_EDGE)
                        gl.glTexParameteri(gl.GL_TEXTURE_2D, gl.GL_TEXTURE_WRAP_T, gl.GL_CLAMP_TO_EDGE)
                    else:
                        gl.glBindTexture(gl.GL_TEXTURE_2D, self._video_tex_id)
                    if id(vbytes) != self._last_video_bytes_id:
                        gl.glPixelStorei(gl.GL_UNPACK_ALIGNMENT, 1)
                        if self._video_tex_size != (vtw, vth):
                            gl.glTexImage2D(
                                gl.GL_TEXTURE_2D, 0, gl.GL_RGB8, vtw, vth, 0,
                                gl.GL_RGB, gl.GL_UNSIGNED_BYTE, vbytes,
                            )
                            self._video_tex_size = (vtw, vth)
                        else:
                            gl.glTexSubImage2D(
                                gl.GL_TEXTURE_2D, 0, 0, 0, vtw, vth,
                                gl.GL_RGB, gl.GL_UNSIGNED_BYTE, vbytes,
                            )
                        self._last_video_bytes_id = id(vbytes)
                else:
                    vtw, vth = self._video_tex_size
                    gl.glBindTexture(gl.GL_TEXTURE_2D, self._video_tex_id)

                cover = max((vw / sb_scale) / max(1.0, float(vtw)), 480.0 / max(1.0, float(vth)))
                dw = float(vtw) * cover
                dh = float(vth) * cover
                self._draw_single_quad(
                    solid=False,
                    tex_id=self._video_tex_id,
                    px0=320.0 - dw * 0.5,
                    py0=240.0 - dh * 0.5,
                    ex_x=dw,
                    ey_y=dh,
                    r=dim_scale,
                    g=dim_scale,
                    b=dim_scale,
                    a=master_a,
                    blend=not fully_opaque,
                )
                gl.glBindVertexArray(0)
                gl.glUseProgram(0)
                if scissor_active:
                    gl.glDisable(gl.GL_SCISSOR_TEST)

                if use_fbo:
                    gl.glBindFramebuffer(gl.GL_READ_FRAMEBUFFER, self._fbo)
                    gl.glBindFramebuffer(gl.GL_DRAW_FRAMEBUFFER, default_fbo)
                    if sc_box_fbo is not None:
                        sx0, sy0_gl, sw, sh = sc_box_fbo
                        inv_s = 1.0 / self.render_scale
                        dx0 = max(0, int(math.floor(sx0 * inv_s)))
                        dy0 = max(0, int(math.floor(sy0_gl * inv_s)))
                        dx1 = min(full_w, int(math.ceil((sx0 + sw) * inv_s)))
                        dy1 = min(full_h, int(math.ceil((sy0_gl + sh) * inv_s)))
                        gl.glBlitFramebuffer(
                            sx0, sy0_gl, sx0 + sw, sy0_gl + sh,
                            dx0, dy0, dx1, dy1,
                            gl.GL_COLOR_BUFFER_BIT,
                            gl.GL_LINEAR,
                        )
                    else:
                        gl.glBlitFramebuffer(
                            0, 0, rw, rh,
                            0, 0, full_w, full_h,
                            gl.GL_COLOR_BUFFER_BIT,
                            gl.GL_LINEAR,
                        )
                    gl.glBindFramebuffer(gl.GL_FRAMEBUFFER, default_fbo)

                if hasattr(ext_vid, "peek_frame_token"):
                    self._last_ext_video_token = ext_vid.peek_frame_token(t_ms)
                if not self._first_frame_logged:
                    self._first_frame_logged = True
                    logger.info(
                        "YouTube Music video wallpaper first frame painted on %s: src=%dx%d render=%dx%d win=%dx%d",
                        self.screen_name or "default",
                        vtw,
                        vth,
                        rw,
                        rh,
                        full_w,
                        full_h,
                    )
                return

            master_a = max(0.0, min(1.0, self._master_opacity))
            fully_opaque = master_a >= 0.996
            self._sync_wayland_opaque_region(fully_opaque)

            dim_scale = max(0.0, 1.0 - self.dim_amount)
            use_fbo = self.render_scale < 0.99
            rw = max(1, int(round(full_w * self.render_scale))) if use_fbo else full_w
            rh = max(1, int(round(full_h * self.render_scale))) if use_fbo else full_h
            if use_fbo and self._ensure_fbo(rw, rh):
                gl.glBindFramebuffer(gl.GL_FRAMEBUFFER, self._fbo)
            else:
                use_fbo = False
                rw, rh = full_w, full_h
                gl.glBindFramebuffer(gl.GL_FRAMEBUFFER, default_fbo)

            # Tier 2 #9: Optional partial-occlusion glScissor (bypassed for 3 frames on window move!)
            scissor_active = False
            sc_box_fbo: tuple[int, int, int, int] | None = None
            if self._full_repaint_frames > 0:
                self._full_repaint_frames -= 1
            elif self.use_scissor and self._scissor_rect is not None and fully_opaque:
                lx, ly, lw, lh = self._scissor_rect
                sx_ratio = rw / max(1.0, float(self.width()))
                sy_ratio = rh / max(1.0, float(self.height()))
                sx0 = max(0, int(math.floor(lx * sx_ratio)))
                sw = min(rw - sx0, max(1, int(math.ceil(lw * sx_ratio))))
                # Convert top-left screen coords to bottom-left OpenGL scissor coords
                sy_top = max(0, int(math.floor(ly * sy_ratio)))
                sh = min(rh - sy_top, max(1, int(math.ceil(lh * sy_ratio))))
                sy0_gl = max(0, rh - (sy_top + sh))
                if sw < rw or sh < rh:
                    gl.glEnable(gl.GL_SCISSOR_TEST)
                    gl.glScissor(sx0, sy0_gl, sw, sh)
                    scissor_active = True
                    sc_box_fbo = (sx0, sy0_gl, sw, sh)

            if not scissor_active:
                gl.glDisable(gl.GL_SCISSOR_TEST)

            vw = float(rw)
            vh = float(rh)
            gl.glViewport(0, 0, rw, rh)

            # Tier 1 #2: Hardware fast-clear directly to dimmed dark backing (zero full-screen backing quad!)
            if fully_opaque:
                gl.glClearColor(0.03 * dim_scale, 0.04 * dim_scale, 0.07 * dim_scale, 1.0)
                gl.glClear(gl.GL_COLOR_BUFFER_BIT)
            else:
                gl.glClearColor(0.0, 0.0, 0.0, 0.0)
                gl.glClear(gl.GL_COLOR_BUFFER_BIT)

            t_ms = self._time_provider() if self._time_provider is not None else 0.0
            upload_deadline = time.monotonic() + _UPLOAD_BUDGET_SEC
            uploaded_cnt = [0]

            sb_scale = vh / 480.0
            sb_off_x = (vw - 640.0 * sb_scale) * 0.5
            sb_min_x = -sb_off_x / sb_scale
            sb_max_x = (vw - sb_off_x) / sb_scale

            u = self._uniforms
            gl.glUseProgram(self._program)
            gl.glBindVertexArray(self._vao)
            gl.glActiveTexture(gl.GL_TEXTURE0)
            gl.glUniform1i(u["u_tex"], 0)
            gl.glUniform2f(u["u_viewport"], vw, vh)
            gl.glUniform3f(u["u_sbTransform"], sb_scale, sb_off_x, 0.0)

            # Fade-in dark backing only during the brief 350ms crossfade
            if not fully_opaque:
                self._draw_single_quad(
                    solid=True,
                    tex_id=0,
                    px0=sb_min_x,
                    py0=0.0,
                    ex_x=(sb_max_x - sb_min_x),
                    ey_y=480.0,
                    r=0.03 * dim_scale,
                    g=0.04 * dim_scale,
                    b=0.07 * dim_scale,
                    a=master_a,
                    blend=True,
                )

            # Evaluate native C++17 sprites BEFORE drawing default BG/video so opaque cover culling can skip them!
            drawn_sprites = 0
            drawn_batches = 0
            culled_sprites = 0
            bg_occluded = False
            frame_hash = -1
            native_eval_data: tuple[int, int, int, int, bool, int] | None = None

            if getattr(sb, "is_native", False):
                if self._pre_eval_result is not None:
                    native_eval_data = self._pre_eval_result
                    self._pre_eval_result = None
                else:
                    native_eval_data = sb.evaluate_packed_v2(
                        t_ms,
                        sb_min_x,
                        sb_max_x,
                        master_a,
                        dim_scale,
                        self._asset_info,
                        self._asset_uvs,
                        self._inst_buf,
                        self._batch_buf,
                        self._unloaded_buf,
                    )
                inst_cnt, batch_cnt, culled_sprites, unloaded_cnt, bg_occluded, frame_hash = native_eval_data

                # Upload newly visible textures within 5ms frame budget & re-evaluate once so frame 1 is complete
                if unloaded_cnt > 0:
                    loaded_any = False
                    asset_names = sb.asset_names
                    for ui in range(unloaded_cnt):
                        aid = int(self._unloaded_buf[ui])
                        if 0 <= aid < len(asset_names):
                            rec = self._get_or_load_texture(
                                asset_names[aid],
                                upload_deadline=upload_deadline,
                                uploaded_so_far=uploaded_cnt,
                                allow_atlas=True,
                            )
                            if rec is not None:
                                self._register_asset_record(aid, rec)
                                loaded_any = True
                    self._flush_atlas_mipmaps_if_dirty()
                    if loaded_any:
                        native_eval_data = sb.evaluate_packed_v2(
                            t_ms,
                            sb_min_x,
                            sb_max_x,
                            master_a,
                            dim_scale,
                            self._asset_info,
                            self._asset_uvs,
                            self._inst_buf,
                            self._batch_buf,
                            self._unloaded_buf,
                        )
                        inst_cnt, batch_cnt, culled_sprites, unloaded_cnt, bg_occluded, frame_hash = native_eval_data

            # 2. Default beatmap background (skipped if storyboard overrides OR opaque cover sprite hides it!)
            bg_loaded = False
            if not bg_occluded and sb.background_asset and not sb.background_overridden:
                bg_rec = self._get_or_load_texture(sb.background_asset, allow_atlas=False)
                if bg_rec is not None:
                    bg_loaded = True
                    bg_tex_id, bg_w, bg_h = int(bg_rec[0]), float(bg_rec[1]), float(bg_rec[2])
                    bg_opaque = bool(bg_rec[7])
                    cover = max((vw / sb_scale) / max(1.0, bg_w), 480.0 / max(1.0, bg_h))
                    dw = bg_w * cover
                    dh = bg_h * cover
                    self._draw_single_quad(
                        solid=False,
                        tex_id=bg_tex_id,
                        px0=320.0 - dw * 0.5,
                        py0=240.0 - dh * 0.5,
                        ex_x=dw,
                        ey_y=dh,
                        r=dim_scale,
                        g=dim_scale,
                        b=dim_scale,
                        a=master_a,
                        blend=not (fully_opaque and bg_opaque),
                    )

            # 3. Optional beatmap video (uploaded as GL_RGB8, skipped if opaque cover hides it!)
            if not bg_occluded and self.video_enabled and self._video_decoder is not None:
                vframe = self._video_decoder.get_frame(t_ms)
                if vframe is not None:
                    vbytes, vtw, vth = vframe
                    if not self._video_tex_id:
                        self._video_tex_id = self._gl_id(gl.glGenTextures(1))
                        gl.glBindTexture(gl.GL_TEXTURE_2D, self._video_tex_id)
                        gl.glTexParameteri(gl.GL_TEXTURE_2D, gl.GL_TEXTURE_MIN_FILTER, gl.GL_LINEAR)
                        gl.glTexParameteri(gl.GL_TEXTURE_2D, gl.GL_TEXTURE_MAG_FILTER, gl.GL_LINEAR)
                        gl.glTexParameteri(gl.GL_TEXTURE_2D, gl.GL_TEXTURE_WRAP_S, gl.GL_CLAMP_TO_EDGE)
                        gl.glTexParameteri(gl.GL_TEXTURE_2D, gl.GL_TEXTURE_WRAP_T, gl.GL_CLAMP_TO_EDGE)
                    else:
                        gl.glBindTexture(gl.GL_TEXTURE_2D, self._video_tex_id)
                    if id(vbytes) != self._last_video_bytes_id:
                        gl.glPixelStorei(gl.GL_UNPACK_ALIGNMENT, 1)
                        if self._video_tex_size != (vtw, vth):
                            gl.glTexImage2D(
                                gl.GL_TEXTURE_2D, 0, gl.GL_RGB8, vtw, vth, 0,
                                gl.GL_RGB, gl.GL_UNSIGNED_BYTE, vbytes,
                            )
                            self._video_tex_size = (vtw, vth)
                        else:
                            gl.glTexSubImage2D(
                                gl.GL_TEXTURE_2D, 0, 0, 0, vtw, vth,
                                gl.GL_RGB, gl.GL_UNSIGNED_BYTE, vbytes,
                            )
                        self._last_video_bytes_id = id(vbytes)
                    cover = max((vw / sb_scale) / max(1.0, float(vtw)), 480.0 / max(1.0, float(vth)))
                    dw = float(vtw) * cover
                    dh = float(vth) * cover
                    self._draw_single_quad(
                        solid=False,
                        tex_id=self._video_tex_id,
                        px0=320.0 - dw * 0.5,
                        py0=240.0 - dh * 0.5,
                        ex_x=dw,
                        ey_y=dh,
                        r=dim_scale,
                        g=dim_scale,
                        b=dim_scale,
                        a=master_a,
                        blend=not fully_opaque,
                    )

            # 4. Instanced Batched Storyboard Sprites (NO dim veil pass needed — dim_scale is in v_color.rgb!)
            if native_eval_data is not None:
                inst_cnt, batch_cnt, culled_sprites, unloaded_cnt, bg_occluded, frame_hash = native_eval_data
                if inst_cnt > 0 and batch_cnt > 0:
                    self._upload_instance_array(self._inst_buf, inst_cnt)
                    if self._has_base_instance:
                        self._bind_instance_attribs(0)
                    last_tex_id = -1
                    last_additive = -1
                    batches = self._batch_buf
                    tex_ids = self._asset_tex_ids

                    for bi in range(batch_cnt):
                        bgroup = int(batches[bi, 0])
                        add_i = int(batches[bi, 1])
                        first = int(batches[bi, 2])
                        cnt = int(batches[bi, 3])
                        tex_id = self._atlas_tex if bgroup == _ATLAS_BATCH_GROUP else (
                            tex_ids[bgroup] if 0 <= bgroup < len(tex_ids) else 0
                        )
                        if not tex_id:
                            continue

                        # Opaque-first GL_BLEND bypass when batch 0 is a full-screen opaque cover sprite!
                        skip_blend = (bi == 0 and bg_occluded and fully_opaque and add_i == 0 and cnt == 1)
                        if skip_blend:
                            gl.glDisable(gl.GL_BLEND)
                            last_additive = -2
                        elif add_i != last_additive:
                            gl.glEnable(gl.GL_BLEND)
                            if add_i:
                                gl.glBlendFuncSeparate(gl.GL_ONE, gl.GL_ONE, gl.GL_ZERO, gl.GL_ONE)
                            else:
                                gl.glBlendFunc(gl.GL_ONE, gl.GL_ONE_MINUS_SRC_ALPHA)
                            last_additive = add_i

                        if tex_id != last_tex_id:
                            gl.glBindTexture(gl.GL_TEXTURE_2D, tex_id)
                            last_tex_id = tex_id

                        if self._has_base_instance:
                            gl.glDrawArraysInstancedBaseInstance(gl.GL_TRIANGLE_STRIP, 0, 4, cnt, first)
                        else:
                            self._bind_instance_attribs(first * _INSTANCE_STRIDE)
                            gl.glDrawArraysInstanced(gl.GL_TRIANGLE_STRIP, 0, 4, cnt)
                        drawn_batches += 1
                        drawn_sprites += cnt
                    gl.glEnable(gl.GL_BLEND)
                if unloaded_cnt == 0 and fully_opaque:
                    self._last_painted_hash = frame_hash
            else:
                # Pure-Python fallback using the exact same affine instanced shader
                active_sprites: list[EvaluatedSprite] = sb.evaluate_frame(t_ms)
                if active_sprites:
                    n_cap = min(len(active_sprites), self._inst_buf.shape[0])
                    buf = self._inst_buf
                    runs: list[tuple[int, bool, int, int]] = []
                    ic = 0
                    for sp in active_sprites[:n_cap]:
                        rec = self._get_or_load_texture(
                            sp.asset_key,
                            upload_deadline=upload_deadline,
                            uploaded_so_far=uploaded_cnt,
                            allow_atlas=True,
                        )
                        if rec is None:
                            continue
                        tex_id, ow, oh, tx0, ty0, tw, th, _is_op, u0, v0, uw, vh_uv, _in_at = rec
                        lx0 = ((ow - tx0 - tw) if sp.flip_h else tx0) - sp.origin_x * ow
                        ly0 = ((oh - ty0 - th) if sp.flip_v else ty0) - sp.origin_y * oh
                        vx0, vy0 = lx0 * sp.scale_x, ly0 * sp.scale_y
                        w_s, h_s = tw * sp.scale_x, th * sp.scale_y
                        if abs(sp.rotation) < 1e-4:
                            px0, py0, ex_x, ex_y, ey_x, ey_y = sp.x + vx0, sp.y + vy0, w_s, 0.0, 0.0, h_s
                        else:
                            c, s = math.cos(sp.rotation), math.sin(sp.rotation)
                            px0 = sp.x + vx0 * c - vy0 * s
                            py0 = sp.y + vx0 * s + vy0 * c
                            ex_x, ex_y = w_s * c, w_s * s
                            ey_x, ey_y = -h_s * s, h_s * c
                        if sp.flip_h:
                            u0, uw = u0 + uw, -uw
                        if sp.flip_v:
                            v0, vh_uv = v0 + vh_uv, -vh_uv
                        buf[ic, 0] = px0
                        buf[ic, 1] = py0
                        buf[ic, 2] = ex_x
                        buf[ic, 3] = ex_y
                        buf[ic, 4] = ey_x
                        buf[ic, 5] = ey_y
                        buf[ic, 6] = 0.0
                        buf[ic, 7] = 0.0
                        buf[ic, 8] = u0
                        buf[ic, 9] = v0
                        buf[ic, 10] = uw
                        buf[ic, 11] = vh_uv
                        buf[ic, 12] = sp.r * dim_scale
                        buf[ic, 13] = sp.g * dim_scale
                        buf[ic, 14] = sp.b * dim_scale
                        buf[ic, 15] = sp.alpha * master_a
                        if runs and runs[-1][0] == tex_id and runs[-1][1] == sp.additive:
                            r0 = runs[-1]
                            runs[-1] = (r0[0], r0[1], r0[2], r0[3] + 1)
                        else:
                            runs.append((tex_id, sp.additive, ic, 1))
                        ic += 1
                    self._flush_atlas_mipmaps_if_dirty()
                    if ic > 0:
                        self._upload_instance_array(buf, ic)
                        if self._has_base_instance:
                            self._bind_instance_attribs(0)
                        last_add_b: bool | None = None
                        for tex_id, add_b, first, cnt in runs:
                            if add_b != last_add_b:
                                if add_b:
                                    gl.glBlendFuncSeparate(gl.GL_ONE, gl.GL_ONE, gl.GL_ZERO, gl.GL_ONE)
                                else:
                                    gl.glBlendFunc(gl.GL_ONE, gl.GL_ONE_MINUS_SRC_ALPHA)
                                last_add_b = add_b
                            gl.glBindTexture(gl.GL_TEXTURE_2D, tex_id)
                            if self._has_base_instance:
                                gl.glDrawArraysInstancedBaseInstance(gl.GL_TRIANGLE_STRIP, 0, 4, cnt, first)
                            else:
                                self._bind_instance_attribs(first * _INSTANCE_STRIDE)
                                gl.glDrawArraysInstanced(gl.GL_TRIANGLE_STRIP, 0, 4, cnt)
                            drawn_batches += 1
                            drawn_sprites += cnt

            gl.glBindVertexArray(0)
            gl.glUseProgram(0)
            if scissor_active:
                gl.glDisable(gl.GL_SCISSOR_TEST)

            # 5. Linear hardware upscale blit when internal render_scale < 100%
            if use_fbo:
                gl.glBindFramebuffer(gl.GL_READ_FRAMEBUFFER, self._fbo)
                gl.glBindFramebuffer(gl.GL_DRAW_FRAMEBUFFER, default_fbo)
                if sc_box_fbo is not None:
                    sx0, sy0_gl, sw, sh = sc_box_fbo
                    inv_s = 1.0 / self.render_scale
                    dx0 = max(0, int(math.floor(sx0 * inv_s)))
                    dy0 = max(0, int(math.floor(sy0_gl * inv_s)))
                    dx1 = min(full_w, int(math.ceil((sx0 + sw) * inv_s)))
                    dy1 = min(full_h, int(math.ceil((sy0_gl + sh) * inv_s)))
                    gl.glBlitFramebuffer(
                        sx0, sy0_gl, sx0 + sw, sy0_gl + sh,
                        dx0, dy0, dx1, dy1,
                        gl.GL_COLOR_BUFFER_BIT,
                        gl.GL_LINEAR,
                    )
                else:
                    gl.glBlitFramebuffer(
                        0, 0, rw, rh,
                        0, 0, full_w, full_h,
                        gl.GL_COLOR_BUFFER_BIT,
                        gl.GL_LINEAR,
                    )
                gl.glBindFramebuffer(gl.GL_FRAMEBUFFER, default_fbo)

            if not self._first_frame_logged:
                self._first_frame_logged = True
                logger.info(
                    "Storyboard first frame painted (GPU-Opt v2, native=%s) on %s: "
                    "win=%dx%d render=%dx%d bg=%s bg_occ=%s sprites=%d batches=%d culled=%d atlas=%d fps=%d",
                    bool(getattr(sb, "is_native", False)),
                    self.screen_name or "default",
                    full_w,
                    full_h,
                    rw,
                    rh,
                    bg_loaded,
                    bg_occluded,
                    drawn_sprites,
                    drawn_batches,
                    culled_sprites,
                    self._atlas_packer.count,
                    self.effective_fps,
                )

        def close(self) -> bool:
            self._timer.stop()
            self._sync_wayland_opaque_region(False)
            if self._video_decoder is not None:
                self._video_decoder.close()
                self._video_decoder = None
            if self._gl_ready and self.context() is not None:
                try:
                    self.makeCurrent()
                    self._flush_textures()
                    if self._fbo_tex:
                        gl.glDeleteTextures([self._fbo_tex])
                        self._fbo_tex = 0
                    if self._fbo:
                        gl.glDeleteFramebuffers(1, [self._fbo])
                        self._fbo = 0
                    for vbo_attr in ("_quad_vbo", "_inst_vbo"):
                        vid = getattr(self, vbo_attr, 0)
                        if vid:
                            gl.glDeleteBuffers(1, [vid])
                            setattr(self, vbo_attr, 0)
                    if self._vao:
                        gl.glDeleteVertexArrays(1, [self._vao])
                        self._vao = 0
                    if self._program:
                        gl.glDeleteProgram(self._program)
                        self._program = 0
                    self.doneCurrent()
                except Exception:
                    pass
            return super().close()

    return StoryboardWallpaperWindow


class MultiScreenWallpaperManager:
    """Manages StoryboardWallpaperWindow surfaces with per-monitor fullscreen, occlusion & scissor."""

    def __init__(
        self,
        window_cls: type,
        *,
        screen_mode: str = "auto",
        fps_divisor: int = 2,
        render_scale: float = 1.0,
        use_atlas: bool = True,
        use_scissor: bool = False,
        hide_on_fullscreen: bool = True,
        pause_on_occluded: bool = True,
        auto_screen_resolver: Callable[[], str] | None = None,
    ) -> None:
        self._window_cls = window_cls
        self._predecoder = BackgroundAssetPredecoder()
        self.screen_mode: str = str(screen_mode or "auto").strip() or "auto"
        self.fps_divisor: int = normalize_fps_divisor(fps_divisor)
        self.render_scale: float = normalize_render_scale(render_scale)
        self.use_atlas: bool = bool(use_atlas)
        self.use_scissor: bool = bool(use_scissor)
        self.hide_on_fullscreen: bool = bool(hide_on_fullscreen)
        self.pause_on_occluded: bool = bool(pause_on_occluded)
        self._auto_screen_resolver = auto_screen_resolver
        self._windows: dict[str, Any] = {}

        self.entry: StoryboardEntry | None = None
        self.storyboard: Any = None
        self.external_video_decoder: Any = None
        self._time_provider: Callable[[], float] | None = None
        self._playing_provider: Callable[[], bool] | None = None
        self.layer_mode: str = "bottom"
        self.dim_amount: float = 0.22
        self.video_enabled: bool = True
        self._want_visible: bool = False

        self._window_entries: list[dict[str, Any]] = []
        self._fullscreen_rects: list[dict[str, Any]] = []
        self._global_fullscreen: bool = False
        self._all_suppressed_reason: str = ""

        self._hook_screen_signals()
        self.refresh_screens()

    def _hook_screen_signals(self) -> None:
        try:
            from PySide6.QtGui import QGuiApplication

            app = QGuiApplication.instance()
            if app is not None:
                app.screenAdded.connect(lambda _s: self.refresh_screens())
                app.screenRemoved.connect(lambda _s: self.refresh_screens())
        except Exception:
            pass

    def _resolve_desired_screens(self) -> list[Any]:
        from PySide6.QtGui import QGuiApplication
        from core.ui.LayerShellWindow import resolve_target_screen

        screens = list(QGuiApplication.screens())
        if not screens:
            primary = QGuiApplication.primaryScreen()
            return [primary] if primary is not None else []

        mode = self.screen_mode.strip()
        if mode.lower() == "all":
            return screens

        preferred = ""
        if mode.lower() == "auto":
            if self._auto_screen_resolver is not None:
                try:
                    preferred = str(self._auto_screen_resolver() or "").strip()
                except Exception:
                    preferred = ""
        else:
            preferred = mode

        chosen = resolve_target_screen(preferred or None)
        if chosen is not None:
            return [chosen]
        return [screens[0]]

    def _evaluate_screen_state(self, scr: Any) -> tuple[str, tuple[int, int, int, int] | None]:
        """Return ``(suppression_reason, optional_scissor_rect)`` for a single monitor."""
        try:
            g = scr.geometry()
            ag = scr.availableGeometry()
            s_rect = (int(g.x()), int(g.y()), int(g.width()), int(g.height()))
            a_rect = (int(ag.x()), int(ag.y()), int(ag.width()), int(ag.height()))
            if a_rect[2] <= 0 or a_rect[3] <= 0:
                a_rect = s_rect
        except Exception:
            return ("", None)

        if self.hide_on_fullscreen:
            fs_boxes = [
                (
                    int(r.get("x", 0)),
                    int(r.get("y", 0)),
                    int(r.get("w", r.get("width", 0))),
                    int(r.get("h", r.get("height", 0))),
                )
                for r in self._fullscreen_rects
                if not is_transparent_window_entry(r)
            ]
            if fs_boxes:
                if compute_rect_union_coverage_ratio(s_rect, fs_boxes) >= 0.85:
                    return ("fullscreen", None)
            elif self._global_fullscreen and not self._fullscreen_rects and not self._window_entries:
                return ("fullscreen", None)

        win_boxes = [
            (
                int(r.get("x", 0)),
                int(r.get("y", 0)),
                int(r.get("w", r.get("width", 0))),
                int(r.get("h", r.get("height", 0))),
            )
            for r in self._window_entries
            if not bool(r.get("is_desktop"))
            and not bool(r.get("self_window"))
            and not is_transparent_window_entry(r)
        ]

        if self.pause_on_occluded and win_boxes:
            if compute_rect_union_coverage_ratio(a_rect, win_boxes) >= 0.96:
                return ("occluded", None)

        scissor_rect: tuple[int, int, int, int] | None = None
        if self.use_scissor and win_boxes:
            ub = compute_uncovered_bounding_box(s_rect, win_boxes)
            if ub is not None and (ub[2] * ub[3]) < int(s_rect[2] * s_rect[3] * 0.88):
                scissor_rect = ub

        return ("", scissor_rect)

    def refresh_screens(self) -> None:
        desired = self._resolve_desired_screens()
        desired_by_name = {
            (str(s.name() or f"screen_{i}")): s for i, s in enumerate(desired) if s is not None
        }

        for name in list(self._windows.keys()):
            if name not in desired_by_name:
                win = self._windows.pop(name)
                try:
                    win.close()
                except Exception:
                    pass

        for name, scr in desired_by_name.items():
            if name not in self._windows:
                win = self._window_cls(target_screen=scr, predecoder=self._predecoder)
                win.set_layer_mode(self.layer_mode)
                win.set_dim_amount(self.dim_amount)
                win.set_video_enabled(self.video_enabled)
                win.set_fps_divisor(self.fps_divisor)
                win.set_render_scale(self.render_scale)
                win.set_use_atlas(self.use_atlas)
                win.set_use_scissor(self.use_scissor)
                if self._time_provider is not None and self._playing_provider is not None:
                    win.set_clock_providers(self._time_provider, self._playing_provider)
                if self.entry is not None and self.storyboard is not None:
                    win.load_storyboard(self.entry, self.storyboard)
                elif self.external_video_decoder is not None:
                    win.load_video_stream(self.external_video_decoder)
                self._windows[name] = win
            else:
                self._windows[name].set_target_screen(scr)

        self._sync_window_visibility(immediate_hide=True)

    def _sync_window_visibility(self, *, immediate_hide: bool = False) -> tuple[bool, str]:
        any_running = False
        reasons: list[str] = []
        has_content = self.storyboard is not None or self.external_video_decoder is not None
        for win in self._windows.values():
            scr = getattr(win, "_target_screen", None)
            reason, sc_rect = self._evaluate_screen_state(scr) if scr is not None else ("", None)
            win.set_scissor_rect(sc_rect)
            if reason == "fullscreen":
                win.set_occluded(True)
                win.hide_wallpaper(immediate=True)
                reasons.append("fullscreen")
            elif reason == "occluded":
                if self._want_visible and has_content and not win.isVisible():
                    win.show_wallpaper()
                win.set_occluded(True)
                reasons.append("occluded")
            else:
                win.set_occluded(False)
                if self._want_visible and has_content:
                    win.show_wallpaper()
                    any_running = True
                else:
                    win.hide_wallpaper(immediate=immediate_hide)

        if self.external_video_decoder is not None and hasattr(self.external_video_decoder, "set_paused"):
            self.external_video_decoder.set_paused(not any_running)

        if any_running or not reasons or not self._want_visible:
            self._all_suppressed_reason = ""
        elif all(r == "fullscreen" for r in reasons):
            self._all_suppressed_reason = "fullscreen"
        else:
            self._all_suppressed_reason = "occluded"
        return (any_running, self._all_suppressed_reason)

    @property
    def is_occluded(self) -> bool:
        return self._all_suppressed_reason == "occluded"

    @property
    def is_fullscreen_suppressed(self) -> bool:
        return self._all_suppressed_reason == "fullscreen"

    def update_window_occlusion(
        self,
        window_entries: list[dict[str, Any]],
        fullscreen_rects: list[dict[str, Any]],
        *,
        global_fullscreen: bool = False,
    ) -> tuple[bool, str]:
        self._window_entries = list(window_entries) if isinstance(window_entries, list) else []
        self._fullscreen_rects = list(fullscreen_rects) if isinstance(fullscreen_rects, list) else []
        self._global_fullscreen = bool(global_fullscreen)
        return self._sync_window_visibility(immediate_hide=True)

    def set_fullscreen_state(self, is_fullscreen: bool, fs_rects: list[dict[str, Any]] | None = None) -> None:
        self.update_window_occlusion(
            self._window_entries,
            list(fs_rects) if isinstance(fs_rects, list) else [],
            global_fullscreen=bool(is_fullscreen),
        )

    def set_occlusion_policy(self, *, hide_on_fullscreen: bool, pause_on_occluded: bool) -> None:
        self.hide_on_fullscreen = bool(hide_on_fullscreen)
        self.pause_on_occluded = bool(pause_on_occluded)
        self._sync_window_visibility(immediate_hide=True)

    def set_fps_divisor(self, divisor: int) -> None:
        self.fps_divisor = normalize_fps_divisor(divisor)
        for win in self._windows.values():
            win.set_fps_divisor(self.fps_divisor)

    def set_render_scale(self, scale: float) -> None:
        self.render_scale = normalize_render_scale(scale)
        for win in self._windows.values():
            win.set_render_scale(self.render_scale)

    def set_use_atlas(self, enabled: bool) -> None:
        self.use_atlas = bool(enabled)
        for win in self._windows.values():
            win.set_use_atlas(self.use_atlas)

    def set_use_scissor(self, enabled: bool) -> None:
        self.use_scissor = bool(enabled)
        for win in self._windows.values():
            win.set_use_scissor(self.use_scissor)
        self._sync_window_visibility(immediate_hide=True)

    def fps_label(self) -> str:
        hz = 60
        for win in self._windows.values():
            hz = max(hz, int(getattr(win, "native_hz", 60)))
        return format_fps_label(self.fps_divisor, hz)

    def set_auto_screen_resolver(self, resolver: Callable[[], str] | None) -> None:
        self._auto_screen_resolver = resolver
        if self.screen_mode.lower() == "auto":
            self.refresh_screens()

    def set_screen_mode(self, mode: str) -> None:
        norm = str(mode or "auto").strip() or "auto"
        if norm == self.screen_mode:
            return
        self.screen_mode = norm
        logger.info("Storyboard wallpaper monitor mode -> %s", self.screen_mode)
        self.refresh_screens()

    def available_screen_modes(self) -> list[str]:
        modes = ["auto", "all"]
        try:
            from PySide6.QtGui import QGuiApplication

            for s in QGuiApplication.screens():
                nm = str(s.name() or "").strip()
                if nm and nm not in modes:
                    modes.append(nm)
        except Exception:
            pass
        return modes

    def active_screen_label(self) -> str:
        if self.screen_mode.lower() == "all":
            return f"All ({len(self._windows)})"
        if self.screen_mode.lower() == "auto":
            names = [k for k in self._windows.keys() if k]
            return f"Auto ({names[0]})" if names else "Auto"
        return self.screen_mode

    def set_clock_providers(
        self,
        time_fn: Callable[[], float],
        playing_fn: Callable[[], bool],
    ) -> None:
        self._time_provider = time_fn
        self._playing_provider = playing_fn
        for win in self._windows.values():
            win.set_clock_providers(time_fn, playing_fn)

    def set_layer_mode(self, mode: str) -> None:
        self.layer_mode = "background" if str(mode).strip().lower() == "background" else "bottom"
        for win in self._windows.values():
            win.set_layer_mode(self.layer_mode)

    def set_dim_amount(self, dim: float) -> None:
        self.dim_amount = max(0.0, min(0.85, float(dim)))
        for win in self._windows.values():
            win.set_dim_amount(self.dim_amount)

    def set_video_enabled(self, enabled: bool) -> None:
        self.video_enabled = bool(enabled)
        for win in self._windows.values():
            win.set_video_enabled(self.video_enabled)

    def set_target_screen(self, screen: Any) -> None:
        if screen is not None and hasattr(screen, "name"):
            self.set_screen_mode(str(screen.name()))

    def target_video_height(self) -> int:
        """Compute storyboard-matched pixel height for video loading across active target screen(s)."""
        max_h = 0
        for win in self._windows.values():
            scr = getattr(win, "_target_screen", None)
            if scr is not None:
                try:
                    g = scr.geometry()
                    dpr = float(scr.devicePixelRatio() or 1.0)
                    max_h = max(max_h, int(round(g.height() * dpr)))
                except Exception:
                    pass
        if max_h <= 0:
            for scr in self._resolve_desired_screens():
                try:
                    g = scr.geometry()
                    dpr = float(scr.devicePixelRatio() or 1.0)
                    max_h = max(max_h, int(round(g.height() * dpr)))
                except Exception:
                    pass
        if max_h <= 0:
            max_h = 1080
        return max(144, int(round(max_h * self.render_scale)))

    def load_video_stream(self, decoder: Any) -> None:
        self._predecoder.clear()
        self.entry = None
        self.storyboard = None
        self.external_video_decoder = decoder
        if not self._windows:
            self.refresh_screens()
        for win in self._windows.values():
            win.load_video_stream(decoder)

    def clear_video_stream(self) -> None:
        self.external_video_decoder = None
        for win in self._windows.values():
            win.clear_video_stream()
        if self.storyboard is None:
            self._want_visible = False

    def load_storyboard(self, entry: StoryboardEntry, storyboard: Any) -> None:
        self.external_video_decoder = None
        self.entry = entry
        self.storyboard = storyboard
        ordered: list[str] = []
        if getattr(storyboard, "background_asset", ""):
            ordered.append(str(storyboard.background_asset))
        if hasattr(storyboard, "ordered_assets"):
            ordered.extend(nm for _aid, nm in storyboard.ordered_assets)
        elif hasattr(storyboard, "referenced_assets"):
            ordered.extend(sorted(storyboard.referenced_assets))
        self._predecoder.start_preload(entry, ordered)

        if not self._windows:
            self.refresh_screens()
        for win in self._windows.values():
            win.load_storyboard(entry, storyboard)

    def clear_storyboard(self) -> None:
        self._predecoder.clear()
        self.entry = None
        self.storyboard = None
        self.external_video_decoder = None
        self._want_visible = False
        for win in self._windows.values():
            win.clear_storyboard()

    def show_wallpaper(self) -> None:
        if self._want_visible and self._windows:
            return
        self._want_visible = True
        if not self._windows:
            self.refresh_screens()
        self._sync_window_visibility(immediate_hide=False)

    def hide_wallpaper(self, *, immediate: bool = False) -> None:
        self._want_visible = False
        self._all_suppressed_reason = ""
        for win in self._windows.values():
            win.set_occluded(False)
            win.hide_wallpaper(immediate=immediate)

    def close(self) -> None:
        self._want_visible = False
        self._predecoder.close()
        for win in list(self._windows.values()):
            try:
                win.close()
            except Exception:
                pass
        self._windows.clear()


def create_wallpaper_renderer(
    *,
    screen_mode: str = "auto",
    fps_divisor: int = 2,
    render_scale: float = 1.0,
    use_atlas: bool = True,
    use_scissor: bool = False,
    hide_on_fullscreen: bool = True,
    pause_on_occluded: bool = True,
    auto_screen_resolver: Callable[[], str] | None = None,
    force_headless: bool = False,
) -> Any:
    """Create the GPU-optimized multi-monitor wallpaper manager (or headless renderer in tests)."""
    qpa = os.environ.get("QT_QPA_PLATFORM", "").strip().lower()
    if force_headless or qpa in ("offscreen", "minimal"):
        r = HeadlessWallpaperRenderer()
        r.set_screen_mode(screen_mode)
        r.set_fps_divisor(fps_divisor)
        r.set_render_scale(render_scale)
        r.set_use_atlas(use_atlas)
        r.set_use_scissor(use_scissor)
        r.set_occlusion_policy(hide_on_fullscreen=hide_on_fullscreen, pause_on_occluded=pause_on_occluded)
        r.set_auto_screen_resolver(auto_screen_resolver)
        return r
    try:
        from PySide6.QtGui import QGuiApplication

        if QGuiApplication.instance() is None:
            r = HeadlessWallpaperRenderer()
            r.set_screen_mode(screen_mode)
            r.set_fps_divisor(fps_divisor)
            r.set_render_scale(render_scale)
            r.set_use_atlas(use_atlas)
            r.set_use_scissor(use_scissor)
            r.set_occlusion_policy(hide_on_fullscreen=hide_on_fullscreen, pause_on_occluded=pause_on_occluded)
            r.set_auto_screen_resolver(auto_screen_resolver)
            return r
        cls = _create_gl_wallpaper_window_class()
        return MultiScreenWallpaperManager(
            cls,
            screen_mode=screen_mode,
            fps_divisor=fps_divisor,
            render_scale=render_scale,
            use_atlas=use_atlas,
            use_scissor=use_scissor,
            hide_on_fullscreen=hide_on_fullscreen,
            pause_on_occluded=pause_on_occluded,
            auto_screen_resolver=auto_screen_resolver,
        )
    except Exception:
        logger.warning("OpenGL wallpaper unavailable; falling back to headless renderer", exc_info=True)
        r = HeadlessWallpaperRenderer()
        r.set_screen_mode(screen_mode)
        r.set_fps_divisor(fps_divisor)
        r.set_render_scale(render_scale)
        r.set_use_atlas(use_atlas)
        r.set_use_scissor(use_scissor)
        r.set_occlusion_policy(hide_on_fullscreen=hide_on_fullscreen, pause_on_occluded=pause_on_occluded)
        r.set_auto_screen_resolver(auto_screen_resolver)
        return r
