"""Passive org.freedesktop.Notifications D-Bus listener + SQLite history store."""
from __future__ import annotations

import asyncio
import logging
import sqlite3
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import IntEnum
from pathlib import Path
from typing import Any

from core.paths import AppPaths

logger = logging.getLogger(__name__)


class Urgency(IntEnum):
    """FreeDesktop Desktop Notifications urgency levels."""

    LOW = 0
    NORMAL = 1
    CRITICAL = 2


@dataclass
class NotificationRecord:
    id: int
    app_name: str
    summary: str
    body: str
    app_icon: str = ""
    urgency: int = int(Urgency.NORMAL)
    timestamp: float = 0.0
    read: bool = False
    dismissed: bool = False
    suppressed_by_dnd: bool = False
    replaces_id: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "app_name": self.app_name,
            "summary": self.summary,
            "body": self.body,
            "app_icon": self.app_icon,
            "urgency": int(self.urgency),
            "is_critical": int(self.urgency) >= int(Urgency.CRITICAL),
            "timestamp": self.timestamp,
            "read": self.read,
            "dismissed": self.dismissed,
            "suppressed_by_dnd": self.suppressed_by_dnd,
            "replaces_id": self.replaces_id,
        }


class NotificationHistoryStore:
    """SQLite-backed notification archive (supports ':memory:' or file path)."""

    def __init__(self, db_path: Path | str | None = None) -> None:
        if db_path is None:
            resolved: Path | str = AppPaths.user_data_dir() / "notifications.db"
        else:
            resolved = db_path
        self.db_path = resolved
        if isinstance(resolved, Path):
            resolved.parent.mkdir(parents=True, exist_ok=True)
        elif resolved != ":memory:":
            Path(resolved).parent.mkdir(parents=True, exist_ok=True)

        self._conn = sqlite3.connect(str(resolved), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS notifications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                app_name TEXT NOT NULL,
                summary TEXT NOT NULL,
                body TEXT NOT NULL,
                app_icon TEXT NOT NULL DEFAULT '',
                urgency INTEGER NOT NULL DEFAULT 1,
                timestamp REAL NOT NULL,
                read INTEGER NOT NULL DEFAULT 0,
                dismissed INTEGER NOT NULL DEFAULT 0,
                suppressed_by_dnd INTEGER NOT NULL DEFAULT 0,
                replaces_id INTEGER NOT NULL DEFAULT 0
            )
            """
        )
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS trusted_image_senders (
                sender_email TEXT PRIMARY KEY,
                added_at REAL NOT NULL
            )
            """
        )
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS mailbox_preferences (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at REAL NOT NULL
            )
            """
        )
        self._conn.commit()

    def get_preference(self, key: str, default: str | None = None) -> str | None:
        clean_key = str(key or "").strip()
        if not clean_key:
            return default
        row = self._conn.execute(
            "SELECT value FROM mailbox_preferences WHERE key = ?",
            (clean_key,),
        ).fetchone()
        if row is None:
            return default
        return str(row["value"])

    def set_preference(self, key: str, value: str) -> None:
        clean_key = str(key or "").strip()
        if not clean_key:
            return
        self._conn.execute(
            """
            INSERT INTO mailbox_preferences (key, value, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET
                value = excluded.value,
                updated_at = excluded.updated_at
            """,
            (clean_key, str(value), time.time()),
        )
        self._conn.commit()

    def list_trusted_image_senders(self) -> set[str]:
        rows = self._conn.execute("SELECT sender_email FROM trusted_image_senders").fetchall()
        return {str(r["sender_email"]).strip().lower() for r in rows if r["sender_email"]}

    def set_trusted_image_sender(self, sender_email: str, trusted: bool) -> bool:
        clean = (sender_email or "").strip().lower()
        if not clean or "@" not in clean:
            return False
        if trusted:
            self._conn.execute(
                """
                INSERT INTO trusted_image_senders (sender_email, added_at)
                VALUES (?, ?)
                ON CONFLICT(sender_email) DO UPDATE SET added_at = excluded.added_at
                """,
                (clean, time.time()),
            )
        else:
            self._conn.execute(
                "DELETE FROM trusted_image_senders WHERE sender_email = ?",
                (clean,),
            )
        self._conn.commit()
        return True

    def add(
        self,
        app_name: str,
        summary: str,
        body: str,
        urgency: int = Urgency.NORMAL,
        app_icon: str = "",
        suppressed_by_dnd: bool = False,
        replaces_id: int = 0,
        timestamp: float | None = None,
    ) -> NotificationRecord:
        ts = timestamp if timestamp is not None else time.time()
        cur = self._conn.execute(
            """
            INSERT INTO notifications
                (app_name, summary, body, app_icon, urgency, timestamp, read, dismissed, suppressed_by_dnd, replaces_id)
            VALUES (?, ?, ?, ?, ?, ?, 0, 0, ?, ?)
            """,
            (
                app_name,
                summary,
                body,
                app_icon,
                int(urgency),
                ts,
                1 if suppressed_by_dnd else 0,
                int(replaces_id),
            ),
        )
        self._conn.commit()
        row_id = int(cur.lastrowid or 0)
        return NotificationRecord(
            id=row_id,
            app_name=app_name,
            summary=summary,
            body=body,
            app_icon=app_icon,
            urgency=int(urgency),
            timestamp=ts,
            read=False,
            dismissed=False,
            suppressed_by_dnd=suppressed_by_dnd,
            replaces_id=int(replaces_id),
        )

    def list_recent(
        self, limit: int = 50, include_dismissed: bool = False
    ) -> list[NotificationRecord]:
        where = "" if include_dismissed else "WHERE dismissed = 0"
        rows = self._conn.execute(
            f"""
            SELECT id, app_name, summary, body, app_icon, urgency, timestamp,
                   read, dismissed, suppressed_by_dnd, replaces_id
            FROM notifications
            {where}
            ORDER BY timestamp DESC, id DESC
            LIMIT ?
            """,
            (int(limit),),
        ).fetchall()
        return [self._row_to_record(r) for r in rows]

    def mark_read(self, notif_id: int) -> bool:
        cur = self._conn.execute(
            "UPDATE notifications SET read = 1 WHERE id = ?", (int(notif_id),)
        )
        self._conn.commit()
        return cur.rowcount > 0

    def dismiss(self, notif_id: int) -> bool:
        cur = self._conn.execute(
            "UPDATE notifications SET dismissed = 1, read = 1 WHERE id = ?",
            (int(notif_id),),
        )
        self._conn.commit()
        return cur.rowcount > 0

    def clear_all(self) -> int:
        cur = self._conn.execute(
            "UPDATE notifications SET dismissed = 1, read = 1 WHERE dismissed = 0"
        )
        self._conn.commit()
        return int(cur.rowcount)

    def unread_count(self) -> int:
        row = self._conn.execute(
            "SELECT COUNT(*) AS cnt FROM notifications WHERE dismissed = 0 AND read = 0"
        ).fetchone()
        return int(row["cnt"]) if row else 0

    def has_urgent_unread(self) -> bool:
        row = self._conn.execute(
            """
            SELECT 1 FROM notifications
            WHERE dismissed = 0 AND read = 0 AND urgency >= ?
            LIMIT 1
            """,
            (int(Urgency.CRITICAL),),
        ).fetchone()
        return row is not None

    def close(self) -> None:
        try:
            self._conn.close()
        except Exception:
            pass

    @staticmethod
    def _row_to_record(row: sqlite3.Row) -> NotificationRecord:
        return NotificationRecord(
            id=int(row["id"]),
            app_name=str(row["app_name"]),
            summary=str(row["summary"]),
            body=str(row["body"]),
            app_icon=str(row["app_icon"]),
            urgency=int(row["urgency"]),
            timestamp=float(row["timestamp"]),
            read=bool(row["read"]),
            dismissed=bool(row["dismissed"]),
            suppressed_by_dnd=bool(row["suppressed_by_dnd"]),
            replaces_id=int(row["replaces_id"]),
        )


NotificationCallback = Callable[[NotificationRecord, bool], Awaitable[None] | None]


def extract_urgency_from_hints(hints: dict[str, Any] | None) -> int:
    """Extract FreeDesktop urgency byte/int from D-Bus notification hints."""
    if not hints:
        return int(Urgency.NORMAL)
    raw = hints.get("urgency")
    if raw is None:
        return int(Urgency.NORMAL)
    val = getattr(raw, "value", raw)
    try:
        num = int(val)
    except (TypeError, ValueError):
        return int(Urgency.NORMAL)
    return max(int(Urgency.LOW), min(int(Urgency.CRITICAL), num))


class NotificationListener:
    """Passive org.freedesktop.Notifications listener with Focus DND filtering."""

    def __init__(
        self,
        db_path: Path | str | None = None,
        on_notification: NotificationCallback | None = None,
        enable_dbus: bool = True,
    ) -> None:
        self.store = NotificationHistoryStore(db_path=db_path)
        self._on_notification = on_notification
        self._enable_dbus = enable_dbus
        self._focus_dnd: bool = False
        self._bus: Any = None
        self._dbus_connected: bool = False
        self._monitor_mode: bool = False
        self._bg_tasks: set[asyncio.Task[Any]] = set()

    @property
    def focus_dnd(self) -> bool:
        return self._focus_dnd

    @property
    def dbus_connected(self) -> bool:
        return self._dbus_connected

    def set_focus_dnd(self, active: bool) -> None:
        self._focus_dnd = bool(active)

    def is_popup_allowed(self, urgency: int) -> bool:
        """Return True if a popup banner may display; CRITICAL (2) bypasses Focus DND."""
        if not self._focus_dnd:
            return True
        return int(urgency) >= int(Urgency.CRITICAL)

    async def start(self) -> None:
        if not self._enable_dbus:
            return
        await self._connect_dbus()

    async def stop(self) -> None:
        for task in list(self._bg_tasks):
            if not task.done():
                task.cancel()
        self._bg_tasks.clear()
        if self._bus is not None:
            try:
                self._bus.disconnect()
            except Exception:
                pass
            self._bus = None
        self._dbus_connected = False
        self.store.close()

    async def _connect_dbus(self) -> None:
        try:
            from dbus_next import BusType, Message
            from dbus_next.aio import MessageBus
        except ImportError:
            logger.info("dbus-next unavailable; running notification listener in passive mode")
            return

        try:
            bus = await MessageBus(bus_type=BusType.SESSION).connect()
        except Exception as exc:
            logger.info("Session D-Bus unavailable (%s); continuing in headless mode", exc)
            return

        self._bus = bus
        self._monitor_mode = False
        bus.add_message_handler(self._handle_dbus_message)

        subscribed = False
        monitor_rule = "type='method_call',interface='org.freedesktop.Notifications',member='Notify'"

        # 1. Preferred path for dbus-broker (Arch / Plasma 6) and modern dbus-daemon:
        #    org.freedesktop.DBus.Monitoring.BecomeMonitor on a dedicated connection.
        #    (dbus-broker accepts AddMatch with eavesdrop='true' silently but delivers 0 messages.)
        try:
            mon_reply = await bus.call(
                Message(
                    destination="org.freedesktop.DBus",
                    path="/org/freedesktop/DBus",
                    interface="org.freedesktop.DBus.Monitoring",
                    member="BecomeMonitor",
                    signature="asu",
                    body=[[monitor_rule], 0],
                )
            )
            if mon_reply is None or mon_reply.message_type.name != "ERROR":
                self._monitor_mode = True
                subscribed = True
                logger.info("Listening passively to org.freedesktop.Notifications via BecomeMonitor")
        except Exception as exc:
            logger.debug("D-Bus BecomeMonitor unavailable (%s); falling back to AddMatch", exc)

        # 2. Legacy dbus-daemon fallback via AddMatch eavesdrop
        if not subscribed:
            match_rules = [
                f"eavesdrop='true',{monitor_rule}",
                monitor_rule,
            ]
            for rule in match_rules:
                try:
                    reply = await bus.call(
                        Message(
                            destination="org.freedesktop.DBus",
                            path="/org/freedesktop/DBus",
                            interface="org.freedesktop.DBus",
                            member="AddMatch",
                            signature="s",
                            body=[rule],
                        )
                    )
                    if reply is None or reply.message_type.name != "ERROR":
                        subscribed = True
                        logger.info("Listening passively to org.freedesktop.Notifications via AddMatch")
                        break
                except Exception:
                    continue

        if subscribed:
            self._dbus_connected = True
        else:
            logger.debug("Could not register D-Bus listener for notifications; passive mode")

    def _handle_dbus_message(self, msg: Any) -> bool:
        try:
            from dbus_next import MessageType

            if msg.message_type != MessageType.METHOD_CALL:
                return False

            if (
                msg.interface != "org.freedesktop.Notifications"
                or msg.member != "Notify"
            ):
                # CRITICAL: In BecomeMonitor mode, NEVER let dbus-next send an
                # UNKNOWN_METHOD error reply on the monitor socket (dbus-broker
                # disconnects any monitor that transmits a message).
                return self._monitor_mode

            body = msg.body or []
            if len(body) < 7:
                return True
            app_name = str(body[0] or "System")
            replaces_id = int(body[1] or 0)
            app_icon = str(body[2] or "")
            summary = str(body[3] or "")
            notif_body = str(body[4] or "")
            if not summary.strip() and not notif_body.strip():
                return True
            hints = body[6] if isinstance(body[6], dict) else {}
            urgency = extract_urgency_from_hints(hints)
            task = asyncio.create_task(
                self.ingest_notification(
                    app_name=app_name,
                    summary=summary,
                    body=notif_body,
                    urgency=urgency,
                    app_icon=app_icon,
                    replaces_id=replaces_id,
                )
            )
            self._bg_tasks.add(task)
            task.add_done_callback(self._bg_tasks.discard)
            return True
        except Exception:
            logger.debug("Malformed D-Bus notification message ignored", exc_info=True)
            return self._monitor_mode

    async def ingest_notification(
        self,
        app_name: str,
        summary: str,
        body: str = "",
        urgency: int = Urgency.NORMAL,
        app_icon: str = "",
        replaces_id: int = 0,
    ) -> tuple[NotificationRecord, bool]:
        """Archive notification and evaluate Focus DND popup suppression."""
        popup_allowed = self.is_popup_allowed(urgency)
        suppressed = self._focus_dnd and not popup_allowed
        record = self.store.add(
            app_name=app_name,
            summary=summary,
            body=body,
            urgency=int(urgency),
            app_icon=app_icon,
            suppressed_by_dnd=suppressed,
            replaces_id=replaces_id,
        )
        if self._on_notification is not None:
            try:
                res = self._on_notification(record, popup_allowed)
                if asyncio.iscoroutine(res):
                    await res
            except Exception:
                logger.exception("Error in notification callback")
        return record, popup_allowed
