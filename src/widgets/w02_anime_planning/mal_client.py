"""Async MyAnimeList API v2 client with PKCE OAuth2 token storage in SecretsVault."""
from __future__ import annotations

import logging
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote, urlencode

import aiohttp

from core.daemon.secrets_vault import SecretsVault

logger = logging.getLogger(__name__)

MAL_VAULT_SERVICE = "mal"
MAL_API_BASE = "https://api.myanimelist.net/v2"
MAL_AUTH_BASE = "https://myanimelist.net/v1/oauth2"
DEFAULT_REDIRECT_URI = "http://127.0.0.1:43821/mal/callback"


def generate_pkce_pair(length: int = 64) -> tuple[str, str]:
    """Generate a PKCE (code_verifier, code_challenge) pair using MAL's plain method."""
    clamped = max(43, min(128, length))
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~"
    verifier = "".join(secrets.choice(alphabet) for _ in range(clamped))
    return verifier, verifier


def build_authorization_url(
    client_id: str,
    code_challenge: str,
    redirect_uri: str = DEFAULT_REDIRECT_URI,
    state: str | None = None,
) -> str:
    """Build the MyAnimeList OAuth2 PKCE authorization URL."""
    params = {
        "response_type": "code",
        "client_id": client_id,
        "code_challenge": code_challenge,
        "code_challenge_method": "plain",
        "redirect_uri": redirect_uri,
        "state": state or secrets.token_urlsafe(16),
    }
    return f"{MAL_AUTH_BASE}/authorize?{urlencode(params)}"


@dataclass
class MalAnimeEntry:
    """Normalized anime entry returned by MAL API v2 ``/users/@me/animelist``."""

    mal_id: int
    title: str
    title_en: str = ""
    main_picture_url: str = ""
    airing_status: str = ""
    list_status: str = "watching"
    num_episodes_watched: int = 0
    num_episodes: int = 0
    user_score: int = 0
    mean_score: float = 0.0
    broadcast_day: str = ""
    broadcast_time: str = ""
    studios: list[str] = field(default_factory=list)
    synopsis: str = ""
    start_season: str = ""
    updated_at: str = ""

    @classmethod
    def from_api_item(cls, item: dict[str, Any]) -> "MalAnimeEntry":
        node = item.get("node") if isinstance(item.get("node"), dict) else item
        list_status = item.get("list_status") or {}
        if not isinstance(list_status, dict):
            list_status = {}

        pic = node.get("main_picture") or {}
        pic_url = ""
        if isinstance(pic, dict):
            pic_url = str(pic.get("large") or pic.get("medium") or "")

        broadcast = node.get("broadcast") or {}
        b_day = ""
        b_time = ""
        if isinstance(broadcast, dict):
            b_day = str(broadcast.get("day_of_the_week") or "").lower()
            b_time = str(broadcast.get("start_time") or "")

        studios_raw = node.get("studios") or []
        studios = [
            str(s.get("name", ""))
            for s in studios_raw
            if isinstance(s, dict) and s.get("name")
        ]

        season_info = node.get("start_season") or {}
        start_season = ""
        if isinstance(season_info, dict) and season_info.get("season"):
            start_season = f"{season_info.get('season', '')} {season_info.get('year', '')}".strip()

        mean_val = node.get("mean")
        try:
            mean_score = float(mean_val) if mean_val is not None else 0.0
        except (TypeError, ValueError):
            mean_score = 0.0

        alt_titles = node.get("alternative_titles") or {}
        title_en = str(alt_titles.get("en") or "").strip() if isinstance(alt_titles, dict) else ""

        return cls(
            mal_id=int(node.get("id", 0)),
            title=str(node.get("title") or ""),
            title_en=title_en,
            main_picture_url=pic_url,
            airing_status=str(node.get("status") or "").lower().strip(),
            list_status=str(list_status.get("status") or "watching"),
            num_episodes_watched=int(list_status.get("num_episodes_watched") or 0),
            num_episodes=int(node.get("num_episodes") or 0),
            user_score=int(list_status.get("score") or 0),
            mean_score=mean_score,
            broadcast_day=b_day,
            broadcast_time=b_time,
            studios=studios,
            synopsis=str(node.get("synopsis") or ""),
            start_season=start_season,
            updated_at=str(list_status.get("updated_at") or ""),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "mal_id": self.mal_id,
            "title": self.title,
            "title_en": self.title_en,
            "main_picture_url": self.main_picture_url,
            "airing_status": self.airing_status,
            "list_status": self.list_status,
            "num_episodes_watched": self.num_episodes_watched,
            "num_episodes": self.num_episodes,
            "user_score": self.user_score,
            "mean_score": self.mean_score,
            "broadcast_day": self.broadcast_day,
            "broadcast_time": self.broadcast_time,
            "studios": list(self.studios),
            "synopsis": self.synopsis,
            "start_season": self.start_season,
            "updated_at": self.updated_at,
        }


class MalClient:
    """Async MyAnimeList API v2 client backed by SecretsVault (KWallet)."""

    def __init__(
        self,
        secrets_vault: SecretsVault,
        session: aiohttp.ClientSession | None = None,
        api_base: str = MAL_API_BASE,
        token_url: str = f"{MAL_AUTH_BASE}/token",
        vault_service: str = MAL_VAULT_SERVICE,
        config: dict[str, Any] | None = None,
        config_getter: Callable[[], dict[str, Any]] | None = None,
    ) -> None:
        self._vault = secrets_vault
        self._session = session
        self._owns_session = session is None
        self.api_base = api_base.rstrip("/")
        self.token_url = token_url
        self.vault_service = vault_service
        self._config_getter = config_getter or (lambda: config or {})
        self.status: str = "SETUP_REQUIRED"
        self.last_error: str = ""
        self.read_only: bool = False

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

    async def save_tokens(
        self,
        access_token: str,
        refresh_token: str = "",
        client_id: str = "",
        expires_in: int = 0,
    ) -> None:
        """Persist OAuth2 PKCE tokens strictly inside SecretsVault."""
        await self._vault.set_secret(self.vault_service, "access_token", access_token.strip())
        if refresh_token:
            await self._vault.set_secret(self.vault_service, "refresh_token", refresh_token.strip())
        if client_id:
            await self._vault.set_secret(self.vault_service, "client_id", client_id.strip())
        if expires_in > 0:
            exp_ts = str(int(time.time()) + int(expires_in))
            await self._vault.set_secret(self.vault_service, "expires_at", exp_ts)
        self.status = "READY" if access_token.strip() else "SETUP_REQUIRED"
        self.last_error = ""

    async def clear_tokens(self) -> None:
        for key in ("access_token", "refresh_token", "expires_at"):
            await self._vault.delete_secret(self.vault_service, key)
        self.status = "SETUP_REQUIRED"

    async def _get_access_token(self) -> str | None:
        token = await self._vault.get_secret(self.vault_service, "access_token")
        if token and token.strip():
            return token.strip()
        return None

    async def _get_client_id_and_username(self) -> tuple[str | None, str | None]:
        cfg = self._config_getter()
        mal_cfg = cfg.get("mal") if isinstance(cfg, dict) else None
        if not isinstance(mal_cfg, dict):
            mal_cfg = {}

        vault_cid = await self._vault.get_secret(self.vault_service, "client_id")
        cfg_cid = mal_cfg.get("client_id")
        client_id = (vault_cid or (str(cfg_cid) if cfg_cid else "")).strip() or None

        vault_user = await self._vault.get_secret(self.vault_service, "username")
        cfg_user = mal_cfg.get("username")
        username = (vault_user or (str(cfg_user) if cfg_user else "")).strip() or None
        return client_id, username

    async def is_configured(self) -> bool:
        if (await self._get_access_token()) is not None:
            return True
        client_id, username = await self._get_client_id_and_username()
        return bool(client_id and username)

    async def exchange_code(
        self,
        code: str,
        code_verifier: str,
        client_id: str,
        redirect_uri: str = DEFAULT_REDIRECT_URI,
    ) -> bool:
        """Exchange an OAuth2 PKCE authorization code for tokens."""
        session = await self._get_session()
        payload = {
            "client_id": client_id,
            "code": code,
            "code_verifier": code_verifier,
            "grant_type": "authorization_code",
            "redirect_uri": redirect_uri,
        }
        try:
            async with session.post(self.token_url, data=payload) as resp:
                if resp.status >= 400:
                    self.status = "AUTH_ERROR"
                    self.last_error = f"MAL token exchange failed (HTTP {resp.status})"
                    return False
                data = await resp.json()
        except Exception as exc:
            self.status = "ERROR"
            self.last_error = str(exc)
            return False

        access = str(data.get("access_token") or "")
        refresh = str(data.get("refresh_token") or "")
        expires_in = int(data.get("expires_in") or 0)
        if not access:
            self.status = "AUTH_ERROR"
            self.last_error = "Missing access_token in MAL response"
            return False
        await self.save_tokens(access, refresh, client_id=client_id, expires_in=expires_in)
        return True

    async def refresh_tokens(self) -> bool:
        """Refresh the MAL access token using the stored refresh_token."""
        refresh_token = await self._vault.get_secret(self.vault_service, "refresh_token")
        client_id = await self._vault.get_secret(self.vault_service, "client_id")
        if not refresh_token or not client_id:
            return False

        session = await self._get_session()
        payload = {
            "client_id": client_id,
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
        }
        try:
            async with session.post(self.token_url, data=payload) as resp:
                if resp.status >= 400:
                    return False
                data = await resp.json()
        except Exception:
            logger.exception("MAL token refresh request failed")
            return False

        access = str(data.get("access_token") or "")
        new_refresh = str(data.get("refresh_token") or refresh_token)
        expires_in = int(data.get("expires_in") or 0)
        if not access:
            return False
        await self.save_tokens(access, new_refresh, client_id=client_id, expires_in=expires_in)
        return True

    async def fetch_animelist(
        self,
        statuses: tuple[str, ...] = ("watching", "plan_to_watch"),
        limit: int = 500,
    ) -> list[MalAnimeEntry]:
        """Fetch user's MAL watching and plan_to_watch entries."""
        fields = "status,alternative_titles,list_status,num_episodes,broadcast,main_picture,synopsis,mean,studios,start_season"
        token = await self._get_access_token()
        if not token:
            client_id, username = await self._get_client_id_and_username()
            if client_id and username:
                return await self._fetch_public_animelist(
                    client_id=client_id,
                    username=username,
                    statuses=statuses,
                    limit=min(int(limit), 100),
                    fields=fields,
                )
            if client_id and not username:
                self.read_only = True
                self.status = "USERNAME_REQUIRED"
                self.last_error = "Set your MAL username in Settings -> Accounts -> MyAnimeList"
                return []
            self.read_only = False
            self.status = "SETUP_REQUIRED"
            self.last_error = "MyAnimeList OAuth2 token not configured in KWallet."
            return []

        self.read_only = False
        params: dict[str, str] = {
            "limit": str(limit),
            "fields": fields,
        }
        if statuses:
            params["status"] = ",".join(statuses)

        entries, http_status = await self._fetch_list_url(
            f"{self.api_base}/users/@me/animelist",
            headers={"Authorization": f"Bearer {token}"},
            params=params,
        )
        if http_status == 401 and await self.refresh_tokens():
            token = await self._get_access_token()
            if token:
                entries, http_status = await self._fetch_list_url(
                    f"{self.api_base}/users/@me/animelist",
                    headers={"Authorization": f"Bearer {token}"},
                    params=params,
                )

        # Some MAL API deployments reject comma-separated status values with HTTP 400;
        # fall back to querying each status separately if needed.
        if http_status == 400 and len(statuses) > 1:
            combined: list[MalAnimeEntry] = []
            for single_status in statuses:
                single_params = {"status": single_status, "limit": str(limit), "fields": fields}
                part, part_status = await self._fetch_list_url(
                    f"{self.api_base}/users/@me/animelist",
                    headers={"Authorization": f"Bearer {token or ''}"},
                    params=single_params,
                )
                if part_status < 400:
                    combined.extend(part)
            entries = combined
            http_status = 200

        if http_status == 401:
            self.status = "SETUP_REQUIRED"
            self.last_error = "MyAnimeList OAuth2 token expired or unauthorized."
            return []
        if http_status >= 400 or http_status == 0:
            self.status = "ERROR"
            return entries

        self.status = "READY"
        self.last_error = ""
        return entries

    async def _fetch_public_animelist(
        self,
        *,
        client_id: str,
        username: str,
        statuses: tuple[str, ...],
        limit: int,
        fields: str,
    ) -> list[MalAnimeEntry]:
        """Fetch a user's public MAL animelist using X-MAL-CLIENT-ID only (read-only)."""
        self.read_only = True
        url = f"{self.api_base}/users/{quote(username, safe='')}/animelist"
        headers = {"X-MAL-CLIENT-ID": client_id}
        query_statuses: tuple[str | None, ...] = statuses if statuses else (None,)

        combined: list[MalAnimeEntry] = []
        seen_ids: set[int] = set()
        last_status = 200

        for single_status in query_statuses:
            params: dict[str, str] = {
                "limit": str(max(1, limit)),
                "fields": fields,
            }
            if single_status:
                params["status"] = single_status
            part, http_status = await self._fetch_list_url(url, headers=headers, params=params)
            last_status = http_status
            if http_status >= 400 or http_status == 0:
                if http_status == 404:
                    self.status = "ERROR"
                    self.last_error = f"MAL user '{username}' not found (HTTP 404)."
                elif http_status == 403:
                    self.status = "ERROR"
                    self.last_error = "MAL watchlist is private or Client ID rejected (HTTP 403)."
                elif http_status == 401:
                    self.status = "AUTH_ERROR"
                    self.last_error = "Invalid MAL Client ID (HTTP 401)."
                else:
                    self.status = "ERROR"
                return []
            for entry in part:
                if entry.mal_id not in seen_ids:
                    seen_ids.add(entry.mal_id)
                    combined.append(entry)

        if last_status >= 400 or last_status == 0:
            self.status = "ERROR"
            return []

        self.status = "READY"
        self.last_error = ""
        return combined

    async def _fetch_list_url(
        self,
        url: str,
        headers: dict[str, str],
        params: dict[str, str] | None = None,
    ) -> tuple[list[MalAnimeEntry], int]:
        session = await self._get_session()
        entries: list[MalAnimeEntry] = []
        next_url: str | None = url
        next_params: dict[str, str] | None = params
        last_status = 200

        while next_url:
            try:
                async with session.get(next_url, headers=headers, params=next_params) as resp:
                    last_status = resp.status
                    if resp.status >= 400:
                        self.last_error = f"MAL API returned HTTP {resp.status}"
                        return entries, resp.status
                    payload = await resp.json()
            except Exception as exc:
                self.last_error = str(exc)
                logger.warning("MAL fetch failed: %s", exc)
                return entries, 0

            data_list = payload.get("data") or []
            if isinstance(data_list, list):
                for raw in data_list:
                    if isinstance(raw, dict):
                        entry = MalAnimeEntry.from_api_item(raw)
                        if entry.mal_id > 0:
                            entries.append(entry)

            paging = payload.get("paging") or {}
            next_url = paging.get("next") if isinstance(paging, dict) else None
            next_params = None

        return entries, last_status

    async def increment_episode(
        self,
        mal_id: int,
        current_watched: int,
        current_status: str = "watching",
        total_episodes: int = 0,
    ) -> dict[str, Any]:
        """Increment watched episode count via PATCH /anime/{mal_id}/my_list_status."""
        next_ep = max(1, int(current_watched) + 1)
        if total_episodes > 0:
            next_ep = min(next_ep, int(total_episodes))

        new_status = current_status
        if current_status == "plan_to_watch":
            new_status = "watching"
        if total_episodes > 0 and next_ep >= total_episodes:
            new_status = "completed"

        token = await self._get_access_token()
        if not token:
            client_id, username = await self._get_client_id_and_username()
            if client_id and username:
                self.read_only = True
                return {
                    "ok": True,
                    "read_only": True,
                    "synced": False,
                    "mal_id": mal_id,
                    "num_episodes_watched": next_ep,
                    "status": new_status,
                    "message": (
                        "Updated locally (read-only Client-ID mode). "
                        "An OAuth2 access token is needed to sync +1 back to MAL."
                    ),
                }
            if client_id and not username:
                self.status = "USERNAME_REQUIRED"
                return {
                    "ok": False,
                    "status": "USERNAME_REQUIRED",
                    "error": "Set your MAL username in Settings -> Accounts -> MyAnimeList",
                }
            self.status = "SETUP_REQUIRED"
            return {
                "ok": False,
                "status": "SETUP_REQUIRED",
                "error": "MyAnimeList OAuth2 token not configured.",
            }

        session = await self._get_session()
        endpoint = f"{self.api_base}/anime/{int(mal_id)}/my_list_status"
        headers = {"Authorization": f"Bearer {token}"}
        form = {
            "status": new_status,
            "num_watched_episodes": str(next_ep),
        }

        try:
            async with session.patch(endpoint, headers=headers, data=form) as resp:
                if resp.status == 401 and await self.refresh_tokens():
                    refreshed = await self._get_access_token()
                    if refreshed:
                        async with session.patch(
                            endpoint,
                            headers={"Authorization": f"Bearer {refreshed}"},
                            data=form,
                        ) as retry_resp:
                            return await self._parse_patch_response(
                                retry_resp, mal_id, next_ep, new_status
                            )
                return await self._parse_patch_response(resp, mal_id, next_ep, new_status)
        except Exception as exc:
            self.last_error = str(exc)
            logger.warning("MAL PATCH failed for mal_id=%s: %s", mal_id, exc)
            return {"ok": False, "mal_id": mal_id, "error": str(exc)}

    @staticmethod
    async def _parse_patch_response(
        resp: aiohttp.ClientResponse,
        mal_id: int,
        next_ep: int,
        new_status: str,
    ) -> dict[str, Any]:
        if resp.status >= 400:
            return {
                "ok": False,
                "mal_id": mal_id,
                "http_status": resp.status,
                "error": f"MAL PATCH failed (HTTP {resp.status})",
            }
        try:
            body = await resp.json()
        except Exception:
            body = {}
        return {
            "ok": True,
            "mal_id": mal_id,
            "num_episodes_watched": int(body.get("num_episodes_watched", next_ep)),
            "status": str(body.get("status", new_status)),
        }
