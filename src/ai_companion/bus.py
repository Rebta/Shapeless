"""Frozen internal asyncio Event Bus, concurrency primitives, and config for Widget 07."""
from __future__ import annotations

import asyncio
import inspect
import json
import logging
import time
import uuid
from collections import defaultdict
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any, ClassVar, TypeAlias

from core.paths import AppPaths

logger = logging.getLogger(__name__)

VALID_EMOTES: tuple[str, ...] = (
    "joy",
    "confident",
    "laughing",
    "hyped",
    "thinking",
    "curious",
    "confused",
    "unsure",
    "neutral",
    "assured",
    "sadness",
    "ironic",
    "smug",
    "surprised",
    "flabbergasted",
    "anger",
)


def _new_id() -> str:
    """Return a short unique identifier for turns and cloud jobs."""
    return uuid.uuid4().hex


@dataclass(frozen=True, slots=True)
class UserInputEvent:
    """Published by UI or voice pipeline when the user submits text or transcribed speech."""

    topic: ClassVar[str] = "user_input"

    text: str
    lang_hint: str = "mixed"  # "fr" | "en" | "mixed"
    source: str = "text"  # "voice" | "text"
    timestamp: float = field(default_factory=time.time)
    turn_id: str = field(default_factory=_new_id)


@dataclass(frozen=True, slots=True)
class VadSpeechStartEvent:
    """Published immediately on Silero-VAD or PTT speech onset to abort Dream & flush TTS."""

    topic: ClassVar[str] = "vad_speech_start"

    timestamp: float = field(default_factory=time.time)


@dataclass(frozen=True, slots=True)
class LlmTokenChunkEvent:
    """Streaming token delta emitted by the live local LLM engine."""

    topic: ClassVar[str] = "llm_token_chunk"

    delta_text: str
    turn_id: str
    is_final: bool = False


@dataclass(frozen=True, slots=True)
class ToolCallRequestedEvent:
    """Emitted when the local 2-tool cognitive router invokes a cloud Pro tool."""

    topic: ClassVar[str] = "tool_call_requested"

    tool_name: str  # "ask_fast_brain" | "delegate_project"
    args: dict[str, Any]
    turn_id: str
    job_id: str = field(default_factory=_new_id)


@dataclass(frozen=True, slots=True)
class ToolResultReadyEvent:
    """Emitted by agy_bridge when an ask_fast_brain or delegate_project job finishes."""

    topic: ClassVar[str] = "tool_result_ready"

    job_id: str
    tool_name: str
    summary: str
    artifact_md: str = ""
    status: str = "ok"  # "ok" | "error" | "timeout" | "cancelled"
    turn_id: str = ""


@dataclass(frozen=True, slots=True)
class TtsSpeakClauseEvent:
    """Single stripped, language-tagged clause queued for Kokoro-82M synthesis."""

    topic: ClassVar[str] = "tts_speak_clause"

    text: str
    lang: str  # "fr" | "en"
    emote: str = "neutral"
    turn_id: str = ""
    clause_index: int = 0


@dataclass(frozen=True, slots=True)
class AvatarStateEvent:
    """60 Hz Track 2 PNGTuber pose, emotion, and RMS mouth state update."""

    topic: ClassVar[str] = "avatar_state"

    emote: str = "neutral"
    rms: float = 0.0
    mouth_open: str = "closed"  # "closed" | "half" | "open"
    is_speaking: bool = False
    clause_boundary: bool = False


@dataclass(frozen=True, slots=True)
class TelemetryUpdateEvent:
    """Process telemetry update consumed by the W3 Process Telemetry drawer."""

    topic: ClassVar[str] = "telemetry_update"

    source: str
    active_model: str | None = None
    vram_mb: int | None = None
    vram_total_mb: int | None = None
    ram_gb: float | None = None
    dream_state: str | None = None
    pending_turns: int | None = None
    mic_mode: str | None = None
    discord_broadcast: bool | None = None
    cloud_jobs: list[dict[str, Any]] | None = None
    extra: dict[str, Any] = field(default_factory=dict)


AIEvent: TypeAlias = (
    UserInputEvent
    | VadSpeechStartEvent
    | LlmTokenChunkEvent
    | ToolCallRequestedEvent
    | ToolResultReadyEvent
    | TtsSpeakClauseEvent
    | AvatarStateEvent
    | TelemetryUpdateEvent
)

EVENT_TYPES: tuple[type[AIEvent], ...] = (
    UserInputEvent,
    VadSpeechStartEvent,
    LlmTokenChunkEvent,
    ToolCallRequestedEvent,
    ToolResultReadyEvent,
    TtsSpeakClauseEvent,
    AvatarStateEvent,
    TelemetryUpdateEvent,
)

TOPIC_TO_EVENT: dict[str, type[AIEvent]] = {evt.topic: evt for evt in EVENT_TYPES}

EventHandler: TypeAlias = Callable[[Any], Awaitable[None] | None]


def _default_fast_args() -> list[str]:
    return [
        "--model",
        "gemini-4-hydrogen-low",
        "--output-format",
        "text",
        "--disable-slash-commands",
        "-p",
        "{prompt}",
    ]


def _default_project_args() -> list[str]:
    return [
        "--model",
        "gemini-4-neon-medium",
        "--output-format",
        "text",
        "--disable-slash-commands",
        "--add-dir",
        "{workspace}",
        "-p",
        "{prompt}",
    ]


def _default_dream_args() -> list[str]:
    return [
        "--model",
        "gemini-4-hydrogen-low",
        "--output-format",
        "text",
        "--disable-slash-commands",
        "-p",
        "{prompt}",
    ]


@dataclass
class AgyCliConfig:
    """Configurable Antigravity CLI (``agy``) invocation template and limits."""

    binary: str = "agy"
    fast_args: list[str] = field(default_factory=_default_fast_args)
    project_args: list[str] = field(default_factory=_default_project_args)
    dream_args: list[str] = field(default_factory=_default_dream_args)
    fast_timeout_s: float = 45.0
    project_timeout_s: float = 300.0
    dream_timeout_s: float = 60.0
    max_concurrent_projects: int = 2

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> AgyCliConfig:
        """Build an ``AgyCliConfig`` from a mapping, preserving defaults for omitted keys."""
        if not data:
            return cls()
        defaults = cls()
        fast_args = data.get("fast_args")
        project_args = data.get("project_args")
        dream_args = data.get("dream_args")
        return cls(
            binary=str(data.get("binary", defaults.binary)),
            fast_args=[str(x) for x in fast_args] if isinstance(fast_args, list) else defaults.fast_args,
            project_args=(
                [str(x) for x in project_args]
                if isinstance(project_args, list)
                else defaults.project_args
            ),
            dream_args=(
                [str(x) for x in dream_args]
                if isinstance(dream_args, list)
                else defaults.dream_args
            ),
            fast_timeout_s=float(data.get("fast_timeout_s", defaults.fast_timeout_s)),
            project_timeout_s=float(data.get("project_timeout_s", defaults.project_timeout_s)),
            dream_timeout_s=float(data.get("dream_timeout_s", defaults.dream_timeout_s)),
            max_concurrent_projects=int(
                data.get("max_concurrent_projects", defaults.max_concurrent_projects)
            ),
        )


MODEL_FAMILY_PRESETS: dict[str, dict[str, Any]] = {
    "qwen3.5": {
        "gaming": "Qwen3.5-2B-Q4_K_M.gguf",
        "desktop": "Qwen3.5-4B-Q4_K_M.gguf",
        "dream": "Qwen3.5-4B-Q4_K_M.gguf",
        "gaming_tags": ("2b", "1.7b", "1.5b", "e2b", "1b"),
        "desktop_tags": ("4b", "3b", "e4b"),
        "dream_tags": ("14b", "12b", "9b", "4b"),
    },
    "gemma4": {
        "gaming": "gemma-4-E2B-it-Q4_K_M.gguf",
        "desktop": "gemma-4-E4B-it-Q4_K_M.gguf",
        "dream": "gemma-4-12B-it-Q4_K_M.gguf",
        "gaming_tags": ("e2b", "2b", "1.7b", "1.5b", "1b"),
        "desktop_tags": ("e4b", "4b", "3b"),
        "dream_tags": ("12b", "14b"),
    },
    "gemma3": {
        "gaming": "gemma-3-1b-it-Q4_K_M.gguf",
        "desktop": "gemma-3-4b-it-Q4_K_M.gguf",
        "dream": "gemma-3-12b-it-Q4_K_M.gguf",
        "gaming_tags": ("1b", "e2b", "2b", "1.7b", "1.5b"),
        "desktop_tags": ("4b", "e4b", "3b"),
        "dream_tags": ("12b", "14b"),
    },
    "qwen2.5": {
        "gaming": "Qwen2.5-1.5B-Instruct-Q4_K_M.gguf",
        "desktop": "Qwen2.5-3B-Instruct-IQ3_M.gguf",
        "dream": "Qwen2.5-14B-Instruct-Q4_K_M.gguf",
        "gaming_tags": ("1.5b", "1.7b", "2b", "e2b", "1b"),
        "desktop_tags": ("3b", "4b", "e4b"),
        "dream_tags": ("14b", "12b"),
    },
}


def clamp_voice_speed(value: Any, default: float = 1.0) -> float:
    """Clamp Kokoro TTS speaking speed to the safe ``[0.75, 1.35]`` range."""
    try:
        speed = float(value)
    except (TypeError, ValueError):
        speed = default
    if speed != speed:  # NaN guard
        speed = default
    return round(max(0.75, min(1.35, speed)), 3)


def _normalize_model_family(value: Any, default: str = "qwen3.5") -> str:
    raw = str(value or "").strip().lower()
    if raw in ("qwen3.5", "qwen35", "qwen-3.5", "qwen_3_5"):
        return "qwen3.5"
    if raw in ("gemma4", "gemma-4", "gemma_4"):
        return "gemma4"
    if raw in ("gemma3", "gemma-3", "gemma_3"):
        return "gemma3"
    if raw in ("qwen2.5", "qwen", "qwen25"):
        return "qwen2.5"
    if raw == "auto":
        return "auto"
    return default


def _normalize_dream_backend(value: Any, default: str = "cloud") -> str:
    raw = str(value or "").strip().lower()
    if raw in ("cloud", "agy", "remote"):
        return "cloud"
    if raw in ("local", "cpu", "llama"):
        return "local"
    return default


def _normalize_tts_backend(value: Any, default: str = "qwen3_tts") -> str:
    raw = str(value or "").strip().lower()
    if raw in ("qwen3_tts", "qwen3-tts", "qwen_tts", "qwen", "custom"):
        return "qwen3_tts"
    if raw in ("kokoro", "kokoro_onnx", "cpu"):
        return "kokoro"
    return default


@dataclass
class AIConfig:
    """Configuration for Widget 07 loaded from ``~/.config/smart-widgets/config.json``."""

    shm_cache_dir: str = "/dev/shm/smart_ai_cache"
    shm_cap_bytes: int = int(4.5 * 1024**3)
    gaming_model_name: str = "Qwen3.5-2B-Q4_K_M.gguf"
    desktop_model_name: str = "Qwen3.5-4B-Q4_K_M.gguf"
    dream_model_name: str = "Qwen3.5-4B-Q4_K_M.gguf"
    model_family: str = "qwen3.5"  # "qwen3.5" | "gemma4" | "gemma3" | "qwen2.5" | "auto"
    dream_backend: str = "cloud"  # "cloud" (agy) | "local" (CPU llama-server)
    live_ctx_size: int = 16384
    cpu_ctx_size: int = 8192
    desktop_gpu_layers: int = 0  # 0 = auto (partial offload when Qwen3-TTS shares GPU, else 99)
    enabled: bool = True
    ai_tier: str = "strong_hybrid"  # "none" | "light" | "medium_gpu" | "strong_hybrid"
    cloud_offload_enabled: bool = True
    hybrid_gpu_layers: int = 16
    hybrid_cpu_threads: int = 6
    live_port: int = 8081
    dream_port: int = 8082
    tts_port: int = 8084
    tts_backend: str = "qwen3_tts"  # "qwen3_tts" (GPU desktop / Kokoro gaming) | "kokoro"
    qwen_tts_device: str = "CUDA0"
    qwen_tts_talker_model: str = "qwen-talker-0.6b-base-Q4_K_M.gguf"
    qwen_tts_codec_model: str = "qwen-tokenizer-12hz-Q8_0.gguf"
    qwen_tts_voice_dir: str = "~/.local/share/smart-widgets/voices/custom"
    models_dir: str = "~/.local/share/smart-widgets/models"
    vault_path: str = "~/Documents/SmartWidgetVault"
    memory_brain_path: str = "~/.local/share/smart-widgets/memory_brain"
    avatar_pack: str = "starry_neko"
    voice_mode: str = "ptt"  # "ptt" | "vad"
    voice_en: str = "af_heart"
    voice_fr: str = "ff_siwis"
    voice_speed: float = 1.0
    discord_broadcast: bool = False
    discord_vc_listen: bool = False
    agy_cli: AgyCliConfig = field(default_factory=AgyCliConfig)

    @property
    def is_enabled(self) -> bool:
        """True when integrated AI features are active (neither disabled nor tier 'none')."""
        return bool(self.enabled and self.ai_tier != "none")

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> AIConfig:
        """Build ``AIConfig`` from either a full config dict or the ``ai_companion`` section."""
        if not data:
            return cls()
        section: Mapping[str, Any]
        if isinstance(data.get("ai_companion"), Mapping):
            section = data["ai_companion"]
        else:
            section = data

        defaults = cls()
        raw_agy = section.get("agy_cli")
        agy_cfg = AgyCliConfig.from_dict(raw_agy if isinstance(raw_agy, Mapping) else None)

        scalar_converters: dict[str, Callable[[Any], Any]] = {
            "shm_cache_dir": str,
            "shm_cap_bytes": int,
            "gaming_model_name": str,
            "desktop_model_name": str,
            "dream_model_name": str,
            "model_family": _normalize_model_family,
            "dream_backend": _normalize_dream_backend,
            "live_ctx_size": lambda v: max(2048, min(65536, int(v))),
            "cpu_ctx_size": lambda v: max(2048, min(32768, int(v))),
            "desktop_gpu_layers": lambda v: max(0, min(99, int(v))),
            "enabled": bool,
            "ai_tier": lambda v: str(v).strip().lower() if str(v).strip().lower() in ("none", "light", "medium_gpu", "strong_hybrid") else defaults.ai_tier,
            "cloud_offload_enabled": bool,
            "hybrid_gpu_layers": lambda v: max(0, min(99, int(v))),
            "hybrid_cpu_threads": lambda v: max(0, min(32, int(v))),
            "live_port": int,
            "dream_port": int,
            "tts_port": int,
            "tts_backend": _normalize_tts_backend,
            "qwen_tts_device": lambda v: str(v).strip() or defaults.qwen_tts_device,
            "qwen_tts_talker_model": lambda v: str(v).strip() or defaults.qwen_tts_talker_model,
            "qwen_tts_codec_model": lambda v: str(v).strip() or defaults.qwen_tts_codec_model,
            "qwen_tts_voice_dir": lambda v: str(v).strip() or defaults.qwen_tts_voice_dir,
            "models_dir": str,
            "vault_path": str,
            "memory_brain_path": str,
            "avatar_pack": str,
            "voice_mode": lambda v: str(v).strip().lower() if str(v).strip().lower() in ("ptt", "vad") else defaults.voice_mode,
            "voice_en": lambda v: str(v).strip() or defaults.voice_en,
            "voice_fr": lambda v: str(v).strip() or defaults.voice_fr,
            "voice_speed": clamp_voice_speed,
            "discord_broadcast": bool,
            "discord_vc_listen": bool,
        }
        kwargs: dict[str, Any] = {"agy_cli": agy_cfg}
        for f in fields(cls):
            if f.name == "agy_cli":
                continue
            if f.name in section and section[f.name] is not None:
                kwargs[f.name] = scalar_converters[f.name](section[f.name])
            else:
                kwargs[f.name] = getattr(defaults, f.name)

        # Keep legacy ai_tier="none" synced with explicit enabled flag
        if ("enabled" not in section or section.get("enabled") is None) and kwargs.get("ai_tier") == "none":
            kwargs["enabled"] = False
        elif kwargs.get("enabled", True) and kwargs.get("ai_tier") == "none":
            kwargs["ai_tier"] = "light"

        # Support Settings Hub key aliases when native keys are absent
        if "voice_mode" not in section and section.get("voice_input_mode") is not None:
            mode_val = str(section["voice_input_mode"]).strip().lower()
            if mode_val in ("ptt", "vad"):
                kwargs["voice_mode"] = mode_val
        if "discord_broadcast" not in section and section.get("discord_virtual_mic") is not None:
            kwargs["discord_broadcast"] = bool(section["discord_virtual_mic"])
        if not kwargs.get("discord_broadcast", False):
            kwargs["discord_vc_listen"] = False
        if "vault_path" not in section and section.get("obsidian_vault_path") is not None:
            raw_vault = str(section["obsidian_vault_path"]).strip()
            if raw_vault:
                kwargs["vault_path"] = raw_vault

        # Support Settings Hub full model path keys if explicit model names weren't provided
        for path_key, name_key in (
            ("model_1_5b_path", "gaming_model_name"),
            ("model_3b_path", "desktop_model_name"),
            ("model_14b_path", "dream_model_name"),
        ):
            if name_key not in section and section.get(path_key):
                raw_path = str(section[path_key]).strip()
                if raw_path:
                    kwargs[name_key] = Path(raw_path).name

        # If model_family was explicitly requested and no explicit model names/paths were given,
        # apply that family's preset filenames.
        if "model_family" in section and kwargs["model_family"] in MODEL_FAMILY_PRESETS:
            preset = MODEL_FAMILY_PRESETS[kwargs["model_family"]]
            if "gaming_model_name" not in section and "model_1_5b_path" not in section:
                kwargs["gaming_model_name"] = preset["gaming"]
            if "desktop_model_name" not in section and "model_3b_path" not in section:
                kwargs["desktop_model_name"] = preset["desktop"]
            if "dream_model_name" not in section and "model_14b_path" not in section:
                kwargs["dream_model_name"] = preset["dream"]

        return cls(**kwargs)

    @classmethod
    def load(cls, config_path: Path | str | None = None) -> AIConfig:
        """Load ``ai_companion`` config from JSON file, falling back to defaults if absent."""
        path = AppPaths.user_config_file() if config_path is None else Path(config_path).expanduser()
        if not path.exists():
            return cls()
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            logger.warning("Failed to parse %s; using default AIConfig", path, exc_info=True)
            return cls()
        if not isinstance(raw, Mapping):
            logger.warning("Config %s root is not a JSON object; using default AIConfig", path)
            return cls()
        section = raw.get("ai_companion")
        if not isinstance(section, Mapping):
            return cls()
        return cls.from_dict(section)


class AIBus:
    """In-process typed asyncio Event Bus & hardware concurrency coordinator for Widget 07."""

    def __init__(self) -> None:
        self.gpu_model_lock: asyncio.Lock = asyncio.Lock()
        self.dream_abort_event: asyncio.Event = asyncio.Event()
        self._subscribers: dict[str, list[EventHandler]] = defaultdict(list)

    @staticmethod
    def _resolve_topic(event_type_or_topic: type[Any] | str) -> str:
        if isinstance(event_type_or_topic, str):
            if not event_type_or_topic:
                raise ValueError("Topic string must be non-empty")
            return event_type_or_topic
        topic = getattr(event_type_or_topic, "topic", None)
        if isinstance(topic, str) and topic:
            return topic
        raise TypeError(
            f"Expected event dataclass type or topic string, got {event_type_or_topic!r}"
        )

    def subscribe(
        self,
        event_type_or_topic: type[Any] | str,
        handler: EventHandler,
    ) -> Callable[[], None]:
        """Subscribe a sync or async handler by event class, topic string, or ``'*'`` wildcard."""
        topic = self._resolve_topic(event_type_or_topic)
        self._subscribers[topic].append(handler)

        def _unsubscribe() -> None:
            handlers = self._subscribers.get(topic)
            if handlers and handler in handlers:
                handlers.remove(handler)

        return _unsubscribe

    def clear_dream_abort(self) -> None:
        """Clear ``dream_abort_event`` before the Dream Gardener starts a clean idle cycle."""
        self.dream_abort_event.clear()

    async def publish(self, event: Any) -> None:
        """Publish an event with per-subscriber error isolation and automatic Dream preemption."""
        topic = getattr(event, "topic", None)
        if not isinstance(topic, str) or not topic:
            raise TypeError(f"Published event must define a non-empty 'topic' attribute: {event!r}")

        if isinstance(event, (VadSpeechStartEvent, UserInputEvent)):
            self.dream_abort_event.set()

        targets = list(self._subscribers.get(topic, ())) + list(self._subscribers.get("*", ()))
        for handler in targets:
            try:
                result = handler(event)
                if inspect.isawaitable(result):
                    await result
            except Exception:
                logger.exception(
                    "AIBus subscriber %r raised while handling topic '%s'", handler, topic
                )


__all__ = [
    "AIBus",
    "AIConfig",
    "AIEvent",
    "AgyCliConfig",
    "AvatarStateEvent",
    "EVENT_TYPES",
    "LlmTokenChunkEvent",
    "MODEL_FAMILY_PRESETS",
    "TOPIC_TO_EVENT",
    "TelemetryUpdateEvent",
    "ToolCallRequestedEvent",
    "ToolResultReadyEvent",
    "TtsSpeakClauseEvent",
    "UserInputEvent",
    "VALID_EMOTES",
    "VadSpeechStartEvent",
    "clamp_voice_speed",
]

