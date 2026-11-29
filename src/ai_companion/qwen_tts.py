"""Local Qwen3-TTS 0.6B GGML/CUDA voice-cloning engine backed by ``qwentts.cpp`` ``tts-server``.

Features:
- Loads all 16 emotion reference clips (plus multi-take variety) from
  ``~/.local/share/smart-widgets/voices/custom/manifest.json``.
- Registers pre-encoded ``.spk`` + ``.rvq`` latents (or raw 24 kHz WAVs) once on boot via
  ``POST /v1/audio/voices`` so every synthesis call skips speaker/codec encoding.
- Streams real-time 24 kHz mono ``s16le`` PCM from ``POST /v1/audio/speech`` directly into
  400-sample ``float32`` frames (60 Hz lip-sync), aborting GPU generation immediately on barge-in.
- Automatically stops ``tts-server`` when entering Gaming / Heavy Gaming modes to release 100%
  of VRAM, letting ``VoicePipeline`` fall back transparently to CPU Kokoro-82M.
"""
from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import logging
import os
import shutil
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import aiohttp
import numpy as np

from ai_companion.bus import AIConfig, VALID_EMOTES

logger = logging.getLogger(__name__)

SAMPLE_RATE_QWEN_TTS: int = 24000
QWEN_TTS_CHUNK_SAMPLES: int = 400  # 16.67 ms per 60 Hz frame at 24 kHz

DEFAULT_TALKER_GGUF = "qwen-talker-0.6b-base-Q4_K_M.gguf"
DEFAULT_CODEC_GGUF = "qwen-tokenizer-12hz-Q8_0.gguf"

# Fallback map when a specific emotion lacks its own reference clip
_EMOTE_FALLBACKS: dict[str, tuple[str, ...]] = {
    "hyped": ("joy", "confident", "neutral"),
    "laughing": ("joy", "hyped", "neutral"),
    "confident": ("assured", "joy", "neutral"),
    "assured": ("confident", "neutral"),
    "curious": ("thinking", "joy", "neutral"),
    "confused": ("unsure", "thinking", "neutral"),
    "unsure": ("thinking", "sadness", "neutral"),
    "thinking": ("neutral",),
    "sadness": ("unsure", "neutral"),
    "ironic": ("smug", "neutral"),
    "smug": ("ironic", "confident", "neutral"),
    "surprised": ("flabbergasted", "hyped", "neutral"),
    "flabbergasted": ("surprised", "anger", "neutral"),
    "anger": ("flabbergasted", "surprised", "neutral"),
    "joy": ("neutral",),
    "neutral": (),
}


@dataclass(frozen=True, slots=True)
class VoiceTake:
    """Single reference take for an emotion stored in the custom voice folder."""

    voice_id: str
    emote: str
    wav_path: Path
    transcript: str
    spk_path: Path | None = None
    rvq_path: Path | None = None
    duration_s: float = 0.0


class CustomVoiceLibrary:
    """Loads per-emotion reference clips & pre-encoded latents from ``manifest.json``."""

    def __init__(self, voice_dir: Path | str) -> None:
        self.voice_dir = Path(voice_dir).expanduser()
        self.voice_name: str = "custom"
        self.emotes: dict[str, list[VoiceTake]] = {}
        self._rr_cursors: dict[str, int] = {}
        self.reload()

    @property
    def is_available(self) -> bool:
        return any(bool(takes) for takes in self.emotes.values())

    @property
    def all_takes(self) -> list[VoiceTake]:
        out: list[VoiceTake] = []
        for takes in self.emotes.values():
            out.extend(takes)
        return out

    def reload(self) -> None:
        self.emotes.clear()
        self._rr_cursors.clear()
        manifest_path = self.voice_dir / "manifest.json"
        if not manifest_path.is_file():
            return
        try:
            data = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception:
            logger.warning("Failed parsing custom voice manifest at %s", manifest_path, exc_info=True)
            return
        if not isinstance(data, dict):
            return
        self.voice_name = str(data.get("voice_name") or "custom").strip() or "custom"
        raw_emotes = data.get("emotes")
        if not isinstance(raw_emotes, dict):
            return

        for emote_key, entries in raw_emotes.items():
            emote = str(emote_key).strip().lower()
            if not isinstance(entries, list):
                continue
            takes: list[VoiceTake] = []
            for idx, entry in enumerate(entries, start=1):
                if not isinstance(entry, dict):
                    continue
                fname = str(entry.get("file") or "").strip()
                if not fname:
                    continue
                wav_path = self.voice_dir / fname
                if not wav_path.is_file():
                    continue
                stem = wav_path.stem
                spk_name = str(entry.get("spk") or f"{stem}.spk").strip()
                rvq_name = str(entry.get("rvq") or f"{stem}.rvq").strip()
                spk_path = self.voice_dir / spk_name
                rvq_path = self.voice_dir / rvq_name
                vid = f"{emote}_{idx}" if len(entries) > 1 else emote
                takes.append(
                    VoiceTake(
                        voice_id=vid.lower(),
                        emote=emote,
                        wav_path=wav_path,
                        transcript=str(entry.get("transcript") or "").strip(),
                        spk_path=spk_path if spk_path.is_file() else None,
                        rvq_path=rvq_path if rvq_path.is_file() else None,
                        duration_s=float(entry.get("duration_s") or 0.0),
                    )
                )
            if takes:
                self.emotes[emote] = takes

    def pick_take(self, emote: str) -> VoiceTake | None:
        """Select a take for ``emote`` (round-robin across multi-takes, with clean fallback)."""
        key = (emote or "neutral").strip().lower()
        candidates = (key, *_EMOTE_FALLBACKS.get(key, ("neutral",)))
        for cand in candidates:
            takes = self.emotes.get(cand)
            if takes:
                if len(takes) == 1:
                    return takes[0]
                cur = self._rr_cursors.get(cand, 0)
                self._rr_cursors[cand] = (cur + 1) % len(takes)
                return takes[cur]
        # Any available take as last resort
        for takes in self.emotes.values():
            if takes:
                return takes[0]
        return None


def _language_label(lang: str) -> str:
    code = (lang or "en").strip().lower()
    if code.startswith("fr"):
        return "French"
    if code.startswith("ja"):
        return "Japanese"
    if code.startswith("zh"):
        return "Chinese"
    if code.startswith("ko"):
        return "Korean"
    if code.startswith("de"):
        return "German"
    if code.startswith("es"):
        return "Spanish"
    if code.startswith("it"):
        return "Italian"
    if code.startswith("pt"):
        return "Portuguese"
    if code.startswith("ru"):
        return "Russian"
    return "English"


class Qwen3TtsEngine:
    """Manages local ``tts-server`` (qwentts.cpp) lifecycle, voice registry, and PCM streaming."""

    def __init__(
        self,
        config: AIConfig | None = None,
        *,
        server_binary: str = "tts-server",
        binary_resolver: Callable[[str], str | None] | None = None,
        subprocess_factory: Callable[..., Any] | None = None,
        http_session: aiohttp.ClientSession | None = None,
        voice_dir: Path | str | None = None,
        talker_path: Path | str | None = None,
        codec_path: Path | str | None = None,
        device: str | None = None,
    ) -> None:
        self.config: AIConfig = config or AIConfig()
        self.server_binary: str = server_binary
        self._binary_resolver: Callable[[str], str | None] = binary_resolver or shutil.which
        self._subprocess_factory = subprocess_factory
        self._external_session: aiohttp.ClientSession | None = http_session
        self._owned_session: aiohttp.ClientSession | None = None

        models_dir = Path(self.config.models_dir).expanduser()
        self.talker_path: Path = (
            Path(talker_path).expanduser()
            if talker_path is not None
            else models_dir / getattr(self.config, "qwen_tts_talker_model", DEFAULT_TALKER_GGUF)
        )
        self.codec_path: Path = (
            Path(codec_path).expanduser()
            if codec_path is not None
            else models_dir / getattr(self.config, "qwen_tts_codec_model", DEFAULT_CODEC_GGUF)
        )
        self.voice_dir: Path = (
            Path(voice_dir).expanduser()
            if voice_dir is not None
            else Path(
                getattr(
                    self.config,
                    "qwen_tts_voice_dir",
                    "~/.local/share/smart-widgets/voices/custom",
                )
            ).expanduser()
        )
        self.device: str = str(device or getattr(self.config, "qwen_tts_device", "CUDA0"))
        self.port: int = int(getattr(self.config, "tts_port", 8084))
        self.library: CustomVoiceLibrary = CustomVoiceLibrary(self.voice_dir)

        self._proc: Any | None = None
        self._ready: bool = False
        self._registered_voices: set[str] = set()
        self._gaming_paused: bool = False
        self._lifecycle_lock: asyncio.Lock = asyncio.Lock()
        self._active_device: str = self.device
        self._last_failed_start_ts: float = 0.0
        self._retry_cooldown_s: float = 15.0

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    @property
    def pid(self) -> int | None:
        if self._proc is not None and getattr(self._proc, "returncode", None) is None:
            return getattr(self._proc, "pid", None)
        return None

    @property
    def is_running(self) -> bool:
        return self._proc is not None and getattr(self._proc, "returncode", None) is None

    @property
    def is_ready(self) -> bool:
        return self._ready and self.is_running and not self._gaming_paused

    @property
    def gaming_paused(self) -> bool:
        return self._gaming_paused

    def can_launch(self) -> bool:
        """Return True if ``tts-server``, GGUF weights, and custom voice clips all exist."""
        return (
            self._resolve_binary() is not None
            and self.talker_path.is_file()
            and self.codec_path.is_file()
            and self.library.is_available
        )

    def _resolve_binary(self) -> str | None:
        if os.path.isabs(self.server_binary):
            return self.server_binary if Path(self.server_binary).is_file() else None
        found = self._binary_resolver(self.server_binary)
        if found:
            return found
        if self._binary_resolver is shutil.which:
            local_bin = Path.home() / ".local" / "bin" / self.server_binary
            if local_bin.is_file() and os.access(local_bin, os.X_OK):
                return str(local_bin)
        return None

    def _get_session(self) -> aiohttp.ClientSession:
        if self._external_session is not None:
            return self._external_session
        if self._owned_session is None or self._owned_session.closed:
            self._owned_session = aiohttp.ClientSession()
        return self._owned_session

    def build_command(self, device: str | None = None) -> list[str]:
        binary = self._resolve_binary() or self.server_binary
        dev = device or self.device
        cmd = [
            binary,
            "--model",
            str(self.talker_path),
            "--codec",
            str(self.codec_path),
            "--host",
            "127.0.0.1",
            "--port",
            str(self.port),
            "--alias",
            "qwen3-tts-0.6b",
        ]
        if dev:
            cmd.extend(["--device", dev])
        return cmd

    async def _wait_for_health(self, timeout_s: float = 25.0) -> bool:
        session = self._get_session()
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout_s
        while loop.time() < deadline:
            if not self.is_running:
                return False
            try:
                async with session.get(
                    f"{self.base_url}/health",
                    timeout=aiohttp.ClientTimeout(total=1.0),
                ) as resp:
                    if resp.status == 200:
                        return True
            except Exception:
                pass
            await asyncio.sleep(0.15)
        return False

    async def _register_all_voices(self) -> int:
        """Register every take in ``CustomVoiceLibrary`` with ``tts-server``."""
        self.library.reload()
        session = self._get_session()
        registered = 0
        self._registered_voices.clear()

        for take in self.library.all_takes:
            payload: dict[str, Any] = {
                "name": take.voice_id,
                "ref_text": take.transcript,
            }
            if take.spk_path is not None and take.rvq_path is not None:
                payload["spk_b64"] = base64.b64encode(take.spk_path.read_bytes()).decode("ascii")
                payload["rvq_b64"] = base64.b64encode(take.rvq_path.read_bytes()).decode("ascii")
            else:
                payload["wav_b64"] = base64.b64encode(take.wav_path.read_bytes()).decode("ascii")

            try:
                async with session.post(
                    f"{self.base_url}/v1/audio/voices",
                    json=payload,
                    timeout=aiohttp.ClientTimeout(total=20.0),
                ) as resp:
                    if resp.status < 300:
                        self._registered_voices.add(take.voice_id)
                        registered += 1
                    else:
                        body = await resp.text()
                        logger.warning(
                            "Failed registering Qwen3-TTS voice %s (HTTP %d): %s",
                            take.voice_id,
                            resp.status,
                            body[:160],
                        )
            except Exception:
                logger.warning("Exception registering Qwen3-TTS voice %s", take.voice_id, exc_info=True)
        logger.info(
            "Qwen3-TTS registered %d/%d emotion voice takes on %s (%s)",
            registered,
            len(self.library.all_takes),
            self._active_device,
            self.base_url,
        )
        return registered

    async def _cleanup_stale_port_server(self) -> None:
        """Terminate any orphaned ``tts-server`` holding ``self.port`` from a prior session."""
        if self._subprocess_factory is not None:
            return
        port_str = str(self.port)
        try:
            import psutil  # type: ignore[import-not-found]
        except Exception:
            return

        victims: list[Any] = []
        for proc in psutil.process_iter(["pid", "name", "cmdline"]):
            try:
                cmd = proc.info.get("cmdline") or []
                name = str(proc.info.get("name") or "").lower()
                if "tts-server" not in name and not any("tts-server" in str(a) for a in cmd):
                    continue
                if "--port" in cmd:
                    idx = cmd.index("--port")
                    if idx + 1 < len(cmd) and str(cmd[idx + 1]) == port_str:
                        victims.append(proc)
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue

        if not victims:
            return
        for proc in victims:
            logger.info(
                "Terminating orphaned tts-server (pid=%s) holding port %s",
                proc.pid,
                port_str,
            )
            with contextlib.suppress(Exception):
                proc.terminate()
        await asyncio.sleep(0.6)
        for proc in victims:
            with contextlib.suppress(Exception):
                if proc.is_running():
                    proc.kill()
        await asyncio.sleep(0.2)

    async def start(
        self,
        *,
        device: str | None = None,
        timeout_s: float = 25.0,
        force: bool = False,
    ) -> bool:
        """Spawn ``tts-server``, wait for ``/health``, and register all emotion voice takes."""
        async with self._lifecycle_lock:
            if self._gaming_paused:
                return False
            if self.is_running and self._ready:
                return True
            if (
                not force
                and self._last_failed_start_ts > 0.0
                and (time.monotonic() - self._last_failed_start_ts) < self._retry_cooldown_s
            ):
                return False
            if not self.can_launch():
                logger.info("Qwen3-TTS prerequisites not present; staying on Kokoro fallback")
                return False

            await self._stop_proc_locked()
            self._active_device = device or self.device
            cmd = self.build_command(device=self._active_device)
            factory = self._subprocess_factory or asyncio.create_subprocess_exec
            spawn_kwargs: dict[str, Any] = {
                "stdin": asyncio.subprocess.DEVNULL,
                "stdout": asyncio.subprocess.DEVNULL,
                "stderr": asyncio.subprocess.PIPE,
            }
            if self._subprocess_factory is None:
                spawn_kwargs["start_new_session"] = True
            try:
                self._proc = await factory(*cmd, **spawn_kwargs)
            except Exception:
                logger.warning("Failed spawning tts-server", exc_info=True)
                self._proc = None
                self._ready = False
                self._last_failed_start_ts = time.monotonic()
                return False

            healthy = await self._wait_for_health(timeout_s=timeout_s)
            if not healthy:
                err_tail = ""
                stderr_pipe = getattr(self._proc, "stderr", None)
                if stderr_pipe is not None and hasattr(stderr_pipe, "read"):
                    with contextlib.suppress(Exception):
                        raw_err = await asyncio.wait_for(stderr_pipe.read(512), timeout=0.2)
                        err_tail = raw_err.decode("utf-8", errors="ignore").strip()
                logger.warning(
                    "tts-server failed health check within %.1fs%s; falling back to Kokoro",
                    timeout_s,
                    f" ({err_tail[:240]})" if err_tail else "",
                )
                self._last_failed_start_ts = time.monotonic()
                await self._stop_proc_locked()
                return False

            count = await self._register_all_voices()
            if count <= 0:
                logger.warning("No voices registered in tts-server; stopping server")
                self._last_failed_start_ts = time.monotonic()
                await self._stop_proc_locked()
                return False

            self._last_failed_start_ts = 0.0
            self._ready = True
            return True

    async def _stop_proc_locked(self) -> None:
        self._ready = False
        self._registered_voices.clear()
        proc = self._proc
        self._proc = None
        if proc is not None and getattr(proc, "returncode", None) is None:
            with contextlib.suppress(ProcessLookupError):
                proc.terminate()
            try:
                await asyncio.wait_for(proc.wait(), timeout=2.0)
            except asyncio.TimeoutError:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(proc.wait(), timeout=1.0)
        await self._cleanup_stale_port_server()

    async def stop(self, *, close_session: bool = False) -> None:
        """Stop ``tts-server`` cleanly and release all GPU VRAM."""
        async with self._lifecycle_lock:
            await self._stop_proc_locked()
        if close_session and self._owned_session is not None and not self._owned_session.closed:
            await self._owned_session.close()
            self._owned_session = None

    async def set_gaming_paused(self, paused: bool) -> None:
        """Pause (stop server to free 100% VRAM) during gaming; resume when back on desktop."""
        flag = bool(paused)
        if flag == self._gaming_paused:
            return
        self._gaming_paused = flag
        if flag:
            logger.info("Heavy gaming / VRAM pressure -> stopping Qwen3-TTS server (Kokoro active)")
            await self.stop(close_session=False)
        else:
            logger.info("VRAM headroom available -> starting Qwen3-TTS server on %s", self.device)
            await self.start(force=True)

    async def stream_clause(
        self,
        text: str,
        *,
        lang: str = "en",
        emote: str = "neutral",
        cancel_event: asyncio.Event | None = None,
        temperature: float = 0.75,
        chunk_samples: int = QWEN_TTS_CHUNK_SAMPLES,
    ) -> AsyncIterator[np.ndarray]:
        """Stream 24 kHz mono ``float32`` frames (400 samples each) for one clause."""
        clean = text.strip()
        if not clean or self._gaming_paused:
            return
        if not self.is_ready:
            ok = await self.start()
            if not ok:
                return

        take = self.library.pick_take(emote)
        if take is None or take.voice_id not in self._registered_voices:
            return

        body: dict[str, Any] = {
            "input": clean,
            "voice": take.voice_id,
            "language": _language_label(lang),
            "response_format": "pcm",
            "temperature": float(temperature),
            "repetition_penalty": 1.05,
        }

        session = self._get_session()
        byte_buf = bytearray()
        sample_buf = np.zeros(0, dtype=np.float32)

        async with session.post(
            f"{self.base_url}/v1/audio/speech",
            json=body,
            timeout=aiohttp.ClientTimeout(total=45.0, sock_read=20.0),
        ) as resp:
            if resp.status != 200:
                err_txt = await resp.text()
                raise RuntimeError(f"tts-server HTTP {resp.status}: {err_txt[:160]}")

            async for raw in resp.content.iter_chunked(chunk_samples * 4):
                if cancel_event is not None and cancel_event.is_set():
                    resp.close()
                    return
                if not raw:
                    continue
                byte_buf.extend(raw)
                usable = len(byte_buf) - (len(byte_buf) % 2)
                if usable <= 0:
                    continue
                pcm_i16 = np.frombuffer(bytes(byte_buf[:usable]), dtype="<i2")
                del byte_buf[:usable]
                pcm_f32 = (pcm_i16.astype(np.float32) / 32768.0)
                if sample_buf.size > 0:
                    sample_buf = np.concatenate((sample_buf, pcm_f32))
                else:
                    sample_buf = pcm_f32

                while sample_buf.size >= chunk_samples:
                    if cancel_event is not None and cancel_event.is_set():
                        resp.close()
                        return
                    frame = np.ascontiguousarray(sample_buf[:chunk_samples], dtype=np.float32)
                    sample_buf = sample_buf[chunk_samples:]
                    yield frame

        # Flush final padded tail frame
        if sample_buf.size > 0 and not (cancel_event is not None and cancel_event.is_set()):
            padded = np.zeros(chunk_samples, dtype=np.float32)
            padded[: sample_buf.size] = sample_buf
            yield padded

    async def synthesize(
        self,
        text: str,
        *,
        lang: str = "en",
        emote: str = "neutral",
    ) -> np.ndarray:
        """Synthesize a complete clause into a 1D 24 kHz ``float32`` PCM array."""
        frames: list[np.ndarray] = []
        async for frame in self.stream_clause(text, lang=lang, emote=emote):
            frames.append(frame)
        if not frames:
            return np.zeros(0, dtype=np.float32)
        return np.concatenate(frames).astype(np.float32, copy=False)


__all__ = [
    "CustomVoiceLibrary",
    "DEFAULT_CODEC_GGUF",
    "DEFAULT_TALKER_GGUF",
    "QWEN_TTS_CHUNK_SAMPLES",
    "Qwen3TtsEngine",
    "SAMPLE_RATE_QWEN_TTS",
    "VoiceTake",
]

