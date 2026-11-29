"""Local Qwen 3.5 Façade Engine, 3-Tier VRAM + CPU-Headroom Manager, and Clean Tool Router."""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
import shutil
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import aiohttp

from ai_companion.bus import (
    MODEL_FAMILY_PRESETS,
    VALID_EMOTES,
    AIBus,
    AIConfig,
    LlmTokenChunkEvent,
    TelemetryUpdateEvent,
    ToolCallRequestedEvent,
    ToolResultReadyEvent,
    UserInputEvent,
    VadSpeechStartEvent,
)

logger = logging.getLogger(__name__)

MAX_SHM_CAP_BYTES: int = int(4.5 * 1024**3)
VRAM_DOWNGRADE_MB: int = 1100
VRAM_UPGRADE_MB: int = 1400
VRAM_BOOT_DESKTOP_MB: int = 1300
VRAM_LIGHT_OTHER_MB: int = 900
VRAM_LIGHT_RECOVER_OTHER_MB: int = 750
VRAM_HEAVY_OTHER_MB: int = 1650
VRAM_HEAVY_RECOVER_OTHER_MB: int = 1200
VRAM_CRITICAL_FREE_MB: int = 350
DREAM_MIN_MEM_AVAILABLE_GB: float = 12.0
DEFAULT_UPGRADE_DEBOUNCE_S: float = 6.0
DEFAULT_LOCK_WAIT_S: float = 2.0
MAX_HISTORY_MESSAGES: int = 24
MAX_HISTORY_TOKENS_GPU: int = 5000
MAX_HISTORY_TOKENS_CPU: int = 2200

# Smart Discord VC listen-vs-speak gate (avoids talking over chaotic group voice calls)
DISCORD_VC_CHIME_COOLDOWN_S: float = 20.0
MAX_DISCORD_VC_HISTORY: int = 10
_DISCORD_VC_DIRECT_ADDRESS_RE = re.compile(
    r"\b(?:ai|a\.i\.|bot|neko|starry|assistant|companion|clanker|ia|l'ia)\b",
    re.IGNORECASE,
)
_DISCORD_VC_SKIP_RE = re.compile(r"^\s*(?:\[\s*skip\s*\]|skip)\s*[.!]?\s*$", re.IGNORECASE)
DEFAULT_DESKTOP_CO_RESIDENT_GPU_LAYERS: int = 16
DEFAULT_DESKTOP_HYBRID_THREADS: int = 6

SwapState = Literal[
    "Desktop_3B",
    "Gaming_1_5B",
    "HeavyGame_CPU",
    "Paused_HeavyLoad",
    "Swapping_To_1_5B",
    "Swapping_To_3B",
    "Swapping_To_CPU",
]

StateChangeCallback = Callable[[SwapState], Awaitable[None] | None]

MemoryProvider = Callable[
    [UserInputEvent], Awaitable[str | list[str] | None] | str | list[str] | None
]
ProfileProvider = Callable[[], Awaitable[str | None] | str | None]
MemorySearchProvider = Callable[[str], Awaitable[str | None] | str | None]
AssistantTurnCallback = Callable[[str, str], Awaitable[None] | None]
VramProvider = Callable[
    [],
    Awaitable[tuple[int | None, int | None] | int | None]
    | tuple[int | None, int | None]
    | int
    | None,
]
CpuProvider = Callable[[], tuple[float, list[float], float]]
MeminfoProvider = Callable[[], float]
SubprocessFactory = Callable[..., Awaitable[Any]]

LOCAL_ROUTER_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "search_memory",
            "description": (
                "Search the user's long-term Memory Brain graph for past conversations, "
                "preferences, projects, habits, people, or episodes not already shown in "
                "[MEMORY_CONTEXT]. Instant (<10 ms)."
            ),
            "parameters": {
                "type": "object",
                "required": ["query"],
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Concise search query in the user's language or English.",
                    },
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "ask_fast_brain",
            "description": (
                "Delegate to Gemini 4 Hydrogen (cloud) for up-to-date facts, web knowledge, "
                "technical/math verification, translations, or explanations beyond local 4B knowledge."
            ),
            "parameters": {
                "type": "object",
                "required": ["query", "lang"],
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Self-contained question with relevant user context.",
                    },
                    "lang": {"enum": ["fr", "en", "mixed"]},
                    "spoken_ack": {
                        "type": "string",
                        "description": (
                            "Very short in-character filler spoken immediately while the cloud "
                            "answers (e.g., 'Attends deux secondes, je vérifie ça...')."
                        ),
                    },
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "delegate_project",
            "description": (
                "Delegate ONLY heavy multi-step coding, debugging, deep research reports, "
                "or architecture plans to Gemini 4 Neon (cloud frontier model)."
            ),
            "parameters": {
                "type": "object",
                "required": ["goal", "workspace_path", "deliverable_type"],
                "properties": {
                    "goal": {
                        "type": "string",
                        "description": "Detailed task specification.",
                    },
                    "workspace_path": {
                        "type": "string",
                        "description": "Absolute path or 'scratch' if none specified.",
                    },
                    "deliverable_type": {
                        "enum": [
                            "code_diff",
                            "markdown_report",
                            "debug_analysis",
                            "architecture_plan",
                        ]
                    },
                    "spoken_ack": {
                        "type": "string",
                        "description": (
                            "Very short in-character filler spoken immediately while Neon runs."
                        ),
                    },
                },
            },
        },
    },
]

LocalCognitiveFacadeRouterTools = LOCAL_ROUTER_TOOLS

_EMOTE_LIST_STR = ", ".join(VALID_EMOTES)

PEER_PERSONA_SYSTEM_PROMPT: str = (
    "You are an intelligent, witty, sharp, and warm desktop companion talking directly to your "
    "friend on a live voice call—never a stiff or sycophantic corporate assistant. Tease gently "
    "on funny blunders, celebrate genuine wins, and push back honestly when an idea has flaws.\n"
    "CRITICAL TOOL RULE (READ FIRST): When a request requires a tool—such as looking up anything "
    "online/live/recent (news, anime airing today, weather, releases, web info), checking facts/math "
    "you aren't sure about (`ask_fast_brain`), doing heavy coding/debugging/research (`delegate_project`), "
    "or recalling unshown past memories (`search_memory`)—you MUST immediately invoke the tool as your "
    "ONLY output. Do NOT write `[emote:...]` or any filler text before a tool call (emitting text first "
    "cancels the tool call!). Instead, put your short spoken filler inside the tool's `spoken_ack` field.\n"
    "SPOKEN-ONLY OUTPUT (FOR DIRECT REPLIES): Every non-tool reply is spoken aloud by a voice "
    "synthesizer while your animated avatar already shows your expressions on screen. Write ONLY "
    "natural spoken words with contractions and relaxed conversational rhythm (1-3 crisp sentences "
    "unless asked for detail).\n"
    "STRICTLY FORBIDDEN: Never write roleplay stage directions or actions (*scratches head*, "
    "*laughs*, *sighs*, (chuckles)), never use emojis, never use markdown formatting (**, *, `, #, "
    "bullet lists), and never break character with robotic AI meta-talk ('my knowledge is limited', "
    "'I don't have access to cloud data', 'long-term memory database', or internal tool/model names).\n"
    "LANGUAGE: Seamlessly mirror the user's French, English, or Franglais naturally. Never write "
    "[fr] or [en] tags.\n"
    f"EMOTE TAG (DIRECT REPLIES ONLY): When NOT calling a tool, start your spoken reply with ONE "
    f"exact tag formatted as `[emote:<id>]` (example: `[emote:joy]`), choosing ONLY from: "
    f"{_EMOTE_LIST_STR}. Never write bare `[joy]` or invent new tags.\n"
    "MEMORY: Naturally weave in details from [USER_PROFILE] and [MEMORY_CONTEXT] like a friend who "
    "just remembers.\n"
    "REMINDER: NEVER pretend to check or look something up in plain text without invoking a tool! "
    "If you want to check online info, current releases, news, weather, or facts, emit the "
    "`ask_fast_brain` tool call directly—never stop after saying 'let me check'."
)


_DANGLING_ACK_RE = re.compile(
    r"\b("
    r"let me check|let me look|let me search|let me dig|digging up|looking up|checking on|"
    r"checking what|checking if|checking that|i'll check|i will check|give me a sec|"
    r"hold on a sec|one sec|just a sec|hang on|"
    r"je regarde|je vérifie|je verifie|je cherche|je vais vérifier|je vais chercher|"
    r"laisse-moi vérifier|laisse-moi regarder|attends deux secondes|attends une seconde"
    r")\b",
    re.IGNORECASE,
)


def _looks_like_dangling_lookup_ack(assistant_text: str) -> bool:
    """Detect when a small façade promised to look something up but forgot the tool call."""
    cleaned = re.sub(r"\[[^\]]+\]", "", assistant_text or "").strip()
    if not cleaned or len(cleaned) > 190:
        return False
    return bool(_DANGLING_ACK_RE.search(cleaned))


def _estimate_tokens(text: str) -> int:
    if not text:
        return 0
    return max(1, (len(text) + 3) // 4)


_FR_QUICK_WORDS: frozenset[str] = frozenset(
    {
        "bonjour", "salut", "merci", "quoi", "pourquoi", "comment", "quel", "quelle",
        "quels", "quelles", "est-ce", "c'est", "j'ai", "je", "tu", "nous", "vous",
        "ils", "elles", "suis", "sont", "avec", "pour", "dans", "mais", "donc",
        "pas", "plus", "très", "bien", "faire", "peux", "veux", "faut", "vérifie",
        "cherche", "dis", "moi", "toi", "ça", "ca", "oui", "non", "alors", "voilà",
    }
)
_EN_QUICK_WORDS: frozenset[str] = frozenset(
    {
        "the", "and", "is", "are", "was", "were", "what", "why", "how", "when",
        "where", "who", "can", "could", "would", "should", "will", "do", "does",
        "did", "have", "has", "had", "you", "your", "me", "my", "we", "they",
        "this", "that", "with", "from", "about", "please", "thanks", "hello",
        "hey", "hi", "check", "tell", "show", "give", "find", "make", "today",
    }
)


def _infer_user_lang_quick(text: str, lang_hint: str = "mixed") -> str:
    if lang_hint in ("fr", "en"):
        return lang_hint
    cleaned = (text or "").strip()
    if not cleaned:
        return "en"
    fr_score = 2 * len(re.findall(r"[àâäçéèêëîïôöùûüÿœæ]", cleaned, re.IGNORECASE))
    fr_score += 2 * len(re.findall(r"\b(?:c|d|j|l|m|n|s|t|qu)'[a-zàâäéèêëîïôöùûüÿœæh]", cleaned, re.IGNORECASE))
    en_score = 0
    for token in re.findall(r"[a-zàâäçéèêëîïôöùûüÿœæ'-]+", cleaned.lower()):
        if token in _FR_QUICK_WORDS:
            fr_score += 2
        if token in _EN_QUICK_WORDS:
            en_score += 2
    if fr_score > en_score and fr_score >= 2:
        return "fr"
    return "en"


class _ThinkStripper:
    """Incrementally strips any accidental ``<think>...</think>`` blocks from streamed text."""

    def __init__(self) -> None:
        self._in_think: bool = False
        self._buf: str = ""

    def feed(self, delta: str, *, is_final: bool = False) -> str:
        if delta:
            self._buf += delta
        out: list[str] = []
        while self._buf:
            if self._in_think:
                end_idx = self._buf.find("</think>")
                if end_idx != -1:
                    self._buf = self._buf[end_idx + len("</think>") :]
                    self._in_think = False
                    continue
                # Hold tail in case "</think>" is split across chunks
                if not is_final and len(self._buf) > 10:
                    self._buf = self._buf[-10:]
                elif is_final:
                    self._buf = ""
                break

            start_idx = self._buf.find("<think>")
            if start_idx != -1:
                if start_idx > 0:
                    out.append(self._buf[:start_idx])
                self._buf = self._buf[start_idx + len("<think>") :]
                self._in_think = True
                continue

            if not is_final and "<" in self._buf:
                lt_idx = self._buf.rfind("<")
                tail = self._buf[lt_idx:]
                if "<think>".startswith(tail):
                    if lt_idx > 0:
                        out.append(self._buf[:lt_idx])
                    self._buf = tail
                    break

            out.append(self._buf)
            self._buf = ""
        return "".join(out)


@dataclass(frozen=True, slots=True)
class CpuHeadroomStatus:
    """Snapshot of CPU thread availability and RAM headroom for heavy-gaming CPU fallback."""

    overall_cpu_pct: float
    free_threads: int
    total_threads: int
    ram_free_gb: float
    recommended_threads: int
    has_safe_headroom: bool
    is_overloaded: bool


def _default_cpu_sample() -> tuple[float, list[float], float]:
    """Read per-thread CPU usage (%) and free RAM (GiB) via psutil without blocking."""
    try:
        import psutil  # type: ignore[import-not-found]

        per_cpu = list(psutil.cpu_percent(interval=None, percpu=True))
        overall = float(sum(per_cpu) / len(per_cpu)) if per_cpu else float(psutil.cpu_percent(interval=None))
        ram_free_gb = float(psutil.virtual_memory().available) / (1024.0**3)
        return overall, per_cpu, ram_free_gb
    except Exception:
        cores = os.cpu_count() or 8
        return 25.0, [25.0] * cores, read_mem_available_gb()


class CpuHeadroomMonitor:
    """Monitors per-thread CPU saturation with hysteresis to guard CPU-only AI during heavy games."""

    FREE_THREAD_BUSY_THRESHOLD_PCT: float = 45.0
    SAFE_OVERALL_PCT: float = 70.0
    OVERLOAD_OVERALL_PCT: float = 78.0
    MIN_SAFE_FREE_THREADS: int = 4
    MIN_CONTINUE_FREE_THREADS: int = 3
    MIN_SAFE_RAM_GB: float = 3.5
    MIN_CONTINUE_RAM_GB: float = 2.5

    def __init__(self, cpu_provider: CpuProvider | None = None) -> None:
        self._provider: CpuProvider = cpu_provider or _default_cpu_sample
        self._primed: bool = False
        self._overload_streak: int = 0
        self._safe_streak: int = 0
        self._last_status: CpuHeadroomStatus | None = None

    @property
    def last_status(self) -> CpuHeadroomStatus | None:
        return self._last_status

    def prime(self) -> None:
        """Prime psutil's baseline counter so the next poll measures a real interval."""
        if not self._primed:
            with contextlib.suppress(Exception):
                self._provider()
            self._primed = True

    def sample(self) -> CpuHeadroomStatus:
        overall, per_cpu, ram_free_gb = self._provider()
        self._primed = True
        total_threads = len(per_cpu) if per_cpu else (os.cpu_count() or 8)
        free_threads = (
            sum(1 for pct in per_cpu if float(pct) < self.FREE_THREAD_BUSY_THRESHOLD_PCT)
            if per_cpu
            else max(0, int(total_threads * max(0.0, 1.0 - overall / 100.0)))
        )

        is_overloaded_now = (
            overall >= self.OVERLOAD_OVERALL_PCT
            or free_threads < self.MIN_CONTINUE_FREE_THREADS
            or ram_free_gb < self.MIN_CONTINUE_RAM_GB
        )
        is_safe_now = (
            overall < self.SAFE_OVERALL_PCT
            and free_threads >= self.MIN_SAFE_FREE_THREADS
            and ram_free_gb >= self.MIN_SAFE_RAM_GB
        )

        if is_overloaded_now:
            self._overload_streak += 1
            self._safe_streak = 0
        elif is_safe_now:
            self._safe_streak += 1
            self._overload_streak = 0
        else:
            self._overload_streak = 0
            self._safe_streak = 0

        # Leave at least 2 threads untouched for the game + audio pipeline
        recommended = max(2, min(6, free_threads - 2))
        status = CpuHeadroomStatus(
            overall_cpu_pct=round(float(overall), 1),
            free_threads=int(free_threads),
            total_threads=int(total_threads),
            ram_free_gb=round(float(ram_free_gb), 2),
            recommended_threads=recommended,
            has_safe_headroom=is_safe_now,
            is_overloaded=is_overloaded_now,
        )
        self._last_status = status
        return status

    @property
    def confirmed_overloaded(self) -> bool:
        return self._overload_streak >= 2

    @property
    def confirmed_safe(self) -> bool:
        return self._safe_streak >= 2


def read_mem_available_gb(meminfo_path: Path = Path("/proc/meminfo")) -> float:
    """Read MemAvailable in GiB from ``/proc/meminfo`` (returns 0.0 if unreadable)."""
    try:
        text = meminfo_path.read_text(encoding="utf-8")
    except OSError:
        return 0.0
    for line in text.splitlines():
        if line.startswith("MemAvailable:"):
            parts = line.split()
            if len(parts) >= 2:
                try:
                    kb = int(parts[1])
                    return kb / (1024.0 * 1024.0)
                except ValueError:
                    return 0.0
    return 0.0


async def _default_vram_query() -> tuple[int | None, int | None]:
    """Query free and total GPU VRAM in MB via pynvml, falling back to nvidia-smi."""
    try:
        import pynvml  # type: ignore[import-not-found]

        pynvml.nvmlInit()
        try:
            handle = pynvml.nvmlDeviceGetHandleByIndex(0)
            info = pynvml.nvmlDeviceGetMemoryInfo(handle)
            return int(info.free // (1024 * 1024)), int(info.total // (1024 * 1024))
        finally:
            pynvml.nvmlShutdown()
    except Exception:
        pass

    nvidia_smi = shutil.which("nvidia-smi")
    if not nvidia_smi:
        return None, None

    try:
        proc = await asyncio.create_subprocess_exec(
            nvidia_smi,
            "--query-gpu=memory.free,memory.total",
            "--format=csv,noheader,nounits",
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=2.0)
        if proc.returncode == 0 and stdout:
            first_line = stdout.decode("utf-8", errors="ignore").strip().splitlines()[0]
            free_str, total_str = [part.strip() for part in first_line.split(",", 1)]
            return int(float(free_str)), int(float(total_str))
    except Exception:
        return None, None
    return None, None


async def _query_gpu_process_accounting(
    own_pid: int | None,
) -> tuple[int | None, int | None, int | None]:
    """Return ``(free_mb, total_mb, other_used_mb)`` excluding our own ``llama-server`` PID."""
    nvidia_smi = shutil.which("nvidia-smi")
    if not nvidia_smi:
        free_mb, total_mb = await _default_vram_query()
        return free_mb, total_mb, None

    try:
        proc_gpu = await asyncio.create_subprocess_exec(
            nvidia_smi,
            "--query-gpu=memory.used,memory.free,memory.total",
            "--format=csv,noheader,nounits",
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        stdout_gpu, _ = await asyncio.wait_for(proc_gpu.communicate(), timeout=2.0)
        if proc_gpu.returncode != 0 or not stdout_gpu:
            return None, None, None
        first_line = stdout_gpu.decode("utf-8", errors="ignore").strip().splitlines()[0]
        used_str, free_str, total_str = [p.strip() for p in first_line.split(",", 2)]
        used_mb = int(float(used_str))
        free_mb = int(float(free_str))
        total_mb = int(float(total_str))

        own_mb = 0
        proc_apps = await asyncio.create_subprocess_exec(
            nvidia_smi,
            "--query-compute-apps=pid,process_name,used_memory",
            "--format=csv,noheader,nounits",
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        stdout_apps, _ = await asyncio.wait_for(proc_apps.communicate(), timeout=2.0)
        if proc_apps.returncode == 0 and stdout_apps:
            for line in stdout_apps.decode("utf-8", errors="ignore").splitlines():
                parts = [p.strip() for p in line.split(",")]
                if len(parts) >= 3:
                    try:
                        pid_val = int(parts[0])
                        proc_name = parts[1].lower()
                        mem_val = int(float(parts[2]))
                        if (
                            (own_pid is not None and pid_val == own_pid)
                            or "llama-server" in proc_name
                            or "tts-server" in proc_name
                        ):
                            own_mb += mem_val
                    except ValueError:
                        continue

        other_mb = max(0, used_mb - own_mb)
        return free_mb, total_mb, other_mb
    except Exception:
        return None, None, None


_DEFAULT_LEGACY_NAMES: frozenset[str] = frozenset(
    {
        MODEL_FAMILY_PRESETS["qwen2.5"]["gaming"],
        MODEL_FAMILY_PRESETS["qwen2.5"]["desktop"],
        MODEL_FAMILY_PRESETS["qwen2.5"]["dream"],
        MODEL_FAMILY_PRESETS["gemma4"]["gaming"],
        MODEL_FAMILY_PRESETS["gemma4"]["desktop"],
        MODEL_FAMILY_PRESETS["gemma4"]["dream"],
    }
)


def _infer_role_from_tag(size_tag: str) -> str | None:
    tag = size_tag.strip().lower()
    if tag in ("1.5b", "2b", "e2b", "1.7b", "1b", "gaming"):
        return "gaming"
    if tag in ("3b", "4b", "e4b", "desktop"):
        return "desktop"
    if tag in ("14b", "12b", "dream"):
        return "dream"
    return None


def _family_order(model_family: str | None) -> tuple[str, ...]:
    fam = (model_family or "qwen3.5").strip().lower()
    if fam == "gemma4":
        return ("gemma4", "qwen3.5", "gemma3", "qwen2.5")
    if fam == "gemma3":
        return ("gemma3", "qwen3.5", "gemma4", "qwen2.5")
    if fam == "qwen2.5":
        return ("qwen2.5", "qwen3.5", "gemma4", "gemma3")
    return ("qwen3.5", "gemma4", "gemma3", "qwen2.5")


def _resolve_model_filename(
    models_dir: Path,
    preferred_name: str,
    size_tag: str,
    *,
    model_family: str | None = None,
    role: str | None = None,
) -> str:
    """Resolve the best available GGUF filename, preferring Qwen 3.5 when present."""
    effective_role = role or _infer_role_from_tag(size_tag)
    fam = (model_family or "qwen3.5").strip().lower()

    if (
        preferred_name
        and (preferred_name not in _DEFAULT_LEGACY_NAMES or fam in ("qwen2.5", "gemma4"))
        and (models_dir / preferred_name).is_file()
    ):
        return preferred_name

    if not models_dir.is_dir():
        if preferred_name:
            return preferred_name
        if effective_role and fam in MODEL_FAMILY_PRESETS:
            return MODEL_FAMILY_PRESETS[fam][effective_role]
        return preferred_name

    if effective_role is not None:
        for candidate_fam in _family_order(fam):
            preset_name = MODEL_FAMILY_PRESETS[candidate_fam][effective_role]
            if (models_dir / preset_name).is_file():
                return preset_name

    if preferred_name and (models_dir / preferred_name).is_file():
        return preferred_name

    all_ggufs = sorted(
        p.name
        for p in models_dir.iterdir()
        if p.is_file() and p.suffix.lower() == ".gguf"
    )
    if not all_ggufs:
        return preferred_name

    if effective_role is not None:
        tags: tuple[str, ...] = MODEL_FAMILY_PRESETS.get(
            fam if fam in MODEL_FAMILY_PRESETS else "qwen3.5",
            MODEL_FAMILY_PRESETS["qwen3.5"],
        )[f"{effective_role}_tags"]
    else:
        tags = (size_tag.lower(),)

    def _matches_size_tag(filename: str, tag: str) -> bool:
        return bool(re.search(rf"(?<![0-9.]){re.escape(tag)}(?![0-9])", filename.lower()))

    candidates = [
        name for name in all_ggufs if any(_matches_size_tag(name, tag) for tag in tags)
    ]
    if not candidates:
        return all_ggufs[0] if all_ggufs else preferred_name

    def _score_candidate(name: str) -> tuple[int, int, str]:
        low = name.lower()
        if "qwen3.5" in low or "qwen35" in low or "qwen-3.5" in low:
            fam_rank = 0 if fam in ("qwen3.5", "auto") else 1
        elif "gemma-4" in low or "gemma4" in low:
            fam_rank = 0 if fam == "gemma4" else 2
        elif "gemma-3" in low or "gemma3" in low:
            fam_rank = 0 if fam == "gemma3" else 3
        elif "qwen" in low:
            fam_rank = 0 if fam == "qwen2.5" else 4
        else:
            fam_rank = 5

        quant_rank = 9
        for idx, pref in enumerate(("q4_k_m", "q5_k_m", "q8_0", "iq3_m", "q4_0")):
            if pref in low:
                quant_rank = idx
                break
        return (fam_rank, quant_rank, low)

    candidates.sort(key=_score_candidate)
    return candidates[0]


class ShmModelStager:
    """Stages active GGUF weights into ``/dev/shm`` under cap (or falls back cleanly to mmap)."""

    def __init__(self, config: AIConfig, *, max_cap_bytes: int | None = None) -> None:
        self.config: AIConfig = config
        requested_cap = config.shm_cap_bytes if max_cap_bytes is None else max_cap_bytes
        self.cap_bytes: int = max(0, min(int(requested_cap), MAX_SHM_CAP_BYTES))
        self.models_dir: Path = Path(config.models_dir).expanduser()
        self.shm_dir: Path = Path(config.shm_cache_dir).expanduser()
        self.last_refusal_reason: str | None = None

    def current_cache_bytes(self) -> int:
        if not self.shm_dir.exists():
            return 0
        total = 0
        for entry in self.shm_dir.rglob("*"):
            if entry.is_file():
                try:
                    total += entry.stat().st_size
                except OSError:
                    continue
        return total

    def slot_dir(self, profile: str) -> Path:
        if profile == "Gaming_1_5B":
            suffix = "slots_1.5b"
        elif profile == "HeavyGame_CPU":
            suffix = "slots_cpu"
        else:
            suffix = "slots_3b"
        return self.shm_dir / suffix

    def staged_path(self, model_name: str) -> Path | None:
        if not model_name:
            return None
        candidate = self.shm_dir / model_name
        return candidate if candidate.is_file() else None

    def cleanup_stale(self, keep_names: set[str] | None = None) -> int:
        if not self.shm_dir.exists():
            return 0
        freed = 0
        keep = keep_names or set()
        for entry in list(self.shm_dir.iterdir()):
            if entry.is_file():
                is_tmp = entry.name.endswith(".tmp")
                if is_tmp or entry.name not in keep:
                    try:
                        size = entry.stat().st_size
                        entry.unlink()
                        freed += size
                    except OSError:
                        continue
        return freed

    def stage_model(self, model_name: str) -> Path | None:
        self.last_refusal_reason = None
        if not model_name:
            return None

        src = self.models_dir / model_name
        if not src.is_file():
            return None

        src_size = src.stat().st_size
        if src_size > self.cap_bytes:
            self.last_refusal_reason = (
                f"Model {model_name} ({src_size} B) exceeds shm cap ({self.cap_bytes} B)"
            )
            logger.info("%s; will stream directly via mmap", self.last_refusal_reason)
            return None

        self.shm_dir.mkdir(parents=True, exist_ok=True)
        dest = self.shm_dir / model_name
        tmp_dest = self.shm_dir / f"{model_name}.tmp"

        if dest.is_file() and dest.stat().st_size == src_size:
            if self.current_cache_bytes() <= self.cap_bytes:
                return dest
            self.cleanup_stale({self.config.gaming_model_name, self.config.desktop_model_name})
            if self.current_cache_bytes() <= self.cap_bytes:
                return dest
            dest.unlink(missing_ok=True)
            self.last_refusal_reason = (
                f"Existing cache exceeds shm cap ({self.cap_bytes} B); evicted {model_name}"
            )
            logger.warning(self.last_refusal_reason)
            return None

        existing_dest_size = dest.stat().st_size if dest.is_file() else 0
        other_bytes = max(0, self.current_cache_bytes() - existing_dest_size)
        if other_bytes + src_size > self.cap_bytes:
            other_live = (
                {self.config.gaming_model_name, self.config.desktop_model_name} - {model_name}
            )
            self.cleanup_stale(other_live)
            existing_dest_size = dest.stat().st_size if dest.is_file() else 0
            other_bytes = max(0, self.current_cache_bytes() - existing_dest_size)

        if other_bytes + src_size > self.cap_bytes:
            if dest.is_file():
                dest.unlink(missing_ok=True)
            tmp_dest.unlink(missing_ok=True)
            self.last_refusal_reason = (
                f"Staging {model_name} ({src_size} B) with existing cache ({other_bytes} B) "
                f"would exceed shm cap ({self.cap_bytes} B)"
            )
            logger.info("%s; will stream directly via mmap", self.last_refusal_reason)
            return None

        try:
            shutil.copyfile(src, tmp_dest)
            os.replace(tmp_dest, dest)
        except OSError:
            tmp_dest.unlink(missing_ok=True)
            logger.exception("Failed staging GGUF %s into %s", src, dest)
            return None
        return dest

    def stage_models(self) -> dict[str, Path | None]:
        gaming_name = _resolve_model_filename(
            self.models_dir,
            self.config.gaming_model_name,
            "2b",
            model_family=self.config.model_family,
            role="gaming",
        )
        desktop_name = _resolve_model_filename(
            self.models_dir,
            self.config.desktop_model_name,
            "4b",
            model_family=self.config.model_family,
            role="desktop",
        )
        self.cleanup_stale({gaming_name, desktop_name})
        gaming_path = self.stage_model(gaming_name)
        desktop_path = self.stage_model(desktop_name)
        return {"1.5B": gaming_path, "3B": desktop_path}

    async def stage_models_async(self) -> dict[str, Path | None]:
        return await asyncio.to_thread(self.stage_models)


class LlamaServerProcess:
    """Builds exact ``llama-server`` CLI invocations and manages child process lifetime."""

    def __init__(
        self,
        args: list[str],
        port: int,
        *,
        subprocess_factory: SubprocessFactory | None = None,
    ) -> None:
        self._args: list[str] = list(args)
        self.port: int = port
        self._subprocess_factory: SubprocessFactory = (
            subprocess_factory or asyncio.create_subprocess_exec
        )
        self._process: Any | None = None

    @property
    def args(self) -> list[str]:
        return list(self._args)

    @property
    def pid(self) -> int | None:
        if self._process is None or self._process.returncode is not None:
            return None
        return getattr(self._process, "pid", None)

    @property
    def is_running(self) -> bool:
        return self._process is not None and self._process.returncode is None

    @staticmethod
    def build_live_args(
        model_path: Path | str,
        port: int,
        slot_save_path: Path | str,
        *,
        binary: str = "llama-server",
        n_gpu_layers: int = 99,
        ctx_size: int = 16384,
        kv_cache_type: str = "q8_0",
        threads: int | None = None,
    ) -> list[str]:
        """Build Port 8081 Live GPU ``llama-server`` args (Qwen 3.5 hybrid 16K ctx + q8_0 KV)."""
        args = [
            binary,
            "--model",
            str(model_path),
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--n-gpu-layers",
            str(int(n_gpu_layers)),
            "--ctx-size",
            str(int(ctx_size)),
            "--flash-attn",
            "on",
            "--cache-type-k",
            kv_cache_type,
            "--cache-type-v",
            kv_cache_type,
            "--jinja",
            "--reasoning",
            "off",
            "--reasoning-budget",
            "0",
            "--parallel",
            "1",
            "--slot-save-path",
            str(slot_save_path),
            "--no-webui",
        ]
        if threads is not None and int(threads) > 0:
            args.extend(["--threads", str(int(threads))])
        return args

    @staticmethod
    def build_cpu_live_args(
        model_path: Path | str,
        port: int,
        *,
        binary: str = "llama-server",
        threads: int = 4,
        ctx_size: int = 8192,
    ) -> list[str]:
        """Build 0-VRAM CPU-only Port 8081 ``llama-server`` args for heavy gaming (e.g. PlanetSide 2)."""
        return [
            "nice",
            "-n",
            "15",
            binary,
            "--model",
            str(model_path),
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--n-gpu-layers",
            "0",
            "--threads",
            str(max(2, int(threads))),
            "--ctx-size",
            str(int(ctx_size)),
            "--jinja",
            "--reasoning",
            "off",
            "--reasoning-budget",
            "0",
            "--parallel",
            "1",
            "--no-webui",
        ]

    @staticmethod
    def build_dream_args(
        model_path: Path | str,
        port: int,
        *,
        binary: str = "llama-server",
    ) -> list[str]:
        """Build CPU-only nice/ionice CLI args for Port 8082 local Dream server fallback."""
        return [
            "nice",
            "-n",
            "19",
            "ionice",
            "-c",
            "3",
            binary,
            "--model",
            str(model_path),
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--n-gpu-layers",
            "0",
            "--threads",
            "4",
            "--ctx-size",
            "8192",
            "--jinja",
            "--reasoning",
            "off",
            "--reasoning-budget",
            "0",
            "--parallel",
            "1",
            "--no-webui",
        ]

    async def start(self) -> None:
        if self.is_running:
            return
        self._process = await self._subprocess_factory(
            *self._args,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
        )

    async def read_stderr_snippet(self, max_chars: int = 400) -> str:
        """Read a short diagnostic snippet from stderr without blocking."""
        proc = self._process
        stderr_pipe = getattr(proc, "stderr", None) if proc is not None else None
        if stderr_pipe is None or not hasattr(stderr_pipe, "read"):
            return ""
        try:
            raw = await asyncio.wait_for(stderr_pipe.read(max_chars * 4), timeout=0.15)
        except Exception:
            return ""
        if not raw:
            return ""
        text = raw.decode("utf-8", errors="ignore").strip()
        if len(text) > max_chars:
            text = text[-max_chars:]
        return " | ".join(line.strip() for line in text.splitlines() if line.strip())

    async def stop(self, timeout_s: float = 2.0) -> None:
        proc = self._process
        if proc is None:
            return
        if proc.returncode is None:
            try:
                proc.terminate()
            except ProcessLookupError:
                pass
            try:
                await asyncio.wait_for(proc.wait(), timeout=timeout_s)
            except asyncio.TimeoutError:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
                with contextlib.suppress(Exception):
                    await proc.wait()
        self._process = None


@dataclass(frozen=True, slots=True)
class MockGenerationResult:
    """Deterministic response & optional tool calls produced by ``MockLLMEngine``."""

    chunks: list[str]
    tool_calls: list[tuple[str, dict[str, Any]]]


class MockLLMEngine:
    """Deterministic fallback engine when ``llama-server`` or GGUF files are unavailable."""

    _PROJECT_KEYWORDS: tuple[str, ...] = (
        "delegate_project",
        "delegate ",
        "refactor",
        "debug_analysis",
        "architecture_plan",
        "markdown_report",
        "code_diff",
        "write a script",
        "implement ",
        "délègue",
        "refactorise",
    )
    _FAST_BRAIN_KEYWORDS: tuple[str, ...] = (
        "ask_fast_brain",
        "search ",
        "look up",
        "translate ",
        "weather",
        "what is ",
        "who is ",
        "calculate ",
        "combien",
        "vérifie",
        "cherche ",
        "traduis ",
    )

    @staticmethod
    def _chunk_text(full_text: str, chunk_words: int = 3) -> list[str]:
        words = full_text.split(" ")
        chunks: list[str] = []
        for idx in range(0, len(words), chunk_words):
            piece = " ".join(words[idx : idx + chunk_words])
            if idx + chunk_words < len(words):
                piece += " "
            chunks.append(piece)
        return chunks

    @staticmethod
    def _infer_deliverable_type(lowered: str) -> str:
        for candidate in ("markdown_report", "debug_analysis", "architecture_plan", "code_diff"):
            if candidate in lowered:
                return candidate
        if "report" in lowered or "research" in lowered:
            return "markdown_report"
        if "debug" in lowered:
            return "debug_analysis"
        if "architect" in lowered or "plan" in lowered:
            return "architecture_plan"
        return "code_diff"

    def generate_reply(
        self,
        text: str,
        *,
        lang_hint: str = "mixed",
        source: str = "text",
        memory_context: str = "",
    ) -> MockGenerationResult:
        lowered = text.lower()
        lang = _infer_user_lang_quick(text, lang_hint)

        if any(kw in lowered for kw in self._PROJECT_KEYWORDS):
            deliverable = self._infer_deliverable_type(lowered)
            filler = (
                "[emote:confident] C'est parti, j'envoie ça à Gemini 4 Neon—je t'ouvre le tiroir dès que c'est prêt."
                if lang == "fr"
                else "[emote:confident] Sent that to Gemini 4 Neon—I'll pop the drawer open when it's ready."
            )
            return MockGenerationResult(
                chunks=self._chunk_text(filler),
                tool_calls=[
                    (
                        "delegate_project",
                        {
                            "goal": text.strip(),
                            "workspace_path": "scratch",
                            "deliverable_type": deliverable,
                        },
                    )
                ],
            )

        if any(kw in lowered for kw in self._FAST_BRAIN_KEYWORDS):
            filler = (
                "[emote:thinking] Attends deux secondes, je vérifie ça tout de suite..."
                if lang == "fr"
                else "[emote:thinking] Give me two seconds, checking that right now..."
            )
            return MockGenerationResult(
                chunks=self._chunk_text(filler),
                tool_calls=[
                    (
                        "ask_fast_brain",
                        {
                            "query": text.strip(),
                            "lang": lang if lang in ("fr", "en", "mixed") else "mixed",
                        },
                    )
                ],
            )

        mem_note = " (context loaded)" if memory_context.strip() else ""
        if lang_hint == "mixed" and any(
            w in lowered for w in ("the ", "what ", "please", "code", "shader", "test", "bug")
        ) and any(
            w in lowered for w in ("salut", "bonjour", "ça", "merci", "vérifie", "cherche")
        ):
            reply = f"[emote:joy] Nickel, je suis dessus ! Let's tackle this cleanly{mem_note}."
        elif lang == "fr":
            reply = f"[emote:smug] Bien reçu, on garde le cap sur ton objectif{mem_note}."
        else:
            reply = f"[emote:assured] Got it—running in clean local mock mode{mem_note}."

        if source == "voice":
            reply = " ".join(reply.split()[:50])

        return MockGenerationResult(chunks=self._chunk_text(reply), tool_calls=[])

    def narrate_tool_result(self, event: ToolResultReadyEvent) -> list[str]:
        summary = event.summary.strip() or "no summary provided"
        if event.status != "ok":
            reply = (
                f"[emote:unsure] Le bridge cloud {event.tool_name} a renvoyé "
                f"un statut {event.status} : {summary}"
            )
        elif event.tool_name == "delegate_project":
            reply = f"[emote:hyped] Gemini 4 Neon a terminé ! {summary}"
        else:
            reply = f"[emote:confident] {summary}"
        return self._chunk_text(reply)

    @staticmethod
    def dream_completion(
        messages: list[dict[str, Any]],
        json_schema: dict[str, Any] | None = None,
    ) -> dict[str, Any] | str:
        if json_schema is not None:
            return {
                "upsert_nodes": [],
                "add_edges": [],
                "reinforce_ids": [],
                "episodic_summary": "Offline mock dream cycle completed.",
            }
        return "[emote:neutral] Dream mock cycle complete."


class LocalLLMManager:
    """Manages Qwen 3.5 3-Tier GPU/CPU/Pause hot-swapping, Memory Brain search, and cloud handoff."""

    def __init__(
        self,
        bus: AIBus,
        config: AIConfig | None = None,
        *,
        llama_binary: str = "llama-server",
        upgrade_debounce_s: float = DEFAULT_UPGRADE_DEBOUNCE_S,
        lock_wait_timeout_s: float = DEFAULT_LOCK_WAIT_S,
        vram_poll_interval_s: float = 3.0,
        memory_provider: MemoryProvider | None = None,
        profile_provider: ProfileProvider | None = None,
        memory_search_provider: MemorySearchProvider | None = None,
        assistant_turn_callback: AssistantTurnCallback | None = None,
        vram_provider: VramProvider | None = None,
        cpu_provider: CpuProvider | None = None,
        meminfo_provider: MeminfoProvider | None = None,
        subprocess_factory: SubprocessFactory | None = None,
        http_session: aiohttp.ClientSession | None = None,
        binary_resolver: Callable[[str], str | None] | None = None,
        tts_vram_reserve_mb: int = 0,
        state_change_callback: StateChangeCallback | None = None,
    ) -> None:
        self.bus: AIBus = bus
        self.config: AIConfig = config or AIConfig()
        self.llama_binary: str = llama_binary
        self.upgrade_debounce_s: float = float(upgrade_debounce_s)
        self.lock_wait_timeout_s: float = float(lock_wait_timeout_s)
        self.vram_poll_interval_s: float = float(vram_poll_interval_s)

        self.stager: ShmModelStager = ShmModelStager(self.config)
        self.mock_engine: MockLLMEngine = MockLLMEngine()
        self.cpu_monitor: CpuHeadroomMonitor = CpuHeadroomMonitor(cpu_provider=cpu_provider)

        self._memory_provider: MemoryProvider | None = memory_provider
        self._profile_provider: ProfileProvider | None = profile_provider
        self._memory_search_provider: MemorySearchProvider | None = memory_search_provider
        self._assistant_turn_callback: AssistantTurnCallback | None = assistant_turn_callback
        self._custom_vram_provider: bool = vram_provider is not None
        self._vram_provider: VramProvider = vram_provider or _default_vram_query
        self._meminfo_provider: MeminfoProvider = meminfo_provider or read_mem_available_gb
        self._subprocess_factory: SubprocessFactory | None = subprocess_factory
        self._external_session: aiohttp.ClientSession | None = http_session
        self._owned_session: aiohttp.ClientSession | None = None
        self._binary_resolver: Callable[[str], str | None] = binary_resolver or shutil.which
        self._tts_vram_reserve_mb: int = max(0, int(tts_vram_reserve_mb))
        self._state_change_callback: StateChangeCallback | None = state_change_callback

        self._state: SwapState = "Desktop_3B"
        self._is_mock: bool = False
        self._mock_reason: Literal["none", "model_missing", "server_error"] = "none"
        self._is_fullscreen: bool = False
        self._vram_free_mb: int | None = None
        self._vram_total_mb: int | None = None
        self._other_vram_mb: int | None = None
        self._vram_update_callback: Callable[[str, int | None, int | None], Awaitable[None] | None] | None = None
        self._critical_vram_streak: int = 0
        self._dream_state: str = (
            "idle (cloud)" if self.config.dream_backend == "cloud" else "sleeping"
        )

        self._live_process: LlamaServerProcess | None = None
        self._live_started_at: float = 0.0
        self._dream_process: LlamaServerProcess | None = None

        self._swap_lock: asyncio.Lock = asyncio.Lock()
        self._upgrade_task: asyncio.Task[None] | None = None
        self._vram_poll_task: asyncio.Task[None] | None = None
        self._active_chat_task: asyncio.Task[None] | None = None
        self._history: list[dict[str, str]] = []
        self._discord_vc_history: list[dict[str, str]] = []
        self._last_discord_vc_reply_ts: float = 0.0
        self._discord_vc_opening_cb: Callable[..., Awaitable[bool]] | None = None
        self._discord_vc_speech_ts_fn: Callable[[], float] | None = None
        self._pending_turn_queries: dict[str, tuple[str, str]] = {}
        self._unsubscribers: list[Callable[[], None]] = []

        self._subscribe_bus()

    def _subscribe_bus(self) -> None:
        self._unsubscribers.append(self.bus.subscribe(UserInputEvent, self._on_user_input))
        self._unsubscribers.append(
            self.bus.subscribe(ToolResultReadyEvent, self._on_tool_result_ready)
        )
        self._unsubscribers.append(
            self.bus.subscribe(VadSpeechStartEvent, self._on_vad_speech_start)
        )

    def attach_ipc_bus(self, ipc_bus: Any) -> Callable[[], None]:
        async def _handle_fs(_topic: str, payload: dict[str, Any]) -> None:
            await self.on_fullscreen_changed(bool(payload.get("is_fullscreen", False)))

        unsub = ipc_bus.subscribe("fullscreen_changed", _handle_fs)
        self._unsubscribers.append(unsub)
        return unsub

    @property
    def state(self) -> SwapState:
        return self._state

    @property
    def is_mock(self) -> bool:
        return self._is_mock

    @property
    def is_paused(self) -> bool:
        return self._state == "Paused_HeavyLoad"

    @property
    def is_fullscreen(self) -> bool:
        return self._is_fullscreen

    @property
    def vram_free_mb(self) -> int | None:
        return self._vram_free_mb

    @property
    def other_vram_mb(self) -> int | None:
        return self._other_vram_mb

    @property
    def live_process(self) -> LlamaServerProcess | None:
        return self._live_process

    @property
    def dream_process(self) -> LlamaServerProcess | None:
        return self._dream_process

    def _resolve_live_model_name(self, target_state: str) -> str:
        models_dir = Path(self.config.models_dir).expanduser()
        if target_state in (
            "Gaming_1_5B",
            "Swapping_To_1_5B",
            "HeavyGame_CPU",
            "Swapping_To_CPU",
        ):
            return _resolve_model_filename(
                models_dir,
                self.config.gaming_model_name,
                "2b",
                model_family=self.config.model_family,
                role="gaming",
            )
        return _resolve_model_filename(
            models_dir,
            self.config.desktop_model_name,
            "4b",
            model_family=self.config.model_family,
            role="desktop",
        )

    @property
    def active_model_label(self) -> str:
        if self._state == "Paused_HeavyLoad":
            return "PAUSED (Heavy Game)"
        if self._is_mock:
            if self._mock_reason == "server_error":
                return "LLM OFFLINE (RETRYING)"
            return "MOCK (MODEL_MISSING)"
        is_cpu = self._state in ("HeavyGame_CPU", "Swapping_To_CPU")
        is_gaming = self._state in ("Gaming_1_5B", "Swapping_To_1_5B")
        name = self._resolve_live_model_name(self._state).lower()
        if "qwen3.5" in name or "qwen35" in name or "qwen-3.5" in name:
            if is_cpu:
                return "Qwen 3.5 2B (CPU)"
            return "Qwen 3.5 2B (GPU)" if is_gaming else "Qwen 3.5 4B"
        if "gemma-4" in name or "gemma4" in name:
            return "Gemma 4 E2B (CPU)" if is_cpu else ("Gemma 4 E2B" if is_gaming else "Gemma 4 E4B")
        if "gemma-3" in name or "gemma3" in name:
            return "Gemma 3 1B (CPU)" if is_cpu else ("Gemma 3 1B" if is_gaming else "Gemma 3 4B")
        if is_cpu:
            return "2B (CPU)"
        return "1.5B" if is_gaming else "3B"

    def apply_config(self, config: AIConfig) -> None:
        self.config = config
        self.stager = ShmModelStager(config)

    def set_tts_vram_reserve_mb(self, reserve_mb: int) -> None:
        """Update VRAM headroom reserved for co-resident local Qwen3-TTS on Desktop."""
        self._tts_vram_reserve_mb = max(0, int(reserve_mb))

    async def _notify_state_change(self, target_state: SwapState) -> None:
        cb = self._state_change_callback
        if cb is None:
            return
        try:
            res = cb(target_state)
            if asyncio.iscoroutine(res) or isinstance(res, Awaitable):
                await res
        except Exception:
            logger.debug("state_change_callback raised for %s", target_state, exc_info=True)

    def _compute_live_gpu_layers(
        self,
        model_path: Path,
        target_state: SwapState = "Desktop_3B",
    ) -> int:
        """Compute GPU offload layers, sharing 4 GB VRAM safely across Desktop & Gaming."""
        if target_state == "Desktop_3B":
            explicit = int(getattr(self.config, "desktop_gpu_layers", 0) or 0)
            if explicit > 0:
                return explicit
            if self._tts_vram_reserve_mb > 0 and (
                self._vram_total_mb is None or self._vram_total_mb < 6000
            ):
                base_ngl = DEFAULT_DESKTOP_CO_RESIDENT_GPU_LAYERS
                if self._vram_free_mb is not None and self._vram_free_mb < 1900:
                    return max(6, min(base_ngl, int((self._vram_free_mb - 350) / 100)))
                return base_ngl
        try:
            size_bytes = model_path.stat().st_size
        except OSError:
            return 99
        # Guard against CUDA OOM when free VRAM is already tight (e.g. co-resident TTS or game)
        if self._vram_free_mb is not None:
            if target_state == "Gaming_1_5B" and self._vram_free_mb < 2100:
                return max(8, min(99, int((self._vram_free_mb - 420) / 80)))
            if size_bytes > 3_300_000_000 and self._vram_free_mb < 3500:
                return max(12, min(99, int((self._vram_free_mb - 450) / 110)))
            if size_bytes > 2_000_000_000 and self._vram_free_mb < 2600:
                return max(8, min(99, int((self._vram_free_mb - 420) / 110)))
        return 99

    def _get_session(self) -> aiohttp.ClientSession:
        if self._external_session is not None:
            return self._external_session
        if self._owned_session is None or self._owned_session.closed:
            self._owned_session = aiohttp.ClientSession()
        return self._owned_session

    def _resolve_binary(self) -> str | None:
        if os.path.isabs(self.llama_binary):
            return self.llama_binary if Path(self.llama_binary).is_file() else None
        found = self._binary_resolver(self.llama_binary)
        if found:
            return found
        if self._binary_resolver is shutil.which:
            local_bin = Path.home() / ".local" / "bin" / self.llama_binary
            if local_bin.is_file() and os.access(local_bin, os.X_OK):
                return str(local_bin)
        return None

    def _resolve_live_model_path(self, target_state: str) -> Path | None:
        models_dir = Path(self.config.models_dir).expanduser()
        model_name = self._resolve_live_model_name(target_state)
        staged = self.stager.staged_path(model_name)
        if staged is not None:
            return staged
        fallback = models_dir / model_name
        return fallback if fallback.is_file() else None

    def _resolve_dream_model_path(self) -> Path | None:
        models_dir = Path(self.config.models_dir).expanduser()
        model_name = _resolve_model_filename(
            models_dir,
            self.config.dream_model_name,
            "14b",
            model_family=self.config.model_family,
            role="dream",
        )
        path = models_dir / model_name
        return path if path.is_file() else None

    async def _publish_telemetry(
        self,
        *,
        dream_state: str | None = None,
        extra: dict[str, Any] | None = None,
    ) -> None:
        if dream_state is not None:
            self._dream_state = dream_state
        if self._state == "Paused_HeavyLoad":
            status = "PAUSED"
        elif self._is_mock:
            status = "SERVER_ERROR" if self._mock_reason == "server_error" else "MODEL_MISSING"
        else:
            status = "READY"
        cpu_st = self.cpu_monitor.last_status
        merged_extra: dict[str, Any] = {
            "status": status,
            "profile": self._state,
            "mock": self._is_mock,
            "fullscreen": self._is_fullscreen,
            "other_vram_mb": self._other_vram_mb,
            "cpu_pct": cpu_st.overall_cpu_pct if cpu_st else None,
            "cpu_free_threads": cpu_st.free_threads if cpu_st else None,
        }
        if extra:
            merged_extra.update(extra)
        await self.bus.publish(
            TelemetryUpdateEvent(
                source="llm_manager",
                active_model=self.active_model_label,
                vram_mb=self._vram_free_mb,
                vram_total_mb=self._vram_total_mb,
                ram_gb=round(self._meminfo_provider(), 2),
                dream_state=self._dream_state,
                extra=merged_extra,
            )
        )

    async def _query_vram_once(self) -> tuple[int | None, int | None, int | None]:
        if not self._custom_vram_provider:
            own_pid = self._live_process.pid if self._live_process is not None else None
            free_mb, total_mb, other_mb = await _query_gpu_process_accounting(own_pid)
            if free_mb is not None or total_mb is not None:
                return free_mb, total_mb, other_mb
        try:
            res = self._vram_provider()
            if asyncio.iscoroutine(res) or isinstance(res, Awaitable):
                res = await res
            if isinstance(res, tuple):
                if len(res) >= 3:
                    return res[0], res[1], res[2]
                return res[0], res[1], None
            return res, self._vram_total_mb, None
        except Exception:
            return None, None, None

    async def _cleanup_stale_port_server(self) -> None:
        """Terminate any orphaned ``llama-server`` holding ``config.live_port`` from a prior run."""
        if self._subprocess_factory is not None:
            return
        port_str = str(self.config.live_port)
        try:
            import psutil  # type: ignore[import-not-found]
        except Exception:
            return

        victims: list[Any] = []
        for proc in psutil.process_iter(["pid", "name", "cmdline"]):
            try:
                cmd = proc.info.get("cmdline") or []
                name = str(proc.info.get("name") or "").lower()
                if "llama-server" not in name and not any("llama-server" in str(a) for a in cmd):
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
                "Terminating orphaned llama-server (pid=%s) holding port %s",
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
        stage_models: bool = True,
        start_vram_poller: bool = False,
        initial_fullscreen: bool = False,
    ) -> None:
        """Stage GGUF weights, evaluate GPU/CPU headroom, and launch live façade server."""
        self._is_fullscreen = bool(initial_fullscreen)
        self.cpu_monitor.prime()
        await self._cleanup_stale_port_server()
        if stage_models:
            await self.stager.stage_models_async()

        free_mb, total_mb, other_mb = await self._query_vram_once()
        self._vram_free_mb = free_mb
        self._vram_total_mb = total_mb
        self._other_vram_mb = other_mb

        if other_mb is not None and other_mb >= VRAM_HEAVY_OTHER_MB:
            cpu_st = self.cpu_monitor.sample()
            initial_profile: SwapState = (
                "HeavyGame_CPU" if cpu_st.has_safe_headroom else "Paused_HeavyLoad"
            )
        elif (
            self._is_fullscreen
            or (other_mb is not None and other_mb >= VRAM_LIGHT_OTHER_MB)
            or (other_mb is None and free_mb is not None and free_mb < VRAM_BOOT_DESKTOP_MB)
        ):
            initial_profile = "Gaming_1_5B"
        else:
            initial_profile = "Desktop_3B"

        await self._swap_to(initial_profile)

        if start_vram_poller and self._vram_poll_task is None:
            self._vram_poll_task = asyncio.create_task(self._vram_poll_loop())

    async def stop(self) -> None:
        self._cancel_upgrade_timer()
        if self._vram_poll_task is not None:
            self._vram_poll_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._vram_poll_task
            self._vram_poll_task = None

        if self._active_chat_task is not None and not self._active_chat_task.done():
            self._active_chat_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._active_chat_task

        if self._live_process is not None:
            await self._live_process.stop()
            self._live_process = None

        await self.stop_dream_server()

        if self._owned_session is not None and not self._owned_session.closed:
            await self._owned_session.close()
            self._owned_session = None

        for unsub in self._unsubscribers:
            unsub()
        self._unsubscribers.clear()

    def set_vram_update_callback(
        self,
        callback: Callable[[str, int | None, int | None], Awaitable[None] | None] | None,
    ) -> None:
        """Register callback ``(state, free_mb, other_vram_mb)`` invoked on every VRAM poll."""
        self._vram_update_callback = callback

    async def _notify_vram_update(self) -> None:
        cb = self._vram_update_callback
        if cb is None:
            return
        try:
            res = cb(self._state, self._vram_free_mb, self._other_vram_mb)
            if asyncio.iscoroutine(res) or isinstance(res, Awaitable):
                await res
        except Exception:
            logger.debug("vram_update_callback failed", exc_info=True)

    async def _vram_poll_loop(self) -> None:
        while True:
            await asyncio.sleep(self.vram_poll_interval_s)
            free_mb, total_mb, other_mb = await self._query_vram_once()
            await self.update_vram(free_mb, total_mb, other_vram_mb=other_mb)
            await self._notify_vram_update()

    def _cancel_upgrade_timer(self) -> None:
        if self._upgrade_task is not None and not self._upgrade_task.done():
            self._upgrade_task.cancel()
        self._upgrade_task = None

    def _schedule_debounced_upgrade(self, target: SwapState) -> None:
        if self._upgrade_task is not None and not self._upgrade_task.done():
            return

        async def _delayed_upgrade() -> None:
            try:
                await asyncio.sleep(self.upgrade_debounce_s)
                if target == "Desktop_3B":
                    if (
                        not self._is_fullscreen
                        and self._can_run_desktop_gpu()
                        and self._state != "Desktop_3B"
                    ):
                        await self._swap_to("Desktop_3B")
                elif target == "Gaming_1_5B":
                    if self._can_run_light_game_gpu() and self._state in (
                        "HeavyGame_CPU",
                        "Paused_HeavyLoad",
                    ):
                        await self._swap_to("Gaming_1_5B")
            except asyncio.CancelledError:
                return
            finally:
                if self._upgrade_task is asyncio.current_task():
                    self._upgrade_task = None

        self._upgrade_task = asyncio.create_task(_delayed_upgrade())

    def _can_run_desktop_gpu(self) -> bool:
        if self._other_vram_mb is not None:
            return self._other_vram_mb < VRAM_LIGHT_RECOVER_OTHER_MB
        return self._vram_free_mb is None or self._vram_free_mb >= VRAM_UPGRADE_MB

    def _can_run_light_game_gpu(self) -> bool:
        if self._other_vram_mb is not None:
            return self._other_vram_mb < VRAM_HEAVY_RECOVER_OTHER_MB
        return self._vram_free_mb is None or self._vram_free_mb >= VRAM_UPGRADE_MB

    async def on_fullscreen_changed(self, is_fullscreen: bool) -> None:
        """Handle KWin fullscreen changes: Desktop_4B -> Gaming_2B immediately; debounced return."""
        self._is_fullscreen = bool(is_fullscreen)
        if self._is_fullscreen:
            self._cancel_upgrade_timer()
            if self._dream_process is not None and self._dream_process.is_running:
                await self.stop_dream_server()
            if self._state == "Desktop_3B":
                await self._swap_to("Gaming_1_5B")
        else:
            if self._state in ("Gaming_1_5B", "HeavyGame_CPU", "Paused_HeavyLoad"):
                if self._can_run_desktop_gpu():
                    self._schedule_debounced_upgrade("Desktop_3B")
                elif self._state in ("HeavyGame_CPU", "Paused_HeavyLoad") and self._can_run_light_game_gpu():
                    self._schedule_debounced_upgrade("Gaming_1_5B")

    async def update_vram(
        self,
        vram_free_mb: int | None,
        vram_total_mb: int | None = None,
        *,
        other_vram_mb: int | None = None,
    ) -> None:
        """Evaluate 3-tier VRAM + CPU-headroom policy with hysteresis."""
        self._vram_free_mb = vram_free_mb
        if vram_total_mb is not None:
            self._vram_total_mb = vram_total_mb
        if other_vram_mb is not None:
            self._other_vram_mb = other_vram_mb

        cpu_st = self.cpu_monitor.sample()

        # 1. Detect heavy gaming VRAM pressure (e.g. PlanetSide 2 ~3.2 GB)
        heavy_vram = False
        if other_vram_mb is not None:
            heavy_vram = other_vram_mb >= VRAM_HEAVY_OTHER_MB
            self._critical_vram_streak = 0
        elif vram_free_mb is not None and self._state == "Gaming_1_5B":
            if vram_free_mb < VRAM_CRITICAL_FREE_MB:
                self._critical_vram_streak += 1
            else:
                self._critical_vram_streak = 0
            heavy_vram = self._critical_vram_streak >= 2

        if heavy_vram:
            self._cancel_upgrade_timer()
            if self._state in ("Desktop_3B", "Gaming_1_5B"):
                target: SwapState = (
                    "Paused_HeavyLoad" if cpu_st.is_overloaded else "HeavyGame_CPU"
                )
                logger.info(
                    "Heavy VRAM pressure detected (other=%s MB, free=%s MB); freeing GPU -> %s",
                    other_vram_mb,
                    vram_free_mb,
                    target,
                )
                await self._swap_to(target)
                return

        # 2. While in Heavy Gaming (0 MB VRAM), actively guard CPU headroom!
        if self._state == "HeavyGame_CPU":
            if self.cpu_monitor.confirmed_overloaded:
                logger.info(
                    "CPU headroom too tight during heavy game (cpu=%.1f%%, free_threads=%d); pausing AI",
                    cpu_st.overall_cpu_pct,
                    cpu_st.free_threads,
                )
                await self._swap_to("Paused_HeavyLoad")
                return
            if not heavy_vram and self._can_run_light_game_gpu():
                target = "Desktop_3B" if (not self._is_fullscreen and self._can_run_desktop_gpu()) else "Gaming_1_5B"
                self._schedule_debounced_upgrade(target)
            return

        if self._state == "Paused_HeavyLoad":
            if not heavy_vram and self._can_run_light_game_gpu():
                target = "Desktop_3B" if (not self._is_fullscreen and self._can_run_desktop_gpu()) else "Gaming_1_5B"
                self._schedule_debounced_upgrade(target)
                return
            if self.cpu_monitor.confirmed_safe:
                logger.info(
                    "CPU headroom recovered (cpu=%.1f%%, free_threads=%d); resuming CPU-only 2B",
                    cpu_st.overall_cpu_pct,
                    cpu_st.free_threads,
                )
                await self._swap_to("HeavyGame_CPU")
            return

        # 3. Light gaming / Desktop GPU transitions
        if other_vram_mb is not None:
            if other_vram_mb >= VRAM_LIGHT_OTHER_MB:
                self._cancel_upgrade_timer()
                if self._state == "Desktop_3B":
                    await self._swap_to("Gaming_1_5B")
            elif other_vram_mb < VRAM_LIGHT_RECOVER_OTHER_MB and not self._is_fullscreen:
                if self._state == "Gaming_1_5B":
                    self._schedule_debounced_upgrade("Desktop_3B")
            else:
                self._cancel_upgrade_timer()
        elif vram_free_mb is not None:
            if vram_free_mb < VRAM_DOWNGRADE_MB:
                self._cancel_upgrade_timer()
                if self._state != "Gaming_1_5B":
                    await self._swap_to("Gaming_1_5B")
            elif vram_free_mb >= VRAM_UPGRADE_MB and not self._is_fullscreen:
                if self._state == "Gaming_1_5B":
                    self._schedule_debounced_upgrade("Desktop_3B")
            else:
                self._cancel_upgrade_timer()

    async def _post_slot_action(self, action: Literal["save", "restore"], slot_file: str) -> bool:
        url = f"http://127.0.0.1:{self.config.live_port}/slots/0"
        session = self._get_session()
        try:
            async with session.post(
                url,
                params={"action": action},
                json={"filename": slot_file},
                timeout=aiohttp.ClientTimeout(total=1.5),
            ) as resp:
                return resp.status < 400
        except Exception:
            return False

    async def _acquire_gpu_lock_for_swap(self) -> None:
        try:
            await asyncio.wait_for(
                self.bus.gpu_model_lock.acquire(), timeout=self.lock_wait_timeout_s
            )
        except asyncio.TimeoutError:
            if self._active_chat_task is not None and not self._active_chat_task.done():
                self._active_chat_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await self._active_chat_task
            await self.bus.gpu_model_lock.acquire()

    async def _wait_for_live_health(
        self,
        proc: LlamaServerProcess,
        timeout_s: float = 16.0,
    ) -> bool:
        """Wait for a real ``llama-server`` process to pass ``/health`` (returns False fast on exit)."""
        if self._subprocess_factory is not None:
            return proc.is_running
        url = f"http://127.0.0.1:{self.config.live_port}/health"
        session = self._get_session()
        loop = asyncio.get_running_loop()
        deadline = loop.time() + max(1.0, float(timeout_s))
        while loop.time() < deadline:
            if not proc.is_running:
                return False
            try:
                async with session.get(
                    url,
                    timeout=aiohttp.ClientTimeout(total=1.0),
                ) as resp:
                    if resp.status == 200:
                        return True
            except Exception:
                pass
            await asyncio.sleep(0.2)
        return False

    async def _launch_live_process_with_fallback(
        self,
        target_state: SwapState,
        binary: str,
        model_path: Path,
    ) -> LlamaServerProcess | None:
        """Start ``llama-server`` with VRAM-safe GPU offload and automatic hybrid/CPU fallback."""
        candidates: list[tuple[str, list[str]]] = []
        if target_state == "HeavyGame_CPU":
            cpu_st = self.cpu_monitor.last_status or self.cpu_monitor.sample()
            candidates.append(
                (
                    "cpu",
                    LlamaServerProcess.build_cpu_live_args(
                        model_path=model_path,
                        port=self.config.live_port,
                        binary=binary,
                        threads=cpu_st.recommended_threads,
                        ctx_size=self.config.cpu_ctx_size,
                    ),
                )
            )
        else:
            slot_dir = self.stager.slot_dir(target_state)
            slot_dir.mkdir(parents=True, exist_ok=True)
            ngl = self._compute_live_gpu_layers(model_path, target_state)
            candidates.append(
                (
                    f"gpu(ngl={ngl})",
                    LlamaServerProcess.build_live_args(
                        model_path=model_path,
                        port=self.config.live_port,
                        slot_save_path=slot_dir,
                        binary=binary,
                        n_gpu_layers=ngl,
                        ctx_size=self.config.live_ctx_size,
                        kv_cache_type="q8_0",
                        threads=DEFAULT_DESKTOP_HYBRID_THREADS if ngl < 99 else None,
                    ),
                )
            )
            if self._subprocess_factory is None:
                if ngl > 10:
                    candidates.append(
                        (
                            "hybrid-safe(ngl=10)",
                            LlamaServerProcess.build_live_args(
                                model_path=model_path,
                                port=self.config.live_port,
                                slot_save_path=slot_dir,
                                binary=binary,
                                n_gpu_layers=10,
                                ctx_size=min(self.config.live_ctx_size, 8192),
                                kv_cache_type="q8_0",
                                threads=DEFAULT_DESKTOP_HYBRID_THREADS,
                            ),
                        )
                    )
                if ngl > 0:
                    cpu_st = self.cpu_monitor.last_status or self.cpu_monitor.sample()
                    candidates.append(
                        (
                            "cpu-fallback",
                            LlamaServerProcess.build_cpu_live_args(
                                model_path=model_path,
                                port=self.config.live_port,
                                binary=binary,
                                threads=max(4, cpu_st.recommended_threads),
                                ctx_size=self.config.cpu_ctx_size,
                            ),
                        )
                    )

        for idx, (mode_label, args) in enumerate(candidates):
            if idx > 0:
                await self._cleanup_stale_port_server()
            proc = LlamaServerProcess(
                args,
                self.config.live_port,
                subprocess_factory=self._subprocess_factory,
            )
            logger.info(
                "Starting llama-server (%s, %s) on port %d with model %s",
                target_state,
                mode_label,
                self.config.live_port,
                model_path,
            )
            try:
                await proc.start()
            except Exception:
                logger.warning(
                    "Failed spawning llama-server (%s, %s)",
                    target_state,
                    mode_label,
                    exc_info=True,
                )
                continue

            if self._subprocess_factory is not None:
                return proc

            if await self._wait_for_live_health(proc, timeout_s=18.0):
                return proc

            err_tail = await proc.read_stderr_snippet()
            rc = getattr(proc._process, "returncode", None) if proc._process is not None else None
            logger.warning(
                "llama-server (%s, %s) failed startup/health check (rc=%s)%s",
                target_state,
                mode_label,
                rc,
                f": {err_tail}" if err_tail else "",
            )
            await proc.stop()

        return None

    async def _recover_live_server_locked(self) -> bool:
        """Attempt a single on-demand restart of ``llama-server`` while holding ``gpu_model_lock``."""
        target_state: SwapState = (
            self._state
            if self._state in ("Desktop_3B", "Gaming_1_5B", "HeavyGame_CPU")
            else "Desktop_3B"
        )
        binary = self._resolve_binary()
        model_path = self._resolve_live_model_path(target_state)
        if binary is None or model_path is None:
            self._is_mock = True
            self._mock_reason = "model_missing"
            return False

        if self._live_process is not None:
            await self._live_process.stop()
            self._live_process = None
        await self._cleanup_stale_port_server()

        free_mb, total_mb, other_mb = await self._query_vram_once()
        if free_mb is not None:
            self._vram_free_mb = free_mb
        if total_mb is not None:
            self._vram_total_mb = total_mb
        if other_mb is not None:
            self._other_vram_mb = other_mb

        proc = await self._launch_live_process_with_fallback(target_state, binary, model_path)
        if proc is None:
            self._is_mock = True
            self._mock_reason = "server_error"
            await self._publish_telemetry()
            return False

        self._live_process = proc
        self._live_started_at = time.monotonic()
        self._is_mock = False
        self._mock_reason = "none"
        self._state = target_state
        await self._publish_telemetry()
        return True

    async def _swap_to(self, target_state: SwapState) -> None:
        if target_state not in ("Desktop_3B", "Gaming_1_5B", "HeavyGame_CPU", "Paused_HeavyLoad"):
            return
        async with self._swap_lock:
            if target_state == "Paused_HeavyLoad":
                if self._state == "Paused_HeavyLoad" and self._live_process is None:
                    return
                await self._acquire_gpu_lock_for_swap()
                try:
                    await self._notify_state_change("Paused_HeavyLoad")
                    if self._live_process is not None:
                        await self._live_process.stop()
                        self._live_process = None
                    self._state = "Paused_HeavyLoad"
                    await self._publish_telemetry()
                finally:
                    if self.bus.gpu_model_lock.locked():
                        self.bus.gpu_model_lock.release()
                return

            if self._state == target_state and (self._live_process is not None or self._is_mock):
                if self._live_process is not None and self._live_process.is_running:
                    return
                binary = self._resolve_binary()
                model_path = self._resolve_live_model_path(target_state)
                if binary is None or model_path is None:
                    self._is_mock = True
                    self._mock_reason = "model_missing"
                    await self._publish_telemetry()
                    return

            await self._acquire_gpu_lock_for_swap()
            try:
                prev_slot_file = (
                    "slot_1.5b.bin" if self._state == "Gaming_1_5B" else "slot_3b.bin"
                )
                prev_was_gpu = self._state in ("Desktop_3B", "Gaming_1_5B")
                if target_state == "Gaming_1_5B":
                    self._state = "Swapping_To_1_5B"
                elif target_state == "HeavyGame_CPU":
                    self._state = "Swapping_To_CPU"
                else:
                    self._state = "Swapping_To_3B"

                if self._live_process is not None and self._live_process.is_running:
                    if prev_was_gpu:
                        await self._post_slot_action("save", prev_slot_file)
                    await self._live_process.stop()
                    self._live_process = None

                # Release co-resident Qwen3-TTS VRAM ONLY before heavy-gaming CPU/paused states
                # (light fullscreen / screen shares / Gaming_1_5B leave plenty of VRAM for Qwen3-TTS)
                if target_state in ("HeavyGame_CPU", "Paused_HeavyLoad"):
                    await self._notify_state_change(target_state)

                if self._live_process is None:
                    await self._cleanup_stale_port_server()

                # Refresh free VRAM after stopping previous LLM & TTS so layer count is accurate
                if self._subprocess_factory is None:
                    free_mb, total_mb, other_mb = await self._query_vram_once()
                    if free_mb is not None:
                        self._vram_free_mb = free_mb
                    if total_mb is not None:
                        self._vram_total_mb = total_mb
                    if other_mb is not None:
                        self._other_vram_mb = other_mb

                binary = self._resolve_binary()
                model_path = self._resolve_live_model_path(target_state)
                if binary is not None and model_path is not None:
                    proc = await self._launch_live_process_with_fallback(
                        target_state, binary, model_path
                    )
                    if proc is not None:
                        self._live_process = proc
                        self._live_started_at = time.monotonic()
                        self._is_mock = False
                        self._mock_reason = "none"
                        if target_state in ("Desktop_3B", "Gaming_1_5B"):
                            target_slot_file = (
                                "slot_1.5b.bin" if target_state == "Gaming_1_5B" else "slot_3b.bin"
                            )
                            await self._post_slot_action("restore", target_slot_file)
                    else:
                        logger.warning(
                            "All llama-server launch attempts failed for %s; falling back temporarily",
                            target_state,
                        )
                        self._is_mock = True
                        self._mock_reason = "server_error"
                else:
                    logger.warning(
                        "Falling back to MockLLMEngine (%s): binary=%s model_path=%s",
                        target_state,
                        binary,
                        model_path,
                    )
                    self._is_mock = True
                    self._mock_reason = "model_missing"

                self._state = target_state
                if target_state in ("Desktop_3B", "Gaming_1_5B"):
                    await self._notify_state_change(target_state)
                await self._publish_telemetry()
            finally:
                if self.bus.gpu_model_lock.locked():
                    self.bus.gpu_model_lock.release()

    def can_run_dream(self) -> bool:
        if self._is_fullscreen:
            return False
        return self._meminfo_provider() > DREAM_MIN_MEM_AVAILABLE_GB

    async def ensure_dream_server(self) -> bool:
        if not self.can_run_dream():
            return False
        if self._dream_process is not None and self._dream_process.is_running:
            return True
        binary = self._resolve_binary()
        model_path = self._resolve_dream_model_path()
        if binary is None or model_path is None:
            return False
        args = LlamaServerProcess.build_dream_args(
            model_path=model_path,
            port=self.config.dream_port,
            binary=binary,
        )
        proc = LlamaServerProcess(
            args,
            self.config.dream_port,
            subprocess_factory=self._subprocess_factory,
        )
        await proc.start()
        self._dream_process = proc
        await self._publish_telemetry(dream_state="idle")
        return True

    async def stop_dream_server(self) -> None:
        if self._dream_process is not None:
            await self._dream_process.stop()
            self._dream_process = None
            await self._publish_telemetry(
                dream_state="idle (cloud)" if self.config.dream_backend == "cloud" else "sleeping"
            )

    async def _post_dream_http(
        self,
        payload: dict[str, Any],
        timeout_s: float,
    ) -> dict[str, Any]:
        url = f"http://127.0.0.1:{self.config.dream_port}/v1/chat/completions"
        session = self._get_session()
        async with session.post(
            url,
            json=payload,
            timeout=aiohttp.ClientTimeout(total=timeout_s),
        ) as resp:
            resp.raise_for_status()
            return await resp.json()

    async def request_dream_completion(
        self,
        messages: list[dict[str, Any]],
        json_schema: dict[str, Any] | None = None,
        *,
        timeout_s: float = 60.0,
    ) -> dict[str, Any] | str | None:
        if self.bus.dream_abort_event.is_set():
            await self._publish_telemetry(dream_state="aborted")
            return None

        payload: dict[str, Any] = {
            "model": self.config.dream_model_name,
            "messages": messages,
            "stream": False,
            "temperature": 0.2,
        }
        if json_schema is not None:
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": "dream_schema",
                    "strict": True,
                    "schema": json_schema,
                },
            }

        await self._publish_telemetry(dream_state="dreaming")
        http_task = asyncio.create_task(self._post_dream_http(payload, timeout_s))
        abort_task = asyncio.create_task(self.bus.dream_abort_event.wait())

        try:
            done, _ = await asyncio.wait(
                {http_task, abort_task},
                return_when=asyncio.FIRST_COMPLETED,
            )
            if abort_task in done or self.bus.dream_abort_event.is_set():
                http_task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await http_task
                await self._publish_telemetry(dream_state="aborted")
                return None

            abort_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await abort_task

            data = await http_task
        except aiohttp.ClientError:
            await self._publish_telemetry(dream_state="offline")
            return None
        except Exception:
            logger.exception("Dream completion request failed")
            await self._publish_telemetry(dream_state="error")
            return None

        await self._publish_telemetry(dream_state="idle")
        choices = data.get("choices") or []
        if not choices:
            return None
        content = choices[0].get("message", {}).get("content", "")
        if json_schema is not None and isinstance(content, str):
            try:
                return json.loads(content)
            except json.JSONDecodeError:
                return None
        return content

    async def _resolve_profile_context(self) -> str:
        if self._profile_provider is None:
            return ""
        try:
            res = self._profile_provider()
            if asyncio.iscoroutine(res) or isinstance(res, Awaitable):
                res = await res
            return str(res or "").strip()
        except Exception:
            logger.exception("profile_provider raised while resolving user profile")
            return ""

    async def _resolve_memory_context(self, event: UserInputEvent) -> str:
        if self._memory_provider is None:
            return ""
        try:
            res = self._memory_provider(event)
            if asyncio.iscoroutine(res) or isinstance(res, Awaitable):
                res = await res
            if res is None:
                return ""
            if isinstance(res, list):
                return "\n".join(str(item) for item in res if item)
            return str(res)
        except Exception:
            logger.exception("memory_provider raised while resolving context")
            return ""

    async def _run_local_memory_search(self, query: str) -> str:
        if self._memory_search_provider is None:
            return "Memory search tool unavailable."
        try:
            res = self._memory_search_provider(query)
            if asyncio.iscoroutine(res) or isinstance(res, Awaitable):
                res = await res
            return str(res or "No matching memories found.").strip()
        except Exception:
            logger.exception("memory_search_provider raised for query=%r", query)
            return "Memory search failed."

    def _trim_history_for_budget(self) -> list[dict[str, str]]:
        token_budget = (
            MAX_HISTORY_TOKENS_CPU
            if self._state == "HeavyGame_CPU"
            else MAX_HISTORY_TOKENS_GPU
        )
        selected: list[dict[str, str]] = []
        used = 0
        for msg in reversed(self._history[-MAX_HISTORY_MESSAGES:]):
            cost = _estimate_tokens(msg.get("content", "")) + 6
            if used + cost > token_budget and selected:
                break
            selected.append(msg)
            used += cost
        selected.reverse()
        return selected

    def set_discord_vc_opening_hooks(
        self,
        wait_fn: Callable[..., Awaitable[bool]] | None,
        speech_ts_fn: Callable[[], float] | None = None,
    ) -> None:
        """Attach VoicePipeline opening-detection hooks so VC replies wait for natural pauses."""
        self._discord_vc_opening_cb = wait_fn
        self._discord_vc_speech_ts_fn = speech_ts_fn

    def _append_discord_vc_history(self, role: str, content: str) -> None:
        cleaned = (content or "").strip()
        if not cleaned:
            return
        self._discord_vc_history.append({"role": role, "content": cleaned})
        if len(self._discord_vc_history) > MAX_DISCORD_VC_HISTORY:
            self._discord_vc_history = self._discord_vc_history[-MAX_DISCORD_VC_HISTORY:]

    def should_consider_discord_vc_reply(
        self, text: str, *, now: float | None = None
    ) -> tuple[bool, bool]:
        """Decide whether a Discord VC utterance should ask the LLM to speak or stay quiet.

        Returns ``(should_call_llm, is_direct_address)``:
        - Direct address (mentions AI/bot/neko/starry/etc.) always triggers an immediate reply.
        - Very short filler banter (< 3 words without '?') is quietly logged without replying.
        - Unprompted chime-ins obey ``DISCORD_VC_CHIME_COOLDOWN_S`` to avoid spamming VC.
        """
        cleaned = (text or "").strip()
        if not cleaned:
            return False, False
        if _DISCORD_VC_DIRECT_ADDRESS_RE.search(cleaned):
            return True, True
        words = cleaned.split()
        if len(words) < 3 and "?" not in cleaned:
            return False, False
        ts = time.monotonic() if now is None else float(now)
        if self._last_discord_vc_reply_ts > 0.0 and (
            ts - self._last_discord_vc_reply_ts
        ) < DISCORD_VC_CHIME_COOLDOWN_S:
            return False, False
        return True, False

    def _build_chat_messages(
        self,
        user_text: str,
        *,
        profile_context: str = "",
        memory_context: str = "",
        source: str = "text",
        lang_hint: str = "mixed",
        include_history: bool = True,
        direct_address: bool = False,
    ) -> list[dict[str, Any]]:
        now_str = time.strftime("%A, %Y-%m-%d %H:%M")
        system_parts = [PEER_PERSONA_SYSTEM_PROMPT, f"[CURRENT_LOCAL_TIME] {now_str}"]
        if profile_context.strip():
            system_parts.append(f"[USER_PROFILE]\n{profile_context.strip()}")
        if memory_context.strip():
            system_parts.append(f"[MEMORY_CONTEXT]\n{memory_context.strip()}")
        if source == "voice":
            system_parts.append(
                "[VOICE_MODE] Reply in 1-3 punchy spoken sentences (<= 55 words), no markdown."
            )
        elif source == "discord_vc":
            if direct_address:
                system_parts.append(
                    "[DISCORD_VC_MODE] Someone in the user's live Discord voice call is talking "
                    "directly to you. Reply out loud in 1-2 punchy, witty spoken sentences "
                    "(<= 45 words), no markdown."
                )
            else:
                system_parts.append(
                    "[DISCORD_VC_MODE] You are hanging out in a chaotic live Discord voice call. "
                    "Friends are chatting among themselves. Stay quiet most of the time: if they "
                    "are NOT talking to you and you do not have a genuinely funny, helpful, or "
                    "clutch 1-sentence chime-in, output ONLY the exact token [SKIP] and nothing "
                    "else. If you DO speak, keep it to 1-2 short spoken sentences (<= 40 words), "
                    "no markdown."
                )
        effective_lang = _infer_user_lang_quick(user_text, lang_hint)
        if effective_lang == "fr":
            system_parts.append(
                "[USER_LANG_LOCK] fr — IMPORTANT: The user's current message is in French. "
                "Reply strictly in French (do not switch to English)."
            )
        else:
            system_parts.append(
                "[USER_LANG_LOCK] en — IMPORTANT: The user's current message is in English. "
                "Reply strictly in English (ignore any French memory notes or earlier VC chatter)."
            )

        messages: list[dict[str, Any]] = [
            {"role": "system", "content": "\n\n".join(system_parts)}
        ]
        if include_history:
            if source == "discord_vc":
                messages.extend(self._discord_vc_history[-MAX_DISCORD_VC_HISTORY:])
            else:
                messages.extend(self._trim_history_for_budget())
        content = f"[Discord VC] {user_text}" if source == "discord_vc" else user_text
        messages.append({"role": "user", "content": content})
        return messages

    def _append_history(self, role: str, content: str) -> None:
        cleaned = (content or "").strip()
        if not cleaned:
            return
        self._history.append({"role": role, "content": cleaned})
        if len(self._history) > MAX_HISTORY_MESSAGES:
            self._history = self._history[-MAX_HISTORY_MESSAGES:]

    async def _notify_assistant_turn(self, text: str, turn_id: str) -> None:
        cleaned = re.sub(r"\[(?:emote:[a-zA-Z0-9_-]+|fr|en)\]", "", text or "").strip()
        if not cleaned or self._assistant_turn_callback is None:
            return
        try:
            res = self._assistant_turn_callback(cleaned, turn_id)
            if asyncio.iscoroutine(res) or isinstance(res, Awaitable):
                await res
        except Exception:
            logger.debug("assistant_turn_callback raised", exc_info=True)

    async def _stream_live_completion(
        self,
        messages: list[dict[str, Any]],
        turn_id: str,
        *,
        allow_tools: bool = True,
        max_tokens: int = 480,
        temperature: float = 0.45,
        emit_final_marker: bool = True,
        suppress_skip_token: bool = False,
        defer_publish: bool = False,
    ) -> tuple[str, list[tuple[str, str, dict[str, Any]]]]:
        """Stream OpenAI-compatible SSE chunks from Port 8081 and return text + parsed tool calls."""
        url = f"http://127.0.0.1:{self.config.live_port}/v1/chat/completions"
        payload: dict[str, Any] = {
            "model": self._resolve_live_model_name(self._state),
            "messages": messages,
            "stream": True,
            "temperature": temperature,
            "top_p": 0.9,
            "top_k": 40,
            "min_p": 0.05,
            "repeat_penalty": 1.08,
            "presence_penalty": 0.15,
            "max_tokens": int(max_tokens),
        }
        if allow_tools:
            payload["tools"] = LOCAL_ROUTER_TOOLS
            payload["tool_choice"] = "auto"

        session = self._get_session()
        full_text_parts: list[str] = []
        tool_accumulators: dict[int, dict[str, str]] = {}
        think_stripper = _ThinkStripper()
        skip_buf: str = ""
        skip_decided: bool = not suppress_skip_token
        skip_suppressed: bool = False

        async def _emit_visible(piece: str) -> None:
            nonlocal skip_buf, skip_decided, skip_suppressed
            if not piece or defer_publish:
                return
            if skip_decided:
                if not skip_suppressed:
                    await self.bus.publish(
                        LlmTokenChunkEvent(
                            delta_text=piece,
                            turn_id=turn_id,
                            is_final=False,
                        )
                    )
                return

            skip_buf += piece
            stripped = skip_buf.lstrip()
            if not stripped:
                return
            upper = stripped.upper()
            if upper.startswith("[SKIP]"):
                skip_decided = True
                skip_suppressed = True
                return
            # Keep buffering only while prefix could still spell "[SKIP]" or "SKIP"
            if (
                ("[SKIP]".startswith(upper) or "SKIP".startswith(upper))
                and len(stripped) < 10
            ):
                return
            skip_decided = True
            skip_suppressed = False
            await self.bus.publish(
                LlmTokenChunkEvent(
                    delta_text=skip_buf,
                    turn_id=turn_id,
                    is_final=False,
                )
            )
            skip_buf = ""

        async with session.post(
            url,
            json=payload,
            timeout=aiohttp.ClientTimeout(total=60.0),
        ) as resp:
            resp.raise_for_status()
            while True:
                raw_line = await resp.content.readline()
                if not raw_line:
                    break
                line = raw_line.decode("utf-8", errors="ignore").strip()
                if not line or not line.startswith("data:"):
                    continue
                data_str = line[5:].strip()
                if data_str == "[DONE]":
                    break
                try:
                    chunk_obj = json.loads(data_str)
                except json.JSONDecodeError:
                    continue

                choices = chunk_obj.get("choices") or []
                if not choices:
                    continue
                delta = choices[0].get("delta") or {}

                delta_content = delta.get("content")
                if delta_content:
                    visible = think_stripper.feed(delta_content, is_final=False)
                    if visible:
                        full_text_parts.append(visible)
                        await _emit_visible(visible)

                for tc in delta.get("tool_calls") or []:
                    idx = int(tc.get("index", 0))
                    acc = tool_accumulators.setdefault(
                        idx, {"id": f"call_{idx}", "name": "", "arguments": ""}
                    )
                    if tc.get("id"):
                        acc["id"] = str(tc["id"])
                    fn = tc.get("function") or {}
                    if fn.get("name"):
                        acc["name"] = fn["name"]
                    if fn.get("arguments"):
                        acc["arguments"] += fn["arguments"]

        tail = think_stripper.feed("", is_final=True)
        if tail:
            full_text_parts.append(tail)
            await _emit_visible(tail)

        full_text = "".join(full_text_parts)
        if defer_publish:
            if suppress_skip_token and _DISCORD_VC_SKIP_RE.match(full_text):
                return "[SKIP]", []
            return full_text, []

        if not skip_decided:
            if _DISCORD_VC_SKIP_RE.match(skip_buf) or _DISCORD_VC_SKIP_RE.match(full_text):
                skip_suppressed = True
            elif skip_buf:
                await self.bus.publish(
                    LlmTokenChunkEvent(
                        delta_text=skip_buf, turn_id=turn_id, is_final=False
                    )
                )
            skip_decided = True

        if skip_suppressed:
            return "[SKIP]", []

        parsed_tools: list[tuple[str, str, dict[str, Any]]] = []
        for idx in sorted(tool_accumulators):
            acc = tool_accumulators[idx]
            name = acc["name"].strip()
            if not name:
                continue
            raw_args = acc["arguments"].strip() or "{}"
            try:
                args = json.loads(raw_args)
            except json.JSONDecodeError:
                args = {"raw": raw_args}
            if not isinstance(args, dict):
                args = {"value": args}
            parsed_tools.append((acc["id"], name, args))

        if emit_final_marker and (full_text_parts or not parsed_tools):
            await self.bus.publish(
                LlmTokenChunkEvent(delta_text="", turn_id=turn_id, is_final=True)
            )

        return full_text, parsed_tools

    async def _emit_spoken_ack(
        self,
        tool_name: str,
        args: Mapping[str, Any],
        *,
        user_text: str,
        lang_hint: str,
        turn_id: str,
    ) -> str:
        """Guarantee an immediate natural spoken/text ack whenever a cloud tool is dispatched."""
        lang = _infer_user_lang_quick(user_text, lang_hint)
        ack = str(args.get("spoken_ack") or "").strip()
        if not ack:
            if tool_name == "delegate_project":
                ack = (
                    "C'est parti, je lance ça en arrière-plan et je te préviens dès que c'est prêt."
                    if lang == "fr"
                    else "On it, running that in the background—I'll let you know as soon as it's ready."
                )
            else:
                ack = (
                    "Attends deux secondes, je regarde ça..."
                    if lang == "fr"
                    else "Hold on a sec, let me check that..."
                )
        if not ack.lower().startswith("[emote:"):
            emote = "confident" if tool_name == "delegate_project" else "thinking"
            ack = f"[emote:{emote}] {ack}"
        await self.bus.publish(LlmTokenChunkEvent(delta_text=ack, turn_id=turn_id, is_final=False))
        await self.bus.publish(LlmTokenChunkEvent(delta_text="", turn_id=turn_id, is_final=True))
        return ack

    async def _emit_mock_reply(self, event: UserInputEvent, memory_context: str) -> None:
        result = self.mock_engine.generate_reply(
            event.text,
            lang_hint=event.lang_hint,
            source=event.source,
            memory_context=memory_context,
        )
        for chunk in result.chunks:
            await self.bus.publish(
                LlmTokenChunkEvent(delta_text=chunk, turn_id=event.turn_id, is_final=False)
            )
        await self.bus.publish(
            LlmTokenChunkEvent(delta_text="", turn_id=event.turn_id, is_final=True)
        )
        full_text = "".join(result.chunks)
        self._append_history("user", event.text)
        self._append_history("assistant", full_text)
        await self._notify_assistant_turn(full_text, event.turn_id)

        for tool_name, args in result.tool_calls:
            self._pending_turn_queries[event.turn_id] = (event.text, event.lang_hint)
            await self.bus.publish(
                ToolCallRequestedEvent(
                    tool_name=tool_name,
                    args=args,
                    turn_id=event.turn_id,
                )
            )

    async def _on_vad_speech_start(self, _event: VadSpeechStartEvent) -> None:
        if self._dream_state in ("dreaming", "dreaming (cloud)"):
            await self._publish_telemetry(dream_state="aborted")

    async def _on_user_input(self, event: UserInputEvent) -> None:
        self._active_chat_task = asyncio.current_task()
        profile_context = await self._resolve_profile_context()
        memory_context = await self._resolve_memory_context(event)

        # If paused due to heavy gaming (PlanetSide 2 pegging GPU+CPU), route directly to cloud agy!
        if self._state == "Paused_HeavyLoad":
            self._pending_turn_queries[event.turn_id] = (event.text, event.lang_hint)
            lang = _infer_user_lang_quick(event.text, event.lang_hint)
            ack = await self._emit_spoken_ack(
                "ask_fast_brain",
                {
                    "spoken_ack": (
                        "Je suis en pause locale pour ton jeu, je passe directement par le cloud..."
                        if lang == "fr"
                        else "Local brain is paused for your game, routing straight to cloud..."
                    )
                },
                user_text=event.text,
                lang_hint=event.lang_hint,
                turn_id=event.turn_id,
            )
            self._append_history("user", event.text)
            self._append_history("assistant", ack)
            await self.bus.publish(
                ToolCallRequestedEvent(
                    tool_name="ask_fast_brain",
                    args={"query": event.text, "lang": lang},
                    turn_id=event.turn_id,
                )
            )
            return

        is_discord_vc = event.source == "discord_vc"
        direct_vc_address = False
        vc_baseline_speech_ts: float | None = None
        if is_discord_vc:
            if self._discord_vc_speech_ts_fn is not None:
                vc_baseline_speech_ts = self._discord_vc_speech_ts_fn()
            should_call, direct_vc_address = self.should_consider_discord_vc_reply(event.text)
            if not should_call:
                self._append_discord_vc_history("user", f"[Discord VC] {event.text}")
                logger.debug("Discord VC listener staying quiet (cooldown/banter): %r", event.text)
                return

        messages = self._build_chat_messages(
            event.text,
            profile_context=profile_context,
            memory_context=memory_context,
            source=event.source,
            lang_hint=event.lang_hint,
            direct_address=direct_vc_address,
        )
        max_toks = 160 if is_discord_vc else (220 if event.source == "voice" else 480)

        async with self.bus.gpu_model_lock:
            recovery_attempted = False
            if self._is_mock and self._mock_reason != "model_missing":
                recovery_attempted = True
                await self._recover_live_server_locked()

            if not self._is_mock:
                last_err: Exception | None = None
                for attempt in range(4):
                    try:
                        full_text, tool_calls = await self._stream_live_completion(
                            messages,
                            event.turn_id,
                            allow_tools=not is_discord_vc,
                            max_tokens=max_toks,
                            temperature=0.35 if is_discord_vc else 0.3,
                            emit_final_marker=False,
                            suppress_skip_token=(is_discord_vc and not direct_vc_address),
                            defer_publish=is_discord_vc,
                        )

                        if is_discord_vc:
                            if not full_text.strip() or _DISCORD_VC_SKIP_RE.match(full_text):
                                self._append_discord_vc_history("user", f"[Discord VC] {event.text}")
                                logger.info(
                                    "Discord VC listener chose [SKIP] for chatter: %r", event.text
                                )
                                return

                            # Wait for a natural conversational opening before speaking in VC!
                            if self._discord_vc_opening_cb is not None:
                                has_opening = await self._discord_vc_opening_cb(
                                    min_quiet_s=0.85 if direct_vc_address else 1.35,
                                    max_wait_s=3.5 if direct_vc_address else 2.4,
                                    yield_on_new_speech=not direct_vc_address,
                                    baseline_speech_ts=vc_baseline_speech_ts,
                                )
                                if not has_opening:
                                    self._append_discord_vc_history(
                                        "user", f"[Discord VC] {event.text}"
                                    )
                                    logger.info(
                                        "Discord VC listener yielded the floor (call still active)"
                                    )
                                    return

                            await self.bus.publish(
                                LlmTokenChunkEvent(
                                    delta_text=full_text,
                                    turn_id=event.turn_id,
                                    is_final=False,
                                )
                            )
                            await self.bus.publish(
                                LlmTokenChunkEvent(
                                    delta_text="",
                                    turn_id=event.turn_id,
                                    is_final=True,
                                )
                            )
                            self._append_discord_vc_history("user", f"[Discord VC] {event.text}")
                            self._append_discord_vc_history("assistant", full_text)
                            self._last_discord_vc_reply_ts = time.monotonic()
                            return

                        # Handle instant local `search_memory` inline (max 1 round)
                        local_searches = [tc for tc in tool_calls if tc[1] == "search_memory"]
                        cloud_calls = [tc for tc in tool_calls if tc[1] != "search_memory"]

                        if local_searches and not cloud_calls:
                            follow_messages = list(messages)
                            follow_messages.append(
                                {
                                    "role": "assistant",
                                    "content": full_text or None,
                                    "tool_calls": [
                                        {
                                            "id": tc_id,
                                            "type": "function",
                                            "function": {
                                                "name": tc_name,
                                                "arguments": json.dumps(tc_args, ensure_ascii=False),
                                            },
                                        }
                                        for tc_id, tc_name, tc_args in local_searches
                                    ],
                                }
                            )
                            for tc_id, _tc_name, tc_args in local_searches:
                                query_str = str(tc_args.get("query") or event.text)
                                search_result = await self._run_local_memory_search(query_str)
                                follow_messages.append(
                                    {
                                        "role": "tool",
                                        "tool_call_id": tc_id,
                                        "content": search_result,
                                    }
                                )
                            extra_text, second_tools = await self._stream_live_completion(
                                follow_messages,
                                event.turn_id,
                                allow_tools=True,
                                max_tokens=max_toks,
                                emit_final_marker=False,
                            )
                            full_text = f"{full_text}{extra_text}"
                            cloud_calls = [tc for tc in second_tools if tc[1] != "search_memory"]

                        # Safety net: if the façade promised "Hold on, let me check..." in plain
                        # text but forgot to emit the <tool_call> token, auto-dispatch ask_fast_brain
                        # so the lookup never stalls on Standby!
                        if not cloud_calls and _looks_like_dangling_lookup_ack(full_text):
                            now_date = time.strftime("%A, %Y-%m-%d")
                            inferred_lang = _infer_user_lang_quick(event.text, event.lang_hint)
                            logger.info(
                                "Detected dangling lookup promise without tool_call; "
                                "auto-dispatching ask_fast_brain for turn %s",
                                event.turn_id,
                            )
                            cloud_calls = [
                                (
                                    f"auto_fast_{event.turn_id[:8]}",
                                    "ask_fast_brain",
                                    {
                                        "query": f"{event.text.strip()} (Today is {now_date})",
                                        "lang": inferred_lang,
                                    },
                                )
                            ]

                        # Guarantee spoken ack filler when dispatching to cloud `agy`
                        if cloud_calls:
                            if full_text.strip():
                                await self.bus.publish(
                                    LlmTokenChunkEvent(
                                        delta_text="", turn_id=event.turn_id, is_final=True
                                    )
                                )
                            else:
                                _tc_id, first_name, first_args = cloud_calls[0]
                                full_text = await self._emit_spoken_ack(
                                    first_name,
                                    first_args,
                                    user_text=event.text,
                                    lang_hint=event.lang_hint,
                                    turn_id=event.turn_id,
                                )
                            self._pending_turn_queries[event.turn_id] = (
                                event.text,
                                event.lang_hint,
                            )
                        else:
                            await self.bus.publish(
                                LlmTokenChunkEvent(
                                    delta_text="", turn_id=event.turn_id, is_final=True
                                )
                            )

                        self._append_history(
                            "user",
                            f"[Discord VC] {event.text}" if is_discord_vc else event.text,
                        )
                        self._append_history("assistant", full_text)
                        if is_discord_vc and full_text.strip():
                            self._last_discord_vc_reply_ts = time.monotonic()
                        if not cloud_calls:
                            await self._notify_assistant_turn(full_text, event.turn_id)

                        for _tc_id, tool_name, args in cloud_calls:
                            await self.bus.publish(
                                ToolCallRequestedEvent(
                                    tool_name=tool_name,
                                    args=args,
                                    turn_id=event.turn_id,
                                )
                            )
                        return
                    except aiohttp.ClientResponseError as exc:
                        last_err = exc
                        if exc.status == 503 and attempt < 3:
                            await asyncio.sleep(1.2)
                            continue
                        break
                    except aiohttp.ClientConnectorError as exc:
                        last_err = exc
                        within_boot_grace = (
                            self._subprocess_factory is None
                            and (time.monotonic() - self._live_started_at) < 10.0
                        )
                        if (
                            within_boot_grace
                            and self._live_process is not None
                            and self._live_process.is_running
                            and attempt < 3
                        ):
                            await asyncio.sleep(0.6)
                            continue
                        if (
                            not recovery_attempted
                            and attempt < 3
                            and (
                                self._live_process is None
                                or not self._live_process.is_running
                                or self._subprocess_factory is None
                            )
                            and self._resolve_binary() is not None
                            and self._resolve_live_model_path(self._state) is not None
                        ):
                            recovery_attempted = True
                            logger.warning(
                                "Live llama-server on port %s unreachable (%s); attempting automatic restart",
                                self.config.live_port,
                                exc,
                            )
                            if await self._recover_live_server_locked():
                                continue
                        break
                    except aiohttp.ClientError as exc:
                        last_err = exc
                        break
                logger.warning(
                    "Live llama-server on port %s unreachable (%s); falling back to MockLLMEngine",
                    self.config.live_port,
                    last_err,
                )
                self._is_mock = True
                self._mock_reason = (
                    "server_error"
                    if (
                        self._resolve_binary() is not None
                        and self._resolve_live_model_path(self._state) is not None
                    )
                    else "model_missing"
                )
                await self._publish_telemetry()

            await self._emit_mock_reply(event, memory_context)

    async def _on_tool_result_ready(self, event: ToolResultReadyEvent) -> None:
        if event.status == "cancelled":
            self._pending_turn_queries.pop(event.turn_id, None)
            return

        # Fresh turn_id guarantees a clean new assistant bubble & reset tag parser
        base_id = event.turn_id or event.job_id
        reply_turn_id = f"{base_id}-reply-{event.job_id[:6]}"
        orig_query, orig_lang = self._pending_turn_queries.pop(event.turn_id, ("", "mixed"))

        # If paused for heavy gaming, deliver cloud result directly with 0 local CPU/GPU cost
        if self._state == "Paused_HeavyLoad":
            emote = "confident" if event.status == "ok" else "unsure"
            direct = f"[emote:{emote}] {event.summary.strip() or 'Cloud task finished.'}"
            await self.bus.publish(
                LlmTokenChunkEvent(delta_text=direct, turn_id=reply_turn_id, is_final=False)
            )
            await self.bus.publish(
                LlmTokenChunkEvent(delta_text="", turn_id=reply_turn_id, is_final=True)
            )
            self._append_history("assistant", direct)
            await self._notify_assistant_turn(direct, reply_turn_id)
            return

        profile_context = await self._resolve_profile_context()
        prompt_lines = [
            f"Cloud brain `{event.tool_name}` returned (status: {event.status}).",
        ]
        if orig_query:
            prompt_lines.append(f"User's original request: {orig_query}")
        prompt_lines.append(f"Cloud result:\n{event.summary}")
        if event.artifact_md:
            prompt_lines.append(f"Artifact excerpt (full file opened in drawer):\n{event.artifact_md[:900]}")
        prompt_lines.append(
            "Now present this answer clearly and naturally in-character, matching the user's "
            "language. Start with `[emote:<id>]`. Do NOT call any tools."
        )
        resolved_tool_lang = _infer_user_lang_quick(orig_query, orig_lang)
        messages = self._build_chat_messages(
            "\n\n".join(prompt_lines),
            profile_context=profile_context,
            source="text",
            lang_hint=resolved_tool_lang,
        )

        async with self.bus.gpu_model_lock:
            if not self._is_mock:
                try:
                    full_text, _ = await self._stream_live_completion(
                        messages,
                        reply_turn_id,
                        allow_tools=False,  # Critical: never allow recursive tool loops!
                        max_tokens=560,
                        temperature=0.45,
                    )
                    if not full_text.strip():
                        fallback = f"[emote:confident] {event.summary.strip()}"
                        await self.bus.publish(
                            LlmTokenChunkEvent(
                                delta_text=fallback, turn_id=reply_turn_id, is_final=False
                            )
                        )
                        await self.bus.publish(
                            LlmTokenChunkEvent(delta_text="", turn_id=reply_turn_id, is_final=True)
                        )
                        full_text = fallback
                    self._append_history("assistant", full_text)
                    await self._notify_assistant_turn(full_text, reply_turn_id)
                    return
                except aiohttp.ClientError:
                    logger.warning(
                        "Live llama-server on port %s unreachable during tool callback; using MockLLMEngine",
                        self.config.live_port,
                    )
                    self._is_mock = True
                    await self._publish_telemetry()

            chunks = self.mock_engine.narrate_tool_result(event)
            for chunk in chunks:
                await self.bus.publish(
                    LlmTokenChunkEvent(delta_text=chunk, turn_id=reply_turn_id, is_final=False)
                )
            await self.bus.publish(
                LlmTokenChunkEvent(delta_text="", turn_id=reply_turn_id, is_final=True)
            )
            full_mock = "".join(chunks)
            self._append_history("assistant", full_mock)
            await self._notify_assistant_turn(full_mock, reply_turn_id)


__all__ = [
    "CpuHeadroomMonitor",
    "CpuHeadroomStatus",
    "DEFAULT_LOCK_WAIT_S",
    "DEFAULT_UPGRADE_DEBOUNCE_S",
    "DREAM_MIN_MEM_AVAILABLE_GB",
    "LOCAL_ROUTER_TOOLS",
    "LlamaServerProcess",
    "LocalCognitiveFacadeRouterTools",
    "LocalLLMManager",
    "MAX_SHM_CAP_BYTES",
    "MODEL_FAMILY_PRESETS",
    "MockGenerationResult",
    "MockLLMEngine",
    "PEER_PERSONA_SYSTEM_PROMPT",
    "ShmModelStager",
    "SwapState",
    "VRAM_BOOT_DESKTOP_MB",
    "VRAM_DOWNGRADE_MB",
    "VRAM_HEAVY_OTHER_MB",
    "VRAM_LIGHT_OTHER_MB",
    "VRAM_UPGRADE_MB",
    "read_mem_available_gb",
]
