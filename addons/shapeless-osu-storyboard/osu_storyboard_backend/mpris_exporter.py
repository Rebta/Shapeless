"""MPRIS2 D-Bus server exporting active osu! storyboard playback to Shapeless Music Widget & KDE.

NOTE: Do NOT enable ``from __future__ import annotations`` in this module — ``dbus-next`` inspects
runtime annotations on ``ServiceInterface`` methods/properties and rejects stringified ``'None'``.
"""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
import logging
import os
import re
from typing import Any, Optional

logger = logging.getLogger(__name__)

STORYBOARD_MPRIS_BUS_NAME = "org.mpris.MediaPlayer2.shapeless_storyboard"
MPRIS_OBJECT_PATH = "/org/mpris/MediaPlayer2"


def sanitize_dbus_object_path(raw: str) -> str:
    """Return a strictly valid D-Bus object path (``/[A-Za-z0-9_/]+``)."""
    cleaned = re.sub(r"[^A-Za-z0-9_/]+", "_", str(raw or "")).strip("/")
    cleaned = re.sub(r"/{2,}", "/", cleaned)
    return f"/{cleaned}" if cleaned else "/org/shapeless/storyboard/track/0"


@dataclass
class ExportedTrackMetadata:
    track_id: str = "/org/shapeless/storyboard/track/0"
    title: str = ""
    artist: str = ""
    album: str = "osu! Storyboard"
    art_url: str = ""
    length_us: int = 0


def build_mpris_interfaces(exporter: "StoryboardMprisExporter") -> tuple[Any, Any]:
    """Construct the ``dbus-next`` MPRIS2 Root and Player ``ServiceInterface`` instances."""
    from dbus_next import PropertyAccess
    from dbus_next.service import ServiceInterface, dbus_property, method, signal

    class _MprisRoot(ServiceInterface):
        def __init__(self) -> None:
            super().__init__("org.mpris.MediaPlayer2")

        @method()
        def Raise(self):  # noqa: N802
            return None

        @method()
        def Quit(self):  # noqa: N802
            exporter._schedule(exporter._cb_stop)

        @dbus_property(access=PropertyAccess.READ)
        def CanQuit(self) -> "b":  # noqa: N802, F821
            return False

        @dbus_property(access=PropertyAccess.READ)
        def CanRaise(self) -> "b":  # noqa: N802, F821
            return False

        @dbus_property(access=PropertyAccess.READ)
        def HasTrackList(self) -> "b":  # noqa: N802, F821
            return False

        @dbus_property(access=PropertyAccess.READ)
        def Identity(self) -> "s":  # noqa: N802, F821
            return "osu! Storyboard"

        @dbus_property(access=PropertyAccess.READ)
        def DesktopEntry(self) -> "s":  # noqa: N802, F821
            return "smart-widgets"

        @dbus_property(access=PropertyAccess.READ)
        def SupportedUriSchemes(self) -> "as":  # noqa: N802, F821
            return ["file"]

        @dbus_property(access=PropertyAccess.READ)
        def SupportedMimeTypes(self) -> "as":  # noqa: N802, F821
            return ["audio/mpeg", "audio/ogg", "audio/wav", "audio/flac"]

    class _MprisPlayer(ServiceInterface):
        def __init__(self) -> None:
            super().__init__("org.mpris.MediaPlayer2.Player")

        @method()
        def Next(self):  # noqa: N802
            exporter._schedule(exporter._cb_next)

        @method()
        def Previous(self):  # noqa: N802
            exporter._schedule(exporter._cb_previous)

        @method()
        def Pause(self):  # noqa: N802
            exporter._schedule(exporter._cb_pause)

        @method()
        def PlayPause(self):  # noqa: N802
            exporter._schedule(exporter._cb_play_pause)

        @method()
        def Stop(self):  # noqa: N802
            exporter._schedule(exporter._cb_stop)

        @method()
        def Play(self):  # noqa: N802
            exporter._schedule(exporter._cb_play)

        @method()
        def Seek(self, offset: "x"):  # noqa: N802, F821
            exporter._schedule(exporter._cb_seek, int(offset))

        @method()
        def SetPosition(self, track_id: "o", position: "x"):  # noqa: N802, F821
            _ = track_id
            exporter._schedule(exporter._cb_set_position, int(position))

        @signal()
        def Seeked(self, position: "x") -> "x":  # noqa: N802, F821
            return int(position)

        @dbus_property(access=PropertyAccess.READ)
        def PlaybackStatus(self) -> "s":  # noqa: N802, F821
            return exporter._playback_status

        @dbus_property(access=PropertyAccess.READWRITE)
        def LoopStatus(self) -> "s":  # noqa: N802, F821
            return str(exporter._get_loop_status() or "None")

        @LoopStatus.setter
        def LoopStatus(self, value: "s"):  # noqa: N802, F821
            exporter._schedule(exporter._cb_set_loop_status, str(value))

        @dbus_property(access=PropertyAccess.READWRITE)
        def Rate(self) -> "d":  # noqa: N802, F821
            return 1.0

        @Rate.setter
        def Rate(self, value: "d"):  # noqa: N802, F821
            _ = value

        @dbus_property(access=PropertyAccess.READWRITE)
        def Shuffle(self) -> "b":  # noqa: N802, F821
            return bool(exporter._get_shuffle())

        @Shuffle.setter
        def Shuffle(self, value: "b"):  # noqa: N802, F821
            exporter._schedule(exporter._cb_set_shuffle, bool(value))

        @dbus_property(access=PropertyAccess.READ)
        def Metadata(self) -> "a{sv}":  # noqa: N802, F821
            return exporter._build_metadata_dict()

        @dbus_property(access=PropertyAccess.READWRITE)
        def Volume(self) -> "d":  # noqa: N802, F821
            return max(0.0, min(1.0, float(exporter._get_volume())))

        @Volume.setter
        def Volume(self, value: "d"):  # noqa: N802, F821
            exporter._schedule(exporter._cb_set_volume, float(value))

        @dbus_property(access=PropertyAccess.READ)
        def Position(self) -> "x":  # noqa: N802, F821
            return max(0, int(exporter._get_position_us()))

        @dbus_property(access=PropertyAccess.READ)
        def MinimumRate(self) -> "d":  # noqa: N802, F821
            return 1.0

        @dbus_property(access=PropertyAccess.READ)
        def MaximumRate(self) -> "d":  # noqa: N802, F821
            return 1.0

        @dbus_property(access=PropertyAccess.READ)
        def CanGoNext(self) -> "b":  # noqa: N802, F821
            return True

        @dbus_property(access=PropertyAccess.READ)
        def CanGoPrevious(self) -> "b":  # noqa: N802, F821
            return True

        @dbus_property(access=PropertyAccess.READ)
        def CanPlay(self) -> "b":  # noqa: N802, F821
            return True

        @dbus_property(access=PropertyAccess.READ)
        def CanPause(self) -> "b":  # noqa: N802, F821
            return True

        @dbus_property(access=PropertyAccess.READ)
        def CanSeek(self) -> "b":  # noqa: N802, F821
            return True

        @dbus_property(access=PropertyAccess.READ)
        def CanControl(self) -> "b":  # noqa: N802, F821
            return True

    return _MprisRoot(), _MprisPlayer()


class StoryboardMprisExporter:
    """Publishes ``org.mpris.MediaPlayer2.shapeless_storyboard`` while storyboard audio is active.

    Shapeless's Music Widget (06) prioritizes ``shapeless_storyboard`` automatically, giving
    seamless Play/Pause, Seek, Next/Prev, Volume, Shuffle/Loop forwarding, Album Art, CAVA,
    and KDE media keys.
    """

    def __init__(
        self,
        *,
        on_play: Optional[Callable[[], Awaitable[None] | None]] = None,
        on_pause: Optional[Callable[[], Awaitable[None] | None]] = None,
        on_play_pause: Optional[Callable[[], Awaitable[None] | None]] = None,
        on_stop: Optional[Callable[[], Awaitable[None] | None]] = None,
        on_next: Optional[Callable[[], Awaitable[None] | None]] = None,
        on_previous: Optional[Callable[[], Awaitable[None] | None]] = None,
        on_seek: Optional[Callable[[int], Awaitable[None] | None]] = None,
        on_set_position: Optional[Callable[[int], Awaitable[None] | None]] = None,
        on_set_volume: Optional[Callable[[float], Awaitable[None] | None]] = None,
        on_set_shuffle: Optional[Callable[[bool], Awaitable[None] | None]] = None,
        on_set_loop_status: Optional[Callable[[str], Awaitable[None] | None]] = None,
        get_position_us: Optional[Callable[[], int]] = None,
        get_volume: Optional[Callable[[], float]] = None,
        get_shuffle: Optional[Callable[[], bool]] = None,
        get_loop_status: Optional[Callable[[], str]] = None,
        headless: Optional[bool] = None,
    ) -> None:
        self._cb_play = on_play
        self._cb_pause = on_pause
        self._cb_play_pause = on_play_pause
        self._cb_stop = on_stop
        self._cb_next = on_next
        self._cb_previous = on_previous
        self._cb_seek = on_seek
        self._cb_set_position = on_set_position
        self._cb_set_volume = on_set_volume
        self._cb_set_shuffle = on_set_shuffle
        self._cb_set_loop_status = on_set_loop_status
        self._get_position_us = get_position_us or (lambda: 0)
        self._get_volume = get_volume or (lambda: 0.75)
        self._get_shuffle = get_shuffle or (lambda: False)
        self._get_loop_status = get_loop_status or (lambda: "None")

        if headless is None:
            qpa = os.environ.get("QT_QPA_PLATFORM", "").strip().lower()
            headless = qpa in ("offscreen", "minimal")
        self._headless: bool = bool(headless)

        self._bus: Any = None
        self._root_iface: Any = None
        self._player_iface: Any = None
        self._active: bool = False
        self._playback_status: str = "Stopped"
        self._metadata = ExportedTrackMetadata()

    @property
    def is_active(self) -> bool:
        return self._active

    @property
    def playback_status(self) -> str:
        return self._playback_status

    @property
    def metadata(self) -> ExportedTrackMetadata:
        return self._metadata

    def _schedule(self, cb: Optional[Callable[..., Any]], *args: Any) -> None:
        if cb is None:
            return
        res = cb(*args)
        if asyncio.iscoroutine(res):
            try:
                asyncio.ensure_future(res)
            except RuntimeError:
                pass

    def _build_metadata_dict(self) -> dict[str, Any]:
        from dbus_next import Variant

        m = self._metadata
        out: dict[str, Any] = {
            "mpris:trackid": Variant("o", sanitize_dbus_object_path(m.track_id)),
            "mpris:length": Variant("x", max(0, int(m.length_us))),
            "xesam:title": Variant("s", m.title or "osu! Storyboard"),
            "xesam:artist": Variant("as", [m.artist] if m.artist else ["osu!"]),
            "xesam:album": Variant("s", m.album or "osu! Storyboard"),
        }
        if m.art_url:
            out["mpris:artUrl"] = Variant("s", m.art_url)
        return out

    async def activate(self, metadata: ExportedTrackMetadata, status: str = "Playing") -> bool:
        """Export the MPRIS2 D-Bus service so Shapeless Music Widget binds to it."""
        self._metadata = metadata
        self._playback_status = status

        if self._headless:
            self._active = True
            return True

        if self._active and self._bus is not None:
            self.update_state(metadata=metadata, status=status)
            return True

        try:
            from dbus_next import BusType
            from dbus_next.aio import MessageBus

            bus = await MessageBus(bus_type=BusType.SESSION).connect()
            root_iface, player_iface = build_mpris_interfaces(self)
            bus.export(MPRIS_OBJECT_PATH, root_iface)
            bus.export(MPRIS_OBJECT_PATH, player_iface)
            await bus.request_name(STORYBOARD_MPRIS_BUS_NAME)

            self._bus = bus
            self._root_iface = root_iface
            self._player_iface = player_iface
            self._active = True
            logger.info("Exported MPRIS2 player on %s (%s)", STORYBOARD_MPRIS_BUS_NAME, metadata.title)
            return True
        except Exception as exc:
            logger.warning("Could not export MPRIS2 player on %s: %s", STORYBOARD_MPRIS_BUS_NAME, exc, exc_info=True)
            self._active = False
            return False

    def update_state(
        self,
        *,
        metadata: Optional[ExportedTrackMetadata] = None,
        status: Optional[str] = None,
        volume: Optional[float] = None,
        shuffle: Optional[bool] = None,
        loop_status: Optional[str] = None,
    ) -> None:
        changed: dict[str, Any] = {}
        if metadata is not None:
            self._metadata = metadata
            if self._player_iface is not None:
                changed["Metadata"] = self._build_metadata_dict()
        if status is not None and status != self._playback_status:
            self._playback_status = status
            changed["PlaybackStatus"] = status
        if volume is not None:
            changed["Volume"] = max(0.0, min(1.0, float(volume)))
        if shuffle is not None:
            changed["Shuffle"] = bool(shuffle)
        if loop_status is not None:
            changed["LoopStatus"] = str(loop_status)
        if changed and self._player_iface is not None:
            try:
                self._player_iface.emit_properties_changed(changed)
            except Exception:
                logger.debug("emit_properties_changed failed", exc_info=True)

    def emit_seeked(self, position_us: int) -> None:
        if self._player_iface is not None:
            try:
                self._player_iface.Seeked(max(0, int(position_us)))
            except Exception:
                pass

    async def deactivate(self) -> None:
        """Release the D-Bus name so Shapeless Music Widget switches back to the original player."""
        self._active = False
        self._playback_status = "Stopped"
        if self._bus is not None:
            try:
                self._bus.disconnect()
            except Exception:
                pass
            self._bus = None
            self._root_iface = None
            self._player_iface = None
