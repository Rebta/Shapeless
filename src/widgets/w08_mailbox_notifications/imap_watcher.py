"""Multi-account async IMAP IDLE watcher backed by SecretsVault (KWallet)."""
from __future__ import annotations

import asyncio
import base64
import email
import email.header
import email.message
import email.utils
import html
import logging
import re
import smtplib
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from email.message import EmailMessage
from typing import Any

import aioimaplib

from core.daemon.secrets_vault import SecretsVault
from widgets.w08_mailbox_notifications.google_oauth import (
    build_xoauth2_string,
    encode_xoauth2_b64,
    read_google_session,
    refresh_google_token,
)

logger = logging.getLogger(__name__)

_HTML_TAG_RE = re.compile(r"<[^>]+>")
_HTML_IMG_TAG_RE = re.compile(r"(?is)<img\b[^>]*>")
_HTML_SRC_ATTR_RE = re.compile(r"""(?is)\bsrc\s*=\s*(?:"([^"]+)"|'([^']+)'|([^\s>]+))""")
_HTML_DIM_ATTR_RE = re.compile(r"""(?is)\b(width|height)\s*=\s*["']?(\d{1,4})(?:px)?["']?""")
_WHITESPACE_RE = re.compile(r"\s+")


def extract_html_images(
    raw_html: str,
    cid_map: dict[str, str] | None = None,
    *,
    max_images: int = 12,
) -> list[str]:
    """Extract safe non-tracking image URLs (https/http/resolved cid) from an HTML email."""
    if not raw_html:
        return []
    cids = cid_map or {}
    found: list[str] = []
    seen: set[str] = set()

    for m in _HTML_IMG_TAG_RE.finditer(raw_html):
        tag = m.group(0)
        # Skip obvious 1x1 / <=3px tracking pixels declared via width/height attributes
        dims = {k.lower(): int(v) for k, v in _HTML_DIM_ATTR_RE.findall(tag)}
        if (dims.get("width") is not None and dims["width"] <= 3) or (
            dims.get("height") is not None and dims["height"] <= 3
        ):
            continue

        sm = _HTML_SRC_ATTR_RE.search(tag)
        if not sm:
            continue
        raw_src = html.unescape((sm.group(1) or sm.group(2) or sm.group(3) or "").strip())
        if not raw_src:
            continue

        resolved = raw_src
        if raw_src.lower().startswith("cid:"):
            cid_key = raw_src[4:].strip().strip("<>").lower()
            resolved = cids.get(cid_key, "")
        elif not raw_src.lower().startswith(("https://", "http://", "data:image/")):
            continue

        if not resolved or resolved in seen:
            continue
        seen.add(resolved)
        found.append(resolved)
        if len(found) >= max_images:
            break
    return found


def _decode_mime_header(value: str | None) -> str:
    if not value:
        return ""
    parts: list[str] = []
    for chunk, charset in email.header.decode_header(value):
        if isinstance(chunk, bytes):
            enc = charset or "utf-8"
            try:
                parts.append(chunk.decode(enc, errors="replace"))
            except LookupError:
                parts.append(chunk.decode("utf-8", errors="replace"))
        else:
            parts.append(chunk)
    return "".join(parts).strip()


def _sanitize_html(raw_html: str) -> str:
    text = re.sub(r"(?is)<(script|style).*?>.*?</\1>", " ", raw_html)
    text = re.sub(r"(?i)<br\s*/?>", "\n", text)
    text = re.sub(r"(?i)</(p|div|li|tr|h[1-6])>", "\n", text)
    text = _HTML_TAG_RE.sub(" ", text)
    text = html.unescape(text)
    lines = [line.strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


def parse_rfc822_message(raw_bytes: bytes, account_id: str, uid: str, unread: bool = True) -> "MailMessage":
    """Parse raw RFC822 bytes into a sanitized MailMessage."""
    msg = email.message_from_bytes(raw_bytes)
    from_raw = _decode_mime_header(msg.get("From", ""))
    sender_name, sender_email = email.utils.parseaddr(from_raw)
    sender_display = sender_name or sender_email or "Unknown Sender"
    subject = _decode_mime_header(msg.get("Subject", "")) or "(No Subject)"
    message_id = (msg.get("Message-ID") or "").strip()

    date_hdr = msg.get("Date")
    received_at = time.time()
    if date_hdr:
        try:
            parsed_dt = email.utils.parsedate_to_datetime(date_hdr)
            if parsed_dt is not None:
                received_at = parsed_dt.timestamp()
        except Exception:
            pass

    x_priority = (msg.get("X-Priority") or "").strip().lower()
    importance = (msg.get("Importance") or "").strip().lower()
    priority = (msg.get("Priority") or "").strip().lower()
    urgent = (
        x_priority.startswith(("1", "2"))
        or importance == "high"
        or priority == "urgent"
    )

    plain_body = ""
    html_body = ""
    raw_html_source = ""
    cid_map: dict[str, str] = {}
    if msg.is_multipart():
        for part in msg.walk():
            ctype = part.get_content_type()
            payload = part.get_payload(decode=True)
            if payload is None:
                continue
            cid_raw = (part.get("Content-ID") or "").strip().strip("<>").lower()
            if cid_raw and ctype.startswith("image/") and len(payload) <= 2_500_000:
                b64 = base64.b64encode(payload).decode("ascii")
                cid_map[cid_raw] = f"data:{ctype};base64,{b64}"
                continue
            cdisp = (part.get("Content-Disposition") or "").lower()
            if "attachment" in cdisp:
                continue
            charset = part.get_content_charset() or "utf-8"
            try:
                decoded = payload.decode(charset, errors="replace")
            except LookupError:
                decoded = payload.decode("utf-8", errors="replace")
            if ctype == "text/plain" and not plain_body:
                plain_body = decoded.strip()
            elif ctype == "text/html" and not html_body:
                raw_html_source = decoded
                html_body = _sanitize_html(decoded)
    else:
        payload = msg.get_payload(decode=True)
        if payload is not None:
            charset = msg.get_content_charset() or "utf-8"
            try:
                decoded = payload.decode(charset, errors="replace")
            except LookupError:
                decoded = payload.decode("utf-8", errors="replace")
            if msg.get_content_type() == "text/html":
                raw_html_source = decoded
                html_body = _sanitize_html(decoded)
            else:
                plain_body = decoded.strip()

    image_urls = extract_html_images(raw_html_source, cid_map=cid_map) if raw_html_source else []
    body = plain_body or html_body or ""
    preview = _WHITESPACE_RE.sub(" ", body).strip()[:140]
    return MailMessage(
        uid=str(uid),
        account_id=account_id,
        sender=sender_display,
        sender_email=sender_email,
        subject=subject,
        preview=preview,
        body=body,
        received_at=received_at,
        unread=unread,
        urgent=urgent,
        message_id=message_id,
        image_urls=image_urls,
    )


def compute_backoff(attempt: int, base_s: float = 2.0, max_s: float = 300.0) -> float:
    """Compute bounded exponential reconnect backoff delay in seconds."""
    exp = max(0, min(int(attempt), 12))
    return min(max_s, base_s * (2 ** exp))


@dataclass
class MailMessage:
    uid: str
    account_id: str
    sender: str
    sender_email: str
    subject: str
    preview: str
    body: str
    received_at: float
    unread: bool = True
    urgent: bool = False
    archived: bool = False
    message_id: str = ""
    web_url: str = ""
    image_urls: list[str] = field(default_factory=list)
    images_authorized: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "uid": self.uid,
            "account_id": self.account_id,
            "sender": self.sender,
            "sender_email": self.sender_email,
            "subject": self.subject,
            "preview": self.preview,
            "body": self.body,
            "received_at": self.received_at,
            "unread": self.unread,
            "urgent": self.urgent,
            "archived": self.archived,
            "message_id": self.message_id,
            "web_url": self.web_url,
            "image_urls": list(self.image_urls),
            "images_authorized": bool(self.images_authorized),
        }


@dataclass
class AccountCredentials:
    account_id: str
    imap_host: str
    imap_port: int
    email: str
    password: str | None = None
    oauth2_token: str | None = None
    auth_type: str = "password"
    refresh_token: str | None = None
    expires_at: float = 0.0
    smtp_host: str | None = None
    smtp_port: int = 465


@dataclass
class AccountState:
    account_id: str
    email: str = ""
    status: str = "INITIALIZING"
    error_message: str = ""
    unread_count: int = 0
    last_sync_ts: float = 0.0
    backoff_attempt: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "account_id": self.account_id,
            "email": self.email,
            "status": self.status,
            "error_message": self.error_message,
            "unread_count": self.unread_count,
            "last_sync_ts": self.last_sync_ts,
        }


ImapClientFactory = Callable[[str, int], Any]
StateCallback = Callable[[AccountState], Awaitable[None] | None]
MailCallback = Callable[[MailMessage], Awaitable[None] | None]


class ImapAccountWatcher:
    """Async IMAP IDLE watcher with exponential backoff and KWallet credential lookup."""

    IDLE_TIMEOUT_S = 29 * 60

    def __init__(
        self,
        secrets_vault: SecretsVault,
        accounts: list[str] | None = None,
        imap_factory: ImapClientFactory | None = None,
        on_state_change: StateCallback | None = None,
        on_new_mail: MailCallback | None = None,
        base_backoff_s: float = 2.0,
        max_backoff_s: float = 300.0,
        max_fetch_messages: int = 25,
        config_getter: Callable[[], dict[str, Any]] | None = None,
        token_refresh_fn: Callable[..., Awaitable[str | None]] | None = None,
    ) -> None:
        self._vault = secrets_vault
        self._accounts: list[str] = list(accounts) if accounts else ["primary"]
        self._imap_factory = imap_factory or (
            lambda host, port: aioimaplib.IMAP4_SSL(host=host, port=port)
        )
        self._on_state_change = on_state_change
        self._on_new_mail = on_new_mail
        self._base_backoff_s = base_backoff_s
        self._max_backoff_s = max_backoff_s
        self._max_fetch_messages = max_fetch_messages
        self._config_getter = config_getter or (lambda: {})
        self._token_refresh_fn = token_refresh_fn or refresh_google_token

        self._states: dict[str, AccountState] = {
            acc: AccountState(account_id=acc) for acc in self._accounts
        }
        self._messages: dict[tuple[str, str], MailMessage] = {}
        self._clients: dict[str, Any] = {}
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._wake_events: dict[str, asyncio.Event] = {
            acc: asyncio.Event() for acc in self._accounts
        }
        self._running = False

    @property
    def accounts(self) -> list[str]:
        return list(self._accounts)

    def get_account_states(self) -> dict[str, AccountState]:
        return dict(self._states)

    def is_setup_required(self) -> bool:
        if not self._states:
            return True
        return all(st.status == "SETUP_REQUIRED" for st in self._states.values())

    def get_messages(self, include_archived: bool = False) -> list[MailMessage]:
        msgs = [
            m
            for m in self._messages.values()
            if include_archived or not m.archived
        ]
        msgs.sort(key=lambda m: (m.unread, m.received_at), reverse=True)
        return msgs

    def unread_count(self) -> int:
        return sum(1 for m in self._messages.values() if m.unread and not m.archived)

    def has_urgent_unread(self) -> bool:
        return any(
            m.unread and m.urgent and not m.archived
            for m in self._messages.values()
        )

    async def ensure_account(self, account_id: str) -> None:
        """Register an account dynamically if not yet tracked."""
        if account_id not in self._accounts:
            self._accounts.append(account_id)
            self._states[account_id] = AccountState(account_id=account_id)
            self._wake_events[account_id] = asyncio.Event()

    async def load_credentials(self, account_id: str) -> AccountCredentials | None:
        """Fetch IMAP/SMTP credentials (browser Google session for gmail; SecretsVault for IMAP)."""
        if account_id == "gmail":
            gsess = await read_google_session(self._vault, config=self._config_getter())
            g_email = gsess.get("email", "").strip()
            g_token = gsess.get("access_token", "").strip()
            g_refresh = gsess.get("refresh_token", "").strip()
            try:
                g_expires = float(gsess.get("expires_at") or 0.0)
            except ValueError:
                g_expires = 0.0
            if g_email and (g_token or g_refresh):
                if g_refresh and (not g_token or (g_expires > 0 and g_expires <= time.time() + 60)):
                    refreshed = await self._refresh_account_token()
                    if refreshed:
                        g_token = refreshed
                if g_token:
                    return AccountCredentials(
                        account_id="gmail",
                        imap_host="imap.gmail.com",
                        imap_port=993,
                        email=g_email,
                        password=None,
                        oauth2_token=g_token,
                        auth_type="xoauth2",
                        refresh_token=g_refresh or None,
                        expires_at=g_expires,
                        smtp_host="smtp.gmail.com",
                        smtp_port=465,
                    )

        services = [f"mailbox:{account_id}"]
        if account_id == "primary":
            services.append("mailbox")

        for svc in services:
            imap_host = await self._vault.get_secret(svc, "imap_host")
            email_addr = await self._vault.get_secret(svc, "email") or await self._vault.get_secret(
                svc, "username"
            )
            password = await self._vault.get_secret(svc, "password") or await self._vault.get_secret(
                svc, "app_password"
            )
            auth_type_raw = await self._vault.get_secret(svc, "auth_type") or ""
            oauth2_token = (
                await self._vault.get_secret(svc, "oauth2_token")
                or await self._vault.get_secret(svc, "access_token")
            )
            refresh_token = await self._vault.get_secret(svc, "refresh_token")
            expires_raw = await self._vault.get_secret(svc, "expires_at")
            try:
                expires_at = float(expires_raw) if expires_raw else 0.0
            except ValueError:
                expires_at = 0.0

            is_xoauth2 = auth_type_raw.strip().lower() == "xoauth2" or (
                bool(oauth2_token or refresh_token) and not password
            )
            if account_id == "gmail" and not imap_host and email_addr and (oauth2_token or refresh_token):
                imap_host = "imap.gmail.com"

            if is_xoauth2 and refresh_token and (not oauth2_token or (expires_at > 0 and expires_at <= time.time() + 60)):
                refreshed = await self._refresh_account_token()
                if refreshed:
                    oauth2_token = refreshed

            if imap_host and email_addr and (password or oauth2_token):
                port_raw = await self._vault.get_secret(svc, "imap_port")
                try:
                    imap_port = int(port_raw) if port_raw else 993
                except ValueError:
                    imap_port = 993
                smtp_host = await self._vault.get_secret(svc, "smtp_host")
                smtp_port_raw = await self._vault.get_secret(svc, "smtp_port")
                try:
                    smtp_port = int(smtp_port_raw) if smtp_port_raw else 465
                except ValueError:
                    smtp_port = 465
                return AccountCredentials(
                    account_id=account_id,
                    imap_host=imap_host.strip(),
                    imap_port=imap_port,
                    email=email_addr.strip(),
                    password=password,
                    oauth2_token=oauth2_token,
                    auth_type="xoauth2" if is_xoauth2 else "password",
                    refresh_token=refresh_token,
                    expires_at=expires_at,
                    smtp_host=smtp_host.strip() if smtp_host else None,
                    smtp_port=smtp_port,
                )
        return None

    async def _refresh_account_token(self) -> str | None:
        cfg = self._config_getter()
        try:
            return await self._token_refresh_fn(self._vault, config=cfg)
        except TypeError:
            return await self._token_refresh_fn(self._vault)

    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        for acc in self._accounts:
            st = await self.probe_credentials_once(acc)
            if st.status != "SETUP_REQUIRED":
                await self._start_account_task(acc)

    async def _start_account_task(self, account_id: str) -> None:
        existing = self._tasks.get(account_id)
        if existing and not existing.done():
            existing.cancel()
            try:
                await existing
            except asyncio.CancelledError:
                pass
        self._wake_events.setdefault(account_id, asyncio.Event()).clear()
        self._tasks[account_id] = asyncio.create_task(
            self._run_account_loop(account_id),
            name=f"w08-imap-{account_id}",
        )

    async def stop(self) -> None:
        self._running = False
        for ev in self._wake_events.values():
            ev.set()
        for acc, task in list(self._tasks.items()):
            if not task.done():
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
            client = self._clients.pop(acc, None)
            if client is not None:
                await self._safe_logout(client)
        self._tasks.clear()
        for st in self._states.values():
            if st.status != "SETUP_REQUIRED":
                st.status = "STOPPED"

    async def refresh_now(self) -> None:
        """Trigger immediate credential check / resync across all accounts."""
        for acc in self._accounts:
            st = self._states.get(acc)
            task = self._tasks.get(acc)
            if (st and st.status == "SETUP_REQUIRED") or task is None or task.done():
                if self._running:
                    await self._start_account_task(acc)
                else:
                    await self.probe_credentials_once(acc)
            else:
                self._wake_events[acc].set()

    async def probe_credentials_once(self, account_id: str) -> AccountState:
        """Check vault credentials for one account and update state without spawning loop."""
        creds = await self.load_credentials(account_id)
        st = self._states.setdefault(account_id, AccountState(account_id=account_id))
        if creds is None:
            st.status = "SETUP_REQUIRED"
            st.error_message = "Missing KWallet IMAP credentials"
            await self._notify_state(st)
        else:
            st.email = creds.email
            st.error_message = ""
            if st.status == "SETUP_REQUIRED":
                st.status = "READY"
            await self._notify_state(st)
        return st

    async def _notify_state(self, state: AccountState) -> None:
        if self._on_state_change is None:
            return
        try:
            res = self._on_state_change(state)
            if asyncio.iscoroutine(res):
                await res
        except Exception:
            logger.exception("Error in IMAP state callback")

    async def _notify_mail(self, msg: MailMessage) -> None:
        if self._on_new_mail is None:
            return
        try:
            res = self._on_new_mail(msg)
            if asyncio.iscoroutine(res):
                await res
        except Exception:
            logger.exception("Error in IMAP new-mail callback")

    async def _run_account_loop(self, account_id: str) -> None:
        st = self._states.setdefault(account_id, AccountState(account_id=account_id))
        wake_ev = self._wake_events.setdefault(account_id, asyncio.Event())

        while self._running:
            creds = await self.load_credentials(account_id)
            if creds is None:
                st.status = "SETUP_REQUIRED"
                st.error_message = "Configure IMAP credentials in KWallet / Settings"
                st.backoff_attempt = 0
                await self._notify_state(st)
                return

            st.email = creds.email
            st.status = "CONNECTING"
            st.error_message = ""
            await self._notify_state(st)

            client = None
            try:
                client = self._imap_factory(creds.imap_host, creds.imap_port)
                self._clients[account_id] = client
                await client.wait_hello_from_server()
                if creds.auth_type == "xoauth2" or creds.oauth2_token:
                    token = creds.oauth2_token or ""
                    resp = await self._authenticate_xoauth2(client, creds.email, token)
                    if getattr(resp, "result", "OK") != "OK" and creds.refresh_token:
                        refreshed = await self._refresh_account_token()
                        if refreshed:
                            resp = await self._authenticate_xoauth2(client, creds.email, refreshed)
                else:
                    resp = await client.login(creds.email, creds.password or "")
                if getattr(resp, "result", "OK") != "OK":
                    raise ConnectionError(f"IMAP login failed: {getattr(resp, 'lines', resp)}")

                await client.select("INBOX")
                st.backoff_attempt = 0
                is_gmail = "gmail" in (creds.imap_host or "").lower()
                await self._sync_inbox(account_id, client, st, is_gmail=is_gmail)

                while self._running:
                    st.status = "IDLE"
                    await self._notify_state(st)
                    wake_ev.clear()
                    idle_task = await client.idle_start(timeout=self.IDLE_TIMEOUT_S)
                    push_task = asyncio.create_task(client.wait_server_push())
                    wake_task = asyncio.create_task(wake_ev.wait())
                    try:
                        done, pending = await asyncio.wait(
                            {push_task, wake_task},
                            timeout=self.IDLE_TIMEOUT_S,
                            return_when=asyncio.FIRST_COMPLETED,
                        )
                        for p in pending:
                            p.cancel()
                            try:
                                await p
                            except asyncio.CancelledError:
                                pass
                    finally:
                        client.idle_done()
                        try:
                            await asyncio.wait_for(idle_task, timeout=10.0)
                        except Exception:
                            pass

                    if not self._running:
                        break
                    await self._sync_inbox(account_id, client, st, is_gmail=is_gmail)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                st.backoff_attempt += 1
                delay = compute_backoff(
                    st.backoff_attempt - 1,
                    base_s=self._base_backoff_s,
                    max_s=self._max_backoff_s,
                )
                st.status = "BACKOFF"
                st.error_message = str(exc) or exc.__class__.__name__
                logger.warning(
                    "IMAP account '%s' error (%s); reconnecting in %.1fs",
                    account_id,
                    st.error_message,
                    delay,
                )
                await self._notify_state(st)
                wake_ev.clear()
                try:
                    await asyncio.wait_for(wake_ev.wait(), timeout=delay)
                except asyncio.TimeoutError:
                    pass
            finally:
                self._clients.pop(account_id, None)
                if client is not None:
                    await self._safe_logout(client)

    async def _sync_inbox(
        self,
        account_id: str,
        client: Any,
        st: AccountState,
        *,
        is_gmail: bool = False,
    ) -> None:
        st.status = "SYNCING"
        await self._notify_state(st)

        res = None
        if is_gmail:
            # Filter strictly to Primary Inbox on Gmail (excludes Spam, Promotions/Ads, Social, Updates)
            try:
                gm_res = await client.uid_search('X-GM-RAW "in:inbox category:primary is:unread"')
                if getattr(gm_res, "result", "OK") == "OK":
                    res = gm_res
            except Exception:
                res = None
        if res is None:
            res = await client.uid_search("UNSEEN")
        uids = self._parse_uid_search(res)
        unseen_set = set(uids)

        # Mark previously tracked messages no longer UNSEEN as read
        for key, msg in self._messages.items():
            if key[0] == account_id and msg.unread and key[1] not in unseen_set:
                msg.unread = False

        for uid in uids[-self._max_fetch_messages:]:
            key = (account_id, uid)
            if key in self._messages:
                self._messages[key].unread = True
                continue
            raw_bytes = await self._fetch_rfc822(client, uid)
            if raw_bytes is None:
                continue
            parsed = parse_rfc822_message(raw_bytes, account_id=account_id, uid=uid, unread=True)
            self._messages[key] = parsed
            await self._notify_mail(parsed)

        st.unread_count = sum(
            1 for m in self._messages.values()
            if m.account_id == account_id and m.unread and not m.archived
        )
        st.last_sync_ts = time.time()
        await self._notify_state(st)

    @staticmethod
    def _parse_uid_search(response: Any) -> list[str]:
        if response is None:
            return []
        lines = getattr(response, "lines", None) or []
        uids: list[str] = []
        for line in lines:
            text = line.decode("utf-8", errors="ignore") if isinstance(line, (bytes, bytearray)) else str(line)
            if "SEARCH" in text.upper() or text.strip().replace(" ", "").isdigit():
                for tok in text.split():
                    if tok.isdigit():
                        uids.append(tok)
        return uids

    @staticmethod
    async def _fetch_rfc822(client: Any, uid: str) -> bytes | None:
        resp = await client.uid("fetch", uid, "(RFC822)")
        if getattr(resp, "result", "OK") != "OK":
            return None
        lines = getattr(resp, "lines", None) or []
        best: bytes | None = None
        for item in lines:
            if isinstance(item, (bytes, bytearray)) and len(item) > 20:
                if best is None or len(item) > len(best):
                    best = bytes(item)
        return best

    @staticmethod
    async def _authenticate_xoauth2(client: Any, email_addr: str, token: str) -> Any:
        if hasattr(client, "xoauth2"):
            return await client.xoauth2(email_addr, token)
        if hasattr(client, "authenticate"):
            sasl_b64 = encode_xoauth2_b64(email_addr, token)
            return await client.authenticate("XOAUTH2", sasl_b64)
        raise ConnectionError("IMAP client does not support XOAUTH2 authentication")

    @staticmethod
    async def _safe_logout(client: Any) -> None:
        try:
            await asyncio.wait_for(client.logout(), timeout=3.0)
        except Exception:
            pass

    async def mark_read(self, account_id: str, uid: str) -> bool:
        key = (account_id, str(uid))
        msg = self._messages.get(key)
        if msg is None:
            return False
        msg.unread = False
        st = self._states.get(account_id)
        if st is not None:
            st.unread_count = sum(
                1 for m in self._messages.values()
                if m.account_id == account_id and m.unread and not m.archived
            )
            await self._notify_state(st)

        client = self._clients.get(account_id)
        if client is not None:
            try:
                await client.uid("store", str(uid), "+FLAGS", r"(\Seen)")
            except Exception:
                logger.debug("Failed to mark UID %s as \\Seen on server", uid, exc_info=True)
        return True

    async def archive_message(self, account_id: str, uid: str) -> bool:
        key = (account_id, str(uid))
        msg = self._messages.get(key)
        if msg is None:
            return False
        msg.archived = True
        msg.unread = False
        st = self._states.get(account_id)
        if st is not None:
            st.unread_count = sum(
                1 for m in self._messages.values()
                if m.account_id == account_id and m.unread and not m.archived
            )
            await self._notify_state(st)

        client = self._clients.get(account_id)
        if client is not None:
            try:
                await client.uid("store", str(uid), "+FLAGS", r"(\Seen)")
                await client.uid("move", str(uid), "Archive")
            except Exception:
                logger.debug("Server archive skipped for UID %s", uid, exc_info=True)
        return True

    async def inject_message(self, msg: MailMessage) -> None:
        """Insert a message directly (used for tests or local synthesis) and notify."""
        self._messages[(msg.account_id, msg.uid)] = msg
        st = self._states.setdefault(msg.account_id, AccountState(account_id=msg.account_id))
        st.unread_count = sum(
            1 for m in self._messages.values()
            if m.account_id == msg.account_id and m.unread and not m.archived
        )
        await self._notify_state(st)
        if msg.unread:
            await self._notify_mail(msg)

    async def send_reply(
        self,
        account_id: str,
        to_addr: str,
        subject: str,
        body: str,
        in_reply_to: str | None = None,
    ) -> dict[str, Any]:
        creds = await self.load_credentials(account_id)
        if creds is None or not creds.smtp_host or (not creds.password and not creds.oauth2_token):
            return {"ok": False, "error": "SMTP credentials not configured in KWallet"}

        reply_subject = subject if subject.lower().startswith("re:") else f"Re: {subject}"
        msg = EmailMessage()
        msg["From"] = creds.email
        msg["To"] = to_addr
        msg["Subject"] = reply_subject
        if in_reply_to:
            msg["In-Reply-To"] = in_reply_to
            msg["References"] = in_reply_to
        msg.set_content(body)

        def _smtp_auth(smtp: smtplib.SMTP) -> None:
            if creds.auth_type == "xoauth2" and creds.oauth2_token:
                xoauth2_str = build_xoauth2_string(creds.email, creds.oauth2_token)
                smtp.auth("XOAUTH2", lambda _challenge=None: xoauth2_str)
            else:
                smtp.login(creds.email, creds.password or "")

        def _send_sync() -> None:
            if creds.smtp_port == 465:
                with smtplib.SMTP_SSL(creds.smtp_host or "", creds.smtp_port, timeout=15) as smtp:
                    _smtp_auth(smtp)
                    smtp.send_message(msg)
            else:
                with smtplib.SMTP(creds.smtp_host or "", creds.smtp_port, timeout=15) as smtp:
                    smtp.starttls()
                    _smtp_auth(smtp)
                    smtp.send_message(msg)

        try:
            await asyncio.to_thread(_send_sync)
            return {"ok": True}
        except Exception as exc:
            logger.warning("SMTP send failed: %s", exc)
            return {"ok": False, "error": str(exc)}
