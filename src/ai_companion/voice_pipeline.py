"""Bilingual FR/EN Voice Pipeline & PipeWire Discord Bus for Widget 07.

Owned by H-AI-3. Runs 100% on CPU (0 MB VRAM):
- PipeWireDiscordRouter: pw-link bridge with echo-loop prevention
- SileroVadDetector: Silero VAD v5 ONNX (16 kHz, 512-sample frames) + NumPy RMS fallback
- BilingualWhisperSTT: faster-whisper (small, int8, CPU 4T, FR/EN initial_prompt)
- BilingualKokoroTTS: kokoro-onnx (int8, OMP/ORT 2 threads, fr->ff_siwis / en->af_heart)
- VoicePipeline: AIBus orchestration, PTT/VAD, 60 Hz PCM callback, audio ducking & <25ms barge-in
"""
from __future__ import annotations

import asyncio
import inspect
import logging
import math
import os
import shutil
import subprocess
import time
import zlib
from collections import deque
from collections.abc import Awaitable, Callable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

import numpy as np

from ai_companion.bus import (
    AIBus,
    AIConfig,
    TelemetryUpdateEvent,
    TtsSpeakClauseEvent,
    UserInputEvent,
    VadSpeechStartEvent,
    clamp_voice_speed,
)
from core.daemon.audio_coordinator import AudioCoordinator

logger = logging.getLogger(__name__)

SAMPLE_RATE_STT: int = 16000
VAD_FRAME_SAMPLES: int = 512  # 32 ms at 16 kHz
SAMPLE_RATE_TTS: int = 24000
TTS_CHUNK_SAMPLES: int = 400  # 16.67 ms per 60 Hz frame at 24 kHz

TTS_SINK_NAME: str = "smart_ai_tts_sink"
VIRTUAL_MIC_NAME: str = "smart_ai_virtual_mic"
DEFAULT_CAPTURE_SOURCE: str = "@DEFAULT_AUDIO_SOURCE@"
FORBIDDEN_CAPTURE_PATTERNS: tuple[str, ...] = (
    "smart_ai_virtual_mic",
    "smartwidget_discord_ai_mic",
    "smart_ai_tts_sink",
    "smart_ai_discord_listener",
)

DISCORD_CLIENT_PATTERNS: tuple[str, ...] = (
    "vesktop",
    "discord",
    "equibop",
    "armcord",
    "legcord",
    "vencord",
    "webrtc voiceengine",
)
DISCORD_LISTENER_NODE_NAME: str = "smart_ai_discord_listener"

DEFAULT_BILINGUAL_INITIAL_PROMPT: str = (
    "Conversation bilingue en français et en anglais (Franglais) sur "
    "KDE Plasma, Arch Linux, Python, Qt, osu!, Steam, anime et trading Pepperstone."
)

CommandRunner = Callable[[list[str]], Any]
PcmFrameCallback = Callable[[np.ndarray, bool], Awaitable[None] | None]


def validate_capture_source(source: str | None) -> str | None:
    """Reject virtual mic or TTS monitor sources to guarantee zero acoustic echo loops."""
    if source is None:
        return None
    lowered = source.strip().lower()
    for pattern in FORBIDDEN_CAPTURE_PATTERNS:
        if pattern in lowered:
            raise ValueError(
                f"Unsafe capture source {source!r}: cannot capture from {pattern!r} "
                "(acoustic echo-loop prevention)"
            )
    return source


def _normalize_mono_f32(audio: np.ndarray) -> np.ndarray:
    """Convert an arbitrary numpy buffer into a contiguous 1D float32 array."""
    arr = np.asarray(audio, dtype=np.float32)
    if arr.ndim > 1:
        arr = np.mean(arr, axis=-1, dtype=np.float32)
    return np.ascontiguousarray(arr.reshape(-1), dtype=np.float32)


def _extract_returncode(result: Any) -> int:
    """Normalize return values from custom command runners or subprocess.CompletedProcess."""
    if result is None or result is True:
        return 0
    if result is False:
        return 1
    if isinstance(result, int):
        return result
    rc = getattr(result, "returncode", 0)
    return int(rc)


def cleanup_idle_smart_ai_loopbacks(
    tts_sink: str = TTS_SINK_NAME,
    virtual_mic: str = VIRTUAL_MIC_NAME,
) -> int:
    """Unload lingering PipeWire/PulseAudio module-loopback streams tied to smart_ai_*.

    Low-latency (15-20 ms) always-on loopbacks pin the entire PipeWire graph to QUANT=128
    and hold USB headset microphones open 24/7, causing ALSA follower resyncs and whole-PC
    audio glitches when EasyEffects or USB audio devices are active.
    """
    if not shutil.which("pactl"):
        return 0
    try:
        proc = subprocess.run(
            ["pactl", "list", "short", "modules"],
            check=False,
            capture_output=True,
            text=True,
            timeout=3.0,
        )
    except Exception:
        return 0
    if proc.returncode != 0:
        return 0

    unloaded = 0
    patterns = (f"sink={virtual_mic}", f"source={tts_sink}.monitor")
    for line in proc.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) < 3:
            parts = line.split(None, 2)
        if len(parts) < 3:
            continue
        mod_id, mod_name, mod_args = parts[0].strip(), parts[1].strip(), parts[2]
        if mod_name != "module-loopback":
            continue
        if any(pat in mod_args for pat in patterns):
            try:
                res = subprocess.run(
                    ["pactl", "unload-module", mod_id],
                    check=False,
                    capture_output=True,
                    text=True,
                    timeout=3.0,
                )
                if res.returncode == 0:
                    unloaded += 1
            except Exception:
                continue
    if shutil.which("pw-link"):
        try:
            links_proc = subprocess.run(
                ["pw-link", "-l"],
                check=False,
                capture_output=True,
                text=True,
                timeout=3.0,
            )
            if links_proc.returncode == 0:
                current_src = ""
                prefix = f"{virtual_mic}:input_"
                for line in links_proc.stdout.splitlines():
                    if "|-> " in line:
                        target = line.split("|-> ", 1)[1].strip()
                        if target.startswith(prefix) and current_src:
                            subprocess.run(
                                ["pw-link", "-d", current_src, target],
                                check=False,
                                capture_output=True,
                                text=True,
                                timeout=2.0,
                            )
                    elif line and not line[0].isspace():
                        current_src = line.strip()
        except Exception:
            pass

    return unloaded


def find_discord_playback_node(pw_link_output: str | None = None) -> str | None:
    """Discover an active Discord/Vesktop PipeWire playback node for isolated VC capture.

    Only matches playback output ports (``:output_FL`` / ``:output_FR`` / ``:output_MONO``)
    and rejects monitor / smart_ai nodes to prevent acoustic feedback loops.
    """
    raw = pw_link_output
    if raw is None:
        if not shutil.which("pw-link"):
            return None
        try:
            proc = subprocess.run(
                ["pw-link", "-o"],
                check=False,
                capture_output=True,
                text=True,
                timeout=2.5,
            )
        except Exception:
            return None
        if proc.returncode != 0:
            return None
        raw = proc.stdout

    for line in raw.splitlines():
        port = line.strip()
        if not port or ":" not in port:
            continue
        node, port_name = port.rsplit(":", 1)
        if not port_name.startswith("output_"):
            continue
        low = node.lower()
        if any(pat in low for pat in FORBIDDEN_CAPTURE_PATTERNS):
            continue
        if any(pat in low for pat in DISCORD_CLIENT_PATTERNS):
            return node
    return None


class PipeWireDiscordRouter:
    """Toggles Discord AI voice broadcast via ``pw-link`` while preventing echo loops."""

    def __init__(
        self,
        tts_sink: str = TTS_SINK_NAME,
        virtual_mic: str = VIRTUAL_MIC_NAME,
        capture_source: str | None = DEFAULT_CAPTURE_SOURCE,
        runner: CommandRunner | None = None,
    ) -> None:
        self.tts_sink = tts_sink
        self.virtual_mic = virtual_mic
        self._capture_source = validate_capture_source(capture_source)
        self._runner = runner
        self._enabled: bool = False

    @property
    def enabled(self) -> bool:
        """Whether AI TTS output is currently linked to the Discord virtual microphone."""
        return self._enabled

    @property
    def capture_source(self) -> str | None:
        """Configured physical microphone capture source."""
        return self._capture_source

    def set_capture_source(self, source: str | None) -> None:
        """Update the physical capture source after validating against echo-loop sources."""
        self._capture_source = validate_capture_source(source)

    def link_commands(self, enabled: bool) -> list[list[str]]:
        """Build the ``pw-link`` commands for connecting or disconnecting stereo ports."""
        pairs = (
            (f"{self.tts_sink}:monitor_FL", f"{self.virtual_mic}:input_FL"),
            (f"{self.tts_sink}:monitor_FR", f"{self.virtual_mic}:input_FR"),
        )
        if enabled:
            return [["pw-link", src, dst] for src, dst in pairs]
        return [["pw-link", "-d", src, dst] for src, dst in pairs]

    def set_discord_broadcast(self, enabled: bool) -> bool:
        """Connect or disconnect ``smart_ai_tts_sink`` to ``smart_ai_virtual_mic``."""
        if enabled:
            validate_capture_source(self._capture_source)

        cmds = self.link_commands(enabled)
        if self._runner is not None:
            for cmd in cmds:
                rc = _extract_returncode(self._runner(cmd))
                if rc != 0 and enabled:
                    raise RuntimeError(f"pw-link command failed ({rc}): {' '.join(cmd)}")
        elif shutil.which("pw-link"):
            setup_script = Path(__file__).resolve().parent / "pipewire_setup.sh"
            if enabled and setup_script.is_file():
                subprocess.run(["bash", str(setup_script)], check=False, capture_output=True, text=True)
            for cmd in cmds:
                proc = subprocess.run(cmd, check=False, capture_output=True, text=True)
                if proc.returncode != 0 and enabled:
                    stderr_low = (proc.stderr or "").strip().lower()
                    # PipeWire returns exit 255 "File exists" when the port pair is already linked
                    if "file exists" not in stderr_low:
                        raise RuntimeError(
                            f"pw-link failed ({proc.returncode}): {proc.stderr.strip()}"
                        )
            if not enabled:
                cleanup_idle_smart_ai_loopbacks(self.tts_sink, self.virtual_mic)
        else:
            logger.debug("pw-link unavailable; updating discord_broadcast=%s logically", enabled)

        self._enabled = bool(enabled)
        return self._enabled


class SileroVadDetector:
    """Silero VAD v5 ONNX wrapper (16 kHz, 512-sample frames) with NumPy RMS fallback."""

    def __init__(
        self,
        bus: AIBus | None = None,
        model_path: Path | str | None = None,
        sample_rate: int = SAMPLE_RATE_STT,
        frame_samples: int = VAD_FRAME_SAMPLES,
        threshold: float = 0.55,
        min_silence_duration_ms: int = 450,
        speech_pad_ms: int = 150,
        rms_threshold: float = 0.03,
        prob_fn: Callable[[np.ndarray], float] | None = None,
        on_speech_start: Callable[[VadSpeechStartEvent], Awaitable[None] | None] | None = None,
        on_speech_end: Callable[[np.ndarray], Awaitable[None] | None] | None = None,
    ) -> None:
        self._bus = bus
        self.model_path = Path(model_path).expanduser() if model_path is not None else None
        self.sample_rate = sample_rate
        self.frame_samples = frame_samples
        self.threshold = threshold
        self.min_silence_duration_ms = min_silence_duration_ms
        self.speech_pad_ms = speech_pad_ms
        self.rms_threshold = rms_threshold
        self._prob_fn = prob_fn
        self._on_speech_start = on_speech_start
        self._on_speech_end = on_speech_end

        frame_ms = (self.frame_samples / self.sample_rate) * 1000.0
        self._speech_pad_frames = max(1, math.ceil(self.speech_pad_ms / frame_ms))
        self._min_silence_frames = max(1, math.ceil(self.min_silence_duration_ms / frame_ms))

        self._session: Any | None = None
        self._ort_state: np.ndarray | None = None
        self._ort_context: np.ndarray = np.zeros(64, dtype=np.float32)
        self._using_fallback: bool = True
        self._init_onnx_session()

        self._in_speech: bool = False
        self._silence_frames: int = 0
        self._pre_roll: deque[np.ndarray] = deque(maxlen=self._speech_pad_frames)
        self._speech_frames: list[np.ndarray] = []

    @property
    def using_fallback(self) -> bool:
        """True when pure-NumPy RMS fallback is active instead of Silero ONNX."""
        return self._using_fallback and self._prob_fn is None

    @property
    def is_speaking(self) -> bool:
        """True while VAD is inside an active speech segment."""
        return self._in_speech

    def _init_onnx_session(self) -> None:
        if self._prob_fn is not None or self.model_path is None or not self.model_path.exists():
            return
        try:
            import onnxruntime as ort  # type: ignore[import-not-found]
        except ImportError:
            logger.debug("onnxruntime not installed; SileroVadDetector using NumPy RMS fallback")
            return

        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 1
        opts.inter_op_num_threads = 1
        self._session = ort.InferenceSession(
            str(self.model_path), sess_options=opts, providers=["CPUExecutionProvider"]
        )
        self._ort_state = np.zeros((2, 1, 128), dtype=np.float32)
        self._ort_context = np.zeros(64, dtype=np.float32)
        self._using_fallback = False

    def reset(self) -> None:
        """Clear buffered speech state and reset ONNX recurrent hidden state."""
        self._in_speech = False
        self._silence_frames = 0
        self._pre_roll.clear()
        self._speech_frames.clear()
        if self._session is not None:
            self._ort_state = np.zeros((2, 1, 128), dtype=np.float32)
            self._ort_context = np.zeros(64, dtype=np.float32)

    def _normalize_frame(self, frame: np.ndarray) -> np.ndarray:
        arr = _normalize_mono_f32(frame)
        if len(arr) < self.frame_samples:
            padded = np.zeros(self.frame_samples, dtype=np.float32)
            padded[: len(arr)] = arr
            return padded
        if len(arr) > self.frame_samples:
            return arr[: self.frame_samples]
        return arr

    def compute_speech_probability(self, frame: np.ndarray) -> float:
        """Return speech probability in ``[0.0, 1.0]`` for a single 512-sample frame."""
        frame_f32 = self._normalize_frame(frame)
        if self._prob_fn is not None:
            return float(max(0.0, min(1.0, self._prob_fn(frame_f32))))

        if self._session is not None and self._ort_state is not None:
            window = np.concatenate([self._ort_context, frame_f32]).reshape(1, -1)
            self._ort_context = frame_f32[-64:].copy()
            ort_inputs = {
                "input": window,
                "state": self._ort_state,
                "sr": np.array(self.sample_rate, dtype=np.int64),
            }
            out, next_state = self._session.run(None, ort_inputs)
            self._ort_state = next_state
            return float(np.asarray(out).reshape(-1)[0])

        rms = float(np.sqrt(np.mean(np.square(frame_f32))))
        if self.rms_threshold <= 0.0:
            return 1.0 if rms > 0.0 else 0.0
        scale = self.rms_threshold / max(self.threshold, 1e-6)
        return float(min(1.0, rms / scale))

    async def process_frame(self, frame: np.ndarray) -> np.ndarray | None:
        """Process one 16 kHz frame; emit ``VadSpeechStartEvent`` on onset and return ended utterance."""
        frame_f32 = self._normalize_frame(frame)
        prob = self.compute_speech_probability(frame_f32)

        if not self._in_speech:
            if prob >= self.threshold:
                self._in_speech = True
                self._silence_frames = 0
                self._speech_frames = list(self._pre_roll)
                self._pre_roll.clear()
                self._speech_frames.append(frame_f32)

                event = VadSpeechStartEvent()
                if self._bus is not None:
                    await self._bus.publish(event)
                if self._on_speech_start is not None:
                    res = self._on_speech_start(event)
                    if inspect.isawaitable(res):
                        await res
            else:
                self._pre_roll.append(frame_f32)
            return None

        self._speech_frames.append(frame_f32)
        if prob >= self.threshold:
            self._silence_frames = 0
            return None

        self._silence_frames += 1
        if self._silence_frames < self._min_silence_frames:
            return None

        utterance = np.concatenate(self._speech_frames).astype(np.float32, copy=False)
        self._in_speech = False
        self._silence_frames = 0
        self._speech_frames.clear()
        self._pre_roll.clear()

        if self._on_speech_end is not None:
            res = self._on_speech_end(utterance)
            if inspect.isawaitable(res):
                await res
        return utterance

    async def process_audio(self, audio: np.ndarray) -> list[np.ndarray]:
        """Slice an arbitrary 16 kHz mono buffer into 512-sample frames and process them."""
        arr = _normalize_mono_f32(audio)
        utterances: list[np.ndarray] = []
        for idx in range(0, len(arr), self.frame_samples):
            chunk = arr[idx : idx + self.frame_samples]
            done = await self.process_frame(chunk)
            if done is not None:
                utterances.append(done)
        return utterances

    def flush(self) -> np.ndarray | None:
        """Return any buffered active speech immediately and reset VAD state."""
        if not self._speech_frames:
            self.reset()
            return None
        utterance = np.concatenate(self._speech_frames).astype(np.float32, copy=False)
        self.reset()
        return utterance


@dataclass(frozen=True, slots=True)
class TranscriptionResult:
    """Structured transcription result from ``BilingualWhisperSTT``."""

    text: str
    lang_hint: str
    detected_language: str | None = None
    language_probability: float = 0.0


class BilingualWhisperSTT:
    """``faster-whisper`` wrapper configured for bilingual FR/EN greedy CPU decoding."""

    def __init__(
        self,
        bus: AIBus | None = None,
        model: Any | None = None,
        model_factory: Callable[..., Any] | None = None,
        model_size: str = "small",
        device: str = "cpu",
        compute_type: str = "int8",
        cpu_threads: int | None = None,
        num_workers: int = 1,
        language: str | None = None,
        beam_size: int = 1,
        vad_filter: bool = False,
        initial_prompt: str = DEFAULT_BILINGUAL_INITIAL_PROMPT,
    ) -> None:
        self._bus = bus
        self._model = model
        self._model_factory = model_factory
        self.model_size = model_size
        self.device = device
        self.compute_type = compute_type
        self.cpu_threads = (
            int(cpu_threads)
            if cpu_threads is not None
            else min(8, max(4, (os.cpu_count() or 4) // 2))
        )
        self.num_workers = num_workers
        self.language = language
        self.beam_size = beam_size
        self.vad_filter = vad_filter
        self.initial_prompt = initial_prompt
        self._using_fallback: bool = False

    @property
    def using_fallback(self) -> bool:
        """True if ``faster-whisper`` was unavailable and no mock model was provided."""
        return self._using_fallback

    @property
    def is_loaded(self) -> bool:
        """True once the underlying Whisper model instance has been loaded."""
        return self._model is not None

    def warmup(self) -> bool:
        """Eagerly load the Whisper model (safe to call from a worker thread)."""
        return self._ensure_model() is not None

    def _ensure_model(self) -> Any | None:
        if self._model is not None:
            return self._model
        if self._model_factory is not None:
            self._model = self._model_factory(
                self.model_size,
                device=self.device,
                compute_type=self.compute_type,
                cpu_threads=self.cpu_threads,
                num_workers=self.num_workers,
            )
            return self._model
        try:
            from faster_whisper import WhisperModel  # type: ignore[import-not-found]
        except ImportError:
            logger.debug("faster-whisper not installed; STT returning empty fallback results")
            self._using_fallback = True
            return None

        # Prefer local HuggingFace cache first to avoid multi-second network checks on every launch
        try:
            self._model = WhisperModel(
                self.model_size,
                device=self.device,
                compute_type=self.compute_type,
                cpu_threads=self.cpu_threads,
                num_workers=self.num_workers,
                local_files_only=True,
            )
            return self._model
        except Exception:
            logger.debug(
                "Whisper model %r not in local cache; fetching from HuggingFace", self.model_size
            )

        self._model = WhisperModel(
            self.model_size,
            device=self.device,
            compute_type=self.compute_type,
            cpu_threads=self.cpu_threads,
            num_workers=self.num_workers,
        )
        return self._model

    @staticmethod
    def _normalize_lang_hint(detected: str | None) -> str:
        if not detected:
            return "mixed"
        code = detected.strip().lower()
        if code.startswith("fr"):
            return "fr"
        if code.startswith("en"):
            return "en"
        return "mixed"

    def transcribe(self, audio: np.ndarray) -> TranscriptionResult:
        """Transcribe 16 kHz float32 audio synchronously using bilingual Whisper config."""
        audio_f32 = _normalize_mono_f32(audio)
        if audio_f32.size == 0:
            return TranscriptionResult(text="", lang_hint="mixed")

        model = self._ensure_model()
        if model is None:
            return TranscriptionResult(text="", lang_hint="mixed")

        # temperature=0.0 + condition_on_previous_text=False + without_timestamps=True
        # avoids 6x temperature-fallback stalls (~35s on noise) and keeps CPU STT snappy.
        segments, info = model.transcribe(
            audio_f32,
            language=self.language,
            beam_size=self.beam_size,
            vad_filter=self.vad_filter,
            initial_prompt=self.initial_prompt,
            temperature=0.0,
            condition_on_previous_text=False,
            without_timestamps=True,
        )
        parts = [
            seg_text.strip()
            for seg in segments
            if (seg_text := getattr(seg, "text", str(seg))) and seg_text.strip()
        ]
        text = " ".join(parts).strip()
        detected_lang = getattr(info, "language", None)
        lang_prob = float(getattr(info, "language_probability", 0.0) or 0.0)
        return TranscriptionResult(
            text=text,
            lang_hint=self._normalize_lang_hint(detected_lang),
            detected_language=detected_lang,
            language_probability=lang_prob,
        )

    async def transcribe_and_publish(
        self, audio: np.ndarray, *, source: str = "voice"
    ) -> UserInputEvent | None:
        """Transcribe audio off the event loop and publish ``UserInputEvent`` on ``AIBus``."""
        result = await asyncio.to_thread(self.transcribe, audio)
        if not result.text:
            logger.debug(
                "Voice STT returned empty text (source=%s, detected=%s, prob=%.2f)",
                source,
                result.detected_language,
                result.language_probability,
            )
            return None
        logger.info(
            "Voice STT transcribed (%s, %s, %.2f): %r",
            source,
            result.lang_hint,
            result.language_probability,
            result.text,
        )
        event = UserInputEvent(text=result.text, lang_hint=result.lang_hint, source=source)
        if self._bus is not None:
            await self._bus.publish(event)
        return event


SUPPORTED_KOKORO_VOICES_EN: tuple[str, ...] = (
    "starry_neko",
    "starry_playful",
    "starry_warm",
    "starry_uk",
    "af_heart",
    "af_bella",
    "af_sky",
    "af_nova",
    "af_aoede",
    "af_kore",
    "af_sarah",
    "af_nicole",
    "bf_lily",
    "bf_alice",
    "bf_emma",
    "am_adam",
    "am_michael",
)
SUPPORTED_KOKORO_VOICES_FR: tuple[str, ...] = ("ff_siwis",)
SUPPORTED_KOKORO_VOICES: tuple[str, ...] = (
    *SUPPORTED_KOKORO_VOICES_EN,
    *SUPPORTED_KOKORO_VOICES_FR,
)

# Curated multi-voice Kokoro style blends tailored to an expressive anime companion
CUSTOM_VOICE_BLENDS: dict[str, tuple[tuple[str, float], ...]] = {
    "starry_neko": (("jf_alpha", 0.45), ("af_sky", 0.35), ("af_bella", 0.20)),
    "starry_playful": (("af_sky", 0.45), ("jf_nezumi", 0.30), ("af_nova", 0.25)),
    "starry_warm": (("af_bella", 0.50), ("jf_alpha", 0.30), ("af_heart", 0.20)),
    "starry_uk": (("bf_lily", 0.55), ("jf_alpha", 0.25), ("af_sky", 0.20)),
}

# Emotion-driven prosody: (speed_multiplier, accent_style_voice, blend_ratio, gain_multiplier)
EMOTE_PROSODY: dict[str, tuple[float, str | None, float, float]] = {
    "neutral": (1.00, None, 0.00, 1.00),
    "joy": (1.07, "af_bella", 0.22, 1.05),
    "hyped": (1.12, "af_sky", 0.26, 1.08),
    "laughing": (1.10, "af_sky", 0.26, 1.06),
    "confident": (1.03, "af_nova", 0.20, 1.04),
    "assured": (0.99, "af_heart", 0.16, 1.00),
    "smug": (0.94, "af_nicole", 0.24, 0.98),
    "ironic": (0.93, "bf_emma", 0.24, 0.96),
    "thinking": (0.91, "af_nicole", 0.18, 0.94),
    "curious": (1.04, "af_sky", 0.22, 1.02),
    "confused": (0.93, "af_sky", 0.18, 0.95),
    "unsure": (0.90, "af_nicole", 0.22, 0.92),
    "sadness": (0.87, "af_nicole", 0.28, 0.88),
    "surprised": (1.11, "af_sky", 0.26, 1.07),
    "flabbergasted": (1.14, "af_sky", 0.28, 1.09),
    "anger": (1.08, "af_kore", 0.28, 1.10),
}


class BilingualKokoroTTS:
    """Kokoro-82M ONNX wrapper with configurable FR/EN voice routing and deterministic sine fallback."""

    def __init__(
        self,
        model_path: Path | str | None = None,
        voices_path: Path | str | None = None,
        kokoro: Any | None = None,
        speed: float = 1.05,
        voice_en: str = "af_heart",
        voice_fr: str = "ff_siwis",
        sample_rate: int = SAMPLE_RATE_TTS,
        chunk_samples: int = TTS_CHUNK_SAMPLES,
    ) -> None:
        os.environ["OMP_NUM_THREADS"] = "2"
        os.environ["ORT_INTRA_OP_NUM_THREADS"] = "2"

        self.model_path = Path(model_path).expanduser() if model_path is not None else None
        self.voices_path = Path(voices_path).expanduser() if voices_path is not None else None
        self._kokoro = kokoro
        self.voice_en: str = str(voice_en or "af_heart").strip() or "af_heart"
        self.voice_fr: str = str(voice_fr or "ff_siwis").strip() or "ff_siwis"
        self.speed: float = clamp_voice_speed(speed, default=1.05)
        self.sample_rate = sample_rate
        self.chunk_samples = chunk_samples
        self._using_fallback: bool = kokoro is None
        self.session_options: Any | None = self._build_session_options()

        if self._kokoro is None:
            self._init_kokoro()

    def configure(
        self,
        *,
        voice_en: str | None = None,
        voice_fr: str | None = None,
        speed: float | None = None,
    ) -> None:
        """Update active Kokoro voice names and speaking speed live."""
        if voice_en is not None and str(voice_en).strip():
            self.voice_en = str(voice_en).strip()
        if voice_fr is not None and str(voice_fr).strip():
            self.voice_fr = str(voice_fr).strip()
        if speed is not None:
            self.speed = clamp_voice_speed(speed, default=self.speed)

    @staticmethod
    def _build_session_options() -> Any | None:
        try:
            import onnxruntime as ort  # type: ignore[import-not-found]
        except ImportError:
            return None
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 2
        opts.inter_op_num_threads = 1
        return opts

    def _init_kokoro(self) -> None:
        if (
            self.model_path is None
            or self.voices_path is None
            or not self.model_path.exists()
            or not self.voices_path.exists()
        ):
            self._using_fallback = True
            return
        try:
            from kokoro_onnx import Kokoro  # type: ignore[import-not-found]
        except ImportError:
            logger.debug("kokoro-onnx not installed; BilingualKokoroTTS using sine/envelope fallback")
            self._using_fallback = True
            return

        self._kokoro = Kokoro(str(self.model_path), str(self.voices_path))
        self._using_fallback = False

    @property
    def using_fallback(self) -> bool:
        """True when deterministic sine/envelope mock synthesis is used."""
        return self._using_fallback

    def resolve_voice(self, lang: str, emote: str = "neutral") -> tuple[str, str, float]:
        """Map clause language tag + emotion to ``(voice_spec, kokoro_lang, speed)``."""
        code = (lang or "en").strip().lower()
        emote_key = (emote or "neutral").strip().lower()
        speed_mult, _accent_voice, _blend_ratio, _gain = EMOTE_PROSODY.get(
            emote_key, EMOTE_PROSODY["neutral"]
        )
        effective_speed = clamp_voice_speed(self.speed * speed_mult, default=self.speed)
        if code.startswith("fr"):
            return (self.voice_fr, "fr-fr", effective_speed)
        en_lang = (
            "en-gb"
            if self.voice_en.startswith(("bf_", "bm_")) or self.voice_en == "starry_uk"
            else "en-us"
        )
        return (self.voice_en, en_lang, effective_speed)

    @staticmethod
    def _parse_voice_recipe(voice_spec: str) -> list[tuple[str, float]] | None:
        """Parse a named preset or ``voiceA:0.6+voiceB:0.4`` blend recipe."""
        spec = (voice_spec or "").strip()
        if spec in CUSTOM_VOICE_BLENDS:
            return list(CUSTOM_VOICE_BLENDS[spec])
        if "+" not in spec:
            return None
        parts: list[tuple[str, float]] = []
        for token in spec.split("+"):
            tok = token.strip()
            if not tok:
                continue
            if ":" in tok:
                name, raw_w = tok.split(":", 1)
                try:
                    w = max(0.0, float(raw_w))
                except ValueError:
                    w = 1.0
                parts.append((name.strip(), w))
            else:
                parts.append((tok, 1.0))
        return parts or None

    def _resolve_kokoro_voice_param(
        self, voice_spec: str, kokoro_lang: str, emote: str = "neutral"
    ) -> str | np.ndarray:
        """Resolve a voice name, custom blend, or emotion-modulated Kokoro style vector."""
        if self._kokoro is None or not hasattr(self._kokoro, "get_voice_style"):
            return voice_spec

        emote_key = (emote or "neutral").strip().lower()
        _speed_mult, accent_voice, blend_ratio, _gain = EMOTE_PROSODY.get(
            emote_key, EMOTE_PROSODY["neutral"]
        )
        recipe = self._parse_voice_recipe(voice_spec)
        needs_emote_blend = (
            kokoro_lang != "fr-fr"
            and accent_voice is not None
            and blend_ratio > 0.001
        )
        if recipe is None and not needs_emote_blend:
            return voice_spec

        try:
            if recipe is not None:
                total_w = sum(w for _, w in recipe if w > 0.0)
                if total_w <= 0.0:
                    return voice_spec
                base_style: np.ndarray | None = None
                for name, w in recipe:
                    if w <= 0.0:
                        continue
                    vec = np.asarray(self._kokoro.get_voice_style(name), dtype=np.float32)
                    scaled = vec * (w / total_w)
                    base_style = scaled if base_style is None else (base_style + scaled)
                if base_style is None:
                    return voice_spec
            else:
                base_style = np.asarray(self._kokoro.get_voice_style(voice_spec), dtype=np.float32)

            if needs_emote_blend and accent_voice is not None:
                accent_vec = np.asarray(self._kokoro.get_voice_style(accent_voice), dtype=np.float32)
                if accent_vec.shape == base_style.shape:
                    base_style = (1.0 - blend_ratio) * base_style + blend_ratio * accent_vec

            return np.ascontiguousarray(base_style, dtype=np.float32)
        except Exception:
            logger.debug("Voice style blend fallback to plain voice %r", voice_spec, exc_info=True)
            if recipe is not None:
                return recipe[0][0]
            return voice_spec

    def _resample_if_needed(self, audio: np.ndarray, source_sr: int) -> np.ndarray:
        arr = _normalize_mono_f32(audio)
        if source_sr == self.sample_rate or arr.size == 0:
            return arr
        target_len = max(1, int(round(arr.size * self.sample_rate / source_sr)))
        x_old = np.linspace(0.0, 1.0, num=arr.size, endpoint=False)
        x_new = np.linspace(0.0, 1.0, num=target_len, endpoint=False)
        return np.interp(x_new, x_old, arr).astype(np.float32)

    def _synthesize_mock(self, text: str, voice: str, kokoro_lang: str) -> np.ndarray:
        """Deterministic 24 kHz sine + syllable-envelope PCM when ONNX weights are absent."""
        clean = text.strip()
        if not clean:
            return np.zeros(0, dtype=np.float32)

        duration_s = max(0.25, min(2.0, (0.045 * len(clean)) / max(0.75, self.speed)))
        total_samples = max(
            self.chunk_samples,
            int(math.ceil((duration_s * self.sample_rate) / self.chunk_samples)) * self.chunk_samples,
        )
        t = np.arange(total_samples, dtype=np.float32) / float(self.sample_rate)

        seed = zlib.crc32(f"{voice}:{kokoro_lang}:{clean}".encode("utf-8"))
        base_freq = 220.0 if kokoro_lang == "fr-fr" else 261.63
        freq = base_freq + float(seed % 40)
        syllable_hz = 4.5 + float((seed >> 6) % 3)

        carrier = 0.28 * np.sin(2.0 * math.pi * freq * t, dtype=np.float32)
        harmonic = 0.08 * np.sin(4.0 * math.pi * freq * t, dtype=np.float32)
        modulation = 0.55 + 0.45 * np.sin(2.0 * math.pi * syllable_hz * t, dtype=np.float32)

        fade_len = min(int(0.015 * self.sample_rate), total_samples // 4)
        envelope = np.ones(total_samples, dtype=np.float32)
        if fade_len > 0:
            ramp = np.linspace(0.0, 1.0, fade_len, dtype=np.float32)
            envelope[:fade_len] = ramp
            envelope[-fade_len:] = ramp[::-1]

        pcm = (carrier + harmonic) * modulation * envelope
        return np.ascontiguousarray(pcm, dtype=np.float32)

    def synthesize(self, text: str, lang: str = "en", emote: str = "neutral") -> np.ndarray:
        """Synthesize a single language+emotion clause into 24 kHz ``float32`` PCM."""
        os.environ["OMP_NUM_THREADS"] = "2"
        os.environ["ORT_INTRA_OP_NUM_THREADS"] = "2"

        clean = text.strip()
        if not clean:
            return np.zeros(0, dtype=np.float32)

        voice_spec, kokoro_lang, speed = self.resolve_voice(lang, emote=emote)
        emote_key = (emote or "neutral").strip().lower()
        gain = EMOTE_PROSODY.get(emote_key, EMOTE_PROSODY["neutral"])[3]

        if self._kokoro is not None:
            voice_param = self._resolve_kokoro_voice_param(voice_spec, kokoro_lang, emote=emote_key)
            audio, sr = self._kokoro.create(clean, voice=voice_param, speed=speed, lang=kokoro_lang)
            pcm = self._resample_if_needed(audio, int(sr))
            if abs(gain - 1.0) > 1e-3 and pcm.size > 0:
                pcm = np.clip(pcm * np.float32(gain), -0.98, 0.98).astype(np.float32, copy=False)
            return pcm

        return self._synthesize_mock(clean, voice_spec, kokoro_lang)

    def chunk_pcm(self, pcm: np.ndarray) -> Iterator[np.ndarray]:
        """Yield uniform ``chunk_samples`` (400-sample) ``float32`` frames, zero-padding the tail."""
        arr = _normalize_mono_f32(pcm)
        if arr.size == 0:
            return
        for idx in range(0, arr.size, self.chunk_samples):
            slice_arr = arr[idx : idx + self.chunk_samples]
            if slice_arr.size < self.chunk_samples:
                padded = np.zeros(self.chunk_samples, dtype=np.float32)
                padded[: slice_arr.size] = slice_arr
                yield padded
            else:
                yield np.ascontiguousarray(slice_arr, dtype=np.float32)

    def iter_chunks(self, text: str, lang: str = "en") -> Iterator[np.ndarray]:
        """Synthesize ``text`` and yield 24 kHz ``400``-sample ``float32`` PCM frames."""
        pcm = self.synthesize(text, lang=lang)
        yield from self.chunk_pcm(pcm)


@runtime_checkable
class AudioSink(Protocol):
    """Protocol for 24 kHz PCM playback sinks."""

    def write(self, chunk: np.ndarray) -> Awaitable[None] | None: ...

    def flush(self) -> Awaitable[None] | None: ...


class NullAudioSink:
    """Headless PCM sink that safely accepts or records chunks without hardware audio."""

    def __init__(self, record: bool = False) -> None:
        self.record = record
        self.chunks: list[np.ndarray] = []
        self.flush_count: int = 0

    def write(self, chunk: np.ndarray) -> None:
        if self.record:
            self.chunks.append(chunk.copy())

    def flush(self) -> None:
        self.flush_count += 1


class _CallbackAudioSink:
    """Adapts a plain callable ``sink(chunk)`` to the ``AudioSink`` protocol."""

    def __init__(self, fn: Callable[[np.ndarray], Awaitable[None] | None]) -> None:
        self._fn = fn

    def write(self, chunk: np.ndarray) -> Awaitable[None] | None:
        return self._fn(chunk)

    def flush(self) -> None:
        return None


class VoicePipeline:
    """Coordinates STT, Kokoro TTS playback, 60 Hz PCM callbacks, ducking, and barge-in."""

    def __init__(
        self,
        bus: AIBus,
        config: AIConfig | None = None,
        audio_coordinator: AudioCoordinator | None = None,
        router: PipeWireDiscordRouter | None = None,
        vad: SileroVadDetector | None = None,
        stt: BilingualWhisperSTT | None = None,
        tts: BilingualKokoroTTS | None = None,
        qwen_tts: Any | None = None,
        audio_sink: AudioSink | Callable[[np.ndarray], Awaitable[None] | None] | None = None,
        pcm_frame_callback: PcmFrameCallback | None = None,
        capture_source: str | None = DEFAULT_CAPTURE_SOURCE,
        duck_release_tail_ms: float = 350.0,
        chunk_interval_s: float = TTS_CHUNK_SAMPLES / SAMPLE_RATE_TTS,
        enable_live_mic: bool | None = None,
    ) -> None:
        self._bus = bus
        self._config = config or AIConfig()
        self._audio_coordinator = audio_coordinator
        validate_capture_source(capture_source)
        self._capture_source = capture_source

        self._router = router or PipeWireDiscordRouter(capture_source=capture_source)
        validate_capture_source(self._router.capture_source)

        models_dir = Path(self._config.models_dir).expanduser()
        vad_model_path = models_dir / "silero_vad.onnx"
        kokoro_model_path = models_dir / "kokoro-v1.0.int8.onnx"
        if not kokoro_model_path.exists():
            kokoro_model_path = models_dir / "kokoro-v1.0.onnx"
        kokoro_voices_path = models_dir / "voices-v1.0.bin"

        self._vad = vad or SileroVadDetector(
            model_path=vad_model_path if vad_model_path.exists() else None,
            bus=bus,
        )
        # Dedicated VAD for Discord VC capture (bus=None so friends talking do not barge-in;
        # 1.15s silence pause waits for a natural break instead of cutting in mid-breath)
        self._discord_vad = SileroVadDetector(
            model_path=vad_model_path if vad_model_path.exists() else None,
            bus=None,
            threshold=0.60,
            min_silence_duration_ms=1150,
            rms_threshold=0.035,
        )
        self._stt = stt or BilingualWhisperSTT(bus=bus)
        self._tts = tts or BilingualKokoroTTS(
            model_path=kokoro_model_path if kokoro_model_path.exists() else None,
            voices_path=kokoro_voices_path if kokoro_voices_path.exists() else None,
            speed=self._config.voice_speed,
            voice_en=self._config.voice_en,
            voice_fr=self._config.voice_fr,
        )
        self._qwen_tts: Any | None = qwen_tts
        self._qwen_boot_task: asyncio.Task[Any] | None = None

        if audio_sink is None:
            self._audio_sink: AudioSink = NullAudioSink()
        elif isinstance(audio_sink, AudioSink):
            self._audio_sink = audio_sink
        else:
            self._audio_sink = _CallbackAudioSink(audio_sink)

        self._pcm_frame_callback: PcmFrameCallback | None = pcm_frame_callback
        self._duck_release_tail_ms = float(duck_release_tail_ms)
        self._chunk_interval_s = float(chunk_interval_s)

        mode = self._config.voice_mode if self._config.voice_mode in ("ptt", "vad") else "ptt"
        self._voice_mode: str = mode
        self._ptt_active: bool = False
        self._ptt_frames: list[np.ndarray] = []

        if enable_live_mic is None:
            self._enable_live_mic: bool = os.environ.get("QT_QPA_PLATFORM", "").lower() != "offscreen"
        else:
            self._enable_live_mic = bool(enable_live_mic)
        self._mic_active: bool = False
        self._mic_state: str = "off"
        self._mic_level: float = 0.0
        self._mic_error: str = ""
        self._last_level_emit_ts: float = 0.0
        self._mic_stream: Any | None = None
        self._mic_queue: asyncio.Queue[np.ndarray] | None = None
        self._mic_loop: asyncio.AbstractEventLoop | None = None
        self._mic_task: asyncio.Task[None] | None = None
        self._stt_lock: asyncio.Lock = asyncio.Lock()
        self._stt_warmup_task: asyncio.Task[Any] | None = None
        self._pending_transcribe_tasks: set[asyncio.Task[Any]] = set()
        self._preferred_input_device: str = ""
        self._discord_vc_listen: bool = False
        self._discord_vc_node: str = ""
        self._discord_vc_proc: asyncio.subprocess.Process | None = None
        self._discord_vc_task: asyncio.Task[None] | None = None
        self._discord_vc_last_speech_ts: float = 0.0
        self._last_tts_end_ts: float = 0.0

        self._clause_queue: deque[tuple[int, TtsSpeakClauseEvent]] = deque()
        self._queue_wakeup: asyncio.Event = asyncio.Event()
        self._interrupt_event: asyncio.Event = asyncio.Event()
        self._barge_in_epoch: int = 0
        self._is_speaking: bool = False
        self._is_ducked: bool = False
        self._playback_task: asyncio.Task[None] | None = None
        self._tail_release_task: asyncio.Task[None] | None = None
        self._idle_event: asyncio.Event = asyncio.Event()
        self._idle_event.set()
        self._stopped: bool = False
        self._unsubs: list[Callable[[], None]] = []

        self._subscribe_bus()

    @property
    def voice_mode(self) -> str:
        """Current mic activation mode: ``'ptt'`` or ``'vad'``."""
        return self._voice_mode

    @property
    def discord_broadcast(self) -> bool:
        """Whether AI voice is currently bridged to ``smart_ai_virtual_mic``."""
        return self._router.enabled

    @property
    def discord_vc_listen(self) -> bool:
        """Whether isolated Discord VC call capture (dev listen-and-reply) is active."""
        return self._discord_vc_listen

    @property
    def discord_vc_node(self) -> str:
        """PipeWire playback node currently captured for Discord VC listening, if any."""
        return self._discord_vc_node

    @property
    def discord_vc_last_speech_ts(self) -> float:
        """Monotonic timestamp of the most recent active speech frame detected in Discord VC."""
        return self._discord_vc_last_speech_ts

    def is_discord_vc_speaking(self) -> bool:
        """True while someone in Discord VC is actively speaking right now."""
        return bool(self._discord_vad.is_speaking)

    def discord_vc_quiet_seconds(self) -> float:
        """Seconds of continuous silence since the last speech frame in Discord VC."""
        if self._discord_vad.is_speaking:
            return 0.0
        if self._discord_vc_last_speech_ts <= 0.0:
            return float("inf")
        return max(0.0, time.monotonic() - self._discord_vc_last_speech_ts)

    async def wait_for_discord_vc_opening(
        self,
        *,
        min_quiet_s: float = 1.35,
        max_wait_s: float = 2.6,
        yield_on_new_speech: bool = True,
        baseline_speech_ts: float | None = None,
    ) -> bool:
        """Wait for a natural conversational gap in Discord VC before speaking.

        - If ``yield_on_new_speech`` is True (unprompted chime-ins) and someone starts talking
          again while the AI was thinking or waiting, immediately returns ``False`` to yield
          the floor politely instead of interrupting.
        - Returns ``False`` immediately if Discord VC listening was turned off in the meantime.
        """
        if not self._discord_vc_listen or self._stopped:
            return False
        ref_ts = (
            self._discord_vc_last_speech_ts
            if baseline_speech_ts is None
            else float(baseline_speech_ts)
        )
        deadline = time.monotonic() + max(0.0, float(max_wait_s))
        while True:
            if not self._discord_vc_listen or self._stopped:
                return False
            if yield_on_new_speech and (
                self._discord_vad.is_speaking or self._discord_vc_last_speech_ts > ref_ts + 0.05
            ):
                return False
            if not self._discord_vad.is_speaking and self.discord_vc_quiet_seconds() >= min_quiet_s:
                return True
            remaining = deadline - time.monotonic()
            if remaining <= 0.0:
                return False
            await asyncio.sleep(min(0.10, remaining))

    @property
    def is_speaking(self) -> bool:
        """True while TTS PCM frames are actively streaming."""
        return self._is_speaking

    @property
    def is_ptt_active(self) -> bool:
        """True while Push-to-Talk key is held down."""
        return self._ptt_active

    @property
    def is_mic_active(self) -> bool:
        """True while live physical microphone capture is open."""
        return self._mic_active

    @property
    def mic_state(self) -> str:
        """Current live STT visual state: off, loading, listening, hearing, transcribing, error."""
        return self._mic_state

    @property
    def queued_clauses(self) -> int:
        """Number of TTS clauses currently waiting in the playback queue."""
        return len(self._clause_queue)

    def _subscribe_bus(self) -> None:
        if self._unsubs:
            return
        self._unsubs.append(self._bus.subscribe(TtsSpeakClauseEvent, self._on_tts_clause))
        self._unsubs.append(self._bus.subscribe(VadSpeechStartEvent, self._on_vad_speech_start))

    def configure_tts(
        self,
        *,
        voice_en: str | None = None,
        voice_fr: str | None = None,
        speed: float | None = None,
    ) -> None:
        """Apply updated voice selection and speed to the active TTS engine."""
        self._tts.configure(voice_en=voice_en, voice_fr=voice_fr, speed=speed)

    def set_pcm_frame_callback(self, callback: PcmFrameCallback | None) -> None:
        """Register or replace the 60 Hz PCM frame callback (e.g. ``avatar_bridge.py``)."""
        self._pcm_frame_callback = callback

    async def start(self) -> None:
        """Activate bus subscriptions and start the background TTS playback worker."""
        self._stopped = False
        self._subscribe_bus()
        self._ensure_playback_task()
        if (
            self._qwen_tts is not None
            and getattr(self._config, "tts_backend", "qwen3_tts") == "qwen3_tts"
            and not getattr(self._qwen_tts, "gaming_paused", False)
            and callable(getattr(self._qwen_tts, "can_launch", None))
            and self._qwen_tts.can_launch()
        ):
            self._qwen_boot_task = asyncio.create_task(
                self._qwen_tts.start(), name="qwen3_tts_boot"
            )

    async def stop(self) -> None:
        """Unsubscribe from ``AIBus``, abort active playback, and release audio ducking."""
        self._stopped = True
        await self.set_discord_vc_listen(False)
        await self.set_mic_active(False)
        for task in list(self._pending_transcribe_tasks):
            if not task.done():
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
        self._pending_transcribe_tasks.clear()
        if self._stt_warmup_task is not None and not self._stt_warmup_task.done():
            self._stt_warmup_task.cancel()
            try:
                await self._stt_warmup_task
            except asyncio.CancelledError:
                pass
            self._stt_warmup_task = None
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()

        if self._qwen_boot_task is not None and not self._qwen_boot_task.done():
            self._qwen_boot_task.cancel()
            try:
                await self._qwen_boot_task
            except asyncio.CancelledError:
                pass
            self._qwen_boot_task = None

        self._barge_in_epoch += 1
        self._clause_queue.clear()
        self._interrupt_event.set()
        self._queue_wakeup.set()

        if self._tail_release_task is not None and not self._tail_release_task.done():
            self._tail_release_task.cancel()
            try:
                await self._tail_release_task
            except asyncio.CancelledError:
                pass
            self._tail_release_task = None

        if self._playback_task is not None and not self._playback_task.done():
            self._playback_task.cancel()
            try:
                await self._playback_task
            except asyncio.CancelledError:
                pass
            self._playback_task = None

        if self._qwen_tts is not None and callable(getattr(self._qwen_tts, "stop", None)):
            try:
                await self._qwen_tts.stop(close_session=True)
            except Exception:
                logger.debug("Error stopping Qwen3-TTS engine", exc_info=True)

        self._is_speaking = False
        await self._release_duck_now()
        close_fn = getattr(self._audio_sink, "close", None)
        if callable(close_fn):
            res = close_fn()
            if inspect.isawaitable(res):
                await res
        self._idle_event.set()

    def _ensure_playback_task(self) -> None:
        if self._stopped:
            return
        if self._playback_task is None or self._playback_task.done():
            self._playback_task = asyncio.create_task(
                self._playback_loop(), name="voice_pipeline_playback"
            )

    async def _publish_telemetry(self) -> None:
        await self._bus.publish(
            TelemetryUpdateEvent(
                source="voice_pipeline",
                mic_mode=self._voice_mode,
                discord_broadcast=self._router.enabled,
                extra={
                    "mic_active": self._mic_active,
                    "mic_state": self._mic_state,
                    "mic_level": round(self._mic_level, 3),
                    "mic_error": self._mic_error,
                    "discord_vc_listen": self._discord_vc_listen,
                    "discord_vc_node": self._discord_vc_node,
                },
            )
        )

    async def set_voice_mode(self, mode: str) -> None:
        """Switch between ``'ptt'`` and ``'vad'`` modes and emit ``TelemetryUpdateEvent``."""
        normalized = mode.strip().lower()
        if normalized not in ("ptt", "vad"):
            raise ValueError(f"Invalid voice_mode {mode!r}; expected 'ptt' or 'vad'")
        if normalized != self._voice_mode:
            self._voice_mode = normalized
            self._ptt_active = False
            self._ptt_frames.clear()
            self._vad.reset()
        await self._publish_telemetry()

    async def set_discord_broadcast(self, enabled: bool) -> bool:
        """Toggle PipeWire Discord routing and emit ``TelemetryUpdateEvent``."""
        result = self._router.set_discord_broadcast(enabled)
        if not result and self._discord_vc_listen:
            await self.set_discord_vc_listen(False)
        else:
            await self._publish_telemetry()
        return result

    async def _stop_discord_vc_proc(self) -> None:
        proc = self._discord_vc_proc
        self._discord_vc_proc = None
        if proc is not None and proc.returncode is None:
            try:
                proc.terminate()
                try:
                    await asyncio.wait_for(proc.wait(), timeout=1.5)
                except asyncio.TimeoutError:
                    proc.kill()
                    await proc.wait()
            except Exception:
                logger.debug("Error stopping Discord VC pw-record process", exc_info=True)

    async def feed_discord_vc_frame(self, frame: np.ndarray) -> UserInputEvent | None:
        """Feed one 16 kHz mono Discord call frame through echo-guarded VAD -> Whisper STT."""
        if not self._discord_vc_listen or self._stopped:
            return None
        # Echo guard: ignore Discord VC audio while AI is speaking + 700ms post-speech tail
        if self._is_speaking or (time.monotonic() - self._last_tts_end_ts) < 0.70:
            if self._discord_vad.is_speaking:
                self._discord_vad.reset()
            return None

        arr = _normalize_mono_f32(frame)
        utterance = await self._discord_vad.process_frame(arr)
        if self._discord_vad.is_speaking:
            self._discord_vc_last_speech_ts = time.monotonic()
        max_vc_frames = int(15.0 * SAMPLE_RATE_STT / VAD_FRAME_SAMPLES)
        if utterance is None and len(self._discord_vad._speech_frames) >= max_vc_frames:
            utterance = self._discord_vad.flush()

        if utterance is not None and utterance.size >= int(0.75 * SAMPLE_RATE_STT):
            rms = float(np.sqrt(np.mean(np.square(utterance))))
            if rms >= 0.006:
                return await self._run_transcribe_utterance(utterance, source="discord_vc")
        return None

    async def _discord_vc_capture_loop(self) -> None:
        """Capture isolated Discord/Vesktop call audio via ``pw-record`` (zero mic/TTS bleed)."""
        frame_bytes = VAD_FRAME_SAMPLES * 4  # 512 float32 samples
        warned_missing = False
        try:
            while self._discord_vc_listen and not self._stopped:
                node = await asyncio.to_thread(find_discord_playback_node)
                if not node:
                    if self._discord_vc_node:
                        self._discord_vc_node = ""
                        await self._publish_telemetry()
                    if not warned_missing:
                        logger.info(
                            "Discord VC Listener waiting for an active Discord/Vesktop playback stream..."
                        )
                        warned_missing = True
                    await asyncio.sleep(3.0)
                    continue

                warned_missing = False
                if node != self._discord_vc_node:
                    self._discord_vc_node = node
                    await self._publish_telemetry()

                if not shutil.which("pw-record"):
                    logger.warning("pw-record unavailable; cannot capture Discord VC stream")
                    await asyncio.sleep(5.0)
                    continue

                cmd = [
                    "pw-record",
                    "--target",
                    node,
                    "--rate",
                    str(SAMPLE_RATE_STT),
                    "--channels",
                    "1",
                    "--format",
                    "f32",
                    "--raw",
                    "--latency",
                    "64ms",
                    "-P",
                    f'{{ node.name = "{DISCORD_LISTENER_NODE_NAME}" }}',
                    "-",
                ]
                try:
                    proc = await asyncio.create_subprocess_exec(
                        *cmd,
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.DEVNULL,
                    )
                    self._discord_vc_proc = proc
                    logger.info("Discord VC Listener attached to PipeWire node %r", node)
                    assert proc.stdout is not None
                    while self._discord_vc_listen and not self._stopped:
                        raw = await proc.stdout.readexactly(frame_bytes)
                        frame = np.frombuffer(raw, dtype=np.float32).copy()
                        if self._is_speaking or (time.monotonic() - self._last_tts_end_ts) < 0.70:
                            if self._discord_vad.is_speaking:
                                self._discord_vad.reset()
                            continue
                        utterance = await self._discord_vad.process_frame(frame)
                        if self._discord_vad.is_speaking:
                            self._discord_vc_last_speech_ts = time.monotonic()
                        max_vc_frames = int(15.0 * SAMPLE_RATE_STT / VAD_FRAME_SAMPLES)
                        if utterance is None and len(self._discord_vad._speech_frames) >= max_vc_frames:
                            utterance = self._discord_vad.flush()
                        if utterance is not None and utterance.size >= int(0.75 * SAMPLE_RATE_STT):
                            rms = float(np.sqrt(np.mean(np.square(utterance))))
                            if rms >= 0.006:
                                self._spawn_transcription(utterance, source="discord_vc")
                except asyncio.IncompleteReadError:
                    logger.debug("Discord VC pw-record stream ended for %r; will re-discover", node)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    logger.warning("Discord VC capture loop error", exc_info=True)
                finally:
                    await self._stop_discord_vc_proc()
                    self._discord_vad.reset()

                if self._discord_vc_listen and not self._stopped:
                    await asyncio.sleep(2.0)
        except asyncio.CancelledError:
            await self._stop_discord_vc_proc()
            raise

    async def set_discord_vc_listen(self, enabled: bool) -> bool:
        """Enable or disable isolated Discord VC call listening (requires Discord Mic ON)."""
        target = bool(enabled) and not self._stopped and self._router.enabled
        if not target:
            self._discord_vc_listen = False
            self._discord_vc_node = ""
            await self._stop_discord_vc_proc()
            if self._discord_vc_task is not None and not self._discord_vc_task.done():
                self._discord_vc_task.cancel()
                try:
                    await self._discord_vc_task
                except asyncio.CancelledError:
                    pass
            self._discord_vc_task = None
            self._discord_vad.reset()
            if not self._stopped:
                await self._publish_telemetry()
            return False

        if self._discord_vc_listen and (
            self._discord_vc_task is not None and not self._discord_vc_task.done()
        ):
            return True

        self._discord_vc_listen = True
        self._discord_vad.reset()
        if not self._stt.is_loaded and not self._stt.using_fallback:
            if self._stt_warmup_task is None or self._stt_warmup_task.done():
                self._stt_warmup_task = asyncio.create_task(
                    self._warmup_stt(), name="voice_pipeline_stt_warmup"
                )
        if self._enable_live_mic:
            self._discord_vc_task = asyncio.create_task(
                self._discord_vc_capture_loop(), name="voice_pipeline_discord_vc_listen"
            )
        await self._publish_telemetry()
        return True

    def _enqueue_mic_frame(self, frame: np.ndarray) -> None:
        q = self._mic_queue
        if q is None or not self._mic_active:
            return
        if q.full():
            try:
                q.get_nowait()
            except asyncio.QueueEmpty:
                pass
        try:
            q.put_nowait(frame)
        except asyncio.QueueFull:
            pass

    def _mic_audio_callback(
        self,
        indata: np.ndarray,
        _frames: int,
        _time_info: Any,
        _status: Any,
    ) -> None:
        if not self._mic_active:
            return
        loop = self._mic_loop
        if loop is None or loop.is_closed():
            return
        chunk = np.asarray(indata[:, 0] if indata.ndim > 1 else indata, dtype=np.float32).copy()
        try:
            loop.call_soon_threadsafe(self._enqueue_mic_frame, chunk)
        except RuntimeError:
            pass

    def _close_mic_stream_sync(self) -> None:
        stream = self._mic_stream
        self._mic_stream = None
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception:
                logger.debug("Error closing microphone InputStream", exc_info=True)

    async def _warmup_stt(self) -> None:
        """Pre-load Whisper off the event loop right when the mic turns on."""
        try:
            await asyncio.to_thread(self._stt.warmup)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.warning("Whisper STT warmup failed", exc_info=True)
        finally:
            if not self._stopped and self._mic_state == "loading":
                if self._pending_transcribe_tasks:
                    self._mic_state = "transcribing"
                elif self._mic_active:
                    self._mic_state = "hearing" if self._vad.is_speaking else "listening"
                else:
                    self._mic_state = "off"
                await self._publish_telemetry()

    async def _run_transcribe_utterance(
        self, utterance: np.ndarray, *, source: str = "voice"
    ) -> UserInputEvent | None:
        """Serialize Whisper STT decoding and keep UI feedback live across mic toggles."""
        async with self._stt_lock:
            prev_state = self._mic_state
            if source == "voice":
                self._mic_state = "transcribing"
                self._mic_level = 0.0
                await self._publish_telemetry()
            try:
                return await self._stt.transcribe_and_publish(utterance, source=source)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.warning("STT transcription failed (source=%s)", source, exc_info=True)
                return None
            finally:
                if not self._stopped and source == "voice":
                    if self._mic_active:
                        self._mic_state = "hearing" if self._vad.is_speaking else "listening"
                    else:
                        self._mic_state = "off"
                    await self._publish_telemetry()
                elif not self._stopped and prev_state != self._mic_state:
                    await self._publish_telemetry()

    def _spawn_transcription(
        self, utterance: np.ndarray, *, source: str = "voice"
    ) -> asyncio.Task[UserInputEvent | None]:
        task: asyncio.Task[UserInputEvent | None] = asyncio.create_task(
            self._run_transcribe_utterance(utterance, source=source),
            name=f"voice_pipeline_stt_{source}",
        )
        self._pending_transcribe_tasks.add(task)
        task.add_done_callback(self._pending_transcribe_tasks.discard)
        return task

    async def _mic_consumer_loop(self) -> None:
        q = self._mic_queue
        if q is None:
            return
        # Cap continuous speech segment to 20 s so steady ambient noise cannot grow unbounded
        max_speech_frames = int(20.0 * SAMPLE_RATE_STT / VAD_FRAME_SAMPLES)
        try:
            while self._mic_active and not self._stopped:
                frame = await q.get()
                if not self._mic_active or self._stopped:
                    break

                frame_rms = float(np.sqrt(np.mean(np.square(frame)))) if frame.size > 0 else 0.0
                level = min(1.0, (frame_rms / 0.12) ** 0.65) if frame_rms > 0.0015 else 0.0

                if self._voice_mode == "ptt":
                    if self._ptt_active and frame.size > 0:
                        self._ptt_frames.append(frame)
                    continue

                was_speaking = self._vad.is_speaking
                utterance = await self._vad.process_frame(frame)
                if utterance is None and len(self._vad._speech_frames) >= max_speech_frames:
                    utterance = self._vad.flush()
                now_speaking = self._vad.is_speaking

                transcribing = bool(self._pending_transcribe_tasks)
                if not transcribing and self._mic_state != "loading":
                    now_ts = time.monotonic()
                    state_changed = False
                    if now_speaking and self._mic_state != "hearing":
                        self._mic_state = "hearing"
                        state_changed = True
                    elif not now_speaking and was_speaking and utterance is None and self._mic_state == "hearing":
                        self._mic_state = "listening"
                        state_changed = True

                    if state_changed or (
                        (now_ts - self._last_level_emit_ts) >= 0.10
                        and abs(level - self._mic_level) >= 0.035
                    ):
                        self._mic_level = level
                        self._last_level_emit_ts = now_ts
                        await self._publish_telemetry()

                if utterance is not None and utterance.size >= int(0.22 * SAMPLE_RATE_STT):
                    # Ignore near-silent click bursts while keeping soft-spoken voices
                    rms = float(np.sqrt(np.mean(np.square(utterance))))
                    if rms >= 0.003:
                        self._spawn_transcription(utterance)
        except asyncio.CancelledError:
            raise

    def _resolve_sounddevice_input(self, sd_module: Any) -> int | None:
        """Resolve preferred physical microphone name to a sounddevice index, or None for default."""
        pref = self._preferred_input_device.strip().lower()
        if not pref:
            return None
        try:
            devices = sd_module.query_devices()
        except Exception:
            return None
        for idx, dev in enumerate(devices):
            try:
                max_in = int(dev.get("max_input_channels", 0))
                name = str(dev.get("name", "")).strip()
            except Exception:
                continue
            if max_in <= 0 or not name:
                continue
            low = name.lower()
            if any(pat in low for pat in FORBIDDEN_CAPTURE_PATTERNS):
                continue
            if pref in low or low in pref:
                return idx
        return None

    async def set_input_device(self, device_name: str) -> None:
        """Update preferred microphone input device and reopen active capture stream if open."""
        clean = str(device_name or "").strip()
        if clean:
            validate_capture_source(clean)
        if clean == self._preferred_input_device:
            return
        self._preferred_input_device = clean
        if self._mic_active and self._enable_live_mic:
            await self.set_mic_active(False)
            await self.set_mic_active(True)

    async def set_mic_active(self, active: bool) -> bool:
        """Open or close the physical 16 kHz PipeWire microphone InputStream cleanly."""
        target = bool(active) and not self._stopped
        if not target:
            self._mic_active = False
            self._mic_level = 0.0
            self._close_mic_stream_sync()
            if self._mic_task is not None and not self._mic_task.done():
                self._mic_task.cancel()
                try:
                    await self._mic_task
                except asyncio.CancelledError:
                    pass
            self._mic_task = None
            self._mic_queue = None

            # Flush any spoken utterance buffered right before the user clicked mic OFF
            buffered = self._vad.flush() if not self._stopped else None
            if (
                buffered is not None
                and buffered.size >= int(0.22 * SAMPLE_RATE_STT)
                and float(np.sqrt(np.mean(np.square(buffered)))) >= 0.003
            ):
                self._mic_state = "transcribing"
                self._spawn_transcription(buffered)
            elif self._pending_transcribe_tasks and not self._stopped:
                self._mic_state = "transcribing"
            else:
                self._mic_state = "off"
            if not self._stopped:
                await self._publish_telemetry()
            return False

        if self._mic_active and self._mic_stream is not None:
            return True

        if not self._enable_live_mic:
            self._mic_active = True
            self._mic_state = "listening"
            self._mic_error = ""
            await self._publish_telemetry()
            return True

        validate_capture_source(self._capture_source)
        try:
            import sounddevice as sd  # type: ignore[import-not-found]
        except ImportError:
            logger.warning("sounddevice unavailable; cannot open live microphone for STT")
            self._mic_state = "error"
            self._mic_error = "sounddevice unavailable"
            await self._publish_telemetry()
            return False

        loop = asyncio.get_running_loop()
        self._mic_loop = loop
        self._mic_queue = asyncio.Queue(maxsize=64)
        self._mic_active = True
        self._mic_error = ""
        self._mic_level = 0.0
        self._last_level_emit_ts = 0.0
        self._vad.reset()

        base_kwargs: dict[str, Any] = {
            "samplerate": SAMPLE_RATE_STT,
            "channels": 1,
            "dtype": "float32",
            "blocksize": VAD_FRAME_SAMPLES,
            "latency": "high",
            "callback": self._mic_audio_callback,
        }
        device_idx = self._resolve_sounddevice_input(sd)
        failed_direct = getattr(self, "_failed_direct_input_devices", None)
        if failed_direct is None:
            failed_direct = set()
            self._failed_direct_input_devices = failed_direct
        if device_idx in failed_direct:
            device_idx = None
        stream: Any | None = None
        last_exc: Exception | None = None
        candidates: list[int | None] = [device_idx, None] if device_idx is not None else [None]
        for cand in candidates:
            kwargs = dict(base_kwargs)
            if cand is not None:
                kwargs["device"] = cand
            try:
                stream = sd.InputStream(**kwargs)
                stream.start()
                break
            except Exception as exc:
                last_exc = exc
                if stream is not None:
                    try:
                        stream.close()
                    except Exception:
                        pass
                    stream = None
                if cand is not None:
                    failed_direct.add(cand)
                    logger.info(
                        "Direct sounddevice input index %s failed for 16 kHz STT (%s); caching fallback to PipeWire default",
                        cand,
                        exc,
                    )

        if stream is None:
            self._mic_active = False
            self._mic_queue = None
            self._mic_state = "error"
            self._mic_error = str(last_exc or "Microphone unavailable")
            logger.warning("Failed opening 16 kHz microphone InputStream for STT", exc_info=last_exc)
            await self._publish_telemetry()
            return False

        self._mic_stream = stream
        self._mic_task = asyncio.create_task(
            self._mic_consumer_loop(), name="voice_pipeline_mic_capture"
        )
        if not self._stt.is_loaded and not self._stt.using_fallback:
            self._mic_state = "loading"
            if self._stt_warmup_task is None or self._stt_warmup_task.done():
                self._stt_warmup_task = asyncio.create_task(
                    self._warmup_stt(), name="voice_pipeline_stt_warmup"
                )
        else:
            self._mic_state = "listening"
        await self._publish_telemetry()
        logger.info("Live 16 kHz microphone STT capture started (mode=%s)", self._voice_mode)
        return True

    async def ptt_press(self) -> None:
        """Start Push-to-Talk capture and immediately emit ``VadSpeechStartEvent``."""
        self._ptt_active = True
        self._ptt_frames.clear()
        if self._enable_live_mic and not self._mic_active:
            await self.set_mic_active(True)
        await self._bus.publish(VadSpeechStartEvent())

    async def ptt_release(self) -> UserInputEvent | None:
        """Stop Push-to-Talk capture and transcribe buffered audio to ``UserInputEvent``."""
        self._ptt_active = False
        if self._enable_live_mic and self._voice_mode == "ptt" and self._mic_active:
            await self.set_mic_active(False)
        if not self._ptt_frames:
            return None
        audio = np.concatenate(self._ptt_frames).astype(np.float32, copy=False)
        self._ptt_frames.clear()
        return await self._stt.transcribe_and_publish(audio)

    async def feed_mic_frame(self, frame: np.ndarray) -> UserInputEvent | None:
        """Feed a 16 kHz mono frame from the physical mic according to ``voice_mode``."""
        arr = _normalize_mono_f32(frame)
        if self._voice_mode == "ptt":
            if self._ptt_active and arr.size > 0:
                self._ptt_frames.append(arr)
            return None

        utterance = await self._vad.process_frame(arr)
        if utterance is None:
            return None
        return await self._stt.transcribe_and_publish(utterance)

    async def wait_until_idle(
        self, timeout: float | None = None, include_duck_release: bool = True
    ) -> None:
        """Await completion of queued TTS playback (and optionally the duck release tail)."""
        await asyncio.wait_for(self._idle_event.wait(), timeout=timeout)
        if include_duck_release and self._tail_release_task is not None:
            await asyncio.wait_for(asyncio.shield(self._tail_release_task), timeout=timeout)

    async def _emit_pcm_frame(self, chunk: np.ndarray, is_speaking: bool) -> None:
        if self._pcm_frame_callback is None:
            return
        res = self._pcm_frame_callback(chunk, is_speaking)
        if inspect.isawaitable(res):
            await res

    async def _write_audio_sink(self, chunk: np.ndarray) -> None:
        res = self._audio_sink.write(chunk)
        if inspect.isawaitable(res):
            await res

    async def _flush_audio_sink(self) -> None:
        res = self._audio_sink.flush()
        if inspect.isawaitable(res):
            await res

    async def _acquire_duck(self) -> None:
        if self._tail_release_task is not None and not self._tail_release_task.done():
            self._tail_release_task.cancel()
            try:
                await self._tail_release_task
            except asyncio.CancelledError:
                pass
            self._tail_release_task = None

        if self._audio_coordinator is not None and not self._is_ducked:
            self._is_ducked = True
            await self._audio_coordinator.request_duck(
                "ai_tts", target_gain=0.30, fade_ms=180
            )

    async def _release_duck_now(self) -> None:
        if self._audio_coordinator is not None and self._is_ducked:
            self._is_ducked = False
            await self._audio_coordinator.release_duck("ai_tts")

    def _schedule_duck_release_tail(self) -> None:
        if self._audio_coordinator is None or not self._is_ducked:
            return
        if self._tail_release_task is not None and not self._tail_release_task.done():
            self._tail_release_task.cancel()
        self._tail_release_task = asyncio.create_task(
            self._delayed_duck_release(), name="voice_pipeline_duck_tail"
        )

    async def _delayed_duck_release(self) -> None:
        try:
            delay_s = max(0.0, self._duck_release_tail_ms / 1000.0)
            if delay_s > 0.0:
                await asyncio.sleep(delay_s)
            if not self._is_speaking and not self._clause_queue:
                await self._release_duck_now()
        except asyncio.CancelledError:
            raise

    async def _on_tts_clause(self, event: TtsSpeakClauseEvent) -> None:
        if self._stopped or not event.text.strip():
            return
        self._idle_event.clear()
        self._clause_queue.append((self._barge_in_epoch, event))
        self._ensure_playback_task()
        self._queue_wakeup.set()

    async def _on_vad_speech_start(self, _event: VadSpeechStartEvent) -> None:
        """Immediately abort active TTS playback and flush queued clauses on barge-in."""
        self._barge_in_epoch += 1
        self._clause_queue.clear()
        self._interrupt_event.set()
        self._is_speaking = False

        if self._tail_release_task is not None and not self._tail_release_task.done():
            self._tail_release_task.cancel()
            self._tail_release_task = None

        await self._flush_audio_sink()
        await self._emit_pcm_frame(np.zeros(self._tts.chunk_samples, dtype=np.float32), False)
        await self._release_duck_now()
        self._idle_event.set()

    async def _playback_loop(self) -> None:
        try:
            next_tick: float | None = None
            while not self._stopped:
                if not self._clause_queue:
                    next_tick = None
                    drain_fn = getattr(self._audio_sink, "drain", None)
                    if callable(drain_fn):
                        drain_fn()
                    if self._is_speaking:
                        self._is_speaking = False
                        self._last_tts_end_ts = time.monotonic()
                        await self._emit_pcm_frame(
                            np.zeros(self._tts.chunk_samples, dtype=np.float32), False
                        )
                        self._schedule_duck_release_tail()
                    self._idle_event.set()
                    self._queue_wakeup.clear()
                    if not self._clause_queue and not self._stopped:
                        await self._queue_wakeup.wait()
                    continue

                epoch, event = self._clause_queue.popleft()
                if epoch != self._barge_in_epoch:
                    continue

                self._interrupt_event.clear()

                # Tier 1 (Desktop): Stream real-time custom-cloned voice from local Qwen3-TTS 0.6B
                used_qwen_stream = False
                if (
                    self._qwen_tts is not None
                    and getattr(self._config, "tts_backend", "qwen3_tts") == "qwen3_tts"
                    and not getattr(self._qwen_tts, "gaming_paused", False)
                    and callable(getattr(self._qwen_tts, "can_launch", None))
                    and self._qwen_tts.can_launch()
                ):
                    interrupted = False
                    emitted_any = False
                    try:
                        async for chunk in self._qwen_tts.stream_clause(
                            event.text,
                            lang=event.lang,
                            emote=event.emote,
                            cancel_event=self._interrupt_event,
                            chunk_samples=self._tts.chunk_samples,
                        ):
                            if epoch != self._barge_in_epoch or self._interrupt_event.is_set():
                                interrupted = True
                                break
                            if not emitted_any:
                                await self._acquire_duck()
                                if epoch != self._barge_in_epoch or self._interrupt_event.is_set():
                                    interrupted = True
                                    break
                                self._is_speaking = True
                                emitted_any = True
                                if next_tick is None or (time.monotonic() - next_tick) > max(
                                    0.05, self._chunk_interval_s * 3.0
                                ):
                                    next_tick = time.monotonic()
                            await self._write_audio_sink(chunk)
                            await self._emit_pcm_frame(chunk, True)
                            if self._chunk_interval_s > 0.0:
                                next_tick += self._chunk_interval_s
                                wait_s = next_tick - time.monotonic()
                                if wait_s > 0.0:
                                    try:
                                        await asyncio.wait_for(
                                            self._interrupt_event.wait(), timeout=wait_s
                                        )
                                        interrupted = True
                                        break
                                    except asyncio.TimeoutError:
                                        pass
                                elif self._interrupt_event.is_set():
                                    interrupted = True
                                    break
                        used_qwen_stream = emitted_any or interrupted
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        logger.warning(
                            "Qwen3-TTS synthesis failed for clause; falling back to Kokoro-82M",
                            exc_info=True,
                        )
                        used_qwen_stream = False

                    if interrupted or epoch != self._barge_in_epoch:
                        self._is_speaking = False
                        self._last_tts_end_ts = time.monotonic()
                        next_tick = None
                        continue
                    if used_qwen_stream:
                        continue

                # Tier 2 / Gaming Fallback: Local CPU Kokoro-82M (0 MB VRAM)
                try:
                    pcm = await asyncio.to_thread(
                        self._tts.synthesize, event.text, event.lang, event.emote
                    )
                except TypeError:
                    pcm = await asyncio.to_thread(self._tts.synthesize, event.text, event.lang)
                if epoch != self._barge_in_epoch or self._interrupt_event.is_set():
                    next_tick = None
                    continue

                if pcm.size == 0:
                    continue

                await self._acquire_duck()
                if epoch != self._barge_in_epoch or self._interrupt_event.is_set():
                    next_tick = None
                    continue

                self._is_speaking = True
                interrupted = False
                if next_tick is None or (time.monotonic() - next_tick) > max(0.05, self._chunk_interval_s * 3.0):
                    next_tick = time.monotonic()

                for chunk in self._tts.chunk_pcm(pcm):
                    if epoch != self._barge_in_epoch or self._interrupt_event.is_set():
                        interrupted = True
                        break
                    await self._write_audio_sink(chunk)
                    await self._emit_pcm_frame(chunk, True)

                    if self._chunk_interval_s > 0.0:
                        next_tick += self._chunk_interval_s
                        wait_s = next_tick - time.monotonic()
                        if wait_s > 0.0:
                            try:
                                await asyncio.wait_for(
                                    self._interrupt_event.wait(), timeout=wait_s
                                )
                                interrupted = True
                                break
                            except asyncio.TimeoutError:
                                pass
                        elif self._interrupt_event.is_set():
                            interrupted = True
                            break

                if interrupted or epoch != self._barge_in_epoch:
                    self._is_speaking = False
                    self._last_tts_end_ts = time.monotonic()
                    next_tick = None
        except asyncio.CancelledError:
            self._is_speaking = False
            self._last_tts_end_ts = time.monotonic()
            raise


__all__ = [
    "AudioSink",
    "BilingualKokoroTTS",
    "BilingualWhisperSTT",
    "DEFAULT_BILINGUAL_INITIAL_PROMPT",
    "DEFAULT_CAPTURE_SOURCE",
    "FORBIDDEN_CAPTURE_PATTERNS",
    "NullAudioSink",
    "PipeWireDiscordRouter",
    "SAMPLE_RATE_STT",
    "SAMPLE_RATE_TTS",
    "SUPPORTED_KOKORO_VOICES",
    "SUPPORTED_KOKORO_VOICES_EN",
    "SUPPORTED_KOKORO_VOICES_FR",
    "SileroVadDetector",
    "TTS_CHUNK_SAMPLES",
    "TTS_SINK_NAME",
    "TranscriptionResult",
    "VAD_FRAME_SAMPLES",
    "VIRTUAL_MIC_NAME",
    "VoicePipeline",
    "find_discord_playback_node",
    "validate_capture_source",
]
