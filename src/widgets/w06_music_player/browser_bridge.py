"""Localhost WebSocket bridge connecting Widget 06 (Music Player) to the YouTube browser extension."""
from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from typing import Any

from aiohttp import WSMsgType, web

logger = logging.getLogger(__name__)

DEFAULT_BRIDGE_HOST = "127.0.0.1"
DEFAULT_BRIDGE_PORT = 43825


@dataclass
class BrowserMediaState:
    """State reported by a connected YouTube / YouTube Music browser tab."""

    tab_id: int
    site: str = "youtube"  # "youtube_music" | "youtube"
    url: str = ""
    video_id: str = ""
    title: str = ""
    artist: str = ""
    art_url: str = ""
    is_playing: bool = False
    volume: float = 1.0
    muted: bool = False
    liked: bool | None = None
    shuffle: bool | None = None
    loop_status: str | None = None  # "None" | "Playlist" | "Track"
    updated_at: float = field(default_factory=time.monotonic)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


BrowserStateCallback = Callable[[BrowserMediaState | None], Awaitable[None] | None]
GmailStateCallback = Callable[[dict[str, Any]], Awaitable[None] | None]


def _normalize_loop_status(raw: Any) -> str | None:
    if raw is None:
        return None
    s = str(raw).strip().lower()
    if s in ("none", "off", ""):
        return "None"
    if s in ("playlist", "all"):
        return "Playlist"
    if s in ("track", "one", "single"):
        return "Track"
    return None


def _is_allowed_origin(origin: str) -> bool:
    clean = (origin or "").strip().lower()
    if not clean:
        return True
    return clean.startswith(
        (
            "chrome-extension://",
            "moz-extension://",
            "extension://",
            "http://127.0.0.1",
            "http://localhost",
        )
    )


class BrowserBridgeServer:
    """Async localhost WebSocket server bridging the Chrome/Helium YouTube companion extension."""

    def __init__(
        self,
        host: str = DEFAULT_BRIDGE_HOST,
        port: int = DEFAULT_BRIDGE_PORT,
        on_state_changed: BrowserStateCallback | None = None,
        on_gmail_state_changed: GmailStateCallback | None = None,
    ) -> None:
        self._host = host
        self._port = int(port)
        self._bound_port: int = 0
        self._on_state_changed = on_state_changed
        self._on_gmail_state_changed = on_gmail_state_changed

        self._runner: web.AppRunner | None = None
        self._site: web.TCPSite | None = None
        self._clients: set[web.WebSocketResponse] = set()
        self._client_tabs: dict[web.WebSocketResponse, set[int]] = {}
        self._tabs: dict[int, BrowserMediaState] = {}
        self._tab_owners: dict[int, web.WebSocketResponse] = {}
        self._gmail_state: dict[str, Any] | None = None
        self._running: bool = False

    @property
    def gmail_state(self) -> dict[str, Any] | None:
        return dict(self._gmail_state) if self._gmail_state is not None else None

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def bound_port(self) -> int:
        return self._bound_port

    @property
    def client_count(self) -> int:
        return len(self._clients)

    @property
    def has_connected_tab(self) -> bool:
        return len(self._tabs) > 0 and len(self._clients) > 0

    def get_active_tab(self, preferred_video_id: str = "") -> BrowserMediaState | None:
        """Select the most relevant connected YouTube / YouTube Music tab."""
        if not self._tabs:
            return None

        vid = (preferred_video_id or "").strip()
        candidates = list(self._tabs.values())

        def _rank(st: BrowserMediaState) -> tuple[int, int, int, float]:
            vid_match = 1 if (vid and st.video_id == vid) else 0
            playing = 1 if st.is_playing else 0
            ytm = 1 if st.site == "youtube_music" else 0
            return (vid_match, playing, ytm, st.updated_at)

        return max(candidates, key=_rank)

    async def start(self) -> bool:
        if self._running:
            return True

        app = web.Application()
        app.router.add_get("/health", self._handle_health)
        app.router.add_get("/ws", self._handle_ws)

        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        try:
            site = web.TCPSite(runner, self._host, self._port)
            await site.start()
        except OSError as exc:
            logger.warning(
                "Browser bridge could not bind %s:%d (%s); continuing without extension bridge",
                self._host,
                self._port,
                exc,
            )
            await runner.cleanup()
            return False

        port = self._port
        if runner.addresses:
            port = int(runner.addresses[0][1])
        elif site._server is not None and getattr(site._server, "sockets", None):
            port = int(site._server.sockets[0].getsockname()[1])

        self._runner = runner
        self._site = site
        self._bound_port = port
        self._running = True
        logger.info("YouTube browser bridge listening on ws://%s:%d/ws", self._host, port)
        return True

    async def stop(self) -> None:
        self._running = False
        for ws in list(self._clients):
            try:
                await ws.close()
            except Exception:
                pass
        self._clients.clear()
        self._client_tabs.clear()
        self._tabs.clear()
        self._tab_owners.clear()

        if self._runner is not None:
            try:
                await self._runner.cleanup()
            except Exception:
                pass
            self._runner = None
            self._site = None
        self._bound_port = 0

    async def _handle_health(self, request: web.Request) -> web.Response:
        origin = request.headers.get("Origin", "")
        headers: dict[str, str] = {}
        if origin and _is_allowed_origin(origin):
            headers["Access-Control-Allow-Origin"] = origin
        active = self.get_active_tab()
        gmail = self._gmail_state
        return web.json_response(
            {
                "ok": True,
                "service": "smart-widgets-music-bridge",
                "clients": len(self._clients),
                "tabs": len(self._tabs),
                "active_tab": active.to_dict() if active else None,
                "gmail_signed_in": bool(gmail and gmail.get("signedIn")),
                "gmail_unread": int(gmail.get("unreadCount", 0)) if gmail else 0,
            },
            headers=headers,
        )

    async def _handle_ws(self, request: web.Request) -> web.StreamResponse:
        origin = request.headers.get("Origin", "")
        if not _is_allowed_origin(origin):
            return web.Response(status=403, text="Forbidden origin")

        ws = web.WebSocketResponse(heartbeat=25.0)
        await ws.prepare(request)

        self._clients.add(ws)
        self._client_tabs[ws] = set()
        logger.info("YouTube companion extension connected (%d active client(s))", len(self._clients))

        try:
            await ws.send_json({"type": "hello", "service": "smart-widgets-music-bridge"})
            async for msg in ws:
                if msg.type == WSMsgType.TEXT:
                    await self._handle_message(ws, msg.data)
                elif msg.type in (WSMsgType.ERROR, WSMsgType.CLOSE):
                    break
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.debug("Browser bridge WebSocket loop ended", exc_info=True)
        finally:
            self._clients.discard(ws)
            owned_tabs = self._client_tabs.pop(ws, set())
            removed_any = False
            for tid in owned_tabs:
                if self._tab_owners.get(tid) is ws:
                    self._tab_owners.pop(tid, None)
                    self._tabs.pop(tid, None)
                    removed_any = True
            if removed_any:
                await self._emit_state()
            logger.info("YouTube companion extension disconnected (%d active client(s))", len(self._clients))

        return ws

    async def _handle_message(self, ws: web.WebSocketResponse, raw: str) -> None:
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return
        if not isinstance(data, dict):
            return

        msg_type = str(data.get("type") or "").strip().lower()
        if msg_type == "ping":
            await ws.send_json({"type": "pong", "ts": time.time()})
            return

        if msg_type == "tab_closed":
            try:
                tid = int(data.get("tabId", 0))
            except (TypeError, ValueError):
                return
            if tid in self._tabs:
                self._tabs.pop(tid, None)
                self._tab_owners.pop(tid, None)
                self._client_tabs.get(ws, set()).discard(tid)
                await self._emit_state()
            return

        if msg_type == "state":
            try:
                tid = int(data.get("tabId", 0))
            except (TypeError, ValueError):
                tid = 0
            if tid <= 0:
                return

            vol_raw = data.get("volume", 1.0)
            try:
                vol = max(0.0, min(1.0, float(vol_raw)))
            except (TypeError, ValueError):
                vol = 1.0

            liked_raw = data.get("liked")
            liked = bool(liked_raw) if isinstance(liked_raw, bool) else None

            shuffle_raw = data.get("shuffle")
            shuffle = bool(shuffle_raw) if isinstance(shuffle_raw, bool) else None

            loop_status = _normalize_loop_status(data.get("loopStatus"))

            state = BrowserMediaState(
                tab_id=tid,
                site="youtube_music" if str(data.get("site")) == "youtube_music" else "youtube",
                url=str(data.get("url") or ""),
                video_id=str(data.get("videoId") or ""),
                title=str(data.get("title") or ""),
                artist=str(data.get("artist") or ""),
                art_url=str(data.get("artUrl") or ""),
                is_playing=bool(data.get("isPlaying", False)),
                volume=vol,
                muted=bool(data.get("muted", False)),
                liked=liked,
                shuffle=shuffle,
                loop_status=loop_status,
                updated_at=time.monotonic(),
            )
            self._tabs[tid] = state
            self._tab_owners[tid] = ws
            self._client_tabs.setdefault(ws, set()).add(tid)
            await self._emit_state()
            return

        if msg_type == "gmail_state":
            raw_msgs = data.get("messages")
            cleaned_msgs: list[dict[str, Any]] = []
            if isinstance(raw_msgs, list):
                for item in raw_msgs[:50]:
                    if not isinstance(item, dict):
                        continue
                    try:
                        rec_ts = float(item.get("receivedAt", 0) or 0)
                    except (TypeError, ValueError):
                        rec_ts = time.time()
                    raw_imgs = item.get("imageUrls")
                    img_urls: list[str] = []
                    if isinstance(raw_imgs, list):
                        for u in raw_imgs[:12]:
                            us = str(u or "").strip()
                            if us.startswith(("https://", "http://", "data:image/")) and us not in img_urls:
                                img_urls.append(us)
                    cleaned_msgs.append(
                        {
                            "uid": str(item.get("uid") or "").strip(),
                            "sender": str(item.get("sender") or "Unknown Sender").strip(),
                            "senderEmail": str(item.get("senderEmail") or "").strip(),
                            "subject": str(item.get("subject") or "(No Subject)").strip(),
                            "preview": str(item.get("preview") or "").strip(),
                            "body": str(item.get("body") or item.get("preview") or "").strip(),
                            "receivedAt": rec_ts if rec_ts > 0 else time.time(),
                            "unread": bool(item.get("unread", True)),
                            "urgent": bool(item.get("urgent", False)),
                            "url": str(item.get("url") or "https://mail.google.com/mail/u/0/#inbox").strip(),
                            "imageUrls": img_urls,
                            "imagesAuthorized": bool(item.get("imagesAuthorized", False)),
                        }
                    )
            try:
                unread_count = max(0, int(data.get("unreadCount", 0) or 0))
            except (TypeError, ValueError):
                unread_count = sum(1 for m in cleaned_msgs if m["unread"])

            gmail_payload = {
                "connected": True,
                "signedIn": bool(data.get("signedIn", False)),
                "email": str(data.get("email") or "").strip(),
                "unreadCount": unread_count,
                "source": str(data.get("source") or "atom").strip(),
                "error": str(data.get("error") or "").strip(),
                "messages": cleaned_msgs,
                "updatedAt": float(data.get("updatedAt") or time.time()),
            }
            self._gmail_state = gmail_payload
            await self._emit_gmail_state(gmail_payload)

    async def _emit_gmail_state(self, payload: dict[str, Any]) -> None:
        if self._on_gmail_state_changed is None:
            return
        res = self._on_gmail_state_changed(dict(payload))
        if asyncio.iscoroutine(res):
            await res

    async def request_gmail_refresh(self) -> bool:
        """Ask connected companion extension client(s) to sync Gmail immediately."""
        sent_any = False
        for ws in list(self._clients):
            if ws.closed:
                continue
            try:
                await ws.send_json({"type": "command", "action": "refresh_gmail"})
                sent_any = True
            except Exception:
                logger.debug("Failed requesting Gmail refresh from extension", exc_info=True)
        return sent_any

    async def _emit_state(self) -> None:
        if self._on_state_changed is None:
            return
        active = self.get_active_tab()
        res = self._on_state_changed(active)
        if asyncio.iscoroutine(res):
            await res

    async def send_command(
        self,
        action: str,
        payload: dict[str, Any] | None = None,
        *,
        preferred_video_id: str = "",
    ) -> bool:
        """Send a control command to the active connected YouTube tab."""
        active = self.get_active_tab(preferred_video_id=preferred_video_id)
        if active is None:
            return False
        ws = self._tab_owners.get(active.tab_id)
        if ws is None or ws.closed:
            return False

        msg: dict[str, Any] = {
            "type": "command",
            "tabId": active.tab_id,
            "action": action,
        }
        if payload:
            msg.update(payload)

        try:
            await ws.send_json(msg)
            return True
        except Exception:
            logger.debug("Failed sending browser bridge command %s", action, exc_info=True)
            return False

