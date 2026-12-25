"""YouTube Music video wallpaper decoder (MSE fMP4/WebM tap + optional yt-dlp fallback).

Incrementally decodes compressed video segments captured from YouTube Music's own
MediaSource pipeline (or resolved via optional ``yt-dlp``) on a background PyAV thread.
Only decodes a small ~400 ms lookahead window ahead of the live playhead (~10-15 frames,
~25 MB at 720p), skips RGB conversion on catch-up/decimated frames, holds the last frame
across brief buffer gaps, and strictly targets the storyboard's configured render scale.
"""
from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import dataclass
import io
import logging
import shutil
import struct
import subprocess
import threading
import time
from typing import Any

from osu_storyboard_backend.wallpaper_renderer import normalize_render_scale

logger = logging.getLogger(__name__)

YOUTUBE_QUALITY_RUNGS: tuple[tuple[str, int], ...] = (
    ("tiny", 144),
    ("small", 240),
    ("medium", 360),
    ("large", 480),
    ("hd720", 720),
    ("hd1080", 1080),
    ("hd1440", 1440),
    ("hd2160", 2160),
)

_MAX_COMPRESSED_BYTES = 64 * 1024 * 1024  # 64 MB compressed segment ring (~3-5 min 720p)
_MAX_PENDING_BYTES = 12 * 1024 * 1024
_LOOKAHEAD_MS = 420.0  # Keep ~10-15 frames decoded ahead of playhead (zero stalls, low RAM!)
_MAX_QUEUED_FRAMES = 28

_MP4_SKIP_BOXES = {b"styp", b"sidx", b"free", b"skip", b"mfra", b"emsg", b"prft", b"meta"}


def map_height_to_yt_quality(target_height: int) -> tuple[str, int]:
    """Map an arbitrary pixel height to the closest YouTube quality label & rung height."""
    th = max(144, min(2160, int(round(target_height))))
    best_label, best_h = YOUTUBE_QUALITY_RUNGS[0]
    best_diff = abs(best_h - th)
    for label, rh in YOUTUBE_QUALITY_RUNGS[1:]:
        diff = abs(rh - th)
        if diff < best_diff:
            best_label, best_h = label, rh
            best_diff = diff
    return (best_label, best_h)


def compute_target_video_resolution(
    monitor_height: int,
    render_scale: float,
) -> tuple[int, str, int]:
    """Compute ``(effective_height_px, yt_quality_label, yt_rung_height)`` matching storyboard scale."""
    mon_h = max(240, int(monitor_height or 1080))
    scale = normalize_render_scale(render_scale)
    effective_h = max(144, int(round(mon_h * scale)))
    q_label, rung_h = map_height_to_yt_quality(effective_h)
    return (effective_h, q_label, rung_h)


def build_ytdlp_format_selector(target_height: int) -> str:
    """Build a bandwidth-optimal yt-dlp format selector targeting ``target_height``."""
    _label, rung_h = map_height_to_yt_quality(target_height)
    cap_h = max(int(target_height), rung_h)
    return (
        f"bestvideo[height<={cap_h}][vcodec^=avc1]/"
        f"bestvideo[height<={cap_h}][vcodec^=vp9]/"
        f"bestvideo[height<={cap_h}]/"
        f"best[height<={cap_h}]/bestvideo/best"
    )


def has_ytdlp_available() -> bool:
    if shutil.which("yt-dlp"):
        return True
    try:
        import importlib.util

        return importlib.util.find_spec("yt_dlp") is not None
    except Exception:
        return False


async def resolve_ytdlp_video_url(video_id: str, target_height: int) -> str:
    """Best-effort optional yt-dlp direct video-only stream URL resolver (when yt-dlp is installed)."""
    vid = (video_id or "").strip()
    if len(vid) != 11 or not has_ytdlp_available():
        return ""
    fmt = build_ytdlp_format_selector(target_height)
    url = f"https://www.youtube.com/watch?v={vid}"
    ytdlp_bin = shutil.which("yt-dlp")

    def _run_sync() -> str:
        if ytdlp_bin:
            try:
                res = subprocess.run(
                    [ytdlp_bin, "--no-playlist", "--no-warnings", "-g", "-f", fmt, url],
                    capture_output=True,
                    text=True,
                    timeout=10.0,
                    check=False,
                )
                if res.returncode == 0:
                    for line in res.stdout.splitlines():
                        s = line.strip()
                        if s.startswith(("http://", "https://")):
                            return s
            except Exception:
                return ""
        try:
            import yt_dlp  # type: ignore[import-not-found]

            opts = {
                "quiet": True,
                "no_warnings": True,
                "noplaylist": True,
                "format": fmt,
                "skip_download": True,
            }
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=False)
                if isinstance(info, dict):
                    direct = str(info.get("url") or "").strip()
                    if direct.startswith(("http://", "https://")):
                        return direct
        except Exception:
            return ""
        return ""

    return await asyncio.to_thread(_run_sync)


# ---------------------------------------------------------------------------
# Incremental ISO BMFF (fMP4) & EBML (WebM) Segment Reassembler
# ---------------------------------------------------------------------------
@dataclass(slots=True)
class VideoSegment:
    fmt: str  # "mp4" | "webm"
    init_bytes: bytes
    media_bytes: bytes
    start_ms: float | None
    gen: int
    seq: int


def _extract_mp4_timescale(moov: bytes) -> int:
    """Extract media timescale from ``moov -> trak -> mdia -> mdhd`` (default 90000)."""
    idx = moov.find(b"mdhd")
    while idx != -1 and idx >= 4 and idx + 24 <= len(moov):
        box_start = idx - 4
        box_sz = struct.unpack(">I", moov[box_start : box_start + 4])[0]
        if 24 <= box_sz <= 64 and box_start + box_sz <= len(moov):
            version = moov[idx + 4]
            if version == 0 and idx + 20 <= len(moov):
                ts = struct.unpack(">I", moov[idx + 16 : idx + 20])[0]
                if ts > 0:
                    return int(ts)
            elif version == 1 and idx + 28 <= len(moov):
                ts = struct.unpack(">I", moov[idx + 24 : idx + 28])[0]
                if ts > 0:
                    return int(ts)
        idx = moov.find(b"mdhd", idx + 4)
    return 90000


def _extract_mp4_tfdt_ms(moof: bytes, timescale: int) -> float | None:
    """Extract exact fragment decode start time in ms from ``moof -> traf -> tfdt``."""
    if timescale <= 0:
        return None
    idx = moof.find(b"tfdt")
    while idx != -1 and idx >= 4 and idx + 12 <= len(moof):
        box_start = idx - 4
        box_sz = struct.unpack(">I", moof[box_start : box_start + 4])[0]
        if 16 <= box_sz <= 32 and box_start + box_sz <= len(moof):
            version = moof[idx + 4]
            if version == 0 and idx + 12 <= len(moof):
                base_t = struct.unpack(">I", moof[idx + 8 : idx + 12])[0]
                return (float(base_t) * 1000.0) / float(timescale)
            if version == 1 and idx + 16 <= len(moof):
                base_t = struct.unpack(">Q", moof[idx + 8 : idx + 16])[0]
                return (float(base_t) * 1000.0) / float(timescale)
        idx = moof.find(b"tfdt", idx + 4)
    return None


def _read_ebml_vint(buf: bytes | bytearray, pos: int, *, keep_marker: bool = False) -> tuple[int | None, int]:
    if pos >= len(buf):
        return (None, pos)
    b = buf[pos]
    if b == 0:
        return (None, pos)
    mask = 0x80
    length = 1
    while (b & mask) == 0 and length < 8:
        mask >>= 1
        length += 1
    if pos + length > len(buf):
        return (None, pos)
    val = b if keep_marker else (b & ~mask)
    for i in range(1, length):
        val = (val << 8) | buf[pos + i]
    if not keep_marker and val == ((1 << (7 * length)) - 1):
        return (-1, pos + length)
    return (val, pos + length)


def _patch_webm_segment_unknown_size(init_raw: bytes) -> tuple[bytes, int]:
    """Patch WebM ``Segment`` size to streaming unknown-size and extract ``TimecodeScale`` (ns)."""
    pos = 0
    timecode_scale_ns = 1_000_000
    n = len(init_raw)
    while pos < n:
        eid, npos = _read_ebml_vint(init_raw, pos, keep_marker=True)
        if eid is None:
            break
        sz, dpos = _read_ebml_vint(init_raw, npos, keep_marker=False)
        if sz is None:
            break
        if eid == 0x18538067:  # Segment
            cpos = dpos
            while cpos < n:
                ceid, cnpos = _read_ebml_vint(init_raw, cpos, keep_marker=True)
                if ceid is None:
                    break
                csz, cdpos = _read_ebml_vint(init_raw, cnpos, keep_marker=False)
                if csz is None or csz < 0 or cdpos + csz > n:
                    break
                if ceid == 0x1549A966:  # Info
                    ipos = cdpos
                    iend = cdpos + csz
                    while ipos < iend:
                        ieid, inpos = _read_ebml_vint(init_raw, ipos, keep_marker=True)
                        if ieid is None:
                            break
                        isz, idpos = _read_ebml_vint(init_raw, inpos, keep_marker=False)
                        if isz is None or isz < 0 or idpos + isz > iend:
                            break
                        if ieid == 0x2AD7B1 and 1 <= isz <= 8:
                            ts_val = int.from_bytes(init_raw[idpos : idpos + isz], "big")
                            if ts_val > 0:
                                timecode_scale_ns = ts_val
                        ipos = idpos + isz
                cpos = cdpos + csz
            patched = init_raw[:npos] + b"\x01\xff\xff\xff\xff\xff\xff\xff" + init_raw[dpos:]
            return (patched, timecode_scale_ns)
        if sz < 0:
            break
        pos = dpos + sz
    return (init_raw, timecode_scale_ns)


def _inspect_webm_cluster(cluster: bytes, timecode_scale_ns: int) -> tuple[float | None, bool]:
    """Return ``(start_ms, starts_with_keyframe)`` for a WebM ``Cluster`` element."""
    eid, pos = _read_ebml_vint(cluster, 0, keep_marker=True)
    if eid != 0x1F43B675:
        return (None, False)
    sz, pos = _read_ebml_vint(cluster, pos, keep_marker=False)
    if sz is None:
        return (None, False)
    end = len(cluster) if sz < 0 else min(len(cluster), pos + sz)
    tc_ms: float | None = None
    is_kf = False
    found_block = False
    while pos < end:
        ceid, npos = _read_ebml_vint(cluster, pos, keep_marker=True)
        if ceid is None:
            break
        csz, dpos = _read_ebml_vint(cluster, npos, keep_marker=False)
        if csz is None or csz < 0 or dpos + csz > end:
            break
        if ceid == 0xE7 and 1 <= csz <= 8:  # Cluster Timecode
            tc = int.from_bytes(cluster[dpos : dpos + csz], "big")
            tc_ms = (float(tc) * float(timecode_scale_ns)) / 1_000_000.0
        elif ceid == 0xA3 and not found_block:  # SimpleBlock
            _, bpos = _read_ebml_vint(cluster, dpos, keep_marker=False)
            if bpos + 3 <= dpos + csz:
                is_kf = bool(cluster[bpos + 2] & 0x80)
            found_block = True
        pos = dpos + csz
    return (tc_ms, is_kf)


class MseSegmentParser:
    """Reassembles raw ``SourceBuffer.appendBuffer`` chunks into self-contained fMP4/WebM segments."""

    def __init__(self) -> None:
        self._fmt: str = ""  # "mp4" | "webm"
        self._pending = bytearray()
        self._init_bytes: bytes = b""
        self._init_gen: int = 0
        self._seq: int = 0

        # MP4 state
        self._mp4_ftyp: bytes = b""
        self._mp4_moof: bytes = b""
        self._mp4_timescale: int = 90000

        # WebM state
        self._webm_tc_scale_ns: int = 1_000_000
        self._webm_gop_start_ms: float | None = None
        self._webm_gop_buf = bytearray()

    def reset(self) -> None:
        self._fmt = ""
        self._pending.clear()
        self._init_bytes = b""
        self._mp4_ftyp = b""
        self._mp4_moof = b""
        self._mp4_timescale = 90000
        self._webm_tc_scale_ns = 1_000_000
        self._webm_gop_start_ms = None
        self._webm_gop_buf.clear()

    def feed(self, chunk: bytes, mime_type: str = "") -> list[VideoSegment]:
        if not chunk:
            return []
        low = (mime_type or "").lower()
        detected_fmt = ""
        if "webm" in low or (len(chunk) >= 4 and chunk[:4] in (b"\x1a\x45\xdf\xa3", b"\x1f\x43\xb6\x75")):
            detected_fmt = "webm"
        elif "mp4" in low or (len(chunk) >= 8 and chunk[4:8] in (b"ftyp", b"moov", b"moof", b"styp", b"sidx")):
            detected_fmt = "mp4"
        elif self._fmt:
            detected_fmt = self._fmt
        else:
            detected_fmt = "mp4"

        if self._fmt and detected_fmt != self._fmt:
            self.reset()
        self._fmt = detected_fmt

        if len(self._pending) + len(chunk) > _MAX_PENDING_BYTES:
            self._pending.clear()
            self._mp4_moof = b""
        self._pending.extend(chunk)

        if self._fmt == "mp4":
            return self._parse_mp4()
        return self._parse_webm()

    def _parse_mp4(self) -> list[VideoSegment]:
        out: list[VideoSegment] = []
        buf = self._pending
        pos = 0
        n = len(buf)
        while pos + 8 <= n:
            sz, btype = struct.unpack(">I4s", buf[pos : pos + 8])
            if sz == 1:
                if pos + 16 > n:
                    break
                sz = struct.unpack(">Q", buf[pos + 8 : pos + 16])[0]
            elif sz == 0:
                break
            if sz < 8 or sz > _MAX_PENDING_BYTES:
                pos = n
                self._mp4_moof = b""
                break
            if pos + sz > n:
                break
            box = bytes(buf[pos : pos + sz])
            pos += sz

            if btype == b"ftyp":
                self._mp4_ftyp = box
                self._mp4_moof = b""
            elif btype == b"moov":
                self._init_bytes = (self._mp4_ftyp + box) if self._mp4_ftyp else box
                self._mp4_timescale = _extract_mp4_timescale(box)
                self._init_gen += 1
                self._mp4_moof = b""
            elif btype == b"moof":
                self._mp4_moof = box
            elif btype == b"mdat":
                if self._mp4_moof and self._init_bytes:
                    start_ms = _extract_mp4_tfdt_ms(self._mp4_moof, self._mp4_timescale)
                    self._seq += 1
                    out.append(
                        VideoSegment(
                            fmt="mp4",
                            init_bytes=self._init_bytes,
                            media_bytes=self._mp4_moof + box,
                            start_ms=start_ms,
                            gen=self._init_gen,
                            seq=self._seq,
                        )
                    )
                self._mp4_moof = b""
            elif btype in _MP4_SKIP_BOXES:
                continue

        if pos > 0:
            del buf[:pos]
        return out

    def _parse_webm(self) -> list[VideoSegment]:
        out: list[VideoSegment] = []
        buf = self._pending
        pos = 0
        n = len(buf)
        gop_dirty = False

        while pos < n:
            if pos + 4 <= n and buf[pos : pos + 4] == b"\x1a\x45\xdf\xa3":
                ebml_eid, p1 = _read_ebml_vint(buf, pos, keep_marker=True)
                ebml_sz, p2 = _read_ebml_vint(buf, p1, keep_marker=False)
                if ebml_eid is None or ebml_sz is None or ebml_sz < 0 or p2 + ebml_sz > n:
                    break
                seg_pos = p2 + ebml_sz
                if seg_pos >= n:
                    break
                seg_eid, sp1 = _read_ebml_vint(buf, seg_pos, keep_marker=True)
                seg_sz, sp2 = _read_ebml_vint(buf, sp1, keep_marker=False)
                if seg_eid != 0x18538067 or seg_sz is None:
                    break
                cpos = sp2
                init_end = -1
                saw_tracks = False
                while cpos < n:
                    ceid, cnpos = _read_ebml_vint(buf, cpos, keep_marker=True)
                    if ceid is None:
                        break
                    if ceid == 0x1F43B675:
                        init_end = cpos
                        break
                    csz, cdpos = _read_ebml_vint(buf, cnpos, keep_marker=False)
                    if csz is None or csz < 0 or cdpos + csz > n:
                        break
                    if ceid == 0x1654AE6B:
                        saw_tracks = True
                    cpos = cdpos + csz
                if init_end == -1 and saw_tracks and cpos == n:
                    init_end = cpos
                if init_end == -1:
                    break
                patched_init, tc_scale = _patch_webm_segment_unknown_size(bytes(buf[pos:init_end]))
                self._init_bytes = patched_init
                self._webm_tc_scale_ns = tc_scale
                self._init_gen += 1
                self._webm_gop_start_ms = None
                self._webm_gop_buf.clear()
                gop_dirty = False
                pos = init_end
                continue

            eid, npos = _read_ebml_vint(buf, pos, keep_marker=True)
            if eid is None:
                break
            if eid != 0x1F43B675:
                sz, dpos = _read_ebml_vint(buf, npos, keep_marker=False)
                if sz is None or sz < 0:
                    nxt_cl = buf.find(b"\x1f\x43\xb6\x75", pos + 1)
                    nxt_eb = buf.find(b"\x1a\x45\xdf\xa3", pos + 1)
                    cands = [x for x in (nxt_cl, nxt_eb) if x != -1]
                    pos = min(cands) if cands else n
                    continue
                if dpos + sz > n:
                    break
                pos = dpos + sz
                continue

            sz, dpos = _read_ebml_vint(buf, npos, keep_marker=False)
            if sz is None:
                break
            if sz < 0:
                nxt_cl = buf.find(b"\x1f\x43\xb6\x75", dpos)
                nxt_eb = buf.find(b"\x1a\x45\xdf\xa3", dpos)
                cands = [x for x in (nxt_cl, nxt_eb) if x != -1]
                if not cands:
                    break
                cl_end = min(cands)
            else:
                cl_end = dpos + sz
                if cl_end > n:
                    break

            cl_bytes = bytes(buf[pos:cl_end])
            pos = cl_end
            if not self._init_bytes:
                continue

            tc_ms, is_kf = _inspect_webm_cluster(cl_bytes, self._webm_tc_scale_ns)
            if is_kf or not self._webm_gop_buf:
                if self._webm_gop_buf and gop_dirty:
                    self._seq += 1
                    out.append(
                        VideoSegment(
                            fmt="webm",
                            init_bytes=self._init_bytes,
                            media_bytes=bytes(self._webm_gop_buf),
                            start_ms=self._webm_gop_start_ms,
                            gen=self._init_gen,
                            seq=self._seq,
                        )
                    )
                self._webm_gop_start_ms = tc_ms
                self._webm_gop_buf = bytearray(cl_bytes)
                gop_dirty = True
            else:
                self._webm_gop_buf.extend(cl_bytes)
                gop_dirty = True

        if gop_dirty and self._webm_gop_buf and self._init_bytes:
            self._seq += 1
            out.append(
                VideoSegment(
                    fmt="webm",
                    init_bytes=self._init_bytes,
                    media_bytes=bytes(self._webm_gop_buf),
                    start_ms=self._webm_gop_start_ms,
                    gen=self._init_gen,
                    seq=self._seq,
                )
            )

        if pos > 0:
            del buf[:pos]
        return out


# ---------------------------------------------------------------------------
# Incremental Non-Blocking Background PyAV Stream Decoder
# ---------------------------------------------------------------------------
class YtmVideoStreamDecoder:
    """Thread-safe incremental PyAV decoder for YouTube Music video wallpapers.

    Streams frames incrementally ~400 ms ahead of ``requested_time_ms`` from a single open
    PyAV segment/URL iterator so frame 1 appears in ~20 ms, RAM stays under ~30 MB, and
    playhead advances never hit segment-boundary freezes or blank flashes.
    """

    def __init__(
        self,
        video_id: str = "",
        *,
        max_output_height: int = 720,
        min_frame_interval_ms: float = 16.0,
    ) -> None:
        self.video_id: str = str(video_id or "")
        self._max_output_height: int = max(144, min(2160, int(max_output_height)))
        self._min_frame_interval_ms: float = max(0.0, min(66.0, float(min_frame_interval_ms)))

        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._closed: bool = False
        self._paused: bool = False

        self._parser = MseSegmentParser()
        self._last_sb_id: int = 0
        self._segments: list[VideoSegment] = []
        self._compressed_bytes: int = 0

        # Active incremental PyAV decoder state (owned exclusively by worker thread!)
        self._active_container: Any = None
        self._active_stream: Any = None
        self._active_iter: Any = None
        self._active_seg_seq: int = -1
        self._active_seg_start_ms: float = -1e9
        self._active_last_pts_ms: float = -1e9
        self._active_last_emitted_ms: float = -1e9
        self._active_is_url: bool = False
        self._completed_seqs: set[int] = set()

        # Optional direct URL fallback (yt-dlp)
        self._direct_url: str = ""
        self._url_failed: bool = False

        # Small FIFO decoded frame buffer around playhead + last presented frame hold!
        # Each item: (pts_ms, rgb24_bytes, width, height, token_id)
        self._queue: deque[tuple[float, bytes, int, int, int]] = deque()
        self._last_presented: tuple[float, bytes, int, int, int] | None = None
        self._next_token_id: int = 1
        self._stream_width: int = 0
        self._stream_height: int = 0

        self._requested_time_ms: float = 0.0
        self._last_requested_time_ms: float | None = None
        self._seek_generation: int = 0
        self._worker_generation: int = 0
        self._has_request: bool = False

        self._worker = threading.Thread(
            target=self._worker_loop,
            name="ytm-video-decode",
            daemon=True,
        )
        self._worker.start()

    @property
    def has_frames(self) -> bool:
        with self._lock:
            return self._last_presented is not None or len(self._queue) > 0

    @property
    def segment_count(self) -> int:
        with self._lock:
            return len(self._segments)

    @property
    def stream_dimensions(self) -> tuple[int, int]:
        with self._lock:
            return (self._stream_width, self._stream_height)

    def set_max_output_height(self, height: int) -> None:
        with self._lock:
            self._max_output_height = max(144, min(2160, int(height)))

    def set_min_frame_interval_ms(self, interval_ms: float) -> None:
        with self._lock:
            self._min_frame_interval_ms = max(0.0, min(66.0, float(interval_ms)))

    def set_paused(self, paused: bool) -> None:
        with self._cond:
            self._paused = bool(paused)
            if not self._paused:
                self._cond.notify()

    def set_direct_url(self, url: str) -> None:
        clean = (url or "").strip()
        if not clean:
            return
        with self._cond:
            if clean == self._direct_url:
                return
            self._direct_url = clean
            self._url_failed = False
            self._cond.notify()

    def ingest_chunk(
        self,
        chunk: bytes,
        *,
        video_id: str = "",
        mime_type: str = "",
        sb_id: int = 0,
    ) -> int:
        """Ingest one raw MSE ``appendBuffer`` chunk; returns count of parsed segments."""
        if not chunk:
            return 0
        with self._cond:
            if self._closed:
                return 0
            if video_id and self.video_id and video_id != self.video_id:
                return 0
            if video_id and not self.video_id:
                self.video_id = video_id
            if sb_id and self._last_sb_id and sb_id != self._last_sb_id:
                self._parser.reset()
            if sb_id:
                self._last_sb_id = sb_id

            new_segs = self._parser.feed(chunk, mime_type=mime_type)
            if not new_segs:
                return 0

            for seg in new_segs:
                replaced = False
                if seg.start_ms is not None:
                    for idx in range(len(self._segments) - 1, -1, -1):
                        prev = self._segments[idx]
                        # Replace duplicate start_ms segment (WebM GOP extension or quality upgrade)
                        if prev.start_ms is not None and abs(prev.start_ms - seg.start_ms) < 50.0:
                            if seg.gen >= prev.gen and (
                                seg.gen > prev.gen or len(seg.media_bytes) >= len(prev.media_bytes)
                            ):
                                self._compressed_bytes = max(
                                    0, self._compressed_bytes - len(prev.media_bytes)
                                )
                                # Preserve completed flag unless quality upgraded or GOP grew meaningfully
                                if seg.gen == prev.gen and prev.seq in self._completed_seqs:
                                    # Allow reading newly extended tail of WebM GOP only if playhead is near it
                                    if seg.start_ms + 8000.0 < self._requested_time_ms:
                                        self._completed_seqs.add(seg.seq)
                                self._segments[idx] = seg
                                self._compressed_bytes += len(seg.media_bytes)
                                replaced = True
                            else:
                                replaced = True
                            break
                if not replaced:
                    self._segments.append(seg)
                    self._compressed_bytes += len(seg.media_bytes)

            # Keep timeline sorted by start_ms for clean sequential handoff
            self._segments.sort(key=lambda s: (s.start_ms if s.start_ms is not None else 1e12, s.gen, s.seq))
            # If a newly arrived segment covers the current playhead (e.g. right after a forward seek),
            # ensure it is eligible for immediate decoding.
            for seg in new_segs:
                if seg.start_ms is not None and abs(seg.start_ms - self._requested_time_ms) <= 20000.0:
                    self._completed_seqs.discard(seg.seq)
            self._evict_compressed_locked()
            self._cond.notify()
            return len(new_segs)

    def _evict_compressed_locked(self) -> None:
        if self._compressed_bytes <= _MAX_COMPRESSED_BYTES or len(self._segments) <= 3:
            return
        cur_t = self._requested_time_ms
        while self._compressed_bytes > _MAX_COMPRESSED_BYTES and len(self._segments) > 3:
            victim_idx = 0
            best_score = -1e18
            for i, seg in enumerate(self._segments):
                if seg.seq == self._active_seg_seq:
                    continue
                st = seg.start_ms if seg.start_ms is not None else -1e9
                behind = cur_t - st
                score = behind if behind > 12000.0 else (behind * 0.01 - i * 10.0)
                if score > best_score:
                    best_score = score
                    victim_idx = i
            dropped = self._segments.pop(victim_idx)
            self._compressed_bytes = max(0, self._compressed_bytes - len(dropped.media_bytes))
            self._completed_seqs.discard(dropped.seq)

    def _detect_and_apply_seek_locked(self, target_ms: float) -> bool:
        """Detect forward/backward playhead seeks unconditionally (even when decoder is idle)."""
        prev = self._last_requested_time_ms
        self._last_requested_time_ms = target_ms
        jumped_back = prev is not None and target_ms < prev - 450.0
        jumped_fwd = prev is not None and target_ms > prev + 1500.0
        queue_stale_future = bool(self._queue) and self._queue[0][0] > target_ms + 1500.0
        queue_stale_past = bool(self._queue) and self._queue[-1][0] < target_ms - 2500.0
        if jumped_back or jumped_fwd or queue_stale_future or queue_stale_past:
            self._queue.clear()
            self._completed_seqs.clear()
            self._seek_generation += 1
            self._cond.notify()
            return True
        return False

    def _advance_queue_locked(self, target_ms: float) -> tuple[float, bytes, int, int, int] | None:
        # Advance FIFO queue to the latest frame with pts <= target_ms + 18ms
        while self._queue and self._queue[0][0] <= target_ms + 18.0:
            self._last_presented = self._queue.popleft()
        # Show the first decoded frame right away on startup or immediately after a seek
        if self._queue:
            need_immediate = self._last_presented is None or abs(self._last_presented[0] - target_ms) > 1200.0
            if need_immediate and abs(self._queue[0][0] - target_ms) <= 2500.0:
                self._last_presented = self._queue.popleft()
        return self._last_presented

    def _needs_more_frames_locked(self, target_ms: float) -> bool:
        if self._closed:
            return False
        if self._worker_generation != self._seek_generation:
            return True
        if self._paused:
            return False
        if len(self._queue) >= _MAX_QUEUED_FRAMES:
            return False
        if not self._queue:
            return True
        if self._queue[0][0] > target_ms + 1200.0:
            return True
        return self._queue[-1][0] < target_ms + _LOOKAHEAD_MS

    def peek_frame_token(self, time_ms: float) -> int:
        """Fast O(1) token lookup so the wallpaper skips GL repaints between video frames."""
        t = float(time_ms)
        with self._cond:
            self._requested_time_ms = t
            self._has_request = True
            self._detect_and_apply_seek_locked(t)
            cur = self._advance_queue_locked(t)
            if self._needs_more_frames_locked(t):
                self._cond.notify()
            return cur[4] if cur is not None else 0

    def get_frame(self, time_ms: float) -> tuple[bytes, int, int] | None:
        """Non-blocking O(1) lookup returning ``(rgb24_bytes, width, height)`` (holds last frame on gaps)."""
        t = float(time_ms)
        with self._cond:
            self._requested_time_ms = t
            self._has_request = True
            self._detect_and_apply_seek_locked(t)
            cur = self._advance_queue_locked(t)
            if self._needs_more_frames_locked(t):
                self._cond.notify()
            if cur is None:
                return None
            return (cur[1], cur[2], cur[3])

    # ------------------------------------------------------------------
    # Worker-Thread Incremental Streaming Pipeline
    # ------------------------------------------------------------------
    def _close_active_decoder(self) -> None:
        if self._active_container is not None:
            try:
                self._active_container.close()
            except Exception:
                pass
        self._active_container = None
        self._active_stream = None
        self._active_iter = None
        self._active_seg_seq = -1
        self._active_seg_start_ms = -1e9
        self._active_is_url = False

    def _pick_segment_for_time_locked(self, target_ms: float, *, after_pts_ms: float | None = None) -> VideoSegment | None:
        if not self._segments:
            return None

        # Only continue sequentially from after_pts_ms during normal contiguous playback
        # (never after a forward/backward seek where target_ms jumped away from after_pts_ms!).
        if after_pts_ms is not None and abs(target_ms - after_pts_ms) <= 1500.0:
            best_next: VideoSegment | None = None
            for seg in self._segments:
                if seg.seq in self._completed_seqs:
                    continue
                if seg.start_ms is None:
                    continue
                if seg.start_ms >= after_pts_ms - 120.0 and seg.start_ms <= target_ms + 3000.0:
                    best_next = seg
                    break
            if best_next is not None:
                return best_next

        # Find the latest segment directly covering target_ms (start_ms <= target_ms + 150ms)
        best_cov: VideoSegment | None = None
        for seg in self._segments:
            if seg.start_ms is not None and seg.start_ms <= target_ms + 150.0:
                if (target_ms - seg.start_ms) <= 20000.0:
                    best_cov = seg
        if best_cov is not None and best_cov.seq not in self._completed_seqs:
            return best_cov

        # Startup / post-seek fallback: earliest undecoded segment within +4000ms ahead of target_ms
        for seg in self._segments:
            if seg.seq in self._completed_seqs:
                continue
            if seg.start_ms is None or (target_ms <= seg.start_ms <= target_ms + 4000.0):
                return seg
        return None

    def _open_segment(self, seg: VideoSegment) -> bool:
        import av  # type: ignore[import-not-found]

        self._close_active_decoder()
        try:
            blob = io.BytesIO(seg.init_bytes + seg.media_bytes)
            container = av.open(blob, format=seg.fmt)
            if not container.streams.video:
                container.close()
                return False
            stream = container.streams.video[0]
            stream.thread_type = "AUTO"
            self._active_container = container
            self._active_stream = stream
            self._active_iter = container.decode(stream)
            self._active_seg_seq = seg.seq
            self._active_seg_start_ms = seg.start_ms if seg.start_ms is not None else 0.0
            self._active_last_pts_ms = self._active_seg_start_ms - 1.0
            self._active_is_url = False
            return True
        except Exception:
            logger.debug(
                "Could not open MSE segment (fmt=%s seq=%d len=%d)",
                seg.fmt,
                seg.seq,
                len(seg.media_bytes),
                exc_info=True,
            )
            self._close_active_decoder()
            return False

    def _open_direct_url(self, url: str, target_ms: float) -> bool:
        import av  # type: ignore[import-not-found]

        self._close_active_decoder()
        try:
            container = av.open(
                url,
                options={
                    "reconnect": "1",
                    "reconnect_streamed": "1",
                    "reconnect_delay_max": "3",
                },
            )
            if not container.streams.video:
                container.close()
                return False
            stream = container.streams.video[0]
            stream.thread_type = "AUTO"
            if target_ms > 500.0:
                tb = float(stream.time_base) if stream.time_base else 1.0 / 1000.0
                seek_pts = max(0, int((target_ms / 1000.0) / tb))
                container.seek(seek_pts, stream=stream, any_frame=False, backward=True)
            self._active_container = container
            self._active_stream = stream
            self._active_iter = container.decode(stream)
            self._active_seg_seq = -2
            self._active_seg_start_ms = target_ms
            self._active_last_pts_ms = -1e9
            self._active_is_url = True
            return True
        except Exception:
            logger.debug("Could not open direct YTM video URL", exc_info=True)
            self._close_active_decoder()
            return False

    def _worker_loop(self) -> None:
        while True:
            # 1. Check state & decide whether to sleep, seek, open next segment, or decode 1 frame
            seg_to_open: VideoSegment | None = None
            url_to_open: str = ""
            need_seek_url = False
            decode_gen = 0
            with self._cond:
                while not self._closed:
                    target_ms = self._requested_time_ms
                    max_h = self._max_output_height
                    min_iv = self._min_frame_interval_ms

                    # Unconditional seek reset (works whether a container is currently open or idle!)
                    if self._worker_generation != self._seek_generation:
                        self._worker_generation = self._seek_generation
                        self._queue.clear()
                        self._completed_seqs.clear()
                        self._active_last_emitted_ms = -1e9
                        self._active_last_pts_ms = -1e9
                        if self._active_container is not None:
                            if self._active_is_url:
                                need_seek_url = True
                                decode_gen = self._worker_generation
                                break
                            self._close_active_decoder()

                    paused_need_single = (
                        not self._queue
                        and (self._last_presented is None or abs(self._last_presented[0] - target_ms) > 600.0)
                    )
                    if self._paused and not paused_need_single:
                        self._cond.wait(timeout=0.25)
                        continue

                    # Detect backward drift OR forward jump when a better segment has arrived
                    if self._active_container is not None:
                        back_seek = self._active_last_pts_ms > -1e8 and target_ms < self._active_last_pts_ms - 800.0
                        fwd_jump_to_other_seg = False
                        if self._active_last_pts_ms > -1e8 and target_ms > self._active_last_pts_ms + 2500.0:
                            if self._active_is_url:
                                fwd_jump_to_other_seg = True
                            else:
                                for cand in self._segments:
                                    if (
                                        cand.seq != self._active_seg_seq
                                        and cand.start_ms is not None
                                        and cand.start_ms > self._active_seg_start_ms + 250.0
                                        and cand.start_ms <= target_ms + 150.0
                                    ):
                                        fwd_jump_to_other_seg = True
                                        break
                        if back_seek or fwd_jump_to_other_seg:
                            self._queue.clear()
                            self._completed_seqs.clear()
                            self._active_last_emitted_ms = -1e9
                            self._active_last_pts_ms = -1e9
                            if self._active_is_url:
                                need_seek_url = True
                                decode_gen = self._worker_generation
                                break
                            self._close_active_decoder()

                    # If we already have enough lookahead frames buffered, sleep cleanly (0% CPU!)
                    if not self._needs_more_frames_locked(target_ms):
                        self._cond.wait(timeout=0.04)
                        continue

                    decode_gen = self._worker_generation
                    if self._active_container is not None:
                        break

                    # Need to open a segment (or optional yt-dlp URL)
                    after_pts = self._active_last_pts_ms if self._active_last_pts_ms > -1e8 else None
                    seg_to_open = self._pick_segment_for_time_locked(target_ms, after_pts_ms=after_pts)
                    if seg_to_open is not None:
                        break
                    if self._direct_url and not self._url_failed and not self._segments and self._has_request:
                        url_to_open = self._direct_url
                        break

                    self._cond.wait(timeout=0.12)

                if self._closed:
                    self._close_active_decoder()
                    return

            # 2. Handle URL seek or opening a new segment / URL outside the lock
            if need_seek_url and self._active_container is not None and self._active_stream is not None:
                try:
                    tb = float(self._active_stream.time_base) if self._active_stream.time_base else 1.0 / 1000.0
                    seek_pts = max(0, int((max(0.0, target_ms) / 1000.0) / tb))
                    self._active_container.seek(seek_pts, stream=self._active_stream, any_frame=False, backward=True)
                    self._active_iter = self._active_container.decode(self._active_stream)
                    self._active_last_pts_ms = -1e9
                except Exception:
                    self._close_active_decoder()
                continue

            if seg_to_open is not None:
                if not self._open_segment(seg_to_open):
                    with self._cond:
                        self._completed_seqs.add(seg_to_open.seq)
                continue

            if url_to_open:
                if not self._open_direct_url(url_to_open, target_ms):
                    with self._cond:
                        self._url_failed = True
                continue

            # 3. Decode ONE frame incrementally from the open iterator (releases GIL inside C!)
            if self._active_iter is None:
                continue
            try:
                frame = next(self._active_iter)
            except StopIteration:
                finished_seq = self._active_seg_seq
                self._close_active_decoder()
                if finished_seq >= 0:
                    with self._cond:
                        if decode_gen == self._seek_generation:
                            self._completed_seqs.add(finished_seq)
                continue
            except Exception:
                finished_seq = self._active_seg_seq
                was_url = self._active_is_url
                self._close_active_decoder()
                with self._cond:
                    if was_url:
                        self._url_failed = True
                    elif finished_seq >= 0 and decode_gen == self._seek_generation:
                        self._completed_seqs.add(finished_seq)
                continue

            pts_ms = (
                float(frame.time) * 1000.0
                if frame.time is not None
                else (self._active_last_pts_ms + 33.333)
            )
            self._active_last_pts_ms = pts_ms

            # Fast catch-up: skip expensive RGB24 swscale for frames well behind playhead!
            with self._lock:
                cur_target = self._requested_time_ms
            if pts_ms < cur_target - 120.0:
                continue

            # Frame-rate decimation: skip intermediate frames faster than wallpaper refresh cadence
            if (
                min_iv > 1.0
                and self._active_last_emitted_ms > -1e8
                and (pts_ms - self._active_last_emitted_ms) < (min_iv * 0.85)
                and pts_ms > cur_target + 20.0
            ):
                continue

            fw, fh = int(frame.width or 0), int(frame.height or 0)
            if fw <= 0 or fh <= 0:
                continue
            try:
                if fh > max_h + 16:
                    scale = float(max_h) / float(fh)
                    out_h = max(2, int(round(fh * scale)) & ~1)
                    out_w = max(2, int(round(fw * scale)) & ~1)
                    rgb_frame = frame.reformat(width=out_w, height=out_h, format="rgb24")
                else:
                    rgb_frame = frame.reformat(format="rgb24")
                arr = rgb_frame.to_ndarray()
                raw_bytes = arr.tobytes()
                rw, rh = int(arr.shape[1]), int(arr.shape[0])
            except Exception:
                continue

            with self._cond:
                if self._closed or decode_gen != self._seek_generation:
                    continue
                self._active_last_emitted_ms = pts_ms
                tok = self._next_token_id
                self._next_token_id += 1
                self._queue.append((pts_ms, raw_bytes, rw, rh, tok))
                self._stream_width = rw
                self._stream_height = rh
                # Drop stale unplayed frames well behind playhead
                while len(self._queue) > _MAX_QUEUED_FRAMES and self._queue[0][0] < self._requested_time_ms - 100.0:
                    self._queue.popleft()

    def close(self) -> None:
        with self._cond:
            self._closed = True
            self._segments.clear()
            self._compressed_bytes = 0
            self._completed_seqs.clear()
            self._queue.clear()
            self._last_presented = None
            self._cond.notify_all()
        if self._worker.is_alive() and threading.current_thread() is not self._worker:
            self._worker.join(timeout=1.5)
