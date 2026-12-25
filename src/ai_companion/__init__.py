"""Widget 07 (AI Companion) plugin registration and integrated backend service."""
from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import threading
import time
from collections.abc import Callable, Coroutine, Mapping
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np

from ai_companion.agy_bridge import AgyBridge, ProcessFactory
from ai_companion.avatar_bridge import AvatarBridge
from ai_companion.bus import (
    AIBus,
    AIConfig,
    TelemetryUpdateEvent,
    TtsSpeakClauseEvent,
    UserInputEvent,
    VadSpeechStartEvent,
)
from ai_companion.llm_manager import (
    LocalLLMManager,
    MeminfoProvider,
    SubprocessFactory,
    VramProvider,
)
from ai_companion.memory_graph import (
    DreamCycleResult,
    DreamLLMFn,
    MemoryGraph,
    MultilingualEmbedder,
)
from ai_companion.qwen_tts import Qwen3TtsEngine
from ai_companion.voice_pipeline import (
    AudioSink,
    BilingualKokoroTTS,
    BilingualWhisperSTT,
    PipeWireDiscordRouter,
    SileroVadDetector,
    VoicePipeline,
    cleanup_idle_smart_ai_loopbacks,
)
from core.daemon.plugin_api import BaseWidgetService, WidgetPlugin
from core.paths import AppPaths

if TYPE_CHECKING:
    from core.daemon.daemon import CoreDaemon

logger = logging.getLogger(__name__)

WIDGET_ID = "07_ai_assistant"
DISPLAY_NAME = "Your AI of Choice"
DEFAULT_KEYBIND = "Meta+Space"


def _is_custom_xdg_data_home() -> bool:
    raw = os.environ.get("XDG_DATA_HOME", "").strip()
    if not raw:
        return False
    try:
        default_dir = (Path.home() / ".local" / "share").resolve()
        return Path(raw).expanduser().resolve() != default_dir
    except OSError:
        return True


class _SoundDeviceAudioSink:
    """Callback-driven ring-buffered 24 kHz float32 PipeWire playback sink via sounddevice."""

    def __init__(
        self,
        sample_rate: int = 24000,
        *,
        prebuffer_chunks: int = 4,
        chunk_samples: int = 400,
        fade_samples: int = 120,
        capacity_samples: int | None = None,
        stream_factory: Callable[..., Any] | None = None,
    ) -> None:
        self._sample_rate = int(sample_rate)
        self._chunk_samples = max(1, int(chunk_samples))
        self._prebuffer_samples = max(self._chunk_samples, int(prebuffer_chunks) * self._chunk_samples)
        self._fade_samples = max(1, int(fade_samples))
        self._capacity = max(
            self._prebuffer_samples * 4,
            int(capacity_samples) if capacity_samples is not None else self._sample_rate * 10,
        )
        self._stream_factory = stream_factory

        self._lock = threading.Lock()
        self._ring = np.zeros(self._capacity, dtype=np.float32)
        self._read_pos: int = 0
        self._write_pos: int = 0
        self._buffered: int = 0
        self._priming: bool = True
        self._fade_in_pos: int = 0
        self._fading_out: bool = False
        self._fade_out_pos: int = 0
        self._stream: Any | None = None
        self._stream_failed: bool = False
        self._target_sink: str | None = None
        self._last_audio_ts: float = 0.0
        self._idle_close_s: float = 4.0
        self._closing_idle: bool = False

    def set_target_sink(self, sink_name: str | None) -> None:
        """Route playback to a specific PipeWire/Pulse sink (e.g. ``smart_ai_tts_sink``) or default."""
        clean = (sink_name or "").strip() or None
        if clean == self._target_sink:
            return
        self._target_sink = clean
        self.reset_output_device()

    def _schedule_idle_close(self) -> None:
        if self._closing_idle or self._stream is None:
            return
        self._closing_idle = True

        def _closer() -> None:
            try:
                stream_to_close = None
                with self._lock:
                    if (
                        self._buffered == 0
                        and self._stream is not None
                        and (time.monotonic() - self._last_audio_ts) >= self._idle_close_s
                    ):
                        stream_to_close = self._stream
                        self._stream = None
                if stream_to_close is not None:
                    with contextlib.suppress(Exception):
                        stream_to_close.stop()
                    with contextlib.suppress(Exception):
                        stream_to_close.close()
            finally:
                self._closing_idle = False

        threading.Thread(target=_closer, name="tts_sink_idle_close", daemon=True).start()

    def _ensure_stream(self) -> Any | None:
        if self._stream is not None:
            return self._stream
        if self._stream_failed:
            return None
        try:
            if self._stream_factory is not None:
                stream = self._stream_factory(
                    samplerate=self._sample_rate,
                    channels=1,
                    dtype="float32",
                    callback=self._audio_callback,
                )
            else:
                import sounddevice as sd  # type: ignore[import-not-found]

                stream = None
                if self._target_sink:
                    prev_pulse_sink = os.environ.get("PULSE_SINK")
                    os.environ["PULSE_SINK"] = self._target_sink
                    try:
                        stream = sd.OutputStream(
                            device="pulse",
                            samplerate=self._sample_rate,
                            channels=1,
                            dtype="float32",
                            blocksize=960,
                            latency="high",
                            callback=self._audio_callback,
                        )
                    except Exception:
                        logger.debug(
                            "Failed opening pulse OutputStream for sink %r; falling back to default",
                            self._target_sink,
                            exc_info=True,
                        )
                        stream = None
                    finally:
                        if prev_pulse_sink is None:
                            os.environ.pop("PULSE_SINK", None)
                        else:
                            os.environ["PULSE_SINK"] = prev_pulse_sink

                if stream is None:
                    stream = sd.OutputStream(
                        samplerate=self._sample_rate,
                        channels=1,
                        dtype="float32",
                        blocksize=960,
                        latency="high",
                        callback=self._audio_callback,
                    )
            stream.start()
            self._stream = stream
            self._last_audio_ts = time.monotonic()
            return self._stream
        except Exception:
            self._stream_failed = True
            logger.debug("sounddevice OutputStream unavailable; AI TTS audio silent", exc_info=True)
            return None

    def _append_locked(self, arr: np.ndarray) -> None:
        if arr.size >= self._capacity:
            arr = arr[-self._capacity :]
        overflow = (self._buffered + arr.size) - self._capacity
        if overflow > 0:
            self._read_pos = (self._read_pos + overflow) % self._capacity
            self._buffered -= overflow

        first = min(arr.size, self._capacity - self._write_pos)
        self._ring[self._write_pos : self._write_pos + first] = arr[:first]
        rem = arr.size - first
        if rem > 0:
            self._ring[0:rem] = arr[first:]
        self._write_pos = (self._write_pos + arr.size) % self._capacity
        self._buffered += arr.size

    def _pop_locked(self, count: int) -> np.ndarray:
        n = min(count, self._buffered)
        if n <= 0:
            return np.zeros(0, dtype=np.float32)
        first = min(n, self._capacity - self._read_pos)
        if first == n:
            out = self._ring[self._read_pos : self._read_pos + n].copy()
        else:
            out = np.concatenate((self._ring[self._read_pos :], self._ring[: n - first]))
        self._read_pos = (self._read_pos + n) % self._capacity
        self._buffered -= n
        return out

    def _audio_callback(
        self,
        outdata: np.ndarray,
        frames: int,
        _time_info: Any,
        _status: Any,
    ) -> None:
        out = outdata[:, 0] if outdata.ndim > 1 else outdata
        with self._lock:
            if self._fading_out:
                avail = min(frames, self._buffered, max(0, self._fade_samples - self._fade_out_pos))
                if avail > 0:
                    chunk = self._pop_locked(avail)
                    idx = np.arange(
                        self._fade_out_pos,
                        self._fade_out_pos + avail,
                        dtype=np.float32,
                    )
                    gains = np.maximum(0.0, 1.0 - (idx + 1.0) / float(self._fade_samples))
                    out[:avail] = chunk * gains
                    self._fade_out_pos += avail
                if avail < frames:
                    out[avail:].fill(0.0)
                if self._fade_out_pos >= self._fade_samples or self._buffered == 0:
                    self._buffered = 0
                    self._read_pos = 0
                    self._write_pos = 0
                    self._fading_out = False
                    self._fade_out_pos = 0
                    self._priming = True
                    self._fade_in_pos = 0
                return

            if self._priming:
                if self._buffered < self._prebuffer_samples:
                    out.fill(0.0)
                    if (
                        self._buffered == 0
                        and self._stream_factory is None
                        and self._last_audio_ts > 0.0
                        and (time.monotonic() - self._last_audio_ts) >= self._idle_close_s
                    ):
                        self._schedule_idle_close()
                    return
                self._priming = False
                self._fade_in_pos = 0

            n = min(frames, self._buffered)
            if n <= 0:
                out.fill(0.0)
                self._priming = True
                self._fade_in_pos = 0
                if (
                    self._stream_factory is None
                    and self._last_audio_ts > 0.0
                    and (time.monotonic() - self._last_audio_ts) >= self._idle_close_s
                ):
                    self._schedule_idle_close()
                return
            self._last_audio_ts = time.monotonic()

            chunk = self._pop_locked(n)
            if self._fade_in_pos < self._fade_samples:
                k = min(n, self._fade_samples - self._fade_in_pos)
                idx = np.arange(self._fade_in_pos, self._fade_in_pos + k, dtype=np.float32)
                gains = np.minimum(1.0, (idx + 1.0) / float(self._fade_samples))
                chunk[:k] *= gains
                self._fade_in_pos += k

            if n < frames:
                tail_k = min(n, self._fade_samples)
                if tail_k > 1:
                    chunk[-tail_k:] *= np.linspace(1.0, 0.0, tail_k, dtype=np.float32)
                out[:n] = chunk
                out[n:].fill(0.0)
                self._priming = True
                self._fade_in_pos = 0
            else:
                out[:] = chunk

    def write(self, pcm: np.ndarray) -> None:
        arr = np.asarray(pcm, dtype=np.float32).reshape(-1)
        if arr.size == 0:
            return
        self._last_audio_ts = time.monotonic()
        self._ensure_stream()
        with self._lock:
            if self._fading_out:
                self._buffered = 0
                self._read_pos = 0
                self._write_pos = 0
                self._fading_out = False
                self._fade_out_pos = 0
                self._priming = True
                self._fade_in_pos = 0
            self._append_locked(arr)

    def drain(self) -> None:
        """Release pre-buffer hold at end-of-utterance so short phrases finish playing."""
        with self._lock:
            if self._buffered > 0 and self._priming:
                self._priming = False

    def flush(self) -> None:
        """Apply a non-blocking anti-click fade-out and discard queued audio on barge-in."""
        with self._lock:
            if self._buffered > 0 and not self._priming:
                keep = min(self._buffered, self._fade_samples)
                self._buffered = keep
                self._write_pos = (self._read_pos + keep) % self._capacity
                self._fading_out = True
                self._fade_out_pos = 0
            else:
                self._buffered = 0
                self._read_pos = 0
                self._write_pos = 0
                self._fading_out = False
                self._fade_out_pos = 0
                self._priming = True
                self._fade_in_pos = 0

    def reset_output_device(self) -> None:
        """Close the active output stream so the next utterance opens on the new PipeWire sink."""
        self._stream_failed = False
        self.close()

    def close(self) -> None:
        """Stop and close the underlying OutputStream if active."""
        with self._lock:
            self._buffered = 0
            self._read_pos = 0
            self._write_pos = 0
            self._fading_out = False
            self._fade_out_pos = 0
            self._priming = True
            self._fade_in_pos = 0
        stream = self._stream
        self._stream = None
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception:
                pass


def _resolve_safe_brain_path(configured_path: str, explicit: bool) -> str:
    """Resolve JSON Memory Brain path, respecting XDG_DATA_HOME in isolated/test runs."""
    candidate = Path(configured_path).expanduser()
    if not explicit and _is_custom_xdg_data_home():
        return str((AppPaths.user_data_dir() / "memory_brain").resolve())
    try:
        candidate.mkdir(parents=True, exist_ok=True)
        return str(candidate)
    except OSError:
        fallback = AppPaths.user_data_dir() / "memory_brain"
        fallback.mkdir(parents=True, exist_ok=True)
        logger.warning(
            "Memory brain path %s unavailable; falling back to %s", candidate, fallback
        )
        return str(fallback)


def _resolve_safe_vault_path(configured_path: str, explicit: bool) -> str:
    """Resolve legacy Obsidian Vault path, falling back to XDG data dir in isolated/test runs."""
    candidate = Path(configured_path).expanduser()
    if not explicit and _is_custom_xdg_data_home():
        return str((AppPaths.user_data_dir() / "vault").resolve())
    try:
        candidate.mkdir(parents=True, exist_ok=True)
        return str(candidate)
    except OSError:
        fallback = AppPaths.user_data_dir() / "vault"
        fallback.mkdir(parents=True, exist_ok=True)
        logger.warning(
            "Vault path %s unavailable; falling back to %s", candidate, fallback
        )
        return str(fallback)


class AICompanionService(BaseWidgetService):
    """Unified Widget 07 service wiring AIBus, LLM, Voice, Memory, Agy, and Avatar."""

    def __init__(
        self,
        daemon: "CoreDaemon",
        *,
        config: AIConfig | None = None,
        memory_brain_path: Path | str | None = None,
        vault_path: Path | str | None = None,
        models_dir: Path | str | None = None,
        shm_cache_dir: Path | str | None = None,
        embedder: MultilingualEmbedder | None = None,
        vram_provider: VramProvider | None = None,
        meminfo_provider: MeminfoProvider | None = None,
        llm_subprocess_factory: SubprocessFactory | None = None,
        agy_process_factory: ProcessFactory | None = None,
        audio_sink: AudioSink | Callable[[np.ndarray], Any] | None = None,
        voice_router: PipeWireDiscordRouter | None = None,
        vad: SileroVadDetector | None = None,
        stt: BilingualWhisperSTT | None = None,
        tts: BilingualKokoroTTS | None = None,
        qwen_tts: Qwen3TtsEngine | None = None,
        chunk_interval_s: float | None = None,
        duck_release_tail_ms: float = 350.0,
        stage_models: bool = True,
        start_vram_poller: bool | None = None,
        start_vault_watcher: bool = True,
        start_dream_loop: bool = True,
        dream_poll_interval_s: float = 15.0,
        manifest_path: Path | None = None,
    ) -> None:
        super().__init__(WIDGET_ID, daemon)

        raw_section = (
            daemon.config.get("ai_companion")
            if isinstance(getattr(daemon, "config", None), dict)
            else None
        )
        has_explicit_brain = memory_brain_path is not None or (
            isinstance(raw_section, dict) and bool(raw_section.get("memory_brain_path"))
        )
        has_explicit_vault = vault_path is not None or (
            isinstance(raw_section, dict)
            and bool(raw_section.get("vault_path") or raw_section.get("obsidian_vault_path"))
        )
        has_explicit_models = models_dir is not None or (
            isinstance(raw_section, dict) and bool(raw_section.get("models_dir"))
        )

        base_cfg = replace(config) if config is not None else AIConfig.from_dict(daemon.config)
        default_cfg = AIConfig()
        resolved_models = (
            str(models_dir)
            if models_dir is not None
            else (
                base_cfg.models_dir
                if has_explicit_models or config is not None
                else str(AppPaths.user_data_dir() / "models")
            )
        )

        use_legacy_vault = vault_path is not None or (
            config is not None and config.vault_path != default_cfg.vault_path and memory_brain_path is None
        )
        if vault_path is not None:
            resolved_vault = str(vault_path)
        elif config is not None:
            resolved_vault = base_cfg.vault_path
        elif has_explicit_vault and not has_explicit_brain:
            resolved_vault = _resolve_safe_vault_path(base_cfg.vault_path, True)
        else:
            resolved_vault = base_cfg.vault_path

        if memory_brain_path is not None:
            resolved_brain = str(memory_brain_path)
        elif config is not None:
            resolved_brain = base_cfg.memory_brain_path
        else:
            resolved_brain = _resolve_safe_brain_path(base_cfg.memory_brain_path, has_explicit_brain)

        resolved_shm = (
            str(shm_cache_dir) if shm_cache_dir is not None else base_cfg.shm_cache_dir
        )

        self.config: AIConfig = replace(
            base_cfg,
            models_dir=resolved_models,
            vault_path=resolved_vault,
            memory_brain_path=resolved_brain,
            shm_cache_dir=resolved_shm,
        )

        self._stage_models = bool(stage_models)
        # Enable live 3-tier VRAM + CPU-headroom monitoring by default outside offscreen tests
        if start_vram_poller is None:
            self._start_vram_poller = os.environ.get("QT_QPA_PLATFORM", "").lower() != "offscreen"
        else:
            self._start_vram_poller = bool(start_vram_poller)
        self._start_vault_watcher = bool(start_vault_watcher)
        self._start_dream_loop = bool(start_dream_loop)
        self._dream_poll_interval_s = max(0.05, float(dream_poll_interval_s))

        self._started: bool = False
        self._subsystems_running: bool = False
        self._layout_mode: str = "expanded"
        self._is_forced_tucked: bool = False
        self._last_activity_ts: float = time.time()
        self._config_unsub: Callable[[], None] | None = None
        self._subsystem_unsubs: list[Callable[[], None]] = []
        self._background_tasks: set[asyncio.Task[Any]] = set()
        self._dream_loop_task: asyncio.Task[None] | None = None
        self._bridge_signal_connected: bool = False
        self._lifecycle_lock: asyncio.Lock | None = None
        self._lifecycle_lock_loop: asyncio.AbstractEventLoop | None = None

        is_offscreen = os.environ.get("QT_QPA_PLATFORM", "").lower() == "offscreen"
        self._subsystem_deps: dict[str, Any] = {
            "use_legacy_vault": use_legacy_vault,
            "embedder": embedder,
            "vram_provider": vram_provider,
            "meminfo_provider": meminfo_provider,
            "llm_subprocess_factory": llm_subprocess_factory,
            "agy_process_factory": agy_process_factory,
            "voice_router": voice_router,
            "vad": vad,
            "stt": stt,
            "tts": tts,
            "qwen_tts": qwen_tts,
            "audio_sink": audio_sink,
            "chunk_interval_s": chunk_interval_s,
            "duck_release_tail_ms": duck_release_tail_ms,
            "is_offscreen": is_offscreen,
        }

        # 1. Shared typed asyncio Event Bus & lightweight QML AvatarBridge
        self.bus = AIBus()
        self.memory_graph: MemoryGraph | None = None
        self.agy_bridge: AgyBridge | None = None
        self.qwen_tts: Qwen3TtsEngine | None = None
        self.llm_manager: LocalLLMManager | None = None
        self.dream_llm_fn: DreamLLMFn | None = None
        self._audio_sink: AudioSink | Callable[[np.ndarray], Any] | None = None
        self.voice_pipeline: VoicePipeline | None = None

        self.avatar_bridge = AvatarBridge(
            bus=self.bus,
            ipc_bus=daemon.ipc_bus,
            config=self.config,
            manifest_path=manifest_path,
            cancel_job_callback=None,
        )
        self._last_mic_active: bool = bool(
            self.avatar_bridge.telemetry.get("mic_active", False)
        )
        self._mic_toggle_lock: asyncio.Lock | None = None
        self._mic_toggle_lock_loop: asyncio.AbstractEventLoop | None = None
        self._desired_mic_active: bool = self._last_mic_active

        if self.config.is_enabled:
            self._init_subsystems()
        else:
            self.avatar_bridge.detach_bus()
            self.avatar_bridge.set_ai_disabled_state()

    @property
    def ai_enabled(self) -> bool:
        return bool(self.config.is_enabled)

    @property
    def subsystems_running(self) -> bool:
        return bool(self._subsystems_running)

    def _get_lifecycle_lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if self._lifecycle_lock is None or self._lifecycle_lock_loop is not loop:
            self._lifecycle_lock = asyncio.Lock()
            self._lifecycle_lock_loop = loop
        return self._lifecycle_lock

    def _init_subsystems(self) -> None:
        """Lazily allocate heavy AI subsystems (Memory, LLM, Cloud, Voice/TTS)."""
        if (
            self.memory_graph is not None
            and self.llm_manager is not None
            and self.voice_pipeline is not None
            and self.agy_bridge is not None
        ):
            return

        deps = self._subsystem_deps
        use_legacy_vault = bool(deps["use_legacy_vault"])
        is_offscreen = bool(deps["is_offscreen"])

        # 2. JSON Memory Brain network + SQLite vector cache (+ real multilingual-e5-small ONNX)
        self.memory_graph = MemoryGraph(
            self.config,
            memory_brain_path=None if use_legacy_vault else self.config.memory_brain_path,
            vault_path=self.config.vault_path if use_legacy_vault else None,
            bus=self.bus,
            embedder=deps["embedder"],
            mem_available_fn=deps["meminfo_provider"],
        )

        # 3. Antigravity CLI (agy) Pro Cloud Bridge (Hydrogen 4, Neon 4, Cloud Dream)
        self.agy_bridge = AgyBridge(
            self.bus,
            self.config,
            process_factory=deps["agy_process_factory"],
        )

        # 4. Local Qwen3-TTS 0.6B Voice-Cloning Engine (Desktop Tier 1) & Kokoro-82M (Gaming Fallback)
        if deps["qwen_tts"] is not None:
            self.qwen_tts = deps["qwen_tts"]
        elif not is_offscreen and deps["tts"] is None and self.config.tts_backend == "qwen3_tts":
            self.qwen_tts = Qwen3TtsEngine(self.config)
        else:
            self.qwen_tts = None

        tts_vram_reserve_mb = (
            1550
            if (
                self.qwen_tts is not None
                and self.config.tts_backend == "qwen3_tts"
                and self.qwen_tts.can_launch()
            )
            else 0
        )

        # 5. Local Qwen 3.5 Façade & 3-Tier GPU/CPU/Pause Manager
        self.llm_manager = LocalLLMManager(
            self.bus,
            self.config,
            memory_provider=self._retrieve_memory_for_llm,
            profile_provider=self._build_profile_for_llm,
            memory_search_provider=self._search_memory_for_llm,
            assistant_turn_callback=self._record_assistant_turn,
            vram_provider=deps["vram_provider"],
            meminfo_provider=deps["meminfo_provider"],
            subprocess_factory=deps["llm_subprocess_factory"],
            tts_vram_reserve_mb=tts_vram_reserve_mb,
            state_change_callback=self._on_llm_state_changed,
        )
        self.dream_llm_fn = (
            self.agy_bridge.run_dream_consolidation
            if self.config.dream_backend == "cloud"
            else self.llm_manager.request_dream_completion
        )

        # 6. Bilingual FR/EN Voice Pipeline (Silero VAD + Whisper + Qwen3-TTS + Kokoro-82M)
        models_root = Path(self.config.models_dir).expanduser()
        effective_vad = deps["vad"] or SileroVadDetector(
            bus=self.bus,
            model_path=models_root / "silero_vad.onnx",
        )
        effective_stt = deps["stt"] or BilingualWhisperSTT(bus=self.bus)
        effective_tts = deps["tts"] or BilingualKokoroTTS(
            model_path=models_root / "kokoro-v1.0.int8.onnx",
            voices_path=models_root / "voices-v1.0.bin",
            speed=self.config.voice_speed,
            voice_en=self.config.voice_en,
            voice_fr=self.config.voice_fr,
        )
        effective_sink = deps["audio_sink"]
        if effective_sink is None and not is_offscreen:
            effective_sink = _SoundDeviceAudioSink(sample_rate=24000)
        self._audio_sink = effective_sink
        voice_kwargs: dict[str, Any] = {
            "audio_coordinator": self.daemon.audio_coordinator,
            "router": deps["voice_router"],
            "vad": effective_vad,
            "stt": effective_stt,
            "tts": effective_tts,
            "qwen_tts": self.qwen_tts,
            "audio_sink": effective_sink,
            "duck_release_tail_ms": deps["duck_release_tail_ms"],
        }
        if deps["chunk_interval_s"] is not None:
            voice_kwargs["chunk_interval_s"] = float(deps["chunk_interval_s"])
        self.voice_pipeline = VoicePipeline(self.bus, self.config, **voice_kwargs)
        audio_cfg = (
            self.daemon.config.get("audio")
            if isinstance(getattr(self.daemon, "config", None), Mapping)
            else None
        )
        if isinstance(audio_cfg, Mapping) and audio_cfg.get("input_device"):
            with contextlib.suppress(ValueError):
                self.voice_pipeline._preferred_input_device = str(audio_cfg.get("input_device", "")).strip()

        self.avatar_bridge._cancel_job_callback = self.agy_bridge.cancel_job
        # Wire 60 Hz PCM chunks from VoicePipeline directly into AvatarBridge RMS tracker
        self.voice_pipeline.set_pcm_frame_callback(self._on_pcm_frame)
        # Wire Discord VC natural conversational opening hooks into LocalLLMManager
        self.llm_manager.set_discord_vc_opening_hooks(
            self.voice_pipeline.wait_for_discord_vc_opening,
            lambda: self.voice_pipeline.discord_vc_last_speech_ts,
        )
        # Wire live VRAM-aware Qwen3-TTS pause/auto-recovery into LocalLLMManager
        self.llm_manager.set_vram_update_callback(self._on_llm_vram_update)

    @property
    def layout_mode(self) -> str:
        return self._layout_mode

    @property
    def is_forced_tucked(self) -> bool:
        return self._is_forced_tucked

    def get_qml_context_objects(self) -> dict[str, Any]:
        return {"AiCompanionBridge": self.avatar_bridge}

    # ------------------------------------------------------------------
    # Subsystem Glue Adapters
    # ------------------------------------------------------------------

    def _build_profile_for_llm(self) -> str:
        """Build the always-pinned compact User & Persona Profile from MemoryGraph."""
        return self.memory_graph.build_pinned_profile(max_tokens=350)

    def _retrieve_memory_for_llm(self, event: UserInputEvent) -> str:
        """Retrieve rich 2-hop graph memories + recent episodes for 16K façade context."""
        return self.memory_graph.retrieve_rich_context(
            event.text,
            max_nodes=8,
            max_tokens=1800,
            include_episodes=3,
        )

    def _search_memory_for_llm(self, query: str) -> str:
        """Execute active deeper Memory Brain search for the façade's `search_memory` tool."""
        return self.memory_graph.format_search_result(query, max_nodes=8, max_tokens=1600)

    def _record_assistant_turn(self, text: str, turn_id: str) -> None:
        """Buffer assistant replies into MemoryGraph so Dream Gardener sees full dialogue."""
        if text.strip():
            self.memory_graph.record_turn(
                role="assistant",
                text=text.strip(),
                turn_id=turn_id,
            )

    async def _on_pcm_frame(self, chunk: np.ndarray, is_speaking: bool) -> None:
        """Forward 60 Hz Kokoro-82M PCM frames directly to AvatarBridge RMS lip-sync."""
        if is_speaking:
            await self.avatar_bridge.lip_sync.process_chunk(
                chunk,
                emote=self.avatar_bridge.currentEmote,
                clause_boundary=False,
            )
        else:
            await self.avatar_bridge.lip_sync.reset(clause_boundary=True)

    def _spawn(self, coro: Coroutine[Any, Any, Any]) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            coro.close()
            return
        task = loop.create_task(coro)
        self._background_tasks.add(task)
        task.add_done_callback(self._on_background_task_done)

    def _on_background_task_done(self, task: asyncio.Task[Any]) -> None:
        self._background_tasks.discard(task)
        if not task.cancelled():
            exc = task.exception()
            if exc is not None:
                logger.warning("AICompanionService background task failed: %s", exc)

    def _get_mic_toggle_lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if self._mic_toggle_lock is None or self._mic_toggle_lock_loop is not loop:
            self._mic_toggle_lock = asyncio.Lock()
            self._mic_toggle_lock_loop = loop
        return self._mic_toggle_lock

    async def _apply_mic_toggle(self, mic_active: bool) -> None:
        if not self.config.is_enabled or self.voice_pipeline is None:
            return
        self._desired_mic_active = bool(mic_active)
        async with self._get_mic_toggle_lock():
            target = bool(self._desired_mic_active)
            target_mode = "vad" if target else "ptt"
            # Update voice mode directly without publishing an intermediate stale mic_active=False
            # telemetry event (which previously caused an infinite mic open/close ping-pong loop).
            if self.voice_pipeline._voice_mode != target_mode:
                self.voice_pipeline._voice_mode = target_mode
                self.voice_pipeline._ptt_active = False
                self.voice_pipeline._ptt_frames.clear()
                self.voice_pipeline._vad.reset()
            opened = await self.voice_pipeline.set_mic_active(target)
            self._last_mic_active = bool(opened)
            if target and not opened:
                self.avatar_bridge._telemetry["mic_active"] = False
                self.avatar_bridge._telemetry["mic_state"] = "error"
                self.avatar_bridge._telemetry["mic_level"] = 0.0
                self.avatar_bridge._telemetry["status_label"] = self.avatar_bridge._compute_status_label()
                self.avatar_bridge.telemetryChanged.emit()

    def _on_mic_toggle_requested(self, mic_active: bool) -> None:
        """Handle explicit user ``toggleMic()`` clicks cleanly without telemetry feedback loops."""
        target = bool(mic_active)
        self._last_mic_active = target
        self._spawn(self._apply_mic_toggle(target))

    def _on_avatar_telemetry_changed(self) -> None:
        """Backward-compatible no-op; mic toggles now route strictly via ``micToggleRequested``."""
        return

    async def _on_ai_telemetry(self, event: TelemetryUpdateEvent) -> None:
        """Mirror QML ``toggleDiscordMic()`` events into ``VoicePipeline`` PipeWire router."""
        if event.source != "avatar_bridge" or event.discord_broadcast is None:
            return
        target = bool(event.discord_broadcast)
        if target == self.voice_pipeline.discord_broadcast:
            return
        await self._sync_discord_voice_state(
            target,
            self.config.discord_vc_listen if target else False,
        )

    async def _on_llm_state_changed(self, target_state: str) -> None:
        """Pause Qwen3-TTS only for heavy gaming; keep/restore it in Desktop & light fullscreen."""
        if self.qwen_tts is None:
            return
        if target_state in ("HeavyGame_CPU", "Paused_HeavyLoad"):
            await self.qwen_tts.set_gaming_paused(True)
        elif (
            target_state in ("Desktop_3B", "Gaming_1_5B")
            and self.config.tts_backend == "qwen3_tts"
        ):
            other_mb = self.llm_manager._other_vram_mb
            if other_mb is None or other_mb < 1350:
                if self.qwen_tts.gaming_paused:
                    self._spawn(self.qwen_tts.set_gaming_paused(False))
                elif not self.qwen_tts.is_ready:
                    self._spawn(self.qwen_tts.start())

    async def _on_llm_vram_update(
        self, state: str, free_mb: int | None, other_vram_mb: int | None
    ) -> None:
        """Dynamically pause Qwen3-TTS only on true VRAM pressure and auto-revive once free."""
        if self.qwen_tts is None or self.config.tts_backend != "qwen3_tts":
            return
        if state in ("HeavyGame_CPU", "Paused_HeavyLoad"):
            if not self.qwen_tts.gaming_paused:
                await self.qwen_tts.set_gaming_paused(True)
            return

        tight_vram = (other_vram_mb is not None and other_vram_mb >= 1350) or (
            self.qwen_tts.is_running and free_mb is not None and free_mb < 300
        )
        if tight_vram:
            if not self.qwen_tts.gaming_paused:
                await self.qwen_tts.set_gaming_paused(True)
            return

        has_headroom = (other_vram_mb is None or other_vram_mb < 1050) and (
            free_mb is None or free_mb >= 1450
        )
        if has_headroom:
            if self.qwen_tts.gaming_paused:
                self._spawn(self.qwen_tts.set_gaming_paused(False))
            elif not self.qwen_tts.is_ready:
                self._spawn(self.qwen_tts.start())

    def _on_activity(self, _event: UserInputEvent | VadSpeechStartEvent) -> None:
        self._last_activity_ts = time.time()

    async def _on_layout_cmd(self, _topic: str, payload: dict[str, Any]) -> None:
        """Handle SpatialManager ``layout_cmd`` (e.g., 04 Steam dual-down -> mini_tucked)."""
        if payload.get("widget_id") != self.widget_id:
            return
        mode = str(payload.get("mode", "expanded"))
        self._layout_mode = mode
        if mode == "mini_tucked":
            self._is_forced_tucked = True
            self.avatar_bridge.setCompactMode(True)
        elif mode == "compact":
            self._is_forced_tucked = False
            self.avatar_bridge.setCompactMode(True)
        else:
            self._is_forced_tucked = False
            self.avatar_bridge.setCompactMode(False)
        self.daemon.spatial_manager.set_widget_mode(self.widget_id, mode)

    async def run_dream_cycle(
        self,
        *,
        dream_llm_fn: DreamLLMFn | None = None,
        idle_seconds: float | None = None,
        is_gaming: bool | None = None,
        mem_available_gb_override: float | None = None,
        now: float | None = None,
        ensure_server: bool = False,
    ) -> DreamCycleResult:
        """Invoke one guarded MemoryGraph Dream Gardener cycle (Cloud agy or local fallback)."""
        fn = dream_llm_fn if dream_llm_fn is not None else self.dream_llm_fn
        idle_s = (
            float(idle_seconds)
            if idle_seconds is not None
            else max(0.0, time.time() - self._last_activity_ts)
        )
        gaming = self.llm_manager.is_fullscreen if is_gaming is None else bool(is_gaming)
        use_cloud = self.config.dream_backend == "cloud" and dream_llm_fn is None
        if ensure_server and not use_cloud and not gaming:
            await self.llm_manager.ensure_dream_server()
        return await self.memory_graph.run_dream_cycle(
            fn,
            idle_seconds=idle_s,
            is_gaming=gaming,
            mem_available_gb_override=mem_available_gb_override,
            now=now,
            cloud_dream=use_cloud,
        )

    async def _dream_idle_loop(self) -> None:
        try:
            while self._started and self._subsystems_running and self.config.is_enabled:
                await asyncio.sleep(self._dream_poll_interval_s)
                if not self._started or not self._subsystems_running or not self.config.is_enabled:
                    break
                if self.memory_graph is None or self.llm_manager is None:
                    break
                idle_s = max(0.0, time.time() - self._last_activity_ts)
                gaming = self.llm_manager.is_fullscreen
                use_cloud = self.config.dream_backend == "cloud"
                guards = self.memory_graph.check_dream_guards(
                    idle_seconds=idle_s,
                    is_gaming=gaming,
                    cloud_dream=use_cloud,
                )
                if not guards.allowed:
                    continue
                self.bus.clear_dream_abort()
                if use_cloud or await self.llm_manager.ensure_dream_server():
                    await self.run_dream_cycle(
                        idle_seconds=idle_s,
                        is_gaming=gaming,
                        ensure_server=False,
                    )
        except asyncio.CancelledError:
            raise

    # ------------------------------------------------------------------
    # BaseWidgetService Lifecycle & IPC Actions
    # ------------------------------------------------------------------

    async def _sync_discord_voice_state(
        self, broadcast: bool, vc_listen: bool
    ) -> None:
        """Apply Discord VC shutdown first (never blocked), then broadcast & sink routing."""
        if not broadcast or not vc_listen:
            try:
                await self.voice_pipeline.set_discord_vc_listen(False)
            except Exception as exc:
                logger.warning("Failed stopping Discord VC listener: %s", exc)

        active_broadcast = self.voice_pipeline.discord_broadcast
        try:
            active_broadcast = await self.voice_pipeline.set_discord_broadcast(broadcast)
        except Exception as exc:
            logger.warning("Discord broadcast routing failed: %s", exc)

        set_sink_fn = getattr(self._audio_sink, "set_target_sink", None)
        if callable(set_sink_fn):
            set_sink_fn("smart_ai_tts_sink" if active_broadcast else None)

        if active_broadcast and vc_listen:
            try:
                await self.voice_pipeline.set_discord_vc_listen(True)
            except Exception as exc:
                logger.warning("Failed starting Discord VC listener: %s", exc)

    def apply_config(self, ai_cfg: Mapping[str, Any] | None) -> AIConfig:
        """Apply updated ``ai_companion`` settings immediately across voice, LLM, and brain."""
        if not isinstance(ai_cfg, Mapping) or not ai_cfg:
            return self.config

        section: Mapping[str, Any] = (
            ai_cfg["ai_companion"]
            if isinstance(ai_cfg.get("ai_companion"), Mapping)
            else ai_cfg
        )

        merged: dict[str, Any] = {
            "enabled": self.config.enabled,
            "ai_tier": self.config.ai_tier,
            "cloud_offload_enabled": self.config.cloud_offload_enabled,
            "hybrid_gpu_layers": self.config.hybrid_gpu_layers,
            "hybrid_cpu_threads": self.config.hybrid_cpu_threads,
            "shm_cache_dir": self.config.shm_cache_dir,
            "shm_cap_bytes": self.config.shm_cap_bytes,
            "gaming_model_name": self.config.gaming_model_name,
            "desktop_model_name": self.config.desktop_model_name,
            "dream_model_name": self.config.dream_model_name,
            "model_family": self.config.model_family,
            "live_port": self.config.live_port,
            "dream_port": self.config.dream_port,
            "models_dir": self.config.models_dir,
            "vault_path": self.config.vault_path,
            "memory_brain_path": self.config.memory_brain_path,
            "avatar_pack": self.config.avatar_pack,
            "voice_mode": self.config.voice_mode,
            "voice_en": self.config.voice_en,
            "voice_fr": self.config.voice_fr,
            "voice_speed": self.config.voice_speed,
            "tts_backend": self.config.tts_backend,
            "tts_port": self.config.tts_port,
            "qwen_tts_device": self.config.qwen_tts_device,
            "qwen_tts_talker_model": self.config.qwen_tts_talker_model,
            "qwen_tts_codec_model": self.config.qwen_tts_codec_model,
            "qwen_tts_voice_dir": self.config.qwen_tts_voice_dir,
            "desktop_gpu_layers": self.config.desktop_gpu_layers,
            "discord_broadcast": self.config.discord_broadcast,
            "discord_vc_listen": self.config.discord_vc_listen,
            **dict(section),
        }
        # Normalize legacy ai_tier="none" and explicit enabled flag
        if ("enabled" not in section or section.get("enabled") is None) and str(
            section.get("ai_tier", "")
        ).strip().lower() == "none":
            merged["enabled"] = False
        elif merged.get("enabled", True) and str(merged.get("ai_tier", "")).strip().lower() == "none":
            merged["ai_tier"] = "light"
        # Normalize Settings Hub alias keys so they override copied defaults cleanly
        if "discord_broadcast" not in section and section.get("discord_virtual_mic") is not None:
            merged["discord_broadcast"] = bool(section["discord_virtual_mic"])
        if not merged.get("discord_broadcast", False):
            merged["discord_vc_listen"] = False
        if "voice_mode" not in section and section.get("voice_input_mode") is not None:
            vm = str(section["voice_input_mode"]).strip().lower()
            if vm in ("ptt", "vad"):
                merged["voice_mode"] = vm
        prev_cfg = self.config
        prev_enabled = prev_cfg.is_enabled
        new_cfg = AIConfig.from_dict(merged)
        new_enabled = new_cfg.is_enabled
        self.config = new_cfg
        self.avatar_bridge._config = new_cfg

        if not new_enabled:
            if self._subsystems_running:
                try:
                    asyncio.get_running_loop()
                except RuntimeError:
                    self.avatar_bridge.set_ai_disabled_state()
                else:
                    self._spawn(self._stop_subsystems(release_objects=True))
            else:
                self.avatar_bridge.set_ai_disabled_state()
            return new_cfg

        if not prev_enabled and new_enabled:
            if self._started:
                try:
                    asyncio.get_running_loop()
                except RuntimeError:
                    pass
                else:
                    self._spawn(self._start_subsystems())
            return new_cfg

        if self.voice_pipeline is not None:
            self.voice_pipeline._config = new_cfg
            self.voice_pipeline.configure_tts(
                voice_en=new_cfg.voice_en,
                voice_fr=new_cfg.voice_fr,
                speed=new_cfg.voice_speed,
            )
        if self.llm_manager is not None:
            self.llm_manager.apply_config(new_cfg)
        if self.agy_bridge is not None:
            self.agy_bridge.apply_config(new_cfg)
        if self.memory_graph is not None:
            self.memory_graph.config = new_cfg
        self.avatar_bridge._telemetry["mic_mode"] = new_cfg.voice_mode
        self.avatar_bridge._telemetry["discord_broadcast"] = new_cfg.discord_broadcast
        self.avatar_bridge._telemetry["discord_vc_listen"] = new_cfg.discord_vc_listen
        self.avatar_bridge._telemetry["status_label"] = self.avatar_bridge._compute_status_label()
        self.avatar_bridge.telemetryChanged.emit()

        if self.voice_pipeline is not None and new_cfg.voice_mode != prev_cfg.voice_mode:
            self._spawn(self.voice_pipeline.set_voice_mode(new_cfg.voice_mode))
        if self.voice_pipeline is not None and (
            new_cfg.discord_broadcast != prev_cfg.discord_broadcast
            or new_cfg.discord_vc_listen != prev_cfg.discord_vc_listen
        ):
            self._spawn(
                self._sync_discord_voice_state(
                    new_cfg.discord_broadcast,
                    new_cfg.discord_vc_listen,
                )
            )

        tts_backend_changed = new_cfg.tts_backend != prev_cfg.tts_backend
        if tts_backend_changed and self.llm_manager is not None:
            if new_cfg.tts_backend == "kokoro":
                self.llm_manager.set_tts_vram_reserve_mb(0)
                if self.qwen_tts is not None:
                    self._spawn(self.qwen_tts.stop())
            else:
                if (
                    self.qwen_tts is None
                    and os.environ.get("QT_QPA_PLATFORM", "").lower() != "offscreen"
                ):
                    self.qwen_tts = Qwen3TtsEngine(new_cfg)
                    if self.voice_pipeline is not None:
                        self.voice_pipeline._qwen_tts = self.qwen_tts
                reserve = (
                    1550
                    if (self.qwen_tts is not None and self.qwen_tts.can_launch())
                    else 0
                )
                self.llm_manager.set_tts_vram_reserve_mb(reserve)
                if (
                    self._subsystems_running
                    and self.qwen_tts is not None
                    and self.llm_manager.state in ("Desktop_3B", "Gaming_1_5B")
                ):
                    self._spawn(self.qwen_tts.set_gaming_paused(False))
                    self._spawn(self.qwen_tts.start())

        models_changed = (
            new_cfg.model_family != prev_cfg.model_family
            or new_cfg.gaming_model_name != prev_cfg.gaming_model_name
            or new_cfg.desktop_model_name != prev_cfg.desktop_model_name
            or new_cfg.desktop_gpu_layers != prev_cfg.desktop_gpu_layers
            or (
                tts_backend_changed
                and self.llm_manager is not None
                and self.llm_manager.state == "Desktop_3B"
            )
        )
        if self._subsystems_running and self.llm_manager is not None and models_changed:
            self._spawn(self.llm_manager._swap_to(self.llm_manager.state))

        return new_cfg

    def _apply_audio_device_config(self, audio_cfg: Mapping[str, Any]) -> None:
        """Apply updated PipeWire input/output device preferences live."""
        if not self.config.is_enabled or self.voice_pipeline is None:
            return
        if "input_device" in audio_cfg:
            in_dev = str(audio_cfg.get("input_device") or "").strip()
            try:
                self._spawn(self.voice_pipeline.set_input_device(in_dev))
            except Exception:
                logger.warning("Failed updating AI microphone input device", exc_info=True)
        if "output_device" in audio_cfg:
            reset_fn = getattr(self._audio_sink, "reset_output_device", None)
            if callable(reset_fn):
                reset_fn()

    async def _on_config_updated(self, _topic: str, payload: dict[str, Any]) -> None:
        if not isinstance(payload, Mapping):
            return
        prev_enabled = self.config.is_enabled
        cfg_root = payload.get("config")
        ai_section: Mapping[str, Any] | None = None
        audio_section: Mapping[str, Any] | None = None
        if isinstance(cfg_root, Mapping):
            if isinstance(cfg_root.get("audio"), Mapping):
                audio_section = cfg_root["audio"]
            if isinstance(cfg_root.get("ai_companion"), Mapping):
                ai_section = cfg_root["ai_companion"]
        else:
            if isinstance(payload.get("audio"), Mapping):
                audio_section = payload["audio"]
            if isinstance(payload.get("ai_companion"), Mapping):
                ai_section = payload["ai_companion"]
            elif any(
                k in payload
                for k in (
                    "enabled",
                    "ai_tier",
                    "cloud_offload_enabled",
                    "voice_en",
                    "voice_fr",
                    "voice_speed",
                    "tts_backend",
                    "desktop_gpu_layers",
                    "model_family",
                    "voice_mode",
                    "voice_input_mode",
                    "memory_brain_path",
                )
            ):
                ai_section = payload

        if ai_section is not None:
            new_cfg = self.apply_config(ai_section)
            if not new_cfg.is_enabled:
                await self._stop_subsystems(release_objects=True)
                return
            if not prev_enabled and new_cfg.is_enabled and self._started:
                await self._start_subsystems()

        if audio_section is not None and self.config.is_enabled and self.voice_pipeline is not None:
            self._apply_audio_device_config(audio_section)

    async def set_ai_enabled(self, enabled: bool) -> bool:
        """Enable or disable integrated AI features live (zero footprint when disabled)."""
        target = bool(enabled)
        next_tier = self.config.ai_tier
        if target and next_tier == "none":
            next_tier = "light"
        self.config = replace(self.config, enabled=target, ai_tier=next_tier)
        self.avatar_bridge._config = self.config
        if target:
            if self._started:
                await self._start_subsystems()
        else:
            await self._stop_subsystems(release_objects=True)
        return self.config.is_enabled

    def brain_stats(self) -> dict[str, Any]:
        """Return Memory Brain node/edge/episode counts and path for Settings Hub."""
        if self.memory_graph is None:
            return {"node_count": 0, "edge_count": 0, "episode_count": 0, "disabled": True}
        return self.memory_graph.brain_stats()

    async def test_voice(
        self,
        text: str | None = None,
        lang: str = "en",
        *,
        voice_en: str | None = None,
        voice_fr: str | None = None,
        speed: float | None = None,
    ) -> dict[str, Any]:
        """Speak a short crisp audition phrase using the configured Kokoro voice & speed."""
        if not self.config.is_enabled or self.voice_pipeline is None:
            return {"ok": False, "error": "ai_disabled"}
        if voice_en is not None or voice_fr is not None or speed is not None:
            self.voice_pipeline.configure_tts(
                voice_en=voice_en,
                voice_fr=voice_fr,
                speed=speed,
            )
        norm_lang = "fr" if str(lang or "en").strip().lower().startswith("fr") else "en"
        phrase = (text or "").strip()
        if not phrase:
            phrase = (
                "Bonjour ! Ma voix francaise est claire et naturelle."
                if norm_lang == "fr"
                else "Hello! My voice is smooth, clear, and ready to chat."
            )
        if not self._started:
            await self.voice_pipeline.start()
        voice_name, _, active_speed = self.voice_pipeline._tts.resolve_voice(norm_lang)
        await self.bus.publish(
            TtsSpeakClauseEvent(
                text=phrase,
                lang=norm_lang,
                emote="neutral",
                turn_id="test_voice",
                clause_index=0,
            )
        )
        return {
            "ok": True,
            "text": phrase,
            "lang": norm_lang,
            "voice": voice_name,
            "speed": active_speed,
        }

    async def _start_subsystems(self) -> None:
        """Allocate and start all 5 AI subsystems under lifecycle lock."""
        async with self._get_lifecycle_lock():
            if self._subsystems_running or not self.config.is_enabled:
                return
            self._init_subsystems()
            assert self.memory_graph is not None
            assert self.agy_bridge is not None
            assert self.llm_manager is not None
            assert self.voice_pipeline is not None

            self.avatar_bridge._config = self.config
            self.avatar_bridge.attach_bus(self.bus)
            self.avatar_bridge._telemetry["status_label"] = self.avatar_bridge._compute_status_label()
            self.avatar_bridge.telemetryChanged.emit()

            self._subsystem_unsubs.append(
                self.daemon.ipc_bus.subscribe("layout_cmd", self._on_layout_cmd)
            )
            self._subsystem_unsubs.append(
                self.bus.subscribe(TelemetryUpdateEvent, self._on_ai_telemetry)
            )
            self._subsystem_unsubs.append(
                self.bus.subscribe(UserInputEvent, self._on_activity)
            )
            self._subsystem_unsubs.append(
                self.bus.subscribe(VadSpeechStartEvent, self._on_activity)
            )
            self._subsystem_unsubs.append(
                self.llm_manager.attach_ipc_bus(self.daemon.ipc_bus)
            )

            if not self._bridge_signal_connected:
                self.avatar_bridge.micToggleRequested.connect(self._on_mic_toggle_requested)
                self._bridge_signal_connected = True

            self.voice_pipeline.set_pcm_frame_callback(self._on_pcm_frame)

            if self._start_vault_watcher:
                self.memory_graph.start_watcher()

            initial_fullscreen = bool(getattr(self.daemon, "_fullscreen_active", False))
            # Do not eagerly pause Qwen3-TTS on light fullscreen (e.g. screen shares/videos);
            # _on_llm_state_changed & _on_llm_vram_update pause it only for heavy gaming / low VRAM.

            if (
                not self.config.discord_broadcast
                and os.environ.get("QT_QPA_PLATFORM", "").lower() != "offscreen"
            ):
                unloaded = await asyncio.to_thread(cleanup_idle_smart_ai_loopbacks)
                if unloaded:
                    logger.info(
                        "Unloaded %d idle smart_ai PipeWire loopback(s) to preserve QUANT=1024 audio stability",
                        unloaded,
                    )

            await self.agy_bridge.start()
            await self.voice_pipeline.start()
            if self.config.discord_broadcast:
                await self._sync_discord_voice_state(
                    True,
                    self.config.discord_vc_listen,
                )
            await self.llm_manager.start(
                stage_models=self._stage_models,
                start_vram_poller=self._start_vram_poller,
                initial_fullscreen=initial_fullscreen,
            )

            self._subsystems_running = True
            if self._start_dream_loop and (
                self._dream_loop_task is None or self._dream_loop_task.done()
            ):
                self._dream_loop_task = asyncio.create_task(
                    self._dream_idle_loop(), name="ai_companion_dream_loop"
                )

    async def _stop_subsystems(self, *, release_objects: bool = True) -> None:
        """Stop all AI subsystems cleanly and optionally drop references for zero footprint."""
        async with self._get_lifecycle_lock():
            self._subsystems_running = False

            if self._dream_loop_task is not None:
                if not self._dream_loop_task.done():
                    self._dream_loop_task.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await self._dream_loop_task
                self._dream_loop_task = None

            current_task = asyncio.current_task()
            for task in list(self._background_tasks):
                if task is current_task:
                    continue
                if not task.done():
                    task.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await task
            self._background_tasks = {t for t in self._background_tasks if t is current_task}

            if self._bridge_signal_connected:
                with contextlib.suppress(RuntimeError, TypeError):
                    self.avatar_bridge.micToggleRequested.disconnect(
                        self._on_mic_toggle_requested
                    )
                self._bridge_signal_connected = False

            for unsub in self._subsystem_unsubs:
                unsub()
            self._subsystem_unsubs.clear()

            self.avatar_bridge.detach_bus()
            self.avatar_bridge._cancel_job_callback = None

            if self.voice_pipeline is not None:
                self.voice_pipeline.set_pcm_frame_callback(None)
                await self.voice_pipeline.stop()
            if self.agy_bridge is not None:
                await self.agy_bridge.stop()
            if self.llm_manager is not None:
                await self.llm_manager.stop()
            if self.memory_graph is not None:
                self.memory_graph.close()

            if release_objects:
                self.voice_pipeline = None
                self.qwen_tts = None
                self.agy_bridge = None
                self.llm_manager = None
                self.memory_graph = None
                self.dream_llm_fn = None
                self._audio_sink = None

            self.avatar_bridge.set_ai_disabled_state()

    async def start(self) -> None:
        """Subscribe to config updates and start AI subsystems if enabled."""
        if self._started:
            return
        self._started = True

        if self._config_unsub is None:
            self._config_unsub = self.daemon.ipc_bus.subscribe(
                "config_updated", self._on_config_updated
            )

        if self.config.is_enabled:
            await self._start_subsystems()
        else:
            logger.info("Integrated AI features disabled; skipping AI subsystem startup (zero footprint).")
            self.avatar_bridge.set_ai_disabled_state()

    async def stop(self) -> None:
        """Cleanly tear down all 5 subsystems with zero leaked tasks or subprocesses."""
        self._started = False
        if self._config_unsub is not None:
            self._config_unsub()
            self._config_unsub = None
        await self._stop_subsystems(release_objects=False)

    async def handle_action(self, action: str, args: dict[str, Any]) -> Any:
        """Handle IPC actions routed from CoreDaemon to Widget 07."""
        if action == "set_ai_enabled":
            active = await self.set_ai_enabled(bool(args.get("enabled", True)))
            return {"ok": True, "enabled": active}
        if action == "apply_config":
            prev_enabled = self.config.is_enabled
            new_cfg = self.apply_config(args)
            if not new_cfg.is_enabled:
                await self._stop_subsystems(release_objects=True)
            elif not prev_enabled and new_cfg.is_enabled and self._started:
                await self._start_subsystems()
            return {"ok": True, "enabled": new_cfg.is_enabled}
        if not self.config.is_enabled:
            return {"ok": False, "error": "ai_disabled"}
        if action == "send_message":
            text = str(args.get("text", "")).strip()
            if not text:
                return {"ok": False, "error": "empty_message"}
            self.avatar_bridge.sendUserMessage(text)
            return {"ok": True}
        if action == "toggle_telemetry":
            self.avatar_bridge.toggleTelemetry()
            return {"ok": True, "telemetry_open": self.avatar_bridge.telemetryOpen}
        if action == "toggle_artifact":
            self.avatar_bridge.toggleArtifactDrawer()
            return {"ok": True, "artifact_open": self.avatar_bridge.artifactOpen}
        if action == "toggle_compact":
            if self._is_forced_tucked:
                return {"ok": False, "error": "forced_tucked_by_spatial_manager"}
            self.avatar_bridge.toggleCompact()
            return {"ok": True, "is_compact": self.avatar_bridge.isCompact}
        if action == "toggle_mic":
            self.avatar_bridge.toggleMic()
            return {"ok": True, "mic_active": bool(self.avatar_bridge.telemetry.get("mic_active"))}
        if action == "toggle_discord_mic":
            self.avatar_bridge.toggleDiscordMic()
            return {
                "ok": True,
                "discord_broadcast": bool(self.avatar_bridge.telemetry.get("discord_broadcast")),
            }
        if action == "cancel_job":
            if self.agy_bridge is None:
                return {"ok": False, "error": "ai_disabled"}
            job_id = str(args.get("job_id", ""))
            cancelled = await self.agy_bridge.cancel_job(job_id)
            return {"ok": cancelled, "job_id": job_id}
        if action == "ptt_press":
            if self.voice_pipeline is None:
                return {"ok": False, "error": "ai_disabled"}
            await self.voice_pipeline.ptt_press()
            return {"ok": True}
        if action == "ptt_release":
            if self.voice_pipeline is None:
                return {"ok": False, "error": "ai_disabled"}
            event = await self.voice_pipeline.ptt_release()
            return {"ok": True, "transcribed": event.text if event else ""}
        if action == "test_voice":
            return await self.test_voice(
                text=args.get("text"),
                lang=str(args.get("lang", "en")),
                voice_en=args.get("voice_en"),
                voice_fr=args.get("voice_fr"),
                speed=args.get("speed") if args.get("speed") is not None else args.get("voice_speed"),
            )
        if action == "brain_stats":
            return {"ok": True, **self.brain_stats()}
        return await super().handle_action(action, args)


async def _create_service(daemon: "CoreDaemon") -> AICompanionService:
    return AICompanionService(daemon)


def register_widget(daemon: "CoreDaemon") -> WidgetPlugin:  # noqa: ARG001
    """Register Widget 07 (AI Companion) with CoreDaemon."""
    return WidgetPlugin(
        widget_id=WIDGET_ID,
        display_name=DISPLAY_NAME,
        anchor="left_center",
        slot_group=None,
        default_keybind=DEFAULT_KEYBIND,
        qml_entry=Path(__file__).resolve().parent / "ui" / "AiCompanionWidget.qml",
        create_service=_create_service,
        expanded_size=(405, 720),
        compact_size=(368, 112),
        surface_size=(901, 846),
    )


__all__ = [
    "AICompanionService",
    "DEFAULT_KEYBIND",
    "DISPLAY_NAME",
    "WIDGET_ID",
    "register_widget",
]

