"""Widget 08 backend service & PySide6 QObject bridge for QML."""
from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QObject, Property, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices

from core.daemon.plugin_api import BaseWidgetService
from widgets.w08_mailbox_notifications.google_oauth import (
    get_google_client_config,
    run_google_oauth_flow,
)
from widgets.w08_mailbox_notifications.imap_watcher import (
    AccountState,
    ImapAccountWatcher,
    ImapClientFactory,
    MailMessage,
)
from widgets.w08_mailbox_notifications.notif_listener import (
    NotificationListener,
    NotificationRecord,
    Urgency,
)

if TYPE_CHECKING:
    from core.daemon.daemon import CoreDaemon

logger = logging.getLogger(__name__)


def format_relative_time(ts: float, now: float | None = None) -> str:
    """Format an epoch timestamp as a short ASCII relative age string."""
    if ts <= 0:
        return ""
    ref = now if now is not None else time.time()
    delta = max(0, int(ref - ts))
    if delta < 60:
        return "now"
    if delta < 3600:
        return f"{delta // 60}m"
    if delta < 86400:
        return f"{delta // 3600}h"
    return f"{delta // 86400}d"


class MailboxService(QObject):
    """Qt QObject bridge exposed to MailboxWidget.qml as ``MailboxService``."""

    stateChanged = Signal()
    mailListChanged = Signal()
    alertListChanged = Signal()
    pagerChanged = Signal()
    dndChanged = Signal()
    compactChanged = Signal()
    readerChanged = Signal()
    toastRequested = Signal(str, str, int)

    def __init__(self, owner: "MailboxWidgetService", parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._owner = owner
        self._active_tab: str = "all"
        self._setup_required: bool = False
        self._account_status: str = "INITIALIZING"
        self._account_email: str = ""
        self._status_message: str = ""
        self._google_status: str = ""
        self._unread_mail_count: int = 0
        self._unread_alert_count: int = 0
        self._has_urgent: bool = False
        self._focus_dnd: bool = False
        self._is_compact: bool = False
        self._reader_open: bool = False
        self._reply_open: bool = False
        self._selected_mail: dict[str, Any] = {}
        self._images_revealed_uids: set[str] = set()
        self._images_hidden_uids: set[str] = set()
        self._mail_items: list[dict[str, Any]] = []
        self._alert_items: list[dict[str, Any]] = []
        self._pager_slots: list[dict[str, Any]] = []

    def _schedule(self, coro: Any) -> None:
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(coro)
        except RuntimeError:
            # No running event loop (e.g., synchronous QML smoke test); close unawaited coro cleanly
            if asyncio.iscoroutine(coro):
                coro.close()

    @Property(str, notify=stateChanged)
    def activeTab(self) -> str:  # noqa: N802
        return self._active_tab

    @Property(bool, notify=stateChanged)
    def setupRequired(self) -> bool:  # noqa: N802
        return self._setup_required

    @Property(str, notify=stateChanged)
    def accountStatus(self) -> str:  # noqa: N802
        return self._account_status

    @Property(str, notify=stateChanged)
    def accountEmail(self) -> str:  # noqa: N802
        return self._account_email

    @Property(str, notify=stateChanged)
    def statusMessage(self) -> str:  # noqa: N802
        return self._status_message

    @Property(str, notify=stateChanged)
    def googleStatus(self) -> str:  # noqa: N802
        return self._google_status

    @Property(int, notify=stateChanged)
    def unreadMailCount(self) -> int:  # noqa: N802
        return self._unread_mail_count

    @Property(int, notify=stateChanged)
    def unreadAlertCount(self) -> int:  # noqa: N802
        return self._unread_alert_count

    @Property(int, notify=stateChanged)
    def totalUnreadCount(self) -> int:  # noqa: N802
        return self._unread_mail_count + self._unread_alert_count

    @Property(bool, notify=stateChanged)
    def hasUrgent(self) -> bool:  # noqa: N802
        return self._has_urgent

    @Property(bool, notify=dndChanged)
    def focusDnd(self) -> bool:  # noqa: N802
        return self._focus_dnd

    @Property(bool, notify=compactChanged)
    def isCompact(self) -> bool:  # noqa: N802
        return self._is_compact

    @Property(bool, notify=readerChanged)
    def readerOpen(self) -> bool:  # noqa: N802
        return self._reader_open

    @Property(bool, notify=readerChanged)
    def replyOpen(self) -> bool:  # noqa: N802
        return self._reply_open

    @Property("QVariantMap", notify=readerChanged)
    def selectedMail(self) -> dict[str, Any]:  # noqa: N802
        return dict(self._selected_mail)

    @Property("QVariantList", notify=readerChanged)
    def selectedMailImages(self) -> list[str]:  # noqa: N802
        imgs = self._selected_mail.get("image_urls")
        return [str(u) for u in imgs if str(u).strip()] if isinstance(imgs, list) else []

    @Property(bool, notify=readerChanged)
    def selectedMailHasImages(self) -> bool:  # noqa: N802
        return len(self.selectedMailImages) > 0

    @Property(int, notify=readerChanged)
    def selectedMailImageCount(self) -> int:  # noqa: N802
        return len(self.selectedMailImages)

    @Property(bool, notify=readerChanged)
    def selectedMailSenderTrusted(self) -> bool:  # noqa: N802
        sender_email = str(self._selected_mail.get("sender_email") or "").strip().lower()
        return bool(sender_email and self._owner.is_sender_image_trusted(sender_email))

    @Property(bool, notify=readerChanged)
    def selectedMailShowImages(self) -> bool:  # noqa: N802
        if not self.selectedMailHasImages:
            return False
        uid = str(self._selected_mail.get("uid") or "")
        if uid and uid in self._images_hidden_uids:
            return False
        if uid and uid in self._images_revealed_uids:
            return True
        if bool(self._selected_mail.get("images_authorized", False)):
            return True
        return self.selectedMailSenderTrusted

    @Property("QVariantList", notify=mailListChanged)
    def mailItems(self) -> list[dict[str, Any]]:  # noqa: N802
        return list(self._mail_items)

    @Property("QVariantList", notify=alertListChanged)
    def alertItems(self) -> list[dict[str, Any]]:  # noqa: N802
        return list(self._alert_items)

    @Property("QVariantList", notify=pagerChanged)
    def pagerSlots(self) -> list[dict[str, Any]]:  # noqa: N802
        return list(self._pager_slots)

    def apply_snapshot(
        self,
        *,
        setup_required: bool,
        account_status: str,
        account_email: str,
        status_message: str,
        unread_mail: int,
        unread_alerts: int,
        has_urgent: bool,
        mail_items: list[dict[str, Any]],
        alert_items: list[dict[str, Any]],
        pager_slots: list[dict[str, Any]],
        google_status: str | None = None,
    ) -> None:
        self._setup_required = setup_required
        self._account_status = account_status
        self._account_email = account_email
        self._status_message = status_message
        if google_status is not None:
            self._google_status = google_status
        self._unread_mail_count = unread_mail
        self._unread_alert_count = unread_alerts
        self._has_urgent = has_urgent
        self._mail_items = mail_items
        self._alert_items = alert_items
        self._pager_slots = pager_slots

        self.stateChanged.emit()
        self.mailListChanged.emit()
        self.alertListChanged.emit()
        self.pagerChanged.emit()

    def set_focus_dnd_state(self, active: bool) -> None:
        if self._focus_dnd != active:
            self._focus_dnd = active
            self.dndChanged.emit()

    def set_compact_state(self, compact: bool) -> None:
        if self._is_compact != compact:
            self._is_compact = compact
            if compact and self._reader_open:
                self._reader_open = False
                self._reply_open = False
                self.readerChanged.emit()
            self.compactChanged.emit()

    def set_pager_slots(self, slots: list[dict[str, Any]]) -> None:
        self._pager_slots = slots
        self.pagerChanged.emit()

    @Slot(str)
    def selectTab(self, tab: str) -> None:  # noqa: N802
        norm = tab if tab in ("all", "mail", "alerts") else "all"
        if self._active_tab != norm:
            self._active_tab = norm
            self.stateChanged.emit()

    @Slot(str, str)
    def openMail(self, uid: str, accountId: str = "") -> None:  # noqa: N802
        for item in self._mail_items:
            if str(item.get("uid")) == str(uid) and (
                not accountId or item.get("account_id") == accountId
            ):
                self._selected_mail = dict(item)
                self._reader_open = True
                self._reply_open = False
                self.readerChanged.emit()
                return

    @Slot()
    def closeReader(self) -> None:  # noqa: N802
        if self._reader_open or self._reply_open:
            self._reader_open = False
            self._reply_open = False
            self.readerChanged.emit()

    @Slot()
    def showSelectedMailImages(self) -> None:  # noqa: N802
        uid = str(self._selected_mail.get("uid") or "")
        if uid:
            self._images_hidden_uids.discard(uid)
            self._images_revealed_uids.add(uid)
            self.readerChanged.emit()

    @Slot()
    def hideSelectedMailImages(self) -> None:  # noqa: N802
        uid = str(self._selected_mail.get("uid") or "")
        if uid:
            self._images_revealed_uids.discard(uid)
            self._images_hidden_uids.add(uid)
            self.readerChanged.emit()

    @Slot()
    def toggleSelectedMailImages(self) -> None:  # noqa: N802
        if not self.selectedMailHasImages:
            url = str(self._selected_mail.get("web_url") or "")
            if url:
                self.openMailUrl(url)
            return
        if self.selectedMailShowImages:
            self.hideSelectedMailImages()
        else:
            self.showSelectedMailImages()

    @Slot()
    def toggleTrustSelectedSenderImages(self) -> None:  # noqa: N802
        sender_email = str(self._selected_mail.get("sender_email") or "").strip().lower()
        if not sender_email or "@" not in sender_email:
            return
        currently_trusted = self._owner.is_sender_image_trusted(sender_email)
        self._owner.set_sender_image_trusted(sender_email, not currently_trusted)
        uid = str(self._selected_mail.get("uid") or "")
        if not currently_trusted:
            if uid:
                self._images_hidden_uids.discard(uid)
                self._images_revealed_uids.add(uid)
        self.readerChanged.emit()

    @Slot(bool)
    def setReplyOpen(self, openState: bool) -> None:  # noqa: N802
        if self._reply_open != bool(openState):
            self._reply_open = bool(openState)
            self.readerChanged.emit()

    @Slot(str, str)
    def markMailRead(self, uid: str, accountId: str = "") -> None:  # noqa: N802
        acc = accountId or str(self._selected_mail.get("account_id") or "primary")
        self._schedule(self._owner.mark_mail_read(acc, uid))

    @Slot(str, str)
    def archiveMail(self, uid: str, accountId: str = "") -> None:  # noqa: N802
        acc = accountId or str(self._selected_mail.get("account_id") or "primary")
        if self._selected_mail.get("uid") == uid:
            self.closeReader()
        self._schedule(self._owner.archive_mail(acc, uid))

    @Slot(str)
    def sendReply(self, body: str) -> None:  # noqa: N802
        if not body.strip() or not self._selected_mail:
            return
        acc = str(self._selected_mail.get("account_id") or "primary")
        to_addr = str(self._selected_mail.get("sender_email") or "")
        subject = str(self._selected_mail.get("subject") or "")
        msg_id = str(self._selected_mail.get("message_id") or "")
        self._reply_open = False
        self.readerChanged.emit()
        self._schedule(self._owner.send_reply(acc, to_addr, subject, body, msg_id or None))

    @Slot(int)
    def dismissNotification(self, notifId: int) -> None:  # noqa: N802
        self._schedule(self._owner.dismiss_notification(int(notifId)))

    @Slot(int)
    def markNotificationRead(self, notifId: int) -> None:  # noqa: N802
        self._schedule(self._owner.mark_notification_read(int(notifId)))

    @Slot()
    def clearNotifications(self) -> None:  # noqa: N802
        self._schedule(self._owner.clear_notifications())

    @Slot()
    def refresh(self) -> None:
        self._schedule(self._owner.refresh())

    @Slot()
    def signInWithGoogle(self) -> None:  # noqa: N802
        self._schedule(self._owner.sign_in_google())

    @Slot(str)
    def openMailUrl(self, url: str = "") -> None:  # noqa: N802
        target = (url or "").strip() or "https://mail.google.com/mail/u/0/#inbox"
        if not target.startswith(("https://", "http://")):
            return
        QDesktopServices.openUrl(QUrl(target))

    @Slot()
    def toggleDnd(self) -> None:  # noqa: N802
        self._schedule(self._owner.set_focus_dnd(not self._focus_dnd, broadcast=True))

    @Slot(bool)
    def setCompact(self, compact: bool) -> None:  # noqa: N802
        self.set_compact_state(bool(compact))

    @Slot(str)
    def selectSlot(self, widgetId: str) -> None:  # noqa: N802
        self._schedule(self._owner.daemon.slot_mutex.activate(widgetId, reason="manual"))

    @Slot(int)
    def cycleSlot(self, delta: int) -> None:  # noqa: N802
        self._schedule(self._owner.daemon.slot_mutex.cycle(int(delta)))


class MailboxWidgetService(BaseWidgetService):
    """Widget 08 lifecycle service coordinating IMAP IDLE, FreeDesktop notifications, and SlotMutex."""

    WIDGET_ID = "08_mailbox_notifications"

    def __init__(
        self,
        daemon: "CoreDaemon",
        notif_db_path: Path | str | None = None,
        accounts: list[str] | None = None,
        imap_factory: ImapClientFactory | None = None,
        enable_dbus: bool = True,
        google_oauth_runner: Callable[..., Any] | None = None,
    ) -> None:
        super().__init__(self.WIDGET_ID, daemon)
        configured_accounts = accounts
        if configured_accounts is None:
            mailbox_cfg = daemon.config.get("mailbox")
            if isinstance(mailbox_cfg, dict) and isinstance(mailbox_cfg.get("accounts"), list):
                configured_accounts = [str(a) for a in mailbox_cfg["accounts"] if str(a).strip()]
        self.imap_watcher = ImapAccountWatcher(
            secrets_vault=daemon.secrets_vault,
            accounts=configured_accounts or ["primary", "gmail"],
            imap_factory=imap_factory,
            on_state_change=self._on_imap_state_change,
            on_new_mail=self._on_new_mail,
            config_getter=lambda: self.daemon.config,
        )
        self.notif_listener = NotificationListener(
            db_path=notif_db_path,
            on_notification=self._on_notification,
            enable_dbus=enable_dbus,
        )
        self._google_oauth_runner = google_oauth_runner
        self._google_status: str = ""
        self._google_status_message: str = ""
        self._browser_mail_connected: bool = False
        self._browser_mail_signed_in: bool = False
        self._browser_mail_email: str = ""
        self._browser_mail_error: str = ""
        self._browser_mail_source: str = ""
        self._browser_mail_unread_total: int = 0
        self._browser_mail_messages: dict[str, MailMessage] = {}
        self._browser_mail_read_uids: set[str] = set()
        self._browser_mail_archived_uids: set[str] = set()
        self._browser_mail_seen_uids: set[str] = set()
        self._browser_mail_initialized: bool = False
        self._trusted_image_senders: set[str] = self._load_trusted_image_senders()
        self._manual_dnd: bool = self._load_manual_dnd_preference()
        self._pomodoro_dnd: bool = False
        self.bridge = MailboxService(self)
        if self._manual_dnd:
            self.notif_listener.set_focus_dnd(True)
            self.bridge.set_focus_dnd_state(True)
        self._unsubscribers: list[Callable[[], None]] = []

    def _load_manual_dnd_preference(self) -> bool:
        stored = self.notif_listener.store.get_preference("manual_dnd")
        if stored is not None:
            return str(stored).strip().lower() in ("1", "true", "yes", "on")
        return False

    def _effective_dnd(self) -> bool:
        return bool(self._manual_dnd or self._pomodoro_dnd)

    def _apply_effective_dnd(self) -> bool:
        effective = self._effective_dnd()
        self.notif_listener.set_focus_dnd(effective)
        self.bridge.set_focus_dnd_state(effective)
        self.daemon.slot_mutex.set_focus_dnd(effective)
        return effective

    def _load_trusted_image_senders(self) -> set[str]:
        trusted = set(self.notif_listener.store.list_trusted_image_senders())
        mailbox_cfg = self.daemon.config.get("mailbox")
        if isinstance(mailbox_cfg, dict):
            raw = mailbox_cfg.get("trusted_image_senders")
            if isinstance(raw, list):
                for addr in raw:
                    clean = str(addr or "").strip().lower()
                    if clean and "@" in clean:
                        trusted.add(clean)
        return trusted

    def is_sender_image_trusted(self, sender_email: str) -> bool:
        clean = (sender_email or "").strip().lower()
        return bool(clean and clean in self._trusted_image_senders)

    def set_sender_image_trusted(self, sender_email: str, trusted: bool) -> bool:
        clean = (sender_email or "").strip().lower()
        if not clean or "@" not in clean:
            return False
        self.notif_listener.store.set_trusted_image_sender(clean, trusted)
        if trusted:
            self._trusted_image_senders.add(clean)
        else:
            self._trusted_image_senders.discard(clean)
        return True

    def get_qml_context_objects(self) -> dict[str, Any]:
        return {"MailboxService": self.bridge}

    async def start(self) -> None:
        self._unsubscribers.append(
            self.daemon.ipc_bus.subscribe("focus_dnd", self._handle_focus_dnd_event)
        )
        self._unsubscribers.append(
            self.daemon.ipc_bus.subscribe("slot_changed", self._handle_slot_changed_event)
        )
        self._unsubscribers.append(
            self.daemon.ipc_bus.subscribe("layout_cmd", self._handle_layout_cmd_event)
        )
        self._unsubscribers.append(
            self.daemon.ipc_bus.subscribe("action", self._handle_ipc_action_event)
        )
        self._unsubscribers.append(
            self.daemon.ipc_bus.subscribe("browser_mail_updated", self._handle_browser_mail_updated)
        )

        await self.notif_listener.start()
        await self.imap_watcher.start()
        effective_dnd = self._apply_effective_dnd()
        if effective_dnd:
            await self.daemon.ipc_bus.publish(
                "focus_dnd",
                {"active": True, "source": self.WIDGET_ID},
            )
        await self.daemon.ipc_bus.publish("browser_mail_refresh", {"source": self.WIDGET_ID})
        await self._sync_state()

    async def stop(self) -> None:
        for unsub in self._unsubscribers:
            try:
                unsub()
            except Exception:
                pass
        self._unsubscribers.clear()
        await self.imap_watcher.stop()
        await self.notif_listener.stop()

    async def _handle_focus_dnd_event(self, _topic: str, payload: dict[str, Any]) -> None:
        if payload.get("source") == self.WIDGET_ID:
            return
        active = bool(payload.get("active", False))
        await self.set_focus_dnd(active, broadcast=False, persist=False)

    async def _handle_slot_changed_event(self, _topic: str, payload: dict[str, Any]) -> None:
        pager = payload.get("pager")
        if isinstance(pager, dict) and isinstance(pager.get("slots"), list):
            self.bridge.set_pager_slots(list(pager["slots"]))
        else:
            self.bridge.set_pager_slots(self.daemon.slot_mutex.get_pager_state()["slots"])

    async def _handle_layout_cmd_event(self, _topic: str, payload: dict[str, Any]) -> None:
        if payload.get("widget_id") != self.WIDGET_ID:
            return
        mode = str(payload.get("mode", ""))
        if mode in ("mini_tucked", "compact"):
            self.bridge.set_compact_state(True)
        elif mode == "expanded":
            self.bridge.set_compact_state(False)

    async def _handle_ipc_action_event(self, _topic: str, payload: dict[str, Any]) -> None:
        if not isinstance(payload, dict) or payload.get("widget_id") != self.WIDGET_ID:
            return
        act = str(payload.get("action") or "").strip()
        args = payload.get("args") if isinstance(payload.get("args"), dict) else {}
        if act:
            await self.handle_action(act, args)

    async def _handle_browser_mail_updated(self, _topic: str, payload: dict[str, Any]) -> None:
        if not isinstance(payload, dict):
            return
        self._browser_mail_connected = bool(payload.get("connected", True))
        self._browser_mail_signed_in = bool(payload.get("signedIn", False))
        self._browser_mail_email = str(payload.get("email") or "").strip()
        self._browser_mail_error = str(payload.get("error") or "").strip()
        self._browser_mail_source = str(payload.get("source") or "atom").strip()
        try:
            self._browser_mail_unread_total = max(0, int(payload.get("unreadCount", 0) or 0))
        except (TypeError, ValueError):
            self._browser_mail_unread_total = 0

        raw_msgs = payload.get("messages")
        next_messages: dict[str, MailMessage] = {}
        new_unread_msgs: list[MailMessage] = []

        if isinstance(raw_msgs, list):
            for idx, item in enumerate(raw_msgs):
                if not isinstance(item, dict):
                    continue
                uid = str(item.get("uid") or f"gm_{idx}").strip()
                if not uid:
                    continue
                try:
                    received_at = float(item.get("receivedAt") or time.time())
                except (TypeError, ValueError):
                    received_at = time.time()

                archived = uid in self._browser_mail_archived_uids
                unread = bool(item.get("unread", True)) and not archived and (uid not in self._browser_mail_read_uids)
                body = str(item.get("body") or item.get("preview") or "").strip()
                preview = str(item.get("preview") or body).strip()[:140]
                raw_imgs = item.get("imageUrls")
                image_urls = (
                    [
                        str(u).strip()
                        for u in raw_imgs[:12]
                        if str(u or "").strip().startswith(("https://", "http://", "data:image/"))
                    ]
                    if isinstance(raw_imgs, list)
                    else []
                )
                images_auth = bool(item.get("imagesAuthorized", False))
                sender_email_str = str(item.get("senderEmail") or "").strip()
                if images_auth and sender_email_str and "@" in sender_email_str:
                    self.set_sender_image_trusted(sender_email_str, True)

                msg = MailMessage(
                    uid=uid,
                    account_id="browser_gmail",
                    sender=str(item.get("sender") or "Unknown Sender").strip(),
                    sender_email=sender_email_str,
                    subject=str(item.get("subject") or "(No Subject)").strip(),
                    preview=preview,
                    body=body,
                    received_at=received_at,
                    unread=unread,
                    urgent=bool(item.get("urgent", False)),
                    archived=archived,
                    message_id="",
                    web_url=str(item.get("url") or "https://mail.google.com/mail/u/0/#inbox").strip(),
                    image_urls=image_urls,
                    images_authorized=images_auth,
                )
                next_messages[uid] = msg
                if self._browser_mail_initialized and unread and uid not in self._browser_mail_seen_uids:
                    new_unread_msgs.append(msg)
                self._browser_mail_seen_uids.add(uid)

        self._browser_mail_messages = next_messages
        if self._browser_mail_signed_in:
            self._browser_mail_initialized = True

        await self._sync_state()
        if new_unread_msgs:
            newest = max(new_unread_msgs, key=lambda m: m.received_at)
            await self._on_new_mail(newest)

    async def _on_imap_state_change(self, _state: AccountState) -> None:
        await self._sync_state()

    async def _on_new_mail(self, msg: MailMessage) -> None:
        await self._sync_state()
        if msg.urgent:
            self.bridge.toastRequested.emit(msg.sender, msg.subject, int(Urgency.CRITICAL))
        await self.daemon.slot_mutex.preempt_temporarily(
            self.WIDGET_ID,
            duration_s=8.0,
            urgent=msg.urgent,
        )

    async def _on_notification(self, record: NotificationRecord, popup_allowed: bool) -> None:
        await self._sync_state()
        if popup_allowed:
            self.bridge.toastRequested.emit(
                f"{record.app_name}: {record.summary}",
                record.body,
                int(record.urgency),
            )
            await self.daemon.slot_mutex.preempt_temporarily(
                self.WIDGET_ID,
                duration_s=8.0,
                urgent=int(record.urgency) >= int(Urgency.CRITICAL),
            )

    async def set_focus_dnd(
        self,
        active: bool,
        broadcast: bool = False,
        persist: bool | None = None,
    ) -> None:
        should_persist = bool(broadcast) if persist is None else bool(persist)
        desired = bool(active)
        if should_persist:
            self._manual_dnd = desired
            if not desired:
                # Explicit unmute by the user overrides any active temporary focus DND too
                self._pomodoro_dnd = False
            self.notif_listener.store.set_preference("manual_dnd", "1" if self._manual_dnd else "0")
        else:
            self._pomodoro_dnd = desired

        effective = self._apply_effective_dnd()
        if broadcast:
            await self.daemon.ipc_bus.publish(
                "focus_dnd",
                {"active": effective, "source": self.WIDGET_ID},
            )

    async def _sync_state(self) -> None:
        browser_visible = [
            m for m in self._browser_mail_messages.values() if not m.archived
        ]
        browser_unread_msgs = sum(1 for m in browser_visible if m.unread)
        locally_cleared = sum(
            1
            for uid in self._browser_mail_messages
            if uid in self._browser_mail_read_uids or uid in self._browser_mail_archived_uids
        )
        browser_unread = (
            max(browser_unread_msgs, max(0, self._browser_mail_unread_total - locally_cleared))
            if self._browser_mail_signed_in
            else 0
        )

        unread_mail = self.imap_watcher.unread_count() + browser_unread
        unread_alerts = self.notif_listener.store.unread_count()
        total_unread = unread_mail + unread_alerts
        urgent = (
            self.imap_watcher.has_urgent_unread()
            or any(m.unread and m.urgent for m in browser_visible)
            or self.notif_listener.store.has_urgent_unread()
        )

        pager = self.daemon.slot_mutex.set_badge(self.WIDGET_ID, total_unread, urgent=urgent)
        states = list(self.imap_watcher.get_account_states().values())
        primary_state = next(
            (s for s in states if s.status != "SETUP_REQUIRED"),
            states[0] if states else AccountState(account_id="primary", status="SETUP_REQUIRED"),
        )
        imap_setup_required = self.imap_watcher.is_setup_required()
        setup_required = imap_setup_required and not self._browser_mail_signed_in

        account_status = primary_state.status
        account_email = primary_state.email
        effective_google_status = self._google_status
        status_message = primary_state.error_message

        if self._browser_mail_signed_in and imap_setup_required:
            account_status = "BROWSER_BRIDGE"
            account_email = self._browser_mail_email or "Gmail (Browser Extension)"
            effective_google_status = "BROWSER_BRIDGE"
            status_message = ""
        elif self._browser_mail_connected and not self._browser_mail_signed_in and setup_required and self._browser_mail_error:
            status_message = self._browser_mail_error

        if self._google_status_message and (
            setup_required or self._google_status in ("CLIENT_ID_REQUIRED", "SIGNING_IN", "ERROR", "AUTH_ERROR", "TIMEOUT")
        ):
            status_message = self._google_status_message

        now = time.time()
        combined_mail = list(self.imap_watcher.get_messages()) + browser_visible
        combined_mail.sort(key=lambda m: (m.unread, m.received_at), reverse=True)
        mail_items = []
        for m in combined_mail:
            d = m.to_dict()
            d["relative_time"] = format_relative_time(m.received_at, now=now)
            mail_items.append(d)

        alert_items = []
        for n in self.notif_listener.store.list_recent(limit=30):
            d = n.to_dict()
            d["relative_time"] = format_relative_time(n.timestamp, now=now)
            alert_items.append(d)

        self.bridge.apply_snapshot(
            setup_required=setup_required,
            account_status=account_status,
            account_email=account_email,
            status_message=status_message,
            unread_mail=unread_mail,
            unread_alerts=unread_alerts,
            has_urgent=urgent,
            mail_items=mail_items,
            alert_items=alert_items,
            pager_slots=list(pager.get("slots", [])),
            google_status=effective_google_status,
        )

        await self.daemon.ipc_bus.push_state_update(
            self.WIDGET_ID,
            {
                "unread_count": total_unread,
                "unread_mail": unread_mail,
                "unread_alerts": unread_alerts,
                "urgent": urgent,
                "setup_required": setup_required,
                "account_status": account_status,
                "google_status": effective_google_status,
                "focus_dnd": self.notif_listener.focus_dnd,
            },
        )

    async def mark_mail_read(self, account_id: str, uid: str) -> bool:
        if account_id == "browser_gmail":
            msg = self._browser_mail_messages.get(str(uid))
            if msg is None:
                return False
            msg.unread = False
            self._browser_mail_read_uids.add(str(uid))
            await self._sync_state()
            return True
        ok = await self.imap_watcher.mark_read(account_id, uid)
        await self._sync_state()
        return ok

    async def archive_mail(self, account_id: str, uid: str) -> bool:
        if account_id == "browser_gmail":
            msg = self._browser_mail_messages.get(str(uid))
            if msg is None:
                return False
            msg.archived = True
            msg.unread = False
            self._browser_mail_archived_uids.add(str(uid))
            await self._sync_state()
            return True
        ok = await self.imap_watcher.archive_message(account_id, uid)
        await self._sync_state()
        return ok

    async def send_reply(
        self,
        account_id: str,
        to_addr: str,
        subject: str,
        body: str,
        in_reply_to: str | None = None,
    ) -> dict[str, Any]:
        return await self.imap_watcher.send_reply(
            account_id=account_id,
            to_addr=to_addr,
            subject=subject,
            body=body,
            in_reply_to=in_reply_to,
        )

    async def dismiss_notification(self, notif_id: int) -> bool:
        ok = self.notif_listener.store.dismiss(notif_id)
        await self._sync_state()
        return ok

    async def mark_notification_read(self, notif_id: int) -> bool:
        ok = self.notif_listener.store.mark_read(notif_id)
        await self._sync_state()
        return ok

    async def clear_notifications(self) -> int:
        cleared = self.notif_listener.store.clear_all()
        await self._sync_state()
        return cleared

    async def refresh(self) -> None:
        await self.daemon.ipc_bus.publish("browser_mail_refresh", {"source": self.WIDGET_ID})
        await self.imap_watcher.refresh_now()
        await self._sync_state()

    async def sign_in_google(self) -> dict[str, Any]:
        """Launch Google OAuth2 browser sign-in flow for Gmail & YouTube (no KWallet)."""
        self._google_status = "SIGNING_IN"
        self._google_status_message = "Complete Google Sign-In in your browser..."
        await self._sync_state()

        runner = self._google_oauth_runner or run_google_oauth_flow
        result = await runner(self.daemon.secrets_vault, config=self.daemon.config)
        if result.get("ok"):
            self._google_status = "READY"
            email = str(result.get("email") or "").strip()
            self._google_status_message = (
                f"Signed in as {email}" if email else "Signed in with Google"
            )
            await self.imap_watcher.ensure_account("gmail")
            await self.imap_watcher.refresh_now()
            await self._sync_state()
            return result

        self._google_status = str(result.get("status") or "ERROR")
        self._google_status_message = str(result.get("error") or "Google Sign-In failed.")
        if self._google_status == "CLIENT_ID_REQUIRED":
            self.bridge.toastRequested.emit("Google Sign-In", self._google_status_message, 1)
        await self._sync_state()
        return result

    async def handle_action(self, action: str, args: dict[str, Any]) -> Any:
        if action == "mark_read":
            ok = await self.mark_mail_read(
                str(args.get("account_id", "primary")),
                str(args.get("uid", "")),
            )
            return {"ok": ok}
        if action == "archive":
            ok = await self.archive_mail(
                str(args.get("account_id", "primary")),
                str(args.get("uid", "")),
            )
            return {"ok": ok}
        if action == "reply":
            return await self.send_reply(
                account_id=str(args.get("account_id", "primary")),
                to_addr=str(args.get("to", "")),
                subject=str(args.get("subject", "")),
                body=str(args.get("body", "")),
                in_reply_to=args.get("in_reply_to"),
            )
        if action == "dismiss_notification":
            ok = await self.dismiss_notification(int(args.get("id", 0)))
            return {"ok": ok}
        if action == "mark_notification_read":
            ok = await self.mark_notification_read(int(args.get("id", 0)))
            return {"ok": ok}
        if action == "clear_notifications":
            cleared = await self.clear_notifications()
            return {"ok": True, "cleared": cleared}
        if action == "refresh":
            await self.refresh()
            return {"ok": True}
        if action == "sign_in_google":
            return await self.sign_in_google()
        if action == "select_tab":
            self.bridge.selectTab(str(args.get("tab", "all")))
            return {"ok": True}
        if action == "open_mail":
            self.bridge.openMail(str(args.get("uid", "")), str(args.get("account_id", "")))
            return {"ok": True}
        if action == "close_reader":
            self.bridge.closeReader()
            return {"ok": True}
        if action == "toggle_dnd":
            await self.set_focus_dnd(not self.notif_listener.focus_dnd, broadcast=True)
            return {"ok": True, "focus_dnd": self.notif_listener.focus_dnd}
        return await super().handle_action(action, args)
