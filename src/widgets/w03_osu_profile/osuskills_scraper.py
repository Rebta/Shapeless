"""Async osuskills.com HTML scraper with 12-hour SQLite cache and safe fallbacks."""
from __future__ import annotations

import json
import logging
import re
import sqlite3
import time
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import quote

import aiohttp
from bs4 import BeautifulSoup

from core.paths import AppPaths

logger = logging.getLogger(__name__)

SKILL_AXES: tuple[str, ...] = (
    "Stamina",
    "Tenacity",
    "Agility",
    "Accuracy",
    "Precision",
    "Reaction",
)
OSUSKILLS_URL_TEMPLATE = "https://osuskills.com/user/{username}"
DEFAULT_SKILLS_TTL_SECONDS = 12.0 * 3600.0  # 12 hours

HtmlFetcher = Callable[[str], Awaitable[str]]


@dataclass
class OsuSkillsData:
    username: str = ""
    skills: dict[str, float] = field(
        default_factory=lambda: {axis: 0.0 for axis in SKILL_AXES}
    )
    archetypes: list[str] = field(default_factory=list)
    archetype_pills: list[dict[str, str]] = field(default_factory=list)
    is_fallback: bool = False
    from_cache: bool = False
    error_message: str = ""

    def radar_points(self, max_scale: float = 1000.0) -> list[dict[str, Any]]:
        """Return ordered 6-axis entries normalized to [0.0, 1.0] for QML Canvas."""
        scale = max(100.0, float(max_scale))
        result: list[dict[str, Any]] = []
        for axis in SKILL_AXES:
            val = float(self.skills.get(axis, 0.0))
            norm = max(0.08, min(1.0, val / scale)) if val > 0.0 else 0.08
            result.append({"axis": axis, "value": round(val, 1), "norm": round(norm, 4)})
        return result

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "OsuSkillsData":
        raw_skills = data.get("skills") or {}
        skills = {axis: float(raw_skills.get(axis, 0.0)) for axis in SKILL_AXES}
        archetypes = [str(a) for a in (data.get("archetypes") or []) if str(a).strip()]
        raw_pills = data.get("archetype_pills") or []
        pills: list[dict[str, str]] = []
        for p in raw_pills:
            if isinstance(p, dict) and str(p.get("name") or "").strip():
                pills.append(
                    {
                        "name": str(p.get("name") or "").strip(),
                        "color": str(p.get("color") or "").strip(),
                    }
                )
        if not pills and archetypes:
            pills = [{"name": a, "color": ""} for a in archetypes]
        return cls(
            username=str(data.get("username") or ""),
            skills=skills,
            archetypes=archetypes,
            archetype_pills=pills,
            is_fallback=bool(data.get("is_fallback", False)),
            from_cache=bool(data.get("from_cache", False)),
            error_message=str(data.get("error_message") or ""),
        )


def derive_default_skills(
    username: str = "",
    pp: float = 0.0,
    accuracy: float = 0.0,
    error_message: str = "",
) -> OsuSkillsData:
    """Build safe deterministic fallback skills when osuskills.com is unreachable."""
    if pp > 0.0:
        base = min(900.0, max(120.0, pp * 0.12))
        acc_bonus = max(0.0, (accuracy - 90.0) * 35.0) if accuracy > 0.0 else 0.0
        skills = {
            "Stamina": round(base * 0.92, 1),
            "Tenacity": round(base * 0.88, 1),
            "Agility": round(base * 0.95, 1),
            "Accuracy": round(min(980.0, base * 0.90 + acc_bonus), 1),
            "Precision": round(base * 0.86, 1),
            "Reaction": round(base * 0.94, 1),
        }
        archetypes = ["Estimated"]
    else:
        skills = {axis: 0.0 for axis in SKILL_AXES}
        archetypes = []

    return OsuSkillsData(
        username=username,
        skills=skills,
        archetypes=archetypes,
        is_fallback=True,
        error_message=error_message,
    )


def _extract_number(text: str) -> float | None:
    match = re.search(r"(\d+(?:\.\d+)?)", text.replace(",", ""))
    if not match:
        return None
    try:
        return float(match.group(1))
    except ValueError:
        return None


def parse_osuskills_html(html: str, username: str = "") -> OsuSkillsData:
    """Parse 6-axis radar values and archetype pills from osuskills.com HTML."""
    if not isinstance(html, str) or not html.strip():
        return OsuSkillsData(
            username=username,
            is_fallback=True,
            error_message="Empty HTML response",
        )

    try:
        soup = BeautifulSoup(html, "html.parser")
    except Exception as exc:
        return OsuSkillsData(
            username=username,
            is_fallback=True,
            error_message=f"HTML parse error: {exc}",
        )

    skills: dict[str, float] = {}
    axis_lookup = {axis.lower(): axis for axis in SKILL_AXES}

    # 1. Attribute-driven extraction: data-skill="stamina" data-value="742" or id="skill-stamina"
    for el in soup.find_all(attrs={"data-skill": True}):
        raw_name = str(el.get("data-skill", "")).strip().lower()
        if raw_name in axis_lookup:
            axis = axis_lookup[raw_name]
            val_attr = el.get("data-value") or el.get("value")
            num = _extract_number(str(val_attr)) if val_attr is not None else _extract_number(el.get_text(" ", strip=True))
            if num is not None:
                skills[axis] = num

    # 2. Structured DOM containers (.skill, .skill-row, .skill-item, tr, li, then leaf divs)
    if len(skills) < len(SKILL_AXES):
        selector_groups = (
            ".skill, .skill-item, .skill-row, .skill-box, .skillCard",
            "tr, li",
            "div",
        )
        for selector in selector_groups:
            if len(skills) >= len(SKILL_AXES):
                break
            for block in soup.select(selector):
                block_text = block.get_text(" ", strip=True)
                if not block_text or len(block_text) > 120:
                    continue
                lower_text = block_text.lower()
                matched_axes = [
                    axis
                    for low_axis, axis in axis_lookup.items()
                    if re.search(rf"\b{re.escape(low_axis)}\b", lower_text)
                ]
                # Skip wrapper containers that enclose multiple skill rows
                if len(matched_axes) != 1:
                    continue
                axis = matched_axes[0]
                if axis in skills:
                    continue
                low_axis = axis.lower()
                val_el = block.select_one(
                    ".skillValue, .skill-value, .value, .score, .pts, td:last-child, span:last-child"
                )
                num = (
                    _extract_number(val_el.get_text(" ", strip=True))
                    if val_el is not None
                    else None
                )
                if num is None:
                    after_label = re.sub(
                        rf"^.*?\b{re.escape(low_axis)}\b[:\s-]*",
                        "",
                        block_text,
                        flags=re.IGNORECASE,
                    )
                    num = _extract_number(after_label)
                if num is not None and 0.0 <= num <= 10000.0:
                    skills[axis] = num

    # 3. Embedded script/JSON pattern fallback (e.g. "Stamina": 742 or stamina = 742)
    if len(skills) < len(SKILL_AXES):
        for low_axis, axis in axis_lookup.items():
            if axis in skills:
                continue
            m = re.search(
                rf"""["']?{re.escape(low_axis)}["']?\s*[:=]\s*(\d+(?:\.\d+)?)""",
                html,
                flags=re.IGNORECASE,
            )
            if m:
                try:
                    val = float(m.group(1))
                    if 0.0 <= val <= 10000.0:
                        skills[axis] = val
                except ValueError:
                    pass

    # 4. Archetype / profile skill title pills (osuskills.com uses .userRankTitle with inline background-color)
    archetypes: list[str] = []
    archetype_pills: list[dict[str, str]] = []
    seen_tags: set[str] = set()
    tag_elements = soup.select(
        ".userRankTitle, .userRank > div, .archetype, .archetype-tag, .user-tag, .skill-tag, .tag, .pill, .badge, [data-archetype]"
    )
    for el in tag_elements:
        txt = (el.get("data-archetype") or el.get_text(" ", strip=True) or "").strip()
        if not txt or len(txt) > 32:
            continue
        low = txt.lower()
        if low in axis_lookup or low in seen_tags:
            continue
        if re.fullmatch(r"[\d.,%+#-]+", txt):
            continue
        style_attr = str(el.get("style") or "")
        color_match = re.search(r"background(?:-color)?\s*:\s*(#[0-9a-fA-F]{3,8})", style_attr, flags=re.IGNORECASE)
        pill_color = color_match.group(1) if color_match else ""
        seen_tags.add(low)
        archetypes.append(txt)
        archetype_pills.append({"name": txt, "color": pill_color})

    if not skills:
        return OsuSkillsData(
            username=username,
            skills={axis: 0.0 for axis in SKILL_AXES},
            archetypes=archetypes,
            archetype_pills=archetype_pills,
            is_fallback=True,
            error_message="No osuskills radar values found in HTML",
        )

    complete_skills = {axis: float(skills.get(axis, 0.0)) for axis in SKILL_AXES}
    return OsuSkillsData(
        username=username,
        skills=complete_skills,
        archetypes=archetypes[:6],
        archetype_pills=archetype_pills[:6],
        is_fallback=False,
    )


class OsuSkillsSqliteCache:
    """SQLite cache for osuskills.com parsed data with 12-hour TTL."""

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
                CREATE TABLE IF NOT EXISTS osuskills_cache (
                    username TEXT PRIMARY KEY,
                    payload TEXT NOT NULL,
                    fetched_at REAL NOT NULL
                )
                """
            )
            self._conn.commit()
        return self._conn

    def get(
        self,
        username: str,
        ttl_seconds: float = DEFAULT_SKILLS_TTL_SECONDS,
        allow_stale: bool = False,
    ) -> OsuSkillsData | None:
        conn = self._ensure_conn()
        row = conn.execute(
            "SELECT payload, fetched_at FROM osuskills_cache WHERE username = ?",
            (username.lower(),),
        ).fetchone()
        if row is None:
            return None
        raw_payload, fetched_at = row
        age = max(0.0, self._now_fn() - float(fetched_at))
        if age > ttl_seconds and not allow_stale:
            return None
        try:
            data = OsuSkillsData.from_dict(json.loads(raw_payload))
            data.from_cache = True
            return data
        except Exception:
            return None

    def set(self, username: str, data: OsuSkillsData, fetched_at: float | None = None) -> None:
        conn = self._ensure_conn()
        ts = self._now_fn() if fetched_at is None else float(fetched_at)
        conn.execute(
            """
            INSERT INTO osuskills_cache (username, payload, fetched_at)
            VALUES (?, ?, ?)
            ON CONFLICT(username) DO UPDATE SET
                payload = excluded.payload,
                fetched_at = excluded.fetched_at
            """,
            (username.lower(), json.dumps(data.to_dict()), ts),
        )
        conn.commit()

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None


class OsuSkillsScraper:
    """Async osuskills.com scraper with 12h SQLite cache and graceful degradation."""

    def __init__(
        self,
        cache_db_path: Path | str | None = None,
        ttl_seconds: float = DEFAULT_SKILLS_TTL_SECONDS,
        html_fetcher: HtmlFetcher | None = None,
        now_fn: Callable[[], float] | None = None,
    ) -> None:
        self._now_fn = now_fn or time.time
        self.cache = OsuSkillsSqliteCache(db_path=cache_db_path, now_fn=self._now_fn)
        self.ttl_seconds = float(ttl_seconds)
        self._html_fetcher = html_fetcher

    async def _fetch_html(self, url: str) -> str:
        if self._html_fetcher is not None:
            return await self._html_fetcher(url)

        timeout = aiohttp.ClientTimeout(total=10.0)
        headers = {"User-Agent": "SmartDesktopWidgets/1.0 (+https://osuskills.com)"}
        async with aiohttp.ClientSession(timeout=timeout, headers=headers) as session:
            async with session.get(url) as resp:
                if resp.status != 200:
                    raise RuntimeError(f"osuskills.com returned HTTP {resp.status}")
                return await resp.text()

    async def fetch_skills(
        self,
        username: str,
        *,
        force_refresh: bool = False,
        fallback_pp: float = 0.0,
        fallback_accuracy: float = 0.0,
    ) -> OsuSkillsData:
        clean_user = username.strip()
        if not clean_user:
            return derive_default_skills("", pp=fallback_pp, accuracy=fallback_accuracy)

        if not force_refresh:
            cached = self.cache.get(clean_user, ttl_seconds=self.ttl_seconds, allow_stale=False)
            if cached is not None:
                return cached

        url = OSUSKILLS_URL_TEMPLATE.format(username=quote(clean_user, safe=""))
        try:
            html = await self._fetch_html(url)
            parsed = parse_osuskills_html(html, username=clean_user)
            if not parsed.is_fallback:
                self.cache.set(clean_user, parsed)
                return parsed

            # HTML was malformed or missing skills; check stale cache before falling back to defaults
            stale = self.cache.get(clean_user, ttl_seconds=self.ttl_seconds, allow_stale=True)
            if stale is not None and not stale.is_fallback:
                return stale
            return derive_default_skills(
                clean_user,
                pp=fallback_pp,
                accuracy=fallback_accuracy,
                error_message=parsed.error_message,
            )
        except Exception as exc:
            logger.debug("osuskills.com fetch failed for '%s': %s", clean_user, exc)
            stale = self.cache.get(clean_user, ttl_seconds=self.ttl_seconds, allow_stale=True)
            if stale is not None and not stale.is_fallback:
                return stale
            return derive_default_skills(
                clean_user,
                pp=fallback_pp,
                accuracy=fallback_accuracy,
                error_message=str(exc),
            )

    def close(self) -> None:
        self.cache.close()
