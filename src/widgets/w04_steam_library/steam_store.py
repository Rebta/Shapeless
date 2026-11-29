"""Async Steam Store API + News RSS client with 6-hour SQLite cache.

Queries:
- ``featuredcategories`` (specials, coming_soon, top_sellers, new_releases)
- ``appdetails`` (wishlist/upcoming releases, tags, WebM/HLS/MP4 trailer URLs)
- Steam News RSS feed (``https://store.steampowered.com/feeds/news/app/<id>/``)

Caches all responses in SQLite (default ``~/.local/share/smart-widgets/steam_cache.db``,
injectable for tests) for 6 hours (21600s) with graceful offline fallback.
"""
from __future__ import annotations

import html
import json
import logging
import re
import sqlite3
import time
import xml.etree.ElementTree as ET
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import aiohttp

from core.paths import AppPaths

logger = logging.getLogger(__name__)

DEFAULT_CACHE_TTL_SECONDS = 6 * 3600.0  # 6 hours

FEATURED_URL = "https://store.steampowered.com/api/featuredcategories/?cc=fr&l=english"
APPDETAILS_URL = "https://store.steampowered.com/api/appdetails?appids={appid}&cc=fr&l=english"
NEWS_RSS_URL = "https://store.steampowered.com/feeds/news/app/{appid}/?cc=fr&l=english"

HttpGetFn = Callable[[str], Awaitable[tuple[int, str]]]

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


def _ascii_clean(text: str) -> str:
    """Normalize common currency/punctuation into clean ASCII text."""
    if not text:
        return ""
    replacements = {
        "\u20ac": " EUR",
        "\u00a3": " GBP",
        "\u2014": "-",
        "\u2013": "-",
        "\u2019": "'",
        "\u2018": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2026": "...",
        "\u00a0": " ",
    }
    out = text
    for src, dst in replacements.items():
        out = out.replace(src, dst)
    return _WS_RE.sub(" ", out).strip()


def _strip_html(raw: str, max_len: int = 180) -> str:
    unescaped = html.unescape(raw or "")
    stripped = _TAG_RE.sub(" ", unescaped)
    clean = _ascii_clean(stripped)
    if len(clean) > max_len:
        return clean[: max_len - 3].rstrip() + "..."
    return clean


def _format_price_cents(cents: Any, currency: str = "EUR", is_free: bool = False) -> str:
    if is_free:
        return "Free"
    try:
        val = int(cents)
    except (ValueError, TypeError):
        return "TBA"
    if val <= 0:
        return "Free" if cents == 0 else "TBA"
    return f"{val / 100.0:.2f} {currency}"


@dataclass
class StoreRelease:
    """Normalized Steam Store release / wishlist / special entry."""

    appid: str
    title: str
    price_eur: str = "TBA"
    discount_percent: int = 0
    release_date: str = ""
    is_upcoming: bool = False
    is_new_release: bool = False
    is_wishlisted: bool = False
    header_image: str = ""
    trailer_url: str = ""
    trailer_hls_url: str = ""
    trailer_thumbnail: str = ""
    tags: list[str] = field(default_factory=list)
    short_description: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "appid": self.appid,
            "title": self.title,
            "price_eur": self.price_eur,
            "discount_percent": self.discount_percent,
            "release_date": self.release_date,
            "is_upcoming": self.is_upcoming,
            "is_new_release": self.is_new_release,
            "is_wishlisted": self.is_wishlisted,
            "header_image": self.header_image,
            "trailer_url": self.trailer_url,
            "trailer_hls_url": self.trailer_hls_url,
            "trailer_thumbnail": self.trailer_thumbnail or self.header_image,
            "tags": list(self.tags),
            "short_description": self.short_description,
        }


@dataclass
class NewsItem:
    """Parsed Steam RSS news entry."""

    title: str
    url: str
    published: str = ""
    summary: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "url": self.url,
            "published": self.published,
            "summary": self.summary,
        }


class SteamCacheDB:
    """SQLite key/JSON cache with TTL and stale-entry offline fallback."""

    def __init__(self, db_path: Path | str | None = None) -> None:
        self.db_path: Path = (
            Path(db_path).expanduser()
            if db_path is not None
            else (AppPaths.user_data_dir() / "steam_cache.db")
        )
        self._conn: sqlite3.Connection | None = None

    def _ensure_conn(self) -> sqlite3.Connection:
        if self._conn is None:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS steam_cache (
                    cache_key TEXT PRIMARY KEY,
                    payload_json TEXT NOT NULL,
                    fetched_at REAL NOT NULL
                )
                """
            )
            self._conn.commit()
        return self._conn

    def get(
        self, key: str, ttl_seconds: float = DEFAULT_CACHE_TTL_SECONDS, now: float | None = None
    ) -> tuple[Any | None, bool]:
        """Return ``(payload, is_fresh)``; returns stale payload when expired."""
        conn = self._ensure_conn()
        row = conn.execute(
            "SELECT payload_json, fetched_at FROM steam_cache WHERE cache_key = ?",
            (key,),
        ).fetchone()
        if row is None:
            return None, False
        raw_json, fetched_at = row
        try:
            payload = json.loads(raw_json)
        except json.JSONDecodeError:
            return None, False
        ref = now if now is not None else time.time()
        is_fresh = (ref - float(fetched_at)) < ttl_seconds
        return payload, is_fresh

    def set(self, key: str, payload: Any, now: float | None = None) -> None:
        conn = self._ensure_conn()
        ts = float(now if now is not None else time.time())
        conn.execute(
            """
            INSERT INTO steam_cache (cache_key, payload_json, fetched_at)
            VALUES (?, ?, ?)
            ON CONFLICT(cache_key) DO UPDATE SET
                payload_json = excluded.payload_json,
                fetched_at = excluded.fetched_at
            """,
            (key, json.dumps(payload, separators=(",", ":")), ts),
        )
        conn.commit()

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None


class SteamStoreClient:
    """Async aiohttp Steam Store + News client backed by a 6h SQLite cache."""

    def __init__(
        self,
        cache_db_path: Path | str | None = None,
        ttl_seconds: float = DEFAULT_CACHE_TTL_SECONDS,
        http_get: HttpGetFn | None = None,
        time_fn: Callable[[], float] | None = None,
        timeout_seconds: float = 10.0,
    ) -> None:
        self.cache = SteamCacheDB(db_path=cache_db_path)
        self.ttl_seconds = float(ttl_seconds)
        self._http_get = http_get
        self._time_fn = time_fn or time.time
        self._timeout_seconds = timeout_seconds
        self._session: aiohttp.ClientSession | None = None

    async def _ensure_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            timeout = aiohttp.ClientTimeout(total=self._timeout_seconds)
            self._session = aiohttp.ClientSession(
                timeout=timeout,
                headers={"User-Agent": "SmartWidgets-Steam/1.0"},
            )
        return self._session

    async def _fetch_text(self, url: str) -> tuple[int, str]:
        if self._http_get is not None:
            return await self._http_get(url)
        session = await self._ensure_session()
        async with session.get(url) as resp:
            body = await resp.text(encoding="utf-8", errors="replace")
            return int(resp.status), body

    async def close(self) -> None:
        self.cache.close()
        if self._session is not None and not self._session.closed:
            await self._session.close()
            self._session = None

    @staticmethod
    def _parse_featured_payload(raw_data: dict[str, Any]) -> dict[str, Any]:
        items_by_id: dict[str, StoreRelease] = {}
        upcoming_ids: list[str] = []
        new_release_ids: list[str] = []
        special_ids: list[str] = []

        categories = ("new_releases", "coming_soon", "specials", "top_sellers")
        for cat_key in categories:
            cat = raw_data.get(cat_key)
            if not isinstance(cat, dict):
                continue
            raw_items = cat.get("items")
            if not isinstance(raw_items, list):
                continue
            for entry in raw_items:
                if not isinstance(entry, dict):
                    continue
                appid = str(entry.get("id") or "").strip()
                if not appid:
                    continue
                title = _ascii_clean(str(entry.get("name") or f"App {appid}"))
                discount = int(entry.get("discount_percent") or 0)
                currency = str(entry.get("currency") or "EUR")
                final_price = entry.get("final_price")
                is_free = final_price == 0 and discount == 0 and bool(entry.get("discounted") is False)
                price_str = _format_price_cents(final_price, currency=currency, is_free=is_free)
                header = str(
                    entry.get("large_capsule_image")
                    or entry.get("header_image")
                    or entry.get("small_capsule_image")
                    or ""
                )
                is_upcoming = cat_key == "coming_soon"
                is_new_release = cat_key == "new_releases"

                existing = items_by_id.get(appid)
                if existing is None:
                    items_by_id[appid] = StoreRelease(
                        appid=appid,
                        title=title,
                        price_eur=price_str,
                        discount_percent=discount,
                        release_date="Upcoming" if is_upcoming else ("New Release" if is_new_release else ""),
                        is_upcoming=is_upcoming,
                        is_new_release=is_new_release,
                        header_image=header,
                        trailer_thumbnail=header,
                    )
                else:
                    if is_upcoming:
                        existing.is_upcoming = True
                        existing.release_date = existing.release_date or "Upcoming"
                    if is_new_release:
                        existing.is_new_release = True
                        if not existing.release_date:
                            existing.release_date = "New Release"
                    if discount > existing.discount_percent:
                        existing.discount_percent = discount
                        existing.price_eur = price_str

                if is_upcoming and appid not in upcoming_ids:
                    upcoming_ids.append(appid)
                if is_new_release and appid not in new_release_ids:
                    new_release_ids.append(appid)
                if cat_key == "specials" and appid not in special_ids:
                    special_ids.append(appid)

        all_items = [rel.to_dict() for rel in items_by_id.values()]
        return {
            "items": all_items,
            "upcoming_ids": upcoming_ids,
            "new_release_ids": new_release_ids,
            "special_ids": special_ids,
        }

    @staticmethod
    def _parse_appdetails_payload(appid: str, raw_data: dict[str, Any]) -> dict[str, Any]:
        app_block = raw_data.get(str(appid))
        if not isinstance(app_block, dict) or not app_block.get("success"):
            return StoreRelease(appid=str(appid), title=f"App {appid}").to_dict()

        data = app_block.get("data") or {}
        title = _ascii_clean(str(data.get("name") or f"App {appid}"))
        is_free = bool(data.get("is_free", False))
        price_ov = data.get("price_overview")
        if is_free:
            price_eur = "Free"
            discount = 0
        elif isinstance(price_ov, dict):
            raw_fmt = str(price_ov.get("final_formatted") or "")
            price_eur = _ascii_clean(raw_fmt) if raw_fmt else _format_price_cents(price_ov.get("final"))
            discount = int(price_ov.get("discount_percent") or 0)
        else:
            price_eur = "TBA"
            discount = 0

        rel_date_info = data.get("release_date") or {}
        is_upcoming = bool(rel_date_info.get("coming_soon", False))
        release_date = _ascii_clean(str(rel_date_info.get("date") or ""))

        tags: list[str] = []
        for g in data.get("genres") or []:
            if isinstance(g, dict) and g.get("description"):
                tags.append(_ascii_clean(str(g["description"])))
        if not tags:
            for c in (data.get("categories") or [])[:3]:
                if isinstance(c, dict) and c.get("description"):
                    tags.append(_ascii_clean(str(c["description"])))

        trailer_url = ""
        trailer_hls = ""
        trailer_thumb = ""
        movies = data.get("movies") or []
        if isinstance(movies, list) and movies:
            first_movie = movies[0]
            if isinstance(first_movie, dict):
                webm = first_movie.get("webm") or {}
                mp4 = first_movie.get("mp4") or {}
                trailer_url = str(
                    webm.get("480")
                    or webm.get("max")
                    or mp4.get("480")
                    or mp4.get("max")
                    or first_movie.get("hls_h264")
                    or ""
                )
                trailer_hls = str(first_movie.get("hls_h264") or "")
                trailer_thumb = str(first_movie.get("thumbnail") or "")

        header_image = str(data.get("header_image") or "")
        short_desc = _strip_html(str(data.get("short_description") or ""), max_len=160)

        return StoreRelease(
            appid=str(appid),
            title=title,
            price_eur=price_eur,
            discount_percent=discount,
            release_date=release_date,
            is_upcoming=is_upcoming,
            header_image=header_image,
            trailer_url=trailer_url,
            trailer_hls_url=trailer_hls,
            trailer_thumbnail=trailer_thumb or header_image,
            tags=tags[:5],
            short_description=short_desc,
        ).to_dict()

    @staticmethod
    def parse_news_rss(xml_text: str, limit: int = 5) -> list[dict[str, Any]]:
        """Parse Steam News RSS XML into clean NewsItem dicts."""
        if not xml_text or not xml_text.strip():
            return []
        try:
            root = ET.fromstring(xml_text)
        except ET.ParseError:
            return []

        items: list[dict[str, Any]] = []
        for elem in root.findall(".//item"):
            title = _ascii_clean(elem.findtext("title") or "")
            link = (elem.findtext("link") or "").strip()
            pub = _ascii_clean(elem.findtext("pubDate") or "")
            desc = _strip_html(elem.findtext("description") or "", max_len=140)
            if not title:
                continue
            items.append(
                NewsItem(title=title, url=link, published=pub, summary=desc).to_dict()
            )
            if len(items) >= limit:
                break
        return items

    async def fetch_featured_categories(self, force_refresh: bool = False) -> dict[str, Any]:
        """Fetch Steam Store front-page categories with 6h SQLite cache & offline fallback."""
        cache_key = "featuredcategories:fr:english"
        now = self._time_fn()
        cached, is_fresh = self.cache.get(cache_key, ttl_seconds=self.ttl_seconds, now=now)
        if not force_refresh and is_fresh and isinstance(cached, dict):
            return {**cached, "from_cache": True, "offline": False}

        try:
            status, body = await self._fetch_text(FEATURED_URL)
            if status != 200:
                raise RuntimeError(f"HTTP {status}")
            raw_json = json.loads(body)
            if not isinstance(raw_json, dict):
                raise ValueError("Unexpected featuredcategories payload")
            parsed = self._parse_featured_payload(raw_json)
            self.cache.set(cache_key, parsed, now=now)
            return {**parsed, "from_cache": False, "offline": False}
        except Exception as exc:
            logger.debug("Steam featuredcategories offline/error fallback: %s", exc)
            if isinstance(cached, dict):
                return {**cached, "from_cache": True, "offline": True, "error": str(exc)}
            return {
                "items": [],
                "upcoming_ids": [],
                "new_release_ids": [],
                "special_ids": [],
                "from_cache": False,
                "offline": True,
                "error": str(exc),
            }

    async def fetch_app_details(
        self, appid: str | int, force_refresh: bool = False
    ) -> dict[str, Any]:
        """Fetch Steam Store ``appdetails`` (trailer URL, tags, price, release date)."""
        clean_id = str(appid).strip()
        if not clean_id.isdigit():
            return StoreRelease(appid=clean_id, title=f"App {clean_id}").to_dict()

        cache_key = f"appdetails:{clean_id}"
        now = self._time_fn()
        cached, is_fresh = self.cache.get(cache_key, ttl_seconds=self.ttl_seconds, now=now)
        if not force_refresh and is_fresh and isinstance(cached, dict):
            return {**cached, "from_cache": True, "offline": False}

        url = APPDETAILS_URL.format(appid=clean_id)
        try:
            status, body = await self._fetch_text(url)
            if status != 200:
                raise RuntimeError(f"HTTP {status}")
            raw_json = json.loads(body)
            if not isinstance(raw_json, dict):
                raise ValueError("Unexpected appdetails payload")
            parsed = self._parse_appdetails_payload(clean_id, raw_json)
            self.cache.set(cache_key, parsed, now=now)
            return {**parsed, "from_cache": False, "offline": False}
        except Exception as exc:
            logger.debug("Steam appdetails(%s) offline/error fallback: %s", clean_id, exc)
            if isinstance(cached, dict):
                return {**cached, "from_cache": True, "offline": True, "error": str(exc)}
            fallback = StoreRelease(appid=clean_id, title=f"App {clean_id}").to_dict()
            fallback["from_cache"] = False
            fallback["offline"] = True
            fallback["error"] = str(exc)
            return fallback

    async def fetch_app_news(
        self, appid: str | int, limit: int = 5, force_refresh: bool = False
    ) -> list[dict[str, Any]]:
        """Fetch and cache Steam News RSS items for ``appid``."""
        clean_id = str(appid).strip()
        if not clean_id.isdigit():
            return []

        cache_key = f"news_rss:{clean_id}"
        now = self._time_fn()
        cached, is_fresh = self.cache.get(cache_key, ttl_seconds=self.ttl_seconds, now=now)
        if not force_refresh and is_fresh and isinstance(cached, list):
            return cached[:limit]

        url = NEWS_RSS_URL.format(appid=clean_id)
        try:
            status, body = await self._fetch_text(url)
            if status != 200:
                raise RuntimeError(f"HTTP {status}")
            items = self.parse_news_rss(body, limit=max(limit, 5))
            self.cache.set(cache_key, items, now=now)
            return items[:limit]
        except Exception as exc:
            logger.debug("Steam news RSS(%s) offline/error fallback: %s", clean_id, exc)
            if isinstance(cached, list):
                return cached[:limit]
            return []

    async def fetch_wishlist_and_releases(
        self,
        wishlist_appids: list[str] | None = None,
        force_refresh: bool = False,
    ) -> tuple[list[dict[str, Any]], bool]:
        """Merge wishlist appdetails with featured upcoming/specials releases."""
        wishlist_set = {str(a).strip() for a in (wishlist_appids or []) if str(a).strip().isdigit()}
        featured = await self.fetch_featured_categories(force_refresh=force_refresh)
        offline = bool(featured.get("offline", False))

        merged: dict[str, dict[str, Any]] = {}
        for wid in wishlist_appids or []:
            clean_id = str(wid).strip()
            if not clean_id.isdigit():
                continue
            detail = await self.fetch_app_details(clean_id, force_refresh=force_refresh)
            detail["is_wishlisted"] = True
            merged[clean_id] = detail
            if detail.get("offline"):
                offline = True

        for item in featured.get("items") or []:
            aid = str(item.get("appid") or "")
            if not aid:
                continue
            if aid in merged:
                if not merged[aid].get("discount_percent") and item.get("discount_percent"):
                    merged[aid]["discount_percent"] = item["discount_percent"]
                if item.get("is_new_release"):
                    merged[aid]["is_new_release"] = True
            else:
                copy_item = dict(item)
                copy_item["is_wishlisted"] = aid in wishlist_set
                merged[aid] = copy_item

        ordered = sorted(
            merged.values(),
            key=lambda x: (
                0 if x.get("is_wishlisted") else (
                    1 if x.get("is_new_release") else (2 if x.get("is_upcoming") else 3)
                ),
                -int(x.get("discount_percent") or 0),
                str(x.get("title") or "").lower(),
            ),
        )
        return ordered, offline
