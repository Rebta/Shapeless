"""KDE Plasma 6 Global Shortcuts Manager via org.kde.kglobalaccel D-Bus."""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from core.paths import load_design_tokens

logger = logging.getLogger(__name__)

ShortcutCallback = Callable[[str], Awaitable[None] | None]


def _parse_qt_key_sequence(seq: str) -> int:
    """Convert a Qt shortcut string (e.g. 'Meta+F1', 'Meta+Comma') to Qt key int."""
    normalized = (
        seq.strip()
        .replace("+Comma", "+,")
        .replace("+Period", "+.")
        .replace("+Semicolon", "+;")
    )
    try:
        from PySide6.QtGui import QKeySequence

        ks = QKeySequence.fromString(normalized)
        if ks.count() > 0:
            comb = ks[0]
            val = int(comb.toCombined())
            if val != 0x01FFFFFF:
                return val
    except Exception:
        pass
    return 0


@dataclass
class RegisteredShortcut:
    action_id: str
    friendly_name: str
    key_sequence: str


class GlobalKeybindManager:
    """Registers global KDE Wayland shortcuts on ``org.kde.kglobalaccel``.

    Uses ``dbus-next`` when installed and connected to a live KDE session bus;
    degrades cleanly to an in-memory dispatch registry in headless test environments.
    """

    COMPONENT_ID = "smart-widgets"
    COMPONENT_FRIENDLY = "Smart Desktop Widget System"

    def __init__(self) -> None:
        self._shortcuts: dict[str, RegisteredShortcut] = {}
        self._callbacks: dict[str, ShortcutCallback] = {}
        self._bus: Any = None
        self._connected: bool = False

    @property
    def shortcuts(self) -> dict[str, RegisteredShortcut]:
        return dict(self._shortcuts)

    def load_defaults_from_tokens(self) -> None:
        tokens = load_design_tokens()
        defaults = tokens.get("default_global_keybinds", {})
        for action_id, seq in defaults.items():
            self.register_shortcut(action_id, action_id.replace("_", " ").title(), seq)

    def register_shortcut(
        self,
        action_id: str,
        friendly_name: str,
        key_sequence: str,
        callback: ShortcutCallback | None = None,
    ) -> None:
        self._shortcuts[action_id] = RegisteredShortcut(
            action_id=action_id,
            friendly_name=friendly_name,
            key_sequence=key_sequence,
        )
        if callback is not None:
            self._callbacks[action_id] = callback

    def bind_callback(self, action_id: str, callback: ShortcutCallback) -> None:
        self._callbacks[action_id] = callback

    async def trigger(self, action_id: str) -> bool:
        """Dispatch a shortcut callback (called by kglobalaccel signal or tests)."""
        cb = self._callbacks.get(action_id)
        if cb is None:
            return False
        res = cb(action_id)
        if asyncio.iscoroutine(res) or isinstance(res, Awaitable):
            await res
        return True

    async def _resolve_conflict_free_shortcut(
        self, iface: Any, action_id: str, seq: str
    ) -> tuple[str, int]:
        """Return (resolved_seq, key_code), falling back to Meta+Alt / Meta+Shift if claimed."""
        base = seq.strip()
        candidates: list[str] = [base]
        if base.startswith("Meta+") and "+" not in base[5:]:
            suffix = base[5:]
            candidates.extend(
                [f"Meta+Alt+{suffix}", f"Meta+Shift+{suffix}", f"Meta+Ctrl+{suffix}"]
            )

        for idx, cand in enumerate(candidates):
            kc = _parse_qt_key_sequence(cand)
            if not kc:
                continue
            try:
                owners = await iface.call_get_global_shortcuts_by_key(kc)
            except Exception:
                return cand, kc
            # Ignore ourselves and disabled KWin script actions (e.g. Krohnkite when off)
            active_conflicts = [
                (o[2], o[0])
                for o in owners
                if len(o) >= 3
                and o[2] != self.COMPONENT_ID
                and not str(o[0]).startswith("Krohnkite")
            ]
            if not active_conflicts:
                if idx > 0:
                    logger.info(
                        "Shortcut %s for %s conflicted on KDE; bound fallback %s",
                        base,
                        action_id,
                        cand,
                    )
                return cand, kc
        return base, _parse_qt_key_sequence(base)

    async def start(self) -> bool:
        """Bind registered shortcuts & listen for presses on org.kde.kglobalaccel D-Bus."""
        try:
            from dbus_next.aio import MessageBus  # type: ignore[import-not-found]
        except ImportError:
            logger.info("dbus-next not installed; GlobalKeybindManager running in local-only mode")
            return False

        try:
            self._bus = await MessageBus().connect()
            introspection = await self._bus.introspect("org.kde.kglobalaccel", "/kglobalaccel")
            proxy = self._bus.get_proxy_object(
                "org.kde.kglobalaccel", "/kglobalaccel", introspection
            )
            iface = proxy.get_interface("org.kde.KGlobalAccel")
            bound_summary: list[str] = []
            for sc in self._shortcuts.values():
                action_tuple = [
                    self.COMPONENT_ID,
                    sc.action_id,
                    self.COMPONENT_FRIENDLY,
                    sc.friendly_name,
                ]
                try:
                    await iface.call_do_register(action_tuple)
                    resolved_seq, key_code = await self._resolve_conflict_free_shortcut(
                        iface, sc.action_id, sc.key_sequence
                    )
                    if key_code:
                        try:
                            await iface.call_set_foreign_shortcut(action_tuple, [key_code])
                        except Exception:
                            await iface.call_set_shortcut(action_tuple, [key_code], 4)
                        bound_summary.append(f"{sc.action_id}={resolved_seq}")
                except Exception:
                    logger.debug("kglobalaccel registration skipped for %s", sc.action_id)

            # Subscribe to component globalShortcutPressed signal
            try:
                comp_path = await iface.call_get_component(self.COMPONENT_ID)
                comp_intro = await self._bus.introspect("org.kde.kglobalaccel", comp_path)
                comp_proxy = self._bus.get_proxy_object(
                    "org.kde.kglobalaccel", comp_path, comp_intro
                )
                comp_iface = comp_proxy.get_interface("org.kde.kglobalaccel.Component")

                def _on_pressed(comp_unique: str, action_unique: str, _timestamp: int) -> None:
                    if comp_unique == self.COMPONENT_ID:
                        asyncio.ensure_future(self.trigger(action_unique))

                comp_iface.on_global_shortcut_pressed(_on_pressed)
            except Exception:
                logger.debug("Could not attach kglobalaccel Component signal", exc_info=True)

            self._connected = True
            logger.info(
                "Registered %d shortcuts with org.kde.kglobalaccel: %s",
                len(self._shortcuts),
                ", ".join(bound_summary),
            )
            return True
        except Exception as exc:
            logger.info("KDE kglobalaccel D-Bus unavailable (%s); using local-only mode", exc)
            return False

    async def stop(self) -> None:
        if self._bus is not None:
            try:
                self._bus.disconnect()
            except Exception:
                pass
            self._bus = None
            self._connected = False
