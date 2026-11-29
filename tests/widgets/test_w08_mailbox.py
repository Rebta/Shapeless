"""Unit and integration tests for Widget 08 (Mailbox & System Notifications)."""
from __future__ import annotations

import asyncio
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestServer

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

SRC_DIR = Path(__file__).resolve().parents[2] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))
if "widgets" in sys.modules and "tests/widgets" in str(
    getattr(sys.modules["widgets"], "__file__", "")
):
    _widgets_pkg = sys.modules["widgets"]
    _src_widgets = str(SRC_DIR / "widgets")
    if hasattr(_widgets_pkg, "__path__") and _src_widgets not in _widgets_pkg.__path__:
        _widgets_pkg.__path__.append(_src_widgets)

from PySide6.QtCore import QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlComponent, QQmlEngine

from core.daemon.daemon import CoreDaemon
from core.daemon.secrets_vault import InMemorySecretBackend, SecretsVault
from core.daemon.theme_watcher import ThemeTokens
from core.daemon.wallpaper_provider import WallpaperProvider
from core.paths import AppPaths
from core.ui.LayerShellWindow import AppPathsContext
from widgets.w08_mailbox_notifications import register_widget
from widgets.w08_mailbox_notifications.google_oauth import (
    GOOGLE_SCOPES,
    build_xoauth2_string,
    refresh_google_token,
    run_google_oauth_flow,
)
from widgets.w08_mailbox_notifications.imap_watcher import (
    ImapAccountWatcher,
    MailMessage,
    compute_backoff,
)
from widgets.w08_mailbox_notifications.notif_listener import (
    NotificationListener,
    Urgency,
    extract_urgency_from_hints,
)
from widgets.w08_mailbox_notifications.service import MailboxWidgetService


SAMPLE_RAW_EMAIL = (
    b"From: Alice Developer <alice@example.com>\r\n"
    b"To: user@example.com\r\n"
    b"Subject: Urgent Deployment Alert\r\n"
    b"Message-ID: <msg-42@example.com>\r\n"
    b"X-Priority: 1\r\n"
    b"Content-Type: text/plain; charset=utf-8\r\n"
    b"\r\n"
    b"Server cluster requires immediate review.\r\n"
)


class _FakeImapClient:
    """Minimal async mock implementing aioimaplib.IMAP4_SSL methods for tests."""

    def __init__(self, raw_email: bytes = SAMPLE_RAW_EMAIL) -> None:
        self.raw_email = raw_email
        self.logged_in: tuple[str, str] | None = None
        self.xoauth2_auths: list[tuple[str, str]] = []
        self.marked_seen: list[str] = []
        self.moved_archive: list[str] = []
        self.push_event = asyncio.Event()

    async def wait_hello_from_server(self) -> None:
        return None

    async def login(self, user: str, password: str) -> SimpleNamespace:
        self.logged_in = (user, password)
        return SimpleNamespace(result="OK", lines=[b"Logged in"])

    async def xoauth2(self, user: str, token: str) -> SimpleNamespace:
        self.xoauth2_auths.append((user, token))
        return SimpleNamespace(result="OK", lines=[b"XOAUTH2 Authenticated"])

    async def select(self, mailbox: str) -> SimpleNamespace:
        return SimpleNamespace(result="OK", lines=[mailbox.encode()])

    async def uid_search(self, criteria: str) -> SimpleNamespace:
        if criteria == "UNSEEN" or "is:unread" in criteria:
            return SimpleNamespace(result="OK", lines=[b"101"])
        return SimpleNamespace(result="OK", lines=[b""])

    async def uid(self, command: str, uid: str, *args: str) -> SimpleNamespace:
        cmd = command.lower()
        if cmd == "fetch":
            return SimpleNamespace(result="OK", lines=[b"101 FETCH (RFC822 {100}", self.raw_email, b")"])
        if cmd == "store":
            self.marked_seen.append(uid)
            return SimpleNamespace(result="OK", lines=[b"OK"])
        if cmd == "move":
            self.moved_archive.append(uid)
            return SimpleNamespace(result="OK", lines=[b"OK"])
        return SimpleNamespace(result="OK", lines=[])

    async def idle_start(self, timeout: int = 1740) -> asyncio.Task[None]:
        return asyncio.create_task(asyncio.sleep(0))

    async def wait_server_push(self) -> list[bytes]:
        await self.push_event.wait()
        return [b"1 EXISTS"]

    def idle_done(self) -> None:
        return None

    async def logout(self) -> SimpleNamespace:
        return SimpleNamespace(result="OK", lines=[])


class TestWidget08Mailbox(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QGuiApplication.instance() or QGuiApplication([])

    def _make_daemon(self, tmpdir: str) -> CoreDaemon:
        daemon = CoreDaemon(
            socket_path=Path(tmpdir) / "daemon.sock",
            config_path=Path(tmpdir) / "config.json",
        )
        daemon.secrets_vault = SecretsVault(backend=InMemorySecretBackend())
        return daemon

    async def test_core_daemon_discovers_w08_plugin(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            daemon = self._make_daemon(td)
            plugins = daemon.discover_plugins()
            by_id = {p.widget_id: p for p in plugins}
            self.assertIn("08_mailbox_notifications", by_id)

            plugin = by_id["08_mailbox_notifications"]
            self.assertEqual(plugin.anchor, "top_left")
            self.assertEqual(plugin.slot_group, "top_left_mutex")
            self.assertEqual(plugin.default_keybind, "Meta+F8")
            self.assertEqual(plugin.expanded_size, (520, 340))
            self.assertEqual(plugin.compact_size, (442, 100))
            self.assertEqual(plugin.surface_size, (916, 340))
            self.assertTrue(plugin.qml_entry.exists())

            # Also verify register_widget directly returns valid plugin
            direct = register_widget(daemon)
            self.assertEqual(direct.widget_id, plugin.widget_id)

    async def test_missing_kwallet_credentials_sets_setup_required_gracefully(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            daemon = self._make_daemon(td)
            svc = MailboxWidgetService(
                daemon,
                notif_db_path=Path(td) / "notif.db",
                enable_dbus=False,
            )
            await svc.start()
            try:
                states = svc.imap_watcher.get_account_states()
                self.assertEqual(states["primary"].status, "SETUP_REQUIRED")
                self.assertTrue(svc.bridge.setupRequired)
                self.assertEqual(svc.bridge.accountStatus, "SETUP_REQUIRED")
                self.assertEqual(svc.bridge.totalUnreadCount, 0)
            finally:
                await svc.stop()

    async def test_focus_dnd_suppresses_normal_and_passes_critical_urgency(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            daemon = self._make_daemon(td)
            await daemon.slot_mutex.activate("02_anime_planning")

            svc = MailboxWidgetService(
                daemon,
                notif_db_path=Path(td) / "notif.db",
                enable_dbus=False,
            )
            toasts: list[tuple[str, str, int]] = []
            svc.bridge.toastRequested.connect(lambda t, b, u: toasts.append((t, b, u)))

            await svc.start()
            try:
                # Simulate Pomodoro FOCUS entering -> focus_dnd: true on IPC bus
                await daemon.ipc_bus.publish("focus_dnd", {"active": True})
                self.assertTrue(svc.notif_listener.focus_dnd)
                self.assertTrue(svc.bridge.focusDnd)

                # Low & Normal notifications must be archived silently without popup or slot preemption
                rec_low, allowed_low = await svc.notif_listener.ingest_notification(
                    app_name="Discord",
                    summary="General Chat",
                    body="Hello world",
                    urgency=Urgency.LOW,
                )
                rec_norm, allowed_norm = await svc.notif_listener.ingest_notification(
                    app_name="KDE Connect",
                    summary="SMS",
                    body="Ping",
                    urgency=Urgency.NORMAL,
                )
                self.assertFalse(allowed_low)
                self.assertFalse(allowed_norm)
                self.assertTrue(rec_low.suppressed_by_dnd)
                self.assertTrue(rec_norm.suppressed_by_dnd)
                self.assertEqual(len(toasts), 0)
                self.assertEqual(daemon.slot_mutex.active_slot_id, "02_anime_planning")

                # History store still records suppressed notifications and updates badge
                archived = svc.notif_listener.store.list_recent()
                self.assertEqual(len(archived), 2)
                pager = daemon.slot_mutex.get_pager_state()
                slot_08 = next(s for s in pager["slots"] if s["widget_id"] == "08_mailbox_notifications")
                self.assertEqual(slot_08["badge_count"], 2)
                self.assertTrue(slot_08["has_pulse"])
                self.assertFalse(slot_08["urgent"])

                # CRITICAL urgency (2) MUST bypass focus_dnd, emit toast, and preempt slot_mutex
                rec_crit, allowed_crit = await svc.notif_listener.ingest_notification(
                    app_name="System",
                    summary="Battery Critical",
                    body="2% remaining",
                    urgency=Urgency.CRITICAL,
                )
                self.assertTrue(allowed_crit)
                self.assertFalse(rec_crit.suppressed_by_dnd)
                self.assertEqual(len(toasts), 1)
                self.assertEqual(toasts[0][2], int(Urgency.CRITICAL))
                self.assertEqual(daemon.slot_mutex.active_slot_id, "08_mailbox_notifications")

                pager_crit = daemon.slot_mutex.get_pager_state()
                slot_08_crit = next(
                    s for s in pager_crit["slots"] if s["widget_id"] == "08_mailbox_notifications"
                )
                self.assertEqual(slot_08_crit["badge_count"], 3)
                self.assertTrue(slot_08_crit["urgent"])

                # Dismissing notifications decrements badge count cleanly
                await svc.dismiss_notification(rec_crit.id)
                self.assertEqual(svc.bridge.unreadAlertCount, 2)
            finally:
                await svc.stop()

    async def test_manual_dnd_mute_persists_across_restart_and_survives_pomodoro_clear(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "notif.db"

            # Session 1: user clicks the mute button (toggle_dnd) -> persisted to SQLite
            daemon1 = self._make_daemon(td)
            svc1 = MailboxWidgetService(daemon1, notif_db_path=db_path, enable_dbus=False)
            await svc1.start()
            try:
                self.assertFalse(svc1.bridge.focusDnd)
                res = await svc1.handle_action("toggle_dnd", {})
                self.assertTrue(res["ok"])
                self.assertTrue(res["focus_dnd"])
                self.assertTrue(svc1.bridge.focusDnd)
                self.assertTrue(svc1.notif_listener.focus_dnd)
                self.assertEqual(svc1.notif_listener.store.get_preference("manual_dnd"), "1")
            finally:
                await svc1.stop()

            # Session 2: fresh daemon + fresh service (simulating app restart) restores muted state
            daemon2 = self._make_daemon(td)
            await daemon2.slot_mutex.activate("02_anime_planning")
            svc2 = MailboxWidgetService(daemon2, notif_db_path=db_path, enable_dbus=False)
            self.assertTrue(svc2.bridge.focusDnd)
            self.assertTrue(svc2.notif_listener.focus_dnd)
            await svc2.start()
            try:
                self.assertTrue(svc2.bridge.focusDnd)
                self.assertTrue(svc2.notif_listener.focus_dnd)

                # Normal notification stays muted after restart
                rec_norm, allowed_norm = await svc2.notif_listener.ingest_notification(
                    app_name="Discord",
                    summary="Muted Ping",
                    body="Should stay quiet",
                    urgency=Urgency.NORMAL,
                )
                self.assertFalse(allowed_norm)
                self.assertTrue(rec_norm.suppressed_by_dnd)
                self.assertEqual(daemon2.slot_mutex.active_slot_id, "02_anime_planning")

                # Pomodoro starting and finishing focus must NOT clear the user's persisted manual mute
                await daemon2.ipc_bus.publish(
                    "focus_dnd", {"active": True, "source": "01_clock_pomodoro"}
                )
                await daemon2.ipc_bus.publish(
                    "focus_dnd", {"active": False, "source": "01_clock_pomodoro"}
                )
                self.assertTrue(svc2.bridge.focusDnd)
                self.assertTrue(svc2.notif_listener.focus_dnd)

                # Explicit user unmute clears and persists False
                res_unmute = await svc2.handle_action("toggle_dnd", {})
                self.assertFalse(res_unmute["focus_dnd"])
                self.assertFalse(svc2.bridge.focusDnd)
                self.assertEqual(svc2.notif_listener.store.get_preference("manual_dnd"), "0")
            finally:
                await svc2.stop()

            # Session 3: restarts unmuted after explicit unmute
            daemon3 = self._make_daemon(td)
            svc3 = MailboxWidgetService(daemon3, notif_db_path=db_path, enable_dbus=False)
            await svc3.start()
            try:
                self.assertFalse(svc3.bridge.focusDnd)
                self.assertFalse(svc3.notif_listener.focus_dnd)
            finally:
                await svc3.stop()

    async def test_imap_watcher_sync_actions_and_slot_mutex_badge(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            daemon = self._make_daemon(td)
            await daemon.secrets_vault.set_secret("mailbox:primary", "imap_host", "imap.example.com")
            await daemon.secrets_vault.set_secret("mailbox:primary", "imap_port", "993")
            await daemon.secrets_vault.set_secret("mailbox:primary", "email", "me@example.com")
            await daemon.secrets_vault.set_secret("mailbox:primary", "password", "app-pw-xyz")

            fake_client = _FakeImapClient()
            svc = MailboxWidgetService(
                daemon,
                notif_db_path=Path(td) / "notif.db",
                imap_factory=lambda _h, _p: fake_client,
                enable_dbus=False,
            )
            await svc.start()
            try:
                # Allow IMAP loop task to complete login + initial sync
                for _ in range(30):
                    if svc.bridge.unreadMailCount >= 1:
                        break
                    await asyncio.sleep(0.02)

                self.assertEqual(fake_client.logged_in, ("me@example.com", "app-pw-xyz"))
                self.assertFalse(svc.bridge.setupRequired)
                self.assertEqual(svc.bridge.unreadMailCount, 1)
                self.assertTrue(svc.bridge.hasUrgent)
                self.assertEqual(svc.bridge.mailItems[0]["subject"], "Urgent Deployment Alert")
                self.assertEqual(daemon.slot_mutex.active_slot_id, "08_mailbox_notifications")

                # Open reader -> select mail -> mark read -> archive
                svc.bridge.openMail("101", "primary")
                self.assertTrue(svc.bridge.readerOpen)
                self.assertEqual(svc.bridge.selectedMail["sender"], "Alice Developer")

                res = await svc.handle_action("mark_read", {"account_id": "primary", "uid": "101"})
                self.assertTrue(res["ok"])
                self.assertEqual(svc.bridge.unreadMailCount, 0)
                self.assertIn("101", fake_client.marked_seen)

                res_arch = await svc.handle_action("archive", {"account_id": "primary", "uid": "101"})
                self.assertTrue(res_arch["ok"])
                self.assertEqual(len(svc.bridge.mailItems), 0)
                self.assertIn("101", fake_client.moved_archive)
            finally:
                await svc.stop()

    def test_backoff_and_urgency_hint_helpers(self) -> None:
        self.assertEqual(compute_backoff(0, base_s=2.0, max_s=60.0), 2.0)
        self.assertEqual(compute_backoff(1, base_s=2.0, max_s=60.0), 4.0)
        self.assertEqual(compute_backoff(2, base_s=2.0, max_s=60.0), 8.0)
        self.assertEqual(compute_backoff(10, base_s=2.0, max_s=60.0), 60.0)

        self.assertEqual(extract_urgency_from_hints(None), Urgency.NORMAL)
        self.assertEqual(extract_urgency_from_hints({"urgency": 2}), Urgency.CRITICAL)
        self.assertEqual(extract_urgency_from_hints({"urgency": SimpleNamespace(value=0)}), Urgency.LOW)

        # Ensure standalone MailMessage injection works cleanly
        vault = SecretsVault(backend=InMemorySecretBackend())
        watcher = ImapAccountWatcher(secrets_vault=vault, accounts=["work"])
        msg = MailMessage(
            uid="1",
            account_id="work",
            sender="Boss",
            sender_email="boss@corp.test",
            subject="Status",
            preview="All good",
            body="All good",
            received_at=1000.0,
        )
        asyncio.run(watcher.inject_message(msg))
        self.assertEqual(watcher.unread_count(), 1)

    async def test_google_oauth_pkce_loopback_flow_and_refresh(self) -> None:
        self.assertEqual(
            build_xoauth2_string("alice@gmail.com", "tok123"),
            "user=alice@gmail.com\x01auth=Bearer tok123\x01\x01",
        )

        token_requests: list[dict[str, str]] = []

        async def token_handler(request: web.Request) -> web.Response:
            post = await request.post()
            data = {k: str(v) for k, v in post.items()}
            token_requests.append(data)
            if data.get("grant_type") == "authorization_code":
                return web.json_response(
                    {
                        "access_token": "google-access-1",
                        "refresh_token": "google-refresh-1",
                        "expires_in": 3600,
                        "token_type": "Bearer",
                    }
                )
            if data.get("grant_type") == "refresh_token":
                return web.json_response(
                    {
                        "access_token": "google-access-2",
                        "expires_in": 3600,
                        "token_type": "Bearer",
                    }
                )
            return web.json_response({"error": "unsupported_grant"}, status=400)

        async def userinfo_handler(request: web.Request) -> web.Response:
            if request.headers.get("Authorization") != "Bearer google-access-1":
                return web.json_response({"error": "unauthorized"}, status=401)
            return web.json_response({"email": "alice@gmail.com"})

        app = web.Application()
        app.router.add_post("/token", token_handler)
        app.router.add_get("/userinfo", userinfo_handler)

        async with TestServer(app) as server:
            base = str(server.make_url("")).rstrip("/")
            vault = SecretsVault(backend=InMemorySecretBackend())
            cfg = {"google_oauth": {"client_id": "g-desktop-client-id"}}
            launched_urls: list[str] = []

            async def _simulate_browser_callback(auth_url: str) -> None:
                parsed = urlparse(auth_url)
                qs = parse_qs(parsed.query)
                self.assertEqual(qs["client_id"][0], "g-desktop-client-id")
                self.assertEqual(qs["code_challenge_method"][0], "S256")
                self.assertEqual(qs["scope"][0], GOOGLE_SCOPES)
                redirect_uri = qs["redirect_uri"][0]
                state = qs["state"][0]
                self.assertTrue(redirect_uri.startswith("http://127.0.0.1:"))
                self.assertTrue(redirect_uri.endswith("/oauth/callback"))
                async with aiohttp.ClientSession() as client_sess:
                    async with client_sess.get(
                        redirect_uri,
                        params={"code": "auth-code-xyz", "state": state},
                    ) as resp:
                        self.assertEqual(resp.status, 200)

            def fake_launcher(cmd: list[str]) -> None:
                self.assertEqual(cmd[0], "xdg-open")
                launched_urls.append(cmd[1])
                asyncio.create_task(_simulate_browser_callback(cmd[1]))

            res = await run_google_oauth_flow(
                vault,
                config=cfg,
                browser_launcher=fake_launcher,
                token_url=f"{base}/token",
                userinfo_url=f"{base}/userinfo",
            )
            self.assertTrue(res["ok"])
            self.assertEqual(res["email"], "alice@gmail.com")
            self.assertEqual(len(launched_urls), 1)

            # Verify stored under both 'google' and 'mailbox:gmail'
            self.assertEqual(await vault.get_secret("google", "access_token"), "google-access-1")
            self.assertEqual(await vault.get_secret("google", "refresh_token"), "google-refresh-1")
            self.assertEqual(await vault.get_secret("google", "email"), "alice@gmail.com")
            self.assertEqual(await vault.get_secret("mailbox:gmail", "auth_type"), "xoauth2")
            self.assertEqual(await vault.get_secret("mailbox:gmail", "imap_host"), "imap.gmail.com")
            self.assertEqual(await vault.get_secret("mailbox:gmail", "imap_port"), "993")
            self.assertEqual(await vault.get_secret("mailbox:gmail", "email"), "alice@gmail.com")
            self.assertEqual(await vault.get_secret("mailbox:gmail", "access_token"), "google-access-1")

            # Verify refresh updates both services
            refreshed = await refresh_google_token(
                vault,
                config=cfg,
                token_url=f"{base}/token",
            )
            self.assertEqual(refreshed, "google-access-2")
            self.assertEqual(await vault.get_secret("google", "access_token"), "google-access-2")
            self.assertEqual(await vault.get_secret("mailbox:gmail", "access_token"), "google-access-2")
            self.assertEqual(await vault.get_secret("mailbox:gmail", "oauth2_token"), "google-access-2")

    async def test_gmail_xoauth2_imap_auth_with_expired_token_refresh(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            daemon = self._make_daemon(td)
            await daemon.secrets_vault.set_secret("mailbox:gmail", "auth_type", "xoauth2")
            await daemon.secrets_vault.set_secret("mailbox:gmail", "imap_host", "imap.gmail.com")
            await daemon.secrets_vault.set_secret("mailbox:gmail", "imap_port", "993")
            await daemon.secrets_vault.set_secret("mailbox:gmail", "email", "user@gmail.com")
            await daemon.secrets_vault.set_secret("mailbox:gmail", "access_token", "expired-tok")
            await daemon.secrets_vault.set_secret("mailbox:gmail", "refresh_token", "ref-tok")
            await daemon.secrets_vault.set_secret("mailbox:gmail", "expires_at", "100")

            fake_client = _FakeImapClient()

            async def fake_refresh(_vault: SecretsVault, config: dict | None = None) -> str:
                return "fresh-google-tok"

            svc = MailboxWidgetService(
                daemon,
                notif_db_path=Path(td) / "notif.db",
                accounts=["gmail"],
                imap_factory=lambda _h, _p: fake_client,
                enable_dbus=False,
            )
            svc.imap_watcher._token_refresh_fn = fake_refresh
            await svc.start()
            try:
                for _ in range(30):
                    if svc.bridge.unreadMailCount >= 1:
                        break
                    await asyncio.sleep(0.02)

                self.assertIsNone(fake_client.logged_in)
                self.assertEqual(fake_client.xoauth2_auths, [("user@gmail.com", "fresh-google-tok")])
                self.assertFalse(svc.bridge.setupRequired)
                self.assertEqual(svc.bridge.accountEmail, "user@gmail.com")
                self.assertEqual(svc.bridge.unreadMailCount, 1)
            finally:
                await svc.stop()

    async def test_sign_in_google_missing_client_id_sets_actionable_status(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            daemon = self._make_daemon(td)
            svc = MailboxWidgetService(
                daemon,
                notif_db_path=Path(td) / "notif.db",
                enable_dbus=False,
            )
            await svc.start()
            try:
                res = await svc.handle_action("sign_in_google", {})
                self.assertFalse(res["ok"])
                self.assertEqual(res["status"], "CLIENT_ID_REQUIRED")
                self.assertEqual(svc.bridge.googleStatus, "CLIENT_ID_REQUIRED")
                self.assertIn("Settings -> Accounts -> Google", svc.bridge.statusMessage)
            finally:
                await svc.stop()

    async def test_google_browser_setup_flow_stores_local_session_without_kwallet(self) -> None:
        import json

        async def token_handler(request: web.Request) -> web.Response:
            data = await request.post()
            self.assertEqual(data.get("client_id"), "browser-cid.apps.googleusercontent.com")
            return web.json_response(
                {
                    "access_token": "browser-access-tok",
                    "refresh_token": "browser-refresh-tok",
                    "expires_in": 3600,
                }
            )

        async def userinfo_handler(_request: web.Request) -> web.Response:
            return web.json_response({"email": "browseruser@gmail.com"})

        app = web.Application()
        app.router.add_post("/token", token_handler)
        app.router.add_get("/userinfo", userinfo_handler)

        async with TestServer(app) as server:
            base = str(server.make_url("")).rstrip("/")
            with tempfile.TemporaryDirectory() as td:
                sess_file = Path(td) / "google_session.json"
                launched: list[str] = []

                async def _simulate_browser_setup_and_login(setup_url: str) -> None:
                    self.assertTrue(setup_url.endswith("/setup"))
                    async with aiohttp.ClientSession() as cs:
                        async with cs.get(setup_url) as r1:
                            self.assertEqual(r1.status, 200)
                            body = await r1.text()
                            self.assertIn("Sign in with Google", body)
                        client_json = json.dumps(
                            {
                                "installed": {
                                    "client_id": "browser-cid.apps.googleusercontent.com",
                                    "client_secret": "browser-sec",
                                }
                            }
                        )
                        async with cs.post(
                            setup_url,
                            data={"client_input": client_json},
                            allow_redirects=False,
                        ) as r2:
                            self.assertEqual(r2.status, 302)
                            auth_loc = r2.headers["Location"]
                            qs = parse_qs(urlparse(auth_loc).query)
                            cb_uri = qs["redirect_uri"][0]
                            st = qs["state"][0]
                        async with cs.get(cb_uri, params={"code": "cb-code", "state": st}) as r3:
                            self.assertEqual(r3.status, 200)

                def fake_launcher(cmd: list[str]) -> None:
                    launched.append(cmd[1])
                    asyncio.create_task(_simulate_browser_setup_and_login(cmd[1]))

                res = await run_google_oauth_flow(
                    secrets_vault=None,
                    browser_launcher=fake_launcher,
                    timeout_s=5.0,
                    token_url=f"{base}/token",
                    userinfo_url=f"{base}/userinfo",
                    session_path=sess_file,
                    allow_browser_setup=True,
                )
                self.assertTrue(res["ok"])
                self.assertEqual(res["email"], "browseruser@gmail.com")
                self.assertTrue(sess_file.is_file())
                saved = json.loads(sess_file.read_text(encoding="utf-8"))
                self.assertEqual(saved["access_token"], "browser-access-tok")
                self.assertEqual(saved["email"], "browseruser@gmail.com")
                self.assertEqual(os.stat(sess_file).st_mode & 0o777, 0o600)

    def test_qml_compiles_with_zero_errors_and_zero_unicode_glyphs(self) -> None:
        widget_dir = AppPaths.SRC_DIR / "widgets" / "w08_mailbox_notifications"
        qml_path = widget_dir / "MailboxWidget.qml"
        qml_text = qml_path.read_text(encoding="utf-8")

        # Strict Zero Unicode Icon Glyphs check across all .qml and .py files in w08
        for fpath in widget_dir.iterdir():
            if fpath.suffix in (".qml", ".py"):
                content = fpath.read_text(encoding="utf-8")
                non_ascii = [ch for ch in content if ord(ch) > 127]
                self.assertEqual(
                    non_ascii,
                    [],
                    f"Non-ASCII / Unicode glyph characters found in {fpath.name}: {non_ascii}",
                )

        # Verify Sign in with Google (Gmail) button exists in MailboxWidget.qml
        self.assertIn("Sign in with Google (Gmail)", qml_text)
        self.assertIn("MailboxService.signInWithGoogle()", qml_text)

        # Verify every SvgIcon name referenced in MailboxWidget.qml exists in assets/icons/
        icon_names = re.findall(r'name:\s*(?:[a-zA-Z0-9_.]+\s*\?\s*"([a-z0-9_]+)"\s*:\s*"([a-z0-9_]+)"|"([a-z0-9_]+)")', qml_text)
        flat_names = {n for tup in icon_names for n in tup if n}
        self.assertTrue({"mail", "bell", "bell_off", "check", "trash", "reply", "close", "refresh", "send", "lock_vault", "external_link"}.issubset(flat_names))
        for icon in flat_names:
            self.assertTrue((AppPaths.ICONS_DIR / f"{icon}.svg").exists(), f"Missing SVG icon: {icon}.svg")

        # Compile MailboxWidget.qml with MailboxService in context
        with tempfile.TemporaryDirectory() as td:
            daemon = self._make_daemon(td)
            svc = MailboxWidgetService(daemon, notif_db_path=Path(td) / "notif.db", enable_dbus=False)

            engine = QQmlEngine()
            engine.addImportPath(str(AppPaths.UI_DIR))
            engine.addImageProvider("wallpaper", WallpaperProvider())
            ctx = engine.rootContext()
            ctx.setContextProperty("AppPaths", AppPathsContext())
            ctx.setContextProperty("ThemeTokens", ThemeTokens())
            ctx.setContextProperty("WidgetId", "08_mailbox_notifications")
            for k, v in svc.get_qml_context_objects().items():
                ctx.setContextProperty(k, v)

            comp = QQmlComponent(engine, QUrl.fromLocalFile(str(qml_path)))
            errors = [e.toString() for e in comp.errors()]
            self.assertEqual(errors, [], f"QML compilation errors: {errors}")
            obj = comp.create()
            self.assertIsNotNone(obj, "Failed to instantiate MailboxWidget.qml")
            self.assertEqual(obj.property("width"), 916)
            self.assertEqual(obj.property("height"), 340)

            # Populate mail + alert items and exercise W1, W1c compact, and W2 mitosis reader states
            asyncio.run(
                svc.imap_watcher.inject_message(
                    MailMessage(
                        uid="77",
                        account_id="primary",
                        sender="Bob Tester",
                        sender_email="bob@example.com",
                        subject="QML Delegate Check",
                        preview="Preview body",
                        body="Full email body content",
                        received_at=1700000000.0,
                        unread=True,
                        urgent=True,
                    )
                )
            )
            asyncio.run(
                svc.notif_listener.ingest_notification(
                    app_name="Discord",
                    summary="DM from Carol",
                    body="Check PR #12",
                    urgency=Urgency.CRITICAL,
                )
            )
            asyncio.run(svc._sync_state())

            self.assertFalse(obj.property("setupRequired"))
            self.assertEqual(obj.property("totalUnread"), 2)

            svc.bridge.openMail("77", "primary")
            self.assertTrue(obj.property("readerOpen"))
            svc.bridge.setReplyOpen(True)
            self.assertTrue(obj.property("replyOpen"))

            svc.bridge.setCompact(True)
            self.assertTrue(obj.property("isCompact"))
            self.assertFalse(obj.property("readerOpen"))

            obj.deleteLater()
            svc.notif_listener.store.close()


if __name__ == "__main__":
    unittest.main()
