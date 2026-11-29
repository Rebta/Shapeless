"""Async CAVA 16-bar spectrum subprocess bridge with zero-CPU pause/absent fallback."""
from __future__ import annotations

import asyncio
import atexit
import contextlib
import logging
import os
import shutil
import tempfile
from collections.abc import Awaitable, Callable
from pathlib import Path

logger = logging.getLogger(__name__)

DEFAULT_BAR_COUNT = 16
DEFAULT_FPS = 30
DEFAULT_MAX_RANGE = 100

BarsCallback = Callable[[list[int]], Awaitable[None] | None]


def parse_cava_ascii_line(
    line: str,
    bar_count: int = DEFAULT_BAR_COUNT,
    max_range: int = DEFAULT_MAX_RANGE,
) -> list[int] | None:
    """Parse one semicolon-delimited raw CAVA ASCII frame into ``bar_count`` ints."""
    cleaned = line.strip()
    if not cleaned:
        return None
    parts = [p for p in cleaned.split(";") if p != ""]
    if not parts:
        return None
    values: list[int] = []
    for part in parts[:bar_count]:
        try:
            v = int(part)
        except ValueError:
            return None
        values.append(max(0, min(max_range, v)))
    if len(values) < bar_count:
        values.extend([0] * (bar_count - len(values)))
    return values


def build_cava_config(
    bar_count: int = DEFAULT_BAR_COUNT,
    fps: int = DEFAULT_FPS,
    max_range: int = DEFAULT_MAX_RANGE,
) -> str:
    """Generate a minimal raw-stdout ASCII CAVA configuration."""
    return (
        "[general]\n"
        f"framerate = {int(fps)}\n"
        f"bars = {int(bar_count)}\n"
        "autosens = 1\n"
        "sleep_timer = 2\n"
        "\n"
        "[input]\n"
        "method = pipewire\n"
        "source = auto\n"
        "\n"
        "[output]\n"
        "method = raw\n"
        "raw_target = /dev/stdout\n"
        "data_format = ascii\n"
        f"ascii_max_range = {int(max_range)}\n"
        "bar_delimiter = 59\n"
        "frame_delimiter = 10\n"
    )


def _cleanup_orphaned_cava_processes() -> int:
    """Terminate any leaked ``cava -p .../smart_widgets_cava_*.conf`` processes owned by us."""
    killed = 0
    try:
        import psutil  # type: ignore[import-not-found]
    except Exception:
        return 0
    my_uid = os.getuid() if hasattr(os, "getuid") else None
    for proc in psutil.process_iter(["pid", "name", "cmdline", "uids"]):
        try:
            name = str(proc.info.get("name") or "").lower()
            cmd = [str(a) for a in (proc.info.get("cmdline") or [])]
            if "cava" not in name and not any(a.endswith("/cava") or a == "cava" for a in cmd):
                continue
            if not any("smart_widgets_cava_" in a for a in cmd):
                continue
            if my_uid is not None:
                uids = proc.info.get("uids")
                if uids is not None and getattr(uids, "real", my_uid) != my_uid:
                    continue
            proc.terminate()
            killed += 1
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    # Clean up stale temp config files left behind by previous crashed/reaped cava instances
    tmp_dir = Path(tempfile.gettempdir())
    for stale_cfg in tmp_dir.glob("smart_widgets_cava_*.conf"):
        with contextlib.suppress(OSError):
            stale_cfg.unlink(missing_ok=True)
    return killed


class CavaBridge:
    """Manages an optional ``cava`` child process emitting 16 bars at 30 FPS."""

    def __init__(
        self,
        bar_count: int = DEFAULT_BAR_COUNT,
        fps: int = DEFAULT_FPS,
        max_range: int = DEFAULT_MAX_RANGE,
        on_bars: BarsCallback | None = None,
        cava_bin: str | None = None,
    ) -> None:
        self.bar_count = bar_count
        self.fps = fps
        self.max_range = max_range
        self._on_bars = on_bars
        self._cava_bin = cava_bin
        self._bars: list[int] = [0] * bar_count
        self._playback_active: bool = False
        self._proc: asyncio.subprocess.Process | None = None
        self._reader_task: asyncio.Task[None] | None = None
        self._config_path: Path | None = None
        self._lifecycle_lock: asyncio.Lock = asyncio.Lock()
        self._atexit_registered: bool = False

    def _atexit_kill(self) -> None:
        proc = self._proc
        if proc is not None and proc.returncode is None:
            with contextlib.suppress(Exception):
                proc.terminate()
        if self._config_path is not None:
            with contextlib.suppress(OSError):
                self._config_path.unlink(missing_ok=True)

    @property
    def bars(self) -> list[int]:
        return list(self._bars)

    @property
    def is_running(self) -> bool:
        return self._proc is not None and self._proc.returncode is None

    def _resolve_binary(self) -> str | None:
        if self._cava_bin:
            return shutil.which(self._cava_bin)
        return shutil.which("cava")

    def is_available(self) -> bool:
        return self._resolve_binary() is not None

    async def set_playback_active(self, active: bool) -> None:
        """Start a single ``cava`` process when playing; stop cleanly to 0% CPU when paused."""
        target = bool(active)
        async with self._lifecycle_lock:
            if target == self._playback_active and (not target or self.is_running):
                return
            self._playback_active = target
            if target:
                await self._start_process()
            else:
                await self._stop_process()
                await self._reset_flatline()

    async def start(self) -> None:
        async with self._lifecycle_lock:
            # Sweep any stale smart_widgets_cava_* processes left by a previous unclean exit
            if not self._cava_bin:
                reaped = _cleanup_orphaned_cava_processes()
                if reaped:
                    logger.info("Reaped %d orphaned cava subprocess(es)", reaped)
            if self._playback_active:
                await self._start_process()

    async def stop(self) -> None:
        async with self._lifecycle_lock:
            self._playback_active = False
            await self._stop_process()
            await self._reset_flatline()

    async def _reset_flatline(self) -> None:
        flat = [0] * self.bar_count
        if self._bars != flat:
            self._bars = flat
            await self._emit_bars(flat)

    async def _start_process(self) -> None:
        if self.is_running:
            return
        exe = self._resolve_binary()
        if not exe:
            logger.debug("cava binary not found; using zero-CPU flatline")
            await self._reset_flatline()
            return

        # Defensive cleanup if an old handle or temp config lingered
        await self._stop_process()

        try:
            fd, tmp_name = tempfile.mkstemp(prefix="smart_widgets_cava_", suffix=".conf")
            self._config_path = Path(tmp_name)
            with open(fd, "w", encoding="utf-8") as fh:
                fh.write(build_cava_config(self.bar_count, self.fps, self.max_range))

            # Match PipeWire's default 1024-sample quantum so CAVA never forces a lower
            # graph quantum (e.g. 512) that can trigger USB ALSA / EasyEffects resyncs.
            env = dict(os.environ)
            env.setdefault("PIPEWIRE_LATENCY", "1024/48000")

            self._proc = await asyncio.create_subprocess_exec(
                exe,
                "-p",
                str(self._config_path),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                env=env,
            )
            if not self._atexit_registered:
                atexit.register(self._atexit_kill)
                self._atexit_registered = True
            self._reader_task = asyncio.create_task(self._read_loop())
        except Exception:
            logger.debug("Failed starting cava subprocess; falling back to flatline", exc_info=True)
            await self._stop_process()
            await self._reset_flatline()

    async def _stop_process(self) -> None:
        if self._reader_task is not None and not self._reader_task.done():
            self._reader_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._reader_task
        self._reader_task = None

        if self._proc is not None:
            if self._proc.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    self._proc.terminate()
                try:
                    await asyncio.wait_for(self._proc.wait(), timeout=1.0)
                except asyncio.TimeoutError:
                    with contextlib.suppress(ProcessLookupError):
                        self._proc.kill()
                    with contextlib.suppress(Exception):
                        await self._proc.wait()
            self._proc = None

        if self._config_path is not None:
            with contextlib.suppress(OSError):
                self._config_path.unlink(missing_ok=True)
            self._config_path = None

    async def _read_loop(self) -> None:
        proc = self._proc
        if proc is None or proc.stdout is None:
            return
        try:
            while self._playback_active and proc.returncode is None:
                raw_line = await proc.stdout.readline()
                if not raw_line:
                    break
                parsed = parse_cava_ascii_line(
                    raw_line.decode("utf-8", errors="replace"),
                    bar_count=self.bar_count,
                    max_range=self.max_range,
                )
                if parsed is not None:
                    self._bars = parsed
                    await self._emit_bars(parsed)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.debug("CAVA read loop terminated", exc_info=True)
        finally:
            if not self._playback_active:
                await self._reset_flatline()

    async def _emit_bars(self, bars: list[int]) -> None:
        if self._on_bars is None:
            return
        res = self._on_bars(list(bars))
        if asyncio.iscoroutine(res):
            await res
