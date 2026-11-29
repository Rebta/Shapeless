"""Async AniList GraphQL batch client resolving idMal_in to airing timestamps & metadata."""
from __future__ import annotations

import html
import logging
import re
from dataclasses import dataclass, field
from typing import Any

import aiohttp

logger = logging.getLogger(__name__)

ANILIST_GRAPHQL_URL = "https://graphql.anilist.co"

_HTML_TAG_RE = re.compile(r"<[^>]+>")

ANILIST_MAL_BATCH_QUERY = """
query ($malIds: [Int], $page: Int, $perPage: Int) {
  Page(page: $page, perPage: $perPage) {
    media(idMal_in: $malIds, type: ANIME) {
      id
      idMal
      status
      season
      seasonYear
      episodes
      averageScore
      description(asHtml: false)
      title {
        romaji
        english
        native
      }
      synonyms
      coverImage {
        extraLarge
        large
        medium
      }
      bannerImage
      trailer {
        id
        site
        thumbnail
      }
      studios(isMain: true) {
        nodes {
          name
        }
      }
      nextAiringEpisode {
        airingAt
        timeUntilAiring
        episode
      }
      airingSchedule(notYetAired: false, perPage: 25) {
        nodes {
          airingAt
          episode
        }
      }
    }
  }
}
"""


def clean_synopsis(raw: str | None) -> str:
    """Strip HTML tags/entities and collapse whitespace into clean plain text."""
    if not raw:
        return ""
    text = _HTML_TAG_RE.sub(" ", html.unescape(raw))
    text = re.sub(r"\s+", " ", text).strip()
    return text


@dataclass
class AniListMediaInfo:
    """Airing and metadata details resolved from AniList GraphQL via ``idMal``."""

    anilist_id: int
    mal_id: int
    status: str = ""
    season: str = ""
    season_year: int = 0
    title_romaji: str = ""
    title_english: str = ""
    episodes: int = 0
    average_score: float = 0.0
    synopsis: str = ""
    cover_image_url: str = ""
    banner_image_url: str = ""
    trailer_thumbnail_url: str = ""
    studio: str = ""
    next_airing_episode: int = 0
    next_airing_at: int = 0
    time_until_airing: int = 0
    last_airing_episode: int = 0
    last_airing_at: int = 0
    synonyms: list[str] = field(default_factory=list)

    @classmethod
    def from_graphql_media(cls, media: dict[str, Any]) -> "AniListMediaInfo":
        title_obj = media.get("title") or {}
        if not isinstance(title_obj, dict):
            title_obj = {}

        cover_obj = media.get("coverImage") or {}
        cover_url = ""
        if isinstance(cover_obj, dict):
            cover_url = str(
                cover_obj.get("extraLarge")
                or cover_obj.get("large")
                or cover_obj.get("medium")
                or ""
            )

        trailer_obj = media.get("trailer") or {}
        trailer_thumb = ""
        if isinstance(trailer_obj, dict):
            trailer_thumb = str(trailer_obj.get("thumbnail") or "")

        studios_obj = media.get("studios") or {}
        studio_name = ""
        if isinstance(studios_obj, dict):
            nodes = studios_obj.get("nodes") or []
            if isinstance(nodes, list) and nodes and isinstance(nodes[0], dict):
                studio_name = str(nodes[0].get("name") or "")

        next_ep_obj = media.get("nextAiringEpisode") or {}
        next_ep = 0
        airing_at = 0
        until_airing = 0
        if isinstance(next_ep_obj, dict) and next_ep_obj:
            next_ep = int(next_ep_obj.get("episode") or 0)
            airing_at = int(next_ep_obj.get("airingAt") or 0)
            until_airing = int(next_ep_obj.get("timeUntilAiring") or 0)

        last_ep = 0
        last_at = 0
        sched_obj = media.get("airingSchedule") or {}
        if isinstance(sched_obj, dict):
            nodes = sched_obj.get("nodes") or []
            if isinstance(nodes, list):
                for node in nodes:
                    if not isinstance(node, dict):
                        continue
                    node_at = int(node.get("airingAt") or 0)
                    node_ep = int(node.get("episode") or 0)
                    if node_at > last_at:
                        last_at = node_at
                        last_ep = node_ep

        raw_syns = media.get("synonyms") or []
        synonyms = [str(s).strip() for s in raw_syns if isinstance(s, str) and s.strip()]

        avg_raw = media.get("averageScore")
        avg_score = 0.0
        if avg_raw is not None:
            try:
                val = float(avg_raw)
                avg_score = round(val / 10.0, 1) if val > 10.0 else round(val, 1)
            except (TypeError, ValueError):
                avg_score = 0.0

        return cls(
            anilist_id=int(media.get("id") or 0),
            mal_id=int(media.get("idMal") or 0),
            status=str(media.get("status") or "").upper().strip(),
            season=str(media.get("season") or "").upper().strip(),
            season_year=int(media.get("seasonYear") or 0),
            title_romaji=str(title_obj.get("romaji") or ""),
            title_english=str(title_obj.get("english") or ""),
            episodes=int(media.get("episodes") or 0),
            average_score=avg_score,
            synopsis=clean_synopsis(media.get("description")),
            cover_image_url=cover_url,
            banner_image_url=str(media.get("bannerImage") or ""),
            trailer_thumbnail_url=trailer_thumb,
            studio=studio_name,
            next_airing_episode=next_ep,
            next_airing_at=airing_at,
            time_until_airing=until_airing,
            last_airing_episode=last_ep,
            last_airing_at=last_at,
            synonyms=synonyms,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "anilist_id": self.anilist_id,
            "mal_id": self.mal_id,
            "title_romaji": self.title_romaji,
            "title_english": self.title_english,
            "episodes": self.episodes,
            "average_score": self.average_score,
            "synopsis": self.synopsis,
            "cover_image_url": self.cover_image_url,
            "banner_image_url": self.banner_image_url,
            "trailer_thumbnail_url": self.trailer_thumbnail_url,
            "studio": self.studio,
            "next_airing_episode": self.next_airing_episode,
            "next_airing_at": self.next_airing_at,
            "time_until_airing": self.time_until_airing,
        }


class AniListClient:
    """Public AniList GraphQL client requiring zero authentication."""

    def __init__(
        self,
        session: aiohttp.ClientSession | None = None,
        endpoint: str = ANILIST_GRAPHQL_URL,
        chunk_size: int = 50,
    ) -> None:
        self._session = session
        self._owns_session = session is None
        self.endpoint = endpoint
        self.chunk_size = max(1, int(chunk_size))
        self.last_error: str = ""

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            timeout = aiohttp.ClientTimeout(total=15.0)
            self._session = aiohttp.ClientSession(timeout=timeout)
            self._owns_session = True
        return self._session

    async def close(self) -> None:
        if self._owns_session and self._session is not None and not self._session.closed:
            await self._session.close()
            self._session = None

    async def fetch_by_mal_ids(self, mal_ids: list[int]) -> dict[int, AniListMediaInfo]:
        """Batch-resolve MAL IDs via AniList ``idMal_in`` GraphQL query."""
        unique_ids = sorted({int(mid) for mid in mal_ids if int(mid) > 0})
        if not unique_ids:
            return {}

        results: dict[int, AniListMediaInfo] = {}
        session = await self._get_session()

        for offset in range(0, len(unique_ids), self.chunk_size):
            batch = unique_ids[offset : offset + self.chunk_size]
            payload = {
                "query": ANILIST_MAL_BATCH_QUERY,
                "variables": {
                    "malIds": batch,
                    "page": 1,
                    "perPage": len(batch),
                },
            }
            try:
                async with session.post(
                    self.endpoint,
                    json=payload,
                    headers={"Content-Type": "application/json", "Accept": "application/json"},
                ) as resp:
                    if resp.status >= 400:
                        self.last_error = f"AniList GraphQL returned HTTP {resp.status}"
                        logger.warning("%s", self.last_error)
                        continue
                    body = await resp.json()
            except Exception as exc:
                self.last_error = str(exc)
                logger.warning("AniList GraphQL request failed: %s", exc)
                continue

            data = body.get("data") or {}
            page = data.get("Page") or {}
            media_list = page.get("media") or []
            if not isinstance(media_list, list):
                continue

            for raw_media in media_list:
                if not isinstance(raw_media, dict):
                    continue
                info = AniListMediaInfo.from_graphql_media(raw_media)
                if info.mal_id > 0:
                    results[info.mal_id] = info

        return results
