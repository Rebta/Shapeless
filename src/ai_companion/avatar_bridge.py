"""Track 2 Avatar Bridge, Streaming Tag Parser, Bilingual Lang Detection & 60 Hz Lip-Sync."""
from __future__ import annotations

import asyncio
import html
import json
import logging
import math
import re
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
from PySide6.QtCore import QObject, Property, Signal, Slot
from PySide6.QtGui import QGuiApplication

from ai_companion.bus import (
    AIBus,
    AIConfig,
    AvatarStateEvent,
    LlmTokenChunkEvent,
    TelemetryUpdateEvent,
    ToolCallRequestedEvent,
    ToolResultReadyEvent,
    TtsSpeakClauseEvent,
    UserInputEvent,
    VALID_EMOTES,
    VadSpeechStartEvent,
)
from core.paths import AppPaths

logger = logging.getLogger(__name__)

_VALID_EMOTE_SET: frozenset[str] = frozenset(VALID_EMOTES)

_LINGUA_DETECTOR: Any = None
_LINGUA_CHECKED: bool = False

_FRENCH_DIACRITICS_RE = re.compile(r"[àâäçéèêëîïôöùûüÿœæÀÂÄÇÉÈÊËÎÏÔÖÙÛÜŸŒÆ]")
_FRENCH_ELISION_RE = re.compile(r"\b(?:c|d|j|l|m|n|s|t|qu)'[a-zàâäéèêëîïôöùûüÿœæh]", re.IGNORECASE)
_WORD_RE = re.compile(r"[a-zàâäçéèêëîïôöùûüÿœæ]+", re.IGNORECASE)

_FRENCH_STOPWORDS: frozenset[str] = frozenset(
    {
        "le", "la", "les", "un", "une", "des", "du", "de", "et", "ou", "est",
        "sont", "suis", "es", "avons", "avez", "ont", "je", "tu", "il", "elle",
        "on", "nous", "vous", "ils", "elles", "me", "te", "se", "ne", "pas",
        "plus", "rien", "jamais", "pour", "avec", "sans", "dans", "sur", "sous",
        "chez", "par", "vers", "ce", "cette", "ces", "ca", "ça", "stp", "svp",
        "oui", "non", "mais", "donc", "car", "si", "que", "qui", "quoi",
        "quand", "comment", "pourquoi", "où", "mon", "ton", "son", "ma", "ta",
        "sa", "mes", "tes", "ses", "notre", "votre", "leur", "très", "trop",
        "bien", "mal", "tout", "tous", "toute", "toutes", "fait", "faire",
        "dit", "dire", "voir", "veux", "veut", "peux", "peut", "faut",
        "bonjour", "salut", "merci", "attends", "écoute", "regarde", "voilà",
        "voila", "déjà", "encore", "aussi", "alors", "puis", "ensuite",
        "parce", "comme", "vraiment", "carrément", "ouais", "bah", "hein",
        "vérifie", "verifie", "deux", "secondes", "maintenant", "ici", "là",
    }
)

_ENGLISH_STOPWORDS: frozenset[str] = frozenset(
    {
        "the", "a", "an", "is", "are", "was", "were", "am", "be", "been",
        "being", "have", "has", "had", "do", "does", "did", "will", "would",
        "could", "should", "can", "may", "might", "must", "i", "you", "he",
        "she", "it", "we", "they", "me", "him", "her", "us", "them", "my",
        "your", "his", "its", "our", "their", "this", "that", "these", "those",
        "in", "on", "at", "to", "for", "of", "with", "by", "from", "about",
        "into", "through", "and", "or", "but", "if", "because", "while",
        "when", "where", "what", "which", "who", "how", "why", "not", "no",
        "yes", "yeah", "yep", "nope", "okay", "ok", "please", "thanks",
        "thank", "hello", "hey", "hi", "just", "really", "very", "much",
        "more", "some", "any", "all", "there", "here", "now", "then", "well",
        "actually", "wait", "look", "check", "make", "get", "got", "going",
        "want", "need", "think", "know", "right", "sure", "let", "ready",
        "build", "code", "shader", "inverted",
    }
)

_TAG_EXACT_RE = re.compile(r"^\[(?:emote:([a-zA-Z0-9_-]*)|fr|en)\]$", re.IGNORECASE)
_SHORT_TAG_PREFIX_RE = re.compile(r"^\[[a-zA-Z][a-zA-Z0-9_:-]{0,24}$")
_LEADING_EMOTE_TAG_RE = re.compile(r"^\[[a-zA-Z][a-zA-Z_-]{1,22}\]$")
_CLAUSE_COMMA_MIN_WORDS = 5

_EMOTE_ALIASES: dict[str, str] = {
    "joking": "smug",
    "teasing": "smug",
    "playful": "smug",
    "cheeky": "smug",
    "witty": "smug",
    "mischievous": "smug",
    "happy": "joy",
    "cheerful": "joy",
    "smiling": "joy",
    "grinning": "joy",
    "warm": "joy",
    "excited": "hyped",
    "pumped": "hyped",
    "stoked": "hyped",
    "enthusiastic": "hyped",
    "chuckle": "laughing",
    "chuckling": "laughing",
    "amused": "laughing",
    "giggling": "laughing",
    "lol": "laughing",
    "pondering": "thinking",
    "thoughtful": "thinking",
    "hmm": "thinking",
    "intrigued": "curious",
    "interested": "curious",
    "curiosity": "curious",
    "sarcastic": "ironic",
    "deadpan": "ironic",
    "dry": "ironic",
    "shocked": "flabbergasted",
    "amazed": "flabbergasted",
    "astonished": "flabbergasted",
    "wow": "surprised",
    "angry": "anger",
    "annoyed": "anger",
    "frustrated": "anger",
    "mad": "anger",
    "sad": "sadness",
    "sorry": "sadness",
    "apologetic": "sadness",
    "sympathetic": "sadness",
    "calm": "neutral",
    "relaxed": "neutral",
    "chill": "neutral",
    "proud": "confident",
    "bold": "confident",
    "determined": "confident",
    "uncertain": "unsure",
    "hesitant": "unsure",
    "doubtful": "unsure",
}


_STAGE_ACTION_EMOTE_KEYWORDS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("laugh", "chuckle", "giggle", "snicker", "cackle", "snort", "rire", "rigole"), "laughing"),
    (("smirk", "wink", "grin", "teas", "cligne", "sourire en coin"), "smug"),
    (("smile", "beam", "cheer", "clap", "sourit", "sourire"), "joy"),
    (("scratch", "tilt", "squint", "frown", "gratte"), "confused"),
    (("shrug", "hesitat", "hausse"), "unsure"),
    (("sigh", "groan", "pout", "soupir"), "sadness"),
    (("gasp", "blink", "wide eyes", "jaw"), "surprised"),
    (("think", "ponder", "tap", "chin", "hum", "réfléch"), "thinking"),
    (("roll", "deadpan", "glare"), "ironic"),
    (("nod", "lean", "pause", "clear", "throat", "cough", "yawn", "wave", "sip", "stretch", "whisper", "mutter", "blush", "facepalm", "stare"), "neutral"),
)
_ACTION_BODY_RE = re.compile(r"^[a-zA-ZÀ-ÿ][a-zA-ZÀ-ÿ0-9\s,'’\-]{0,54}$")
_PAREN_STAGE_RE = re.compile(
    r"\(\s*(?:sighs?|laughs?|chuckles?|giggles?|smiles?|grins?|winks?|shrugs?|nods?|blinks?|yawns?|clears?\s+throat|scratches?\s+head|pauses?|whispers?)\s*\)",
    re.IGNORECASE,
)
_TTS_EMOJI_RE = re.compile(
    r"[\U0001F300-\U0001FAFF\U00002600-\U000027BF\u200d\ufe0f]+"
)


def _match_stage_direction(inner: str, *, at_turn_start: bool = False) -> tuple[bool, str | None]:
    """Return ``(is_stage_direction, inferred_emote)`` for text inside ``*...*``."""
    cleaned = inner.strip()
    if not cleaned or len(cleaned) > 56:
        return False, None
    low = cleaned.lower()
    for keywords, emote in _STAGE_ACTION_EMOTE_KEYWORDS:
        if any(kw in low for kw in keywords):
            return True, emote
    # At the very start of a turn, short gerund/3rd-person actions like *Adjusting glasses*
    # or *Looking around* are stage directions rather than spoken words.
    words = low.split()
    if at_turn_start and 1 <= len(words) <= 5:
        first = words[0]
        if first.endswith(("ing", "s")) and first not in ("yes", "this", "its", "it's", "that's", "here's"):
            return True, None
    return False, None


def _sanitize_for_tts(text: str) -> str:
    """Ensure Kokoro TTS receives only clean, speakable oral words (no markdown/stage cues)."""
    out = _PAREN_STAGE_RE.sub(" ", text)
    out = _TTS_EMOJI_RE.sub("", out)
    # Strip markdown formatting markers while keeping the spoken words inside
    out = out.replace("`", "")
    out = re.sub(r"\*{1,3}([^*]+)\*{1,3}", r"\1", out)
    out = re.sub(r"_{1,2}([^_]+)_{1,2}", r"\1", out)
    out = re.sub(r"(?m)^\s{0,3}#{1,6}\s+", "", out)
    out = re.sub(r"(?m)^\s*[-*•]\s+", "", out)
    out = out.replace("*", "")
    out = re.sub(r"\s{2,}", " ", out)
    return out.strip()


def _resolve_emote_token(raw: str) -> str | None:
    """Resolve an exact valid emote ID or common LLM shorthand alias."""
    key = raw.strip().lower()
    if key in _VALID_EMOTE_SET:
        return key
    return _EMOTE_ALIASES.get(key)


def _get_lingua_detector() -> Any:
    """Lazily instantiate a French/English restricted lingua detector if installed."""
    global _LINGUA_DETECTOR, _LINGUA_CHECKED
    if not _LINGUA_CHECKED:
        _LINGUA_CHECKED = True
        try:
            from lingua import Language, LanguageDetectorBuilder  # type: ignore[import-not-found]

            _LINGUA_DETECTOR = LanguageDetectorBuilder.from_languages(
                Language.FRENCH, Language.ENGLISH
            ).build()
        except Exception:
            _LINGUA_DETECTOR = None
    return _LINGUA_DETECTOR


def _heuristic_fr_en(text: str, default: str = "en") -> str:
    """Fast pure-Python French/English heuristic for bilingual FR/EN code-switching."""
    fr_score = 0
    en_score = 0

    fr_score += 2 * len(_FRENCH_DIACRITICS_RE.findall(text))
    fr_score += 2 * len(_FRENCH_ELISION_RE.findall(text))

    words = [w.lower() for w in _WORD_RE.findall(text)]
    for w in words:
        if w in _FRENCH_STOPWORDS:
            fr_score += 2
        if w in _ENGLISH_STOPWORDS:
            en_score += 2

    if fr_score > en_score:
        return "fr"
    if en_score > fr_score:
        return "en"
    return "fr" if default == "fr" else "en"


def detect_clause_lang(text: str, default: str = "en") -> str:
    """Detect whether a spoken clause is French (``'fr'``) or English (``'en'``)."""
    cleaned = text.strip()
    fallback = "fr" if default == "fr" else "en"
    if not cleaned:
        return fallback

    # Fast diacritics/elision check prevents lingua from misclassifying short French snippets
    if _FRENCH_DIACRITICS_RE.search(cleaned) or _FRENCH_ELISION_RE.search(cleaned):
        heur = _heuristic_fr_en(cleaned, default=fallback)
        if heur == "fr":
            return "fr"

    detector = _get_lingua_detector()
    if detector is not None:
        try:
            detected = detector.detect_language_of(cleaned)
            if detected is not None:
                iso_name = getattr(detected, "name", "").upper()
                if iso_name == "FRENCH":
                    return "fr"
                if iso_name == "ENGLISH":
                    return "en"
        except Exception:
            logger.debug("lingua detection failed; falling back to heuristic", exc_info=True)

    return _heuristic_fr_en(cleaned, default=fallback)


def _could_be_tag_prefix(buf: str) -> bool:
    """Return True if ``buf`` (starting with ``'['``) could grow into a valid control/emote tag."""
    low = buf.lower()
    if "\n" in low or len(low) > 40:
        return False
    if low == "[":
        return True
    for target in ("[fr]", "[en]"):
        if target.startswith(low):
            return True
    prefix = "[emote:"
    if len(low) <= len(prefix) and prefix.startswith(low):
        return True
    if low.startswith(prefix) and "]" not in low[len(prefix) : -1]:
        return True
    return bool(_SHORT_TAG_PREFIX_RE.match(low))


class StreamingTagParser:
    """Incrementally strips ``[emote:...]`` / ``[fr]`` / ``[en]`` tags and splits TTS clauses."""

    def __init__(self, bus: AIBus | None = None) -> None:
        self._bus = bus
        self._turn_id: str = ""
        self._current_emote: str = "neutral"
        self._clause_index: int = 0
        self._tag_buf: str = ""
        self._action_buf: str = ""
        self._clause_buf: str = ""
        self._clean_text: str = ""
        self._explicit_lang: str | None = None
        self._suppress_leading_space: bool = True

    @property
    def current_emote(self) -> str:
        return self._current_emote

    @property
    def clean_text(self) -> str:
        return self._clean_text

    def reset(self, turn_id: str = "") -> None:
        """Reset parser state for a new assistant response turn."""
        self._turn_id = turn_id
        self._current_emote = "neutral"
        self._clause_index = 0
        self._tag_buf = ""
        self._action_buf = ""
        self._clause_buf = ""
        self._clean_text = ""
        self._explicit_lang = None
        self._suppress_leading_space = True

    def attach(self, bus: AIBus) -> Callable[[], None]:
        """Subscribe this parser to ``LlmTokenChunkEvent`` on ``bus``."""
        self._bus = bus
        return bus.subscribe(LlmTokenChunkEvent, self.feed)

    def _emit_clause(self, raw_clause: str, lang_override: str | None = None) -> TtsSpeakClauseEvent | None:
        text = _sanitize_for_tts(raw_clause)
        if not text:
            return None
        lang = lang_override or self._explicit_lang or detect_clause_lang(text)
        ev = TtsSpeakClauseEvent(
            text=text,
            lang=lang,
            emote=self._current_emote,
            turn_id=self._turn_id,
            clause_index=self._clause_index,
        )
        self._clause_index += 1
        return ev

    def _apply_control_tag(self, tag: str, emitted: list[TtsSpeakClauseEvent]) -> bool:
        """Handle ``[emote:...]``, shorthand ``[joy]``/``[joking]``, ``[fr]``, or ``[en]`` tags."""
        low = tag.lower()
        if low.startswith("[emote:") and low.endswith("]"):
            candidate = low[7:-1].strip()
            self._current_emote = _resolve_emote_token(candidate) or "neutral"
            self._suppress_leading_space = True
            return True

        if low in ("[fr]", "[en]"):
            new_lang = low[1:-1]
            if self._clause_buf.strip():
                prev_lang = self._explicit_lang or detect_clause_lang(self._clause_buf)
                if prev_lang != new_lang:
                    ev = self._emit_clause(self._clause_buf, lang_override=prev_lang)
                    if ev is not None:
                        emitted.append(ev)
                    self._clause_buf = ""
            self._explicit_lang = new_lang
            self._suppress_leading_space = True
            return True

        if low.startswith("[") and low.endswith("]"):
            inner = low[1:-1].strip()
            mapped = _resolve_emote_token(inner)
            if mapped is not None:
                self._current_emote = mapped
                self._suppress_leading_space = True
                return True
            # Strip any invented leading single-word emotion tag at turn start so it never leaks to UI/TTS
            if not self._clean_text.strip() and _LEADING_EMOTE_TAG_RE.match(tag):
                self._current_emote = "neutral"
                self._suppress_leading_space = True
                return True

        return False

    def _consume_clean_chars(self, text: str, is_final: bool, emitted: list[TtsSpeakClauseEvent]) -> str:
        """Append clean display text, apply spacing normalization, and split completed clauses."""
        out_chars: list[str] = []
        for ch in text:
            if self._suppress_leading_space and ch in (" ", "\t"):
                if not self._clean_text and not out_chars:
                    continue
                if (out_chars and out_chars[-1] in (" ", "\t", "\n")) or (
                    not out_chars and self._clean_text.endswith((" ", "\t", "\n"))
                ):
                    continue
            self._suppress_leading_space = False
            out_chars.append(ch)
            self._clause_buf += ch

        clean_delta = "".join(out_chars)
        self._clean_text += clean_delta
        self._drain_clauses(is_final=is_final, emitted=emitted)
        return clean_delta

    def _drain_clauses(self, is_final: bool, emitted: list[TtsSpeakClauseEvent]) -> None:
        """Extract completed clauses from ``self._clause_buf``."""
        while self._clause_buf:
            split_idx = -1
            buf = self._clause_buf
            n = len(buf)

            for i, ch in enumerate(buf):
                if ch in ("!", "?", ";"):
                    # Keep consecutive !/? together (e.g., "?!")
                    j = i + 1
                    while j < n and buf[j] in ("!", "?"):
                        j += 1
                    if j < n or is_final or buf[j - 1] in ("!", "?", ";"):
                        split_idx = j
                        break
                elif ch in (".", ":"):
                    prev_is_digit = i > 0 and buf[i - 1].isdigit()
                    next_char = buf[i + 1] if i + 1 < n else ""
                    if prev_is_digit and next_char.isdigit():
                        continue
                    if ch == "." and next_char == ".":
                        continue
                    if ch == "." and prev_is_digit and not next_char and not is_final:
                        continue
                    if ch == ":" and prev_is_digit and not next_char and not is_final:
                        continue
                    split_idx = i + 1
                    break
                elif ch == ",":
                    prev_is_digit = i > 0 and buf[i - 1].isdigit()
                    next_char = buf[i + 1] if i + 1 < n else ""
                    if prev_is_digit and next_char.isdigit():
                        continue
                    word_count = len(_WORD_RE.findall(buf[:i]))
                    if word_count >= _CLAUSE_COMMA_MIN_WORDS:
                        split_idx = i + 1
                        break

            if split_idx > 0:
                segment = buf[:split_idx]
                self._clause_buf = buf[split_idx:].lstrip(" \t")
                ev = self._emit_clause(segment)
                if ev is not None:
                    emitted.append(ev)
                self._explicit_lang = None
            else:
                break

        if is_final and self._clause_buf.strip():
            ev = self._emit_clause(self._clause_buf)
            if ev is not None:
                emitted.append(ev)
            self._clause_buf = ""
            self._explicit_lang = None

    def parse_chunk(self, chunk: LlmTokenChunkEvent) -> tuple[str, list[TtsSpeakClauseEvent]]:
        """Synchronously parse a streaming ``LlmTokenChunkEvent`` into clean text and TTS clauses."""
        if chunk.turn_id and chunk.turn_id != self._turn_id:
            self.reset(turn_id=chunk.turn_id)

        emitted: list[TtsSpeakClauseEvent] = []
        clean_parts: list[str] = []

        for ch in chunk.delta_text:
            if self._tag_buf:
                self._tag_buf += ch
                if ch == "]":
                    candidate = self._tag_buf
                    self._tag_buf = ""
                    if not self._apply_control_tag(candidate, emitted):
                        clean_parts.append(
                            self._consume_clean_chars(candidate, is_final=False, emitted=emitted)
                        )
                elif not _could_be_tag_prefix(self._tag_buf):
                    flushed = self._tag_buf
                    self._tag_buf = ""
                    clean_parts.append(
                        self._consume_clean_chars(flushed, is_final=False, emitted=emitted)
                    )
            elif self._action_buf:
                if ch == "*":
                    # Handle closing * of *stage direction* or **bold** marker
                    if self._action_buf == "*":
                        # Opening "**" bold marker: silently drop asterisks so words speak cleanly
                        self._action_buf = ""
                        continue
                    inner = self._action_buf[1:]
                    self._action_buf = ""
                    is_stage, inferred_emote = _match_stage_direction(
                        inner, at_turn_start=(not self._clean_text.strip())
                    )
                    if is_stage:
                        if inferred_emote and self._current_emote == "neutral":
                            self._current_emote = inferred_emote
                        self._suppress_leading_space = True
                    else:
                        # Emphasis like *really* -> keep spoken words without asterisks
                        clean_parts.append(
                            self._consume_clean_chars(inner, is_final=False, emitted=emitted)
                        )
                else:
                    self._action_buf += ch
                    inner_so_far = self._action_buf[1:]
                    # Immediately bail on math/bullets ("* ") or non-action strings
                    if (
                        len(inner_so_far) > 56
                        or "\n" in inner_so_far
                        or not _ACTION_BODY_RE.match(inner_so_far)
                    ):
                        flushed = self._action_buf
                        self._action_buf = ""
                        clean_parts.append(
                            self._consume_clean_chars(flushed, is_final=False, emitted=emitted)
                        )
            elif ch == "[":
                self._tag_buf = "["
            elif ch == "*":
                self._action_buf = "*"
            else:
                clean_parts.append(self._consume_clean_chars(ch, is_final=False, emitted=emitted))

        if chunk.is_final:
            if self._tag_buf:
                flushed = self._tag_buf
                self._tag_buf = ""
                clean_parts.append(
                    self._consume_clean_chars(flushed, is_final=True, emitted=emitted)
                )
            elif self._action_buf:
                flushed = self._action_buf.lstrip("*")
                self._action_buf = ""
                if flushed:
                    clean_parts.append(
                        self._consume_clean_chars(flushed, is_final=True, emitted=emitted)
                    )
                else:
                    self._drain_clauses(is_final=True, emitted=emitted)
            else:
                self._drain_clauses(is_final=True, emitted=emitted)

        return ("".join(clean_parts), emitted)

    async def feed(self, chunk: LlmTokenChunkEvent) -> str:
        """Parse a streaming chunk and publish any completed ``TtsSpeakClauseEvent`` on ``AIBus``."""
        clean_delta, clauses = self.parse_chunk(chunk)
        if self._bus is not None:
            for clause in clauses:
                await self._bus.publish(clause)
        return clean_delta


class RmsLipSyncTracker:
    """60 Hz EMA-smoothed RMS envelope tracker mapping 24 kHz PCM to 3 anime mouth states."""

    CLOSED_THRESHOLD: float = 0.025
    OPEN_THRESHOLD: float = 0.095
    EMA_ALPHA: float = 0.65

    def __init__(self, bus: AIBus | None = None) -> None:
        self._bus = bus
        self._ema: float = 0.0
        self._emote: str = "neutral"
        self._mouth_state: str = "closed"

    @property
    def ema(self) -> float:
        return self._ema

    @property
    def mouth_state(self) -> str:
        return self._mouth_state

    @property
    def emote(self) -> str:
        return self._emote

    def set_emote(self, emote: str) -> None:
        self._emote = emote if emote in _VALID_EMOTE_SET else "neutral"

    @classmethod
    def classify_mouth(cls, ema: float) -> str:
        if ema < cls.CLOSED_THRESHOLD:
            return "closed"
        if ema < cls.OPEN_THRESHOLD:
            return "half"
        return "open"

    def compute_state(
        self,
        pcm_chunk: np.ndarray | list[float] | tuple[float, ...],
        *,
        emote: str | None = None,
        clause_boundary: bool = False,
    ) -> AvatarStateEvent:
        """Update EMA RMS from a 24 kHz float32 PCM chunk (e.g. 400 samples) and return event."""
        if emote is not None:
            self.set_emote(emote)

        arr = np.asarray(pcm_chunk, dtype=np.float32).ravel()
        if arr.size == 0:
            rms = 0.0
        else:
            val = float(np.sqrt(np.mean(np.square(arr, dtype=np.float32))))
            rms = val if math.isfinite(val) else 0.0

        self._ema = self.EMA_ALPHA * rms + (1.0 - self.EMA_ALPHA) * self._ema
        self._mouth_state = self.classify_mouth(self._ema)
        is_speaking = self._mouth_state != "closed"

        return AvatarStateEvent(
            emote=self._emote,
            rms=round(self._ema, 6),
            mouth_open=self._mouth_state,
            is_speaking=is_speaking,
            clause_boundary=clause_boundary,
        )

    async def process_chunk(
        self,
        pcm_chunk: np.ndarray | list[float] | tuple[float, ...],
        *,
        emote: str | None = None,
        clause_boundary: bool = False,
    ) -> AvatarStateEvent:
        """Compute lip-sync state and publish ``AvatarStateEvent`` onto ``AIBus``."""
        event = self.compute_state(pcm_chunk, emote=emote, clause_boundary=clause_boundary)
        if self._bus is not None:
            await self._bus.publish(event)
        return event

    async def reset(self, *, clause_boundary: bool = False) -> AvatarStateEvent:
        """Immediately silence lip-sync (e.g. on ``VadSpeechStartEvent`` barge-in)."""
        self._ema = 0.0
        self._mouth_state = "closed"
        event = AvatarStateEvent(
            emote=self._emote,
            rms=0.0,
            mouth_open="closed",
            is_speaking=False,
            clause_boundary=clause_boundary,
        )
        if self._bus is not None:
            await self._bus.publish(event)
        return event


_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\(((?:file|https?)://[^)\s]+)\)")
_MD_INLINE_CODE_RE = re.compile(r"`([^`\n]+)`")
_MD_BOLD_RE = re.compile(r"\*\*([^*]+)\*\*")
_MD_ITALIC_RE = re.compile(r"(?<!\*)\*([^*\n]+)\*(?!\*)")


def extract_primary_artifact_link(markdown: str) -> str:
    """Return the first ``file://`` (or ``http(s)://``) link target in ``markdown``, if any."""
    if not markdown:
        return ""
    file_link = ""
    web_link = ""
    for _label, url in _MD_LINK_RE.findall(markdown):
        clean = url.strip()
        if clean.startswith("file://") and not file_link:
            file_link = clean
        elif clean.startswith(("https://", "http://")) and not web_link:
            web_link = clean
    return file_link or web_link


def _format_md_inline(escaped_text: str) -> str:
    """Apply inline Markdown formatting (links, code, bold, italic) to HTML-escaped text."""
    code_tokens: list[str] = []

    def _stash_code(match: re.Match[str]) -> str:
        idx = len(code_tokens)
        code_tokens.append(
            '<span style="background-color:#1E293B; color:#E0E7FF; '
            f'font-family:monospace;">&nbsp;{match.group(1)}&nbsp;</span>'
        )
        return f"\x00CODE{idx}\x00"

    out = _MD_INLINE_CODE_RE.sub(_stash_code, escaped_text)
    out = _MD_LINK_RE.sub(
        r'<a href="\2" style="color:#93C5FD; text-decoration:underline;">\1</a>',
        out,
    )
    out = _MD_BOLD_RE.sub(r'<b style="color:#F8FAFC;">\1</b>', out)
    out = _MD_ITALIC_RE.sub(r"<i>\1</i>", out)
    for idx, snippet in enumerate(code_tokens):
        out = out.replace(f"\x00CODE{idx}\x00", snippet)
    return out


def markdown_to_rich_html(markdown: str) -> str:
    """Convert artifact Markdown into crisp dark-glass HTML for Qt ``TextEdit.RichText``."""
    raw = (markdown or "").replace("\r\n", "\n").strip()
    if not raw:
        return ""

    blocks: list[str] = []
    lines = raw.split("\n")
    in_code = False
    code_lang = ""
    code_lines: list[str] = []
    para_lines: list[str] = []

    def _flush_para() -> None:
        if not para_lines:
            return
        joined = "<br/>".join(_format_md_inline(html.escape(p)) for p in para_lines)
        blocks.append(f'<p style="margin:0 0 8px 0; line-height:1.42;">{joined}</p>')
        para_lines.clear()

    def _flush_code() -> None:
        body = html.escape("\n".join(code_lines))
        lang_hdr = (
            f'<div style="color:#94A3B8; font-size:10px; margin-bottom:4px;">'
            f'{html.escape(code_lang.upper())}</div>'
            if code_lang
            else ""
        )
        blocks.append(
            '<div style="background-color:#0B1020; border:1px solid #2A3554; '
            'padding:8px 10px; margin:6px 0 10px 0;">'
            f'{lang_hdr}<pre style="margin:0; font-family:monospace; font-size:11px; '
            f'color:#C7D2FE; white-space:pre-wrap;">{body}</pre></div>'
        )
        code_lines.clear()

    for line in lines:
        stripped = line.strip()
        if stripped.startswith("```"):
            if in_code:
                _flush_code()
                in_code = False
                code_lang = ""
            else:
                _flush_para()
                in_code = True
                code_lang = stripped[3:].strip()
            continue

        if in_code:
            code_lines.append(line)
            continue

        if not stripped:
            _flush_para()
            continue

        heading_m = re.match(r"^(#{1,4})\s+(.+)$", stripped)
        if heading_m:
            _flush_para()
            lvl = len(heading_m.group(1))
            px = {1: 16, 2: 15, 3: 13, 4: 12}.get(lvl, 13)
            title_html = _format_md_inline(html.escape(heading_m.group(2).strip()))
            blocks.append(
                f'<p style="color:#F8FAFC; font-size:{px}px; font-weight:700; '
                f'margin:10px 0 5px 0;">{title_html}</p>'
            )
            continue

        bullet_m = re.match(r"^[-*+]\s+(.+)$", stripped)
        if bullet_m:
            _flush_para()
            item_html = _format_md_inline(html.escape(bullet_m.group(1).strip()))
            blocks.append(
                '<p style="margin:0 0 5px 10px; line-height:1.4;">'
                f'<span style="color:#A5B4FC;">&#8226;</span>&nbsp;{item_html}</p>'
            )
            continue

        num_m = re.match(r"^(\d+\.)\s+(.+)$", stripped)
        if num_m:
            _flush_para()
            item_html = _format_md_inline(html.escape(num_m.group(2).strip()))
            blocks.append(
                '<p style="margin:0 0 5px 10px; line-height:1.4;">'
                f'<span style="color:#A5B4FC; font-weight:700;">{html.escape(num_m.group(1))}</span>'
                f'&nbsp;{item_html}</p>'
            )
            continue

        para_lines.append(stripped)

    if in_code:
        _flush_code()
    _flush_para()

    return '<div style="color:#E2E8F0; font-size:12px;">' + "".join(blocks) + "</div>"


def load_avatar_manifest(
    avatar_pack: str = "starry_neko",
    manifest_path: Path | None = None,
) -> tuple[dict[str, Any], Path]:
    """Load avatar ``manifest.json``, preferring XDG user data dir over repo assets."""
    candidates: list[Path] = []
    if manifest_path is not None:
        candidates.append(Path(manifest_path).expanduser())
    candidates.append(AppPaths.user_data_dir() / "avatars" / avatar_pack / "manifest.json")
    candidates.append(AppPaths.AVATARS_DIR / avatar_pack / "manifest.json")

    for path in candidates:
        if path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return data, path.parent
            except Exception:
                logger.warning("Failed to parse avatar manifest at %s", path, exc_info=True)

    return {"avatar_name": avatar_pack, "canvas_size": [600, 1067], "fps": 24, "emotions": {}}, (
        AppPaths.AVATARS_DIR / avatar_pack
    )


class AvatarBridge(QObject):
    """PySide6 QObject bridge (exposed to QML as ``AiCompanionBridge``) for Widget 07."""

    avatarStateChanged = Signal()
    chatMessagesChanged = Signal()
    artifactChanged = Signal()
    artifactOpenChanged = Signal()
    telemetryOpenChanged = Signal()
    telemetryChanged = Signal()
    micToggleRequested = Signal(bool)
    isCompactChanged = Signal()
    manifestChanged = Signal()

    SPATIAL_TRIGGER_W3: str = "07_ai_assistant:W3"

    def __init__(
        self,
        bus: AIBus | None = None,
        ipc_bus: Any | None = None,
        config: AIConfig | None = None,
        manifest_path: Path | None = None,
        spatial_callback: Callable[[str, dict[str, Any]], Any] | None = None,
        cancel_job_callback: Callable[[str], Any] | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._bus = bus
        self._ipc_bus = ipc_bus
        self._config = config or AIConfig()
        self._spatial_callback = spatial_callback
        self._cancel_job_callback = cancel_job_callback

        manifest, base_dir = load_avatar_manifest(
            avatar_pack=self._config.avatar_pack,
            manifest_path=manifest_path,
        )
        self._manifest: dict[str, Any] = manifest
        self._manifest_json: str = json.dumps(manifest)
        self._avatar_base_dir: str = str(base_dir)
        self._fallback_cutout_path: str = str(
            AppPaths.AVATARS_DIR / "reference" / "ai_avatar_cutout.png"
        )

        self._parser = StreamingTagParser(bus=bus)
        self._lip_sync = RmsLipSyncTracker(bus=bus)

        self._current_emote: str = "neutral"
        self._current_pose: str = self._pose_for_emote("neutral")
        self._mouth_state: str = "closed"
        self._is_speaking: bool = False
        self._rms_level: float = 0.0
        self._clause_boundary: bool = False

        self._chat_messages: list[dict[str, Any]] = []
        self._turn_to_msg_idx: dict[str, int] = {}
        self._pending_discord_vc_turns: dict[str, str] = {}

        self._artifact_markdown: str = ""
        self._artifact_title: str = "Artifact & Code Drawer"
        self._artifact_open: bool = False
        self._telemetry_open: bool = False
        self._is_compact: bool = False

        self._telemetry: dict[str, Any] = {
            "active_model": self._config.desktop_model_name,
            "vram_mb": 1150,
            "vram_total_mb": 4096,
            "ram_gb": 0.0,
            "dream_state": "IDLE (14B mmap)",
            "pending_turns": 0,
            "mic_mode": self._config.voice_mode,
            "mic_active": False,
            "mic_state": "off",
            "mic_level": 0.0,
            "mic_error": "",
            "discord_broadcast": self._config.discord_broadcast,
            "discord_vc_listen": self._config.discord_vc_listen,
            "discord_vc_node": "",
            "cloud_jobs": [],
            "status_label": "STANDBY",
        }
        self._unsubs: list[Callable[[], None]] = []

        if bus is not None:
            self.attach_bus(bus)

    @property
    def parser(self) -> StreamingTagParser:
        return self._parser

    @property
    def lip_sync(self) -> RmsLipSyncTracker:
        return self._lip_sync

    def _pose_for_emote(self, emote: str) -> str:
        emotions = self._manifest.get("emotions", {})
        if isinstance(emotions, dict):
            entry = emotions.get(emote) or emotions.get("neutral")
            if isinstance(entry, dict) and entry.get("pose"):
                return str(entry["pose"])
        return "pose3_neutral"

    def _compute_status_label(self) -> str:
        if (
            not getattr(self._config, "is_enabled", True)
            or str(self._telemetry.get("active_model", "")).upper() == "DISABLED"
        ):
            return "AI DISABLED"
        jobs = self._telemetry.get("cloud_jobs") or []
        active_jobs = [j for j in jobs if str(j.get("status", "")) in ("running", "queued")]
        if active_jobs:
            tool = str(active_jobs[0].get("tool_name", "cloud"))
            return "CLOUD: NEON 4" if "delegate" in tool else "CLOUD: HYDROGEN 4"
        mic_state = str(self._telemetry.get("mic_state", "off") or "off").lower()
        if mic_state == "transcribing":
            return "TRANSCRIBING"
        if mic_state == "hearing":
            return "HEARING VOICE"
        if mic_state == "loading":
            return "LOADING STT"
        if self._telemetry.get("mic_active"):
            return "LISTENING"
        model = str(self._telemetry.get("active_model", ""))
        upper = model.upper()
        if "PAUSED" in upper:
            return "PAUSED (GAME)"
        if "CPU" in upper:
            return model.upper()
        if "QWEN 3.5" in upper or "QWEN3.5" in upper:
            return model.upper()
        if "1.5B" in upper:
            return "GAMING 1.5B"
        if "E2B" in upper or "2B" in upper or "1B" in upper:
            return f"GAMING {model}"
        if "3B" in upper:
            return "DESKTOP 3B"
        if "E4B" in upper or "4B" in upper:
            return f"DESKTOP {model}"
        return "STANDBY"

    def set_ai_disabled_state(self) -> None:
        """Reset live telemetry to zero-footprint disabled state and notify QML."""
        self._telemetry.update(
            {
                "active_model": "Disabled",
                "vram_mb": 0,
                "ram_gb": 0.0,
                "dream_state": "Disabled",
                "pending_turns": 0,
                "mic_active": False,
                "mic_state": "off",
                "mic_level": 0.0,
                "mic_error": "",
                "discord_broadcast": False,
                "discord_vc_listen": False,
                "discord_vc_node": "",
                "cloud_jobs": [],
                "status_label": "AI DISABLED",
            }
        )
        self.telemetryChanged.emit()

    def attach_bus(self, bus: AIBus) -> None:
        """Subscribe bridge handlers to all relevant Widget 07 ``AIBus`` topics."""
        self.detach_bus()
        self._bus = bus
        self._parser._bus = bus
        self._lip_sync._bus = bus
        self._unsubs = [
            bus.subscribe(UserInputEvent, self._on_user_input),
            bus.subscribe(LlmTokenChunkEvent, self._on_llm_chunk),
            bus.subscribe(AvatarStateEvent, self._on_avatar_state),
            bus.subscribe(ToolCallRequestedEvent, self._on_tool_requested),
            bus.subscribe(ToolResultReadyEvent, self._on_tool_result),
            bus.subscribe(TelemetryUpdateEvent, self._on_telemetry_update),
            bus.subscribe(VadSpeechStartEvent, self._on_vad_speech_start),
        ]

    def detach_bus(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()

    def _dispatch_async(self, coro: Any) -> None:
        """Schedule an async coroutine on the active loop or run it synchronously in tests."""
        try:
            loop = asyncio.get_running_loop()
            task = loop.create_task(coro)
            task.add_done_callback(self._log_task_exception)
        except RuntimeError:
            asyncio.run(coro)

    @staticmethod
    def _log_task_exception(task: asyncio.Task[Any]) -> None:
        if not task.cancelled() and task.exception() is not None:
            logger.error("Async bridge dispatch failed", exc_info=task.exception())

    async def _on_vad_speech_start(self, _event: VadSpeechStartEvent) -> None:
        await self._lip_sync.reset()

    def _on_user_input(self, event: UserInputEvent) -> None:
        """Display voice-transcribed user turns in the chat bubble stream."""
        cleaned = (event.text or "").strip()
        if not cleaned:
            return
        if event.source == "discord_vc":
            # Defer displaying Discord VC chatter until the AI actually decides to reply (not [SKIP])
            self._pending_discord_vc_turns[str(event.turn_id)] = cleaned
            if len(self._pending_discord_vc_turns) > 16:
                oldest = next(iter(self._pending_discord_vc_turns))
                self._pending_discord_vc_turns.pop(oldest, None)
            return
        if event.source != "voice":
            return
        if any(str(m.get("id", "")) == str(event.turn_id) for m in self._chat_messages[-6:]):
            return
        self._chat_messages.append(
            {
                "id": event.turn_id,
                "role": "user",
                "text": cleaned,
                "emote": "neutral",
                "hasArtifact": False,
                "artifactTitle": "",
                "artifactMd": "",
            }
        )
        self.chatMessagesChanged.emit()

    async def _on_llm_chunk(self, event: LlmTokenChunkEvent) -> None:
        clean_delta, clauses = self._parser.parse_chunk(event)
        new_emote = self._parser.current_emote
        if new_emote != self._current_emote:
            self._current_emote = new_emote
            self._current_pose = self._pose_for_emote(new_emote)
            self._lip_sync.set_emote(new_emote)
            self.avatarStateChanged.emit()

        # Avoid spawning an empty blank assistant bubble when a turn only emitted tool calls.
        if clean_delta or (not event.is_final and event.turn_id not in self._turn_to_msg_idx):
            idx = self._turn_to_msg_idx.get(event.turn_id)
            if idx is None:
                if clean_delta:
                    vc_prompt = self._pending_discord_vc_turns.pop(str(event.turn_id), None)
                    if vc_prompt:
                        self._chat_messages.append(
                            {
                                "id": f"vc-{event.turn_id}",
                                "role": "user",
                                "text": f"[Discord VC] {vc_prompt}",
                                "emote": "neutral",
                                "hasArtifact": False,
                                "artifactTitle": "",
                                "artifactMd": "",
                            }
                        )
                    msg = {
                        "id": event.turn_id or f"ai-{len(self._chat_messages)}",
                        "role": "assistant",
                        "text": clean_delta,
                        "emote": self._current_emote,
                        "hasArtifact": False,
                        "artifactTitle": "",
                        "artifactMd": "",
                    }
                    self._chat_messages.append(msg)
                    if event.turn_id:
                        self._turn_to_msg_idx[event.turn_id] = len(self._chat_messages) - 1
                    self.chatMessagesChanged.emit()
            elif clean_delta:
                msg = dict(self._chat_messages[idx])
                msg["text"] = f"{msg['text']}{clean_delta}"
                msg["emote"] = self._current_emote
                self._chat_messages[idx] = msg
                self.chatMessagesChanged.emit()

        if self._bus is not None:
            for clause in clauses:
                await self._bus.publish(clause)

    def _on_avatar_state(self, event: AvatarStateEvent) -> None:
        emote = event.emote if event.emote in _VALID_EMOTE_SET else "neutral"
        self._current_emote = emote
        self._current_pose = self._pose_for_emote(emote)
        self._mouth_state = (
            event.mouth_open if event.mouth_open in ("closed", "half", "open") else "closed"
        )
        self._is_speaking = bool(event.is_speaking)
        self._rms_level = float(event.rms)
        self._clause_boundary = bool(event.clause_boundary)
        self.avatarStateChanged.emit()

    def _on_tool_requested(self, event: ToolCallRequestedEvent) -> None:
        jobs = [dict(j) for j in self._telemetry.get("cloud_jobs", [])]
        jobs.append(
            {
                "job_id": event.job_id,
                "tool_name": event.tool_name,
                "turn_id": event.turn_id,
                "status": "running",
                "label": "Gemini 4 Neon"
                if event.tool_name == "delegate_project"
                else "Gemini 4 Hydrogen",
            }
        )
        self._telemetry["cloud_jobs"] = jobs
        self._telemetry["status_label"] = self._compute_status_label()
        self.telemetryChanged.emit()

    def _on_tool_result(self, event: ToolResultReadyEvent) -> None:
        jobs = [dict(j) for j in self._telemetry.get("cloud_jobs", [])]
        matched = False
        for job in jobs:
            if job.get("job_id") == event.job_id:
                job["status"] = event.status
                matched = True
                break
        if not matched:
            jobs.append(
                {
                    "job_id": event.job_id,
                    "tool_name": event.tool_name,
                    "turn_id": event.turn_id,
                    "status": event.status,
                    "label": event.tool_name,
                }
            )
        # Keep active jobs plus most recent completed job
        self._telemetry["cloud_jobs"] = [
            j for j in jobs if j.get("status") in ("running", "queued")
        ]
        self._telemetry["status_label"] = self._compute_status_label()
        self.telemetryChanged.emit()

        if event.artifact_md.strip() and event.status != "cancelled":
            title = event.summary.strip() or event.tool_name
            self._artifact_markdown = event.artifact_md
            self._artifact_title = title
            self.artifactChanged.emit()
            if not self._artifact_open:
                self._artifact_open = True
                self.artifactOpenChanged.emit()

            idx = self._turn_to_msg_idx.get(event.turn_id) if event.turn_id else None
            if idx is not None and 0 <= idx < len(self._chat_messages):
                msg = dict(self._chat_messages[idx])
                msg["hasArtifact"] = True
                msg["artifactTitle"] = title
                msg["artifactMd"] = event.artifact_md
                self._chat_messages[idx] = msg
                self.chatMessagesChanged.emit()
            elif event.summary.strip():
                self._chat_messages.append(
                    {
                        "id": f"artifact-{event.job_id}",
                        "role": "assistant",
                        "text": event.summary.strip(),
                        "emote": self._current_emote,
                        "hasArtifact": True,
                        "artifactTitle": title,
                        "artifactMd": event.artifact_md,
                    }
                )
                self.chatMessagesChanged.emit()

    def _on_telemetry_update(self, event: TelemetryUpdateEvent) -> None:
        updates = {
            "active_model": event.active_model,
            "vram_mb": event.vram_mb,
            "vram_total_mb": event.vram_total_mb,
            "ram_gb": event.ram_gb,
            "dream_state": event.dream_state,
            "pending_turns": event.pending_turns,
            "mic_mode": event.mic_mode,
            "discord_broadcast": event.discord_broadcast,
            "cloud_jobs": event.cloud_jobs,
        }
        for key, val in updates.items():
            if val is not None:
                self._telemetry[key] = val
        if event.extra:
            self._telemetry.update(event.extra)
        self._telemetry["status_label"] = self._compute_status_label()
        self.telemetryChanged.emit()

    # ------------------------------------------------------------------
    # Qt Properties exposed to QML (AiCompanionBridge)
    # ------------------------------------------------------------------

    @Property(str, notify=avatarStateChanged)
    def currentEmote(self) -> str:  # noqa: N802
        return self._current_emote

    @Property(str, notify=avatarStateChanged)
    def currentPose(self) -> str:  # noqa: N802
        return self._current_pose

    @Property(str, notify=avatarStateChanged)
    def mouthState(self) -> str:  # noqa: N802
        return self._mouth_state

    @Property(bool, notify=avatarStateChanged)
    def isSpeaking(self) -> bool:  # noqa: N802
        return self._is_speaking

    @Property(float, notify=avatarStateChanged)
    def rmsLevel(self) -> float:  # noqa: N802
        return self._rms_level

    @Property(bool, notify=avatarStateChanged)
    def clauseBoundary(self) -> bool:  # noqa: N802
        return self._clause_boundary

    @Property("QVariantList", notify=chatMessagesChanged)
    def chatMessages(self) -> list[dict[str, Any]]:  # noqa: N802
        return list(self._chat_messages)

    @Property(str, notify=artifactChanged)
    def artifactMarkdown(self) -> str:  # noqa: N802
        return self._artifact_markdown

    @Property(str, notify=artifactChanged)
    def artifactHtml(self) -> str:  # noqa: N802
        return markdown_to_rich_html(self._artifact_markdown)

    @Property(str, notify=artifactChanged)
    def artifactPrimaryLink(self) -> str:  # noqa: N802
        return extract_primary_artifact_link(self._artifact_markdown)

    @Property(str, notify=artifactChanged)
    def artifactTitle(self) -> str:  # noqa: N802
        return self._artifact_title

    @Property(bool, notify=artifactOpenChanged)
    def artifactOpen(self) -> bool:  # noqa: N802
        return self._artifact_open

    @Property(bool, notify=telemetryOpenChanged)
    def telemetryOpen(self) -> bool:  # noqa: N802
        return self._telemetry_open

    @Property("QVariantMap", notify=telemetryChanged)
    def telemetry(self) -> dict[str, Any]:
        return dict(self._telemetry)

    @Property(bool, notify=isCompactChanged)
    def isCompact(self) -> bool:  # noqa: N802
        return self._is_compact

    @Property(str, notify=manifestChanged)
    def manifestJson(self) -> str:  # noqa: N802
        return self._manifest_json

    @Property(str, notify=manifestChanged)
    def avatarBaseDir(self) -> str:  # noqa: N802
        return self._avatar_base_dir

    @Property(str, notify=manifestChanged)
    def fallbackCutoutPath(self) -> str:  # noqa: N802
        return self._fallback_cutout_path

    # ------------------------------------------------------------------
    # Qt Slots callable from QML
    # ------------------------------------------------------------------

    @Slot(str)
    def sendUserMessage(self, text: str) -> None:  # noqa: N802
        cleaned = text.strip()
        if not cleaned:
            return
        event = UserInputEvent(text=cleaned, source="text")
        self._chat_messages.append(
            {
                "id": event.turn_id,
                "role": "user",
                "text": cleaned,
                "emote": "neutral",
                "hasArtifact": False,
                "artifactTitle": "",
                "artifactMd": "",
            }
        )
        self.chatMessagesChanged.emit()
        if self._bus is not None:
            self._dispatch_async(self._bus.publish(event))

    @Slot(bool)
    def setTelemetryOpen(self, openState: bool) -> None:  # noqa: N802
        target = bool(openState)
        if target == self._telemetry_open:
            return
        self._telemetry_open = target
        self.telemetryOpenChanged.emit()

        topic = "spatial_expand" if self._telemetry_open else "spatial_collapse"
        payload = {"trigger": self.SPATIAL_TRIGGER_W3}
        if self._spatial_callback is not None:
            res = self._spatial_callback(topic, payload)
            if asyncio.iscoroutine(res):
                self._dispatch_async(res)
        if self._ipc_bus is not None:
            self._dispatch_async(self._ipc_bus.publish(topic, payload))

    @Slot()
    def toggleTelemetry(self) -> None:  # noqa: N802
        self.setTelemetryOpen(not self._telemetry_open)

    @Slot()
    def toggleArtifactDrawer(self) -> None:  # noqa: N802
        self._artifact_open = not self._artifact_open
        self.artifactOpenChanged.emit()

    @Slot(str, str)
    def openArtifact(self, markdown: str, title: str = "Artifact & Code Drawer") -> None:  # noqa: N802
        self._artifact_markdown = markdown
        self._artifact_title = title or "Artifact & Code Drawer"
        self.artifactChanged.emit()
        if not self._artifact_open:
            self._artifact_open = True
            self.artifactOpenChanged.emit()

    @Slot()
    def toggleMic(self) -> None:  # noqa: N802
        active = not bool(self._telemetry.get("mic_active", False))
        self._telemetry["mic_active"] = active
        if active:
            if self._telemetry.get("mic_mode") == "ptt":
                self._telemetry["mic_mode"] = "vad"
            self._telemetry["mic_state"] = "listening"
            self._telemetry["mic_error"] = ""
        else:
            if self._telemetry.get("mic_state") != "transcribing":
                self._telemetry["mic_state"] = "off"
            self._telemetry["mic_level"] = 0.0
        self._telemetry["status_label"] = self._compute_status_label()
        self.telemetryChanged.emit()
        self.micToggleRequested.emit(active)

    @Slot()
    def toggleDiscordMic(self) -> None:  # noqa: N802
        new_val = not bool(self._telemetry.get("discord_broadcast", False))
        self._telemetry["discord_broadcast"] = new_val
        self.telemetryChanged.emit()
        if self._bus is not None:
            self._dispatch_async(
                self._bus.publish(
                    TelemetryUpdateEvent(source="avatar_bridge", discord_broadcast=new_val)
                )
            )

    @Slot(str)
    def cancelCloudJob(self, jobId: str) -> None:  # noqa: N802
        jobs = [
            dict(j)
            for j in self._telemetry.get("cloud_jobs", [])
            if str(j.get("job_id", "")) != jobId
        ]
        self._telemetry["cloud_jobs"] = jobs
        self._telemetry["status_label"] = self._compute_status_label()
        self.telemetryChanged.emit()
        if self._cancel_job_callback is not None:
            res = self._cancel_job_callback(jobId)
            if asyncio.iscoroutine(res):
                self._dispatch_async(res)
        elif self._bus is not None:
            self._dispatch_async(
                self._bus.publish(
                    ToolResultReadyEvent(
                        job_id=jobId,
                        tool_name="delegate_project",
                        summary="Cancelled by user",
                        status="cancelled",
                    )
                )
            )

    @Slot(bool)
    def setCompactMode(self, compact: bool) -> None:  # noqa: N802
        target = bool(compact)
        if target != self._is_compact:
            self._is_compact = target
            self.isCompactChanged.emit()

    @Slot()
    def toggleCompact(self) -> None:  # noqa: N802
        self.setCompactMode(not self._is_compact)

    @Slot(str)
    def copyToClipboard(self, text: str) -> None:  # noqa: N802
        cb = QGuiApplication.clipboard()
        if cb is not None:
            cb.setText(text)

    @Slot(str)
    def openLink(self, url: str) -> None:  # noqa: N802
        """Open a ``file://`` or ``http(s)://`` artifact link via ``xdg-open``."""
        clean = str(url or "").strip()
        if not clean.startswith(("file://", "https://", "http://")):
            return
        opener = shutil.which("xdg-open")
        if opener:
            try:
                subprocess.Popen(
                    [opener, clean],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
                return
            except Exception:
                logger.debug("xdg-open failed for artifact link %s", clean, exc_info=True)
        try:
            import webbrowser

            webbrowser.open(clean, new=2)
        except Exception:
            logger.debug("webbrowser fallback failed for %s", clean, exc_info=True)

    @Slot(str, result=bool)
    def fileExists(self, relPath: str) -> bool:  # noqa: N802
        if not relPath:
            return False
        p = Path(relPath)
        if not p.is_absolute():
            p = Path(self._avatar_base_dir) / relPath
        return p.exists()


__all__ = [
    "AvatarBridge",
    "RmsLipSyncTracker",
    "StreamingTagParser",
    "detect_clause_lang",
    "load_avatar_manifest",
]
