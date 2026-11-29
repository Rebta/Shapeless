"""Async osu! API v2 client with OAuth2 Client Credentials and SQLite 5-min TTL cache."""
from __future__ import annotations

import asyncio
import json
import logging
import math
import sqlite3
import time
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

import aiohttp

from core.daemon.secrets_vault import SecretsVault
from core.paths import AppPaths

logger = logging.getLogger(__name__)

OSU_OAUTH_TOKEN_URL = "https://osu.ppy.sh/oauth/token"
OSU_API_BASE_URL = "https://osu.ppy.sh/api/v2"
OSU_API_VERSION = "20220705"
DEFAULT_API_TTL_SECONDS = 300.0  # 5 minutes
ATTR_CACHE_TTL_SECONDS = 24.0 * 3600.0  # 24 hours for beatmap/mod attributes
RECENT_SESSION_GAP_SECONDS = 2.0 * 3600.0  # >2h gap starts a new play session
RECENT_MAX_SESSIONS = 3
RECENT_FALLBACK_WINDOW_SECONDS = 24.0 * 3600.0
RECENT_HISTORY_MAX_AGE_SECONDS = 14.0 * 86400.0
RECENT_MAX_ITEMS = 25


def _ar_to_ms(ar: float) -> float:
    if ar < 5.0:
        return 1200.0 + 600.0 * (5.0 - ar) / 5.0
    return 1200.0 - 750.0 * (ar - 5.0) / 5.0


def _ms_to_ar(ms: float) -> float:
    if ms > 1200.0:
        return 5.0 - 5.0 * (ms - 1200.0) / 600.0
    return 5.0 + 5.0 * (1200.0 - ms) / 750.0


def compute_mod_adjusted_attributes(
    *,
    cs: float,
    ar: float,
    od: float,
    hp: float,
    bpm: float,
    mods: list[str] | tuple[str, ...],
    speed_rate: float | None = None,
) -> dict[str, float]:
    """Compute exact osu!std mod-adjusted CS, AR, OD, HP, and BPM for HR/EZ/DT/NC/HT/DC."""
    mod_set = {str(m).strip().upper() for m in (mods or []) if str(m).strip()}
    adj_cs = float(cs or 0.0)
    adj_ar = float(ar or 0.0)
    adj_od = float(od or 0.0)
    adj_hp = float(hp or 0.0)
    adj_bpm = float(bpm or 0.0)

    if "HR" in mod_set:
        adj_cs = min(10.0, adj_cs * 1.3)
        adj_ar = min(10.0, adj_ar * 1.4)
        adj_od = min(10.0, adj_od * 1.4)
        adj_hp = min(10.0, adj_hp * 1.4)
    elif "EZ" in mod_set:
        adj_cs *= 0.5
        adj_ar *= 0.5
        adj_od *= 0.5
        adj_hp *= 0.5

    rate = float(speed_rate) if (speed_rate is not None and speed_rate > 0.0) else 1.0
    if speed_rate is None:
        if "DT" in mod_set or "NC" in mod_set:
            rate = 1.5
        elif "HT" in mod_set or "DC" in mod_set:
            rate = 0.75

    if abs(rate - 1.0) > 1e-4:
        adj_bpm *= rate
        if adj_ar > 0.0:
            adj_ar = _ms_to_ar(_ar_to_ms(adj_ar) / rate)
        if adj_od > 0.0:
            hit_window_300 = (79.5 - 6.0 * adj_od) / rate
            adj_od = (79.5 - hit_window_300) / 6.0

    return {
        "cs": round(max(0.0, adj_cs), 2),
        "ar": round(max(0.0, adj_ar), 2),
        "od": round(max(0.0, adj_od), 2),
        "hp": round(max(0.0, adj_hp), 2),
        "bpm": round(max(0.0, adj_bpm), 1),
        "clock_rate": round(rate, 3),
    }


def estimate_max_pp_from_attributes(
    *,
    star_rating: float,
    aim_difficulty: float = 0.0,
    speed_difficulty: float = 0.0,
    flashlight_difficulty: float = 0.0,
    overall_difficulty: float = 8.0,
    approach_rate: float = 9.0,
    total_objects: int = 500,
    mods: list[str] | tuple[str, ...] = (),
    accuracy_pct: float = 100.0,
) -> float:
    """Compute osu!std FC/SS PP from official osu! API beatmap attributes (or star rating fallback)."""
    mod_set = {str(m).strip().upper() for m in (mods or []) if str(m).strip()}
    acc = max(0.0, min(1.0, float(accuracy_pct) / 100.0))
    n_obj = max(1, int(total_objects or 500))
    length_bonus = 0.95 + 0.4 * min(1.0, n_obj / 2000.0)
    if n_obj > 2000:
        length_bonus += math.log10(n_obj / 2000.0) * 0.5

    ar_bonus = 0.0
    if approach_rate > 10.33:
        ar_bonus += 0.3 * (approach_rate - 10.33)
    elif approach_rate < 8.0:
        ar_bonus += 0.025 * (8.0 - approach_rate)
    ar_factor = 1.0 + ar_bonus * min(1.0, n_obj / 1000.0)

    hd_bonus = 1.0 + 0.04 * (12.0 - approach_rate) if "HD" in mod_set else 1.0

    if aim_difficulty > 0.0 or speed_difficulty > 0.0:
        aim_val = (
            ((5.0 * max(1.0, aim_difficulty / 0.0675) - 4.0) ** 3) / 100000.0
        ) * length_bonus * ar_factor * hd_bonus * (0.5 + acc / 2.0) * (0.98 + (overall_difficulty ** 2) / 2500.0)

        speed_val = (
            ((5.0 * max(1.0, speed_difficulty / 0.0675) - 4.0) ** 3) / 100000.0
        ) * length_bonus * (1.0 + ar_bonus if approach_rate > 10.33 else 1.0) * hd_bonus
        speed_val *= (0.95 + (overall_difficulty ** 2) / 750.0) * (acc ** ((14.5 - max(overall_difficulty, 8.0)) / 2.0))

        acc_val = (1.52163 ** overall_difficulty) * (acc ** 24.0) * 2.83 * min(1.15, (n_obj / 1000.0) ** 0.3)
        if "HD" in mod_set:
            acc_val *= 1.08
        if "FL" in mod_set:
            acc_val *= 1.02

        fl_val = 0.0
        if "FL" in mod_set and flashlight_difficulty > 0.0:
            fl_val = (flashlight_difficulty ** 2) * 25.0 * (0.7 + 0.1 * min(1.0, n_obj / 200.0) + (0.2 * min(1.0, (n_obj - 200.0) / 200.0) if n_obj > 200 else 0.0))
            fl_val *= (0.5 + acc / 2.0) * (0.98 + (overall_difficulty ** 2) / 2500.0)

        mult = 1.14
        if "NF" in mod_set:
            mult *= 0.90
        if "SO" in mod_set:
            mult *= 0.95

        total = (
            (aim_val ** 1.1 + speed_val ** 1.1 + acc_val ** 1.1 + fl_val ** 1.1) ** (1.0 / 1.1)
        ) * mult
        return round(max(0.0, total), 2)

    # Clean fallback when only star_rating is available (offline/mock)
    sr = max(0.0, float(star_rating or 0.0))
    if sr <= 0.0:
        return 0.0
    base = ((5.0 * max(1.0, sr / 0.135) - 4.0) ** 3) / 100000.0
    est = base * length_bonus * (acc ** 4.0) * (1.06 if "HD" in mod_set else 1.0)
    return round(max(0.0, est), 2)


def _parse_iso_timestamp(value: str) -> float:
    text = (value or "").strip()
    if not text:
        return 0.0
    try:
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except Exception:
        return 0.0


def _is_passed_play(play: "OsuPlayItem") -> bool:
    return (play.rank or "").strip().upper() != "F"


def select_recent_session_best_plays(
    plays: list["OsuPlayItem"],
    *,
    now_ts: float | None = None,
    max_sessions: int = RECENT_MAX_SESSIONS,
    session_gap_seconds: float = RECENT_SESSION_GAP_SECONDS,
    limit: int = RECENT_MAX_ITEMS,
) -> list["OsuPlayItem"]:
    """Filter out failed (F) plays, keep the last N sessions (or 24h), and sort by PP descending."""
    now = time.time() if now_ts is None else float(now_ts)
    passed: list[tuple[float, OsuPlayItem]] = []
    seen_keys: set[tuple[Any, ...]] = set()

    for p in plays:
        if not _is_passed_play(p):
            continue
        dedupe_key = (
            ("id", int(p.score_id))
            if int(p.score_id) > 0
            else ("sig", int(p.beatmap_id), p.created_at, round(float(p.pp), 3))
        )
        if dedupe_key in seen_keys:
            continue
        seen_keys.add(dedupe_key)
        passed.append((_parse_iso_timestamp(p.created_at), p))

    if not passed:
        return []

    # Sort chronologically newest-first to segment plays into sessions
    passed.sort(key=lambda pair: (pair[0], pair[1].score_id), reverse=True)

    sessions: list[list[tuple[float, OsuPlayItem]]] = []
    for ts, item in passed:
        if not sessions:
            sessions.append([(ts, item)])
            continue
        prev_ts = sessions[-1][-1][0]
        if ts > 0.0 and prev_ts > 0.0 and (prev_ts - ts) > session_gap_seconds:
            sessions.append([(ts, item)])
        else:
            sessions[-1].append((ts, item))

    selected_pairs: list[tuple[float, OsuPlayItem]] = []
    for idx, sess in enumerate(sessions):
        if idx < max(1, int(max_sessions)):
            selected_pairs.extend(sess)
        else:
            # Always keep any score still within the past 24 hours
            for ts, item in sess:
                if ts > 0.0 and (now - ts) <= RECENT_FALLBACK_WINDOW_SECONDS:
                    selected_pairs.append((ts, item))

    selected_pairs.sort(
        key=lambda pair: (
            float(pair[1].pp or 0.0),
            float(pair[1].accuracy or 0.0),
            pair[0],
        ),
        reverse=True,
    )
    return [item for _ts, item in selected_pairs[: max(1, int(limit))]]


HttpRequester = Callable[
    [str, str, dict[str, str] | None, dict[str, Any] | None, dict[str, Any] | None],
    Awaitable[tuple[int, dict[str, Any]]],
]


def estimate_mod_star_rating(base_sr: float, mods: list[str] | tuple[str, ...]) -> float:
    """Fast local fallback estimate for mod-adjusted SR before official API attributes arrive."""
    sr = float(base_sr or 0.0)
    if sr <= 0.0:
        return 0.0
    mod_set = {str(m).strip().upper() for m in (mods or []) if str(m).strip()}
    if "DT" in mod_set or "NC" in mod_set:
        sr *= 1.38
    elif "HT" in mod_set or "DC" in mod_set:
        sr *= 0.74
    if "HR" in mod_set:
        sr *= 1.09
    elif "EZ" in mod_set:
        sr *= 0.85
    if "FL" in mod_set:
        sr *= 1.12
    return round(sr, 2)


@dataclass
class OsuPlayItem:
    score_id: int
    beatmap_id: int
    beatmapset_id: int
    title: str
    artist: str
    version: str
    difficulty_rating: float
    pp: float
    accuracy: float
    rank: str
    mods: list[str] = field(default_factory=list)
    max_combo: int = 0
    created_at: str = ""
    cover_url: str = ""
    preview_url: str = ""
    beatmap_url: str = ""
    score_url: str = ""
    score: int = 0
    beatmap_max_combo: int = 0
    count_300: int = 0
    count_100: int = 0
    count_50: int = 0
    count_miss: int = 0
    slider_end_hit: int = 0
    slider_end_total: int = 0
    slider_tick_hit: int = 0
    slider_tick_miss: int = 0
    slider_tick_total: int = 0
    cs: float = 0.0
    ar: float = 0.0
    od: float = 0.0
    hp: float = 0.0
    bpm: float = 0.0
    hit_length: int = 0
    mod_star_rating: float = 0.0
    max_pp: float = 0.0
    fc_pp: float = 0.0
    personal_best_rank: int = 0
    player_username: str = ""
    player_avatar_url: str = ""
    player_country_code: str = ""
    cover_square_url: str = ""
    legacy_score_id: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "OsuPlayItem":
        valid = cls.__dataclass_fields__
        filtered = {k: v for k, v in data.items() if k in valid}
        item = cls(**filtered)
        if item.mod_star_rating <= 0.0 and item.difficulty_rating > 0.0:
            item.mod_star_rating = estimate_mod_star_rating(item.difficulty_rating, item.mods)
        return item


@dataclass
class OsuProfileStats:
    user_id: int = 0
    username: str = ""
    avatar_url: str = ""
    country_code: str = ""
    country_name: str = ""
    team_id: int = 0
    team_name: str = ""
    team_short_name: str = ""
    team_flag_url: str = ""
    profile_hue: int | None = None
    global_rank: int = 0
    country_rank: int = 0
    pp: float = 0.0
    accuracy: float = 0.0
    max_combo: int = 0
    play_time_seconds: int = 0
    level_current: int = 0
    level_progress: int = 0
    grade_xh: int = 0
    grade_x: int = 0
    grade_sh: int = 0
    grade_s: int = 0
    grade_a: int = 0
    medals_count: int = 0
    first_ranks_count: int = 0
    best_play_pp: float = 0.0
    rank_history: list[int] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "OsuProfileStats":
        return cls(
            user_id=int(data.get("user_id") or 0),
            username=str(data.get("username") or ""),
            avatar_url=str(data.get("avatar_url") or ""),
            country_code=str(data.get("country_code") or ""),
            country_name=str(data.get("country_name") or ""),
            team_id=int(data.get("team_id") or 0),
            team_name=str(data.get("team_name") or ""),
            team_short_name=str(data.get("team_short_name") or ""),
            team_flag_url=str(data.get("team_flag_url") or ""),
            profile_hue=(
                int(data["profile_hue"]) if data.get("profile_hue") is not None else None
            ),
            global_rank=int(data.get("global_rank") or 0),
            country_rank=int(data.get("country_rank") or 0),
            pp=float(data.get("pp") or 0.0),
            accuracy=float(data.get("accuracy") or 0.0),
            max_combo=int(data.get("max_combo") or 0),
            play_time_seconds=int(data.get("play_time_seconds") or 0),
            level_current=int(data.get("level_current") or 0),
            level_progress=int(data.get("level_progress") or 0),
            grade_xh=int(data.get("grade_xh") or 0),
            grade_x=int(data.get("grade_x") or 0),
            grade_sh=int(data.get("grade_sh") or 0),
            grade_s=int(data.get("grade_s") or 0),
            grade_a=int(data.get("grade_a") or 0),
            medals_count=int(data.get("medals_count") or 0),
            first_ranks_count=int(data.get("first_ranks_count") or 0),
            best_play_pp=float(data.get("best_play_pp") or 0.0),
            rank_history=[int(x) for x in (data.get("rank_history") or [])],
        )


@dataclass
class OsuAccountBundle:
    status: str  # "OK", "SETUP_REQUIRED", "OFFLINE_CACHED", "ERROR"
    profile: OsuProfileStats | None = None
    top_plays: list[OsuPlayItem] = field(default_factory=list)
    recent_plays: list[OsuPlayItem] = field(default_factory=list)
    recent_chronological: list[OsuPlayItem] = field(default_factory=list)
    error_message: str = ""
    from_cache: bool = False


class OsuSqliteCache:
    """SQLite cache storing osu! API JSON payloads with TTL expiration."""

    def __init__(
        self,
        db_path: Path | str | None = None,
        now_fn: Callable[[], float] | None = None,
    ) -> None:
        self.db_path = Path(db_path) if db_path is not None else (AppPaths.user_data_dir() / "osu_cache.db")
        self._now_fn = now_fn or time.time
        self._conn: sqlite3.Connection | None = None

    def _ensure_conn(self) -> sqlite3.Connection:
        if self._conn is None:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            self._conn = sqlite3.connect(str(self.db_path))
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS osu_api_cache (
                    cache_key TEXT PRIMARY KEY,
                    payload TEXT NOT NULL,
                    fetched_at REAL NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS osu_recent_history (
                    username TEXT NOT NULL,
                    score_key TEXT NOT NULL,
                    created_at_ts REAL NOT NULL,
                    payload TEXT NOT NULL,
                    PRIMARY KEY (username, score_key)
                )
                """
            )
            self._conn.commit()
        return self._conn

    def merge_recent_history(
        self,
        username: str,
        fresh_plays: list[OsuPlayItem],
    ) -> list[OsuPlayItem]:
        """Persist passed recent plays and return merged plays from the last 3 sessions (or 24h)."""
        conn = self._ensure_conn()
        uname = (username or "").strip().lower()
        now = self._now_fn()

        for play in fresh_plays:
            if not _is_passed_play(play):
                continue
            ts = _parse_iso_timestamp(play.created_at) or now
            score_key = (
                f"id:{play.score_id}"
                if int(play.score_id) > 0
                else f"bm:{play.beatmap_id}:{play.created_at}:{round(float(play.pp), 3)}"
            )
            conn.execute(
                """
                INSERT INTO osu_recent_history (username, score_key, created_at_ts, payload)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(username, score_key) DO UPDATE SET
                    created_at_ts = excluded.created_at_ts,
                    payload = excluded.payload
                """,
                (uname, score_key, ts, json.dumps(play.to_dict())),
            )

        # Prune entries older than 14 days so the history table remains compact
        cutoff = now - RECENT_HISTORY_MAX_AGE_SECONDS
        conn.execute(
            "DELETE FROM osu_recent_history WHERE username = ? AND created_at_ts > 0 AND created_at_ts < ?",
            (uname, cutoff),
        )
        conn.commit()

        rows = conn.execute(
            "SELECT payload FROM osu_recent_history WHERE username = ? ORDER BY created_at_ts DESC LIMIT 250",
            (uname,),
        ).fetchall()
        merged: list[OsuPlayItem] = []
        for (raw_item,) in rows:
            try:
                data = json.loads(raw_item)
                if isinstance(data, dict):
                    merged.append(OsuPlayItem.from_dict(data))
            except Exception:
                continue

        return select_recent_session_best_plays(merged, now_ts=now)

    def get(
        self,
        cache_key: str,
        ttl_seconds: float = DEFAULT_API_TTL_SECONDS,
        allow_stale: bool = False,
    ) -> tuple[Any, bool] | None:
        """Return (payload, is_fresh) or None if not found (or expired when allow_stale=False)."""
        conn = self._ensure_conn()
        row = conn.execute(
            "SELECT payload, fetched_at FROM osu_api_cache WHERE cache_key = ?",
            (cache_key,),
        ).fetchone()
        if row is None:
            return None
        raw_payload, fetched_at = row
        age = max(0.0, self._now_fn() - float(fetched_at))
        is_fresh = age <= ttl_seconds
        if not is_fresh and not allow_stale:
            return None
        try:
            return json.loads(raw_payload), is_fresh
        except json.JSONDecodeError:
            return None

    def set(self, cache_key: str, payload: Any, fetched_at: float | None = None) -> None:
        conn = self._ensure_conn()
        ts = self._now_fn() if fetched_at is None else float(fetched_at)
        conn.execute(
            """
            INSERT INTO osu_api_cache (cache_key, payload, fetched_at)
            VALUES (?, ?, ?)
            ON CONFLICT(cache_key) DO UPDATE SET
                payload = excluded.payload,
                fetched_at = excluded.fetched_at
            """,
            (cache_key, json.dumps(payload), ts),
        )
        conn.commit()

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None


def parse_osu_user_payload(raw: dict[str, Any]) -> OsuProfileStats:
    """Parse an osu! API v2 `/users/{user}/osu` JSON payload."""
    stats = raw.get("statistics") or {}
    level = stats.get("level") or {}
    grades = stats.get("grade_counts") or {}
    country = raw.get("country") or {}
    team = raw.get("team") or {}
    rank_history_raw = raw.get("rank_history") or raw.get("rankHistory") or {}
    rank_history = rank_history_raw.get("data") if isinstance(rank_history_raw, dict) else []
    achievements = raw.get("user_achievements") or []

    raw_hue = raw.get("profile_hue")
    profile_hue: int | None = None
    if raw_hue is not None:
        try:
            profile_hue = int(raw_hue) % 360
        except (TypeError, ValueError):
            profile_hue = None

    return OsuProfileStats(
        user_id=int(raw.get("id") or 0),
        username=str(raw.get("username") or ""),
        avatar_url=str(raw.get("avatar_url") or ""),
        country_code=str(raw.get("country_code") or country.get("code") or ""),
        country_name=str(country.get("name") or ""),
        team_id=int(team.get("id") or 0),
        team_name=str(team.get("name") or ""),
        team_short_name=str(team.get("short_name") or ""),
        team_flag_url=str(team.get("flag_url") or ""),
        profile_hue=profile_hue,
        global_rank=int(stats.get("global_rank") or 0),
        country_rank=int(stats.get("country_rank") or 0),
        pp=float(stats.get("pp") or 0.0),
        accuracy=float(stats.get("hit_accuracy") or 0.0),
        max_combo=int(stats.get("maximum_combo") or 0),
        play_time_seconds=int(stats.get("play_time") or 0),
        level_current=int(level.get("current") or 0),
        level_progress=int(level.get("progress") or 0),
        grade_xh=int(grades.get("ssh") or 0),
        grade_x=int(grades.get("ss") or 0),
        grade_sh=int(grades.get("sh") or 0),
        grade_s=int(grades.get("s") or 0),
        grade_a=int(grades.get("a") or 0),
        medals_count=len(achievements) if isinstance(achievements, list) else int(raw.get("medals_count") or 0),
        first_ranks_count=int(raw.get("scores_first_count") or 0),
        rank_history=[int(x) for x in (rank_history or []) if isinstance(x, (int, float))],
    )


def parse_osu_score_item(
    raw: dict[str, Any],
    *,
    profile: OsuProfileStats | None = None,
) -> OsuPlayItem:
    """Parse an osu! API v2 score entry (modern 20220705 solo score or legacy format)."""
    beatmap = raw.get("beatmap") or {}
    beatmapset = raw.get("beatmapset") or {}
    covers = beatmapset.get("covers") or {}
    stats = raw.get("statistics") or {}
    max_stats = raw.get("maximum_statistics") or {}
    user_obj = raw.get("user") or {}
    beatmapset_id = int(beatmapset.get("id") or beatmap.get("beatmapset_id") or 0)
    beatmap_id = int(beatmap.get("id") or raw.get("beatmap_id") or 0)

    raw_mods = raw.get("mods") or []
    mods: list[str] = []
    custom_speed_rate: float | None = None
    for m in raw_mods:
        if isinstance(m, dict):
            acronym = m.get("acronym")
            if acronym:
                ac = str(acronym).upper()
                mods.append(ac)
                settings = m.get("settings")
                if isinstance(settings, dict) and settings.get("speed_change"):
                    try:
                        custom_speed_rate = float(settings["speed_change"])
                    except (TypeError, ValueError):
                        pass
        elif m:
            mods.append(str(m).upper())

    acc_val = float(raw.get("accuracy") or 0.0)
    acc_pct = acc_val * 100.0 if acc_val <= 1.0 else acc_val

    score_id = int(raw.get("id") or 0)
    legacy_score_id = int(raw.get("legacy_score_id") or 0)
    best_id = int(raw.get("best_id") or 0)
    is_modern_solo = (
        "ruleset_id" in raw
        or "total_score" in raw
        or str(raw.get("type") or "").startswith("solo_score")
    )

    # Canonical score URL:
    # - Modern API (x-api-version: 20220705): /scores/{id} is ALWAYS the unified solo score ID
    # - Legacy API: /scores/osu/{legacy_id} avoids colliding with unrelated lazer solo score IDs!
    if score_id > 0:
        if is_modern_solo:
            score_url = f"https://osu.ppy.sh/scores/{score_id}"
        elif best_id > 0 and best_id == score_id:
            score_url = f"https://osu.ppy.sh/scores/osu/{score_id}"
        else:
            score_url = f"https://osu.ppy.sh/scores/osu/{score_id}"
    elif legacy_score_id > 0:
        score_url = f"https://osu.ppy.sh/scores/osu/{legacy_score_id}"
    elif beatmap_id > 0:
        score_url = f"https://osu.ppy.sh/b/{beatmap_id}"
    else:
        score_url = ""

    total_score = int(raw.get("total_score") or raw.get("score") or 0)
    c300 = int(stats.get("great") if stats.get("great") is not None else (stats.get("count_300") or 0))
    c100 = int(stats.get("ok") if stats.get("ok") is not None else (stats.get("count_100") or 0))
    c50 = int(stats.get("meh") if stats.get("meh") is not None else (stats.get("count_50") or 0))
    cmiss = int(stats.get("miss") if stats.get("miss") is not None else (stats.get("count_miss") or 0))

    # Lazer slider end (slider_tail_hit / small_tick_hit) and slider tick (large_tick_hit / large_tick_miss)
    se_hit = int(stats.get("slider_tail_hit") or 0)
    se_total = int(max_stats.get("slider_tail_hit") or 0)
    if se_total <= 0 and (stats.get("small_tick_hit") is not None or max_stats.get("small_tick_hit") is not None):
        se_hit = int(stats.get("small_tick_hit") or 0)
        se_total = int(max_stats.get("small_tick_hit") or (se_hit + int(stats.get("small_tick_miss") or 0)))
    elif se_hit > se_total:
        se_total = se_hit

    st_hit = int(stats.get("large_tick_hit") or 0)
    st_miss = int(stats.get("large_tick_miss") or 0)
    st_total = int(max_stats.get("large_tick_hit") or (st_hit + st_miss))
    if st_total > 0 and st_miss == 0 and st_hit < st_total:
        st_miss = max(0, st_total - st_hit)
    elif st_hit + st_miss > st_total:
        st_total = st_hit + st_miss

    base_cs = float(beatmap.get("cs") or 0.0)
    base_ar = float(beatmap.get("ar") or 0.0)
    base_od = float(beatmap.get("accuracy") or 0.0)
    base_hp = float(beatmap.get("drain") or 0.0)
    base_bpm = float(beatmap.get("bpm") or 0.0)
    hit_length = int(beatmap.get("hit_length") or beatmap.get("total_length") or 0)
    bm_max_combo = int(beatmap.get("max_combo") or 0)

    adj = compute_mod_adjusted_attributes(
        cs=base_cs,
        ar=base_ar,
        od=base_od,
        hp=base_hp,
        bpm=base_bpm,
        mods=mods,
        speed_rate=custom_speed_rate,
    )
    base_sr = float(beatmap.get("difficulty_rating") or 0.0)
    # Approximate mod SR until official /beatmaps/{id}/attributes enriches it
    est_sr = estimate_mod_star_rating(base_sr, mods)

    created = str(raw.get("ended_at") or raw.get("created_at") or "")
    cover_url = str(covers.get("list") or covers.get("card") or covers.get("cover") or "")
    cover_square_url = str(
        covers.get("list@2x")
        or covers.get("list")
        or covers.get("cover")
        or covers.get("card")
        or ""
    )

    p_user = str(user_obj.get("username") or (profile.username if profile else "") or "")
    p_avatar = str(user_obj.get("avatar_url") or (profile.avatar_url if profile else "") or "")
    p_cc = str(user_obj.get("country_code") or (profile.country_code if profile else "") or "")

    return OsuPlayItem(
        score_id=score_id,
        beatmap_id=beatmap_id,
        beatmapset_id=beatmapset_id,
        title=str(beatmapset.get("title") or beatmap.get("title") or "Unknown Beatmap"),
        artist=str(beatmapset.get("artist") or ""),
        version=str(beatmap.get("version") or ""),
        difficulty_rating=base_sr,
        pp=float(raw.get("pp") or 0.0),
        accuracy=round(acc_pct, 2),
        rank=str(raw.get("rank") or "A"),
        mods=mods,
        max_combo=int(raw.get("max_combo") or 0),
        created_at=created,
        cover_url=cover_url,
        preview_url=f"https://b.ppy.sh/preview/{beatmapset_id}.mp3" if beatmapset_id > 0 else "",
        beatmap_url=f"https://osu.ppy.sh/b/{beatmap_id}" if beatmap_id > 0 else "",
        score_url=score_url,
        score=total_score,
        beatmap_max_combo=bm_max_combo,
        count_300=c300,
        count_100=c100,
        count_50=c50,
        count_miss=cmiss,
        slider_end_hit=se_hit,
        slider_end_total=se_total,
        slider_tick_hit=st_hit,
        slider_tick_miss=st_miss,
        slider_tick_total=st_total,
        cs=adj["cs"],
        ar=adj["ar"],
        od=adj["od"],
        hp=adj["hp"],
        bpm=adj["bpm"],
        hit_length=hit_length,
        mod_star_rating=est_sr,
        max_pp=estimate_max_pp_from_attributes(
            star_rating=est_sr,
            overall_difficulty=adj["od"] or 8.0,
            approach_rate=adj["ar"] or 9.0,
            total_objects=max(1, c300 + c100 + c50 + cmiss),
            mods=mods,
            accuracy_pct=100.0,
        ),
        fc_pp=estimate_max_pp_from_attributes(
            star_rating=est_sr,
            overall_difficulty=adj["od"] or 8.0,
            approach_rate=adj["ar"] or 9.0,
            total_objects=max(1, c300 + c100 + c50 + cmiss),
            mods=mods,
            accuracy_pct=acc_pct,
        ),
        personal_best_rank=0,
        player_username=p_user,
        player_avatar_url=p_avatar,
        player_country_code=p_cc,
        cover_square_url=cover_square_url,
        legacy_score_id=legacy_score_id,
    )


class OsuApiClient:
    """Async osu! API v2 client backed by SecretsVault OAuth2 + SQLite 5-min TTL cache."""

    SECRET_SERVICE = "osu"

    def __init__(
        self,
        secrets_vault: SecretsVault,
        cache_db_path: Path | str | None = None,
        ttl_seconds: float = DEFAULT_API_TTL_SECONDS,
        http_requester: HttpRequester | None = None,
        config_username: str | None = None,
        now_fn: Callable[[], float] | None = None,
    ) -> None:
        self._vault = secrets_vault
        self._now_fn = now_fn or time.time
        self.cache = OsuSqliteCache(db_path=cache_db_path, now_fn=self._now_fn)
        self.ttl_seconds = float(ttl_seconds)
        self._http_requester = http_requester
        self._config_username = config_username or ""

        self._access_token: str | None = None
        self._token_expires_at: float = 0.0

    def set_config_username(self, username: str) -> None:
        self._config_username = username.strip()

    async def get_credentials(self) -> tuple[str, str, str] | None:
        """Retrieve (client_id, client_secret, username) from SecretsVault / config."""
        client_id = await self._vault.get_secret(self.SECRET_SERVICE, "client_id")
        client_secret = await self._vault.get_secret(self.SECRET_SERVICE, "client_secret")
        username = (
            await self._vault.get_secret(self.SECRET_SERVICE, "username")
            or await self._vault.get_secret(self.SECRET_SERVICE, "user_id")
            or self._config_username
        )
        if not client_id or not client_secret or not username:
            return None
        return client_id.strip(), client_secret.strip(), str(username).strip()

    async def is_configured(self) -> bool:
        return (await self.get_credentials()) is not None

    async def _request(
        self,
        method: str,
        url: str,
        headers: dict[str, str] | None = None,
        form_data: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> tuple[int, Any]:
        if self._http_requester is not None:
            return await self._http_requester(method, url, headers, form_data or json_body, params)

        timeout = aiohttp.ClientTimeout(total=12.0)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.request(
                method,
                url,
                headers=headers,
                data=form_data,
                json=json_body,
                params=params,
            ) as resp:
                try:
                    data = await resp.json(content_type=None)
                except Exception:
                    data = {"error": await resp.text()}
                return resp.status, data

    async def _ensure_access_token(self, client_id: str, client_secret: str) -> str:
        now = self._now_fn()
        if self._access_token and now < (self._token_expires_at - 30.0):
            return self._access_token

        status, data = await self._request(
            "POST",
            OSU_OAUTH_TOKEN_URL,
            headers={"Accept": "application/json"},
            form_data={
                "client_id": client_id,
                "client_secret": client_secret,
                "grant_type": "client_credentials",
                "scope": "public",
            },
            params=None,
        )
        if status != 200 or not isinstance(data, dict) or not data.get("access_token"):
            raise RuntimeError(f"osu! OAuth2 token request failed (HTTP {status})")

        self._access_token = str(data["access_token"])
        expires_in = float(data.get("expires_in") or 3600.0)
        self._token_expires_at = now + expires_in
        return self._access_token

    async def _api_get(
        self,
        path: str,
        token: str,
        params: dict[str, Any] | list[tuple[str, Any]] | None = None,
    ) -> Any:
        url = f"{OSU_API_BASE_URL}{path}"
        status, data = await self._request(
            "GET",
            url,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/json",
                "x-api-version": OSU_API_VERSION,
            },
            form_data=None,
            params=params,
        )
        if status != 200:
            raise RuntimeError(f"osu! API GET {path} failed (HTTP {status})")
        return data

    async def fetch_beatmaps_metadata(
        self,
        beatmap_ids: list[int],
        token: str,
    ) -> dict[int, dict[str, Any]]:
        """Batch-fetch full BeatmapExtended metadata (cs, ar, od, hp, bpm, max_combo) cached 24h."""
        unique_ids = sorted({int(b) for b in beatmap_ids if int(b or 0) > 0})
        result: dict[int, dict[str, Any]] = {}
        missing: list[int] = []

        for bid in unique_ids:
            cached = self.cache.get(f"bmmeta:{bid}", ttl_seconds=ATTR_CACHE_TTL_SECONDS, allow_stale=False)
            if cached is not None and isinstance(cached[0], dict):
                result[bid] = cached[0]
            else:
                missing.append(bid)

        # osu! API v2 GET /beatmaps?ids[]=... accepts up to 50 beatmaps in one request
        for offset in range(0, len(missing), 50):
            chunk = missing[offset : offset + 50]
            if not chunk:
                continue
            try:
                raw = await self._api_get(
                    "/beatmaps",
                    token,
                    params=[("ids[]", str(bid)) for bid in chunk],
                )
                bm_list = raw.get("beatmaps") if isinstance(raw, dict) else None
                if isinstance(bm_list, list):
                    for bm in bm_list:
                        if not isinstance(bm, dict):
                            continue
                        bid = int(bm.get("id") or 0)
                        if bid <= 0:
                            continue
                        total_objs = (
                            int(bm.get("count_circles") or 0)
                            + int(bm.get("count_sliders") or 0)
                            + int(bm.get("count_spinners") or 0)
                        )
                        meta = {
                            "id": bid,
                            "cs": float(bm.get("cs") or 0.0),
                            "ar": float(bm.get("ar") or 0.0),
                            "od": float(bm.get("accuracy") or 0.0),
                            "hp": float(bm.get("drain") or 0.0),
                            "bpm": float(bm.get("bpm") or 0.0),
                            "max_combo": int(bm.get("max_combo") or 0),
                            "hit_length": int(bm.get("hit_length") or bm.get("total_length") or 0),
                            "difficulty_rating": float(bm.get("difficulty_rating") or 0.0),
                            "total_objects": total_objs,
                        }
                        self.cache.set(f"bmmeta:{bid}", meta)
                        result[bid] = meta
            except Exception:
                logger.debug("Batch /beatmaps metadata fetch failed for %d ids", len(chunk), exc_info=True)
        return result

    @staticmethod
    def _apply_beatmap_metadata(play: OsuPlayItem, meta: dict[str, Any]) -> None:
        """Populate full base beatmap stats and recompute exact mod-adjusted CS/AR/OD/HP/BPM."""
        base_cs = float(meta.get("cs") or 0.0)
        base_ar = float(meta.get("ar") or 0.0)
        base_od = float(meta.get("od") or 0.0)
        base_hp = float(meta.get("hp") or 0.0)
        base_bpm = float(meta.get("bpm") or 0.0)
        adj = compute_mod_adjusted_attributes(
            cs=base_cs,
            ar=base_ar,
            od=base_od,
            hp=base_hp,
            bpm=base_bpm,
            mods=play.mods,
        )
        if adj["cs"] > 0.0:
            play.cs = adj["cs"]
        if adj["ar"] > 0.0:
            play.ar = adj["ar"]
        if adj["od"] > 0.0:
            play.od = adj["od"]
        if adj["hp"] > 0.0:
            play.hp = adj["hp"]
        if adj["bpm"] > 0.0:
            play.bpm = adj["bpm"]
        mc = int(meta.get("max_combo") or 0)
        if mc > 0 and play.beatmap_max_combo <= 0:
            play.beatmap_max_combo = mc
        hl = int(meta.get("hit_length") or 0)
        if hl > 0 and play.hit_length <= 0:
            play.hit_length = hl
        base_sr = float(meta.get("difficulty_rating") or 0.0)
        if base_sr > 0.0 and play.difficulty_rating <= 0.0:
            play.difficulty_rating = base_sr
        if play.mod_star_rating <= 0.0 and play.difficulty_rating > 0.0:
            play.mod_star_rating = estimate_mod_star_rating(play.difficulty_rating, play.mods)
        if play.max_pp <= 0.0 and (play.mod_star_rating or play.difficulty_rating) > 0.0:
            n_obj = max(
                1,
                play.count_300 + play.count_100 + play.count_50 + play.count_miss,
                int(meta.get("total_objects") or 0),
            )
            play.max_pp = estimate_max_pp_from_attributes(
                star_rating=play.mod_star_rating or play.difficulty_rating,
                overall_difficulty=play.od or 8.0,
                approach_rate=play.ar or 9.0,
                total_objects=n_obj,
                mods=play.mods,
                accuracy_pct=100.0,
            )
            play.fc_pp = estimate_max_pp_from_attributes(
                star_rating=play.mod_star_rating or play.difficulty_rating,
                overall_difficulty=play.od or 8.0,
                approach_rate=play.ar or 9.0,
                total_objects=n_obj,
                mods=play.mods,
                accuracy_pct=play.accuracy,
            )

    async def _api_post(self, path: str, token: str, payload: dict[str, Any]) -> Any:
        url = f"{OSU_API_BASE_URL}{path}"
        status, data = await self._request(
            "POST",
            url,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/json",
                "Content-Type": "application/json",
                "x-api-version": OSU_API_VERSION,
            },
            json_body=payload,
        )
        if status != 200:
            raise RuntimeError(f"osu! API POST {path} failed (HTTP {status})")
        return data

    async def fetch_score_detail(
        self,
        score_id: int,
        token: str,
    ) -> dict[str, Any] | None:
        """Fetch full SoloScore details (standardized total_score + lazer statistics) cached 24h."""
        sid = int(score_id or 0)
        if sid <= 0:
            return None
        cache_key = f"score:{sid}"
        cached = self.cache.get(cache_key, ttl_seconds=ATTR_CACHE_TTL_SECONDS, allow_stale=False)
        if cached is not None and isinstance(cached[0], dict):
            return cached[0]
        try:
            raw = await self._api_get(f"/scores/{sid}", token)
            if isinstance(raw, dict) and raw.get("id"):
                self.cache.set(cache_key, raw)
                return raw
        except Exception:
            logger.debug("Score detail fetch skipped for %d", sid)
        return None

    async def _backfill_play_score_details(self, play: OsuPlayItem, token: str) -> None:
        """Heal legacy cached plays that are missing score or hit/slider statistics."""
        raw = await self.fetch_score_detail(play.score_id, token)
        if not raw:
            return
        parsed = parse_osu_score_item(raw)
        if parsed.score > 0:
            play.score = parsed.score
        if (parsed.count_300 + parsed.count_100 + parsed.count_50 + parsed.count_miss) > 0:
            play.count_300 = parsed.count_300
            play.count_100 = parsed.count_100
            play.count_50 = parsed.count_50
            play.count_miss = parsed.count_miss
        if parsed.slider_end_total > 0 or parsed.slider_end_hit > 0:
            play.slider_end_hit = parsed.slider_end_hit
            play.slider_end_total = parsed.slider_end_total
        if parsed.slider_tick_total > 0 or parsed.slider_tick_hit > 0 or parsed.slider_tick_miss > 0:
            play.slider_tick_hit = parsed.slider_tick_hit
            play.slider_tick_miss = parsed.slider_tick_miss
            play.slider_tick_total = parsed.slider_tick_total
        if parsed.score_url:
            play.score_url = parsed.score_url
        if parsed.max_combo > 0 and play.max_combo <= 0:
            play.max_combo = parsed.max_combo

    async def fetch_beatmap_attributes(
        self,
        beatmap_id: int,
        mods: list[str],
        token: str,
    ) -> dict[str, Any] | None:
        """Fetch official mod-adjusted beatmap attributes (cached 24h in SQLite)."""
        bid = int(beatmap_id or 0)
        if bid <= 0:
            return None
        norm_mods = sorted({str(m).strip().upper() for m in (mods or []) if str(m).strip() and str(m).strip().upper() != "CL"})
        cache_key = f"bmattr:{bid}:{','.join(norm_mods)}"
        cached = self.cache.get(cache_key, ttl_seconds=ATTR_CACHE_TTL_SECONDS, allow_stale=False)
        if cached is not None and isinstance(cached[0], dict):
            return cached[0]
        try:
            raw = await self._api_post(
                f"/beatmaps/{bid}/attributes",
                token,
                {"mods": norm_mods, "ruleset": "osu"},
            )
            attrs = raw.get("attributes") if isinstance(raw, dict) else None
            if isinstance(attrs, dict):
                self.cache.set(cache_key, attrs)
                return attrs
        except Exception:
            logger.debug("Beatmap attributes fetch skipped for %d (%s)", bid, norm_mods)
        return None

    async def _enrich_play_attributes(self, play: OsuPlayItem, token: str) -> None:
        """Populate exact official mod-adjusted star rating, max combo, and max achievable PP."""
        attrs = await self.fetch_beatmap_attributes(play.beatmap_id, play.mods, token)
        if not attrs:
            return
        sr = float(attrs.get("star_rating") or 0.0)
        if sr > 0.0:
            play.mod_star_rating = round(sr, 2)
        mc = int(attrs.get("max_combo") or 0)
        if mc > 0:
            play.beatmap_max_combo = mc
        od = float(attrs.get("overall_difficulty") or play.od or 8.0)
        ar = float(attrs.get("approach_rate") or play.ar or 9.0)
        if attrs.get("overall_difficulty") is not None:
            play.od = round(od, 2)
        if attrs.get("approach_rate") is not None:
            play.ar = round(ar, 2)
        n_obj = max(1, play.count_300 + play.count_100 + play.count_50 + play.count_miss)
        if n_obj <= 1 and mc > 0:
            n_obj = mc
        aim = float(attrs.get("aim_difficulty") or 0.0)
        spd = float(attrs.get("speed_difficulty") or 0.0)
        fl = float(attrs.get("flashlight_difficulty") or 0.0)
        play.max_pp = estimate_max_pp_from_attributes(
            star_rating=play.mod_star_rating or play.difficulty_rating,
            aim_difficulty=aim,
            speed_difficulty=spd,
            flashlight_difficulty=fl,
            overall_difficulty=od,
            approach_rate=ar,
            total_objects=n_obj,
            mods=play.mods,
            accuracy_pct=100.0,
        )
        play.fc_pp = estimate_max_pp_from_attributes(
            star_rating=play.mod_star_rating or play.difficulty_rating,
            aim_difficulty=aim,
            speed_difficulty=spd,
            flashlight_difficulty=fl,
            overall_difficulty=od,
            approach_rate=ar,
            total_objects=n_obj,
            mods=play.mods,
            accuracy_pct=play.accuracy,
        )
        if play.pp > play.max_pp > 0.0:
            play.max_pp = round(play.pp, 2)
        if play.pp > play.fc_pp > 0.0:
            play.fc_pp = round(play.pp, 2)

    async def fetch_bundle(self, force_refresh: bool = False) -> OsuAccountBundle:
        """Fetch user profile, top plays, and recent plays with 5-minute SQLite cache."""
        creds = await self.get_credentials()
        if creds is None:
            return OsuAccountBundle(
                status="SETUP_REQUIRED",
                error_message="Configure osu! OAuth2 Client ID, Secret, and Username in Settings.",
            )

        client_id, client_secret, username = creds
        cache_key = f"bundle:{username.lower()}"

        if not force_refresh:
            cached = self.cache.get(cache_key, ttl_seconds=self.ttl_seconds, allow_stale=False)
            if cached is not None:
                payload, _fresh = cached
                # Self-heal legacy cached bundles (pre-schema_version 3) that lacked full
                # BeatmapExtended attributes, mod-adjusted SR, or lazer score/slider statistics.
                if isinstance(payload, dict) and int(payload.get("schema_version") or 0) >= 3:
                    return self._bundle_from_cached_payload(payload, status="OK", from_cache=True)

        try:
            token = await self._ensure_access_token(client_id, client_secret)
            encoded_user = quote(username, safe="")
            raw_profile = await self._api_get(f"/users/{encoded_user}/osu", token)
            profile = parse_osu_user_payload(raw_profile if isinstance(raw_profile, dict) else {})
            uid = profile.user_id or encoded_user

            raw_top = await self._api_get(
                f"/users/{uid}/scores/best",
                token,
                params={"mode": "osu", "limit": 100},
            )
            raw_recent = await self._api_get(
                f"/users/{uid}/scores/recent",
                token,
                params={"mode": "osu", "include_fails": 1, "limit": 50},
            )

            all_top_plays = [
                parse_osu_score_item(item, profile=profile)
                for item in (raw_top if isinstance(raw_top, list) else [])
                if isinstance(item, dict)
            ]
            # Map personal top-100 rank by score_id, legacy_score_id, or (beatmap_id, pp)
            pb_by_id: dict[int, int] = {}
            pb_by_bm_pp: dict[tuple[int, int], int] = {}
            for idx, tp in enumerate(all_top_plays, start=1):
                tp.personal_best_rank = idx
                if tp.score_id > 0:
                    pb_by_id[tp.score_id] = idx
                if tp.legacy_score_id > 0:
                    pb_by_id[tp.legacy_score_id] = idx
                if tp.beatmap_id > 0 and tp.pp > 0:
                    pb_by_bm_pp[(tp.beatmap_id, round(tp.pp))] = idx

            top_plays = all_top_plays[:15]

            all_recent_raw = [
                parse_osu_score_item(item, profile=profile)
                for item in (raw_recent if isinstance(raw_recent, list) else [])
                if isinstance(item, dict)
            ]
            for rp in all_recent_raw:
                rank_hit = pb_by_id.get(rp.score_id) or pb_by_id.get(rp.legacy_score_id)
                if not rank_hit and rp.beatmap_id > 0 and rp.pp > 0:
                    rank_hit = pb_by_bm_pp.get((rp.beatmap_id, round(rp.pp)))
                if rank_hit:
                    rp.personal_best_rank = rank_hit

            fresh_recent_passed = [
                rp
                for rp, raw_item in zip(
                    all_recent_raw,
                    [x for x in (raw_recent if isinstance(raw_recent, list) else []) if isinstance(x, dict)],
                )
                if raw_item.get("passed", True) is not False and _is_passed_play(rp)
            ]

            recent_plays = self.cache.merge_recent_history(username, fresh_recent_passed)
            recent_chronological = all_recent_raw[:15] if all_recent_raw else list(recent_plays[:15])

            # Step 0: Backfill standardized score + 300/100/50/miss/slider end/slider tick
            # for legacy osu_recent_history plays whose score or hit counts were 0.
            all_visible_plays = [*top_plays, *recent_plays, *recent_chronological]
            to_backfill: list[OsuPlayItem] = []
            seen_backfill: set[int] = set()
            for p in all_visible_plays:
                missing_score = p.score <= 0 or (p.count_300 + p.count_100 + p.count_50 + p.count_miss) == 0
                if p.score_id > 0 and missing_score and p.score_id not in seen_backfill:
                    seen_backfill.add(p.score_id)
                    to_backfill.append(p)
            if to_backfill:
                bf_sem = asyncio.Semaphore(6)

                async def _bounded_backfill(item: OsuPlayItem) -> None:
                    async with bf_sem:
                        await self._backfill_play_score_details(item, token)

                await asyncio.gather(
                    *(_bounded_backfill(p) for p in to_backfill),
                    return_exceptions=True,
                )
                bf_lookup = {p.score_id: p for p in to_backfill}
                for p in all_visible_plays:
                    src = bf_lookup.get(p.score_id)
                    if src is not None and src is not p:
                        p.score = src.score or p.score
                        p.count_300 = src.count_300 or p.count_300
                        p.count_100 = src.count_100 or p.count_100
                        p.count_50 = src.count_50 or p.count_50
                        p.count_miss = src.count_miss or p.count_miss
                        p.slider_end_hit = src.slider_end_hit or p.slider_end_hit
                        p.slider_end_total = src.slider_end_total or p.slider_end_total
                        p.slider_tick_hit = src.slider_tick_hit or p.slider_tick_hit
                        p.slider_tick_miss = src.slider_tick_miss or p.slider_tick_miss
                        p.slider_tick_total = src.slider_tick_total or p.slider_tick_total
                        p.score_url = src.score_url or p.score_url

            # Step 1: Batch-fetch full BeatmapExtended metadata (cs, ar, od, hp, bpm, max_combo)
            # across ALL top plays, merged recent history plays, and recent chronological plays!
            all_bm_ids = [p.beatmap_id for p in all_visible_plays if p.beatmap_id > 0]
            if all_bm_ids:
                bm_meta_map = await self.fetch_beatmaps_metadata(all_bm_ids, token)
                for p in all_visible_plays:
                    meta = bm_meta_map.get(p.beatmap_id)
                    if meta is not None:
                        self._apply_beatmap_metadata(p, meta)

            # Step 2: Enrich ALL unique (beatmap_id, mods) plays with official mod-adjusted SR/MaxCombo/MaxPP
            to_enrich: list[OsuPlayItem] = []
            seen_enrich: set[tuple[int, tuple[str, ...]]] = set()
            for p in all_visible_plays:
                key = (p.beatmap_id, tuple(p.mods))
                if p.beatmap_id > 0 and key not in seen_enrich:
                    seen_enrich.add(key)
                    to_enrich.append(p)
            if to_enrich:
                sem = asyncio.Semaphore(6)

                async def _bounded_enrich(item: OsuPlayItem) -> None:
                    async with sem:
                        await self._enrich_play_attributes(item, token)

                await asyncio.gather(
                    *(_bounded_enrich(p) for p in to_enrich),
                    return_exceptions=True,
                )
                # Copy enriched attributes to any duplicate (beatmap_id, mods) plays
                enriched_lookup = {(p.beatmap_id, tuple(p.mods)): p for p in to_enrich}
                for p in all_visible_plays:
                    src = enriched_lookup.get((p.beatmap_id, tuple(p.mods)))
                    if src is not None and src is not p:
                        p.mod_star_rating = src.mod_star_rating or p.mod_star_rating
                        p.beatmap_max_combo = src.beatmap_max_combo or p.beatmap_max_combo
                        p.max_pp = src.max_pp or p.max_pp
                        p.fc_pp = src.fc_pp or p.fc_pp
                        p.cs = src.cs or p.cs
                        p.ar = src.ar or p.ar
                        p.od = src.od or p.od
                        p.hp = src.hp or p.hp
                        p.bpm = src.bpm or p.bpm

            # Persist upgraded attributes back into osu_recent_history so old zeroed rows heal permanently
            if recent_plays:
                recent_plays = self.cache.merge_recent_history(username, recent_plays)
                if not all_recent_raw:
                    recent_chronological = list(recent_plays[:15])

            if all_top_plays:
                profile.best_play_pp = max(p.pp for p in all_top_plays)

            cached_payload = {
                "schema_version": 3,
                "profile": profile.to_dict(),
                "top_plays": [p.to_dict() for p in top_plays],
                "recent_plays": [p.to_dict() for p in recent_plays],
                "recent_chronological": [p.to_dict() for p in recent_chronological],
            }
            self.cache.set(cache_key, cached_payload)

            return OsuAccountBundle(
                status="OK",
                profile=profile,
                top_plays=top_plays,
                recent_plays=recent_plays,
                recent_chronological=recent_chronological,
                from_cache=False,
            )
        except Exception as exc:
            logger.warning("osu! API v2 fetch failed for '%s': %s", username, exc)
            stale = self.cache.get(cache_key, ttl_seconds=self.ttl_seconds, allow_stale=True)
            if stale is not None:
                payload, _ = stale
                bundle = self._bundle_from_cached_payload(payload, status="OFFLINE_CACHED", from_cache=True)
                bundle.error_message = str(exc)
                return bundle
            return OsuAccountBundle(
                status="ERROR",
                error_message=str(exc),
            )

    @staticmethod
    def _bundle_from_cached_payload(
        payload: dict[str, Any],
        status: str,
        from_cache: bool,
    ) -> OsuAccountBundle:
        profile = OsuProfileStats.from_dict(payload.get("profile") or {})
        top_plays = [OsuPlayItem.from_dict(p) for p in (payload.get("top_plays") or [])]
        raw_recent = [OsuPlayItem.from_dict(p) for p in (payload.get("recent_plays") or [])]
        recent_plays = select_recent_session_best_plays(raw_recent)
        raw_chrono = [
            OsuPlayItem.from_dict(p) for p in (payload.get("recent_chronological") or [])
        ]
        if not raw_chrono:
            raw_chrono = list(recent_plays[:15])
        return OsuAccountBundle(
            status=status,
            profile=profile,
            top_plays=top_plays,
            recent_plays=recent_plays,
            recent_chronological=raw_chrono,
            from_cache=from_cache,
        )

    def close(self) -> None:
        self.cache.close()
