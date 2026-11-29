"""Async multi-source lyrics fetcher (Musixmatch -> LRCLIB -> YouTube Captions) and SQLite cache."""
from __future__ import annotations

import html
import json
import logging
import re
import sqlite3
import time
import xml.etree.ElementTree as ET
from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import aiohttp

from core.paths import AppPaths

logger = logging.getLogger(__name__)

LRCLIB_API_URL = "https://lrclib.net/api/get"
LRCLIB_SEARCH_URL = "https://lrclib.net/api/search"
MUSIXMATCH_API_URL = "https://api.musixmatch.com/ws/1.1/matcher.lyrics.get"
MUSIXMATCH_PUBLIC_URL = "https://apic-desktop.musixmatch.com/ws/1.1/macro.subtitles.get"
YOUTUBE_WATCH_URL = "https://www.youtube.com/watch"

# Matches [mm:ss], [mm:ss.x], [mm:ss.xx], [mm:ss.xxx] (with . or : before subseconds)
_TIMESTAMP_RE = re.compile(r"\[(\d{1,3}):(\d{2})(?:[.:](\d{1,4}))?\]")
_OFFSET_RE = re.compile(r"\[offset:\s*([+-]?\d+)\s*\]", re.IGNORECASE)

_ARTIST_TOPIC_RE = re.compile(r"\s*-\s*Topic$", re.IGNORECASE)
_PIPE_TAIL_RE = re.compile(r"\s*\|\s*.*$")
_YT_BRACKET_NOISE_RE = re.compile(
    r"\s*[\(\[]\s*"
    r"(?:official\s*(?:music\s*|lyric\s*)?(?:video|audio|mv|m/v|visualizer|hd|4k)"
    r"|lyric\s*video|lyrics?|audio|mv|m/v|visualizer|hd|4k|hq|explicit|topic)"
    r"\s*[\)\]]",
    re.IGNORECASE,
)
_FEAT_PAREN_RE = re.compile(
    r"\s*[\(\[]\s*(?:ft\.?|feat\.?|featuring)\s+[^\]\)]+[\)\]]",
    re.IGNORECASE,
)
_FEAT_TAIL_RE = re.compile(
    r"\s+(?:ft\.?|feat\.?|featuring)\s+.*$",
    re.IGNORECASE,
)
_EDITION_SUFFIX_RE = re.compile(
    r"^(?:remix|live|acoustic|instrumental|extended|radio\s*edit|edit|version|demo|cover|"
    r"remaster(?:ed)?|part\s+\w+|\d{4}\s*remaster).*$",
    re.IGNORECASE,
)
_CHANNEL_HINT_RE = re.compile(
    r"(?:vevo|official|channel|records|music|media|\btv\b)",
    re.IGNORECASE,
)
_GENERIC_ARTISTS = {
    "",
    "unknown",
    "unknown artist",
    "various artists",
    "youtube",
    "youtube music",
    "chromium",
    "firefox",
    "helium",
    "waiting for mpris2 source",
}
_INSTRUMENTAL_TITLE_RE = re.compile(
    r"(?:[\(\[\-\s]|^)(?:instrumental|off\s*vocal|inst\.?|karaoke|no\s*vocals?)(?:[\)\]\s]|$)",
    re.IGNORECASE,
)
_NON_VOCAL_CAPTION_RE = re.compile(
    r"[\(\[]\s*(?:music|musik|musique|applause|laughter|cheering|instrumental|silence|foreign|inaudible|__|\s*)\s*[\)\]]"
    r"|[♪♫♬♩🎵🎶]+",
    re.IGNORECASE,
)
_WORD_TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)
_NOISE_FILLER_WORDS = frozenset({"oh", "ah", "uh", "um", "hm", "hmm", "ooh", "aah", "la", "na", "yeah", "hey", "thank", "you", "foreign"})


def _norm_tokens(text: str) -> set[str]:
    return {t.lower() for t in _WORD_TOKEN_RE.findall(text or "") if len(t) >= 2 or not t.isascii()}


def _is_instrumental_title(title: str) -> bool:
    return bool(_INSTRUMENTAL_TITLE_RE.search(title or ""))


def _strings_match_strict(expected: str, candidate: str, *, min_jaccard: float = 0.55) -> bool:
    exp_clean = " ".join(_WORD_TOKEN_RE.findall((expected or "").lower()))
    cand_clean = " ".join(_WORD_TOKEN_RE.findall((candidate or "").lower()))
    if not exp_clean or not cand_clean:
        return True
    if exp_clean == cand_clean:
        return True
    # Direct containment only if the shorter side is substantial (not a tiny common word)
    shorter, longer = (exp_clean, cand_clean) if len(exp_clean) <= len(cand_clean) else (cand_clean, exp_clean)
    if len(shorter) >= 4 and shorter in longer and (len(shorter) / max(1, len(longer))) >= 0.55:
        return True
    t_exp = _norm_tokens(expected)
    t_cand = _norm_tokens(candidate)
    if not t_exp or not t_cand:
        return exp_clean == cand_clean
    overlap = len(t_exp & t_cand)
    union = len(t_exp | t_cand)
    return (overlap / max(1, union)) >= min_jaccard


def _artist_matches(expected_artist: str, candidate_artist: str) -> bool:
    exp = (expected_artist or "").strip().lower()
    cand = (candidate_artist or "").strip().lower()
    if not exp or exp in _GENERIC_ARTISTS or not cand:
        return True
    if exp == cand or exp in cand or cand in exp:
        return True
    t_exp = _norm_tokens(exp)
    t_cand = _norm_tokens(cand)
    return bool(t_exp and t_cand and (t_exp & t_cand))


def _filter_caption_lines(
    lines: list[LyricLine], *, is_asr: bool
) -> list[LyricLine]:
    """Strip [Music]/note markers and reject instrumental ASR hallucinations."""
    if not lines:
        return []
    total_raw = len(lines)
    non_vocal_hits = 0
    cleaned: list[LyricLine] = []
    for ln in lines:
        raw = ln.text or ""
        if _NON_VOCAL_CAPTION_RE.search(raw):
            non_vocal_hits += 1
        stripped = " ".join(_NON_VOCAL_CAPTION_RE.sub(" ", raw).split()).strip(" -.,:;!?")
        if stripped:
            cleaned.append(LyricLine(timestamp_ms=ln.timestamp_ms, text=stripped))

    if not cleaned:
        return []

    if is_asr and non_vocal_hits > 0:
        # On instrumental music videos, YouTube ASR emits [Music] tags plus sparse random words
        real_words = [
            w.lower()
            for ln in cleaned
            for w in _WORD_TOKEN_RE.findall(ln.text)
            if w.lower() not in _NOISE_FILLER_WORDS
        ]
        if (non_vocal_hits / max(1, total_raw)) >= 0.40 and len(real_words) < 16:
            return []
        if len(cleaned) < 4 and len(real_words) < 10:
            return []

    return cleaned


@dataclass(frozen=True)
class LyricLine:
    """Single timestamped lyric line in milliseconds."""

    timestamp_ms: int
    text: str

    @property
    def time_label(self) -> str:
        total_sec = max(0, self.timestamp_ms // 1000)
        mins, secs = divmod(total_sec, 60)
        return f"{mins:02d}:{secs:02d}"


@dataclass
class LyricsResult:
    """Fetched or cached lyrics payload for a track."""

    cache_key: str
    artist: str
    title: str
    synced: bool = False
    lines: list[LyricLine] = field(default_factory=list)
    plain_lyrics: str = ""
    raw_lrc: str = ""
    not_found: bool = False
    from_cache: bool = False
    source: str = ""


def make_cache_key(artist: str, title: str) -> str:
    return f"{artist.strip().lower()}::{title.strip().lower()}"


def clean_track_title(title: str, artist: str) -> tuple[str, str]:
    """Strip YouTube noise from ``title``/``artist`` and split ``Artist - Title`` when needed.

    Returns ``(clean_title, clean_artist)``.
    """
    raw_artist = " ".join((artist or "").split())
    was_topic = bool(_ARTIST_TOPIC_RE.search(raw_artist))
    cleaned_artist = _ARTIST_TOPIC_RE.sub("", raw_artist).strip()

    cleaned_title = " ".join((title or "").split())
    had_noise = False

    for pattern in (_PIPE_TAIL_RE, _YT_BRACKET_NOISE_RE, _FEAT_PAREN_RE, _FEAT_TAIL_RE):
        updated = pattern.sub("", cleaned_title).strip()
        if updated != cleaned_title:
            had_noise = True
            cleaned_title = updated

    # Strip any noise inside trailing parentheses revealed after prior removals
    while True:
        updated = _YT_BRACKET_NOISE_RE.sub("", cleaned_title).strip()
        if updated == cleaned_title:
            break
        had_noise = True
        cleaned_title = updated

    for sep in (" - ", " \u2014 ", " \u2013 "):
        if sep in cleaned_title:
            left, right = cleaned_title.split(sep, 1)
            left = _FEAT_TAIL_RE.sub("", _FEAT_PAREN_RE.sub("", left)).strip()
            right = right.strip()
            if left and right:
                artist_lower = cleaned_artist.lower()
                left_lower = left.lower()
                artist_matches_left = bool(artist_lower) and (
                    left_lower == artist_lower
                    or left_lower in artist_lower
                    or artist_lower in left_lower
                )
                looks_like_channel = (
                    artist_lower in _GENERIC_ARTISTS
                    or was_topic
                    or bool(_CHANNEL_HINT_RE.search(cleaned_artist))
                    or (had_noise and not _EDITION_SUFFIX_RE.match(right))
                )
                if artist_matches_left or looks_like_channel:
                    cleaned_title = right
                    if not artist_matches_left or not cleaned_artist:
                        cleaned_artist = left
                    elif artist_lower in _GENERIC_ARTISTS:
                        cleaned_artist = left
                    else:
                        cleaned_artist = left
            break

    cleaned_title = " ".join(cleaned_title.split())
    cleaned_artist = " ".join(_FEAT_TAIL_RE.sub("", cleaned_artist).split())
    return cleaned_title, cleaned_artist


def _parse_subseconds_to_ms(sub: str | None) -> int:
    if not sub:
        return 0
    if len(sub) == 1:
        return int(sub) * 100
    if len(sub) == 2:
        return int(sub) * 10
    return int(sub[:3])


def parse_lrc(lrc_text: str) -> list[LyricLine]:
    """Parse standard/enhanced ``.lrc`` text into sorted ``LyricLine`` entries."""
    if not lrc_text:
        return []

    offset_ms = 0
    offset_match = _OFFSET_RE.search(lrc_text)
    if offset_match:
        try:
            offset_ms = int(offset_match.group(1))
        except ValueError:
            offset_ms = 0

    parsed: list[LyricLine] = []
    for raw_line in lrc_text.splitlines():
        matches = list(_TIMESTAMP_RE.finditer(raw_line))
        if not matches:
            continue
        text = _TIMESTAMP_RE.sub("", raw_line).strip()
        for m in matches:
            minutes = int(m.group(1))
            seconds = int(m.group(2))
            millis = _parse_subseconds_to_ms(m.group(3))
            total_ms = max(0, (minutes * 60 + seconds) * 1000 + millis - offset_ms)
            parsed.append(LyricLine(timestamp_ms=total_ms, text=text))

    parsed.sort(key=lambda item: item.timestamp_ms)
    return parsed


def lines_to_lrc(lines: Sequence[LyricLine]) -> str:
    """Serialize ``LyricLine`` sequence back into standard LRC text."""
    out: list[str] = []
    for line in lines:
        ms_total = max(0, int(line.timestamp_ms))
        mins, rem_ms = divmod(ms_total, 60_000)
        secs, millis = divmod(rem_ms, 1000)
        out.append(f"[{mins:02d}:{secs:02d}.{millis:03d}]{line.text}")
    return "\n".join(out)


def extract_youtube_caption_tracks(watch_html: str) -> list[dict[str, Any]]:
    """Extract ``captionTracks`` JSON array from a YouTube watch page HTML."""
    if not watch_html:
        return []
    marker = '"captionTracks":'
    idx = watch_html.find(marker)
    if idx == -1:
        m = re.search(r'"captionTracks"\s*:\s*\[', watch_html)
        if not m:
            return []
        arr_start = m.end() - 1
    else:
        arr_start = watch_html.find("[", idx + len(marker))
        if arr_start == -1:
            return []

    try:
        parsed, _ = json.JSONDecoder().raw_decode(watch_html, arr_start)
        if isinstance(parsed, list):
            return [item for item in parsed if isinstance(item, dict) and item.get("baseUrl")]
    except Exception:
        logger.debug("Failed decoding YouTube captionTracks JSON", exc_info=True)
    return []


def parse_youtube_captions_json3(payload: dict[str, Any]) -> list[LyricLine]:
    """Parse YouTube ``fmt=json3`` timedtext JSON into sorted ``LyricLine`` entries."""
    events = payload.get("events")
    if not isinstance(events, list):
        return []
    lines: list[LyricLine] = []
    for ev in events:
        if not isinstance(ev, dict):
            continue
        segs = ev.get("segs")
        if not isinstance(segs, list):
            continue
        raw_text = "".join(str(seg.get("utf8", "")) for seg in segs if isinstance(seg, dict))
        text = " ".join(html.unescape(raw_text).split())
        if not text:
            continue
        t_ms = max(0, int(ev.get("tStartMs", 0)))
        lines.append(LyricLine(timestamp_ms=t_ms, text=text))
    lines.sort(key=lambda item: item.timestamp_ms)
    return lines


def parse_youtube_captions_xml(xml_text: str) -> list[LyricLine]:
    """Parse YouTube XML timedtext (``<transcript>/<text>`` or ``<timedtext>/<p>``)."""
    if not xml_text or not xml_text.strip().startswith("<"):
        return []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []

    lines: list[LyricLine] = []
    for elem in root.iter():
        if elem.tag == "text":
            start = elem.attrib.get("start")
            if start is None:
                continue
            try:
                t_ms = max(0, int(float(start) * 1000))
            except ValueError:
                continue
            raw_text = "".join(elem.itertext())
            text = " ".join(html.unescape(raw_text).split())
            if text:
                lines.append(LyricLine(timestamp_ms=t_ms, text=text))
        elif elem.tag == "p":
            t_attr = elem.attrib.get("t")
            if t_attr is None:
                continue
            try:
                t_ms = max(0, int(float(t_attr)))
            except ValueError:
                continue
            raw_text = "".join(elem.itertext())
            text = " ".join(html.unescape(raw_text).split())
            if text:
                lines.append(LyricLine(timestamp_ms=t_ms, text=text))
    lines.sort(key=lambda item: item.timestamp_ms)
    return lines


def _append_url_param(url: str, key: str, value: str) -> str:
    parsed = urlparse(url)
    query = dict(parse_qsl(parsed.query, keep_blank_values=True))
    query[key] = value
    return urlunparse(parsed._replace(query=urlencode(query)))


def resolve_active_line_index(lines: Sequence[LyricLine], position_ms: int) -> int:
    """Return index of the active lyric line for ``position_ms``, or -1 before first line."""
    if not lines:
        return -1
    timestamps = [line.timestamp_ms for line in lines]
    idx = bisect_right(timestamps, int(position_ms)) - 1
    return idx if idx >= 0 else -1


def resolve_active_line(
    lines: Sequence[LyricLine], position_ms: int
) -> tuple[int, LyricLine | None]:
    """Return ``(index, LyricLine | None)`` for ``position_ms``."""
    idx = resolve_active_line_index(lines, position_ms)
    if idx < 0:
        return -1, None
    return idx, lines[idx]


class LyricsCache:
    """SQLite persistence for fetched lyrics and liked tracks."""

    def __init__(self, db_path: Path | str | None = None) -> None:
        if db_path is None:
            resolved = AppPaths.user_data_dir() / "lyrics_cache.db"
        else:
            resolved = Path(db_path)
        self.db_path: Path = resolved
        if str(db_path) != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS lyrics_cache (
                cache_key TEXT PRIMARY KEY,
                artist TEXT NOT NULL,
                title TEXT NOT NULL,
                duration_sec INTEGER NOT NULL DEFAULT 0,
                synced_lrc TEXT NOT NULL DEFAULT '',
                plain_lyrics TEXT NOT NULL DEFAULT '',
                source TEXT NOT NULL DEFAULT '',
                not_found INTEGER NOT NULL DEFAULT 0,
                updated_at REAL NOT NULL
            )
            """
        )
        cols = {
            row["name"]
            for row in self._conn.execute("PRAGMA table_info(lyrics_cache)").fetchall()
        }
        if "source" not in cols:
            self._conn.execute(
                "ALTER TABLE lyrics_cache ADD COLUMN source TEXT NOT NULL DEFAULT ''"
            )

        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS liked_tracks (
                track_key TEXT PRIMARY KEY,
                video_id TEXT NOT NULL DEFAULT '',
                artist TEXT NOT NULL DEFAULT '',
                title TEXT NOT NULL DEFAULT '',
                liked_at REAL NOT NULL
            )
            """
        )
        self._conn.commit()

    def get(self, artist: str, title: str) -> LyricsResult | None:
        key = make_cache_key(artist, title)
        row = self._conn.execute(
            "SELECT * FROM lyrics_cache WHERE cache_key = ?", (key,)
        ).fetchone()
        if row is None:
            return None
        raw_lrc = str(row["synced_lrc"] or "")
        plain = str(row["plain_lyrics"] or "")
        lines = parse_lrc(raw_lrc) if raw_lrc else []
        return LyricsResult(
            cache_key=key,
            artist=str(row["artist"]),
            title=str(row["title"]),
            synced=bool(lines),
            lines=lines,
            plain_lyrics=plain,
            raw_lrc=raw_lrc,
            not_found=bool(row["not_found"]),
            from_cache=True,
            source=str(row["source"] or ""),
        )

    def put(
        self,
        artist: str,
        title: str,
        duration_sec: int = 0,
        synced_lrc: str = "",
        plain_lyrics: str = "",
        not_found: bool = False,
        source: str = "",
    ) -> LyricsResult:
        key = make_cache_key(artist, title)
        self._conn.execute(
            """
            INSERT INTO lyrics_cache (
                cache_key, artist, title, duration_sec, synced_lrc, plain_lyrics, source, not_found, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(cache_key) DO UPDATE SET
                artist = excluded.artist,
                title = excluded.title,
                duration_sec = excluded.duration_sec,
                synced_lrc = excluded.synced_lrc,
                plain_lyrics = excluded.plain_lyrics,
                source = excluded.source,
                not_found = excluded.not_found,
                updated_at = excluded.updated_at
            """,
            (
                key,
                artist,
                title,
                int(duration_sec),
                synced_lrc,
                plain_lyrics,
                source,
                1 if not_found else 0,
                time.time(),
            ),
        )
        self._conn.commit()
        lines = parse_lrc(synced_lrc) if synced_lrc else []
        return LyricsResult(
            cache_key=key,
            artist=artist,
            title=title,
            synced=bool(lines),
            lines=lines,
            plain_lyrics=plain_lyrics,
            raw_lrc=synced_lrc,
            not_found=not_found,
            from_cache=False,
            source=source,
        )

    def is_liked(self, track_key: str, video_id: str = "") -> bool:
        if track_key:
            row = self._conn.execute(
                "SELECT 1 FROM liked_tracks WHERE track_key = ?", (track_key,)
            ).fetchone()
            if row is not None:
                return True
        if video_id:
            row = self._conn.execute(
                "SELECT 1 FROM liked_tracks WHERE video_id = ?", (video_id,)
            ).fetchone()
            if row is not None:
                return True
        return False

    def set_liked(
        self,
        track_key: str,
        liked: bool,
        video_id: str = "",
        artist: str = "",
        title: str = "",
    ) -> None:
        if liked:
            self._conn.execute(
                """
                INSERT INTO liked_tracks (track_key, video_id, artist, title, liked_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(track_key) DO UPDATE SET
                    video_id = CASE WHEN excluded.video_id != '' THEN excluded.video_id ELSE liked_tracks.video_id END,
                    artist = excluded.artist,
                    title = excluded.title,
                    liked_at = excluded.liked_at
                """,
                (track_key, video_id, artist, title, time.time()),
            )
        else:
            self._conn.execute("DELETE FROM liked_tracks WHERE track_key = ?", (track_key,))
            if video_id:
                self._conn.execute("DELETE FROM liked_tracks WHERE video_id = ?", (video_id,))
        self._conn.commit()

    def get_liked_keys(self) -> set[str]:
        rows = self._conn.execute("SELECT track_key FROM liked_tracks").fetchall()
        return {str(r["track_key"]) for r in rows}

    def clear(self) -> None:
        self._conn.execute("DELETE FROM lyrics_cache")
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()


class LyricsClient:
    """Async multi-source lyrics waterfall (Musixmatch -> LRCLIB -> YouTube Captions)."""

    def __init__(
        self,
        cache_path: Path | str | None = None,
        api_url: str = LRCLIB_API_URL,
        timeout_sec: float = 8.0,
        secrets_vault: Any = None,
        musixmatch_api_key: str = "",
    ) -> None:
        self.cache = LyricsCache(db_path=cache_path)
        self.api_url = api_url
        self.search_url = LRCLIB_SEARCH_URL
        self.timeout_sec = timeout_sec
        self._secrets_vault = secrets_vault
        self._musixmatch_api_key = musixmatch_api_key

    def close(self) -> None:
        self.cache.close()

    async def _get_musixmatch_credentials(self) -> tuple[str, str]:
        api_key = self._musixmatch_api_key.strip()
        usertoken = ""
        if self._secrets_vault is not None:
            if not api_key:
                try:
                    api_key = (
                        await self._secrets_vault.get_secret("musixmatch", "api_key") or ""
                    ).strip()
                except Exception:
                    api_key = ""
            try:
                usertoken = (
                    await self._secrets_vault.get_secret("musixmatch", "usertoken") or ""
                ).strip()
            except Exception:
                usertoken = ""
        return api_key, usertoken

    async def fetch_lyrics(
        self,
        artist: str,
        title: str,
        album: str = "",
        duration_sec: int = 0,
        youtube_video_id: str = "",
        session: aiohttp.ClientSession | None = None,
    ) -> LyricsResult:
        """Fetch synced or plain lyrics via cache or 3-tier waterfall."""
        title_clean, artist_clean = clean_track_title(title, artist)
        key = make_cache_key(artist_clean, title_clean)

        if not title_clean or _is_instrumental_title(title):
            return LyricsResult(
                cache_key=key, artist=artist_clean, title=title_clean, not_found=True
            )

        cached = self.cache.get(artist_clean, title_clean)
        if cached is not None and not (cached.not_found and youtube_video_id):
            return cached

        headers = {"User-Agent": "SmartDesktopWidgets/0.1 (Linux KDE Plasma 6)"}
        owns_session = session is None
        client = session or aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=self.timeout_sec),
            headers=headers,
        )

        had_network_error = False
        try:
            # Tier 1: Musixmatch
            mxm = await self._fetch_musixmatch(client, artist_clean, title_clean, headers)
            if mxm is not None:
                synced_lrc, plain = mxm
                return self.cache.put(
                    artist_clean,
                    title_clean,
                    duration_sec=duration_sec,
                    synced_lrc=synced_lrc,
                    plain_lyrics=plain,
                    not_found=False,
                    source="musixmatch",
                )

            # Tier 2: LRCLIB exact -> strict fuzzy search
            lrclib_res, lrc_err, is_instrumental = await self._fetch_lrclib(
                client, artist_clean, title_clean, album.strip(), duration_sec, headers
            )
            had_network_error = had_network_error or lrc_err
            if is_instrumental:
                return self.cache.put(
                    artist_clean,
                    title_clean,
                    duration_sec=duration_sec,
                    not_found=True,
                    source="instrumental",
                )
            if lrclib_res is not None:
                synced_lrc, plain = lrclib_res
                return self.cache.put(
                    artist_clean,
                    title_clean,
                    duration_sec=duration_sec,
                    synced_lrc=synced_lrc,
                    plain_lyrics=plain,
                    not_found=False,
                    source="lrclib",
                )

            # Tier 3: YouTube manual subtitles -> auto-generated ASR captions
            if youtube_video_id:
                yt_res, yt_err = await self._fetch_youtube_captions(client, youtube_video_id)
                had_network_error = had_network_error or yt_err
                if yt_res is not None:
                    synced_lrc, plain, yt_source = yt_res
                    return self.cache.put(
                        artist_clean,
                        title_clean,
                        duration_sec=duration_sec,
                        synced_lrc=synced_lrc,
                        plain_lyrics=plain,
                        not_found=False,
                        source=yt_source,
                    )

            if had_network_error:
                return LyricsResult(cache_key=key, artist=artist_clean, title=title_clean)

            return self.cache.put(
                artist_clean,
                title_clean,
                duration_sec=duration_sec,
                not_found=True,
            )
        finally:
            if owns_session:
                await client.close()

    @staticmethod
    async def _read_json(resp: Any) -> Any:
        try:
            return await resp.json()
        except aiohttp.ContentTypeError:
            return await resp.json(content_type=None)

    async def _fetch_musixmatch(
        self,
        client: Any,
        artist: str,
        title: str,
        headers: dict[str, str],
    ) -> tuple[str, str] | None:
        api_key, usertoken = await self._get_musixmatch_credentials()
        try:
            if api_key:
                params: dict[str, str] = {
                    "apikey": api_key,
                    "q_track": title,
                    "format": "json",
                }
                if artist:
                    params["q_artist"] = artist
                async with client.get(MUSIXMATCH_API_URL, params=params, headers=headers) as resp:
                    if resp.status == 200:
                        data = await self._read_json(resp)
                        parsed = self._parse_musixmatch_payload(data, artist=artist, title=title)
                        if parsed is not None:
                            return parsed

            pub_params: dict[str, str] = {
                "app_id": "web-desktop-app-v1.0",
                "format": "json",
                "q_track": title,
                "namespace": "lyrics_richsynched",
            }
            if artist:
                pub_params["q_artist"] = artist
            if usertoken:
                pub_params["usertoken"] = usertoken

            async with client.get(
                MUSIXMATCH_PUBLIC_URL, params=pub_params, headers=headers
            ) as resp:
                if resp.status != 200:
                    return None
                data = await self._read_json(resp)
                return self._parse_musixmatch_payload(data, artist=artist, title=title)
        except Exception as exc:
            logger.debug("Musixmatch fetch skipped/failed for %s - %s: %s", artist, title, exc)
            return None

    @staticmethod
    def _clean_musixmatch_plain(body: str) -> str:
        lines = [
            ln
            for ln in body.splitlines()
            if "NOT for Commercial use" not in ln and "*******" not in ln
        ]
        return "\n".join(lines).strip()

    def _parse_musixmatch_payload(
        self, data: Any, *, artist: str = "", title: str = ""
    ) -> tuple[str, str] | None:
        if not isinstance(data, dict):
            return None
        msg = data.get("message")
        if not isinstance(msg, dict):
            return None
        header = msg.get("header")
        if isinstance(header, dict) and header.get("status_code") not in (None, 200):
            return None
        body = msg.get("body")
        if not isinstance(body, dict):
            return None

        # macro.subtitles.get response
        macro = body.get("macro_calls")
        if isinstance(macro, dict):
            # Reject instrumental tracks or mismatched fuzzy track hits from Musixmatch
            track_call = macro.get("matcher.track.get")
            if isinstance(track_call, dict):
                t_body = (
                    track_call.get("message", {}).get("body", {})
                    if isinstance(track_call.get("message"), dict)
                    else {}
                )
                track_obj = t_body.get("track") if isinstance(t_body, dict) else None
                if isinstance(track_obj, dict):
                    if int(track_obj.get("instrumental") or 0) == 1:
                        return None
                    cand_title = str(track_obj.get("track_name") or "")
                    cand_artist = str(track_obj.get("artist_name") or "")
                    if cand_title and title and not _strings_match_strict(title, cand_title):
                        return None
                    if cand_artist and artist and not _artist_matches(artist, cand_artist):
                        return None

            synced_lrc = ""
            plain = ""
            sub_call = macro.get("track.subtitles.get")
            if isinstance(sub_call, dict):
                sub_body = (
                    sub_call.get("message", {}).get("body", {})
                    if isinstance(sub_call.get("message"), dict)
                    else {}
                )
                sub_list = sub_body.get("subtitle_list") if isinstance(sub_body, dict) else None
                if isinstance(sub_list, list) and sub_list:
                    sub_obj = sub_list[0].get("subtitle", {}) if isinstance(sub_list[0], dict) else {}
                    candidate = str(sub_obj.get("subtitle_body") or "").strip()
                    if candidate and parse_lrc(candidate):
                        synced_lrc = candidate

            lyr_call = macro.get("track.lyrics.get")
            if isinstance(lyr_call, dict):
                lyr_body = (
                    lyr_call.get("message", {}).get("body", {})
                    if isinstance(lyr_call.get("message"), dict)
                    else {}
                )
                lyr_obj = lyr_body.get("lyrics") if isinstance(lyr_body, dict) else None
                if isinstance(lyr_obj, dict):
                    if int(lyr_obj.get("instrumental") or 0) == 1:
                        return None
                    plain = self._clean_musixmatch_plain(str(lyr_obj.get("lyrics_body") or ""))

            if synced_lrc or plain:
                return synced_lrc, plain

        # matcher.lyrics.get response
        lyrics_obj = body.get("lyrics")
        if isinstance(lyrics_obj, dict):
            if int(lyrics_obj.get("instrumental") or 0) == 1:
                return None
            plain = self._clean_musixmatch_plain(str(lyrics_obj.get("lyrics_body") or ""))
            if plain:
                return "", plain

        return None

    async def _fetch_lrclib(
        self,
        client: Any,
        artist: str,
        title: str,
        album: str,
        duration_sec: int,
        headers: dict[str, str],
    ) -> tuple[tuple[str, str] | None, bool, bool]:
        params: dict[str, str] = {"track_name": title}
        if artist:
            params["artist_name"] = artist
        if album:
            params["album_name"] = album
        if duration_sec > 0:
            params["duration"] = str(int(duration_sec))

        try:
            async with client.get(self.api_url, params=params, headers=headers) as resp:
                if resp.status == 200:
                    data: dict[str, Any] = await self._read_json(resp)
                    if isinstance(data, dict):
                        if bool(data.get("instrumental")):
                            return None, False, True
                        synced_lrc = str(data.get("syncedLyrics") or "")
                        plain = str(data.get("plainLyrics") or "")
                        if synced_lrc or plain:
                            return (synced_lrc, plain), False, False
                elif resp.status != 404:
                    logger.debug("LRCLIB returned HTTP %s for %s - %s", resp.status, artist, title)
                    return None, True, False
        except Exception as exc:
            logger.debug("LRCLIB exact fetch error for %s - %s: %s", artist, title, exc)
            return None, True, False

        # Strict fuzzy /api/search fallback
        query = f"{artist} {title}".strip()
        if not query:
            return None, False, False
        try:
            async with client.get(
                self.search_url, params={"q": query}, headers=headers
            ) as resp:
                if resp.status != 200:
                    return None, resp.status >= 500, False
                results = await self._read_json(resp)
                if not isinstance(results, list) or not results:
                    return None, False, False
                chosen, matched_instrumental = self._pick_best_lrclib_search(
                    results, artist, title, duration_sec
                )
                if matched_instrumental:
                    return None, False, True
                if chosen is not None:
                    return chosen, False, False
        except Exception as exc:
            logger.debug("LRCLIB search fetch error for %s: %s", query, exc)
            return None, True, False

        return None, False, False

    @staticmethod
    def _pick_best_lrclib_search(
        results: list[Any], artist: str, title: str, duration_sec: int
    ) -> tuple[tuple[str, str] | None, bool]:
        matched_instrumental = False
        valid: list[dict[str, Any]] = []
        for item in results:
            if not isinstance(item, dict):
                continue
            cand_title = str(item.get("trackName") or item.get("name") or "").strip()
            cand_artist = str(item.get("artistName") or "").strip()
            if cand_title and not _strings_match_strict(title, cand_title):
                continue
            if cand_artist and not _artist_matches(artist, cand_artist):
                continue
            item_dur = float(item.get("duration") or 0)
            if duration_sec > 0 and item_dur > 0 and abs(item_dur - duration_sec) > 20.0:
                continue
            if bool(item.get("instrumental")):
                matched_instrumental = True
                continue
            if item.get("syncedLyrics") or item.get("plainLyrics"):
                valid.append(item)

        if not valid:
            return None, matched_instrumental

        def _score(item: dict[str, Any]) -> tuple[int, float]:
            has_synced = 0 if item.get("syncedLyrics") else 1
            item_dur = float(item.get("duration") or 0)
            dur_diff = abs(item_dur - duration_sec) if (duration_sec > 0 and item_dur > 0) else 0.0
            return (has_synced, dur_diff)

        best = min(valid, key=_score)
        return (str(best.get("syncedLyrics") or ""), str(best.get("plainLyrics") or "")), False

    async def _fetch_youtube_captions(
        self,
        client: Any,
        video_id: str,
    ) -> tuple[tuple[str, str, str] | None, bool]:
        watch_url = f"{YOUTUBE_WATCH_URL}?v={video_id}"
        yt_headers = {
            "User-Agent": (
                "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
            ),
            "Accept-Language": "en-US,en;q=0.9",
        }
        try:
            async with client.get(watch_url, headers=yt_headers) as resp:
                if resp.status != 200:
                    return None, resp.status >= 500
                watch_html = await resp.text()
        except Exception as exc:
            logger.debug("YouTube watch page fetch error for %s: %s", video_id, exc)
            return None, True

        tracks = extract_youtube_caption_tracks(watch_html)
        if not tracks:
            return None, False

        manual = [t for t in tracks if str(t.get("kind") or "").lower() != "asr"]
        asr = [t for t in tracks if str(t.get("kind") or "").lower() == "asr"]

        def _pick_lang(candidates: list[dict[str, Any]]) -> dict[str, Any]:
            for cand in candidates:
                if str(cand.get("languageCode") or "").lower().startswith("en"):
                    return cand
            return candidates[0]

        if manual:
            chosen = _pick_lang(manual)
            source = "youtube_captions"
        elif asr:
            chosen = _pick_lang(asr)
            source = "youtube_auto"
        else:
            return None, False

        base_url = str(chosen.get("baseUrl") or "")
        if not base_url:
            return None, False

        json3_url = _append_url_param(base_url, "fmt", "json3")
        try:
            async with client.get(json3_url, headers=yt_headers) as resp:
                if resp.status != 200:
                    return None, resp.status >= 500
                body_text = await resp.text()
        except Exception as exc:
            logger.debug("YouTube caption download error for %s: %s", video_id, exc)
            return None, True

        lines: list[LyricLine] = []
        stripped = body_text.lstrip()
        if stripped.startswith("{"):
            try:
                lines = parse_youtube_captions_json3(json.loads(body_text))
            except Exception:
                lines = []
        elif stripped.startswith("<"):
            lines = parse_youtube_captions_xml(body_text)

        lines = _filter_caption_lines(lines, is_asr=(source == "youtube_auto"))
        if not lines:
            return None, False

        synced_lrc = lines_to_lrc(lines)
        plain = "\n".join(line.text for line in lines if line.text)
        return (synced_lrc, plain, source), False
