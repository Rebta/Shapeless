"""Obsidian Synaptic Memory Graph, fast spreading-activation retrieval, and 14B Dream Gardener."""
from __future__ import annotations

import asyncio
import inspect
import json
import logging
import os
import re
import sqlite3
import tempfile
import threading
import time
import unicodedata
import zlib
from collections import deque
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, TypeAlias

import numpy as np
import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer

from ai_companion.bus import AIBus, AIConfig, TelemetryUpdateEvent, UserInputEvent

logger = logging.getLogger(__name__)

EMBEDDING_DIM = 384
MAX_OUTGOING_LINKS = 6
ENTITY_MERGE_THRESHOLD = 0.85
ONNX_ENTITY_MERGE_THRESHOLD = 0.90
DECAY_HALF_LIFE_DAYS = 14.0
ARCHIVE_SALIENCE_THRESHOLD = 0.15
DEFAULT_SIMILARITY_THRESHOLD = 0.45
ONNX_SIMILARITY_THRESHOLD = 0.74
HOP_0_TOP_K = 5
HOP_1_DECAY_FACTOR = 0.60
HOP_2_DECAY_FACTOR = 0.36
DREAM_MIN_PENDING_TURNS = 4
DREAM_OLDEST_TURN_AGE_S = 300.0
DREAM_MIN_IDLE_S = 25.0
DREAM_MIN_RAM_GB = 12.0

VAULT_FOLDERS: tuple[str, ...] = (
    "00_Core_Identity",
    "01_Projects",
    "02_People_And_Social",
    "03_Interests",
    "04_Episodic_Logs",
)
GARDENER_FOLDERS: tuple[str, ...] = (
    "00_Core_Identity",
    "01_Projects",
    "02_People_And_Social",
    "03_Interests",
)
NODE_TYPES: tuple[str, ...] = ("fact", "project", "preference", "person", "goal")

SYNAPTIC_GARDENER_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["upsert_nodes", "add_edges", "reinforce_ids", "episodic_summary"],
    "properties": {
        "upsert_nodes": {
            "type": "array",
            "maxItems": 4,
            "items": {
                "type": "object",
                "required": ["id", "folder", "title", "type", "salience", "summary", "tags"],
                "properties": {
                    "id": {"type": "string", "pattern": "^[a-z0-9_-]{3,48}$"},
                    "folder": {
                        "enum": [
                            "00_Core_Identity",
                            "01_Projects",
                            "02_People_And_Social",
                            "03_Interests",
                        ]
                    },
                    "title": {"type": "string"},
                    "type": {"enum": ["fact", "project", "preference", "person", "goal"]},
                    "salience": {"type": "number", "minimum": 0.1, "maximum": 1.0},
                    "summary": {"type": "string", "maxLength": 420},
                    "tags": {"type": "array", "items": {"type": "string"}, "maxItems": 6},
                },
            },
        },
        "add_edges": {
            "type": "array",
            "maxItems": 8,
            "items": {
                "type": "object",
                "required": ["source_id", "target_id", "weight", "relation"],
                "properties": {
                    "source_id": {"type": "string"},
                    "target_id": {"type": "string"},
                    "weight": {"type": "number", "minimum": 0.2, "maximum": 1.0},
                    "relation": {"type": "string", "maxLength": 32},
                },
            },
        },
        "reinforce_ids": {"type": "array", "items": {"type": "string"}},
        "episodic_summary": {"type": "string", "maxLength": 300},
    },
}

_FRONTMATTER_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*(?:\n(.*))?\Z", re.DOTALL)
_WIKILINK_RE = re.compile(r"^\s*[-*]\s*\[\[([^\]|#]+)(?:\|[^\]]+)?\]\]\s*(?:\(([^)]*)\))?\s*$")
_WEIGHT_RE = re.compile(r"weight\s*:\s*([0-9]+(?:\.[0-9]+)?)", re.IGNORECASE)
_REL_RE = re.compile(r"(?:rel|relation)\s*:\s*([^,)]+)", re.IGNORECASE)
_TOKEN_RE = re.compile(r"[a-z0-9_]+")
_SLUG_INVALID_RE = re.compile(r"[^a-z0-9_-]+")


class GardenerUpsertNode(BaseModel):
    """Validated node upsert entry from the 14B Dream Gardener."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[a-z0-9_-]{3,48}$")
    folder: Literal[
        "00_Core_Identity",
        "01_Projects",
        "02_People_And_Social",
        "03_Interests",
    ]
    title: str = Field(min_length=1)
    type: Literal["fact", "project", "preference", "person", "goal"]
    salience: float = Field(ge=0.1, le=1.0)
    summary: str = Field(max_length=420)
    tags: list[str] = Field(default_factory=list, max_length=6)


class GardenerAddEdge(BaseModel):
    """Validated synaptic edge entry from the 14B Dream Gardener."""

    model_config = ConfigDict(extra="forbid")

    source_id: str = Field(min_length=1)
    target_id: str = Field(min_length=1)
    weight: float = Field(ge=0.2, le=1.0)
    relation: str = Field(min_length=1, max_length=32)


class SynapticGraphGardenerDelta(BaseModel):
    """Strict structured output schema returned by the 14B Dream Gardener."""

    model_config = ConfigDict(extra="forbid")

    upsert_nodes: list[GardenerUpsertNode] = Field(default_factory=list, max_length=4)
    add_edges: list[GardenerAddEdge] = Field(default_factory=list, max_length=8)
    reinforce_ids: list[str] = Field(default_factory=list)
    episodic_summary: str = Field(default="", max_length=300)


DreamLLMFn: TypeAlias = Callable[
    [list[dict[str, str]], dict[str, Any]],
    Mapping[str, Any] | str | Awaitable[Mapping[str, Any] | str],
]


@dataclass(slots=True)
class SynapticEdge:
    """Directed weighted wikilink connection between two Obsidian memory nodes."""

    target_id: str
    weight: float = 0.5
    relation: str = "related_to"


@dataclass(slots=True)
class MemoryNode:
    """In-memory representation of a single Obsidian Markdown memory node."""

    id: str
    folder: str
    title: str
    type: str = "fact"
    salience: float = 0.5
    decay_exempt: bool = False
    last_activated: str = ""
    activation_count: int = 1
    lang: str = "mixed"
    tags: list[str] = field(default_factory=list)
    summary: str = ""
    links: list[SynapticEdge] = field(default_factory=list)
    file_path: Path | None = None


@dataclass(frozen=True, slots=True)
class MemorySnippet:
    """Ranked memory snippet returned by 2-hop Spreading Activation retrieval."""

    id: str
    title: str
    folder: str
    type: str
    score: float
    salience: float
    summary: str
    tags: tuple[str, ...] = ()
    hop: int = 0
    estimated_tokens: int = 0

    def to_prompt_line(self) -> str:
        """Render a compact single-line snippet suitable for ``[MEMORY_CONTEXT]``."""
        clean_summary = " ".join(self.summary.split())
        tag_part = f" tags={','.join(self.tags[:4])}" if self.tags else ""
        return f"- [{self.id}] {self.title} ({self.folder}/{self.type}{tag_part}): {clean_summary}"


@dataclass(frozen=True, slots=True)
class PendingTurn:
    """Raw conversation turn buffered for asynchronous Dream Gardener consolidation."""

    role: str
    text: str
    timestamp: float = field(default_factory=time.time)
    lang_hint: str = "mixed"
    turn_id: str = ""


@dataclass(frozen=True, slots=True)
class DreamGuardStatus:
    """Diagnostic result of checking all 4 Dream Gardener trigger guards."""

    allowed: bool
    reason: str
    pending_count: int
    oldest_turn_age_s: float
    idle_seconds: float
    is_gaming: bool
    mem_available_gb: float


@dataclass(frozen=True, slots=True)
class DreamCycleResult:
    """Outcome summary of one ``run_dream_cycle`` invocation."""

    ran: bool
    aborted: bool
    reason: str
    merged_ids: tuple[str, ...] = ()
    created_ids: tuple[str, ...] = ()
    reinforced_ids: tuple[str, ...] = ()
    edges_added: int = 0
    episodic_log_path: str | None = None


@dataclass(frozen=True, slots=True)
class DecayReport:
    """Summary of one exponential salience decay pass across the Vault."""

    evaluated: int
    decayed: int
    archived: tuple[str, ...] = ()
    exempt_skipped: int = 0


def _utc_now_iso(ts: datetime | float | None = None) -> str:
    """Format a UTC timestamp as ``YYYY-MM-DDTHH:MM:SSZ``."""
    if ts is None:
        dt = datetime.now(timezone.utc)
    elif isinstance(ts, (int, float)):
        dt = datetime.fromtimestamp(float(ts), tz=timezone.utc)
    else:
        dt = ts if ts.tzinfo is not None else ts.replace(tzinfo=timezone.utc)
        dt = dt.astimezone(timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso_datetime(value: Any) -> datetime:
    """Parse an ISO-8601 timestamp string or ``datetime`` into aware UTC ``datetime``."""
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, str) and value.strip():
        raw = value.strip()
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(raw)
            return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    return datetime.now(timezone.utc)


def _normalize_id(raw: str) -> str:
    """Normalize an arbitrary string or filename stem into a valid lowercase node ID."""
    lowered = unicodedata.normalize("NFKD", raw).encode("ascii", "ignore").decode("ascii").lower()
    slug = _SLUG_INVALID_RE.sub("-", lowered.replace(" ", "-")).strip("-_")
    return slug[:48] or "node"


def _estimate_tokens(text: str) -> int:
    """Fast token estimate using ~4 chars/token as specified for budget capping."""
    if not text:
        return 0
    return max(1, (len(text) + 3) // 4)


def mem_available_gb(proc_meminfo_path: Path | str = "/proc/meminfo") -> float:
    """Read ``MemAvailable`` from ``/proc/meminfo`` and return free RAM in GiB."""
    path = Path(proc_meminfo_path)
    try:
        content = path.read_text(encoding="utf-8")
    except OSError:
        logger.warning("Unable to read %s; reporting 0.0 GB available", path)
        return 0.0
    for line in content.splitlines():
        if line.startswith("MemAvailable:"):
            parts = line.split()
            if len(parts) >= 2:
                try:
                    kb = float(parts[1])
                    return kb / (1024.0 * 1024.0)
                except ValueError:
                    return 0.0
    return 0.0


def atomic_write_text(path: Path, content: str) -> None:
    """Write ``content`` to ``path`` atomically via a same-directory temp file + ``os.replace``."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.stem}.",
        suffix=".tmp",
        dir=str(path.parent),
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, path)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def prune_outgoing_links(
    links: Iterable[SynapticEdge],
    *,
    self_id: str | None = None,
    max_links: int = MAX_OUTGOING_LINKS,
) -> list[SynapticEdge]:
    """Deduplicate, strip self-loops, and keep at most ``max_links`` highest-weight edges."""
    by_target: dict[str, SynapticEdge] = {}
    self_norm = self_id.lower() if self_id else None
    for edge in links:
        target = edge.target_id.strip()
        if not target:
            continue
        if self_norm is not None and target.lower() == self_norm:
            continue
        weight = max(0.0, min(1.0, float(edge.weight)))
        relation = (edge.relation or "related_to").strip()[:32] or "related_to"
        key = target.lower()
        existing = by_target.get(key)
        if existing is None or weight > existing.weight:
            by_target[key] = SynapticEdge(target_id=target, weight=weight, relation=relation)
    ranked = sorted(by_target.values(), key=lambda e: (-e.weight, e.target_id.lower()))
    return ranked[:max_links]


def parse_obsidian_markdown(
    text: str,
    *,
    file_path: Path | None = None,
    folder: str = "",
) -> MemoryNode:
    """Parse an Obsidian Markdown note with YAML frontmatter and ``## Synaptic Connections``."""
    meta: dict[str, Any] = {}
    body = text
    fm_match = _FRONTMATTER_RE.match(text)
    if fm_match:
        raw_yaml, remainder = fm_match.group(1), fm_match.group(2) or ""
        loaded = yaml.safe_load(raw_yaml)
        if isinstance(loaded, Mapping):
            meta = dict(loaded)
        body = remainder

    lines = body.splitlines()
    title = ""
    summary_lines: list[str] = []
    links: list[SynapticEdge] = []
    in_connections = False

    for line in lines:
        stripped = line.strip()
        if stripped.lower().startswith("## synaptic connections"):
            in_connections = True
            continue
        if in_connections:
            if stripped.startswith("## "):
                in_connections = False
                summary_lines.append(line)
                continue
            link_match = _WIKILINK_RE.match(line)
            if link_match:
                target_id = link_match.group(1).strip()
                attrs = link_match.group(2) or ""
                weight = 0.5
                relation = "related_to"
                w_match = _WEIGHT_RE.search(attrs)
                if w_match:
                    weight = float(w_match.group(1))
                r_match = _REL_RE.search(attrs)
                if r_match:
                    relation = r_match.group(1).strip()
                links.append(SynapticEdge(target_id=target_id, weight=weight, relation=relation))
            continue

        if not title and stripped.startswith("# "):
            title = stripped[2:].strip()
            continue
        summary_lines.append(line)

    stem_fallback = file_path.stem if file_path is not None else "node"
    node_id = str(meta.get("id") or "").strip() or _normalize_id(stem_fallback)
    if not folder and file_path is not None:
        folder = file_path.parent.name
    node_type = str(meta.get("type") or "fact").strip()
    if node_type not in NODE_TYPES:
        node_type = "fact"

    salience_raw = meta.get("salience", 0.5)
    try:
        salience = max(0.0, min(1.0, float(salience_raw)))
    except (TypeError, ValueError):
        salience = 0.5

    decay_exempt_raw = meta.get("decay_exempt")
    if decay_exempt_raw is None:
        decay_exempt = folder == "00_Core_Identity"
    else:
        decay_exempt = bool(decay_exempt_raw)

    last_activated = _utc_now_iso(_parse_iso_datetime(meta.get("last_activated")))
    try:
        activation_count = max(0, int(meta.get("activation_count", 1)))
    except (TypeError, ValueError):
        activation_count = 1

    lang = str(meta.get("lang") or "mixed").strip() or "mixed"
    raw_tags = meta.get("tags") or []
    if isinstance(raw_tags, str):
        tags = [t.strip() for t in raw_tags.split(",") if t.strip()]
    elif isinstance(raw_tags, Iterable):
        tags = [str(t).strip() for t in raw_tags if str(t).strip()]
    else:
        tags = []

    summary = "\n".join(summary_lines).strip()
    if not title:
        title = node_id

    return MemoryNode(
        id=node_id,
        folder=folder or "01_Projects",
        title=title,
        type=node_type,
        salience=salience,
        decay_exempt=decay_exempt,
        last_activated=last_activated,
        activation_count=activation_count,
        lang=lang,
        tags=tags,
        summary=summary,
        links=prune_outgoing_links(links, self_id=node_id),
        file_path=file_path,
    )


def render_obsidian_markdown(node: MemoryNode) -> str:
    """Serialize a ``MemoryNode`` into standard Obsidian Markdown with YAML frontmatter."""
    pruned_links = prune_outgoing_links(node.links, self_id=node.id)
    frontmatter: dict[str, Any] = {
        "id": node.id,
        "type": node.type,
        "salience": round(float(node.salience), 4),
        "decay_exempt": bool(node.decay_exempt),
        "last_activated": node.last_activated or _utc_now_iso(),
        "activation_count": int(node.activation_count),
        "lang": node.lang or "mixed",
        "tags": list(node.tags),
    }
    yaml_text = yaml.safe_dump(
        frontmatter,
        sort_keys=False,
        allow_unicode=True,
        default_flow_style=None,
    ).strip()

    parts = [
        "---",
        yaml_text,
        "---",
        "",
        f"# {node.title or node.id}",
        "",
    ]
    if node.summary.strip():
        parts.append(node.summary.strip())
        parts.append("")
    if pruned_links:
        parts.append("## Synaptic Connections")
        for edge in pruned_links:
            parts.append(f"- [[{edge.target_id}]] (weight: {edge.weight:.2f}, rel: {edge.relation})")
        parts.append("")
    return "\n".join(parts)


def _node_to_json_dict(node: MemoryNode) -> dict[str, Any]:
    """Serialize a ``MemoryNode`` into a self-contained JSON Memory Brain dict."""
    pruned_links = prune_outgoing_links(node.links, self_id=node.id)
    return {
        "id": node.id,
        "folder": node.folder,
        "title": node.title or node.id,
        "type": node.type,
        "salience": round(float(node.salience), 4),
        "decay_exempt": bool(node.decay_exempt),
        "last_activated": node.last_activated or _utc_now_iso(),
        "activation_count": int(node.activation_count),
        "lang": node.lang or "mixed",
        "tags": list(node.tags),
        "summary": node.summary.strip(),
        "links": [
            {
                "target_id": edge.target_id,
                "weight": round(float(edge.weight), 4),
                "relation": edge.relation,
            }
            for edge in pruned_links
        ],
    }


def _node_from_json_dict(
    data: Mapping[str, Any],
    *,
    file_path: Path | None = None,
) -> MemoryNode:
    """Deserialize a ``MemoryNode`` from a JSON Memory Brain node dict."""
    stem_fallback = file_path.stem if file_path is not None else "node"
    node_id = str(data.get("id") or "").strip() or _normalize_id(stem_fallback)
    folder = str(data.get("folder") or "01_Projects").strip() or "01_Projects"
    node_type = str(data.get("type") or "fact").strip()
    if node_type not in NODE_TYPES:
        node_type = "fact"
    try:
        salience = max(0.0, min(1.0, float(data.get("salience", 0.5))))
    except (TypeError, ValueError):
        salience = 0.5
    decay_exempt_raw = data.get("decay_exempt")
    decay_exempt = (folder == "00_Core_Identity") if decay_exempt_raw is None else bool(decay_exempt_raw)
    last_activated = _utc_now_iso(_parse_iso_datetime(data.get("last_activated")))
    try:
        activation_count = max(0, int(data.get("activation_count", 1)))
    except (TypeError, ValueError):
        activation_count = 1
    lang = str(data.get("lang") or "mixed").strip() or "mixed"
    raw_tags = data.get("tags") or []
    tags = [str(t).strip() for t in raw_tags if str(t).strip()] if isinstance(raw_tags, Iterable) and not isinstance(raw_tags, (str, bytes)) else []

    raw_links = data.get("links") or []
    links: list[SynapticEdge] = []
    if isinstance(raw_links, Iterable):
        for entry in raw_links:
            if isinstance(entry, Mapping):
                tgt = str(entry.get("target_id") or "").strip()
                if not tgt:
                    continue
                try:
                    w = float(entry.get("weight", 0.5))
                except (TypeError, ValueError):
                    w = 0.5
                rel = str(entry.get("relation") or "related_to").strip() or "related_to"
                links.append(SynapticEdge(target_id=tgt, weight=w, relation=rel))

    return MemoryNode(
        id=node_id,
        folder=folder,
        title=str(data.get("title") or node_id).strip() or node_id,
        type=node_type,
        salience=salience,
        decay_exempt=decay_exempt,
        last_activated=last_activated,
        activation_count=activation_count,
        lang=lang,
        tags=tags,
        summary=str(data.get("summary") or "").strip(),
        links=prune_outgoing_links(links, self_id=node_id),
        file_path=file_path,
    )


def format_memory_context(snippets: Sequence[MemorySnippet], max_tokens: int = 350) -> str:
    """Format retrieved ``MemorySnippet`` items into a ``[MEMORY_CONTEXT]`` block."""
    if not snippets:
        return ""
    lines: list[str] = ["[MEMORY_CONTEXT]"]
    used_tokens = _estimate_tokens(lines[0])
    for snippet in snippets:
        line = snippet.to_prompt_line()
        line_tokens = _estimate_tokens(line)
        if used_tokens + line_tokens > max_tokens:
            break
        lines.append(line)
        used_tokens += line_tokens
    if len(lines) == 1:
        return ""
    lines.append("[/MEMORY_CONTEXT]")
    return "\n".join(lines)


class MultilingualEmbedder:
    """CPU embedder wrapping ``multilingual-e5-small`` ONNX with a <1 ms hashed fallback."""

    def __init__(self, model_dir: Path | str | None = None) -> None:
        self.dim: int = EMBEDDING_DIM
        self.model_dir: Path | None = Path(model_dir).expanduser() if model_dir else None
        self._session: Any = None
        self._tokenizer: Any = None
        self.using_onnx: bool = False
        self._try_load_onnx()

    def _try_load_onnx(self) -> None:
        if self.model_dir is None or not self.model_dir.exists():
            return
        onnx_candidates = (
            self.model_dir / "model_quantized.onnx",
            self.model_dir / "model_int8.onnx",
            self.model_dir / "model.onnx",
        )
        onnx_path = next((p for p in onnx_candidates if p.is_file()), None)
        tokenizer_path = self.model_dir / "tokenizer.json"
        if onnx_path is None or not tokenizer_path.is_file():
            return
        try:
            import onnxruntime as ort  # type: ignore[import-not-found]
            from tokenizers import Tokenizer  # type: ignore[import-not-found]

            opts = ort.SessionOptions()
            opts.intra_op_num_threads = 2
            opts.inter_op_num_threads = 1
            self._session = ort.InferenceSession(
                str(onnx_path),
                sess_options=opts,
                providers=["CPUExecutionProvider"],
            )
            self._tokenizer = Tokenizer.from_file(str(tokenizer_path))
            self.using_onnx = True
            logger.info("Loaded multilingual-e5-small ONNX from %s", onnx_path)
        except Exception:
            logger.debug("ONNX runtime/weights unavailable; using deterministic hashed fallback", exc_info=True)
            self._session = None
            self._tokenizer = None
            self.using_onnx = False

    def embed_query(self, text: str) -> np.ndarray:
        """Embed a retrieval query using the E5 ``query: `` prefix."""
        return self.embed(text, prefix="query: ")

    def embed_passage(self, text: str) -> np.ndarray:
        """Embed a memory passage using the E5 ``passage: `` prefix."""
        return self.embed(text, prefix="passage: ")

    def embed(self, text: str, *, prefix: str = "passage: ") -> np.ndarray:
        """Return a 384-dim L2-normalized ``float32`` embedding vector."""
        if self.using_onnx and self._session is not None and self._tokenizer is not None:
            return self._embed_onnx(f"{prefix}{text}")
        return self._embed_hashed_fallback(text)

    def _embed_onnx(self, prefixed_text: str) -> np.ndarray:
        enc = self._tokenizer.encode(prefixed_text)
        input_ids = np.asarray([enc.ids], dtype=np.int64)
        attention_mask = np.asarray([enc.attention_mask], dtype=np.int64)
        feeds: dict[str, Any] = {
            "input_ids": input_ids,
            "attention_mask": attention_mask,
        }
        input_names = {inp.name for inp in self._session.get_inputs()}
        if "token_type_ids" in input_names:
            feeds["token_type_ids"] = np.zeros_like(input_ids, dtype=np.int64)
        outputs = self._session.run(None, feeds)
        last_hidden = np.asarray(outputs[0], dtype=np.float32)
        mask = attention_mask[..., None].astype(np.float32)
        pooled = (last_hidden * mask).sum(axis=1) / np.maximum(mask.sum(axis=1), 1e-9)
        vec = pooled[0]
        norm = float(np.linalg.norm(vec))
        if norm > 0.0:
            vec = vec / norm
        return vec.astype(np.float32, copy=False)

    def _embed_hashed_fallback(self, text: str) -> np.ndarray:
        """Deterministic hashed token + trigram 384-dim L2-normalized NumPy embedding."""
        stripped = text.strip()
        for pfx in ("query: ", "passage: "):
            if stripped.lower().startswith(pfx):
                stripped = stripped[len(pfx) :].strip()
                break
        if not stripped:
            return np.zeros(self.dim, dtype=np.float32)

        normalized = (
            unicodedata.normalize("NFKD", stripped)
            .encode("ascii", "ignore")
            .decode("ascii")
            .lower()
        )
        tokens = _TOKEN_RE.findall(normalized)
        if not tokens:
            return np.zeros(self.dim, dtype=np.float32)

        vec = np.zeros(self.dim, dtype=np.float32)
        dim = self.dim

        def _accumulate(feature: str, weight: float) -> None:
            h = zlib.crc32(feature.encode("utf-8"))
            idx = h % dim
            sign = 1.0 if ((h >> 8) & 1) == 0 else -1.0
            vec[idx] += sign * weight

        for i, tok in enumerate(tokens):
            _accumulate(f"w:{tok}", 2.2)
            if i + 1 < len(tokens):
                _accumulate(f"b:{tok}_{tokens[i + 1]}", 1.0)
            if len(tok) >= 3:
                padded = f"^{tok}$"
                for j in range(len(padded) - 2):
                    _accumulate(f"c:{padded[j : j + 3]}", 0.75)

        norm = float(np.linalg.norm(vec))
        if norm > 0.0:
            vec /= norm
        return vec


class _VaultWatchHandler(FileSystemEventHandler):
    """Watchdog filesystem handler hot-reloading JSON Brain nodes and legacy ``.md`` files."""

    def __init__(self, graph: MemoryGraph) -> None:
        super().__init__()
        self._graph = graph

    def _is_relevant_file(self, path_str: str) -> bool:
        path = Path(path_str)
        if path.suffix.lower() not in (".json", ".md") or path.name.startswith("."):
            return False
        return self._graph.is_active_vault_file(path)

    def on_created(self, event: FileSystemEvent) -> None:
        if not event.is_directory and self._is_relevant_file(event.src_path):
            self._graph.reload_file(Path(event.src_path))

    def on_modified(self, event: FileSystemEvent) -> None:
        if not event.is_directory and self._is_relevant_file(event.src_path):
            self._graph.reload_file(Path(event.src_path))

    def on_deleted(self, event: FileSystemEvent) -> None:
        if not event.is_directory and event.src_path.endswith((".json", ".md")):
            self._graph.remove_file(Path(event.src_path))

    def on_moved(self, event: FileSystemEvent) -> None:
        if event.is_directory:
            return
        if event.src_path.endswith((".json", ".md")):
            self._graph.remove_file(Path(event.src_path))
        dest = getattr(event, "dest_path", "")
        if dest and self._is_relevant_file(dest):
            self._graph.reload_file(Path(dest))


class MemoryGraph:
    """JSON Memory Brain network, SQLite vector cache, legacy Markdown reader, and 14B Dream Gardener."""

    def __init__(
        self,
        config: AIConfig | None = None,
        *,
        memory_brain_path: Path | str | None = None,
        vault_path: Path | str | None = None,
        bus: AIBus | None = None,
        embedder: MultilingualEmbedder | None = None,
        mem_available_fn: Callable[[], float] | None = None,
        max_pending_turns: int = 128,
    ) -> None:
        self.config: AIConfig = config or AIConfig()
        default_cfg = AIConfig()
        legacy_mode = False
        if vault_path is not None:
            raw_brain = vault_path
            legacy_mode = True
        elif memory_brain_path is not None:
            raw_brain = memory_brain_path
        elif self.config.memory_brain_path != default_cfg.memory_brain_path:
            raw_brain = self.config.memory_brain_path
        elif self.config.vault_path != default_cfg.vault_path:
            raw_brain = self.config.vault_path
            legacy_mode = True
        else:
            raw_brain = self.config.memory_brain_path

        self.memory_brain_path: Path = Path(raw_brain).expanduser().resolve()
        # Keep vault_path as an alias so existing callers and tests keep working seamlessly.
        self.vault_path: Path = self.memory_brain_path
        self._legacy_markdown_sync: bool = legacy_mode
        self._legacy_vault_dir: Path | None = (
            Path(self.config.vault_path).expanduser().resolve()
            if self.config.vault_path and self.config.vault_path != default_cfg.vault_path
            else None
        )

        self.nodes_dir: Path = self.memory_brain_path / "nodes"
        self.brain_index_path: Path = self.memory_brain_path / "brain_index.json"
        self.edges_path: Path = self.memory_brain_path / "edges.json"
        self.episodes_path: Path = self.memory_brain_path / "episodes.json"
        self.json_archive_dir: Path = self.memory_brain_path / "archive"

        self.archive_dir: Path = self.memory_brain_path / "04_Episodic_Logs" / "archive"
        self.index_dir: Path = self.memory_brain_path / ".index"
        self.db_path: Path = self.index_dir / "synaptic_cache.sqlite"

        default_e5_dir = Path(self.config.models_dir).expanduser() / "multilingual-e5-small"
        self.embedder: MultilingualEmbedder = embedder or MultilingualEmbedder(default_e5_dir)
        self._mem_available_fn: Callable[[], float] = mem_available_fn or mem_available_gb

        self._lock = threading.RLock()
        self._nodes: dict[str, MemoryNode] = {}
        self._embeddings: dict[str, np.ndarray] = {}
        self._node_ids_ordered: list[str] = []
        self._embedding_matrix: np.ndarray = np.zeros((0, self.embedder.dim), dtype=np.float32)
        self._lookup_to_id: dict[str, str] = {}
        self._path_to_id: dict[Path, str] = {}
        self._episodes: list[dict[str, Any]] = []

        self._pending_turns: deque[PendingTurn] = deque(maxlen=max_pending_turns)
        self._last_activity_ts: float = time.time()

        self._observer: Observer | None = None
        self._bus: AIBus | None = None
        self._bus_unsub: Callable[[], None] | None = None

        self.ensure_brain_layout()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._init_sqlite()
        self.sync_from_disk()
        if bus is not None:
            self.attach_bus(bus)

    def ensure_brain_layout(self) -> None:
        """Create JSON Memory Brain network directories and index files (plus legacy layout if active)."""
        self.memory_brain_path.mkdir(parents=True, exist_ok=True)
        self.nodes_dir.mkdir(parents=True, exist_ok=True)
        self.json_archive_dir.mkdir(parents=True, exist_ok=True)
        self.index_dir.mkdir(parents=True, exist_ok=True)
        if not self.edges_path.exists():
            atomic_write_text(self.edges_path, "[]\n")
        if not self.episodes_path.exists():
            atomic_write_text(self.episodes_path, "[]\n")
        if not self.brain_index_path.exists():
            atomic_write_text(
                self.brain_index_path,
                json.dumps(
                    {
                        "version": 1,
                        "brain_path": str(self.memory_brain_path),
                        "updated_at": _utc_now_iso(),
                        "node_count": 0,
                        "edge_count": 0,
                        "episode_count": 0,
                        "node_ids": [],
                        "nodes": {},
                    },
                    indent=2,
                )
                + "\n",
            )
        if self._legacy_markdown_sync:
            self.ensure_vault_layout()

    def ensure_vault_layout(self) -> None:
        """Create legacy Obsidian Vault folders, archive directory, and ``.index`` folder."""
        self.memory_brain_path.mkdir(parents=True, exist_ok=True)
        self.nodes_dir.mkdir(parents=True, exist_ok=True)
        self.json_archive_dir.mkdir(parents=True, exist_ok=True)
        for folder in VAULT_FOLDERS:
            (self.memory_brain_path / folder).mkdir(parents=True, exist_ok=True)
        self.archive_dir.mkdir(parents=True, exist_ok=True)
        self.index_dir.mkdir(parents=True, exist_ok=True)

    def brain_stats(self) -> dict[str, Any]:
        """Return summary statistics for the JSON Memory Brain network."""
        with self._lock:
            edge_count = sum(len(node.links) for node in self._nodes.values())
            return {
                "node_count": len(self._nodes),
                "edge_count": edge_count,
                "episode_count": len(self._episodes),
                "brain_path": str(self.memory_brain_path),
            }

    def _init_sqlite(self) -> None:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS nodes (
                    id TEXT PRIMARY KEY,
                    folder TEXT NOT NULL,
                    file_path TEXT UNIQUE NOT NULL,
                    mtime_ns INTEGER NOT NULL,
                    title TEXT NOT NULL,
                    type TEXT NOT NULL,
                    salience REAL NOT NULL,
                    decay_exempt INTEGER NOT NULL,
                    last_activated TEXT NOT NULL,
                    activation_count INTEGER NOT NULL,
                    lang TEXT NOT NULL,
                    tags_json TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    embedding BLOB NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS edges (
                    source_id TEXT NOT NULL,
                    target_id TEXT NOT NULL,
                    weight REAL NOT NULL,
                    relation TEXT NOT NULL,
                    PRIMARY KEY (source_id, target_id)
                )
                """
            )
            self._conn.commit()

    def _embedder_signature(self) -> str:
        if getattr(self.embedder, "using_onnx", False):
            return f"onnx:{getattr(self.embedder, 'dim', EMBEDDING_DIM)}"
        return f"fallback:{getattr(self.embedder, 'dim', EMBEDDING_DIM)}"

    def _effective_similarity_threshold(self, similarity_threshold: float | None) -> float:
        if similarity_threshold is not None:
            return float(similarity_threshold)
        if getattr(self.embedder, "using_onnx", False):
            return ONNX_SIMILARITY_THRESHOLD
        return DEFAULT_SIMILARITY_THRESHOLD

    def _effective_merge_threshold(self) -> float:
        if getattr(self.embedder, "using_onnx", False):
            return ONNX_ENTITY_MERGE_THRESHOLD
        return ENTITY_MERGE_THRESHOLD

    def attach_bus(self, bus: AIBus) -> None:
        """Subscribe to ``UserInputEvent`` on ``AIBus`` for turn buffering and preemption."""
        self.detach_bus()
        self._bus = bus
        self._bus_unsub = bus.subscribe(UserInputEvent, self._on_user_input)

    def detach_bus(self) -> None:
        """Unsubscribe from ``AIBus`` if attached."""
        if self._bus_unsub is not None:
            self._bus_unsub()
            self._bus_unsub = None
        self._bus = None

    def _on_user_input(self, event: UserInputEvent) -> None:
        self.record_turn(
            role="user",
            text=event.text,
            timestamp=event.timestamp,
            lang_hint=event.lang_hint,
            turn_id=event.turn_id,
        )

    def is_active_vault_file(self, path: Path) -> bool:
        """Return True if ``path`` is an active JSON node (``nodes/*.json``) or legacy ``.md`` note."""
        try:
            rel = path.resolve().relative_to(self.memory_brain_path)
        except ValueError:
            return False
        parts = rel.parts
        if len(parts) < 2 or path.name.startswith("."):
            return False
        if "archive" in parts or ".index" in parts:
            return False
        if parts[0] == "nodes" and len(parts) == 2:
            return path.suffix.lower() == ".json"
        if parts[0] in VAULT_FOLDERS:
            return path.suffix.lower() == ".md"
        return False

    def _persist_brain_manifest(self) -> None:
        """Atomically persist ``brain_index.json`` and ``edges.json`` from in-memory nodes."""
        ordered_ids = sorted(self._nodes.keys())
        edges_payload: list[dict[str, Any]] = []
        nodes_summary: dict[str, dict[str, Any]] = {}
        for nid in ordered_ids:
            node = self._nodes[nid]
            nodes_summary[nid] = {
                "title": node.title,
                "folder": node.folder,
                "type": node.type,
                "salience": round(float(node.salience), 4),
                "last_activated": node.last_activated,
            }
            for edge in node.links:
                edges_payload.append(
                    {
                        "source_id": nid,
                        "target_id": edge.target_id,
                        "weight": round(float(edge.weight), 4),
                        "relation": edge.relation,
                    }
                )
        index_payload = {
            "version": 1,
            "brain_path": str(self.memory_brain_path),
            "updated_at": _utc_now_iso(),
            "node_count": len(ordered_ids),
            "edge_count": len(edges_payload),
            "episode_count": len(self._episodes),
            "node_ids": ordered_ids,
            "nodes": nodes_summary,
        }
        atomic_write_text(self.edges_path, json.dumps(edges_payload, indent=2) + "\n")
        atomic_write_text(self.brain_index_path, json.dumps(index_payload, indent=2) + "\n")

    def _load_episodes_from_disk(self) -> None:
        if self.episodes_path.is_file():
            try:
                raw = json.loads(self.episodes_path.read_text(encoding="utf-8"))
                if isinstance(raw, list):
                    self._episodes = [dict(x) for x in raw if isinstance(x, Mapping)]
                    return
            except Exception:
                logger.warning("Failed reading %s; resetting episodes cache", self.episodes_path, exc_info=True)
        self._episodes = []

    def _persist_episodes(self) -> None:
        atomic_write_text(self.episodes_path, json.dumps(self._episodes, indent=2) + "\n")

    def start_watcher(self) -> None:
        """Start the ``watchdog`` file observer for hot-reloading manual Obsidian edits."""
        with self._lock:
            if self._observer is not None:
                return
            handler = _VaultWatchHandler(self)
            observer = Observer()
            observer.schedule(handler, str(self.vault_path), recursive=True)
            observer.start()
            self._observer = observer

    def stop_watcher(self) -> None:
        """Stop the ``watchdog`` file observer if running."""
        with self._lock:
            observer = self._observer
            self._observer = None
        if observer is not None:
            observer.stop()
            observer.join(timeout=2.0)

    def close(self) -> None:
        """Stop watcher, detach bus, and close the SQLite index connection."""
        self.stop_watcher()
        self.detach_bus()
        with self._lock:
            self._conn.close()

    def _rebuild_memory_matrices(self) -> None:
        """Rebuild fast NumPy embedding matrix and wikilink resolution map under lock."""
        ordered_ids = sorted(self._nodes.keys())
        self._node_ids_ordered = ordered_ids
        if ordered_ids:
            self._embedding_matrix = np.vstack([self._embeddings[nid] for nid in ordered_ids]).astype(
                np.float32, copy=False
            )
        else:
            self._embedding_matrix = np.zeros((0, self.embedder.dim), dtype=np.float32)

        lookup: dict[str, str] = {}
        for nid, node in self._nodes.items():
            lookup[nid.lower()] = nid
            lookup[_normalize_id(nid)] = nid
            if node.file_path is not None:
                stem = node.file_path.stem
                lookup[stem.lower()] = nid
                lookup[_normalize_id(stem)] = nid
            if node.title:
                lookup[node.title.lower()] = nid
                lookup[node.title.lower().replace(" ", "_")] = nid
                lookup[_normalize_id(node.title)] = nid
        self._lookup_to_id = lookup

    def _resolve_target_id(self, raw_target: str) -> str | None:
        key = raw_target.strip().lower()
        if key in self._lookup_to_id:
            return self._lookup_to_id[key]
        norm = _normalize_id(raw_target)
        return self._lookup_to_id.get(norm)

    def _compute_node_embedding(self, node: MemoryNode) -> np.ndarray:
        passage = f"{node.title}\n{node.summary}".strip() or node.id
        return self.embedder.embed_passage(passage)

    def _upsert_sqlite_node(self, node: MemoryNode, vec: np.ndarray, mtime_ns: int) -> None:
        assert node.file_path is not None
        cur = self._conn.cursor()
        cur.execute(
            """
            INSERT INTO nodes (
                id, folder, file_path, mtime_ns, title, type, salience, decay_exempt,
                last_activated, activation_count, lang, tags_json, summary, embedding
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                folder=excluded.folder,
                file_path=excluded.file_path,
                mtime_ns=excluded.mtime_ns,
                title=excluded.title,
                type=excluded.type,
                salience=excluded.salience,
                decay_exempt=excluded.decay_exempt,
                last_activated=excluded.last_activated,
                activation_count=excluded.activation_count,
                lang=excluded.lang,
                tags_json=excluded.tags_json,
                summary=excluded.summary,
                embedding=excluded.embedding
            """,
            (
                node.id,
                node.folder,
                str(node.file_path),
                mtime_ns,
                node.title,
                node.type,
                float(node.salience),
                1 if node.decay_exempt else 0,
                node.last_activated,
                int(node.activation_count),
                node.lang,
                json.dumps(node.tags),
                node.summary,
                vec.astype(np.float32, copy=False).tobytes(),
            ),
        )
        cur.execute("DELETE FROM edges WHERE source_id = ?", (node.id,))
        for edge in node.links:
            cur.execute(
                "INSERT OR REPLACE INTO edges (source_id, target_id, weight, relation) VALUES (?, ?, ?, ?)",
                (node.id, edge.target_id, float(edge.weight), edge.relation),
            )
        self._conn.commit()

    def _delete_sqlite_node(self, node_id: str) -> None:
        cur = self._conn.cursor()
        cur.execute("DELETE FROM edges WHERE source_id = ?", (node_id,))
        cur.execute("DELETE FROM nodes WHERE id = ?", (node_id,))
        self._conn.commit()

    def sync_from_disk(self) -> int:
        """Synchronize JSON Memory Brain nodes (plus any legacy ``.md`` files) into SQLite and RAM."""
        self.ensure_brain_layout()
        with self._lock:
            self._load_episodes_from_disk()

            # Collect JSON primary nodes and optional legacy Markdown notes.
            # When both exist for the same path or node ID, prefer the newer mtime (or JSON on tie).
            disk_entries: list[tuple[str, str, Path, int]] = []  # (kind, folder, path, mtime_ns)
            seen_paths: set[str] = set()

            if self.nodes_dir.is_dir():
                for json_path in sorted(self.nodes_dir.glob("*.json")):
                    if json_path.name.startswith("."):
                        continue
                    resolved = json_path.resolve()
                    seen_paths.add(str(resolved))
                    disk_entries.append(("json", "", resolved, resolved.stat().st_mtime_ns))

            scan_roots = [self.memory_brain_path]
            if (
                self._legacy_vault_dir is not None
                and self._legacy_vault_dir != self.memory_brain_path
                and self._legacy_vault_dir.is_dir()
            ):
                scan_roots.append(self._legacy_vault_dir)

            for root_dir in scan_roots:
                for folder in VAULT_FOLDERS:
                    folder_dir = root_dir / folder
                    if not folder_dir.is_dir():
                        continue
                    for md_path in sorted(folder_dir.glob("*.md")):
                        if md_path.name.startswith("."):
                            continue
                        resolved = md_path.resolve()
                        seen_paths.add(str(resolved))
                        disk_entries.append(("md", folder, resolved, resolved.stat().st_mtime_ns))

            # Check if embedder backend changed (e.g. CRC32 fallback -> real ONNX E5);
            # if so, invalidate cached vectors so every node is cleanly re-embedded.
            cur_sig = self._embedder_signature()
            sig_row = self._conn.execute(
                "SELECT value FROM meta WHERE key = 'embedder_signature'"
            ).fetchone()
            prev_sig = sig_row[0] if sig_row else None
            force_reembed = prev_sig != cur_sig
            if force_reembed:
                logger.info(
                    "Embedder signature changed (%s -> %s); re-indexing Memory Brain vectors",
                    prev_sig,
                    cur_sig,
                )

            cached_rows: dict[str, tuple[Any, ...]] = {}
            for row in self._conn.execute(
                """
                SELECT id, folder, file_path, mtime_ns, title, type, salience, decay_exempt,
                       last_activated, activation_count, lang, tags_json, summary, embedding
                FROM nodes
                """
            ).fetchall():
                cached_rows[row[2]] = row

            cached_edges: dict[str, list[SynapticEdge]] = {}
            for src, tgt, w, rel in self._conn.execute(
                "SELECT source_id, target_id, weight, relation FROM edges"
            ).fetchall():
                cached_edges.setdefault(src, []).append(
                    SynapticEdge(target_id=tgt, weight=float(w), relation=rel)
                )

            # Prune removed files from SQLite.
            removed_paths = [p for p in cached_rows if p not in seen_paths]
            for rpath in removed_paths:
                old_id = cached_rows[rpath][0]
                self._delete_sqlite_node(old_id)

            self._nodes.clear()
            self._embeddings.clear()
            self._path_to_id.clear()

            reindexed = 0
            loaded_mtime_by_id: dict[str, tuple[str, int]] = {}
            for kind, folder, resolved, mtime_ns in disk_entries:
                rkey = str(resolved)
                row = cached_rows.get(rkey)
                node: MemoryNode | None = None
                vec: np.ndarray | None = None

                if not force_reembed and row is not None and int(row[3]) == mtime_ns:
                    node_id = row[0]
                    cand_vec = np.frombuffer(row[13], dtype=np.float32).copy()
                    if cand_vec.shape == (self.embedder.dim,):
                        vec = cand_vec
                        node = MemoryNode(
                            id=node_id,
                            folder=row[1],
                            title=row[4],
                            type=row[5],
                            salience=float(row[6]),
                            decay_exempt=bool(row[7]),
                            last_activated=row[8],
                            activation_count=int(row[9]),
                            lang=row[10],
                            tags=json.loads(row[11]),
                            summary=row[12],
                            links=prune_outgoing_links(cached_edges.get(node_id, []), self_id=node_id),
                            file_path=resolved,
                        )

                if node is None or vec is None:
                    content = resolved.read_text(encoding="utf-8")
                    if kind == "json":
                        try:
                            raw_obj = json.loads(content)
                            if not isinstance(raw_obj, Mapping):
                                continue
                            node = _node_from_json_dict(raw_obj, file_path=resolved)
                        except Exception:
                            logger.warning("Skipping corrupt brain node JSON %s", resolved, exc_info=True)
                            continue
                    else:
                        node = parse_obsidian_markdown(content, file_path=resolved, folder=folder)
                    vec = self._compute_node_embedding(node)
                    self._upsert_sqlite_node(node, vec, mtime_ns)
                    reindexed += 1

                prev = loaded_mtime_by_id.get(node.id)
                if prev is not None:
                    prev_kind, prev_mtime = prev
                    # Prefer newer mtime; on tie keep JSON primary unless legacy markdown is newer
                    if mtime_ns < prev_mtime or (mtime_ns == prev_mtime and prev_kind == "json" and kind == "md"):
                        self._path_to_id[resolved] = node.id
                        continue

                loaded_mtime_by_id[node.id] = (kind, mtime_ns)
                self._nodes[node.id] = node
                self._embeddings[node.id] = vec
                self._path_to_id[resolved] = node.id

            self._conn.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES ('embedder_signature', ?)",
                (cur_sig,),
            )
            self._conn.commit()
            self._rebuild_memory_matrices()
            self._persist_brain_manifest()
            return reindexed

    def reload_file(self, path: Path) -> MemoryNode | None:
        """Hot-reload a single ``.json`` or legacy ``.md`` node file into SQLite and RAM."""
        resolved = path.resolve()
        if not resolved.exists() or not self.is_active_vault_file(resolved):
            return None
        content = resolved.read_text(encoding="utf-8")
        mtime_ns = resolved.stat().st_mtime_ns
        if resolved.suffix.lower() == ".json":
            try:
                raw_obj = json.loads(content)
                if not isinstance(raw_obj, Mapping):
                    return None
                node = _node_from_json_dict(raw_obj, file_path=resolved)
            except Exception:
                logger.warning("Failed reloading JSON brain node %s", resolved, exc_info=True)
                return None
        else:
            folder = resolved.relative_to(self.memory_brain_path).parts[0]
            node = parse_obsidian_markdown(content, file_path=resolved, folder=folder)
        vec = self._compute_node_embedding(node)
        with self._lock:
            old_id = self._path_to_id.get(resolved)
            if old_id is not None and old_id != node.id:
                self._nodes.pop(old_id, None)
                self._embeddings.pop(old_id, None)
                self._delete_sqlite_node(old_id)
            self._upsert_sqlite_node(node, vec, mtime_ns)
            self._nodes[node.id] = node
            self._embeddings[node.id] = vec
            self._path_to_id[resolved] = node.id
            self._rebuild_memory_matrices()
            self._persist_brain_manifest()
        return node

    def remove_file(self, path: Path) -> bool:
        """Remove a deleted ``.json`` or legacy ``.md`` node file from SQLite and RAM."""
        resolved = path.resolve()
        with self._lock:
            node_id = self._path_to_id.pop(resolved, None)
            if node_id is None:
                for nid, n in list(self._nodes.items()):
                    if n.file_path is not None and n.file_path.resolve() == resolved:
                        node_id = nid
                        break
            if node_id is None:
                return False
            self._nodes.pop(node_id, None)
            self._embeddings.pop(node_id, None)
            self._delete_sqlite_node(node_id)
            self._rebuild_memory_matrices()
            self._persist_brain_manifest()
            return True

    def get_node(self, node_id: str) -> MemoryNode | None:
        """Return the cached ``MemoryNode`` by ID, or ``None`` if absent."""
        with self._lock:
            return self._nodes.get(node_id)

    def all_nodes(self) -> list[MemoryNode]:
        """Return a snapshot list of all active ``MemoryNode`` instances."""
        with self._lock:
            return list(self._nodes.values())

    def upsert_node(self, node: MemoryNode) -> MemoryNode:
        """Atomically persist ``node`` as JSON (plus legacy ``.md`` if active) and update SQLite."""
        with self._lock:
            folder = node.folder if node.folder in VAULT_FOLDERS else "01_Projects"
            pruned_links = prune_outgoing_links(node.links, self_id=node.id)
            json_path = (self.nodes_dir / f"{node.id}.json").resolve()
            write_legacy_md = self._legacy_markdown_sync or (
                node.file_path is not None and node.file_path.suffix.lower() == ".md"
            )
            if write_legacy_md:
                md_path = (
                    node.file_path.resolve()
                    if (node.file_path is not None and node.file_path.suffix.lower() == ".md")
                    else (self.memory_brain_path / folder / f"{node.id}.md").resolve()
                )
                primary_path = md_path
            else:
                md_path = None
                primary_path = (
                    node.file_path.resolve()
                    if (node.file_path is not None and node.file_path.suffix.lower() == ".json")
                    else json_path
                )

            clean_node = MemoryNode(
                id=node.id,
                folder=folder,
                title=node.title or node.id,
                type=node.type if node.type in NODE_TYPES else "fact",
                salience=max(0.0, min(1.0, float(node.salience))),
                decay_exempt=bool(node.decay_exempt),
                last_activated=node.last_activated or _utc_now_iso(),
                activation_count=max(0, int(node.activation_count)),
                lang=node.lang or "mixed",
                tags=list(dict.fromkeys(t.strip() for t in node.tags if t.strip())),
                summary=node.summary.strip(),
                links=pruned_links,
                file_path=primary_path,
            )

            atomic_write_text(
                json_path,
                json.dumps(_node_to_json_dict(clean_node), indent=2, ensure_ascii=False) + "\n",
            )
            if md_path is not None:
                atomic_write_text(md_path, render_obsidian_markdown(clean_node))
                self._path_to_id[md_path] = clean_node.id

            mtime_ns = primary_path.stat().st_mtime_ns
            vec = self._compute_node_embedding(clean_node)
            self._upsert_sqlite_node(clean_node, vec, mtime_ns)
            self._nodes[clean_node.id] = clean_node
            self._embeddings[clean_node.id] = vec
            self._path_to_id[json_path] = clean_node.id
            self._rebuild_memory_matrices()
            self._persist_brain_manifest()
            return clean_node

    def retrieve_context(
        self,
        query: str,
        max_nodes: int = 8,
        max_tokens: int = 1800,
        similarity_threshold: float | None = None,
    ) -> list[MemorySnippet]:
        """Run <5 ms 2-hop Spreading Activation retrieval over the in-memory vector graph."""
        if not query or not query.strip() or max_nodes <= 0 or max_tokens <= 0:
            return []

        eff_threshold = self._effective_similarity_threshold(similarity_threshold)
        q_vec = self.embedder.embed_query(query)
        if not np.any(q_vec):
            return []

        query_terms = {
            tok
            for tok in _TOKEN_RE.findall(
                unicodedata.normalize("NFKD", query).encode("ascii", "ignore").decode("ascii").lower()
            )
            if len(tok) >= 3
        }

        with self._lock:
            if not self._node_ids_ordered:
                return []
            sims = self._embedding_matrix @ q_vec
            node_ids = self._node_ids_ordered
            nodes = self._nodes

            hop0_candidates: list[tuple[float, str]] = []
            for idx, sim in enumerate(sims):
                sim_val = float(sim)
                nid = node_ids[idx]
                node = nodes[nid]
                # Lexical bonus for exact entity/tag/summary matches (e.g. "osu", "VRAM", "Tetr.io")
                lexical_bonus = 0.0
                if query_terms:
                    title_hay = f"{node.id} {node.title} {' '.join(node.tags)}".lower()
                    body_hay = node.summary.lower()
                    title_hits = sum(1 for t in query_terms if t in title_hay)
                    body_hits = sum(1 for t in query_terms if t in body_hay and t not in title_hay)
                    if title_hits > 0 or body_hits > 0:
                        lexical_bonus = min(0.14, 0.045 * title_hits + 0.025 * body_hits)
                effective_sim = sim_val + lexical_bonus
                if effective_sim >= eff_threshold:
                    # Balance semantic relevance (65%) with salience (35%) so direct matches win
                    seed_score = effective_sim * (0.65 + 0.35 * max(0.05, float(node.salience)))
                    hop0_candidates.append((seed_score, nid))

            if not hop0_candidates:
                return []

            hop0_candidates.sort(key=lambda item: (-item[0], item[1]))
            top_seeds = hop0_candidates[:HOP_0_TOP_K]

            scores: dict[str, float] = {}
            hops: dict[str, int] = {}
            for seed_score, seed_id in top_seeds:
                scores[seed_id] = seed_score
                hops[seed_id] = 0

            # Hop 1: traverse outgoing connections from top seeds.
            # Avoid double-counting onto an existing hop-0 seed (only apply a tiny 8% tie-break
            # boost to hop-0 nodes, while granting full propagated activation to newly discovered nodes).
            hop1_frontier: list[tuple[float, str]] = []
            for seed_score, seed_id in top_seeds:
                seed_node = nodes[seed_id]
                for edge in seed_node.links:
                    target_id = self._resolve_target_id(edge.target_id)
                    if target_id is None or target_id not in nodes:
                        continue
                    propagated = seed_score * float(edge.weight) * HOP_1_DECAY_FACTOR
                    if target_id in hops and hops[target_id] == 0:
                        scores[target_id] = max(scores[target_id], scores[target_id] + 0.08 * propagated)
                    else:
                        scores[target_id] = max(scores.get(target_id, 0.0), propagated)
                        if target_id not in hops:
                            hops[target_id] = 1
                            hop1_frontier.append((propagated, target_id))

            # Hop 2: expand connected preferences/projects one step deeper for rich 16K context.
            for h1_score, h1_id in hop1_frontier:
                h1_node = nodes[h1_id]
                for edge in h1_node.links:
                    target_id = self._resolve_target_id(edge.target_id)
                    if target_id is None or target_id not in nodes:
                        continue
                    propagated = h1_score * float(edge.weight) * (HOP_2_DECAY_FACTOR / HOP_1_DECAY_FACTOR)
                    if target_id not in hops:
                        scores[target_id] = max(scores.get(target_id, 0.0), propagated)
                        hops[target_id] = 2

            ranked_ids = sorted(
                scores.keys(),
                key=lambda nid: (-scores[nid], -nodes[nid].salience, nid),
            )

            snippets: list[MemorySnippet] = []
            header_reserve = _estimate_tokens("[MEMORY_CONTEXT]\n[/MEMORY_CONTEXT]")
            used_tokens = header_reserve

            for nid in ranked_ids:
                if len(snippets) >= max_nodes:
                    break
                node = nodes[nid]
                candidate = MemorySnippet(
                    id=node.id,
                    title=node.title,
                    folder=node.folder,
                    type=node.type,
                    score=round(scores[nid], 4),
                    salience=round(node.salience, 4),
                    summary=node.summary,
                    tags=tuple(node.tags),
                    hop=hops[nid],
                )
                line = candidate.to_prompt_line()
                est = _estimate_tokens(line)
                if used_tokens + est > max_tokens:
                    if not snippets and max_tokens > header_reserve + 8:
                        # Fit a truncated first snippet when budget is tight.
                        available_chars = max(24, (max_tokens - header_reserve) * 4 - 40)
                        trimmed_summary = node.summary[:available_chars].rstrip() + "..."
                        candidate = MemorySnippet(
                            id=node.id,
                            title=node.title,
                            folder=node.folder,
                            type=node.type,
                            score=candidate.score,
                            salience=candidate.salience,
                            summary=trimmed_summary,
                            tags=candidate.tags,
                            hop=candidate.hop,
                            estimated_tokens=_estimate_tokens(
                                f"- [{node.id}] {node.title}: {trimmed_summary}"
                            ),
                        )
                        snippets.append(candidate)
                    continue

                snippets.append(
                    MemorySnippet(
                        id=candidate.id,
                        title=candidate.title,
                        folder=candidate.folder,
                        type=candidate.type,
                        score=candidate.score,
                        salience=candidate.salience,
                        summary=candidate.summary,
                        tags=candidate.tags,
                        hop=candidate.hop,
                        estimated_tokens=est,
                    )
                )
                used_tokens += est

            return snippets

    def build_pinned_profile(self, max_tokens: int = 350) -> str:
        """Build a compact always-pinned User & Persona Profile from top core/habit nodes."""
        with self._lock:
            if not self._nodes:
                return ""
            core_nodes = [
                n
                for n in self._nodes.values()
                if n.folder == "00_Core_Identity" or n.decay_exempt
            ]
            other_high = [
                n
                for n in self._nodes.values()
                if n.folder not in ("00_Core_Identity", "04_Episodic_Logs")
                and not n.decay_exempt
                and n.salience >= 0.70
            ]
            core_nodes.sort(key=lambda n: (-n.salience, -n.activation_count, n.id))
            other_high.sort(key=lambda n: (-n.salience, -n.activation_count, n.id))
            ordered = [*core_nodes[:6], *other_high[:6]]

        lines: list[str] = []
        used = 0
        for node in ordered:
            clean_summary = " ".join(node.summary.split())
            if not clean_summary:
                continue
            line = f"- {node.title}: {clean_summary}"
            est = _estimate_tokens(line)
            if used + est > max_tokens:
                if not lines:
                    avail = max(32, max_tokens * 4 - 24)
                    lines.append(f"- {node.title}: {clean_summary[:avail].rstrip()}...")
                break
            lines.append(line)
            used += est
        return "\n".join(lines)

    def retrieve_rich_context(
        self,
        query: str,
        *,
        max_nodes: int = 8,
        max_tokens: int = 1800,
        include_episodes: int = 3,
        similarity_threshold: float | None = None,
    ) -> str:
        """Return rich 2-hop graph memories plus recent episodic summaries for 16K façade ctx."""
        snippets = self.retrieve_context(
            query,
            max_nodes=max_nodes,
            max_tokens=max_tokens,
            similarity_threshold=similarity_threshold,
        )
        blocks: list[str] = []
        if snippets:
            blocks.append("\n".join(s.to_prompt_line() for s in snippets))

        if include_episodes > 0:
            with self._lock:
                recent_eps = list(self._episodes[-include_episodes:])
            if recent_eps:
                ep_lines = [
                    f"- [{ep.get('date', '')}] {str(ep.get('summary', '')).strip()}"
                    for ep in reversed(recent_eps)
                    if str(ep.get("summary", "")).strip()
                ]
                if ep_lines:
                    blocks.append("Recent episodes:\n" + "\n".join(ep_lines))

        return "\n\n".join(blocks)

    def format_search_result(
        self,
        query: str,
        *,
        max_nodes: int = 8,
        max_tokens: int = 1600,
    ) -> str:
        """Active deeper search backing the local façade's `search_memory` tool."""
        relaxed = 0.68 if getattr(self.embedder, "using_onnx", False) else 0.20
        rich = self.retrieve_rich_context(
            query,
            max_nodes=max_nodes,
            max_tokens=max_tokens,
            include_episodes=4,
            similarity_threshold=relaxed,
        )
        if rich.strip():
            return rich
        # Fallback: list top salient nodes so the façade knows what is stored in memory
        with self._lock:
            top_nodes = sorted(self._nodes.values(), key=lambda n: (-n.salience, n.id))[:5]
        if not top_nodes:
            return "Memory Brain is currently empty (no stored nodes yet)."
        lines = [
            f"- [{n.id}] {n.title}: {' '.join(n.summary.split())}"
            for n in top_nodes
        ]
        return "No close match found; top known memories:\n" + "\n".join(lines)

    def record_turn(
        self,
        role: str,
        text: str,
        *,
        timestamp: float | None = None,
        lang_hint: str = "mixed",
        turn_id: str = "",
    ) -> PendingTurn:
        """Append a raw conversation turn to the ``pending_turns`` ring buffer."""
        ts = float(timestamp if timestamp is not None else time.time())
        turn = PendingTurn(role=role, text=text, timestamp=ts, lang_hint=lang_hint, turn_id=turn_id)
        with self._lock:
            self._pending_turns.append(turn)
            self._last_activity_ts = max(self._last_activity_ts, ts)
        return turn

    @property
    def pending_turns(self) -> list[PendingTurn]:
        """Snapshot of currently queued unconsolidated conversation turns."""
        with self._lock:
            return list(self._pending_turns)

    def check_dream_guards(
        self,
        *,
        idle_seconds: float,
        is_gaming: bool,
        mem_available_gb_override: float | None = None,
        now: float | None = None,
        cloud_dream: bool = False,
    ) -> DreamGuardStatus:
        """Evaluate all Dream Gardener trigger guards without mutating state."""
        current_ts = float(now if now is not None else time.time())
        with self._lock:
            turns = list(self._pending_turns)
        pending_count = len(turns)
        oldest_age = max(0.0, current_ts - turns[0].timestamp) if turns else 0.0
        free_gb = (
            float(mem_available_gb_override)
            if mem_available_gb_override is not None
            else float(self._mem_available_fn())
        )

        if pending_count == 0 or (
            pending_count < DREAM_MIN_PENDING_TURNS and oldest_age < DREAM_OLDEST_TURN_AGE_S
        ):
            return DreamGuardStatus(
                allowed=False,
                reason="insufficient_pending_turns",
                pending_count=pending_count,
                oldest_turn_age_s=oldest_age,
                idle_seconds=idle_seconds,
                is_gaming=is_gaming,
                mem_available_gb=free_gb,
            )
        if idle_seconds <= DREAM_MIN_IDLE_S:
            return DreamGuardStatus(
                allowed=False,
                reason="idle_threshold_not_met",
                pending_count=pending_count,
                oldest_turn_age_s=oldest_age,
                idle_seconds=idle_seconds,
                is_gaming=is_gaming,
                mem_available_gb=free_gb,
            )
        if is_gaming:
            return DreamGuardStatus(
                allowed=False,
                reason="gaming_active",
                pending_count=pending_count,
                oldest_turn_age_s=oldest_age,
                idle_seconds=idle_seconds,
                is_gaming=is_gaming,
                mem_available_gb=free_gb,
            )
        if not cloud_dream and free_gb <= DREAM_MIN_RAM_GB:
            return DreamGuardStatus(
                allowed=False,
                reason="insufficient_ram",
                pending_count=pending_count,
                oldest_turn_age_s=oldest_age,
                idle_seconds=idle_seconds,
                is_gaming=is_gaming,
                mem_available_gb=free_gb,
            )
        return DreamGuardStatus(
            allowed=True,
            reason="ready",
            pending_count=pending_count,
            oldest_turn_age_s=oldest_age,
            idle_seconds=idle_seconds,
            is_gaming=is_gaming,
            mem_available_gb=free_gb,
        )

    def _build_dream_messages(self, turns: Sequence[PendingTurn]) -> list[dict[str, str]]:
        query_seed = "\n".join(t.text for t in turns[-4:])
        nearest = self.retrieve_context(query_seed, max_nodes=6, max_tokens=400, similarity_threshold=0.20)
        if not nearest:
            with self._lock:
                top_nodes = sorted(self._nodes.values(), key=lambda n: -n.salience)[:6]
            existing_block = "\n".join(
                f"- id={n.id} folder={n.folder} title={n.title!r}" for n in top_nodes
            )
        else:
            existing_block = "\n".join(
                f"- id={s.id} folder={s.folder} title={s.title!r}" for s in nearest
            )
        turns_block = "\n".join(f"[{t.role} ({t.lang_hint})]: {t.text}" for t in turns)
        system_prompt = (
            "You are the Obsidian Synaptic Graph Dream Gardener. "
            "Extract durable user facts, projects, preferences, people, and goals into "
            "strict SynapticGraphGardenerDelta JSON. Reuse existing node IDs when updating."
        )
        user_prompt = (
            f"Existing nearby nodes:\n{existing_block or '(none)'}\n\n"
            f"Recent turns:\n{turns_block}"
        )
        return [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]

    def _is_aborted(self) -> bool:
        return self._bus is not None and self._bus.dream_abort_event.is_set()

    async def _invoke_dream_llm(
        self,
        dream_llm_fn: DreamLLMFn,
        messages: list[dict[str, str]],
    ) -> Mapping[str, Any] | str | None:
        if self._is_aborted():
            return None

        result = dream_llm_fn(messages, SYNAPTIC_GARDENER_SCHEMA)
        if not inspect.isawaitable(result):
            return None if self._is_aborted() else result

        llm_task = asyncio.ensure_future(result)
        if self._bus is None:
            return await llm_task

        abort_task = asyncio.ensure_future(self._bus.dream_abort_event.wait())
        try:
            done, _ = await asyncio.wait(
                {llm_task, abort_task},
                return_when=asyncio.FIRST_COMPLETED,
            )
            if abort_task in done or self._is_aborted():
                if not llm_task.done():
                    llm_task.cancel()
                    try:
                        await llm_task
                    except asyncio.CancelledError:
                        pass
                return None
            return await llm_task
        finally:
            if not abort_task.done():
                abort_task.cancel()
                try:
                    await abort_task
                except asyncio.CancelledError:
                    pass

    def _find_cosine_merge_target(self, title: str, summary: str) -> str | None:
        candidate_vec = self.embedder.embed_passage(f"{title}\n{summary}".strip())
        if not np.any(candidate_vec) or not self._node_ids_ordered:
            return None
        sims = self._embedding_matrix @ candidate_vec
        best_idx = int(np.argmax(sims))
        best_sim = float(sims[best_idx])
        if best_sim > self._effective_merge_threshold():
            return self._node_ids_ordered[best_idx]
        return None

    def _apply_gardener_delta(self, delta: SynapticGraphGardenerDelta) -> DreamCycleResult:
        """Apply validated delta with deterministic cosine merge, max-6 links, and episodic log."""
        now_iso = _utc_now_iso()
        merged_ids: list[str] = []
        created_ids: list[str] = []
        reinforced_ids: list[str] = []
        edges_added = 0
        id_aliases: dict[str, str] = {}

        with self._lock:
            for item in delta.upsert_nodes:
                existing = self._nodes.get(item.id)
                if existing is None:
                    merge_target_id = self._find_cosine_merge_target(item.title, item.summary)
                    if merge_target_id is not None:
                        existing = self._nodes[merge_target_id]
                        id_aliases[item.id] = merge_target_id

                if existing is not None:
                    merged_tags = list(dict.fromkeys([*existing.tags, *item.tags]))
                    if item.summary.strip() and item.summary.strip() not in existing.summary:
                        merged_summary = (
                            f"{existing.summary}\n\n{item.summary.strip()}".strip()
                            if existing.summary.strip()
                            else item.summary.strip()
                        )
                    else:
                        merged_summary = existing.summary
                    updated = MemoryNode(
                        id=existing.id,
                        folder=existing.folder,
                        title=existing.title or item.title,
                        type=existing.type,
                        salience=max(existing.salience, float(item.salience)),
                        decay_exempt=existing.decay_exempt,
                        last_activated=now_iso,
                        activation_count=existing.activation_count + 1,
                        lang=existing.lang,
                        tags=merged_tags,
                        summary=merged_summary,
                        links=existing.links,
                        file_path=existing.file_path,
                    )
                    self.upsert_node(updated)
                    merged_ids.append(existing.id)
                else:
                    new_node = MemoryNode(
                        id=item.id,
                        folder=item.folder,
                        title=item.title,
                        type=item.type,
                        salience=float(item.salience),
                        decay_exempt=(item.folder == "00_Core_Identity"),
                        last_activated=now_iso,
                        activation_count=1,
                        lang="mixed",
                        tags=list(dict.fromkeys(item.tags)),
                        summary=item.summary.strip(),
                    )
                    self.upsert_node(new_node)
                    created_ids.append(new_node.id)

            # Group edges by canonical source node before atomic persistence + max-6 pruning.
            edges_by_source: dict[str, list[SynapticEdge]] = {}
            for edge in delta.add_edges:
                src_id = id_aliases.get(edge.source_id, edge.source_id)
                tgt_id = id_aliases.get(edge.target_id, edge.target_id)
                if src_id not in self._nodes or src_id == tgt_id:
                    continue
                edges_by_source.setdefault(src_id, []).append(
                    SynapticEdge(target_id=tgt_id, weight=float(edge.weight), relation=edge.relation)
                )

            for src_id, new_edges in edges_by_source.items():
                src_node = self._nodes[src_id]
                combined = prune_outgoing_links(
                    [*src_node.links, *new_edges],
                    self_id=src_node.id,
                    max_links=MAX_OUTGOING_LINKS,
                )
                src_node.links = combined
                self.upsert_node(src_node)
                edges_added += len(new_edges)

            for raw_id in delta.reinforce_ids:
                nid = id_aliases.get(raw_id, raw_id)
                node = self._nodes.get(nid)
                if node is None:
                    continue
                node.salience = min(1.0, round(node.salience + 0.05, 4))
                node.activation_count += 1
                node.last_activated = now_iso
                self.upsert_node(node)
                reinforced_ids.append(nid)

            episodic_path_str: str | None = None
            if delta.episodic_summary.strip():
                episodic_path_str = self._append_episodic_summary(delta.episodic_summary.strip())

        return DreamCycleResult(
            ran=True,
            aborted=False,
            reason="completed",
            merged_ids=tuple(dict.fromkeys(merged_ids)),
            created_ids=tuple(dict.fromkeys(created_ids)),
            reinforced_ids=tuple(dict.fromkeys(reinforced_ids)),
            edges_added=edges_added,
            episodic_log_path=episodic_path_str,
        )

    def _append_episodic_summary(self, summary_line: str) -> str:
        now = datetime.now(timezone.utc)
        date_str = now.strftime("%Y-%m-%d")
        time_str = now.strftime("%H:%M:%SZ")
        self._episodes.append(
            {
                "date": date_str,
                "time": time_str,
                "timestamp": _utc_now_iso(now),
                "summary": summary_line,
            }
        )
        self._persist_episodes()

        if not self._legacy_markdown_sync:
            self._persist_brain_manifest()
            return str(self.episodes_path)

        log_id = f"episodic-{date_str}"
        log_path = self.memory_brain_path / "04_Episodic_Logs" / f"{date_str}.md"
        existing = self._nodes.get(log_id)
        entry = f"- [{time_str}] {summary_line}"
        if existing is None and log_path.exists():
            existing = parse_obsidian_markdown(
                log_path.read_text(encoding="utf-8"),
                file_path=log_path,
                folder="04_Episodic_Logs",
            )
        if existing is None:
            node = MemoryNode(
                id=log_id,
                folder="04_Episodic_Logs",
                title=f"Episodic Log {date_str}",
                type="fact",
                salience=0.45,
                decay_exempt=False,
                last_activated=_utc_now_iso(now),
                activation_count=1,
                lang="mixed",
                tags=["episodic", date_str],
                summary=entry,
                file_path=log_path,
            )
        else:
            merged_body = f"{existing.summary}\n{entry}".strip() if existing.summary else entry
            node = MemoryNode(
                id=existing.id,
                folder="04_Episodic_Logs",
                title=existing.title,
                type=existing.type,
                salience=existing.salience,
                decay_exempt=existing.decay_exempt,
                last_activated=_utc_now_iso(now),
                activation_count=existing.activation_count + 1,
                lang=existing.lang,
                tags=existing.tags,
                summary=merged_body,
                links=existing.links,
                file_path=log_path,
            )
        self.upsert_node(node)
        return str(log_path)

    async def run_dream_cycle(
        self,
        dream_llm_fn: DreamLLMFn,
        *,
        idle_seconds: float,
        is_gaming: bool = False,
        mem_available_gb_override: float | None = None,
        now: float | None = None,
        cloud_dream: bool = False,
    ) -> DreamCycleResult:
        """Run one guarded Dream Gardener cycle with immediate ``dream_abort_event`` preemption."""
        if self._is_aborted():
            return DreamCycleResult(ran=False, aborted=True, reason="dream_abort_event")

        guards = self.check_dream_guards(
            idle_seconds=idle_seconds,
            is_gaming=is_gaming,
            mem_available_gb_override=mem_available_gb_override,
            now=now,
            cloud_dream=cloud_dream,
        )
        if not guards.allowed:
            return DreamCycleResult(ran=False, aborted=False, reason=guards.reason)

        with self._lock:
            turns_snapshot = list(self._pending_turns)

        messages = self._build_dream_messages(turns_snapshot)
        raw_response = await self._invoke_dream_llm(dream_llm_fn, messages)
        if raw_response is None or self._is_aborted():
            return DreamCycleResult(ran=False, aborted=True, reason="dream_abort_event")

        try:
            if isinstance(raw_response, str):
                delta = SynapticGraphGardenerDelta.model_validate_json(raw_response)
            else:
                delta = SynapticGraphGardenerDelta.model_validate(raw_response)
        except ValidationError as exc:
            logger.warning("Dream Gardener output failed schema validation: %s", exc)
            return DreamCycleResult(ran=False, aborted=False, reason="invalid_schema")

        if self._is_aborted():
            return DreamCycleResult(ran=False, aborted=True, reason="dream_abort_event")

        result = self._apply_gardener_delta(delta)
        with self._lock:
            # Consume only the snapshot turns so turns arriving concurrently aren't lost.
            for _ in range(min(len(turns_snapshot), len(self._pending_turns))):
                self._pending_turns.popleft()
            remaining = len(self._pending_turns)

        if self._bus is not None:
            await self._bus.publish(
                TelemetryUpdateEvent(
                    source="memory_graph",
                    dream_state="idle",
                    pending_turns=remaining,
                )
            )
        return result

    def apply_salience_decay(self, now: datetime | None = None) -> DecayReport:
        """Apply 14-day exponential salience decay and archive nodes falling below ``0.15``."""
        now_dt = _parse_iso_datetime(now or datetime.now(timezone.utc))
        evaluated = 0
        decayed = 0
        exempt_skipped = 0
        archived: list[str] = []

        with self._lock:
            self.ensure_brain_layout()
            for node in list(self._nodes.values()):
                evaluated += 1
                if node.decay_exempt:
                    exempt_skipped += 1
                    continue
                last_dt = _parse_iso_datetime(node.last_activated)
                delta_days = max(0.0, (now_dt - last_dt).total_seconds() / 86400.0)
                if delta_days <= 0.0:
                    continue

                new_salience = node.salience * (0.5 ** (delta_days / DECAY_HALF_LIFE_DAYS))
                if new_salience < ARCHIVE_SALIENCE_THRESHOLD:
                    archived_node = MemoryNode(
                        id=node.id,
                        folder=node.folder,
                        title=node.title,
                        type=node.type,
                        salience=round(new_salience, 4),
                        decay_exempt=node.decay_exempt,
                        last_activated=node.last_activated,
                        activation_count=node.activation_count,
                        lang=node.lang,
                        tags=node.tags,
                        summary=node.summary,
                        links=node.links,
                        file_path=node.file_path,
                    )
                    json_src = (self.nodes_dir / f"{node.id}.json").resolve()
                    json_archive = (self.json_archive_dir / f"{node.id}.json").resolve()
                    atomic_write_text(
                        json_archive,
                        json.dumps(_node_to_json_dict(archived_node), indent=2, ensure_ascii=False) + "\n",
                    )
                    if json_src.exists():
                        json_src.unlink(missing_ok=True)
                        self._path_to_id.pop(json_src, None)

                    src_path = node.file_path
                    if self._legacy_markdown_sync or (src_path is not None and src_path.suffix.lower() == ".md"):
                        dest_name = src_path.name if (src_path is not None and src_path.suffix.lower() == ".md") else f"{node.id}.md"
                        archive_path = (self.archive_dir / dest_name).resolve()
                        atomic_write_text(archive_path, render_obsidian_markdown(archived_node))
                        if src_path is not None and src_path.resolve() != archive_path:
                            src_path.unlink(missing_ok=True)
                            self._path_to_id.pop(src_path.resolve(), None)

                    self._nodes.pop(node.id, None)
                    self._embeddings.pop(node.id, None)
                    self._delete_sqlite_node(node.id)
                    archived.append(node.id)
                else:
                    updated = MemoryNode(
                        id=node.id,
                        folder=node.folder,
                        title=node.title,
                        type=node.type,
                        salience=round(new_salience, 4),
                        decay_exempt=node.decay_exempt,
                        last_activated=node.last_activated,
                        activation_count=node.activation_count,
                        lang=node.lang,
                        tags=node.tags,
                        summary=node.summary,
                        links=node.links,
                        file_path=node.file_path,
                    )
                    self.upsert_node(updated)
                    decayed += 1

            if archived:
                self._rebuild_memory_matrices()
                self._persist_brain_manifest()

        return DecayReport(
            evaluated=evaluated,
            decayed=decayed,
            archived=tuple(archived),
            exempt_skipped=exempt_skipped,
        )


__all__ = [
    "ARCHIVE_SALIENCE_THRESHOLD",
    "DECAY_HALF_LIFE_DAYS",
    "DREAM_MIN_IDLE_S",
    "DREAM_MIN_PENDING_TURNS",
    "DREAM_MIN_RAM_GB",
    "DREAM_OLDEST_TURN_AGE_S",
    "DecayReport",
    "DreamCycleResult",
    "DreamGuardStatus",
    "DreamLLMFn",
    "EMBEDDING_DIM",
    "ENTITY_MERGE_THRESHOLD",
    "GARDENER_FOLDERS",
    "GardenerAddEdge",
    "GardenerUpsertNode",
    "MAX_OUTGOING_LINKS",
    "MemoryGraph",
    "MemoryNode",
    "MemorySnippet",
    "MultilingualEmbedder",
    "PendingTurn",
    "SYNAPTIC_GARDENER_SCHEMA",
    "SynapticEdge",
    "SynapticGraphGardenerDelta",
    "VAULT_FOLDERS",
    "atomic_write_text",
    "format_memory_context",
    "mem_available_gb",
    "parse_obsidian_markdown",
    "prune_outgoing_links",
    "render_obsidian_markdown",
]
