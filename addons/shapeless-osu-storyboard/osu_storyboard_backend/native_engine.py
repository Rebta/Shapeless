"""ctypes bridge for libosu_storyboard_native.so (100x+ faster parse & C++ instanced evaluator)."""
from __future__ import annotations

import ctypes
import json
import logging
from pathlib import Path
import shutil
import subprocess
from typing import Any

import numpy as np

from osu_storyboard_backend.storyboard_parser import EvaluatedSprite

logger = logging.getLogger(__name__)

_NATIVE_DIR = Path(__file__).resolve().parent / "native"
_CPP_SRC = _NATIVE_DIR / "storyboard_native.cpp"
_SO_BUNDLED = _NATIVE_DIR / "libosu_storyboard_native.so"

_LIB: ctypes.CDLL | None = None
_LIB_TRIED: bool = False


def _configure_signatures(lib: ctypes.CDLL) -> ctypes.CDLL:
    lib.sb_load_texts.argtypes = [
        ctypes.c_char_p,
        ctypes.c_int32,
        ctypes.c_char_p,
        ctypes.c_int32,
    ]
    lib.sb_load_texts.restype = ctypes.c_void_p

    lib.sb_load_files.argtypes = [ctypes.c_char_p, ctypes.c_char_p]
    lib.sb_load_files.restype = ctypes.c_void_p

    lib.sb_free.argtypes = [ctypes.c_void_p]
    lib.sb_free.restype = None

    lib.sb_get_meta_json.argtypes = [ctypes.c_void_p]
    lib.sb_get_meta_json.restype = ctypes.c_char_p

    lib.sb_get_asset_count.argtypes = [ctypes.c_void_p]
    lib.sb_get_asset_count.restype = ctypes.c_int32

    lib.sb_get_asset_name.argtypes = [ctypes.c_void_p, ctypes.c_int32]
    lib.sb_get_asset_name.restype = ctypes.c_char_p

    lib.sb_get_asset_first_time.argtypes = [ctypes.c_void_p, ctypes.c_int32]
    lib.sb_get_asset_first_time.restype = ctypes.c_double

    lib.sb_evaluate_packed.argtypes = [
        ctypes.c_void_p,
        ctypes.c_double,
        ctypes.c_float,
        ctypes.c_float,
        ctypes.c_float,
        ctypes.c_void_p,
        ctypes.c_int32,
        ctypes.c_void_p,
        ctypes.c_int32,
        ctypes.c_void_p,
        ctypes.c_int32,
        ctypes.POINTER(ctypes.c_int32),
        ctypes.POINTER(ctypes.c_int32),
    ]
    lib.sb_evaluate_packed.restype = ctypes.c_int32

    if hasattr(lib, "sb_evaluate_packed_v2"):
        lib.sb_evaluate_packed_v2.argtypes = [
            ctypes.c_void_p,
            ctypes.c_double,
            ctypes.c_float,
            ctypes.c_float,
            ctypes.c_float,
            ctypes.c_float,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_int32,
            ctypes.c_void_p,
            ctypes.c_int32,
            ctypes.c_void_p,
            ctypes.c_int32,
            ctypes.c_void_p,
            ctypes.c_int32,
            ctypes.POINTER(ctypes.c_int32),
            ctypes.POINTER(ctypes.c_int32),
            ctypes.POINTER(ctypes.c_int32),
            ctypes.POINTER(ctypes.c_int32),
            ctypes.POINTER(ctypes.c_uint64),
        ]
        lib.sb_evaluate_packed_v2.restype = ctypes.c_int32

    lib.sb_apply_easing_test.argtypes = [ctypes.c_int32, ctypes.c_double]
    lib.sb_apply_easing_test.restype = ctypes.c_double
    return lib


def get_native_library(cache_dir: Path | None = None) -> ctypes.CDLL | None:
    """Load libosu_storyboard_native.so (compiling on-demand into cache_dir if needed)."""
    global _LIB, _LIB_TRIED
    if _LIB is not None:
        return _LIB
    if _LIB_TRIED:
        return None
    _LIB_TRIED = True

    candidates: list[Path] = [_SO_BUNDLED]
    if cache_dir is not None:
        candidates.append(cache_dir / "libosu_storyboard_native.so")

    for cand in candidates:
        if cand.is_file():
            try:
                _LIB = _configure_signatures(ctypes.CDLL(str(cand)))
                logger.info("Loaded native C++17 osu! storyboard engine: %s", cand)
                return _LIB
            except Exception:
                logger.debug("Could not load native storyboard .so at %s", cand, exc_info=True)

    # Best-effort JIT build into cache_dir if g++ is present and bundled .so was missing
    gxx = shutil.which("g++")
    if gxx and _CPP_SRC.is_file():
        out_dir = cache_dir if cache_dir is not None else _NATIVE_DIR
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
            out_so = out_dir / "libosu_storyboard_native.so"
            res = subprocess.run(
                [gxx, "-O3", "-std=c++17", "-fPIC", "-shared", str(_CPP_SRC), "-o", str(out_so)],
                capture_output=True,
                timeout=30.0,
                check=False,
            )
            if res.returncode == 0 and out_so.is_file():
                _LIB = _configure_signatures(ctypes.CDLL(str(out_so)))
                logger.info("Compiled native C++17 osu! storyboard engine -> %s", out_so)
                return _LIB
        except Exception:
            logger.debug("Could not compile native storyboard .so", exc_info=True)

    return None


class _SpriteCountProxy:
    """Lightweight sized proxy so ``len(sb.sprites)`` works without materializing Python objects."""

    def __init__(self, count: int) -> None:
        self._count = max(0, int(count))

    def __len__(self) -> int:
        return self._count

    def __bool__(self) -> bool:
        return self._count > 0


class NativeParsedStoryboard:
    """C++17-backed compiled osu! storyboard with zero-copy instanced GPU buffer evaluation."""

    is_native: bool = True

    def __init__(self, lib: ctypes.CDLL, handle: int) -> None:
        self._lib = lib
        self._handle: int = int(handle)

        raw_json = lib.sb_get_meta_json(self._handle)
        meta: dict[str, Any] = json.loads(raw_json.decode("utf-8", errors="replace")) if raw_json else {}

        self.title: str = str(meta.get("title") or "")
        self.title_unicode: str = str(meta.get("title_unicode") or "")
        self.artist: str = str(meta.get("artist") or "")
        self.artist_unicode: str = str(meta.get("artist_unicode") or "")
        self.creator: str = str(meta.get("creator") or "")
        self.version: str = str(meta.get("version") or "")
        self.audio_filename: str = str(meta.get("audio_filename") or "")
        self.audio_lead_in_ms: int = int(meta.get("audio_lead_in_ms") or 0)
        self.preview_time_ms: int = int(meta.get("preview_time_ms") or 0)
        self.widescreen_storyboard: bool = bool(meta.get("widescreen_storyboard", True))
        self.background_asset: str = str(meta.get("background_asset") or "")
        self.background_overridden: bool = bool(meta.get("background_overridden", False))
        self.video_asset: str = str(meta.get("video_asset") or "")
        self.video_offset_ms: int = int(meta.get("video_offset_ms") or 0)
        self.duration_ms: float = float(meta.get("duration_ms") or 0.0)
        self.sprite_count: int = int(meta.get("sprite_count") or 0)
        self.sprites = _SpriteCountProxy(self.sprite_count)

        acount = int(lib.sb_get_asset_count(self._handle))
        self.asset_names: list[str] = []
        self._asset_first_times: list[tuple[float, int, str]] = []
        for aid in range(acount):
            raw_name = lib.sb_get_asset_name(self._handle, aid)
            nm = raw_name.decode("utf-8", errors="replace") if raw_name else ""
            self.asset_names.append(nm)
            ft = float(lib.sb_get_asset_first_time(self._handle, aid))
            if nm:
                self._asset_first_times.append((ft, aid, nm))
        self._asset_first_times.sort(key=lambda item: item[0])
        self.referenced_assets: set[str] = {nm for nm in self.asset_names if nm}
        self.ordered_assets: list[tuple[int, str]] = [(aid, nm) for _ft, aid, nm in self._asset_first_times]

        # Reusable scratch arrays for non-GL evaluate_frame() calls (tests / QPainter fallback)
        self._tmp_inst = np.empty((4096, 12), dtype=np.float32)
        self._tmp_batches = np.empty((2048, 4), dtype=np.int32)

    def evaluate_packed(
        self,
        t_ms: float,
        sb_min_x: float,
        sb_max_x: float,
        master_alpha: float,
        asset_sizes: np.ndarray | None,
        out_instances: np.ndarray,
        out_batches: np.ndarray,
    ) -> tuple[int, int, int]:
        """Evaluate directly into caller's float32 instance & int32 batch buffers.

        Returns ``(instance_count, batch_count, culled_count)``.
        """
        if not self._handle:
            return (0, 0, 0)
        batch_cnt = ctypes.c_int32(0)
        culled_cnt = ctypes.c_int32(0)
        if asset_sizes is not None and asset_sizes.size > 0:
            sz_ptr = asset_sizes.ctypes.data
            sz_count = int(asset_sizes.shape[0])
        else:
            sz_ptr = 0
            sz_count = 0

        inst_cnt = int(
            self._lib.sb_evaluate_packed(
                self._handle,
                float(t_ms),
                float(sb_min_x),
                float(sb_max_x),
                float(master_alpha),
                sz_ptr,
                sz_count,
                out_instances.ctypes.data,
                int(out_instances.shape[0]),
                out_batches.ctypes.data,
                int(out_batches.shape[0]),
                ctypes.byref(batch_cnt),
                ctypes.byref(culled_cnt),
            )
        )
        return (inst_cnt, int(batch_cnt.value), int(culled_cnt.value))

    def evaluate_packed_v2(
        self,
        t_ms: float,
        sb_min_x: float,
        sb_max_x: float,
        master_alpha: float,
        dim_scale: float,
        asset_info: np.ndarray | None,
        asset_uvs: np.ndarray | None,
        out_instances: np.ndarray,
        out_batches: np.ndarray,
        out_unloaded: np.ndarray,
    ) -> tuple[int, int, int, int, bool, int]:
        """V2 affine-packed evaluation with alpha-trim, atlas merging, opaque culling, and 64-bit hash.

        Returns ``(inst_cnt, batch_cnt, culled_cnt, unloaded_cnt, bg_occluded, frame_hash)``.
        """
        if not self._handle or not hasattr(self._lib, "sb_evaluate_packed_v2"):
            return (0, 0, 0, 0, False, 0)
        batch_cnt = ctypes.c_int32(0)
        culled_cnt = ctypes.c_int32(0)
        unloaded_cnt = ctypes.c_int32(0)
        bg_occluded = ctypes.c_int32(0)
        frame_hash = ctypes.c_uint64(0)

        info_ptr = asset_info.ctypes.data if (asset_info is not None and asset_info.size > 0) else 0
        uv_ptr = asset_uvs.ctypes.data if (asset_uvs is not None and asset_uvs.size > 0) else 0
        info_cnt = int(asset_info.shape[0]) if (asset_info is not None and asset_info.size > 0) else 0
        unloaded_ptr = out_unloaded.ctypes.data if out_unloaded.size > 0 else 0
        unloaded_cap = int(out_unloaded.shape[0]) if out_unloaded.size > 0 else 0

        inst_cnt = int(
            self._lib.sb_evaluate_packed_v2(
                self._handle,
                float(t_ms),
                float(sb_min_x),
                float(sb_max_x),
                float(master_alpha),
                float(dim_scale),
                info_ptr,
                uv_ptr,
                info_cnt,
                out_instances.ctypes.data,
                int(out_instances.shape[0]),
                out_batches.ctypes.data,
                int(out_batches.shape[0]),
                unloaded_ptr,
                unloaded_cap,
                ctypes.byref(batch_cnt),
                ctypes.byref(culled_cnt),
                ctypes.byref(unloaded_cnt),
                ctypes.byref(bg_occluded),
                ctypes.byref(frame_hash),
            )
        )
        return (
            inst_cnt,
            int(batch_cnt.value),
            int(culled_cnt.value),
            int(unloaded_cnt.value),
            bool(bg_occluded.value),
            int(frame_hash.value),
        )

    def evaluate_frame(self, t_ms: float) -> list[EvaluatedSprite]:
        """Compatibility API returning EvaluatedSprite objects (for tests & QPainter fallback)."""
        inst_cnt, batch_cnt, _culled = self.evaluate_packed(
            t_ms,
            -1e6,
            1e6,
            1.0,
            None,
            self._tmp_inst,
            self._tmp_batches,
        )
        if inst_cnt <= 0 or batch_cnt <= 0:
            return []
        out: list[EvaluatedSprite] = []
        names = self.asset_names
        inst = self._tmp_inst
        batches = self._tmp_batches
        for bi in range(batch_cnt):
            aid = int(batches[bi, 0])
            additive = bool(batches[bi, 1])
            first = int(batches[bi, 2])
            cnt = int(batches[bi, 3])
            akey = names[aid] if 0 <= aid < len(names) else ""
            for ii in range(first, first + cnt):
                row = inst[ii]
                fb = float(row[7])
                out.append(
                    EvaluatedSprite(
                        asset_key=akey,
                        layer=0,
                        origin_x=float(row[4]),
                        origin_y=float(row[5]),
                        x=float(row[0]),
                        y=float(row[1]),
                        scale_x=float(row[2]),
                        scale_y=float(row[3]),
                        rotation=float(row[6]),
                        alpha=float(row[11]),
                        r=float(row[8]),
                        g=float(row[9]),
                        b=float(row[10]),
                        additive=additive,
                        flip_h=(fb == 1.0 or fb == 3.0),
                        flip_v=(fb >= 1.5),
                    )
                )
        return out

    def close(self) -> None:
        if self._handle:
            try:
                self._lib.sb_free(self._handle)
            except Exception:
                pass
            self._handle = 0

    def __del__(self) -> None:
        self.close()


def load_storyboard_native_files(
    osu_path: Path | None,
    osb_path: Path | None,
    *,
    cache_dir: Path | None = None,
) -> NativeParsedStoryboard | None:
    """Parse ``.osu`` + ``.osb`` directly from disk in C++17 (100x+ faster than Python)."""
    lib = get_native_library(cache_dir=cache_dir)
    if lib is None:
        return None
    p_osu = str(osu_path).encode("utf-8") if (osu_path is not None and osu_path.is_file()) else b""
    p_osb = str(osb_path).encode("utf-8") if (osb_path is not None and osb_path.is_file()) else b""
    handle = lib.sb_load_files(p_osu, p_osb)
    if not handle:
        return None
    return NativeParsedStoryboard(lib, handle)


def load_storyboard_native_texts(
    osu_text: str = "",
    osb_text: str = "",
    *,
    cache_dir: Path | None = None,
) -> NativeParsedStoryboard | None:
    """Parse ``.osu`` + ``.osb`` UTF-8 strings in C++17."""
    lib = get_native_library(cache_dir=cache_dir)
    if lib is None:
        return None
    b_osu = osu_text.encode("utf-8", errors="ignore") if osu_text else b""
    b_osb = osb_text.encode("utf-8", errors="ignore") if osb_text else b""
    handle = lib.sb_load_texts(b_osu, len(b_osu), b_osb, len(b_osb))
    if not handle:
        return None
    return NativeParsedStoryboard(lib, handle)
